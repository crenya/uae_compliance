# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Self-billing (MoF E-Invoicing Guidelines 10.3; PINT AE-SB, docs.peppol.eu/poac/ae/pint-ae-sb):
under an agreement with a VAT-registered supplier we issue its tax invoices, so its Purchase
Invoices are e-invoiced by us as 389 / 261 with the supplier as the seller."""

import dataclasses

import frappe
from frappe.tests.utils import FrappeTestCase
from lxml import etree

from uae_compliance.einvoice.asp_client import set_status
from uae_compliance.einvoice.output_model import _self_billing_errors, build_model, validate_model
from uae_compliance.einvoice.pint_ae_builder import (
	SELF_BILLING_CUSTOMIZATION_ID,
	SELF_BILLING_PROFILE_ID,
	build_invoice_xml,
	validate_against_xsd,
)
from uae_compliance.einvoice.self_billing import is_self_billed
from uae_compliance.patches.v1_0.siaf_invoice_doctype import execute as fill_invoice_doctype
from uae_compliance.tests.fixtures import (
	ABBR,
	COMPANY,
	ITEM,
	SELLER_TRN,
	ensure,
	get_settings,
	make_sales_invoice,
	make_test_masters,
)

NS = {
	'cbc': 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2',
	'cac': 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2',
}
SIAF = 'UAE Sales Invoice Additional Fields'
SUPPLIER = '_Test UAE Self-Billed Supplier'
SUPPLIER_TRN = '100000000000052'
SUPPLIER_IBAN = 'AE780090004000123456789'


def make_purchase_invoice(submit=False, **overrides):
	doc = {
		'doctype': 'Purchase Invoice',
		'company': COMPANY,
		'supplier': SUPPLIER,
		'currency': 'AED',
		'conversion_rate': 1,
		'posting_date': '2026-08-20',
		'set_posting_time': 1,
		'bill_no': overrides.pop('bill_no', None),
		'disable_rounded_total': 1,
		'items': [
			{
				'item_code': ITEM,
				'qty': 2,
				'rate': 100,
				'expense_account': frappe.db.get_value(
					'Account', {'company': COMPANY, 'root_type': 'Expense', 'is_group': 0}
				),
				'cost_center': f'Main - {ABBR}',
			}
		],
		'taxes': [
			{
				'charge_type': 'On Net Total',
				'account_head': f'VAT 5% - {ABBR}',
				'description': 'VAT 5%',
				'rate': 5,
				'category': 'Total',
				'add_deduct_tax': 'Add',
			}
		],
	}
	doc.update(overrides)
	invoice = frappe.get_doc(doc)
	invoice.insert(ignore_permissions=True)
	if submit:
		invoice.submit()
	return invoice


class TestSelfBilling(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()
		# ERPNext asks for it on every Purchase Invoice of a perpetual-inventory company
		frappe.db.set_value(
			'Company', COMPANY, 'stock_received_but_not_billed', f'Stock Received But Not Billed - {ABBR}'
		)
		group = '_Test UAE Suppliers'
		ensure('Supplier Group', group, {'doctype': 'Supplier Group', 'supplier_group_name': group})
		ensure(
			'Supplier',
			SUPPLIER,
			{
				'doctype': 'Supplier',
				'supplier_name': SUPPLIER,
				'supplier_group': group,
				'tax_id': SUPPLIER_TRN,
				'default_currency': 'AED',
				'uae_self_billing': 1,
				'uae_legal_registration_type': 'TL',
				'uae_legal_registration_number': 'CN-5550001',
				'uae_legal_registration_authority': 'DED',
			},
		)
		if not frappe.db.exists('Address', f'{SUPPLIER}-Billing'):
			frappe.get_doc(
				{
					'doctype': 'Address',
					'address_title': SUPPLIER,
					'address_type': 'Billing',
					'address_line1': 'Al Quoz Industrial 3',
					'city': 'Dubai',
					'country': 'United Arab Emirates',
					'uae_emirate': 'DXB',
					'is_primary_address': 1,
					'links': [{'link_doctype': 'Supplier', 'link_name': SUPPLIER}],
				}
			).insert(ignore_permissions=True)
		frappe.db.set_value('Supplier', SUPPLIER, 'supplier_primary_address', f'{SUPPLIER}-Billing')
		if not frappe.db.exists('Bank Account', {'party_type': 'Supplier', 'party': SUPPLIER}):
			bank = '_Test UAE Bank'
			ensure('Bank', bank, {'doctype': 'Bank', 'bank_name': bank})
			frappe.get_doc(
				{
					'doctype': 'Bank Account',
					'account_name': 'Supplier AED',
					'bank': bank,
					'party_type': 'Supplier',
					'party': SUPPLIER,
					'iban': SUPPLIER_IBAN,
					'is_default': 1,
				}
			).insert(ignore_permissions=True)

	def change(self, doctype, name, field, value):
		old = frappe.db.get_value(doctype, name, field)
		frappe.db.set_value(doctype, name, field, value)
		self.addCleanup(frappe.db.set_value, doctype, name, field, old)

	def test_the_supplier_is_the_seller_and_we_are_the_buyer(self):
		model = build_model(make_purchase_invoice(), get_settings())
		self.assertEqual(validate_model(model), [])
		self.assertEqual((model.invoice_type_code, model.self_billed), ('389', True))
		self.assertEqual((model.seller.trn, model.seller.peppol_id), (SUPPLIER_TRN, f'0235:{SUPPLIER_TRN[:10]}'))
		self.assertEqual(model.seller.legal_registration_authority, 'DED')
		self.assertEqual(model.seller.address.emirate, 'DXB')
		self.assertEqual(model.buyer.trn, SELLER_TRN)
		# we pay the supplier: the payee account is the supplier's (ibr-192-ae)
		self.assertEqual(model.payee_account, SUPPLIER_IBAN)
		self.assertEqual((model.tax_amount, model.payable_amount), (10, 210))

	def test_self_billed_invoice_uses_the_self_billing_specification(self):
		xml = build_invoice_xml(build_model(make_purchase_invoice(), get_settings()))
		self.assertEqual(validate_against_xsd(xml), [])
		root = etree.fromstring(xml.encode())
		self.assertEqual(
			[root.findtext(f'cbc:{tag}', namespaces=NS) for tag in ('CustomizationID', 'ProfileID', 'InvoiceTypeCode')],
			[SELF_BILLING_CUSTOMIZATION_ID, SELF_BILLING_PROFILE_ID, '389'],
		)
		seller = root.find('cac:AccountingSupplierParty/cac:Party/cbc:EndpointID', NS)
		self.assertEqual(seller.text, SUPPLIER_TRN[:10])

	def test_self_billed_credit_note_is_a_261_against_our_invoice(self):
		original = make_purchase_invoice(submit=True, bill_no='SB-1')
		credit = make_purchase_invoice(
			is_return=1,
			return_against=original.name,
			bill_no='SB-1-CN',
			uae_credit_note_reason_code='DL8.61.1.D - Goods or consideration returned',
			items=[dict(original.items[0].as_dict(), qty=-1, name=None, idx=None)],
		)
		model = build_model(credit, get_settings())
		self.assertEqual(validate_model(model), [])
		self.assertEqual((model.invoice_type_code, model.billing_reference_id), ('261', original.name))
		xml = build_invoice_xml(model)
		self.assertEqual(validate_against_xsd(xml), [])
		root = etree.fromstring(xml.encode())
		self.assertTrue(root.tag.endswith('}CreditNote'))
		self.assertEqual(root.findtext('cbc:CreditNoteTypeCode', namespaces=NS), '261')

	def test_submit_creates_a_self_billed_record_only_under_an_agreement(self):
		invoice = make_purchase_invoice(submit=True, bill_no='SB-2')
		record = frappe.get_doc(SIAF, invoice.reload().uae_record)
		self.assertEqual(
			(record.invoice_doctype, record.sales_invoice, record.supplier, record.company, record.invoice_type_code),
			('Purchase Invoice', invoice.name, SUPPLIER, COMPANY, '389'),
		)
		# the record's status is mirrored on the Purchase Invoice, for its badge
		set_status(record, 'Accepted', document_id='uuid-sb-2')
		self.assertEqual(
			frappe.db.get_value('Purchase Invoice', invoice.name, ['uae_status', 'uae_document_id']),
			('Accepted', 'uuid-sb-2'),
		)
		# a supplier e-invoice we received is the supplier's, never self-billed
		received = make_purchase_invoice(bill_no='SB-IN')
		received.uae_incoming_record = 'UIN-00000'
		self.assertFalse(is_self_billed(received))
		self.change('Supplier', SUPPLIER, 'uae_self_billing', 0)
		plain = make_purchase_invoice(submit=True, bill_no='SB-3')
		self.assertFalse(plain.reload().uae_record)
		self.assertFalse(frappe.db.exists(SIAF, {'sales_invoice': plain.name}))

	def test_out_of_scope_supplies_and_suppliers_without_agreement_are_refused(self):
		invoice = make_purchase_invoice()
		lines = build_model(invoice, get_settings()).lines
		self.assertEqual(_self_billing_errors(invoice, lines), ())
		# no self-billed commercial invoice (Guidelines 10.3)
		out_of_scope = tuple(dataclasses.replace(line, vat_category='O') for line in lines)
		self.assertTrue(_self_billing_errors(invoice, out_of_scope))
		self.change('Supplier', SUPPLIER, 'uae_self_billing', 0)
		self.assertTrue(_self_billing_errors(invoice, lines))

	def test_sales_invoice_records_are_unchanged(self):
		invoice = make_sales_invoice()
		record = frappe.get_doc(SIAF, invoice.reload().uae_record)
		self.assertEqual(
			(record.invoice_doctype, record.customer, record.supplier), ('Sales Invoice', invoice.customer, None)
		)
		self.assertFalse(build_model(invoice, get_settings()).self_billed)
		# records made before self-billing get their invoice type
		frappe.db.set_value(SIAF, record.name, 'invoice_doctype', None)
		fill_invoice_doctype()
		self.assertEqual(frappe.db.get_value(SIAF, record.name, 'invoice_doctype'), 'Sales Invoice')
