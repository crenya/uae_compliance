# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""What a company must still fix before going live: settings, scheduler, then
the master data every e-invoice reads. Each check carries the rule id the
submit gate (output_model.validate_model) or the ASP applies, so an empty
report means no invoice is stopped for master data."""

from __future__ import annotations

import frappe
from erpnext.setup.doctype.company.company import get_default_company_address
from frappe import _
from frappe.contacts.doctype.address.address import get_default_address
from frappe.utils.scheduler import is_scheduler_disabled

from uae_compliance.einvoice.output_model import LOCAL_COUNTRY_CODE, _address, peppol_endpoint

SETTINGS = 'UAE E-Invoicing Settings'
# areas, translated when shown
AREAS = SETUP, COMPANY_DATA, CUSTOMERS, ITEMS = 'Setup', 'Company', 'Customers', 'Items'


def execute(filters=None):
	filters = frappe._dict(filters or {})
	data = get_data(filters.company)
	message = _("Ready: nothing stops this company's e-invoices.") if not data else None
	return get_columns(), data, message, None, get_summary(data)


def get_columns():
	return [
		{'label': _('Area'), 'fieldname': 'area', 'fieldtype': 'Data', 'width': 110},
		{'label': _('Document Type'), 'fieldname': 'document_type', 'fieldtype': 'Data', 'width': 170},
		{
			'label': _('Document'),
			'fieldname': 'document',
			'fieldtype': 'Dynamic Link',
			'options': 'document_type',
			'width': 220,
		},
		{'label': _('Problem'), 'fieldname': 'problem', 'fieldtype': 'Data', 'width': 600},
	]


def get_data(company):
	rows = []

	def add(area, doctype, name, problem):
		rows.append(frappe._dict(area=_(area), document_type=doctype, document=name, problem=problem))

	name = frappe.db.get_value(SETTINGS, {'company': company, 'status': 'Active'})
	if not name:
		add(SETUP, SETTINGS, None, _('Create an Active UAE E-Invoicing Settings record for this company'))
		return rows
	settings = frappe.get_doc(SETTINGS, name)
	for problem in setup_problems(settings):
		add(SETUP, SETTINGS, name, problem)
	if is_scheduler_disabled():
		add(SETUP, 'System Settings', None, _('The scheduler is disabled: batches are not sent, statuses not updated'))

	address_name = get_default_company_address(company)
	address = _address(address_name)
	if not (address and address.street and address.city and address.emirate):
		add(
			COMPANY_DATA,
			'Address' if address_name else 'Company',
			address_name or company,
			_('IBR-143-AE: the company address needs address line 1, city and emirate'),
		)

	for customer in frappe.get_all(
		'Customer',
		{'disabled': 0},
		[
			'name',
			'tax_id',
			'uae_peppol_id',
			'uae_legal_registration_type',
			'uae_legal_registration_number',
			'uae_legal_registration_authority',
			'uae_not_subject_to_einvoicing',
			'customer_primary_address',
		],
		order_by='name',
	):
		for problem in customer_problems(customer):
			add(CUSTOMERS, 'Customer', customer.name, problem)

	for item in frappe.get_all(
		'Item',
		{'disabled': 0, 'is_sales_item': 1, 'has_variants': 0},
		['name', 'uae_item_type_code', 'uae_hs_code', 'uae_sac_code'],
		order_by='name',
	):
		for problem in item_problems(item):
			add(ITEMS, 'Item', item.name, problem)
	return rows


def setup_problems(settings):
	problems = []
	if not settings.enabled:
		problems.append(_('E-invoicing is not enabled'))
	trn = (settings.trn or '').strip()
	if not (trn.isdigit() and len(trn) == 15):
		problems.append(_('IBR-SELLER-TRN: the TRN must be 15 digits'))
	if not peppol_endpoint(settings.peppol_participant_id, trn):
		problems.append(_('IBR-SELLER-PEPPOL: set the Peppol participant 0235:<10-digit TIN>'))
	if settings.legal_registration_type == 'TL' and not settings.legal_registration_authority:
		problems.append(_('IBR-172-AE: set the issuing authority of the trade licence (e.g. DED, IFZA)'))
	if not settings.payee_account_id:
		problems.append(_('IBR-192-AE: set the Payee Account (IBAN) for credit-transfer payments'))
	oauth = settings.auth_method != 'API Key'
	credentials = (
		(settings.client_id and settings.get_password('client_secret', raise_exception=False))
		if oauth
		else settings.get_password('api_key', raise_exception=False)
	)
	if not credentials:
		problems.append(_('Enter the ASP credentials'))
	if settings.environment != 'Production':
		problems.append(
			_('Environment is {0}: switch to Production with production credentials to go live').format(
				_(settings.environment)
			)
		)
	return problems


def customer_problems(customer):
	problems = []
	trn = (customer.tax_id or '').strip()
	if customer.uae_not_subject_to_einvoicing:
		pass  # reported to the FTA with the predefined participant 9900000098
	elif not (trn or customer.uae_peppol_id):
		problems.append(_('IBR-BUYER-ID: set the Tax ID (TRN) or a Peppol ID'))
	elif trn and not (trn.isdigit() and len(trn) == 15) and not customer.uae_peppol_id:
		problems.append(_('The Tax ID must be the 15-digit TRN, or set a Peppol ID'))
	address = _address(customer.customer_primary_address or get_default_address('Customer', customer.name))
	if address and address.country_code == LOCAL_COUNTRY_CODE and not address.emirate:
		problems.append(_('IBR-EMIRATE: the customer address in the UAE needs its emirate'))
	if (
		customer.uae_legal_registration_type == 'TL'
		and customer.uae_legal_registration_number
		and not customer.uae_legal_registration_authority
	):
		problems.append(_("IBR-101-AE: set the issuing authority of the customer's trade licence"))
	return problems


def item_problems(item):
	kind = item.uae_item_type_code
	if kind == 'G' and not item.uae_hs_code:
		return [_('IBR-ITEM-TYPE: goods need an HS code')]
	if kind == 'S' and not item.uae_sac_code:
		return [_('IBR-ITEM-TYPE: services need a SAC code')]
	if kind == 'B' and not (item.uae_hs_code and item.uae_sac_code):
		return [_('IBR-ITEM-TYPE: items of type Both need HS and SAC codes')]
	return []


def get_summary(data):
	counts = {_(area): len([row for row in data if row.area == _(area)]) for area in AREAS}
	return [
		{'label': label, 'value': count, 'datatype': 'Int', 'indicator': 'Red' if count else 'Green'}
		for label, count in counts.items()
	]
