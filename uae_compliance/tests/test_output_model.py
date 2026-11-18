# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

import dataclasses
from decimal import Decimal

import frappe
from frappe.tests.utils import FrappeTestCase

from uae_compliance.einvoice.output_model import build_model, category_code, peppol_endpoint, q2, validate_model
from uae_compliance.tests.fixtures import (
	ABBR,
	BUYER_TRN,
	COMPANY,
	CUSTOMER,
	ITEM,
	SELLER_TRN,
	get_settings,
	make_sales_invoice,
	make_test_masters,
)

GTIN = '4006381333931'
RETURN_ITEMS = [
	{'item_code': ITEM, 'qty': -1, 'rate': 100, 'income_account': f'Sales - {ABBR}', 'cost_center': f'Main - {ABBR}'}
]


def rules(model):
	return [e.split(':', 1)[0] for e in validate_model(model)]


class TestOutputModel(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def test_q2_half_up(self):
		self.assertEqual(q2('2.345'), Decimal('2.35'))
		self.assertEqual(q2(0.125), Decimal('0.13'))
		self.assertEqual(q2(None), Decimal('0.00'))

	def test_category_code(self):
		self.assertEqual(category_code('Reverse Charge (AE)'), 'AE')
		self.assertEqual(category_code('Standard (S)'), 'S')
		self.assertEqual(category_code(None), 'S')

	def test_standard_invoice_model(self):
		si = make_sales_invoice(submit=False)
		m = build_model(si, get_settings())
		self.assertEqual(m.invoice_type_code, '380')
		self.assertEqual(m.profile_execution_id, '00000000')
		self.assertEqual(m.currency, 'AED')
		self.assertIsNone(m.exchange_rate)
		self.assertEqual(m.seller.trn, SELLER_TRN)
		self.assertEqual(m.seller.peppol_id, f'0235:{SELLER_TRN[:10]}')
		self.assertEqual(m.buyer.trn, BUYER_TRN)
		self.assertEqual(m.buyer.address.emirate, 'DXB')
		self.assertEqual(m.buyer.address.country_code, 'AE')
		self.assertEqual(m.buyer.legal_registration_type, 'TL')
		self.assertEqual(len(m.lines), 1)
		self.assertEqual(m.lines[0].net_amount, Decimal('200.00'))
		self.assertEqual(m.lines[0].tax_amount, Decimal('10.00'))
		self.assertEqual(m.lines[0].sac_code, '998313')
		self.assertEqual(m.line_extension_amount, Decimal('200.00'))
		self.assertEqual(m.tax_amount, Decimal('10.00'))
		self.assertEqual(m.tax_inclusive_amount, Decimal('210.00'))
		self.assertEqual(m.payable_amount, Decimal('210.00'))
		self.assertEqual((m.tax_subtotals[0].category, m.tax_subtotals[0].rate), ('S', Decimal('5')))
		self.assertEqual(validate_model(m), [])

	def test_payable_follows_erpnext_rounding_both_ways(self):
		"""210.40 rounds down to 210 and 210.80 up to 211; a credit note mirrors its invoice."""
		for rate, payable, rounding in (('100.19', '210.00', '-0.40'), ('100.38', '211.00', '0.20')):
			for qty, extra in (
				(2, {}),
				(-2, {'is_return': 1, 'uae_credit_note_reason_code': 'DL8.61.1.D - Goods or consideration returned'}),
			):
				si = make_sales_invoice(
					submit=False,
					disable_rounded_total=0,
					items=[
						{
							'item_code': ITEM,
							'qty': qty,
							'rate': float(rate),
							'income_account': f'Sales - {ABBR}',
							'cost_center': f'Main - {ABBR}',
						}
					],
					**extra,
				)
				m = build_model(si, get_settings())
				self.assertEqual((m.payable_amount, m.rounding_amount), (q2(payable), q2(rounding)), (rate, qty))
				self.assertEqual(m.payable_amount, q2(abs(si.rounded_total)), (rate, qty))

	def test_reverse_charge_forces_zero_tax(self):
		si = make_sales_invoice(submit=False, uae_vat_category='Reverse Charge (AE)', uae_rcm_nature_code='DL8.48.8.2')
		si.items[0].barcode = GTIN
		m = build_model(si, get_settings())
		self.assertEqual(m.lines[0].vat_category, 'AE')
		self.assertEqual(m.tax_amount, Decimal('0.00'))
		self.assertEqual(m.tax_subtotals[0].tax_amount, Decimal('0.00'))
		self.assertEqual(validate_model(m), [])

	def test_reverse_charge_needs_nature_code(self):
		si = make_sales_invoice(submit=False, uae_vat_category='Reverse Charge (AE)')
		self.assertIn('IBR-166-AE', rules(build_model(si, get_settings())))

	def test_line_category_overrides_header(self):
		items = [dict(RETURN_ITEMS[0], qty=1, uae_vat_category='Zero Rated (Z)')]
		si = make_sales_invoice(submit=False, items=items)
		m = build_model(si, get_settings())
		self.assertEqual(m.lines[0].vat_category, 'Z')
		self.assertEqual(m.tax_amount, Decimal('0.00'))

	def test_credit_note_needs_reason(self):
		si = make_sales_invoice(submit=False, is_return=1, items=RETURN_ITEMS)
		m = build_model(si, get_settings())
		self.assertEqual(m.invoice_type_code, '381')
		self.assertIn('IBR-CN-REASON', rules(m))
		si = make_sales_invoice(
			submit=False,
			is_return=1,
			items=RETURN_ITEMS,
			uae_credit_note_reason_code='DL8.61.1.D - Goods or consideration returned',
		)
		self.assertNotIn('IBR-CN-REASON', rules(build_model(si, get_settings())))

	def test_exempt_needs_reason(self):
		si = make_sales_invoice(submit=False, uae_vat_category='Exempt (E)')
		self.assertIn('IBR-167-AE', rules(build_model(si, get_settings())))
		# only the PINT AE exemption codes (Aligned-TaxExemptionCodes DL8.46.1-4)
		si = make_sales_invoice(submit=False, uae_vat_category='Exempt (E)', uae_vat_exemption_reason_code='VATEX-AE-1')
		self.assertIn('IBR-167-AE', rules(build_model(si, get_settings())))
		si = make_sales_invoice(submit=False, uae_vat_category='Exempt (E)', uae_vat_exemption_reason_code='DL8.46.2')
		self.assertNotIn('IBR-167-AE', rules(build_model(si, get_settings())))
		# a value typed as 'CODE - description' reports the code
		si.uae_vat_exemption_reason_code = 'DL8.46.2 - Residential units'
		self.assertEqual(build_model(si, get_settings()).lines[0].exemption_reason_code, 'DL8.46.2')

	def test_exempt_only_invoice_is_a_commercial_invoice(self):
		"""A 380 must not hold only exempt / out-of-scope lines (ibr-151-ae): such an invoice is 480."""
		si = make_sales_invoice(submit=False, uae_vat_category='Exempt (E)', uae_vat_exemption_reason_code='DL8.46.2')
		self.assertEqual(build_model(si, get_settings()).invoice_type_code, '480')
		si = make_sales_invoice(submit=False, uae_vat_category='Zero Rated (Z)')
		self.assertEqual(build_model(si, get_settings()).invoice_type_code, '380')

	def test_reverse_charge_needs_goods_type_gtin_and_buyer_trn(self):
		"""Reverse charge (Art. 48): goods type from the RCM list (ibr-006/166-ae), a GTIN (ibr-174-ae)."""
		si = make_sales_invoice(submit=False, uae_vat_category='Reverse Charge (AE)', uae_rcm_nature_code='RC01')
		found = rules(build_model(si, get_settings()))
		self.assertIn('IBR-006-AE', found)
		self.assertIn('IBR-174-AE', found)
		si.uae_rcm_nature_code = 'DL8.48.1.1'
		self.assertIn('IBR-006-AE', rules(build_model(si, get_settings())))
		si.uae_rcm_nature_code = 'DL8.48.8.1'
		si.items[0].barcode = GTIN
		self.assertEqual(validate_model(build_model(si, get_settings())), [])
		# PINT AE 1.0.5 (Change 7): metal scrap trading
		si.uae_rcm_nature_code = 'DL8.48.8.3'
		self.assertEqual(validate_model(build_model(si, get_settings())), [])

	def test_out_of_scope_type_codes(self):
		si = make_sales_invoice(submit=False, uae_vat_category='Out of Scope (O)')
		self.assertEqual(build_model(si, get_settings()).invoice_type_code, '480')
		si = make_sales_invoice(
			submit=False,
			uae_vat_category='Out of Scope (O)',
			is_return=1,
			items=RETURN_ITEMS,
			uae_credit_note_reason_code='DL8.61.1.D - Goods or consideration returned',
		)
		self.assertEqual(build_model(si, get_settings()).invoice_type_code, '81')

	def test_transaction_flags(self):
		si = make_sales_invoice(submit=False, uae_transaction_free_trade_zone=1, uae_transaction_export=1)
		self.assertEqual(build_model(si, get_settings()).profile_execution_id, '10000001')

	def test_foreign_currency_exchange_rate(self):
		si = make_sales_invoice(
			submit=False,
			currency='USD',
			conversion_rate=3.6725,
			debit_to=f'Debtors USD - {ABBR}',
			price_list_currency='USD',
		)
		m = build_model(si, get_settings())
		self.assertEqual(m.exchange_rate, Decimal('3.672500'))
		self.assertNotIn('IBR-159-AE', rules(m))
		# a rate of zero cannot convert to AED (ibr-159-ae)
		self.assertIn('IBR-159-AE', rules(dataclasses.replace(m, exchange_rate=Decimal('0'))))

	def test_missing_buyer_ids_flagged(self):
		si = make_sales_invoice(submit=False)
		frappe.db.set_value('Customer', si.customer, {'tax_id': '', 'uae_peppol_id': ''})
		si.tax_id = ''  # the invoice snapshot of the TRN is authoritative; clear it too
		try:
			self.assertIn('IBR-BUYER-ID', rules(build_model(si, get_settings())))
		finally:
			frappe.db.set_value('Customer', si.customer, {'tax_id': BUYER_TRN, 'uae_peppol_id': f'0235:{BUYER_TRN}'})

	def test_missing_emirate_flagged(self):
		si = make_sales_invoice(submit=False)
		frappe.db.set_value('Address', si.customer_address, 'uae_emirate', '')
		try:
			self.assertIn('IBR-EMIRATE', rules(build_model(si, get_settings())))
		finally:
			frappe.db.set_value('Address', si.customer_address, 'uae_emirate', 'DXB')

	def test_item_type_needs_code(self):
		si = make_sales_invoice(submit=False)
		sac = frappe.db.get_value('Item', ITEM, 'uae_sac_code')
		try:
			frappe.db.set_value('Item', ITEM, {'uae_item_type_code': 'G', 'uae_hs_code': ''})
			self.assertIn('IBR-ITEM-TYPE', rules(build_model(si, get_settings())))
			# PINT AE 1.0.5 (Change 6): no SAC code needed; Both needs the HS code (ibr-186-ae)
			frappe.db.set_value('Item', ITEM, {'uae_item_type_code': 'S', 'uae_sac_code': ''})
			self.assertNotIn('IBR-ITEM-TYPE', rules(build_model(si, get_settings())))
			frappe.db.set_value('Item', ITEM, 'uae_item_type_code', 'B')
			self.assertIn('IBR-ITEM-TYPE', rules(build_model(si, get_settings())))
			frappe.db.set_value('Item', ITEM, 'uae_hs_code', '8471.30')
			self.assertNotIn('IBR-ITEM-TYPE', rules(build_model(si, get_settings())))
		finally:
			frappe.db.set_value('Item', ITEM, {'uae_item_type_code': 'S', 'uae_hs_code': '', 'uae_sac_code': sac})

	def test_peppol_endpoint_is_the_tin(self):
		# Fynamics' PINT AE samples: EndpointID 0235 + 10-digit TIN, CompanyID the 15-digit TRN
		self.assertEqual(peppol_endpoint('0235:138000000000003', ''), '0235:1380000000')
		self.assertEqual(peppol_endpoint('0235:1380000000', '138000000000003'), '0235:1380000000')
		self.assertEqual(peppol_endpoint('', '139000000000003'), '0235:1390000000')
		self.assertEqual(peppol_endpoint('139000000000003', ''), '0235:1390000000')
		self.assertEqual(peppol_endpoint('0088:5790000435968', ''), '0088:5790000435968')
		self.assertEqual(peppol_endpoint('', ''), '')
		# a scheme without an identifier falls back to the TRN, never '0235:0235'
		self.assertEqual(peppol_endpoint('0235:', '139000000000003'), '0235:1390000000')
		self.assertEqual(peppol_endpoint('0235:', ''), '')

	def test_trade_licence_authority_and_payee_iban_are_required(self):
		settings = get_settings()
		settings.legal_registration_authority = ''
		settings.payee_account_id = ''
		errors = validate_model(build_model(make_sales_invoice(submit=False), settings))
		self.assertTrue([e for e in errors if e.startswith('IBR-172-AE')])
		self.assertTrue([e for e in errors if e.startswith('IBR-192-AE')])
		frappe.db.set_value('Customer', CUSTOMER, 'uae_legal_registration_authority', '')
		self.addCleanup(frappe.db.set_value, 'Customer', CUSTOMER, 'uae_legal_registration_authority', 'DED')
		errors = validate_model(build_model(make_sales_invoice(submit=False), get_settings()))
		self.assertEqual([e[:10] for e in errors], ['IBR-101-AE'])

	def test_seller_address_is_required(self):
		frappe.db.set_value('Address', f'{COMPANY}-Billing', 'uae_emirate', '')
		self.addCleanup(frappe.db.set_value, 'Address', f'{COMPANY}-Billing', 'uae_emirate', 'DXB')
		errors = validate_model(build_model(make_sales_invoice(submit=False), get_settings()))
		self.assertTrue([e for e in errors if e.startswith('IBR-143-AE')])

	def test_credit_note_reason_and_reference_rules(self):
		def errors(**kw):
			si = make_sales_invoice(submit=False, is_return=1, items=RETURN_ITEMS, **kw)
			return [e[:10] for e in validate_model(build_model(si, get_settings()))]

		original = make_sales_invoice()
		returned = 'DL8.61.1.D - Goods or consideration returned'
		self.assertNotIn('IBR-055-AE', errors(return_against=original.name, uae_credit_note_reason_code=returned))
		self.assertIn('IBR-055-AE', errors(uae_credit_note_reason_code=returned))
		# a volume discount credit note stands alone (ibr-055-ae)
		self.assertNotIn('IBR-055-AE', errors(uae_credit_note_reason_code='VD - Volume discount'))
		self.assertIn(
			'IBR-055-AE', errors(return_against=original.name, uae_credit_note_reason_code='VD - Volume discount')
		)
