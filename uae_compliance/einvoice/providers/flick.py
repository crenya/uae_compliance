# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Flick Network (FTA-accredited ASP) adapter.

Endpoint facts come from the ERPGulf reference integration (uae_erpgulf) —
there is no public OpenAPI document — and must be re-confirmed against the
Flick sandbox before go-live:

- Auth: POST {base}/v1/oauth/token JSON {grant_type: client_credentials,
  client_id, client_secret} -> {access_token, expires_in?}; or a static
  X-Flick-Auth-Key header.
- Submit: POST {base}/v1/{participant_id}/documents JSON {"document": {...}}
  -> {data: {id, status, exchange_status, reporting_status}}.
- Status: GET {base}/v1/{participant_id}/documents/{id}.
- Webhooks: POST {base}/v1/webhooks/subscriptions -> {data: {uuid, secret}};
  callbacks carry {event, participant_id, data: {document_id, status,
  exchange_status, reporting_status}}.
Flick builds the PINT AE UBL itself from this JSON; the XML we store on the
SIAF is our own audit copy.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from decimal import Decimal

import requests

import frappe
from frappe.utils import add_to_date, cint, get_datetime, now_datetime
from frappe.utils.password import get_decrypted_password, set_encrypted_password

from uae_compliance.einvoice.output_model import UAEInvoice
from uae_compliance.einvoice.providers.base import (
	REQUEST_TIMEOUT,
	AuthError,
	BaseAdapter,
	StatusResult,
	SubmitResult,
	status_for_http,
)

SANDBOX_BASE_URL = 'https://sb-ae-api.flick.network'
PRODUCTION_BASE_URL = 'https://api.flick.network'
TOKEN_PATH = '/v1/oauth/token'
VERIFY_PATH = '/v1/auth/verify'
DOCUMENTS_PATH = '/v1/{pid}/documents'
WEBHOOK_PATH = '/v1/webhooks/subscriptions'
WEBHOOK_EVENTS = (
	'document.received',
	'document.exchange.delivered',
	'document.exchange.failed',
	'document.reporting.reported',
	'document.reporting.failed',
	'document.completed',
	'document.failed',
)
SIGNATURE_HEADER = 'X-Flick-Signature'
TOKEN_SAFETY_MARGIN = 60
DEFAULT_EXPIRES_IN = 3600
SETTINGS_DOCTYPE = 'UAE E-Invoicing Settings'

# Flick reporting/exchange vocabulary -> SIAF integration_status
REPORTING_MAP = {
	'reported': 'Accepted',
	'completed': 'Accepted',
	'accepted': 'Accepted',
	'reported_with_warnings': 'Accepted with warnings',
	'warning': 'Accepted with warnings',
	'rejected': 'Rejected',
	'failed': 'Failed',
}
EXCHANGE_FAILED = ('failed', 'error')


# ---------------------------------------------------------------- token store


def _store_token(settings_name: str, token: str, expires_in) -> None:
	"""Persist on Settings (Password field + expiry), not frappe.cache(): ERPNext clears
	the cache on many ordinary operations and that would force a token call per submit."""
	seconds = max(cint(expires_in) or DEFAULT_EXPIRES_IN, TOKEN_SAFETY_MARGIN + 1) - TOKEN_SAFETY_MARGIN
	set_encrypted_password(SETTINGS_DOCTYPE, settings_name, token, 'access_token')
	frappe.db.set_value(SETTINGS_DOCTYPE, settings_name, 'token_expires_at', add_to_date(now_datetime(), seconds=seconds), update_modified=False)


def _stored_token(settings_name: str) -> str | None:
	expires_at = frappe.db.get_value(SETTINGS_DOCTYPE, settings_name, 'token_expires_at')
	if not expires_at or get_datetime(expires_at) <= now_datetime():
		return None
	return get_decrypted_password(SETTINGS_DOCTYPE, settings_name, 'access_token', raise_exception=False)


def clear_token(settings_name: str) -> None:
	frappe.db.set_value(SETTINGS_DOCTYPE, settings_name, 'token_expires_at', None, update_modified=False)


# ---------------------------------------------------------------- payload


def _money(value: Decimal) -> str:
	return f'{value:.2f}'


def _code(value: str) -> str:
	"""'RC01 - Imports' -> 'RC01'."""
	return (value or '').split(' - ')[0].strip()


def build_flick_payload(model: UAEInvoice) -> dict:
	buyer = model.buyer
	addr = buyer.address
	receiving_party = {
		'trade_name': buyer.name,
		'legal_name': buyer.name,
		'peppol_id': buyer.peppol_id,
		'vat_number': buyer.trn,
		'street_address': addr.street if addr else '',
		'additional_street_address': addr.additional_street if addr else '',
		'city_address': addr.city if addr else '',
		'postal_zone': addr.postal_zone if addr else '',
		'emirates_code': addr.emirate if addr else '',
		'country_code': (addr.country_code if addr else '') or 'AE',
	}
	if buyer.legal_registration_type and buyer.legal_registration_number:
		receiving_party['identifiers'] = [{'type': buyer.legal_registration_type, 'value': buyer.legal_registration_number}]
	for scheme, value in buyer.additional_ids:
		receiving_party.setdefault('identifiers', []).append({'type': scheme, 'value': value})

	lines = []
	for ln in model.lines:
		line = {
			'id': ln.id,
			'invoiced_quantity': f'{ln.quantity.normalize():f}',
			'uom': ln.uom,
			'line_extension_amount': _money(ln.net_amount),
			'name': ln.name,
			'description': ln.description,
			'commodity_code': ln.item_type_code or None,
			'hs_code': ln.hs_code or None,
			'sac_code': ln.sac_code or None,
			'vat_category': ln.vat_category,
			'vat_percentage': _money(ln.vat_rate),
			'unit_price': _money(ln.unit_price),
			'base_quantity': '1',
		}
		if ln.vat_category == 'E' and ln.exemption_reason_code:
			line['vat_exemption_reason_code'] = _code(ln.exemption_reason_code)
		if ln.vat_category == 'AE' and ln.rcm_nature_code:
			line['rcm_nature_code'] = _code(ln.rcm_nature_code)
		lines.append(line)

	totals = {
		'line_extension_amount': _money(model.line_extension_amount),
		'tax_exclusive_amount': _money(model.tax_exclusive_amount),
		'tax_inclusive_amount': _money(model.tax_inclusive_amount),
		'allowance_total_amount': _money(model.allowance_total_amount),
		'charge_total_amount': '0.00',
		'prepaid_amount': '0.00',
		'payable_rounding_amount': _money(model.rounding_amount),
		'payable_amount': _money(model.payable_amount),
		'currency_id': model.currency,
	}
	flags = model.profile_execution_id.ljust(8, '0')
	payload = {
		'document_identifier': model.id,
		'issue_date': model.issue_date.isoformat(),
		'issue_time': model.issue_time,
		'due_date': model.due_date.isoformat(),
		'document_type': model.invoice_type_code,
		'note': model.note,
		'tax_point_date': model.tax_point_date.isoformat(),
		'document_currency': model.currency,
		'buyer_reference': model.buyer_reference,
		'document_references': [],
		'receiving_party': receiving_party,
		'invoice_lines': lines,
		'legal_monetary_total': totals,
		'invoice_totals': {k: totals[k] for k in ('line_extension_amount', 'tax_exclusive_amount', 'tax_inclusive_amount', 'allowance_total_amount', 'payable_amount', 'currency_id')},
		'payment_means': [{'payment_means_code': model.payment_means_code}],
		'metadata': {
			'is_ftz': flags[0] == '1',
			'is_deemed': flags[1] == '1',
			'is_margin': flags[2] == '1',
			'is_summary': flags[3] == '1',
			'is_continuous': flags[4] == '1',
			'is_dab': flags[5] == '1',
			'is_ecommerce': flags[6] == '1',
			'is_export': flags[7] == '1',
		},
	}
	if model.exchange_rate is not None:
		payload['currency_exchange_rate'] = f'{model.exchange_rate:f}'
	if model.is_credit_note:
		if model.billing_reference_id:
			payload['document_references'].append({'id': model.billing_reference_id, 'issue_date': model.billing_reference_date})
		payload['credit_note_reason_code'] = _code(model.credit_note_reason_code)
	return payload


def map_flick_status(data: dict) -> str | None:
	"""Map a Flick document record to SIAF integration_status (None = unknown/in flight)."""
	if not isinstance(data, dict):
		return None
	reporting = (data.get('reporting_status') or '').lower()
	exchange = (data.get('exchange_status') or '').lower()
	status = (data.get('status') or '').lower()
	if reporting in REPORTING_MAP:
		return REPORTING_MAP[reporting]
	if exchange in EXCHANGE_FAILED or status in ('failed', 'error'):
		return 'Failed'
	if status in ('rejected',):
		return 'Rejected'
	return 'Submitted'


# ---------------------------------------------------------------- adapter


class FlickAdapter(BaseAdapter):
	name = 'Flick Network'

	# -- urls -------------------------------------------------------------

	def base_url(self) -> str:
		explicit = super().base_url()
		if explicit:
			return explicit
		return PRODUCTION_BASE_URL if self.setting('environment') == 'Production' else SANDBOX_BASE_URL

	def participant_id(self) -> str:
		return self.setting('peppol_participant_id').strip()

	def documents_url(self, document_id: str | None = None) -> str:
		url = f'{self.base_url()}{DOCUMENTS_PATH.format(pid=self.participant_id())}'
		return f'{url}/{document_id}' if document_id else url

	# -- auth -------------------------------------------------------------

	def uses_api_key(self) -> bool:
		return self.setting('auth_method') == 'API Key'

	def authenticate(self) -> str:
		response = requests.post(
			f'{self.base_url()}{TOKEN_PATH}',
			json={'grant_type': 'client_credentials', 'client_id': self.setting('client_id'), 'client_secret': self.secret('client_secret')},
			headers={'Content-Type': 'application/json'},
			timeout=REQUEST_TIMEOUT,
		)
		if not response.ok:
			raise AuthError(f'Flick authentication failed: HTTP {response.status_code}', response)
		try:
			data = response.json() or {}
		except ValueError:
			raise AuthError('Flick authentication returned a non-JSON body', response)
		data = data.get('data') if isinstance(data.get('data'), dict) and 'access_token' in data['data'] else data
		token = data.get('access_token')
		if not token:
			raise AuthError('Flick authentication response has no access_token', response)
		if getattr(self.settings, 'name', None):
			_store_token(self.settings.name, token, data.get('expires_in'))
		return token

	def get_token(self) -> str:
		name = getattr(self.settings, 'name', None)
		return (_stored_token(name) if name else None) or self.authenticate()

	def _headers(self, token: str | None = None) -> dict:
		headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
		if self.uses_api_key():
			headers['X-Flick-Auth-Key'] = self.secret('api_key')
		else:
			headers['Authorization'] = f'Bearer {token or self.get_token()}'
		return headers

	def _request(self, method: str, url: str, **kwargs) -> requests.Response:
		"""Authenticated request; on 401 with OAuth, re-authenticate once and retry."""
		response = requests.request(method, url, headers=self._headers(), timeout=REQUEST_TIMEOUT, **kwargs)
		if response.status_code == 401 and not self.uses_api_key():
			token = self.authenticate()
			response = requests.request(method, url, headers=self._headers(token), timeout=REQUEST_TIMEOUT, **kwargs)
		return response

	# -- contract ---------------------------------------------------------

	def verify(self) -> tuple[bool, str]:
		response = self._request('GET', f'{self.base_url()}{VERIFY_PATH}')
		return response.ok, f'HTTP {response.status_code}: {response.text[:300]}'

	def build_payload(self, model, siaf) -> str:
		return json.dumps(build_flick_payload(model), indent=1)

	def submit(self, payload: str, siaf) -> SubmitResult:
		document = json.loads(payload) if payload else {}
		response = self._request('POST', self.documents_url(), json={'document': document})
		data = _data(response)
		integration_status = status_for_http(response.status_code)
		if response.ok:
			integration_status = map_flick_status(data) or 'Submitted'
		return SubmitResult(
			ok=response.ok,
			status_code=response.status_code,
			document_id=(data.get('id') or data.get('document_id')) if response.ok else None,
			body=response.text,
			url=response.url,
			integration_status=integration_status,
			exchange_status=data.get('exchange_status') or '',
			reporting_status=data.get('reporting_status') or '',
		)

	def get_status(self, document_id: str) -> StatusResult | None:
		response = self._request('GET', self.documents_url(document_id))
		data = _data(response)
		return StatusResult(
			integration_status=map_flick_status(data) if response.ok else None,
			exchange_status=data.get('exchange_status') or '',
			reporting_status=data.get('reporting_status') or '',
			body=response.text,
			url=response.url,
			status_code=response.status_code,
		)

	def register_webhook(self, callback_url: str) -> tuple[str, str] | None:
		response = self._request(
			'POST', f'{self.base_url()}{WEBHOOK_PATH}',
			json={'name': 'ERPNext Webhook', 'endpoint': callback_url, 'event_types': list(WEBHOOK_EVENTS)},
		)
		if not response.ok:
			raise AuthError(f'Webhook registration failed: HTTP {response.status_code} {response.text[:300]}', response)
		data = _data(response)
		if not data.get('uuid'):
			return None
		return data.get('uuid'), data.get('secret') or ''

	def verify_webhook(self, raw_body: bytes, headers: dict, query: dict) -> bool:
		secret = self.secret('webhook_secret')
		if not secret:
			return False
		signature = _header(headers, SIGNATURE_HEADER)
		if signature:
			expected = hmac.new(secret.encode(), raw_body or b'', hashlib.sha256).hexdigest()
			candidate = signature.split('=', 1)[-1].strip().lower()
			return hmac.compare_digest(expected, candidate)
		return super().verify_webhook(raw_body, headers, query)

	def map_webhook(self, payload: dict):
		data = payload.get('data') if isinstance(payload.get('data'), dict) else payload
		document_id = data.get('document_id') or data.get('id')
		return document_id, map_flick_status(data), data.get('exchange_status') or '', data.get('reporting_status') or ''


def _data(response) -> dict:
	try:
		body = response.json()
	except ValueError:
		return {}
	if not isinstance(body, dict):
		return {}
	inner = body.get('data')
	return inner if isinstance(inner, dict) else body


def _header(headers: dict, name: str) -> str:
	for key, value in (headers or {}).items():
		if key.lower() == name.lower():
			return value or ''
	return ''
