# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Self-billing (MoF E-Invoicing Guidelines 10.3, PINT AE-SB): under an agreement with a
VAT-registered supplier, we issue its tax invoices. Such a supplier's Purchase Invoices go
through the same gate, record and ASP flow as Sales Invoices, as types 389 / 261."""

from __future__ import annotations

import frappe
from frappe.utils import cint

from uae_compliance.einvoice import sales_invoice


def is_self_billed(doc) -> bool:
	"""A Purchase Invoice we issue for the supplier, not one the supplier e-invoiced to us."""
	return not doc.get('uae_incoming_record') and bool(
		cint(frappe.db.get_value('Supplier', doc.get('supplier'), 'uae_self_billing'))
	)


def validate(doc, method=None):
	if is_self_billed(doc):
		sales_invoice.validate(doc, method)


def on_submit(doc, method=None):
	if is_self_billed(doc):
		sales_invoice.on_submit(doc, method)


def before_cancel(doc, method=None):
	sales_invoice.before_cancel(doc, method)
