# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Whitelisted endpoints used by the desk UI."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import get_url
from frappe.utils.password import set_encrypted_password

from uae_compliance.einvoice.asp_client import pre_validate_invoice, settings_for, submit_siaf
from uae_compliance.einvoice.providers import get_adapter
from uae_compliance.throw import fthrow
from uae_compliance.uae_compliance.doctype.uae_sales_invoice_additional_fields.uae_sales_invoice_additional_fields import (
	SIAF,
)

SETTINGS = 'UAE E-Invoicing Settings'
WEBHOOK_METHOD = 'uae_compliance.einvoice.webhook.asp_webhook'


def _require(doctype: str, ptype: str, name: str | None = None):
	if not frappe.has_permission(doctype, ptype, doc=name):
		fthrow(_('Not permitted: {0} on {1}').format(ptype, doctype), exc=frappe.PermissionError)


@frappe.whitelist()
def submit_to_asp(siaf_name: str) -> dict:
	"""Submit one e-invoice record to the configured ASP (desk button)."""
	_require(SIAF, 'write', siaf_name)
	ok = submit_siaf(siaf_name)
	return {'ok': ok, 'integration_status': frappe.db.get_value(SIAF, siaf_name, 'integration_status')}


@frappe.whitelist()
def fix_rejection(siaf_name: str) -> str:
	"""Create a fresh SIAF (rebuilt model/XML) for a Rejected/Failed record and return its name."""
	from uae_compliance.einvoice.sales_invoice import create_siaf

	_require(SIAF, 'write', siaf_name)
	siaf = frappe.get_doc(SIAF, siaf_name)
	if not siaf.is_latest:
		fthrow(_('Only the latest e-invoice record of an invoice can be fixed.'))
	if siaf.integration_status not in ('Rejected', 'Failed'):
		fthrow(
			_('Only Rejected or Failed records can be fixed (current status: {0}).').format(_(siaf.integration_status))
		)
	invoice = frappe.get_doc(siaf.invoice_doctype or 'Sales Invoice', siaf.sales_invoice)
	new = create_siaf(invoice)
	invoice.db_set({'uae_record': new.name, 'uae_status': new.integration_status}, update_modified=False)
	return new.name


@frappe.whitelist()
def pre_validate(doctype: str, name: str) -> dict:
	"""Validate an invoice, draft or submitted, with the ASP without sending it (desk button)."""
	from uae_compliance.einvoice.self_billing import is_self_billed

	if doctype not in ('Sales Invoice', 'Purchase Invoice'):
		fthrow(_('Only Sales Invoices and self-billed Purchase Invoices are e-invoiced.'))
	_require(doctype, 'read', name)
	invoice = frappe.get_doc(doctype, name)
	if doctype == 'Purchase Invoice' and not is_self_billed(invoice):
		fthrow(_('Only self-billed Purchase Invoices are e-invoiced by us.'))
	return pre_validate_invoice(invoice)


@frappe.whitelist()
def asp_print_url(siaf_name: str) -> str:
	"""The ASP's printable invoice (its default print template) for an accepted e-invoice."""
	_require(SIAF, 'read', siaf_name)
	siaf = frappe.get_doc(SIAF, siaf_name)
	if siaf.integration_status not in ('Accepted', 'Accepted with warnings') or not siaf.document_id:
		fthrow(_('The ASP prints an e-invoice only once it is accepted.'))
	settings = settings_for(siaf)
	result = get_adapter(settings).get_status(siaf.document_id) if settings else None
	if not (result and result.print_url):
		fthrow(_('The ASP returned no printable invoice for this record.'))
	return result.print_url


@frappe.whitelist()
def download_xml(siaf_name: str):
	_require(SIAF, 'read', siaf_name)
	sales_invoice, xml = frappe.db.get_value(SIAF, siaf_name, ['sales_invoice', 'invoice_xml'])
	if not xml:
		fthrow(_('No XML has been generated for this record yet.'))
	frappe.response['filename'] = f'{sales_invoice}.xml'
	frappe.response['filecontent'] = xml
	frappe.response['type'] = 'download'


@frappe.whitelist()
def verify_credentials(settings_name: str) -> dict:
	_require(SETTINGS, 'write', settings_name)
	adapter = get_adapter(frappe.get_doc(SETTINGS, settings_name))
	try:
		ok, message = adapter.verify()
	except Exception as e:
		frappe.log_error(title=f'UAE ASP verify failed for {settings_name}', message=frappe.get_traceback())
		ok, message = False, f'{type(e).__name__}: {e}'
	return {'ok': ok, 'message': message}


@frappe.whitelist()
def register_webhook(settings_name: str) -> dict:
	_require(SETTINGS, 'write', settings_name)
	settings = frappe.get_doc(SETTINGS, settings_name)
	callback_url = get_url(f'/api/method/{WEBHOOK_METHOD}')
	result = get_adapter(settings).register_webhook(callback_url)
	if not result:
		fthrow(_('The selected ASP adapter does not support webhook registration.'))
	subscription_id, secret = result
	frappe.db.set_value(SETTINGS, settings_name, 'webhook_subscription_id', subscription_id)
	if secret:
		set_encrypted_password(SETTINGS, settings_name, secret, 'webhook_secret')
	return {'subscription_id': subscription_id, 'callback_url': callback_url}
