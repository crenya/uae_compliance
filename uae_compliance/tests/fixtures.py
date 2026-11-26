# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Idempotent test masters for a UAE company. Safe to call from every test class."""

from unittest.mock import patch

import frappe

COMPANY = '_Test UAE Co'
ABBR = '_TUC'
CUSTOMER = '_Test UAE Customer'
ITEM = '_Test UAE Service'
# a second service, for invoices that need lines of two items
ZERO_ITEM = '_Test UAE Zero Service'
OTHER_CUSTOMER = '_Test UAE Other Customer'
SELLER_TRN = '100000000000003'
BUYER_TRN = '100000000000011'
ADDRESS = f'{CUSTOMER}-Billing'
PAYEE_IBAN = 'AE070331234567890123456'


def ensure(doctype, name, doc):
	if not frappe.db.exists(doctype, name):
		frappe.get_doc(doc).insert(ignore_permissions=True)


def make_test_masters():
	# the Frappe 16 test runner may already have made ERPNext's _Test Fiscal Year 2026
	if not frappe.db.exists('Fiscal Year', {'year_start_date': '2026-01-01'}):
		ensure(
			'Fiscal Year',
			'2026',
			{'doctype': 'Fiscal Year', 'year': '2026', 'year_start_date': '2026-01-01', 'year_end_date': '2026-12-31'},
		)
	# some tests repeat an item on two lines; ERPNext 16 refuses that by default
	frappe.db.set_single_value('Selling Settings', 'allow_multiple_items', 1)
	ensure(
		'Customer Group',
		'All Customer Groups',
		{'doctype': 'Customer Group', 'customer_group_name': 'All Customer Groups', 'is_group': 1},
	)
	ensure(
		'Customer Group',
		'_Test Customer Group',
		{
			'doctype': 'Customer Group',
			'customer_group_name': '_Test Customer Group',
			'parent_customer_group': 'All Customer Groups',
		},
	)
	ensure('Territory', 'All Territories', {'doctype': 'Territory', 'territory_name': 'All Territories', 'is_group': 1})
	ensure(
		'Territory',
		'_Test Territory',
		{'doctype': 'Territory', 'territory_name': '_Test Territory', 'parent_territory': 'All Territories'},
	)
	ensure(
		'Item Group', 'All Item Groups', {'doctype': 'Item Group', 'item_group_name': 'All Item Groups', 'is_group': 1}
	)
	ensure(
		'Item Group',
		'_Test Item Group',
		{'doctype': 'Item Group', 'item_group_name': '_Test Item Group', 'parent_item_group': 'All Item Groups'},
	)
	ensure(
		'Price List',
		'_Test UAE Selling',
		{
			'doctype': 'Price List',
			'price_list_name': '_Test UAE Selling',
			'currency': 'AED',
			'selling': 1,
			'enabled': 1,
		},
	)
	ensure('UOM', 'Nos', {'doctype': 'UOM', 'uom_name': 'Nos'})
	ensure(
		'Company',
		COMPANY,
		{
			'doctype': 'Company',
			'company_name': COMPANY,
			'abbr': ABBR,
			'default_currency': 'AED',
			'country': 'United Arab Emirates',
			'tax_id': SELLER_TRN,
		},
	)
	# erpnext's auto-opt-in Loyalty Program lookup uses an ifnull(to_date, ...) filter that breaks on some MariaDB versions
	with patch('erpnext.selling.doctype.customer.customer.get_loyalty_programs', return_value=[]):
		ensure(
			'Customer',
			CUSTOMER,
			{
				'doctype': 'Customer',
				'customer_name': CUSTOMER,
				'customer_group': '_Test Customer Group',
				'territory': '_Test Territory',
				'tax_id': BUYER_TRN,
				'uae_peppol_id': f'0235:{BUYER_TRN}',
				'uae_legal_registration_type': 'TL',
				'uae_legal_registration_number': 'CN-1234567',
				'uae_legal_registration_authority': 'DED',
			},
		)
	if not frappe.db.exists('Address', f'{COMPANY}-Billing'):
		frappe.get_doc(
			{
				'doctype': 'Address',
				'address_title': COMPANY,
				'address_type': 'Billing',
				'address_line1': 'Office 101, Business Bay',
				'city': 'Dubai',
				'country': 'United Arab Emirates',
				'uae_emirate': 'DXB',
				'is_your_company_address': 1,
				'links': [{'link_doctype': 'Company', 'link_name': COMPANY}],
			}
		).insert(ignore_permissions=True)
	if not frappe.db.exists('Address', ADDRESS):
		frappe.get_doc(
			{
				'doctype': 'Address',
				'address_title': CUSTOMER,
				'address_type': 'Billing',
				'address_line1': 'Sheikh Zayed Road',
				'city': 'Dubai',
				'country': 'United Arab Emirates',
				'uae_emirate': 'DXB',
				'links': [{'link_doctype': 'Customer', 'link_name': CUSTOMER}],
			}
		).insert(ignore_permissions=True)
	ensure(
		'Item',
		ITEM,
		{
			'doctype': 'Item',
			'item_code': ITEM,
			'item_name': ITEM,
			'item_group': '_Test Item Group',
			'stock_uom': 'Nos',
			'is_stock_item': 0,
			'uae_item_type_code': 'S',
			'uae_sac_code': '998313',
		},
	)
	ensure(
		'Item',
		ZERO_ITEM,
		{
			'doctype': 'Item',
			'item_code': ZERO_ITEM,
			'item_name': ZERO_ITEM,
			'item_group': '_Test Item Group',
			'stock_uom': 'Nos',
			'is_stock_item': 0,
			'uae_item_type_code': 'S',
			'uae_sac_code': '998313',
		},
	)
	with patch('erpnext.selling.doctype.customer.customer.get_loyalty_programs', return_value=[]):
		ensure(
			'Customer',
			OTHER_CUSTOMER,
			{
				'doctype': 'Customer',
				'customer_name': OTHER_CUSTOMER,
				'customer_group': '_Test Customer Group',
				'territory': '_Test Territory',
				'tax_id': BUYER_TRN,
			},
		)
	frappe.db.set_value(
		'Company',
		COMPANY,
		{'round_off_account': f'Round Off - {ABBR}', 'round_off_cost_center': f'Main - {ABBR}'},
		update_modified=False,
	)
	ensure(
		'Account',
		f'VAT 5% - {ABBR}',
		{
			'doctype': 'Account',
			'account_name': 'VAT 5%',
			'parent_account': f'Duties and Taxes - {ABBR}',
			'company': COMPANY,
			'account_type': 'Tax',
		},
	)
	ensure(
		'Account',
		f'Debtors USD - {ABBR}',
		{
			'doctype': 'Account',
			'account_name': 'Debtors USD',
			'parent_account': f'Accounts Receivable - {ABBR}',
			'company': COMPANY,
			'account_type': 'Receivable',
			'account_currency': 'USD',
		},
	)
	if not frappe.db.exists('UAE E-Invoicing Settings', {'company': COMPANY, 'status': 'Active'}):
		frappe.get_doc(
			{
				'doctype': 'UAE E-Invoicing Settings',
				'company': COMPANY,
				'enabled': 1,
				'trn': SELLER_TRN,
				'legal_registration_type': 'TL',
				'legal_registration_number': 'CN-7654321',
				'legal_registration_authority': 'DED',
				'payee_account_id': PAYEE_IBAN,
				'peppol_participant_id': f'0235:{SELLER_TRN}',
				'environment': 'Sandbox',
				'sync_mode': 'Batches',
				'asp_provider': 'Flick Network',
				'asp_base_url': 'https://flick.test',
				'client_id': 'cid',
				'client_secret': 'csecret',
			}
		).insert(ignore_permissions=True)

	# sites seeded before these fields existed keep their old rows
	frappe.db.set_value('Customer', CUSTOMER, 'uae_legal_registration_authority', 'DED', update_modified=False)
	frappe.db.set_value(
		'UAE E-Invoicing Settings',
		{'company': COMPANY, 'status': 'Active'},
		{'legal_registration_authority': 'DED', 'payee_account_id': PAYEE_IBAN},
		update_modified=False,
	)


def get_settings():
	return frappe.get_doc('UAE E-Invoicing Settings', {'company': COMPANY, 'status': 'Active'})


def make_sales_invoice(submit=True, **overrides):
	doc = {
		'doctype': 'Sales Invoice',
		'company': COMPANY,
		'customer': CUSTOMER,
		'currency': 'AED',
		'posting_date': '2026-08-20',
		'set_posting_time': 1,
		'customer_address': ADDRESS,
		'selling_price_list': '_Test UAE Selling',
		'price_list_currency': 'AED',
		'plc_conversion_rate': 1,
		'uae_vat_category': 'Standard (S)',
		'items': [
			{
				'item_code': ITEM,
				'qty': 2,
				'rate': 100,
				'income_account': f'Sales - {ABBR}',
				'cost_center': f'Main - {ABBR}',
			}
		],
		'taxes': [
			{'charge_type': 'On Net Total', 'account_head': f'VAT 5% - {ABBR}', 'description': 'VAT 5%', 'rate': 5}
		],
	}
	doc.update(overrides)
	si = frappe.get_doc(doc)
	si.insert(ignore_permissions=True)
	if submit:
		si.submit()
	return si
