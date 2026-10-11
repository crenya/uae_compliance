# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Supplier e-invoices delivered to us through the ASP.

Fetched hourly per company, stored once per ASP document, and drafted as
Purchase Invoices for review. Nothing is submitted automatically: the buyer
checks the draft and submits it like any other Purchase Invoice.
"""

from __future__ import annotations

import json

import frappe
import requests
from erpnext.setup.doctype.brand.brand import get_brand_defaults
from erpnext.setup.doctype.item_group.item_group import get_item_group_defaults
from erpnext.stock.doctype.item.item import get_item_defaults
from erpnext.stock.get_item_details import get_default_expense_account
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, now_datetime, today

from uae_compliance.einvoice.alerts import SETTINGS, alert
from uae_compliance.einvoice.asp_client import log_exchange
from uae_compliance.einvoice.pint_ae_builder import UNIT_CODES
from uae_compliance.einvoice.providers import AuthError, get_adapter
from uae_compliance.throw import fthrow

INCOMING = 'UAE Incoming E-Invoice'
# Fynamics lists a self-billed document addressed to us, i.e. one we issued as the buyer, with
# this type (live 2026-10-11; PURCHASE otherwise)
SELF_BILLING = 'SELF_BILLING'
SIAF = 'UAE Sales Invoice Additional Fields'
# PINT AE ibr-cl-01: 380/480 tax and out-of-scope invoices, 381/81 their credit notes
INVOICES = ('380', '480')
CREDIT_NOTES = ('381', '81')


def fetch_for_settings(settings) -> None:
	"""Fetch every day from the last fetched day up to today. Never raises: a
	failure is logged and the next run starts from the same day."""
	adapter = get_adapter(settings)
	# Fynamics lists our TRN as the receiver; the scheme prefix is never compared
	our_ids = {settings.trn, (settings.peppol_participant_id or '').rpartition(':')[2]} - {''}
	day = getdate(settings.incoming_fetched_upto or add_days(today(), -cint(settings.incoming_lookback_days or 2)))
	while day <= getdate(today()):
		try:
			rows, response = adapter.list_received(day.isoformat())
		except AuthError as e:
			_log(settings, adapter, e.response, error=str(e))
			return
		except requests.RequestException:
			frappe.log_error(title=f'UAE incoming fetch failed for {settings.name}', message=frappe.get_traceback())
			return
		_log(settings, adapter, response)
		for row in rows:
			# the account can hold several TRNs; take only this company's
			if (row.receiver_id or '').rpartition(':')[2] not in our_ids:
				continue
			if not frappe.db.exists(INCOMING, {'document_id': row.document_id}):
				store_incoming(settings, adapter, row)
		# per-day commit keeps what was stored if a later day fails
		frappe.db.commit()  # nosemgrep
		day = add_days(day, 1)
	settings.db_set('incoming_fetched_upto', add_days(today(), -1))


def _log(settings, adapter, response, error=None) -> None:
	if response is None:
		return
	log_exchange(
		None,
		request_type='Fetch Document',
		provider=adapter.name,
		endpoint=response.url,
		http_method='GET',
		status_code=response.status_code,
		request_payload='',
		response_payload=response.text,
		error=error,
		reference=(SETTINGS, settings.name),
	)


def store_incoming(settings, adapter, row):
	"""Store one received document and draft its Purchase Invoice."""
	raw, response = adapter.get_received(row.document_id)
	_log(settings, adapter, response)
	if not raw:
		return None
	document = adapter.parse_received(raw)
	supplier = document.supplier
	reference = document.billing_reference or frappe._dict()
	incoming = frappe.get_doc(
		{
			'doctype': INCOMING,
			'document_id': row.document_id,
			'company': settings.company,
			'sender_peppol_id': f'{supplier.scheme}:{supplier.endpoint}' if supplier.endpoint else row.sender_id,
			'receiver_peppol_id': row.receiver_id,
			'supplier_name': supplier.name,
			'supplier_trn': supplier.trn,
			'invoice_number': document.number,
			'invoice_type_code': document.type_code,
			'issue_date': document.issue_date,
			'due_date': document.due_date,
			'currency': document.currency,
			'line_extension_amount': document.line_net,
			'tax_amount': document.tax,
			'payable_amount': document.payable,
			'billing_reference_id': reference.id,
			'reason_code': document.reason,
			'payload': json.dumps(raw, indent=1),
			'print_url': document.print_url,
			'asp_status': document.asp_status,
			'reporting_status': document.reporting_status,
			'fetched_on': now_datetime(),
			'status': 'Received',
		}
	)
	try:
		incoming.insert(ignore_permissions=True)
	except frappe.DuplicateEntryError:
		return None
	if row.get('einvoice_type') == SELF_BILLING:
		_self_billed(incoming)
		return incoming
	try:
		draft_purchase_invoice(incoming, settings, document)
	except Exception as e:
		frappe.log_error(title=f'UAE draft Purchase Invoice failed for {incoming.name}')
		incoming.db_set({'status': 'Error', 'review_notes': str(e)})
		_alert(incoming, _('could not be drafted'))
	return incoming


def _self_billed(incoming):
	"""A self-billed document addressed to us is one we issued for the supplier: link it to that
	Purchase Invoice instead of drafting another one."""
	purchase_invoice = frappe.db.get_value(
		SIAF, {'document_id': incoming.document_id, 'invoice_doctype': 'Purchase Invoice'}, 'sales_invoice'
	)
	if purchase_invoice:
		incoming.db_set(
			{
				'purchase_invoice': purchase_invoice,
				'supplier': frappe.db.get_value('Purchase Invoice', purchase_invoice, 'supplier'),
				'status': 'Processed',
				'review_notes': _('Self-billed by us for the supplier as {0}').format(purchase_invoice),
			}
		)
		return
	_needs_review(
		incoming, [_('A self-billed e-invoice addressed to us that was not issued from this system: check it')]
	)


def match_supplier(party):
	"""(supplier, problem): the one enabled Supplier with this Peppol ID or TRN."""
	ids = [value for value in (party.endpoint, party.trn, f'{party.scheme}:{party.endpoint}') if value]
	matches = set()
	for field in ('uae_peppol_id', 'tax_id'):
		matches = set(frappe.get_all('Supplier', {'disabled': 0, field: ['in', ids]}, pluck='name'))
		if matches:
			break
	if len(matches) == 1:
		return matches.pop(), None
	if matches:
		return None, _('Several suppliers have TRN {0}: {1}').format(party.trn, ', '.join(sorted(matches)))
	return None, _('No supplier has TRN {0}; create one and draft the Purchase Invoice again').format(
		party.trn or party.endpoint
	)


def draft_purchase_invoice(incoming, settings, document=None):
	"""Create the draft Purchase Invoice of an incoming e-invoice. Anything that
	needs a person (unknown supplier or item, totals that differ) leaves the
	record Needs Review with the reasons."""
	document = document or get_adapter(settings).parse_received(json.loads(incoming.payload))
	if not incoming.supplier:
		incoming.supplier, problem = match_supplier(document.supplier)
		if problem:
			return _needs_review(incoming, [problem])
	if document.type_code not in INVOICES + CREDIT_NOTES:
		return _needs_review(
			incoming, [_('Type {0} e-invoices are not drafted automatically').format(document.type_code)]
		)
	existing = frappe.db.get_value(
		'Purchase Invoice',
		{'supplier': incoming.supplier, 'bill_no': document.number, 'docstatus': ['<', 2]},
		['name', 'docstatus'],
		as_dict=True,
	)
	if existing:
		incoming.purchase_invoice = existing.name
		incoming.status = 'Processed' if existing.docstatus == 1 else 'Draft Created'
		incoming.save(ignore_permissions=True)
		return existing.name

	invoice, problems = _purchase_invoice(incoming, settings, document)
	invoice.insert(ignore_permissions=True)
	sign = -1 if document.type_code in CREDIT_NOTES else 1
	# the draft is built from the lines and VAT; check them against the total the supplier declared
	declared = sign * document.tax_inclusive
	if abs(flt(invoice.grand_total) - declared) > 0.001:
		problems.append(
			_('Purchase Invoice total {0} differs from the e-invoice total {1}').format(
				flt(invoice.grand_total), declared
			)
		)
	incoming.purchase_invoice = invoice.name
	if problems:
		return _needs_review(incoming, problems)
	incoming.status = 'Draft Created'
	incoming.review_notes = ''
	incoming.save(ignore_permissions=True)
	return invoice.name


def _purchase_invoice(incoming, settings, document):
	sign = -1 if document.type_code in CREDIT_NOTES else 1
	reference = document.billing_reference or frappe._dict()
	invoice = frappe.new_doc('Purchase Invoice')
	invoice.update(
		{
			'company': incoming.company,
			'supplier': incoming.supplier,
			'bill_no': document.number,
			'bill_date': document.issue_date,
			'currency': document.currency,
			'update_stock': 0,
			# the supplier's e-invoice fixes the amount owed; ERPNext must not round it off
			'disable_rounded_total': 1,
			'uae_incoming_record': incoming.name,
			'remarks': '\n'.join(
				text for text in (document.note, reference.id and _('Ref {0}').format(reference.id)) if text
			),
		}
	)
	if document.due_date and getdate(document.due_date) >= getdate(today()):
		invoice.due_date = document.due_date
	if sign < 0:
		invoice.is_return = 1
		invoice.return_against = frappe.db.get_value(
			'Purchase Invoice',
			{'supplier': incoming.supplier, 'bill_no': reference.id, 'docstatus': 1, 'is_return': 0},
		)
	expense_account = settings.incoming_expense_account or frappe.get_cached_value(
		'Company', incoming.company, 'default_expense_account'
	)
	problems = []
	for idx, line in enumerate(document.lines, start=1):
		item_code = _match_item(incoming.supplier, line)
		if not item_code:
			problems.append(_('Line {0} ({1}): no matching item').format(idx, line.name))
		uom = uom_for_unit_code(line.unit_code)
		qty = line.qty
		# a fractional quantity of a whole-number unit cannot be saved; keep the amount
		if not qty or (uom and qty != int(qty) and frappe.db.get_value('UOM', uom, 'must_be_whole_number')):
			qty = 1
		invoice.append(
			'items',
			{
				'item_code': item_code,
				'item_name': (line.name or line.description)[:140],
				'description': line.description,
				'qty': sign * qty,
				'rate': line.net_amount / qty,
				'uom': uom,
				'conversion_factor': 1,
				'expense_account': _expense_account(item_code, incoming.company, expense_account),
			},
		)
	if document.tax:
		if settings.input_vat_account:
			invoice.append(
				'taxes',
				{
					'charge_type': 'Actual',
					'account_head': settings.input_vat_account,
					'tax_amount': sign * document.tax,
					'category': 'Total',
					'add_deduct_tax': 'Add',
					'description': ', '.join(
						f'VAT {row.category} {row.percent:g}% on {row.taxable}' for row in document.tax_subtotals
					)
					or 'VAT',
				},
			)
		else:
			problems.append(_('Set the Input VAT Account in UAE E-Invoicing Settings'))
	invoice.set_missing_values()
	return invoice, problems


def uom_for_unit_code(code: str | None) -> str | None:
	"""The ERPNext UOM for a UN/ECE Rec 20 code (the reverse of the builder's mapping), or None."""
	if not code:
		return None
	for name in (code, *(name for name, mapped in UNIT_CODES.items() if mapped == code)):
		uom = frappe.db.exists('UOM', name)
		if uom:
			return uom
	return None


def _expense_account(item_code, company, fallback):
	"""ERPNext's own order: the item's default expense account, then its item
	group's, then its brand's; the settings/company account only when none is set."""
	if not item_code:
		return fallback
	return get_default_expense_account(
		frappe._dict(expense_account=fallback),
		get_item_defaults(item_code, company),
		get_item_group_defaults(item_code, company),
		get_brand_defaults(item_code, company),
	)


def _match_item(supplier, line):
	"""The Item a supplier line refers to: supplier part number, our item code, or barcode."""
	if line.sellers_item_id:
		item = frappe.db.get_value(
			'Item Supplier', {'supplier': supplier, 'supplier_part_no': line.sellers_item_id}, 'parent'
		)
		if item:
			return item
	if line.buyers_item_id and frappe.db.exists('Item', line.buyers_item_id):
		return line.buyers_item_id
	if line.gtin:
		return frappe.db.get_value('Item Barcode', {'barcode': line.gtin}, 'parent')
	return None


def _needs_review(incoming, problems):
	alerted = incoming.status == 'Needs Review'
	incoming.status = 'Needs Review'
	incoming.review_notes = '\n'.join(problems)
	incoming.save(ignore_permissions=True)
	if not alerted:
		_alert(incoming, _('needs review'))
	return incoming.purchase_invoice


def _alert(incoming, state):
	alert(
		incoming.company,
		INCOMING,
		incoming.name,
		_('Supplier e-invoice {0} from {1} {2}').format(
			incoming.invoice_number, incoming.supplier_name or incoming.supplier_trn, state
		),
		incoming.review_notes or '',
	)


@frappe.whitelist(methods=['POST'])
def create_purchase_invoice(incoming_name: str):
	"""Desk button: (re)draft the Purchase Invoice of an incoming e-invoice."""
	incoming = frappe.get_doc(INCOMING, incoming_name)
	incoming.check_permission('write')
	frappe.has_permission('Purchase Invoice', 'create', throw=True)
	if incoming.purchase_invoice:
		return incoming.purchase_invoice
	settings = frappe.db.get_value(SETTINGS, {'company': incoming.company, 'status': 'Active'})
	if not settings:
		fthrow(_('No Active UAE E-Invoicing Settings for {0}').format(incoming.company))
	return draft_purchase_invoice(incoming, frappe.get_doc(SETTINGS, settings))


def on_submit_purchase_invoice(doc, method=None):
	if doc.get('uae_incoming_record'):
		frappe.db.set_value(INCOMING, doc.uae_incoming_record, 'status', 'Processed')


def release_purchase_invoice(doc, method=None):
	"""A cancelled or deleted draft frees the incoming e-invoice to be drafted again."""
	if doc.get('uae_incoming_record'):
		frappe.db.set_value(INCOMING, doc.uae_incoming_record, {'status': 'Received', 'purchase_invoice': None})
