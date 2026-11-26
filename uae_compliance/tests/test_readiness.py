# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""UAE E-Invoicing Readiness lists what would stop a company's e-invoices before go-live."""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from uae_compliance.tests.fixtures import COMPANY, CUSTOMER, ITEM, make_test_masters
from uae_compliance.uae_compliance.report.uae_e_invoicing_readiness.uae_e_invoicing_readiness import execute

SCHEDULER = (
	'uae_compliance.uae_compliance.report.uae_e_invoicing_readiness.uae_e_invoicing_readiness.is_scheduler_disabled'
)


class TestReadiness(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def problems(self, document=None):
		with patch(SCHEDULER, return_value=False):
			rows = execute({'company': COMPANY})[1]
		return [row.problem for row in rows if document is None or row.document == document]

	def change(self, doctype, name, field, value):
		old = frappe.db.get_value(doctype, name, field)
		frappe.db.set_value(doctype, name, field, value)
		self.addCleanup(frappe.db.set_value, doctype, name, field, old)
		frappe.clear_document_cache(doctype, name)

	def has(self, problems, rule):
		return bool([p for p in problems if p.startswith(rule)])

	def test_complete_test_company_only_needs_production(self):
		# customers are not per company: leave out ERPNext's own test customers, which the
		# Frappe 16 test runner creates without a TRN
		with patch(SCHEDULER, return_value=False):
			rows = execute({'company': COMPANY})[1]
		ours = [
			row.problem for row in rows if row.document_type != 'Customer' or str(row.document).startswith('_Test UAE')
		]
		self.assertEqual([p for p in ours if not p.startswith('Environment is')], [])

	def test_settings_gaps(self):
		settings = frappe.db.get_value('UAE E-Invoicing Settings', {'company': COMPANY, 'status': 'Active'})
		self.change('UAE E-Invoicing Settings', settings, 'legal_registration_authority', '')
		self.change('UAE E-Invoicing Settings', settings, 'payee_account_id', '')
		problems = self.problems(settings)
		self.assertTrue(self.has(problems, 'IBR-172-AE'))
		self.assertTrue(self.has(problems, 'IBR-192-AE'))

	def test_company_address_needs_emirate(self):
		self.change('Address', f'{COMPANY}-Billing', 'uae_emirate', '')
		self.assertTrue(self.has(self.problems(), 'IBR-143-AE'))

	def test_customer_gaps(self):
		self.change('Customer', CUSTOMER, 'uae_legal_registration_authority', '')
		self.assertTrue(self.has(self.problems(CUSTOMER), 'IBR-101-AE'))
		self.change('Customer', CUSTOMER, 'tax_id', '')
		self.change('Customer', CUSTOMER, 'uae_peppol_id', '')
		self.assertTrue(self.has(self.problems(CUSTOMER), 'IBR-BUYER-ID'))
		# a buyer not subject to UAE e-invoicing is reported with 9900000098 and needs neither
		self.change('Customer', CUSTOMER, 'uae_not_subject_to_einvoicing', 1)
		self.assertFalse(self.has(self.problems(CUSTOMER), 'IBR-BUYER-ID'))

	def test_item_codes(self):
		# PINT AE 1.0.5: a service needs no SAC code, an item of type Both needs the HS code only
		self.change('Item', ITEM, 'uae_sac_code', '')
		self.assertFalse(self.has(self.problems(ITEM), 'IBR-ITEM-TYPE'))
		self.change('Item', ITEM, 'uae_item_type_code', 'B')
		self.change('Item', ITEM, 'uae_hs_code', '')
		self.assertEqual(self.problems(ITEM), ['IBR-ITEM-TYPE: items of type Both need an HS code'])
		self.change('Item', ITEM, 'uae_item_type_code', 'G')
		self.assertEqual(self.problems(ITEM), ['IBR-ITEM-TYPE: goods need an HS code'])

	def test_company_without_settings(self):
		other = frappe.db.get_value('Company', {'name': ['!=', COMPANY]})
		rows = execute({'company': other})[1]
		self.assertEqual(
			[row.problem for row in rows], ['Create an Active UAE E-Invoicing Settings record for this company']
		)
