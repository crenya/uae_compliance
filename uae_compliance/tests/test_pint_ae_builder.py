# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from datetime import timedelta

import frappe
from frappe.tests.utils import FrappeTestCase
from lxml import etree

from uae_compliance.einvoice.output_model import build_model, q2, validate_model
from uae_compliance.einvoice.pint_ae_builder import (
	CUSTOMIZATION_ID,
	PINT_AE_1_0_5_FROM,
	PROFILE_ID,
	build_invoice_xml,
	validate_against_xsd,
)
from uae_compliance.tests.fixtures import (
	ABBR,
	BUYER_TRN,
	CUSTOMER,
	ITEM,
	PAYEE_IBAN,
	SELLER_TRN,
	ZERO_ITEM,
	get_settings,
	make_sales_invoice,
	make_test_masters,
)

GTIN = '4006381333931'
NS = {
	'cbc': 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2',
	'cac': 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2',
}
RETURN_ITEMS = [
	{'item_code': ITEM, 'qty': -1, 'rate': 100, 'income_account': f'Sales - {ABBR}', 'cost_center': f'Main - {ABBR}'}
]


class TestPintAeBuilder(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def xml(self, **kw) -> str:
		si = make_sales_invoice(submit=False, **kw)
		return build_invoice_xml(build_model(si, get_settings()))

	def root(self, **kw):
		return etree.fromstring(self.xml(**kw).encode())

	def test_header_identifiers(self):
		root = self.root()
		self.assertTrue(root.tag.endswith('}Invoice'))
		self.assertEqual(root.findtext('cbc:CustomizationID', namespaces=NS), CUSTOMIZATION_ID)
		self.assertEqual(root.findtext('cbc:ProfileID', namespaces=NS), PROFILE_ID)
		self.assertEqual(root.findtext('cbc:ProfileExecutionID', namespaces=NS), '00000000')
		self.assertEqual(root.findtext('cbc:InvoiceTypeCode', namespaces=NS), '380')
		self.assertEqual(root.findtext('cbc:DocumentCurrencyCode', namespaces=NS), 'AED')
		# an AED invoice carries no tax currency code (ibr-077), nor a VAT point date not before issue (ibr-141-ae)
		self.assertIsNone(root.find('cbc:TaxCurrencyCode', NS))
		self.assertIsNone(root.find('cbc:TaxPointDate', NS))
		self.assertEqual(root.findtext('cbc:IssueDate', namespaces=NS), '2026-08-20')

	def test_parties(self):
		root = self.root()
		ep = root.find('cac:AccountingSupplierParty/cac:Party/cbc:EndpointID', NS)
		self.assertEqual(ep.get('schemeID'), '0235')
		# the Peppol UAE participant is the 10-digit TIN; the TRN stays in PartyTaxScheme
		self.assertEqual(ep.text, SELLER_TRN[:10])
		self.assertEqual(
			root.findtext('cac:AccountingSupplierParty/cac:Party/cac:PartyTaxScheme/cbc:CompanyID', namespaces=NS),
			SELLER_TRN,
		)
		self.assertEqual(
			root.findtext(
				'cac:AccountingSupplierParty/cac:Party/cac:PartyTaxScheme/cac:TaxScheme/cbc:ID', namespaces=NS
			),
			'VAT',
		)
		self.assertEqual(
			root.findtext(
				'cac:AccountingCustomerParty/cac:Party/cac:PostalAddress/cbc:CountrySubentity', namespaces=NS
			),
			'DXB',
		)
		self.assertEqual(
			root.findtext(
				'cac:AccountingCustomerParty/cac:Party/cac:PostalAddress/cac:Country/cbc:IdentificationCode',
				namespaces=NS,
			),
			'AE',
		)
		legal = root.find('cac:AccountingCustomerParty/cac:Party/cac:PartyLegalEntity/cbc:CompanyID', NS)
		self.assertEqual((legal.get('schemeAgencyID'), legal.text), ('TL', 'CN-1234567'))

	def test_amounts_two_decimals(self):
		root = self.root()
		self.assertEqual(root.findtext('cac:TaxTotal/cbc:TaxAmount', namespaces=NS), '10.00')
		self.assertEqual(root.findtext('cac:TaxTotal/cac:TaxSubtotal/cbc:TaxableAmount', namespaces=NS), '200.00')
		self.assertEqual(root.findtext('cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory/cbc:Percent', namespaces=NS), '5')
		self.assertEqual(root.findtext('cac:LegalMonetaryTotal/cbc:PayableAmount', namespaces=NS), '210.00')
		self.assertEqual(root.find('cac:LegalMonetaryTotal/cbc:PayableAmount', NS).get('currencyID'), 'AED')
		self.assertEqual(root.findtext('cac:InvoiceLine/cbc:InvoicedQuantity', namespaces=NS), '2')
		self.assertEqual(root.findtext('cac:InvoiceLine/cac:Price/cbc:PriceAmount', namespaces=NS), '100.00')
		# the SAC code of a service is not an item classification: PINT AE takes HS only (ibr-188-ae)
		self.assertIsNone(root.find('cac:InvoiceLine/cac:Item/cac:CommodityClassification', NS))

	def test_document_discount_lowers_each_vat_category(self):
		"""An additional discount is a document allowance per VAT category; the breakdown is taxed
		after it (aligned-ibrp-s-08/z-08), as ERPNext taxes the invoice."""
		zero_item = ZERO_ITEM
		line = {'income_account': f'Sales - {ABBR}', 'cost_center': f'Main - {ABBR}'}
		si = make_sales_invoice(
			submit=False,
			items=[
				dict(line, item_code=ITEM, qty=1, rate=6000),
				dict(line, item_code=zero_item, qty=1, rate=4000, uae_vat_category='Zero Rated (Z)'),
			],
			apply_discount_on='Net Total',
			discount_amount=1000,
		)
		model = build_model(si, get_settings())
		self.assertEqual(validate_model(model), [])
		root = etree.fromstring(build_invoice_xml(model).encode())
		allowances = {
			ac.findtext('cac:TaxCategory/cbc:ID', namespaces=NS): ac.findtext('cbc:Amount', namespaces=NS)
			for ac in root.findall('cac:AllowanceCharge', NS)
		}
		self.assertEqual(allowances, {'S': '600.00', 'Z': '400.00'})
		breakdown = {
			st.findtext('cac:TaxCategory/cbc:ID', namespaces=NS): (
				st.findtext('cbc:TaxableAmount', namespaces=NS),
				st.findtext('cbc:TaxAmount', namespaces=NS),
			)
			for st in root.findall('cac:TaxTotal/cac:TaxSubtotal', NS)
		}
		self.assertEqual(breakdown, {'S': ('5400.00', '270.00'), 'Z': ('3600.00', '0.00')})
		self.assertEqual(root.findtext('cac:LegalMonetaryTotal/cbc:TaxExclusiveAmount', namespaces=NS), '9000.00')
		# a standard-rated invoice reports the VAT ERPNext charged after the discount
		single = make_sales_invoice(
			submit=False,
			items=[dict(line, item_code=ITEM, qty=1, rate=10000)],
			apply_discount_on='Net Total',
			discount_amount=1000,
		)
		model = build_model(single, get_settings())
		self.assertEqual((model.tax_amount, q2(single.total_taxes_and_charges)), (q2(450), q2(450)))

	def test_reverse_charge_discount_rate_follows_the_validator_in_force(self):
		"""A reverse charge document allowance has the rate 0 under PINT AE 1.0.4 and a rate above
		zero under 1.0.5 (aligned-ibrp-ae-06, Change 8); the lines and the breakdown keep 0."""
		si = make_sales_invoice(
			submit=False,
			uae_vat_category='Reverse Charge (AE)',
			uae_rcm_nature_code='DL8.48.8.2',
			taxes=[],
			apply_discount_on='Net Total',
			additional_discount_percentage=10,
		)
		si.items[0].barcode = GTIN
		model = build_model(si, get_settings())
		self.assertEqual(validate_model(model), [])

		def rates(today):
			root = etree.fromstring(build_invoice_xml(model, today=today).encode())
			return (
				root.findtext('cac:AllowanceCharge/cac:TaxCategory/cbc:Percent', namespaces=NS),
				root.findtext('cac:InvoiceLine/cac:Item/cac:ClassifiedTaxCategory/cbc:Percent', namespaces=NS),
				root.findtext('cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory/cbc:Percent', namespaces=NS),
			)

		self.assertEqual(rates(PINT_AE_1_0_5_FROM - timedelta(days=1)), ('0', '0', '0'))
		self.assertEqual(rates(PINT_AE_1_0_5_FROM), ('5', '0', '0'))

	def test_issue_time_has_a_two_digit_hour(self):
		"""xs:time needs hh:mm:ss: an invoice posted before 10 am was sent as '8:05:09' (ibr-119)."""
		si = make_sales_invoice(submit=False)
		for posting_time in (timedelta(hours=8, minutes=5, seconds=9), '8:05:09', '08:05:09.123456'):
			si.posting_time = posting_time
			xml = build_invoice_xml(build_model(si, get_settings()))
			self.assertEqual(validate_against_xsd(xml), [], posting_time)
			self.assertEqual(etree.fromstring(xml.encode()).findtext('cbc:IssueTime', namespaces=NS), '08:05:09')

	def line_category(self, root):
		return root.find('cac:InvoiceLine/cac:Item/cac:ClassifiedTaxCategory', NS)

	def test_exempt_line_has_its_reason_and_no_rate(self):
		"""Exempt: reason code on the line (ibr-167-ae), no rate on the line or breakdown
		(aligned-ibrp-e-05, ibr-121-ae), no AED VAT line amount (ibr-163-ae)."""
		xml = self.xml(uae_vat_category='Exempt (E)', uae_vat_exemption_reason_code='DL8.46.2', taxes=[])
		self.assertEqual(validate_against_xsd(xml), [])
		root = etree.fromstring(xml.encode())
		self.assertEqual(root.findtext('cbc:InvoiceTypeCode', namespaces=NS), '480')
		line = self.line_category(root)
		self.assertEqual(
			(line.findtext('cbc:ID', namespaces=NS), line.findtext('cbc:TaxExemptionReasonCode', namespaces=NS)),
			('E', 'DL8.46.2'),
		)
		self.assertIsNone(line.find('cbc:Percent', NS))
		self.assertIsNone(root.find('cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory/cbc:Percent', NS))
		ext = root.find('cac:InvoiceLine/cac:ItemPriceExtension', NS)
		self.assertEqual(ext.findtext('cbc:Amount', namespaces=NS), '200.00')
		self.assertIsNone(ext.find('cac:TaxTotal', NS))

	def test_out_of_scope_line_has_no_rate(self):
		"""Not subject to VAT: no rate on the line (aligned-ibrp-o-05) or breakdown (aligned-ibrp-o-11-ae)."""
		root = self.root(uae_vat_category='Out of Scope (O)', taxes=[])
		self.assertIsNone(self.line_category(root).find('cbc:Percent', NS))
		self.assertIsNone(root.find('cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory/cbc:Percent', NS))
		# a zero-rated line keeps its 0 rate (aligned-ibrp-z-05) and a zero VAT line amount (ibr-165-ae)
		zero = self.root(uae_vat_category='Zero Rated (Z)', taxes=[])
		self.assertEqual(self.line_category(zero).findtext('cbc:Percent', namespaces=NS), '0')
		self.assertEqual(
			zero.findtext('cac:InvoiceLine/cac:ItemPriceExtension/cac:TaxTotal/cbc:TaxAmount', namespaces=NS), '0.00'
		)

	def test_reverse_charge_line_has_goods_type_and_gtin(self):
		"""Reverse charge: goods type as NatureCode (BTAE-09, ibr-166-ae) and the GTIN with scheme
		0160 (ibr-174-ae)."""
		si = make_sales_invoice(
			submit=False, uae_vat_category='Reverse Charge (AE)', uae_rcm_nature_code='DL8.48.8.2', taxes=[]
		)
		si.items[0].barcode = GTIN
		xml = build_invoice_xml(build_model(si, get_settings()))
		self.assertEqual(validate_against_xsd(xml), [])
		item = etree.fromstring(xml.encode()).find('cac:InvoiceLine/cac:Item', NS)
		gtin = item.find('cac:StandardItemIdentification/cbc:ID', NS)
		self.assertEqual((gtin.text, gtin.get('schemeID')), (GTIN, '0160'))
		self.assertEqual(item.findtext('cac:CommodityClassification/cbc:NatureCode', namespaces=NS), 'DL8.48.8.2')

	def test_reverse_charge_zero_tax(self):
		root = self.root(uae_vat_category='Reverse Charge (AE)', uae_rcm_nature_code='DL8.48.8.2')
		self.assertEqual(root.findtext('cac:TaxTotal/cac:TaxSubtotal/cbc:TaxAmount', namespaces=NS), '0.00')
		self.assertEqual(root.findtext('cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory/cbc:ID', namespaces=NS), 'AE')
		self.assertEqual(
			root.findtext('cac:InvoiceLine/cac:Item/cac:ClassifiedTaxCategory/cbc:ID', namespaces=NS), 'AE'
		)

	def test_transaction_flags_in_profile_execution_id(self):
		root = self.root(uae_transaction_export=1)
		self.assertEqual(root.findtext('cbc:ProfileExecutionID', namespaces=NS), '00000001')

	def test_credit_note_root_and_billing_reference(self):
		original = make_sales_invoice()
		xml = self.xml(
			is_return=1,
			return_against=original.name,
			uae_credit_note_reason_code='DL8.61.1.D - Goods or consideration returned',
			items=RETURN_ITEMS,
		)
		root = etree.fromstring(xml.encode())
		self.assertTrue(root.tag.endswith('}CreditNote'))
		self.assertEqual(root.findtext('cbc:CreditNoteTypeCode', namespaces=NS), '381')
		# BTAE-03, the code without its label (ibr-158-ae)
		self.assertEqual(root.findtext('cac:DiscrepancyResponse/cbc:ResponseCode', namespaces=NS), 'DL8.61.1.D')
		self.assertEqual(
			root.findtext('cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID', namespaces=NS), original.name
		)
		self.assertEqual(root.findtext('cac:CreditNoteLine/cbc:CreditedQuantity', namespaces=NS), '1')
		self.assertEqual(validate_against_xsd(xml), [])

	def test_schema_valid(self):
		self.assertEqual(validate_against_xsd(self.xml()), [])

	def test_schema_invalid_is_reported(self):
		bad = self.xml().replace('<cbc:ID>', '<cbc:Bogus>', 1).replace('</cbc:ID>', '</cbc:Bogus>', 1)
		self.assertTrue(validate_against_xsd(bad))

	def test_live_pint_ae_rules(self):
		# rules Fynamics' sandbox enforced on the first live invoice (2026-10-10)
		root = self.root()
		price = root.find('cac:InvoiceLine/cac:Price', NS)
		self.assertEqual(price.findtext('cbc:BaseQuantity', namespaces=NS), '1')
		self.assertEqual(
			price.find('cbc:BaseQuantity', NS).get('unitCode'),
			root.find('cac:InvoiceLine/cbc:InvoicedQuantity', NS).get('unitCode'),
		)
		self.assertEqual(price.findtext('cac:AllowanceCharge/cbc:ChargeIndicator', namespaces=NS), 'false')
		self.assertEqual(price.findtext('cac:AllowanceCharge/cbc:BaseAmount', namespaces=NS), '100.00')
		for party in ('AccountingSupplierParty', 'AccountingCustomerParty'):
			legal = root.find(f'cac:{party}/cac:Party/cac:PartyLegalEntity/cbc:CompanyID', NS)
			self.assertEqual((legal.get('schemeAgencyID'), legal.get('schemeAgencyName')), ('TL', 'DED'), party)
		self.assertEqual(root.findtext('cac:PaymentMeans/cbc:PaymentMeansCode', namespaces=NS), '30')
		self.assertEqual(root.findtext('cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID', namespaces=NS), PAYEE_IBAN)

	def test_tax_currency_and_vat_point_date_when_they_apply(self):
		usd = self.root(currency='USD', conversion_rate=3.6725, debit_to=f'Debtors USD - {ABBR}')
		self.assertEqual(usd.findtext('cbc:TaxCurrencyCode', namespaces=NS), 'AED')
		earlier = self.root(uae_tax_point_date='2026-08-15')
		self.assertEqual(earlier.findtext('cbc:TaxPointDate', namespaces=NS), '2026-08-15')

	def test_foreign_currency_carries_the_aed_amounts(self):
		"""A USD invoice also states its VAT and total with VAT in AED (ibr-175-ae, IBG-37, BTAE-20),
		the exchange rate (ibr-159-ae) and each line in AED (BTAE-10, BTAE-08)."""
		xml = self.xml(
			currency='USD',
			conversion_rate=3.6725,
			debit_to=f'Debtors USD - {ABBR}',
			price_list_currency='USD',
			plc_conversion_rate=3.6725,
		)
		self.assertEqual(validate_against_xsd(xml), [])
		root = etree.fromstring(xml.encode())
		self.assertEqual(root.findtext('cac:TaxExchangeRate/cbc:CalculationRate', namespaces=NS), '3.672500')
		# 200 USD + 10 VAT; in AED 734.50 + 36.73
		totals = root.findall('cac:TaxTotal', NS)
		self.assertEqual(
			[(t.find('cbc:TaxAmount', NS).text, t.find('cbc:TaxAmount', NS).get('currencyID')) for t in totals],
			[('10.00', 'USD'), ('36.73', 'AED')],
		)
		self.assertIsNone(totals[1].find('cac:TaxSubtotal', NS))
		[aed_total] = [
			ref
			for ref in root.findall('cac:AdditionalDocumentReference', NS)
			if ref.findtext('cbc:DocumentTypeCode', namespaces=NS) == 'aedtotal-incl-vat'
		]
		self.assertEqual(
			(aed_total.findtext('cbc:ID', namespaces=NS), aed_total.findtext('cbc:DocumentDescription', namespaces=NS)),
			('AED', '771.23'),
		)
		ext = root.find('cac:InvoiceLine/cac:ItemPriceExtension', NS)
		self.assertEqual(
			(ext.findtext('cbc:Amount', namespaces=NS), ext.find('cbc:Amount', NS).get('currencyID')), ('734.50', 'AED')
		)
		self.assertEqual(ext.findtext('cac:TaxTotal/cbc:TaxAmount', namespaces=NS), '36.73')

	def test_aed_invoice_states_its_lines_in_aed_only_once(self):
		"""Every line carries its AED amounts (ItemPriceExtension is 1..1); an AED invoice has one
		tax total and no AED total reference."""
		root = self.root()
		ext = root.find('cac:InvoiceLine/cac:ItemPriceExtension', NS)
		self.assertEqual(
			(ext.findtext('cbc:Amount', namespaces=NS), ext.findtext('cac:TaxTotal/cbc:TaxAmount', namespaces=NS)),
			('200.00', '10.00'),
		)
		self.assertEqual(len(root.findall('cac:TaxTotal', NS)), 1)
		self.assertIsNone(root.find('cac:AdditionalDocumentReference', NS))

	def test_credit_note_has_no_vat_point_date(self):
		# a credit note (381/81) never carries a VAT point date, even one before the issue date (ibr-124-ae)
		original = make_sales_invoice()
		xml = self.xml(
			is_return=1,
			return_against=original.name,
			uae_credit_note_reason_code='DL8.61.1.D - Goods or consideration returned',
			items=RETURN_ITEMS,
			uae_tax_point_date='2026-08-15',
		)
		self.assertIsNone(etree.fromstring(xml.encode()).find('cbc:TaxPointDate', NS))
		self.assertEqual(validate_against_xsd(xml), [])

	def test_service_accounting_code(self):
		# the SAC is the service accounting code (BTAE-17) with scheme SAC (ibr-189-ae), not an HS classification
		xml = self.xml()
		code = etree.fromstring(xml.encode()).find(
			'cac:InvoiceLine/cac:Item/cac:AdditionalItemIdentification/cbc:ID', NS
		)
		self.assertEqual((code.text, code.get('schemeID')), ('998313', 'SAC'))
		self.assertEqual(validate_against_xsd(xml), [])

	def test_item_discount_in_price(self):
		# gross price as base amount and the item discount as amount: net = gross - discount (aligned-ibrp-004)
		si = make_sales_invoice(submit=False)
		si.items[0].price_list_rate = 125
		xml = build_invoice_xml(build_model(si, get_settings()))
		price = etree.fromstring(xml.encode()).find('cac:InvoiceLine/cac:Price', NS)
		self.assertEqual(price.findtext('cbc:PriceAmount', namespaces=NS), '100.00')
		self.assertEqual(price.findtext('cac:AllowanceCharge/cbc:Amount', namespaces=NS), '25.00')
		self.assertEqual(price.findtext('cac:AllowanceCharge/cbc:BaseAmount', namespaces=NS), '125.00')
		self.assertEqual(validate_against_xsd(xml), [])
		# a margin is discounted from the rate with margin
		si.items[0].rate_with_margin = 110
		price = etree.fromstring(build_invoice_xml(build_model(si, get_settings())).encode()).find(
			'cac:InvoiceLine/cac:Price', NS
		)
		self.assertEqual(price.findtext('cac:AllowanceCharge/cbc:Amount', namespaces=NS), '10.00')
		self.assertEqual(price.findtext('cac:AllowanceCharge/cbc:BaseAmount', namespaces=NS), '110.00')
		# a rate above the price list rate is no discount: gross = net, zero allowance
		si.items[0].rate_with_margin = 0
		si.items[0].price_list_rate = 90
		price = etree.fromstring(build_invoice_xml(build_model(si, get_settings())).encode()).find(
			'cac:InvoiceLine/cac:Price', NS
		)
		self.assertEqual(price.findtext('cac:AllowanceCharge/cbc:Amount', namespaces=NS), '0.00')
		self.assertEqual(price.findtext('cac:AllowanceCharge/cbc:BaseAmount', namespaces=NS), '100.00')

	def foreign_address(self):
		name = 'UAE Export Buyer-Shipping'
		if not frappe.db.exists('Address', name):
			frappe.get_doc(
				{
					'doctype': 'Address',
					'address_title': 'UAE Export Buyer',
					'address_type': 'Shipping',
					'address_line1': 'Way 3345, Al Khuwair',
					'city': 'Muscat',
					'state': 'Muscat Governorate',
					'country': 'Oman',
				}
			).insert(ignore_permissions=True)
		return name

	def test_export_to_a_buyer_off_peppol_uses_the_export_participant_and_delivery(self):
		frappe.db.set_value('Customer', CUSTOMER, 'uae_peppol_id', '')
		self.addCleanup(frappe.db.set_value, 'Customer', CUSTOMER, 'uae_peppol_id', f'0235:{BUYER_TRN}')
		si = make_sales_invoice(submit=False, uae_transaction_export=1)
		si.shipping_address_name = self.foreign_address()
		model = build_model(si, get_settings())
		self.assertEqual(validate_model(model), [])
		root = etree.fromstring(build_invoice_xml(model).encode())
		ep = root.find('cac:AccountingCustomerParty/cac:Party/cbc:EndpointID', NS)
		self.assertEqual((ep.get('schemeID'), ep.text), ('0235', '9900000099'))
		address = root.find('cac:Delivery/cac:DeliveryLocation/cac:Address', NS)
		self.assertEqual(
			[address.findtext(f'cbc:{tag}', namespaces=NS) for tag in ('StreetName', 'CityName', 'CountrySubentity')],
			['Way 3345, Al Khuwair', 'Muscat', 'Muscat Governorate'],
		)
		self.assertEqual(address.findtext('cac:Country/cbc:IdentificationCode', namespaces=NS), 'OM')

	def endpoint(self, **kw):
		ep = self.root(**kw).find('cac:AccountingCustomerParty/cac:Party/cbc:EndpointID', NS)
		return f'{ep.get("schemeID")}:{ep.text}'

	def test_predefined_participants_report_to_the_fta_only(self):
		"""PINT AE BIS 1.5.3: deemed supply 9900000097, a buyer not subject to UAE e-invoicing
		9900000098, even when the buyer has a Peppol ID; otherwise the buyer's own participant."""
		self.assertEqual(self.endpoint(), f'0235:{BUYER_TRN[:10]}')
		self.assertEqual(self.endpoint(uae_transaction_deemed_supply=1), '0235:9900000097')
		frappe.db.set_value('Customer', CUSTOMER, 'uae_not_subject_to_einvoicing', 1)
		self.addCleanup(frappe.db.set_value, 'Customer', CUSTOMER, 'uae_not_subject_to_einvoicing', 0)
		self.assertEqual(self.endpoint(), '0235:9900000098')
		# a deemed supply has no buyer at all, so it wins
		self.assertEqual(self.endpoint(uae_transaction_deemed_supply=1), '0235:9900000097')

	def test_export_needs_a_deliver_to_address_and_others_have_none(self):
		si = make_sales_invoice(submit=False, uae_transaction_export=1)
		si.customer_address = None
		si.shipping_address_name = None
		frappe.db.set_value('Customer', CUSTOMER, 'customer_primary_address', None)
		self.assertIn('IBR-152-AE', [e[:10] for e in validate_model(build_model(si, get_settings()))])
		self.assertIsNone(self.root().find('cac:Delivery', NS))
