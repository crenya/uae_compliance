# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Sales Invoice lifecycle hooks.

validate       -> surface PINT AE rule violations before the invoice is submitted
on_submit      -> create the UAE SIAF record (Ready For Batch) with the PINT AE XML;
                  in Live mode enqueue submission after commit
before_cancel  -> block cancellation once the document has been transmitted
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt

from uae_compliance import logger
from uae_compliance.einvoice.exclusions import EXCLUDED_STATUS, tax_group_excluded
from uae_compliance.einvoice.output_model import build_model, validate_model
from uae_compliance.einvoice.pint_ae_builder import build_invoice_xml
from uae_compliance.throw import fthrow
from uae_compliance.uae_compliance.doctype.uae_e_invoicing_settings.uae_e_invoicing_settings import (
	UAEEInvoicingSettings,
)
from uae_compliance.uae_compliance.doctype.uae_sales_invoice_additional_fields.uae_sales_invoice_additional_fields import (
	SIAF,
	UAESalesInvoiceAdditionalFields,
	get_latest_siaf,
)

# Statuses after which the invoice has left the building (transmitted through the
# Peppol network / reported to the FTA) and must not be cancelled.
PROTECTED_STATUSES = ('Submitted', 'Accepted', 'Accepted with warnings')


def before_validate(doc, method=None):
	"""Advances already invoiced come off as the additional discount, so the final invoice
	carries VAT only on the balance (UAE Electronic Invoicing Guidelines V1.1, Appendix 5)."""
	rows = doc.get('uae_advance_deductions') or []
	if rows and not cint(doc.get('is_return')):
		doc.apply_discount_on = 'Net Total'
		doc.discount_amount = sum(flt(row.amount) for row in rows)
		doc.additional_discount_percentage = 0


def validate(doc, method=None):
	# Enforce only at submit time so incomplete drafts can still be saved.
	if doc.docstatus != 1 or doc.flags.ignore_uae_validation or cint(doc.get('is_consolidated')):
		return
	settings = UAEEInvoicingSettings.for_company(doc.company)
	if not settings or tax_group_excluded(doc, settings):
		return
	errors = validate_model(build_model(doc, settings))
	if errors:
		items = ''.join(f'<li>{frappe.utils.escape_html(e)}</li>' for e in errors)
		fthrow(
			_('This invoice does not satisfy the UAE e-invoicing rules:') + f'<ul>{items}</ul>',
			title=_('UAE E-Invoicing'),
		)


def on_submit(doc, method=None):
	settings = UAEEInvoicingSettings.for_company(doc.company)
	if not settings:
		return
	if tax_group_excluded(doc, settings):
		# an Excluded Transaction (MD 197/2026): not e-invoiced, but marked so it is not missed
		doc.db_set('uae_status', EXCLUDED_STATUS, update_modified=False)
		return
	if frappe.db.exists(SIAF, {'sales_invoice': doc.name, 'docstatus': ['<', 2]}):
		logger.info(f'{doc.name}: SIAF already exists, skipping')
		return
	siaf = create_siaf(doc, settings)
	doc.db_set({'uae_record': siaf.name, 'uae_status': siaf.integration_status}, update_modified=False)
	if settings.sync_mode == 'Live':
		frappe.enqueue(
			'uae_compliance.einvoice.asp_client.submit_siaf',
			queue='long',
			enqueue_after_commit=True,
			job_id=f'uae_compliance.submit_siaf.{siaf.name}',
			deduplicate=True,
			siaf_name=siaf.name,
		)


def create_siaf(doc, settings=None) -> UAESalesInvoiceAdditionalFields:
	"""Insert a new SIAF for the invoice. Model/XML failures are recorded on the
	record (validation_errors + Error Log) — they never block invoice submission;
	the sync job rebuilds and retries."""
	settings = settings or UAEEInvoicingSettings.for_company(doc.company)
	siaf = UAESalesInvoiceAdditionalFields.create_for_invoice(doc.name, doc.doctype)
	try:
		model = build_model(doc, settings)
		siaf.invoice_type_code = model.invoice_type_code
		siaf.profile_execution_id = model.profile_execution_id
		siaf.buyer_name = model.buyer.name
		siaf.buyer_trn = model.buyer.trn
		siaf.buyer_peppol_id = model.buyer.peppol_id
		siaf.buyer_emirate = model.buyer.address.emirate if model.buyer.address else ''
		siaf.buyer_country_code = model.buyer.address.country_code if model.buyer.address else ''
		for scheme_code, id_value in model.buyer.additional_ids:
			siaf.append('additional_buyer_ids', {'scheme_code': scheme_code, 'id_value': id_value})
		siaf.validation_errors = '\n'.join(validate_model(model))
		siaf.invoice_xml = build_invoice_xml(model)
	except Exception as e:
		frappe.log_error(title=f'UAE e-invoice generation failed for {doc.name}', message=frappe.get_traceback())
		siaf.validation_errors = f'{type(e).__name__}: {e}'
		siaf.invoice_xml = ''
	siaf.insert(ignore_permissions=True)
	return siaf


def before_cancel(doc, method=None):
	siaf = get_latest_siaf(doc.name)
	if siaf and siaf.integration_status in PROTECTED_STATUSES:
		fthrow(
			_(
				'This invoice was already transmitted for UAE e-invoicing (status: {0}) and cannot be cancelled. Issue a credit note instead.'
			).format(_(siaf.integration_status)),
			title=_('UAE E-Invoicing'),
		)
