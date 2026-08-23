# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe import _
from frappe.query_builder import Order
from frappe.utils import getdate

from uae_compliance.throw import fthrow

STATUS_COLORS = {
	'Accepted': '#29CD42',
	'Accepted with warnings': '#e0b165',
	'Rejected': '#db1d1d',
	'Failed': '#db1d1d',
	'Resend': '#4F9DD9',
	'Submitted': '#7c7bad',
	'Ready For Batch': '#b3b1b1',
}


def execute(filters=None):
	filters = frappe._dict(filters or {})
	validate_filters(filters)
	data = get_data(filters)
	return get_columns(), data, None, get_pie_chart_data(data), get_summary(data)


def validate_filters(filters):
	if filters.get('from_date') and filters.get('to_date') and getdate(filters.from_date) > getdate(filters.to_date):
		fthrow(_('From Date cannot be after To Date'))


def get_columns():
	return [
		{'fieldname': 'sales_invoice', 'label': _('Sales Invoice'), 'fieldtype': 'Link', 'options': 'Sales Invoice', 'width': 180},
		{'fieldname': 'posting_date', 'label': _('Posting Date'), 'fieldtype': 'Date', 'width': 110},
		{'fieldname': 'customer', 'label': _('Customer'), 'fieldtype': 'Link', 'options': 'Customer', 'width': 180},
		{'fieldname': 'grand_total', 'label': _('Grand Total'), 'fieldtype': 'Currency', 'options': 'currency', 'width': 120},
		{'fieldname': 'currency', 'label': _('Currency'), 'fieldtype': 'Link', 'options': 'Currency', 'width': 80, 'hidden': 1},
		{'fieldname': 'integration_status', 'label': _('Integration Status'), 'fieldtype': 'Data', 'width': 160},
		{'fieldname': 'document_id', 'label': _('ASP Document ID'), 'fieldtype': 'Data', 'width': 200},
		{'fieldname': 'last_attempt', 'label': _('Last Attempt'), 'fieldtype': 'Datetime', 'width': 160},
		{'fieldname': 'siaf', 'label': _('E-Invoice Record'), 'fieldtype': 'Link', 'options': 'UAE Sales Invoice Additional Fields', 'width': 220},
	]


def get_data(filters):
	siaf = frappe.qb.DocType('UAE Sales Invoice Additional Fields')
	si = frappe.qb.DocType('Sales Invoice')
	query = (
		frappe.qb.from_(siaf)
		.join(si)
		.on(si.name == siaf.sales_invoice)
		.select(
			siaf.sales_invoice, si.posting_date, si.customer, si.grand_total, si.currency,
			siaf.integration_status, siaf.document_id, siaf.last_attempt, siaf.name.as_('siaf'),
		)
		.where((siaf.is_latest == 1) & (siaf.docstatus < 2))
		.orderby(si.posting_date, order=Order.desc)
	)
	if filters.get('company'):
		query = query.where(si.company == filters.company)
	if filters.get('from_date'):
		query = query.where(si.posting_date >= filters.from_date)
	if filters.get('to_date'):
		query = query.where(si.posting_date <= filters.to_date)
	if filters.get('integration_status'):
		query = query.where(siaf.integration_status == filters.integration_status)
	return query.run(as_dict=True)


def get_pie_chart_data(data):
	counts: dict[str, int] = {}
	for row in data:
		counts[row.integration_status] = counts.get(row.integration_status, 0) + 1
	labels = list(counts)
	return {
		'data': {'labels': labels, 'datasets': [{'values': [counts[label] for label in labels]}]},
		'type': 'pie',
		'colors': [STATUS_COLORS.get(label, '#999999') for label in labels],
	}


def get_summary(data):
	return [{'value': len(data), 'label': _('Number of records'), 'datatype': 'Int', 'indicator': 'Blue'}]
