# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Fynamics (FTA-accredited ASP) adapter.

From Fynamics' UAE OpenAPI document
(https://sandbox-uae.fynamicstax.com/assets/swagger/ae-einve2e.yaml, 2026-10-09)
and the same API proven live on Fynamics Oman (oman_compliance):

- Auth: POST {base}/auth/authenticate, Basic client_id:client_secret, form
  grant_type=client_credentials -> {success, data: {access_token | accessToken,
  expires_in | accessTokenExpire}} (Oman live answers in camelCase).
- Submit: POST {base}/sales-invoice/invoice-xml with our PINT AE XML
  (application/xml) -> {status: "success", uuid, message}. A rejection comes
  back as HTTP 200 too: {success: 0, message} or a document report with
  documentStatus FAILED/FAILURE and from_c2.validationResults.
- Status: GET {base}/sales-invoice/get-document-status/{uuid} ->
  {documentStatus: QUEUED | SUCCESS | FAILED, to_c3, to_c5}.
- Inbox: GET {base}/sales-invoice/get-documents/{day} -> {data: [{uuid, senderId,
  receiverId, einvoiceType: PURCHASE}]} (ids are TRNs), and
  GET {base}/sales-invoice/get-documents/{uuid} -> {status, invoiceResponse:
  {..., print_url}, requestPayload} with the supplier's invoice as Fynamics JSON
  (live 2026-10-10).
- No webhook is used: statuses are polled.
"""

from __future__ import annotations

import base64

import frappe
import requests
from frappe.utils import flt

from uae_compliance.einvoice.providers.base import (
	REQUEST_TIMEOUT,
	AuthError,
	BaseAdapter,
	PreValidationResult,
	StatusResult,
	SubmitResult,
	clear_token,
	status_for_http,
	store_token,
	stored_token,
)

SANDBOX_BASE_URL = 'https://sandbox-uae.fynamicstax.com/api/partner'
# Fynamics UAE Production Readiness Checklist: production URLs begin with uae.
PRODUCTION_BASE_URL = 'https://uae.fynamicstax.com/api/partner'
AUTH_PATH = '/auth/authenticate'
INVOICE_XML_PATH = '/sales-invoice/invoice-xml'
STATUS_PATH = '/sales-invoice/get-document-status/{uuid}'
PRE_VALIDATE_PATH = '/sales-invoice/pre-validate'
RECEIVED_PATH = '/sales-invoice/get-documents'

# documentStatus -> integration_status; anything unknown keeps the record as it is
STATUS_MAP = {
	'SUCCESS': 'Accepted',
	'QUEUED': 'Submitted',
	'PROCESSING': 'Submitted',
	'FAILED': 'Rejected',
	'FAILURE': 'Rejected',
}


def _json(response) -> dict:
	try:
		body = response.json()
	except ValueError:
		return {}
	return body if isinstance(body, dict) else {}


def rejection_message(body: dict) -> str | None:
	"""Fynamics answers a rejected document with HTTP 200: {success: 0, message}, or a
	document report whose documentStatus failed, with C2 validation texts."""
	if body.get('success') in (0, '0', False):
		return body.get('message') or 'Rejected by Fynamics'
	if str(body.get('documentStatus') or '').upper() in ('FAILED', 'FAILURE'):
		results = (body.get('from_c2') or {}).get('validationResults') or []
		texts = [result.get('text') for result in results if isinstance(result, dict) and result.get('text')]
		return '\n'.join(texts) or body.get('message') or 'Rejected by Fynamics'
	return None


def duplicate_of(body: dict) -> dict | None:
	"""An invoice number already submitted is answered {success: 0, message, data: the original
	document's report} (Fynamics, 5 Nov 2026), so a retry after a timeout finds what was sent."""
	data = body.get('data')
	if body.get('success') in (0, '0', False) and isinstance(data, dict) and data.get('messageUuid'):
		return data
	return None


class FynamicsAdapter(BaseAdapter):
	name = 'Fynamics'

	def base_url(self) -> str:
		return super().base_url() or (
			PRODUCTION_BASE_URL if self.setting('environment') == 'Production' else SANDBOX_BASE_URL
		)

	# -- auth -------------------------------------------------------------

	def authenticate(self) -> str:
		credentials = f'{self.setting("client_id")}:{self.secret("client_secret")}'
		response = requests.post(
			f'{self.base_url()}{AUTH_PATH}',
			data={'grant_type': 'client_credentials'},
			headers={'Authorization': f'Basic {base64.b64encode(credentials.encode()).decode()}'},
			timeout=REQUEST_TIMEOUT,
		)
		if not response.ok:
			raise AuthError(f'Fynamics authentication failed: HTTP {response.status_code}', response)
		data = _json(response).get('data') or {}
		token = data.get('accessToken') or data.get('access_token')
		if not token:
			raise AuthError('Fynamics authentication response has no access token', response)
		if getattr(self.settings, 'name', None):
			store_token(self.settings.name, token, data.get('accessTokenExpire') or data.get('expires_in'))
		return token

	def get_token(self) -> str:
		name = getattr(self.settings, 'name', None)
		return (stored_token(name) if name else None) or self.authenticate()

	def _request(self, method: str, url: str, content_type: str | None = None, **kwargs) -> requests.Response:
		"""Authenticated request; on 401, re-authenticate once and retry."""

		def headers(token):
			values = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}
			if content_type:
				values['Content-Type'] = content_type
			return values

		response = requests.request(method, url, headers=headers(self.get_token()), timeout=REQUEST_TIMEOUT, **kwargs)
		if response.status_code == 401:
			if getattr(self.settings, 'name', None):
				clear_token(self.settings.name)
			response = requests.request(
				method, url, headers=headers(self.authenticate()), timeout=REQUEST_TIMEOUT, **kwargs
			)
		return response

	# -- contract ---------------------------------------------------------

	def verify(self) -> tuple[bool, str]:
		try:
			self.authenticate()
		except AuthError as e:
			return False, str(e)
		return True, 'Fynamics authentication succeeded'

	def build_payload(self, model, siaf) -> str:
		"""Fynamics validates and transmits our own PINT AE XML."""
		return (siaf.invoice_xml if siaf is not None else '') or ''

	def submit(self, payload: str, siaf) -> SubmitResult:
		response = self._request(
			'POST', f'{self.base_url()}{INVOICE_XML_PATH}', 'application/xml', data=payload.encode()
		)
		body = _json(response)
		original = duplicate_of(body) if response.ok else None
		if original:
			# the original is what the FTA has: take over its id and state
			body = original
		document_id = body.get('uuid') or body.get('messageUuid')
		integration_status = status_for_http(response.status_code)
		if original:
			integration_status = STATUS_MAP.get(str(body.get('documentStatus') or '').upper(), 'Submitted')
		elif response.ok and rejection_message(body):
			integration_status = 'Rejected'
		return SubmitResult(
			ok=response.ok and integration_status != 'Rejected',
			status_code=response.status_code,
			# a rejection keeps the ASP's id: it proves the document reached the ASP
			document_id=document_id if response.ok else None,
			body=response.text,
			url=response.url,
			integration_status=integration_status,
			**_hops(body),
		)

	def get_status(self, document_id: str) -> StatusResult | None:
		response = self._request('GET', f'{self.base_url()}{STATUS_PATH.format(uuid=document_id)}')
		body = _json(response)
		status = STATUS_MAP.get(str(body.get('documentStatus') or '').upper()) if response.ok else None
		return StatusResult(
			integration_status=status,
			body=response.text,
			url=response.url,
			status_code=response.status_code,
			# the invoice PDF, once documentStatus is SUCCESS
			print_url=body.get('print_url') if response.ok else None,
			**_hops(body),
		)

	def pre_validate(self, payload: str) -> PreValidationResult:
		response = self._request(
			'POST', f'{self.base_url()}{PRE_VALIDATE_PATH}', 'application/xml', data=payload.encode()
		)
		body = _json(response)
		results = body.get('validationResults') or []
		# each text already starts with its rule: "[ibr-co-16]-Amount due for payment ..."
		errors = [
			result.get('text') or result.get('rule') or ''
			for result in results
			if isinstance(result, dict) and (result.get('text') or result.get('rule'))
		]
		message = body.get('message') or (response.reason if not response.ok else '')
		return PreValidationResult(
			valid=response.ok and body.get('success') in (1, '1', True) and body.get('valid') is True,
			message=message or '',
			errors=errors,
			body=response.text,
			url=response.url,
			status_code=response.status_code,
		)

	def list_received(self, day: str):
		"""Documents delivered to us on a day: ([{document_id, sender_id, receiver_id}], response)."""
		response = self._request('GET', f'{self.base_url()}{RECEIVED_PATH}/{day}')
		# an empty day is 404 or 200 {"message": "Record not found."}: no data either way
		rows = _json(response).get('data')
		return [
			frappe._dict(
				document_id=row.get('uuid'),
				sender_id=row.get('senderId'),
				receiver_id=row.get('receiverId'),
				einvoice_type=row.get('einvoiceType'),
			)
			for row in (rows if isinstance(rows, list) else [])
			if isinstance(row, dict) and row.get('uuid')
		], response

	def get_received(self, document_id: str):
		"""One received document: (raw document dict or None, response)."""
		response = self._request('GET', f'{self.base_url()}{RECEIVED_PATH}/{document_id}')
		if not response.ok:
			return None, response
		body = _json(response)
		body = body.get('data', body)
		documents = [d for d in (body if isinstance(body, list) else [body]) if isinstance(d, dict)]
		match = next((d for d in documents if d.get('uuid') == document_id), None)
		return match or (documents[0] if documents else None), response

	def parse_received(self, document: dict):
		return parse_received(document)

	def map_webhook(self, payload: dict):
		# Fynamics webhooks are not configured: statuses come from polling
		return None, None, '', ''


def _hops(body: dict) -> dict:
	"""Delivery to the buyer's access point (C3) and reporting to the FTA (C5)."""
	return {
		'exchange_status': str((body.get('to_c3') or {}).get('status') or ''),
		'reporting_status': str((body.get('to_c5') or {}).get('status') or ''),
	}


def parse_received(document: dict):
	"""A received Fynamics document in the provider-neutral shape incoming.py reads.
	Live (2026-10-10) it comes wrapped as {status, invoiceResponse: {..., print_url},
	requestPayload}; a credit note's reason is the bare code in Invoice.DiscrepancyResponse."""
	print_url = asp_status = reporting_status = None
	if isinstance(document.get('requestPayload'), dict):
		response = document.get('invoiceResponse') or {}
		print_url = response.get('print_url')
		# the supplier's e-invoice as Fynamics validated it and reported it to the FTA (C5)
		asp_status = STATUS_MAP.get(str(response.get('documentStatus') or '').upper())
		reporting_status = (response.get('to_c5') or {}).get('status')
		document = document['requestPayload']
	header = document.get('Invoice') or {}
	totals = document.get('LegalMonetaryTotal') or {}
	tax_total = document.get('TaxTotal') or {}
	subtotals = tax_total.get('DocumentTaxSubtotal') or []
	reference = document.get('BillingReference') or {}
	reason = header.get('DiscrepancyResponse')
	if isinstance(reason, dict):
		reason = reason.get('ResponseCode')
	return frappe._dict(
		number=header.get('InvoiceNumber'),
		print_url=print_url,
		asp_status=asp_status,
		reporting_status=reporting_status,
		issue_date=header.get('IssueDate'),
		due_date=header.get('DueDate'),
		type_code=str(header.get('InvoiceTypeCode') or ''),
		currency=header.get('DocumentCurrencyCode'),
		note=header.get('Note') or '',
		reason=reason or None,
		supplier=_received_party(document.get('AccountingSupplierParty')),
		customer=_received_party(document.get('AccountingCustomerParty')),
		billing_reference=frappe._dict(id=reference.get('ID'), issue_date=reference.get('IssueDate'))
		if reference.get('ID')
		else None,
		line_net=flt(totals.get('LineExtensionAmount')),
		tax=flt(tax_total.get('TaxAmount')),
		tax_inclusive=flt(totals.get('TaxInclusiveAmount')),
		payable=flt(totals.get('PayableAmount')),
		tax_subtotals=[
			frappe._dict(
				category=row.get('TaxCategoryID'),
				percent=flt(row.get('TaxCategoryPercent')),
				taxable=flt(row.get('TaxableAmount')),
				tax=flt(row.get('TaxAmount')),
			)
			for row in (subtotals if isinstance(subtotals, list) else [subtotals])
		],
		lines=[_received_line(line) for line in document.get('InvoiceLine') or []],
	)


def _received_party(party: dict | None):
	party = party or {}
	return frappe._dict(
		scheme=party.get('schemeID') or party.get('EndpointSchemeID'),
		endpoint=party.get('EndpointID'),
		trn=party.get('PartyTaxCompanyID'),
		name=(party.get('PartyLegalEntity') or {}).get('RegistrationName') or party.get('PartyName'),
	)


def _received_line(line: dict):
	item = line.get('Item') or {}
	return frappe._dict(
		name=item.get('Name') or item.get('Description') or '',
		description=item.get('Description') or item.get('Name') or line.get('Note') or '',
		sellers_item_id=item.get('SellersItemID'),
		buyers_item_id=item.get('BuyersItemID'),
		gtin=item.get('StandardItemValue'),
		qty=flt(line.get('InvoicedQuantity')),
		# Fynamics spells it InvoicedUniteCode
		unit_code=line.get('InvoicedUniteCode') or line.get('InvoicedUnitCode'),
		net_amount=flt(line.get('LineExtensionAmount')),
		tax_category=item.get('TaxCategoryID'),
		tax_percent=flt(item.get('TaxCategoryPercent')),
	)
