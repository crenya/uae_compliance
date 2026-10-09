# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""ASP provider adapters. See base.BaseAdapter for the contract."""

from __future__ import annotations

import requests

from uae_compliance.einvoice.providers.base import (
	REQUEST_TIMEOUT,
	AdapterError,
	AuthError,
	BaseAdapter,
	StatusResult,
	SubmitResult,
	redact,
	status_for_http,
)
from uae_compliance.einvoice.providers.flick import FlickAdapter
from uae_compliance.einvoice.providers.fynamics import FynamicsAdapter

FALLBACK_PROVIDER = 'Generic'

GENERIC_STATUS_MAP = {
	'accepted': 'Accepted',
	'accepted_with_warnings': 'Accepted with warnings',
	'rejected': 'Rejected',
	'failed': 'Failed',
	'submitted': 'Submitted',
}


class GenericAdapter(BaseAdapter):
	"""Plain REST shape: POST the PINT AE XML with a bearer API key."""

	name = 'Generic'
	ENDPOINT_PATH = '/invoices'

	def endpoint(self) -> str:
		return f'{self.base_url()}{self.ENDPOINT_PATH}'

	def headers(self) -> dict:
		return {'Content-Type': 'application/xml', 'Authorization': f'Bearer {self.secret("api_key")}'}

	def verify(self) -> tuple[bool, str]:
		return (bool(self.base_url()), 'Generic adapter has no verify endpoint; base URL is set' if self.base_url() else 'ASP Base URL is empty')

	def build_payload(self, model, siaf) -> str:
		return (siaf.invoice_xml if siaf is not None else '') or ''

	def submit(self, payload: str, siaf) -> SubmitResult:
		response = requests.post(self.endpoint(), data=payload.encode(), headers=self.headers(), timeout=REQUEST_TIMEOUT)
		return SubmitResult(
			ok=response.ok,
			status_code=response.status_code,
			document_id=self.extract_document_id(response) if response.ok else None,
			body=response.text,
			url=response.url,
			integration_status=status_for_http(response.status_code),
		)

	@staticmethod
	def extract_document_id(response) -> str | None:
		try:
			data = response.json()
		except ValueError:
			return None
		if not isinstance(data, dict):
			return None
		return data.get('document_id') or data.get('documentId') or data.get('uuid') or data.get('id')

	def map_webhook(self, payload: dict):
		document_id = payload.get('document_id') or payload.get('documentId')
		status = GENERIC_STATUS_MAP.get((payload.get('status') or '').lower())
		return document_id, status, payload.get('exchange_status') or '', payload.get('reporting_status') or ''


PROVIDERS: dict[str, type[BaseAdapter]] = {
	'Generic': GenericAdapter,
	'Flick Network': FlickAdapter,
	'Fynamics': FynamicsAdapter,
}


def get_adapter(settings) -> BaseAdapter:
	provider = (settings.get('asp_provider') if hasattr(settings, 'get') else getattr(settings, 'asp_provider', None)) or FALLBACK_PROVIDER
	return PROVIDERS.get(provider, GenericAdapter)(settings)


__all__ = [
	'PROVIDERS',
	'REQUEST_TIMEOUT',
	'AdapterError',
	'AuthError',
	'BaseAdapter',
	'FlickAdapter',
	'FynamicsAdapter',
	'GenericAdapter',
	'StatusResult',
	'SubmitResult',
	'get_adapter',
	'redact',
	'status_for_http',
]
