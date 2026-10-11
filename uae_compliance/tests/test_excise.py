# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Excise goods: the excise is part of the value VAT is charged on (FDL 8/2017 Art. 34; FTA
Excise Tax guide 3.5). PINT AE has no excise element or tax scheme (ibr-133-ae), so the excise
is a charge on its line, inside the line net amount (ibr-147-ae)."""

import frappe
from frappe.tests.utils import FrappeTestCase
from lxml import etree

from uae_compliance.einvoice.output_model import build_model, q2, validate_model
from uae_compliance.einvoice.pint_ae_builder import build_invoice_xml, validate_against_xsd
from uae_compliance.tests.fixtures import ABBR, COMPANY, ensure, get_settings, make_sales_invoice, make_test_masters

NS = {
	'cbc': 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2',
	'cac': 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2',
}
EXCISE_ACCOUNT = f'Excise Tax - {ABBR}'
VAT_ACCOUNT = f'VAT 5% - {ABBR}'


def excise_invoice(rate=50):
	"""2 x 100 with excise at `rate`% and VAT on the price with excise, as ERPNext is set up for it."""
	return make_sales_invoice(
		submit=False,
		taxes=[
			{'charge_type': 'On Net Total', 'account_head': EXCISE_ACCOUNT, 'description': 'Excise', 'rate': rate},
			{
				'charge_type': 'On Previous Row Total',
				'row_id': 1,
				'account_head': VAT_ACCOUNT,
				'description': 'VAT 5%',
				'rate': 5,
			},
		],
	)


class TestExcise(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()
		ensure(
			'Account',
			EXCISE_ACCOUNT,
			{
				'doctype': 'Account',
				'account_name': 'Excise Tax',
				'parent_account': f'Duties and Taxes - {ABBR}',
				'company': COMPANY,
				'account_type': 'Tax',
			},
		)

	def setUp(self):
		settings = get_settings()
		self.addCleanup(frappe.db.set_value, settings.doctype, settings.name, 'excise_account', settings.excise_account)
		frappe.db.set_value(settings.doctype, settings.name, 'excise_account', EXCISE_ACCOUNT)

	def test_vat_is_charged_on_the_price_with_excise(self):
		invoice = excise_invoice()
		self.assertEqual((invoice.net_total, invoice.total_taxes_and_charges, invoice.grand_total), (200, 115, 315))
		model = build_model(invoice, get_settings())
		self.assertEqual(validate_model(model), [])
		line = model.lines[0]
		self.assertEqual((line.net_amount, line.excise, line.vat_rate, line.tax_amount), (q2(200), q2(100), 5, q2(15)))
		self.assertEqual(
			(model.line_extension_amount, model.tax_exclusive_amount, model.tax_amount, model.tax_inclusive_amount),
			(q2(300), q2(300), q2(15), q2(315)),
		)
		self.assertEqual(model.payable_amount, q2(invoice.grand_total))
		# the VAT breakdown is taxed on the price with excise (aligned-ibrp-s-08)
		self.assertEqual([(t.taxable_amount, t.tax_amount) for t in model.tax_subtotals], [(q2(300), q2(15))])

	def test_excise_is_a_charge_on_its_line(self):
		xml = build_invoice_xml(build_model(excise_invoice(rate=100), get_settings()))
		self.assertEqual(validate_against_xsd(xml), [])
		line = etree.fromstring(xml.encode()).find('cac:InvoiceLine', NS)
		charge = line.find('cac:AllowanceCharge', NS)
		self.assertEqual(
			[
				charge.findtext(f'cbc:{tag}', namespaces=NS)
				for tag in ('ChargeIndicator', 'AllowanceChargeReason', 'Amount')
			],
			['true', 'Excise Tax', '200.00'],
		)
		# net = quantity x net price + line charges (ibr-147-ae)
		self.assertEqual(line.findtext('cbc:LineExtensionAmount', namespaces=NS), '400.00')
		self.assertEqual(line.findtext('cac:Price/cbc:PriceAmount', namespaces=NS), '100.00')
		self.assertEqual(line.findtext('cac:ItemPriceExtension/cbc:Amount', namespaces=NS), '400.00')
		self.assertEqual(line.findtext('cac:ItemPriceExtension/cac:TaxTotal/cbc:TaxAmount', namespaces=NS), '20.00')

	def test_an_excise_row_is_not_taken_for_the_vat_rate(self):
		"""Without the Excise Tax Account an excise row looks like VAT at 50%: the gate stops it,
		as a standard-rated line must be at 5.00 (ibr-190-ae)."""
		settings = get_settings()
		frappe.db.set_value(settings.doctype, settings.name, 'excise_account', None)
		self.assertIn(
			'IBR-190-AE', [e.split(':', 1)[0] for e in validate_model(build_model(excise_invoice(), get_settings()))]
		)

	def test_invoices_without_excise_are_unchanged(self):
		model = build_model(make_sales_invoice(submit=False), get_settings())
		self.assertEqual(
			(model.lines[0].excise, model.tax_exclusive_amount, model.tax_amount), (q2(0), q2(200), q2(10))
		)
		root = etree.fromstring(build_invoice_xml(model).encode())
		self.assertIsNone(root.find('cac:InvoiceLine/cac:AllowanceCharge', NS))
