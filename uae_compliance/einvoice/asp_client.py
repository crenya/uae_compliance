# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Common transport flow to the ASP: pick adapter, (re)build model + XML,
submit or poll, write UAE Integration Log, move SIAF / Sales Invoice status.

submit_siaf / poll_siaf_status never raise: the batch job loops over many
records and one failure must not stall the queue.
"""

from __future__ import annotations

import json
import time

import frappe
import requests
from frappe import _
from frappe.utils import now_datetime

from uae_compliance import logger
from uae_compliance.einvoice.alerts import ALERT_STATUSES, alert_record
from uae_compliance.einvoice.exclusions import tax_group_excluded
from uae_compliance.einvoice.output_model import build_model, validate_model
from uae_compliance.einvoice.pint_ae_builder import build_invoice_xml
from uae_compliance.einvoice.providers import AuthError, get_adapter, redact
from uae_compliance.uae_compliance.doctype.uae_e_invoicing_settings.uae_e_invoicing_settings import (
	UAEEInvoicingSettings,
)

SIAF = 'UAE Sales Invoice Additional Fields'
SUBMITTABLE = ('Ready For Batch', 'Resend')
POLLABLE = ('Submitted',)
FINAL = ('Submitted', 'Accepted', 'Accepted with warnings')
LOG_LIMIT = 10_000


def settings_for(siaf) -> UAEEInvoicingSettings | None:
	"""The Active settings of the record's company (its invoice may be a Sales or a Purchase Invoice)."""
	company = siaf.company or frappe.db.get_value(
		siaf.invoice_doctype or 'Sales Invoice', siaf.sales_invoice, 'company'
	)
	return UAEEInvoicingSettings.for_company(company) if company else None


def submit_siaf(siaf_name: str) -> bool:
	"""Submit one SIAF to the configured ASP. Returns True when the ASP accepted the transmission."""
	siaf = frappe.get_doc(SIAF, siaf_name)
	if siaf.integration_status not in SUBMITTABLE or siaf.docstatus != 0:
		return False
	settings = settings_for(siaf)
	if not settings:
		logger.info(f'{siaf.name}: no active UAE E-Invoicing Settings, skipping')
		return False

	adapter = get_adapter(settings)
	try:
		si = frappe.get_doc(siaf.invoice_doctype or 'Sales Invoice', siaf.sales_invoice)
		model = build_model(si, settings)
		errors = validate_model(model)
		if errors:
			siaf.db_set({'validation_errors': '\n'.join(errors), 'last_attempt': now_datetime()})
			set_status(siaf, 'Failed')
			return False
		if not siaf.invoice_xml:
			siaf.db_set('invoice_xml', build_invoice_xml(model))
		siaf.db_set('validation_errors', '')
		payload = adapter.build_payload(model, siaf)
		siaf.db_set('asp_payload', payload)
	except Exception:
		frappe.log_error(title=f'UAE e-invoice build failed for {siaf.name}', message=frappe.get_traceback())
		siaf.db_set('last_attempt', now_datetime())
		set_status(siaf, 'Failed')
		return False

	started = time.monotonic()
	try:
		result = adapter.submit(payload, siaf)
	except AuthError as e:
		_log_error(siaf, adapter, 'Authenticate', e, started, payload)
		siaf.db_set('last_attempt', now_datetime())
		set_status(siaf, 'Resend')
		return False
	except requests.RequestException as e:
		_log_error(siaf, adapter, 'Submit Invoice', e, started, payload)
		siaf.db_set('last_attempt', now_datetime())
		set_status(siaf, 'Resend')
		return False
	except Exception as e:
		frappe.log_error(title=f'UAE e-invoice submit crashed for {siaf.name}', message=frappe.get_traceback())
		_log_error(siaf, adapter, 'Submit Invoice', e, started, payload)
		siaf.db_set('last_attempt', now_datetime())
		set_status(siaf, 'Failed')
		return False

	log_exchange(
		siaf,
		request_type='Submit Invoice',
		provider=adapter.name,
		endpoint=result.url,
		http_method='POST',
		status_code=result.status_code,
		request_payload=payload,
		response_payload=result.body,
		duration_ms=int((time.monotonic() - started) * 1000),
	)
	siaf.db_set({'asp_response': result.body[:LOG_LIMIT], 'last_attempt': now_datetime()})
	set_status(
		siaf,
		result.integration_status,
		document_id=result.document_id,
		exchange_status=result.exchange_status,
		reporting_status=result.reporting_status,
	)
	if result.ok and result.integration_status in FINAL:
		siaf.db_set({'submitted_on': now_datetime(), 'allow_submit': 1})
		siaf.reload()
		siaf.flags.ignore_permissions = True
		siaf.submit()
	return bool(result.ok)


def poll_siaf_status(siaf_name: str) -> str | None:
	"""Ask the ASP for the current state of a Submitted document. Returns the new status if it changed."""
	siaf = frappe.get_doc(SIAF, siaf_name)
	if siaf.integration_status not in POLLABLE or not siaf.document_id:
		return None
	settings = settings_for(siaf)
	if not settings:
		return None
	adapter = get_adapter(settings)
	started = time.monotonic()
	try:
		result = adapter.get_status(siaf.document_id)
	except AuthError as e:
		_log_error(siaf, adapter, 'Authenticate', e, started)
		return None
	except requests.RequestException as e:
		_log_error(siaf, adapter, 'Status Check', e, started)
		return None
	except Exception as e:
		frappe.log_error(title=f'UAE e-invoice status poll crashed for {siaf.name}', message=frappe.get_traceback())
		_log_error(siaf, adapter, 'Status Check', e, started)
		return None
	if result is None:
		return None
	log_exchange(
		siaf,
		request_type='Status Check',
		provider=adapter.name,
		endpoint=result.url,
		http_method='GET',
		status_code=result.status_code,
		request_payload='',
		response_payload=result.body,
		duration_ms=int((time.monotonic() - started) * 1000),
	)
	if not result.integration_status or result.integration_status == siaf.integration_status:
		return None
	siaf.db_set('asp_response', result.body[:LOG_LIMIT])
	set_status(
		siaf,
		result.integration_status,
		exchange_status=result.exchange_status,
		reporting_status=result.reporting_status,
	)
	return result.integration_status


def pre_validate_invoice(invoice) -> dict:
	"""Our own PINT AE checks, then the ASP's full validation, without submitting anything:
	{valid: True | False | None (no ASP check available), message, errors}."""
	settings = UAEEInvoicingSettings.for_company(invoice.company)
	if not settings:
		return {
			'valid': None,
			'message': _('No active UAE E-Invoicing Settings for {0}.').format(invoice.company),
			'errors': [],
		}
	if tax_group_excluded(invoice, settings):
		return {'valid': None, 'message': _('A Tax Group transaction in 2027-2028 is not e-invoiced.'), 'errors': []}
	model = build_model(invoice, settings)
	errors = validate_model(model)
	if errors:
		return {'valid': False, 'message': _('The invoice fails the e-invoicing rules checked here.'), 'errors': errors}
	adapter = get_adapter(settings)
	payload = adapter.build_payload(model, frappe._dict(invoice_xml=build_invoice_xml(model)))
	started = time.monotonic()
	try:
		result = adapter.pre_validate(payload)
	except (AuthError, requests.RequestException) as e:
		_log_error(None, adapter, 'Pre-validate', e, started, payload, reference=(invoice.doctype, invoice.name))
		return {'valid': None, 'message': _('{0} could not be reached: {1}').format(adapter.name, e), 'errors': []}
	if result is None:
		return {'valid': None, 'message': _('{0} has no pre-validation.').format(adapter.name), 'errors': []}
	log_exchange(
		None,
		request_type='Pre-validate',
		provider=adapter.name,
		endpoint=result.url,
		http_method='POST',
		status_code=result.status_code,
		request_payload=payload,
		response_payload=result.body,
		duration_ms=int((time.monotonic() - started) * 1000),
		reference=(invoice.doctype, invoice.name),
	)
	return {'valid': result.valid, 'message': result.message, 'errors': result.errors}


def set_status(siaf, status: str, *, document_id=None, exchange_status=None, reporting_status=None) -> None:
	"""Move the SIAF status and mirror it onto the Sales Invoice (without touching `modified`);
	a record turning Failed or Rejected alerts the accounts team."""
	previous = siaf.integration_status
	values = {'integration_status': status}
	if document_id:
		values['document_id'] = document_id
	if exchange_status is not None:
		values['exchange_status'] = exchange_status
	if reporting_status is not None:
		values['reporting_status'] = reporting_status
	siaf.db_set(values, update_modified=False)
	si_values = {'uae_status': status, 'uae_record': siaf.name}
	if document_id:
		si_values['uae_document_id'] = document_id
	frappe.db.set_value(siaf.invoice_doctype or 'Sales Invoice', siaf.sales_invoice, si_values, update_modified=False)
	if status in ALERT_STATUSES and status != previous:
		alert_record(siaf, status)


def log_exchange(
	siaf,
	*,
	request_type: str,
	provider: str,
	endpoint: str,
	http_method: str,
	status_code,
	request_payload: str,
	response_payload: str,
	duration_ms: int | None = None,
	error: str | None = None,
	reference=None,
) -> str:
	doc = frappe.get_doc(
		{
			'doctype': 'UAE Integration Log',
			'request_type': request_type,
			'provider': provider,
			'endpoint': endpoint,
			'http_method': http_method,
			'status_code': str(status_code) if status_code is not None else '',
			'duration_ms': duration_ms,
			'reference_doctype': SIAF if siaf is not None else (reference and reference[0]),
			'reference_name': siaf.name if siaf is not None else (reference and reference[1]),
			'request_payload': redact(request_payload)[:LOG_LIMIT],
			'response_payload': redact(response_payload)[:LOG_LIMIT],
			'error': (error or '')[:2000],
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


def _log_error(
	siaf, adapter, request_type: str, exc: Exception, started: float, payload: str = '', reference=None
) -> None:
	response = getattr(exc, 'response', None)
	log_exchange(
		siaf,
		reference=reference,
		request_type=request_type,
		provider=adapter.name,
		endpoint=getattr(response, 'url', '') or '',
		http_method='POST' if request_type != 'Status Check' else 'GET',
		status_code=getattr(response, 'status_code', '') if response is not None else '',
		request_payload=payload,
		response_payload=getattr(response, 'text', '') if response is not None else '',
		duration_ms=int((time.monotonic() - started) * 1000),
		error=f'{type(exc).__name__}: {exc}',
	)
	logger.error(f'{siaf.name if siaf else reference[1]}: {request_type} failed: {type(exc).__name__}: {exc}')


__all__ = [
	'POLLABLE',
	'SUBMITTABLE',
	'log_exchange',
	'poll_siaf_status',
	'pre_validate_invoice',
	'set_status',
	'submit_siaf',
]
