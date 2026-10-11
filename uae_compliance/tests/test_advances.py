# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Advances, as the UAE Electronic Invoicing Guidelines V1.1 (Appendix 5, 17.1) set out: the
advance has its own tax invoice when it is received, and the final invoice covers only the
balance, quoting the advance invoice (IBT-025/026), with no PrepaidAmount."""

from decimal import Decimal

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt
from lxml import etree

from uae_compliance.einvoice.output_model import build_model, validate_model
from uae_compliance.einvoice.pint_ae_builder import build_invoice_xml, validate_against_xsd
from uae_compliance.tests.fixtures import ABBR, ITEM, ensure, get_settings, make_sales_invoice, make_test_masters

NS = {
	'cbc': 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2',
	'cac': 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2',
}
LINE = {'income_account': f'Sales - {ABBR}', 'cost_center': f'Main - {ABBR}'}
OTHER_CUSTOMER = '_Test UAE Other Customer'


def advance_invoice(rate=1000, status='Accepted'):
	"""The tax invoice issued when the advance was received, already e-invoiced."""
	invoice = make_sales_invoice(items=[dict(LINE, item_code=ITEM, qty=1, rate=rate, description='Advance payment')])
	invoice.db_set('uae_status', status)
	return invoice


def final_invoice(*deductions, submit=False, **overrides):
	return make_sales_invoice(
		submit=submit,
		items=[dict(LINE, item_code=ITEM, qty=1, rate=10000)],
		uae_advance_deductions=[{'advance_invoice': name, 'amount': amount} for name, amount in deductions],
		**overrides,
	)


def errors(invoice):
	return [e.split(':', 1)[0] for e in validate_model(build_model(invoice, get_settings()))]


class TestAdvances(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def test_final_invoice_charges_vat_on_the_balance_only(self):
		advance = advance_invoice()
		self.assertEqual((advance.net_total, advance.total_taxes_and_charges), (1000, 50))
		final = final_invoice((advance.name, 1000))
		# the advance comes off as the additional discount: VAT on 9,000, 9,450 due
		self.assertEqual((final.apply_discount_on, final.discount_amount), ('Net Total', 1000))
		self.assertEqual((final.net_total, final.total_taxes_and_charges, final.grand_total), (9000, 450, 9450))
		self.assertEqual(errors(final), [])

	def test_final_e_invoice_quotes_the_advance_and_has_no_prepaid_amount(self):
		advance = advance_invoice()
		final = final_invoice((advance.name, 1000))
		xml = build_invoice_xml(build_model(final, get_settings()))
		self.assertEqual(validate_against_xsd(xml), [])
		root = etree.fromstring(xml.encode())
		reference = root.find('cac:BillingReference/cac:InvoiceDocumentReference', NS)
		self.assertEqual(
			(reference.findtext('cbc:ID', namespaces=NS), reference.findtext('cbc:IssueDate', namespaces=NS)),
			(advance.name, str(advance.posting_date)),
		)
		allowance = root.find('cac:AllowanceCharge', NS)
		self.assertEqual(allowance.findtext('cbc:Amount', namespaces=NS), '1000.00')
		self.assertIn(advance.name, allowance.findtext('cbc:AllowanceChargeReason', namespaces=NS))
		self.assertIn(advance.name, root.findtext('cbc:Note', namespaces=NS))
		totals = root.find('cac:LegalMonetaryTotal', NS)
		self.assertEqual(
			[
				totals.findtext(f'cbc:{tag}', namespaces=NS)
				for tag in ('TaxExclusiveAmount', 'TaxInclusiveAmount', 'PayableAmount')
			],
			['9000.00', '9450.00', '9450.00'],
		)
		self.assertIsNone(totals.find('cbc:PrepaidAmount', NS))
		self.assertEqual(root.findtext('cac:TaxTotal/cbc:TaxAmount', namespaces=NS), '450.00')

	def test_advance_must_be_an_e_invoiced_invoice_of_the_same_customer(self):
		draft = make_sales_invoice(submit=False, items=[dict(LINE, item_code=ITEM, qty=1, rate=1000)])
		self.assertIn('UAE-ADVANCE', errors(final_invoice((draft.name, 1000))))
		# a draft is not a tax invoice even with an e-invoice status on it
		draft.db_set('uae_status', 'Accepted')
		self.assertIn('UAE-ADVANCE', errors(final_invoice((draft.name, 1000))))
		self.assertIn('UAE-ADVANCE', errors(final_invoice((advance_invoice(status='Rejected').name, 1000))))
		ensure(
			'Customer',
			OTHER_CUSTOMER,
			dict(
				frappe.get_doc('Customer', '_Test UAE Customer').as_dict(no_default_fields=True),
				customer_name=OTHER_CUSTOMER,
				doctype='Customer',
			),
		)
		other = make_sales_invoice(
			customer=OTHER_CUSTOMER, customer_address=None, items=[dict(LINE, item_code=ITEM, qty=1, rate=1000)]
		)
		other.db_set('uae_status', 'Accepted')
		self.assertIn('UAE-ADVANCE', errors(final_invoice((other.name, 1000))))

	def test_an_advance_is_not_deducted_beyond_its_amount(self):
		advance = advance_invoice()
		self.assertIn('UAE-ADVANCE', errors(final_invoice((advance.name, 1200))))
		final_invoice((advance.name, 600), submit=True)
		self.assertEqual(errors(final_invoice((advance.name, 400))), [])
		self.assertIn('UAE-ADVANCE', errors(final_invoice((advance.name, 500))))

	def test_a_final_invoice_with_an_advance_has_one_vat_category(self):
		"""ERPNext spreads the discount over every line, which would move part of a standard-rated
		advance onto zero-rated lines; such an invoice is refused."""
		zero_item = '_Test UAE Zero Service'
		ensure(
			'Item',
			zero_item,
			dict(
				frappe.get_doc('Item', ITEM).as_dict(no_default_fields=True),
				item_code=zero_item,
				item_name=zero_item,
				doctype='Item',
			),
		)
		advance = advance_invoice()
		final = make_sales_invoice(
			submit=False,
			items=[
				dict(LINE, item_code=ITEM, qty=1, rate=6000),
				dict(LINE, item_code=zero_item, qty=1, rate=4000, uae_vat_category='Zero Rated (Z)'),
			],
			uae_advance_deductions=[{'advance_invoice': advance.name, 'amount': 1000}],
		)
		self.assertIn('UAE-ADVANCE', errors(final))

	def test_invoices_without_advances_are_unchanged(self):
		plain = make_sales_invoice(submit=False)
		self.assertEqual((flt(plain.discount_amount), plain.total_taxes_and_charges), (0, 10))
		model = build_model(plain, get_settings())
		self.assertEqual(model.advance_references, ())
		self.assertEqual(model.allowance_total_amount, Decimal('0'))
