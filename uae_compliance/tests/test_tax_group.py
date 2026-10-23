# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Ministerial Decision No. 197 of 2026: business transactions between members of the same Tax
Group are Excluded Transactions for 24 months from 1 January 2027. A Tax Group is registered
as a single Taxable Person (FDL 8/2017 Art. 1, 14), so its members share the group's TRN."""

import frappe
from frappe.tests.utils import FrappeTestCase

from uae_compliance.einvoice.exclusions import EXCLUDED_STATUS, tax_group_excluded
from uae_compliance.tests.fixtures import (
	CUSTOMER,
	OTHER_CUSTOMER,
	SELLER_TRN,
	get_settings,
	make_sales_invoice,
	make_test_masters,
)

SIAF = 'UAE Sales Invoice Additional Fields'


class TestTaxGroupExclusion(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()
		for year in ('2027', '2028', '2029'):
			if not frappe.db.exists('Fiscal Year', {'year_start_date': f'{year}-01-01'}):
				frappe.get_doc(
					{
						'doctype': 'Fiscal Year',
						'year': year,
						'year_start_date': f'{year}-01-01',
						'year_end_date': f'{year}-12-31',
					}
				).insert(ignore_permissions=True)

	def change(self, doctype, name, field, value):
		old = frappe.db.get_value(doctype, name, field)
		frappe.db.set_value(doctype, name, field, value)
		self.addCleanup(frappe.db.set_value, doctype, name, field, old)

	def invoice(self, date, **overrides):
		return make_sales_invoice(posting_date=date, due_date=date, **overrides)

	def test_intra_group_sale_in_the_window_is_not_e_invoiced(self):
		self.change('Customer', CUSTOMER, 'uae_tax_group_member', 1)
		invoice = self.invoice('2027-03-01').reload()
		self.assertEqual((invoice.uae_status, invoice.uae_record), (EXCLUDED_STATUS, None))
		self.assertFalse(frappe.db.exists(SIAF, {'sales_invoice': invoice.name}))

	def test_the_window_is_1_january_2027_to_31_december_2028(self):
		self.change('Customer', CUSTOMER, 'uae_tax_group_member', 1)
		settings = get_settings()
		for date, excluded in (
			('2026-12-31', False),
			('2027-01-01', True),
			('2028-12-31', True),
			('2029-01-01', False),
		):
			draft = make_sales_invoice(submit=False, posting_date=date, due_date=date)
			self.assertEqual(tax_group_excluded(draft, settings), excluded, date)
		# outside the window the sale is e-invoiced as usual
		after = self.invoice('2029-01-01').reload()
		self.assertTrue(after.uae_record)
		self.assertNotEqual(after.uae_status, EXCLUDED_STATUS)

	def test_a_buyer_with_the_group_trn_is_a_member(self):
		self.change('Customer', OTHER_CUSTOMER, 'tax_id', SELLER_TRN)
		draft = make_sales_invoice(
			submit=False,
			customer=OTHER_CUSTOMER,
			customer_address=None,
			posting_date='2027-06-01',
			due_date='2027-06-01',
		)
		self.assertTrue(tax_group_excluded(draft, get_settings()))
		# any other buyer is not
		plain = make_sales_invoice(submit=False, posting_date='2027-06-01', due_date='2027-06-01')
		self.assertFalse(tax_group_excluded(plain, get_settings()))

	def test_the_gate_does_not_stop_an_excluded_sale(self):
		"""An Excluded Transaction is not e-invoiced, so the PINT AE rules do not apply to it."""
		self.change('Customer', CUSTOMER, 'uae_tax_group_member', 1)
		self.change('Customer', CUSTOMER, 'uae_legal_registration_authority', '')
		invoice = self.invoice('2027-03-01')
		self.assertEqual(invoice.docstatus, 1)
		self.assertEqual(invoice.reload().uae_status, EXCLUDED_STATUS)

	def test_a_self_billed_purchase_from_a_group_member_is_not_e_invoiced(self):
		from uae_compliance.tests.test_self_billing import SUPPLIER, TestSelfBilling, make_purchase_invoice

		TestSelfBilling.setUpClass()
		self.change('Supplier', SUPPLIER, 'uae_tax_group_member', 1)
		bill = make_purchase_invoice(
			submit=True, bill_no='SB-GROUP-1', posting_date='2027-03-01', due_date='2027-03-01'
		)
		bill.reload()
		self.assertEqual((bill.uae_status, bill.uae_record), (EXCLUDED_STATUS, None))
