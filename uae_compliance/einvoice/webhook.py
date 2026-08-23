# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Inbound status callbacks from the ASP.

Endpoint: POST /api/method/uae_compliance.einvoice.webhook.asp_webhook
Every call is recorded in UAE Webhook Log (verified / processed flags).
Unverified calls are logged and rejected with HTTP 401; the adapter decides
how verification works (HMAC signature header for Flick, ?token= for Generic).
"""

from __future__ import annotations

import json

import frappe
from frappe import _

from uae_compliance import logger
from uae_compliance.einvoice.asp_client import set_status
from uae_compliance.einvoice.providers import get_adapter
from uae_compliance.uae_compliance.doctype.uae_e_invoicing_settings.uae_e_invoicing_settings import SETTINGS

SIAF = 'UAE Sales Invoice Additional Fields'
MAX_BODY = 1_000_000
FINAL_STATUSES = ('Accepted', 'Accepted with warnings')


def _request():
	return getattr(frappe.local, 'request', None)


def _unauthorized(message: str) -> dict:
	"""Return 401 without raising, so the audit row written before it is kept (a throw would roll it back)."""
	frappe.local.response['http_status_code'] = 401
	return {'status': 'unauthorized', 'message': message}


@frappe.whitelist(allow_guest=True, methods=['POST'])
def asp_webhook():
	request = _request()
	raw = request.get_data() if request else b''
	if len(raw) > MAX_BODY:
		frappe.throw(_('Payload too large'), frappe.ValidationError)
	try:
		payload = json.loads(raw or b'{}')
	except ValueError:
		frappe.throw(_('Invalid JSON'), frappe.ValidationError)
	if not isinstance(payload, dict):
		frappe.throw(_('Invalid JSON'), frappe.ValidationError)

	settings = resolve_settings(payload)
	if not settings:
		_log(payload, verified=0)
		return _unauthorized('No active UAE E-Invoicing Settings match this callback')

	headers = dict(request.headers) if request else {}
	query = dict(request.args) if request else {}
	verified = get_adapter(settings).verify_webhook(raw, headers, query)
	if not verified:
		_log(payload, verified=0)
		logger.warning('asp_webhook: signature verification failed')
		return _unauthorized('Webhook signature verification failed')

	status = process_webhook(settings, payload, verified=True)
	return {'status': 'ok', 'integration_status': status}


def resolve_settings(payload: dict):
	"""Match the callback to a company: by participant_id in the body, else the single Active record."""
	participant = payload.get('participant_id') or (payload.get('data') or {}).get('participant_id')
	if participant:
		name = frappe.db.get_value(SETTINGS, {'peppol_participant_id': participant, 'status': 'Active', 'enabled': 1}, 'name')
		if name:
			return frappe.get_doc(SETTINGS, name)
	active = frappe.get_all(SETTINGS, {'status': 'Active', 'enabled': 1}, pluck='name', limit=2)
	return frappe.get_doc(SETTINGS, active[0]) if len(active) == 1 else None


def process_webhook(settings, payload: dict, verified: bool = True) -> str | None:
	"""Record the callback and, when the document is known, move the SIAF status."""
	adapter = get_adapter(settings)
	document_id, new_status, exchange_status, reporting_status = adapter.map_webhook(payload)
	log = _log(payload, verified=1 if verified else 0, document_id=document_id, status=new_status,
		exchange_status=exchange_status, reporting_status=reporting_status)
	siaf_name = document_id and frappe.db.get_value(SIAF, {'document_id': document_id, 'docstatus': ['<', 2]}, 'name')
	if not (siaf_name and new_status):
		return None
	siaf = frappe.get_doc(SIAF, siaf_name)
	log.db_set('siaf', siaf.name)
	if siaf.integration_status in FINAL_STATUSES and new_status == 'Submitted':
		# out-of-order delivery of an older "in flight" event must not regress a reported invoice
		log.db_set('processed', 1)
		return siaf.integration_status
	if new_status != siaf.integration_status:
		siaf.db_set('asp_response', json.dumps(payload, indent=1)[:10000])
		set_status(siaf, new_status, exchange_status=exchange_status, reporting_status=reporting_status)
	log.db_set('processed', 1)
	return new_status


def _log(payload: dict, *, verified: int, document_id=None, status=None, exchange_status='', reporting_status=''):
	data = payload.get('data') if isinstance(payload.get('data'), dict) else payload
	return frappe.get_doc(
		{
			'doctype': 'UAE Webhook Log',
			'event_type': payload.get('event') or payload.get('event_type') or '',
			'document_id': document_id or data.get('document_id') or data.get('id') or '',
			'status': status or data.get('status') or '',
			'exchange_status': exchange_status or data.get('exchange_status') or '',
			'reporting_status': reporting_status or data.get('reporting_status') or '',
			'verified': verified,
			'processed': 0,
			'payload': json.dumps(payload, indent=1)[:10000],
		}
	).insert(ignore_permissions=True)
