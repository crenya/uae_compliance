# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Render a UAEInvoice model as PINT AE (UBL 2.1) XML.

Spec: Peppol PINT AE Billing v1.1.x (https://docs.peppol.eu/poac/ae/pint-ae/bis/).
Element order follows the UBL 2.1 XSD sequence exactly — the bundled schemas
are used by validate_against_xsd() and by the test-suite.
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal

from lxml import etree

from uae_compliance.einvoice.output_model import DEFAULT_STANDARD_RATE, UAEInvoice, q2

CUSTOMIZATION_ID = 'urn:peppol:pint:billing-1@ae-1'
SELF_BILLING_CUSTOMIZATION_ID = 'urn:peppol:pint:selfbilling-1@ae-1'
PROFILE_ID = 'urn:peppol:bis:billing'
SELF_BILLING_PROFILE_ID = 'urn:peppol:bis:selfbilling'
ENDPOINT_SCHEME = '0235'
TAX_SCHEME = 'VAT'
LOCAL_CURRENCY = 'AED'
# PINT AE / TDD 1.0.5 is mandatory from this day (UAE MoF, published 17 Nov 2026); until then
# the validator in force is 1.0.4
PINT_AE_1_0_5_FROM = date(2026, 12, 3)

NS_INVOICE = 'urn:oasis:names:specification:ubl:schema:xsd:Invoice-2'
NS_CREDIT_NOTE = 'urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2'
NS_CAC = 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2'
NS_CBC = 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2'

XSD_DIR = os.path.join(os.path.dirname(__file__), 'xsd', 'maindoc')
_schemas: dict[str, etree.XMLSchema] = {}


def _cbc(parent, tag: str, text, **attrs):
	el = etree.SubElement(parent, f'{{{NS_CBC}}}{tag}', **{k: v for k, v in attrs.items() if v})
	el.text = str(text)
	return el


def _cac(parent, tag: str):
	return etree.SubElement(parent, f'{{{NS_CAC}}}{tag}')


def _amount(parent, tag: str, value: Decimal, currency: str):
	return _cbc(parent, tag, f'{value:.2f}', currencyID=currency)


def _in_aed(model: UAEInvoice, value: Decimal) -> Decimal:
	"""An amount in the tax accounting currency, AED, at the invoice's exchange rate."""
	if model.currency == LOCAL_CURRENCY or not model.exchange_rate:
		return value
	return q2(value * model.exchange_rate)


def _percent(value: Decimal) -> str:
	return f'{value.normalize():f}' if value != value.to_integral() else str(int(value))


def _qty(value: Decimal) -> str:
	return f'{value.normalize():f}' if value != value.to_integral() else str(int(value))


def build_invoice_xml(model: UAEInvoice, today: date | None = None) -> str:
	credit = model.is_credit_note
	root_ns = NS_CREDIT_NOTE if credit else NS_INVOICE
	root = etree.Element(
		f'{{{root_ns}}}{"CreditNote" if credit else "Invoice"}', nsmap={None: root_ns, 'cac': NS_CAC, 'cbc': NS_CBC}
	)
	cur = model.currency

	# self-billing has its own specification and process (PINT AE-SB, aligned-ibrp-001/002-ae)
	_cbc(root, 'CustomizationID', SELF_BILLING_CUSTOMIZATION_ID if model.self_billed else CUSTOMIZATION_ID)
	_cbc(root, 'ProfileID', SELF_BILLING_PROFILE_ID if model.self_billed else PROFILE_ID)
	_cbc(root, 'ProfileExecutionID', model.profile_execution_id)
	_cbc(root, 'ID', model.id)
	if model.uuid:
		_cbc(root, 'UUID', model.uuid)
	_cbc(root, 'IssueDate', model.issue_date.isoformat())
	_cbc(root, 'IssueTime', model.issue_time)
	if credit:
		# no VAT point date on a credit note (ibr-124-ae)
		_cbc(root, 'CreditNoteTypeCode', model.invoice_type_code)
		if model.note:
			_cbc(root, 'Note', model.note)
	else:
		# Invoice XSD sequence: IssueTime, DueDate, InvoiceTypeCode, Note, TaxPointDate, DocumentCurrencyCode ...
		_cbc(root, 'DueDate', model.due_date.isoformat())
		_cbc(root, 'InvoiceTypeCode', model.invoice_type_code)
		if model.note:
			_cbc(root, 'Note', model.note)
		_tax_point_date(root, model)
	_cbc(root, 'DocumentCurrencyCode', cur)
	# only when it differs from the invoice currency (ibr-077)
	if cur != LOCAL_CURRENCY:
		_cbc(root, 'TaxCurrencyCode', LOCAL_CURRENCY)
	_cbc(root, 'BuyerReference', model.buyer_reference)
	if credit and model.credit_note_reason_code:
		# BTAE-03 (ibr-158-ae); XSD: BuyerReference, InvoicePeriod, DiscrepancyResponse, BillingReference
		_cbc(_cac(root, 'DiscrepancyResponse'), 'ResponseCode', model.credit_note_reason_code)
	# the advance invoices a final invoice deducts (IBT-025/026, guidelines Appendix 5)
	if not credit:
		for advance_id, advance_date in model.advance_references:
			ref = _cac(_cac(root, 'BillingReference'), 'InvoiceDocumentReference')
			_cbc(ref, 'ID', advance_id)
			_cbc(ref, 'IssueDate', advance_date)
	if credit and model.billing_reference_id:
		ref = _cac(_cac(root, 'BillingReference'), 'InvoiceDocumentReference')
		_cbc(ref, 'ID', model.billing_reference_id)
		if model.billing_reference_date:
			_cbc(ref, 'IssueDate', model.billing_reference_date)

	if cur != LOCAL_CURRENCY:
		# invoice total with VAT in AED (BTAE-20, ibr-175-ae)
		aed_total = _cac(root, 'AdditionalDocumentReference')
		_cbc(aed_total, 'ID', LOCAL_CURRENCY)
		_cbc(aed_total, 'DocumentTypeCode', 'aedtotal-incl-vat')
		_cbc(aed_total, 'DocumentDescription', f'{_in_aed(model, model.tax_inclusive_amount):.2f}')

	_party(root, 'AccountingSupplierParty', model.seller)
	_party(root, 'AccountingCustomerParty', model.buyer)

	if model.delivery:
		_delivery(root, model.delivery)
	means = _cac(root, 'PaymentMeans')
	_cbc(means, 'PaymentMeansCode', model.payment_means_code)
	if model.payee_account:
		_cbc(_cac(means, 'PayeeFinancialAccount'), 'ID', model.payee_account)

	if model.exchange_rate is not None and cur != LOCAL_CURRENCY:
		rate = _cac(root, 'TaxExchangeRate')
		_cbc(rate, 'SourceCurrencyCode', cur)
		_cbc(rate, 'TargetCurrencyCode', LOCAL_CURRENCY)
		_cbc(rate, 'CalculationRate', f'{model.exchange_rate:f}')

	# one document allowance per VAT category and rate, so each breakdown is taxed after its
	# share of the discount (aligned-ibrp-s-08, z-08, e-08, o-08); a reverse charge allowance has
	# the rate 0 under 1.0.4 and a rate above zero under 1.0.5 (aligned-ibrp-ae-06, Change 8)
	discounts: dict[tuple[str, Decimal], tuple[Decimal, str]] = {}
	for ln in model.lines:
		if ln.discount:
			amount, reason = discounts.get((ln.vat_category, ln.vat_rate), (Decimal('0'), ln.exemption_reason_code))
			discounts[(ln.vat_category, ln.vat_rate)] = (amount + ln.discount, reason)
	for (category, rate), (amount, reason) in sorted(discounts.items()):
		if category == 'AE' and (today or date.today()) >= PINT_AE_1_0_5_FROM:
			rate = DEFAULT_STANDARD_RATE
		ac = _cac(root, 'AllowanceCharge')
		_cbc(ac, 'ChargeIndicator', 'false')
		_cbc(ac, 'AllowanceChargeReason', model.allowance_reason)
		_amount(ac, 'Amount', amount, cur)
		_tax_category(ac, 'TaxCategory', category, rate, reason)

	tax_total = _cac(root, 'TaxTotal')
	_amount(tax_total, 'TaxAmount', model.tax_amount, cur)
	for sub in model.tax_subtotals:
		st = _cac(tax_total, 'TaxSubtotal')
		_amount(st, 'TaxableAmount', sub.taxable_amount, cur)
		_amount(st, 'TaxAmount', sub.tax_amount, cur)
		exemption = next(
			(
				ln.exemption_reason_code
				for ln in model.lines
				if ln.vat_category == sub.category and ln.exemption_reason_code
			),
			'',
		)
		_tax_category(st, 'TaxCategory', sub.category, sub.rate, exemption)

	if cur != LOCAL_CURRENCY:
		# invoice total VAT in the tax accounting currency (IBG-37, ibr-175-ae)
		_amount(_cac(root, 'TaxTotal'), 'TaxAmount', _in_aed(model, model.tax_amount), LOCAL_CURRENCY)

	total = _cac(root, 'LegalMonetaryTotal')
	_amount(total, 'LineExtensionAmount', model.line_extension_amount, cur)
	_amount(total, 'TaxExclusiveAmount', model.tax_exclusive_amount, cur)
	_amount(total, 'TaxInclusiveAmount', model.tax_inclusive_amount, cur)
	if model.allowance_total_amount > 0:
		_amount(total, 'AllowanceTotalAmount', model.allowance_total_amount, cur)
	if model.rounding_amount:
		_amount(total, 'PayableRoundingAmount', model.rounding_amount, cur)
	_amount(total, 'PayableAmount', model.payable_amount, cur)

	for ln in model.lines:
		line = _cac(root, 'CreditNoteLine' if credit else 'InvoiceLine')
		_cbc(line, 'ID', ln.id)
		_cbc(line, 'CreditedQuantity' if credit else 'InvoicedQuantity', _qty(ln.quantity), unitCode=_unit_code(ln.uom))
		_amount(line, 'LineExtensionAmount', ln.net_amount + ln.excise, cur)
		if ln.excise:
			# the excise is a charge on its line (ibr-147-ae); the line's VAT category applies to it
			excise = _cac(line, 'AllowanceCharge')
			_cbc(excise, 'ChargeIndicator', 'true')
			_cbc(excise, 'AllowanceChargeReason', 'Excise Tax')
			_amount(excise, 'Amount', ln.excise, cur)
		item = _cac(line, 'Item')
		if ln.description:
			_cbc(item, 'Description', ln.description)
		_cbc(item, 'Name', ln.name)
		reverse_charge = ln.vat_category == 'AE'
		# the GTIN, scheme 0160, required for reverse charge (ibr-174-ae)
		if reverse_charge and ln.gtin:
			_cbc(_cac(item, 'StandardItemIdentification'), 'ID', ln.gtin, schemeID='0160')
		# service accounting code (BTAE-17) with scheme SAC (ibr-189-ae)
		if ln.sac_code:
			_cbc(_cac(item, 'AdditionalItemIdentification'), 'ID', ln.sac_code, schemeID='SAC')
		# goods type of a reverse charge (BTAE-09, ibr-166-ae); PINT AE classifies items by HS only (ibr-188-ae)
		if (reverse_charge and ln.rcm_nature_code) or ln.hs_code:
			classification = _cac(item, 'CommodityClassification')
			if reverse_charge and ln.rcm_nature_code:
				_cbc(classification, 'NatureCode', ln.rcm_nature_code)
			if ln.hs_code:
				_cbc(classification, 'ItemClassificationCode', ln.hs_code, listID='HS')
		# an exempt line names its exemption reason (ibr-167-ae)
		_tax_category(item, 'ClassifiedTaxCategory', ln.vat_category, ln.vat_rate, ln.exemption_reason_code)
		# net price per one unit, with the gross price as base amount (ibr-126-ae)
		# and the item discount as amount: net = gross - discount (aligned-ibrp-004)
		gross = ln.gross_price if ln.gross_price and ln.gross_price > ln.unit_price else ln.unit_price
		price = _cac(line, 'Price')
		_amount(price, 'PriceAmount', ln.unit_price, cur)
		_cbc(price, 'BaseQuantity', '1', unitCode=_unit_code(ln.uom))
		price_allowance = _cac(price, 'AllowanceCharge')
		_cbc(price_allowance, 'ChargeIndicator', 'false')
		_amount(price_allowance, 'Amount', gross - ln.unit_price, cur)
		_amount(price_allowance, 'BaseAmount', gross, cur)
		# line amounts in AED (BTAE-10, BTAE-08), required on every line
		extension = _cac(line, 'ItemPriceExtension')
		_amount(extension, 'Amount', _in_aed(model, ln.net_amount + ln.excise), LOCAL_CURRENCY)
		# an exempt line has no VAT line amount (ibr-163-ae)
		if ln.vat_category != 'E':
			_amount(_cac(extension, 'TaxTotal'), 'TaxAmount', _in_aed(model, ln.tax_amount), LOCAL_CURRENCY)

	return etree.tostring(root, pretty_print=True, xml_declaration=True, encoding='UTF-8').decode()


UNIT_CODES = {
	'nos': 'C62',
	'unit': 'C62',
	'each': 'EA',
	'kg': 'KGM',
	'litre': 'LTR',
	'meter': 'MTR',
	'hour': 'HUR',
	'box': 'BX',
	'pcs': 'C62',
}


def _unit_code(uom: str) -> str:
	"""UN/ECE Rec 20 code; ERPNext UOMs are free text so fall back to C62 (unit)."""
	return UNIT_CODES.get((uom or '').lower(), uom if uom and uom.isupper() and len(uom) <= 3 else 'C62')


def _delivery(root, a):
	"""Deliver-to address (IBG-15): street, city and region for an export (ibr-152-ae)."""
	address = _cac(_cac(_cac(root, 'Delivery'), 'DeliveryLocation'), 'Address')
	for tag, value in (
		('StreetName', a.street),
		('AdditionalStreetName', a.additional_street),
		('CityName', a.city),
		('PostalZone', a.postal_zone),
		('CountrySubentity', a.emirate),
	):
		if value:
			_cbc(address, tag, value)
	if a.country_code:
		_cbc(_cac(address, 'Country'), 'IdentificationCode', a.country_code)


def _tax_point_date(root, model: UAEInvoice):
	"""VAT point date (IBT-007), reported only when it is before the issue date (ibr-141-ae)
	and never on a credit note, type 381 or 81 (ibr-124-ae)."""
	if model.is_credit_note:
		return
	if model.tax_point_date and model.tax_point_date < model.issue_date:
		_cbc(root, 'TaxPointDate', model.tax_point_date.isoformat())


def _party(parent, tag: str, party):
	container = _cac(parent, tag)
	el = _cac(container, 'Party')
	if party.peppol_id:
		scheme, _, identifier = party.peppol_id.partition(':')
		_cbc(el, 'EndpointID', identifier or scheme, schemeID=scheme if identifier else ENDPOINT_SCHEME)
	for scheme_code, id_value in party.additional_ids:
		_cbc(_cac(el, 'PartyIdentification'), 'ID', id_value, schemeID=scheme_code)
	_cbc(_cac(el, 'PartyName'), 'Name', party.name)
	if party.address:
		addr = _cac(el, 'PostalAddress')
		a = party.address
		if a.street:
			_cbc(addr, 'StreetName', a.street)
		if a.additional_street:
			_cbc(addr, 'AdditionalStreetName', a.additional_street)
		if a.city:
			_cbc(addr, 'CityName', a.city)
		if a.postal_zone:
			_cbc(addr, 'PostalZone', a.postal_zone)
		if a.emirate:
			_cbc(addr, 'CountrySubentity', a.emirate)
		if a.country_code:
			_cbc(_cac(addr, 'Country'), 'IdentificationCode', a.country_code)
	if party.trn:
		pts = _cac(el, 'PartyTaxScheme')
		_cbc(pts, 'CompanyID', party.trn)
		_cbc(_cac(pts, 'TaxScheme'), 'ID', TAX_SCHEME)
	legal = _cac(el, 'PartyLegalEntity')
	_cbc(legal, 'RegistrationName', party.name)
	if party.legal_registration_number:
		attrs = {'schemeAgencyID': party.legal_registration_type}
		if party.legal_registration_authority:
			attrs['schemeAgencyName'] = party.legal_registration_authority
		_cbc(legal, 'CompanyID', party.legal_registration_number, **attrs)
	return el


def _tax_category(parent, tag: str, code: str, percent: Decimal, exemption_reason_code: str = ''):
	cat = _cac(parent, tag)
	_cbc(cat, 'ID', code)
	# exempt and not-subject carry no rate (aligned-ibrp-e-05/o-05, ibr-121-ae, aligned-ibrp-o-11-ae)
	if code not in ('E', 'O'):
		_cbc(cat, 'Percent', _percent(percent))
	if exemption_reason_code and code in ('E', 'O', 'AE', 'Z'):
		_cbc(cat, 'TaxExemptionReasonCode', exemption_reason_code)
	_cbc(_cac(cat, 'TaxScheme'), 'ID', TAX_SCHEME)
	return cat


def validate_against_xsd(xml: str) -> list[str]:
	"""Return XSD error messages (empty list == schema-valid)."""
	doc = etree.fromstring(xml.encode() if isinstance(xml, str) else xml)
	key = 'UBL-CreditNote-2.1.xsd' if doc.tag.endswith('}CreditNote') else 'UBL-Invoice-2.1.xsd'
	if key not in _schemas:
		_schemas[key] = etree.XMLSchema(etree.parse(os.path.join(XSD_DIR, key)))
	schema = _schemas[key]
	schema.validate(doc)
	return [str(e.message) for e in schema.error_log]
