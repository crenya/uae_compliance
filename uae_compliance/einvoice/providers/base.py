# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Adapter contract shared by every ASP provider.

asp_client owns the common flow (status machine, logging, error safety);
an adapter owns everything provider-specific: URLs, auth, payload shape,
document-id extraction, status polling and webhook verification.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

import frappe
import requests
from frappe.utils import add_to_date, cint, get_datetime, now_datetime
from frappe.utils.password import get_decrypted_password, set_encrypted_password

REQUEST_TIMEOUT = (10, 60)  # connect, read (seconds)
SECRET_KEYS = ('client_secret', 'api_key', 'access_token', 'refresh_token', 'secret', 'password', 'webhook_secret')
_JSON_SECRET = re.compile(r'("(?:' + '|'.join(SECRET_KEYS) + r')"\s*:\s*")([^"]*)(")', re.IGNORECASE)
_BEARER = re.compile(r'((?:Bearer|Basic)\s+)[A-Za-z0-9\-._~+/=]+', re.IGNORECASE)
_HEADER_SECRET = re.compile(r'((?:X-Flick-Auth-Key|Authorization)\s*[:=]\s*)\S+', re.IGNORECASE)


def redact(text: str | None) -> str:
	"""Mask secret values in a JSON/text blob before it is written to a log."""
	if not text:
		return ''
	text = _JSON_SECRET.sub(r'\1***\3', text)
	text = _BEARER.sub(r'\1***', text)
	return _HEADER_SECRET.sub(r'\1***', text)


# OAuth tokens live on the Settings record (Password field + expiry), not in
# frappe.cache(): ERPNext clears the cache on many ordinary operations, which
# would force a token call per submission.
SETTINGS_DOCTYPE = 'UAE E-Invoicing Settings'
TOKEN_SAFETY_MARGIN = 60
DEFAULT_EXPIRES_IN = 3600


def store_token(settings_name: str, token: str, expires_in) -> None:
	seconds = max(cint(expires_in) or DEFAULT_EXPIRES_IN, TOKEN_SAFETY_MARGIN + 1) - TOKEN_SAFETY_MARGIN
	set_encrypted_password(SETTINGS_DOCTYPE, settings_name, token, 'access_token')
	frappe.db.set_value(
		SETTINGS_DOCTYPE,
		settings_name,
		'token_expires_at',
		add_to_date(now_datetime(), seconds=seconds),
		update_modified=False,
	)


def stored_token(settings_name: str) -> str | None:
	expires_at = frappe.db.get_value(SETTINGS_DOCTYPE, settings_name, 'token_expires_at')
	if not expires_at or get_datetime(expires_at) <= now_datetime():
		return None
	return get_decrypted_password(SETTINGS_DOCTYPE, settings_name, 'access_token', raise_exception=False)


def clear_token(settings_name: str) -> None:
	frappe.db.set_value(SETTINGS_DOCTYPE, settings_name, 'token_expires_at', None, update_modified=False)


class AdapterError(Exception):
	"""Base class for provider-raised errors."""


class AuthError(AdapterError):
	def __init__(self, message: str, response: requests.Response | None = None):
		self.response = response
		super().__init__(message)


@dataclass
class SubmitResult:
	ok: bool
	status_code: int
	document_id: str | None
	body: str
	url: str
	integration_status: str  # Submitted | Rejected | Resend | Accepted | Accepted with warnings
	exchange_status: str = ''
	reporting_status: str = ''


@dataclass
class StatusResult:
	integration_status: str | None
	exchange_status: str
	reporting_status: str
	body: str
	url: str
	status_code: int
	print_url: str | None = None


@dataclass
class PreValidationResult:
	valid: bool
	message: str
	errors: list[str]
	body: str
	url: str
	status_code: int


def status_for_http(status_code: int) -> str:
	"""Default HTTP -> integration_status mapping for a submit response."""
	if 200 <= status_code < 300:
		return 'Submitted'
	if status_code in (400, 422):
		return 'Rejected'
	return 'Resend'  # 401/403 (after refresh), 408, 429, 5xx, anything unexpected


class BaseAdapter:
	name = 'Base'

	def __init__(self, settings):
		self.settings = settings

	# -- helpers -----------------------------------------------------------

	def setting(self, fieldname: str) -> str:
		return (
			(self.settings.get(fieldname) or '')
			if hasattr(self.settings, 'get')
			else (getattr(self.settings, fieldname, '') or '')
		)

	def secret(self, fieldname: str) -> str:
		"""Password-field value; falls back to the plain attribute for unsaved/dict settings."""
		value = ''
		if getattr(self.settings, 'name', None) and hasattr(self.settings, 'get_password'):
			try:
				value = self.settings.get_password(fieldname, raise_exception=False) or ''
			except Exception:
				value = ''
		return value or self.setting(fieldname)

	def base_url(self) -> str:
		return self.setting('asp_base_url').strip().rstrip('/')

	# -- contract ----------------------------------------------------------

	def verify(self) -> tuple[bool, str]:
		raise NotImplementedError

	def build_payload(self, model, siaf) -> str:
		raise NotImplementedError

	def submit(self, payload: str, siaf) -> SubmitResult:
		raise NotImplementedError

	def get_status(self, document_id: str) -> StatusResult | None:
		return None

	def pre_validate(self, payload: str) -> PreValidationResult | None:
		"""Run the ASP's checks without submitting; a provider without such an API has none."""
		return None

	def list_received(self, day: str) -> tuple[list, requests.Response | None]:
		"""Documents delivered to us on a day; a provider without an inbox has none."""
		return [], None

	def get_received(self, document_id: str) -> tuple[dict | None, requests.Response | None]:
		return None, None

	def parse_received(self, document: dict):
		raise NotImplementedError

	def register_webhook(self, callback_url: str) -> tuple[str, str] | None:
		return None

	def verify_webhook(self, raw_body: bytes, headers: dict, query: dict) -> bool:
		"""Shared-secret token in the query string; providers override with signatures."""
		secret = self.secret('webhook_secret')
		return bool(secret) and (query.get('token') or '') == secret

	def map_webhook(self, payload: dict) -> tuple[str | None, str | None, str, str]:
		raise NotImplementedError
