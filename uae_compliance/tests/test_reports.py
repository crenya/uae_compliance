# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

import frappe
from frappe.tests.utils import FrappeTestCase

from uae_compliance.tests.fixtures import COMPANY, make_sales_invoice, make_test_masters
from uae_compliance.uae_compliance.report.uae_e_invoice_integration_details import (
	uae_e_invoice_integration_details as details,
)
from uae_compliance.uae_compliance.report.uae_e_invoice_integration_summary import (
	uae_e_invoice_integration_summary as summary,
)


class TestReports(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def filters(self, **kw):
		f = {'company': COMPANY, 'from_date': '2026-08-01', 'to_date': '2026-08-31'}
		f.update(kw)
		return f

	def test_details_lists_latest_records(self):
		si = make_sales_invoice()
		_columns, data, _, chart, report_summary = details.execute(self.filters())
		rows = [r for r in data if r.sales_invoice == si.name]
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0].integration_status, 'Ready For Batch')
		self.assertEqual(rows[0].grand_total, 210)
		self.assertIn('Ready For Batch', chart['data']['labels'])
		self.assertEqual(report_summary[0]['value'], len(data))

	def test_status_filter(self):
		make_sales_invoice()
		_, data, _, _, _ = details.execute(self.filters(integration_status='Accepted'))
		self.assertTrue(all(r.integration_status == 'Accepted' for r in data))

	def test_summary_counts(self):
		make_sales_invoice()
		_, data, _, chart = summary.execute(self.filters())
		ready = next(r for r in data if r['integration_status'] == 'Ready For Batch')
		self.assertGreaterEqual(ready['count'], 1)
		self.assertEqual(sum(chart['data']['datasets'][0]['values']), sum(r['count'] for r in data))

	def test_inverted_dates_rejected(self):
		self.assertRaises(frappe.ValidationError, details.execute, self.filters(from_date='2026-09-01'))
		self.assertRaises(frappe.ValidationError, summary.execute, self.filters(from_date='2026-09-01'))
