# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Records made before self-billing all belong to Sales Invoices."""

import frappe


def execute():
	frappe.db.sql(
		"""update `tabUAE Sales Invoice Additional Fields`
		set invoice_doctype = 'Sales Invoice' where ifnull(invoice_doctype, '') = ''"""
	)
