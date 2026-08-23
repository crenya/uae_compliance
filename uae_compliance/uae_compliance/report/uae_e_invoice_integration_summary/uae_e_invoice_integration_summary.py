# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

import frappe
from frappe import _

from uae_compliance.uae_compliance.report.uae_e_invoice_integration_details.uae_e_invoice_integration_details import (
	get_data,
	get_pie_chart_data,
	validate_filters,
)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	validate_filters(filters)
	rows = get_data(filters)
	counts = {}
	for row in rows:
		counts[row.integration_status] = counts.get(row.integration_status, 0) + 1
	data = [{'integration_status': status, 'count': count} for status, count in sorted(counts.items())]
	columns = [
		{'fieldname': 'integration_status', 'label': _('Integration Status'), 'fieldtype': 'Data', 'width': 220},
		{'fieldname': 'count', 'label': _('Invoices'), 'fieldtype': 'Int', 'width': 120},
	]
	return columns, data, None, get_pie_chart_data(rows)
