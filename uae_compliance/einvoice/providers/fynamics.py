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
- No webhook is used: statuses are polled.
"""

from __future__ import annotations

import base64

import requests

from uae_compliance.einvoice.providers.base import (
	REQUEST_TIMEOUT,
	AuthError,
	BaseAdapter,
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
		document_id = body.get('uuid') or body.get('messageUuid')
		integration_status = status_for_http(response.status_code)
		if response.ok and rejection_message(body):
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
			**_hops(body),
		)

	def map_webhook(self, payload: dict):
		# Fynamics webhooks are not configured: statuses come from polling
		return None, None, '', ''


def _hops(body: dict) -> dict:
	"""Delivery to the buyer's access point (C3) and reporting to the FTA (C5)."""
	return {
		'exchange_status': str((body.get('to_c3') or {}).get('status') or ''),
		'reporting_status': str((body.get('to_c5') or {}).get('status') or ''),
	}
