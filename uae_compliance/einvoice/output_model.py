# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""ASP-agnostic invoice model built from a Sales Invoice.

One source of truth for both the PINT AE XML builder and provider payloads.
All money is Decimal quantised to 2 dp (AED); validation rules mirror the
PINT AE / UAE MoF mandatory-field requirements and are reported as a list of
"RULE-ID: message" strings so the UI can show them all at once.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe.utils import cint, flt, get_time

VAT_CATEGORIES = ('S', 'Z', 'E', 'O', 'AE')
# PINT AE Aligned-TaxExemptionCodes (Art. 46: financial services, residential, bare land, local transport)
EXEMPTION_REASONS = ('DL8.46.1', 'DL8.46.2', 'DL8.46.3', 'DL8.46.4')
# PINT AE GoodsType: goods under the domestic reverse charge (Art. 48)
# PINT AE 1.0.5 (Change 7) adds DL8.48.8.3 Metal Scrap Trading (Cabinet Decision No. 153 of 2025)
REVERSE_CHARGE_GOODS = ('DL8.48.3.1', 'DL8.48.3.2', 'DL8.48.3.3', 'DL8.48.8.1', 'DL8.48.8.2', 'DL8.48.8.3')
TRANSACTION_FLAGS = (
	'free_trade_zone',
	'deemed_supply',
	'profit_margin',
	'summary',
	'continuous_supply',
	'disclosed_agent',
	'ecommerce',
	'export',
)
DEFAULT_STANDARD_RATE = Decimal('5')
DEFAULT_PAYMENT_MEANS = '30'  # UNTDID 4461: credit transfer
LOCAL_CURRENCY = 'AED'
LOCAL_COUNTRY_CODE = 'AE'
# PINT AE Reasons for credit note (BTAE-03, ibr-001-ae); VD = volume discount, without an original
CREDIT_NOTE_REASONS = ('DL8.61.1.A', 'DL8.61.1.B', 'DL8.61.1.C', 'DL8.61.1.D', 'DL8.61.1.E', 'VD')
VOLUME_DISCOUNT = 'VD'


def q2(value) -> Decimal:
	return Decimal(str(value or 0)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def q6(value) -> Decimal:
	return Decimal(str(value or 0)).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)


def category_code(label: str | None) -> str:
	"""'Standard (S)' -> 'S'; blank -> 'S'."""
	label = (label or '').strip()
	if not label:
		return 'S'
	return label.rsplit('(', 1)[-1].rstrip(')').strip() if '(' in label else label


class InvoiceValidationError(Exception):
	def __init__(self, errors):
		self.errors = list(errors)
		super().__init__('; '.join(self.errors))


@dataclass(frozen=True)
class Address:
	street: str
	additional_street: str
	city: str
	postal_zone: str
	emirate: str
	country_code: str


@dataclass(frozen=True)
class Party:
	name: str
	trn: str
	peppol_id: str
	legal_registration_type: str
	legal_registration_number: str
	address: Address | None
	# issuing authority of a trade licence (BTAE-11/12), e.g. DED, IFZA
	legal_registration_authority: str = ''
	additional_ids: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class InvoiceLine:
	id: str
	name: str
	description: str
	quantity: Decimal
	uom: str
	unit_price: Decimal
	net_amount: Decimal
	vat_category: str
	vat_rate: Decimal
	tax_amount: Decimal
	item_type_code: str
	hs_code: str
	sac_code: str
	exemption_reason_code: str
	rcm_nature_code: str
	# Item standard identifier (IBT-157), the GTIN; required for reverse charge (ibr-174-ae)
	gtin: str = ''
	# this line's share of the document discount (ERPNext amount - net_amount), reported as a document allowance
	discount: Decimal = Decimal('0')
	# Excise Tax on the line, a line charge inside its net amount: VAT is charged on it (FDL Art. 34)
	excise: Decimal = Decimal('0')
	# unit price before the item discount (IBT-148); None or not above unit_price means no discount
	gross_price: Decimal | None = None


@dataclass(frozen=True)
class TaxSubtotal:
	category: str
	rate: Decimal
	taxable_amount: Decimal
	tax_amount: Decimal


@dataclass(frozen=True)
class UAEInvoice:
	id: str
	uuid: str
	issue_date: date
	issue_time: str
	due_date: date
	tax_point_date: date | None
	invoice_type_code: str
	currency: str
	exchange_rate: Decimal | None
	profile_execution_id: str
	buyer_reference: str
	billing_reference_id: str
	billing_reference_date: str
	credit_note_reason_code: str
	note: str
	payment_means_code: str
	seller: Party
	buyer: Party
	lines: tuple[InvoiceLine, ...]
	tax_subtotals: tuple[TaxSubtotal, ...]
	line_extension_amount: Decimal
	tax_exclusive_amount: Decimal
	tax_inclusive_amount: Decimal
	allowance_total_amount: Decimal
	tax_amount: Decimal
	rounding_amount: Decimal
	payable_amount: Decimal
	# Payment account identifier (IBT-084), required for a credit transfer (ibr-192-ae)
	payee_account: str = ''
	# deliver-to address of an export (IBG-15, ibr-152-ae)
	delivery: Address | None = None
	# advance invoices this final invoice deducts (IBT-025/026), MoF e-invoicing guidelines Appendix 5
	advance_references: tuple[tuple[str, str], ...] = ()
	advance_errors: tuple[str, ...] = ()
	allowance_reason: str = 'Discount'
	self_billed: bool = False
	self_billing_errors: tuple[str, ...] = ()

	@property
	def is_credit_note(self) -> bool:
		return self.invoice_type_code in ('381', '81', SELF_BILLED_CREDIT_NOTE)


# --------------------------------------------------------------------------- build


def build_model(si, settings) -> UAEInvoice:
	"""si: Sales Invoice document; settings: UAE E-Invoicing Settings document."""
	excise_account = settings.get('excise_account') or ''
	standard_rate = _standard_rate(si, excise_account)
	excise = _line_excise(si, excise_account)
	lines = tuple(
		_line(idx, item, si, standard_rate, excise.get(idx, q2(0)))
		for idx, item in enumerate(si.get('items') or [], start=1)
	)
	subtotals = _subtotals(lines)
	tax_amount = q2(sum((s.tax_amount for s in subtotals), Decimal('0')))
	line_extension = q2(sum((ln.net_amount + ln.excise for ln in lines), Decimal('0')))
	# the excise is inside the lines, so it is in the amount VAT is charged on
	tax_exclusive = q2(q2(abs(flt(si.get('net_total')))) + sum((ln.excise for ln in lines), Decimal('0')))
	tax_inclusive = q2(tax_exclusive + tax_amount)
	# a 380/381 must not hold only exempt / out-of-scope lines (ibr-151-ae): those are 480/81
	all_out_of_scope = bool(lines) and all(ln.vat_category in ('E', 'O') for ln in lines)
	is_return = cint(si.get('is_return'))
	# signed, like ERPNext's: 210.40 rounded down to 210 is -0.40; a credit note's amounts are negated
	rounding = q2(0)
	if not cint(si.get('disable_rounded_total')):
		rounding = q2((-1 if is_return else 1) * flt(si.get('rounding_adjustment')))
	# a Purchase Invoice is e-invoiced by us on the supplier's behalf: self-billing (PINT AE-SB)
	self_billed = si.get('doctype') == 'Purchase Invoice'
	if self_billed:
		type_code = SELF_BILLED_CREDIT_NOTE if is_return else SELF_BILLED_INVOICE
	elif is_return:
		type_code = '81' if all_out_of_scope else '381'
	else:
		type_code = '480' if all_out_of_scope else '380'
	ref = si.get('return_against') or ''
	ref_date = frappe.db.get_value(si.get('doctype') or 'Sales Invoice', ref, 'posting_date') if ref else None
	posting_date = _as_date(si.get('posting_date'))
	advance_references, advance_errors = _advances(si, lines)
	advance_note = (
		'Advance invoice ' + ', '.join(ref for ref, _ in advance_references) + ' adjusted' if advance_references else ''
	)

	return UAEInvoice(
		id=si.get('name') or '',
		uuid='',
		issue_date=posting_date,
		# xs:time needs a two-digit hour: str(timedelta) gives '8:44:49' before 10 am (ibr-119)
		issue_time=get_time(si.get('posting_time') or '00:00:00').strftime('%H:%M:%S'),
		due_date=_as_date(si.get('due_date')) or posting_date,
		# only a date before the issue date is reported (ibr-141-ae)
		tax_point_date=_as_date(si.get('uae_tax_point_date')),
		invoice_type_code=type_code,
		currency=si.get('currency') or LOCAL_CURRENCY,
		exchange_rate=None
		if (si.get('currency') or LOCAL_CURRENCY) == LOCAL_CURRENCY
		else q6(si.get('conversion_rate')),
		profile_execution_id=''.join('1' if cint(si.get(f'uae_transaction_{f}')) else '0' for f in TRANSACTION_FLAGS),
		buyer_reference=(si.get('name') if self_billed else si.get('po_no')) or si.get('name') or '',
		billing_reference_id=ref,
		billing_reference_date=str(ref_date or ''),
		# 'DL8.61.1.A - Supply cancelled' -> 'DL8.61.1.A'
		credit_note_reason_code=(si.get('uae_credit_note_reason_code') or '').split(' - ')[0].strip(),
		note='\n'.join(text for text in (si.get('remarks'), advance_note) if text),
		payment_means_code=_payment_means(si),
		seller=_supplier_seller(si) if self_billed else _seller(si, settings),
		buyer=_company_buyer(si, settings) if self_billed else _buyer(si),
		lines=lines,
		tax_subtotals=subtotals,
		line_extension_amount=line_extension,
		tax_exclusive_amount=tax_exclusive,
		tax_inclusive_amount=tax_inclusive,
		allowance_total_amount=q2(sum((ln.discount for ln in lines), Decimal('0'))),
		tax_amount=tax_amount,
		rounding_amount=rounding,
		payable_amount=q2(tax_inclusive + rounding),
		# the payee is the seller: the supplier's account when we self-bill
		payee_account=_supplier_iban(si) if self_billed else (settings.get('payee_account_id') or '').strip(),
		delivery=_address(si.get('shipping_address_name') or si.get('customer_address'))
		if cint(si.get('uae_transaction_export'))
		else None,
		advance_references=advance_references,
		advance_errors=advance_errors,
		allowance_reason='Advance payment adjustment ' + ', '.join(ref for ref, _ in advance_references)
		if advance_references
		else 'Discount',
		self_billed=self_billed,
		self_billing_errors=_self_billing_errors(si, lines) if self_billed else (),
	)


# PINT AE-SB (docs.peppol.eu/poac/ae/pint-ae-sb): the buyer issues the tax invoice for the supplier
SELF_BILLED_INVOICE = '389'
SELF_BILLED_CREDIT_NOTE = '261'


def _supplier_seller(pi) -> Party:
	"""The supplier as the seller of a self-billed invoice."""
	supplier = pi.get('supplier')
	s = (
		frappe.db.get_value(
			'Supplier',
			supplier,
			[
				'supplier_name',
				'tax_id',
				'uae_peppol_id',
				'uae_legal_registration_type',
				'uae_legal_registration_number',
				'uae_legal_registration_authority',
				'supplier_primary_address',
			],
			as_dict=True,
		)
		or frappe._dict()
	)
	trn = (pi.get('tax_id') or s.tax_id or '').strip()
	return Party(
		name=pi.get('supplier_name') or s.supplier_name or supplier or '',
		trn=trn,
		peppol_id=peppol_endpoint(s.uae_peppol_id, trn),
		legal_registration_type=s.uae_legal_registration_type or '',
		legal_registration_number=s.uae_legal_registration_number or '',
		legal_registration_authority=s.uae_legal_registration_authority or '',
		address=_address(pi.get('supplier_address') or s.supplier_primary_address),
	)


def _company_buyer(pi, settings) -> Party:
	"""Our company as the buyer of a self-billed invoice."""
	from erpnext.setup.doctype.company.company import get_default_company_address

	company = pi.get('company')
	return Party(
		name=frappe.db.get_value('Company', company, 'company_name') or company or '',
		trn=settings.get('trn') or '',
		peppol_id=peppol_endpoint(settings.get('peppol_participant_id'), settings.get('trn')),
		legal_registration_type=settings.get('legal_registration_type') or '',
		legal_registration_number=settings.get('legal_registration_number') or '',
		legal_registration_authority=settings.get('legal_registration_authority') or '',
		address=_address(pi.get('billing_address') or get_default_company_address(company)),
	)


def _supplier_iban(pi) -> str:
	"""The supplier's default bank account IBAN, where we pay the self-billed invoice."""
	accounts = frappe.get_all(
		'Bank Account',
		{'party_type': 'Supplier', 'party': pi.get('supplier'), 'disabled': 0},
		['iban', 'bank_account_no'],
		order_by='is_default desc, creation asc',
	)
	return next(((a.iban or a.bank_account_no or '').strip() for a in accounts if a.iban or a.bank_account_no), '')


def _self_billing_errors(pi, lines) -> tuple[str, ...]:
	"""MoF E-Invoicing Guidelines 10.3: only under an agreement with a VAT-registered supplier,
	and never for out-of-scope supplies (no self-billed commercial invoice)."""
	errors = []
	if not cint(frappe.db.get_value('Supplier', pi.get('supplier'), 'uae_self_billing')):
		errors.append(
			'UAE-SELF-BILLING: the supplier has no self-billing agreement (tick Self-Billing on the Supplier)'
		)
	if lines and all(ln.vat_category in ('E', 'O') for ln in lines):
		errors.append('UAE-SELF-BILLING: out-of-scope or exempt-only supplies cannot be self-billed')
	return tuple(errors)


# an advance invoice is deductible once the FTA has it, or it is on its way
E_INVOICED = ('Submitted', 'Accepted', 'Accepted with warnings')


def _advances(si, lines) -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
	"""The advance invoices a final invoice deducts and what is wrong with them. The advance had
	its own tax invoice when it was received; the final invoice covers only the balance
	(UAE Electronic Invoicing Guidelines V1.1, Appendix 5, 17.1)."""
	rows = si.get('uae_advance_deductions') or []
	if not rows:
		return (), ()
	errors = []
	if cint(si.get('is_return')):
		errors.append('UAE-ADVANCE: a credit note cannot deduct an advance')
	if len({(ln.vat_category, ln.vat_rate) for ln in lines}) > 1:
		errors.append('UAE-ADVANCE: an invoice that deducts an advance must have a single VAT category and rate')
	references = []
	deducted: dict[str, float] = {}
	for row in rows:
		deducted[row.get('advance_invoice')] = deducted.get(row.get('advance_invoice'), 0) + flt(row.get('amount'))
	for name, amount in deducted.items():
		advance = frappe.db.get_value(
			'Sales Invoice',
			name,
			['docstatus', 'is_return', 'customer', 'company', 'net_total', 'posting_date', 'uae_status'],
			as_dict=True,
		)
		if not advance or advance.docstatus != 1 or advance.is_return:
			errors.append(f'UAE-ADVANCE: {name} is not a submitted tax invoice')
			continue
		if (advance.customer, advance.company) != (si.get('customer'), si.get('company')):
			errors.append(f'UAE-ADVANCE: {name} is an invoice of another customer or company')
		if advance.uae_status not in E_INVOICED:
			errors.append(f'UAE-ADVANCE: {name} has not been e-invoiced ({advance.uae_status or "no status"})')
		elsewhere = frappe.db.sql(
			"""select coalesce(sum(d.amount), 0) from `tabUAE Advance Deduction` d
			join `tabSales Invoice` s on s.name = d.parent
			where d.parenttype = 'Sales Invoice' and d.advance_invoice = %s and s.docstatus = 1 and s.name != %s""",
			(name, si.get('name') or ''),
		)[0][0]
		if amount <= 0 or flt(elsewhere) + amount > flt(advance.net_total) + 0.001:
			errors.append(
				f'UAE-ADVANCE: {name} has {flt(advance.net_total) - flt(elsewhere):.2f} left to deduct, not {amount:.2f}'
			)
		references.append((name, str(advance.posting_date)))
	return tuple(references), tuple(errors)


def _as_date(value):
	if not value:
		return None
	return value if isinstance(value, date) else frappe.utils.getdate(value)


def _line_excise(si, excise_account: str) -> dict[int, Decimal]:
	"""Excise Tax per line index. ERPNext 16 gives each tax row's amount per invoice line in
	company currency: in memory while the invoice is computed, then in its Item Wise Tax
	Detail rows."""
	if not excise_account:
		return {}
	items = list(si.get('items') or [])
	excise_rows = {tax.get('name') for tax in si.get('taxes') or [] if tax.get('account_head') == excise_account}
	if not excise_rows:
		return {}
	by_line: dict[int, float] = {}
	computed = si.get('_item_wise_tax_details')
	for idx, item in enumerate(items, start=1):
		if computed:
			amount = sum(
				flt(detail.amount)
				for detail in computed
				if (detail.item is item or (item.get('name') and detail.item.get('name') == item.get('name')))
				and detail.tax.get('account_head') == excise_account
			)
		else:
			amount = sum(
				flt(detail.get('amount'))
				for detail in si.get('item_wise_tax_details') or []
				if detail.get('item_row') == item.get('name') and detail.get('tax_row') in excise_rows
			)
		if amount:
			by_line[idx] = amount / (flt(si.get('conversion_rate')) or 1)
	return {idx: q2(abs(amount)) for idx, amount in by_line.items()}


def _standard_rate(si, excise_account: str = '') -> Decimal:
	for tax in si.get('taxes') or []:
		if tax.get('account_head') == excise_account and excise_account:
			continue
		if flt(tax.get('rate')) > 0:
			return Decimal(str(tax.get('rate')))
	return DEFAULT_STANDARD_RATE


def _line(idx: int, item, si, standard_rate: Decimal, excise: Decimal = Decimal('0')) -> InvoiceLine:
	template = item.get('item_tax_template')
	tpl = (
		frappe.db.get_value(
			'Item Tax Template',
			template,
			['uae_vat_category', 'uae_vat_exemption_reason_code', 'uae_rcm_nature_code'],
			as_dict=True,
		)
		if template
		else None
	)
	category = category_code(
		item.get('uae_vat_category') or (tpl and tpl.uae_vat_category) or si.get('uae_vat_category')
	)
	rate = standard_rate if category == 'S' else Decimal('0')
	net = q2(abs(flt(item.get('amount'))))
	# ERPNext spreads a document discount over the lines' net amounts and taxes what is left
	after_discount = q2(abs(flt(item.get('net_amount')))) if item.get('net_amount') is not None else net
	discount = max(q2(net - after_discount), q2(0))
	tax = q2((net - discount + excise) * rate / 100) if category == 'S' else q2(0)
	codes = (
		frappe.db.get_value(
			'Item', item.get('item_code'), ['uae_item_type_code', 'uae_hs_code', 'uae_sac_code'], as_dict=True
		)
		or {}
	)
	unit_price = q2(abs(flt(item.get('rate'))))
	# ERPNext discounts the price list rate, or the rate with margin when a margin applies
	gross_price = q2(abs(flt(item.get('rate_with_margin')) or flt(item.get('price_list_rate'))))
	return InvoiceLine(
		id=str(idx),
		name=item.get('item_name') or item.get('item_code') or '',
		description=item.get('description') or item.get('item_name') or '',
		quantity=Decimal(str(abs(flt(item.get('qty'))))),
		uom=item.get('uom') or item.get('stock_uom') or 'C62',
		unit_price=unit_price,
		net_amount=net,
		vat_category=category,
		vat_rate=rate,
		tax_amount=tax,
		item_type_code=codes.get('uae_item_type_code') or '',
		hs_code=codes.get('uae_hs_code') or '',
		sac_code=codes.get('uae_sac_code') or '',
		exemption_reason_code=_code(
			(tpl and tpl.uae_vat_exemption_reason_code) or si.get('uae_vat_exemption_reason_code')
		),
		rcm_nature_code=_code((tpl and tpl.uae_rcm_nature_code) or si.get('uae_rcm_nature_code')),
		gtin=(
			item.get('barcode')
			or frappe.db.get_value('Item Barcode', {'parent': item.get('item_code')}, 'barcode')
			or ''
		).strip(),
		gross_price=gross_price if gross_price > unit_price else None,
		discount=discount,
		excise=excise,
	)


def _code(value) -> str:
	"""A code from a field that may hold 'CODE - description'."""
	return (value or '').split(' - ', 1)[0].strip()


def _subtotals(lines) -> tuple[TaxSubtotal, ...]:
	groups: dict[tuple[str, Decimal], list[Decimal]] = {}
	for ln in lines:
		groups.setdefault((ln.vat_category, ln.vat_rate), [Decimal('0'), Decimal('0')])
		groups[(ln.vat_category, ln.vat_rate)][0] += ln.net_amount - ln.discount + ln.excise
		groups[(ln.vat_category, ln.vat_rate)][1] += ln.tax_amount
	return tuple(
		TaxSubtotal(category=cat, rate=rate, taxable_amount=q2(taxable), tax_amount=q2(tax))
		for (cat, rate), (taxable, tax) in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1]))
	)


def _payment_means(si) -> str:
	for row in si.get('payments') or []:
		code = frappe.db.get_value('Mode of Payment', row.get('mode_of_payment'), 'uae_payment_means_code')
		if code:
			return code
	return DEFAULT_PAYMENT_MEANS


def _country_code(country: str | None) -> str:
	if not country:
		return ''
	return (frappe.db.get_value('Country', country, 'code') or '').upper()


def _address(name: str | None) -> Address | None:
	if not name:
		return None
	a = frappe.db.get_value(
		'Address',
		name,
		['address_line1', 'address_line2', 'city', 'pincode', 'uae_emirate', 'state', 'country'],
		as_dict=True,
	)
	if not a:
		return None
	country_code = _country_code(a.country)
	return Address(
		street=a.address_line1 or '',
		additional_street=a.address_line2 or '',
		city=a.city or '',
		postal_zone=a.pincode or '',
		# CountrySubentity: the emirate code in the UAE (ibr-128-ae), the state or region abroad
		emirate=(a.uae_emirate if country_code == LOCAL_COUNTRY_CODE else a.state) or '',
		country_code=country_code,
	)


UAE_PEPPOL_SCHEME = '0235'
# predefined participants (PINT AE BIS 1.5.3): the document is reported to the FTA (C5) only
DEEMED_SUPPLY_PARTICIPANT = '0235:9900000097'
NOT_SUBJECT_PARTICIPANT = '0235:9900000098'
# an export whose buyer is not on Peppol
EXPORT_PARTICIPANT = '0235:9900000099'


def peppol_endpoint(peppol_id: str, trn: str) -> str:
	"""A party's Peppol UAE participant '0235:<TIN>': the TIN is the first 10 digits of the
	15-digit TRN (Fynamics' PINT AE samples, 2026-10-10). A TRN typed as the identifier is
	cut to its TIN; without a Peppol ID the participant comes from the TRN."""
	scheme, colon, identifier = (peppol_id or '').strip().partition(':')
	if not colon:
		scheme, identifier = UAE_PEPPOL_SCHEME, scheme
	if not identifier:
		# a scheme with no identifier ('0235:') is no Peppol ID: the participant comes from the TRN
		scheme = UAE_PEPPOL_SCHEME
	trn = (trn or '').strip()
	if not identifier and len(trn) == 15 and trn.isdigit():
		identifier = trn
	if scheme == UAE_PEPPOL_SCHEME and len(identifier) == 15 and identifier.isdigit():
		identifier = identifier[:10]
	return f'{scheme}:{identifier}' if identifier else ''


def _seller(si, settings) -> Party:
	from erpnext.setup.doctype.company.company import get_default_company_address

	company = si.get('company')
	return Party(
		name=frappe.db.get_value('Company', company, 'company_name') or company or '',
		trn=settings.get('trn') or '',
		peppol_id=peppol_endpoint(settings.get('peppol_participant_id'), settings.get('trn')),
		legal_registration_type=settings.get('legal_registration_type') or '',
		legal_registration_number=settings.get('legal_registration_number') or '',
		legal_registration_authority=settings.get('legal_registration_authority') or '',
		address=_address(si.get('company_address') or get_default_company_address(company)),
		additional_ids=tuple((row.scheme_code, row.id_value) for row in settings.get('additional_seller_ids') or []),
	)


def _buyer(si) -> Party:
	customer = si.get('customer')
	c = (
		frappe.db.get_value(
			'Customer',
			customer,
			[
				'customer_name',
				'tax_id',
				'uae_peppol_id',
				'uae_legal_registration_type',
				'uae_legal_registration_number',
				'uae_legal_registration_authority',
				'uae_not_subject_to_einvoicing',
				'customer_primary_address',
			],
			as_dict=True,
		)
		or frappe._dict()
	)
	trn = (si.get('tax_id') or c.tax_id or '').strip()
	peppol_id = peppol_endpoint(c.uae_peppol_id, trn)
	if cint(si.get('uae_transaction_deemed_supply')):
		peppol_id = DEEMED_SUPPLY_PARTICIPANT
	elif cint(c.uae_not_subject_to_einvoicing):
		peppol_id = NOT_SUBJECT_PARTICIPANT
	elif cint(si.get('uae_transaction_export')) and not (c.uae_peppol_id or '').strip():
		peppol_id = EXPORT_PARTICIPANT
	return Party(
		name=si.get('customer_name') or c.customer_name or customer or '',
		trn=trn,
		peppol_id=peppol_id,
		legal_registration_type=c.uae_legal_registration_type or '',
		legal_registration_number=c.uae_legal_registration_number or '',
		legal_registration_authority=c.uae_legal_registration_authority or '',
		address=_address(si.get('customer_address') or c.customer_primary_address),
	)


# --------------------------------------------------------------------------- validate


def validate_model(m: UAEInvoice) -> list[str]:
	errors: list[str] = list(m.advance_errors) + list(m.self_billing_errors)

	def rule(rule_id: str, message: str):
		errors.append(f'{rule_id}: {message}')

	if not (m.seller.trn.isdigit() and len(m.seller.trn) == 15):
		rule('IBR-SELLER-TRN', 'Seller TRN must be 15 digits')
	if not m.seller.peppol_id:
		rule('IBR-SELLER-PEPPOL', 'Seller Peppol participant ID is required')
	if m.profile_execution_id.endswith('1'):
		d = m.delivery
		if not (d and d.street and d.city and d.country_code and (d.emirate or d.country_code == LOCAL_COUNTRY_CODE)):
			rule(
				'IBR-152-AE',
				'Exports need a deliver-to address with street, city, region and country (shipping or customer address)',
			)
	if not m.buyer.name:
		rule('IBR-BUYER-NAME', 'Buyer legal name is required')
	if not (m.buyer.trn or m.buyer.peppol_id):
		rule('IBR-BUYER-ID', 'Buyer must have a TRN or a Peppol ID')
	seller_address = m.seller.address
	if not (seller_address and seller_address.street and seller_address.city and seller_address.emirate):
		rule('IBR-143-AE', 'Seller address needs address line 1, city and emirate (company address)')
	for label, party in (('Seller', m.seller), ('Buyer', m.buyer)):
		if party.address and party.address.country_code == LOCAL_COUNTRY_CODE and not party.address.emirate:
			rule('IBR-EMIRATE', f'{label} address in the UAE must specify the Emirate')
	for label, party, rule_id in (('Seller', m.seller, 'IBR-172-AE'), ('Buyer', m.buyer, 'IBR-101-AE')):
		if (
			party.legal_registration_type == 'TL'
			and party.legal_registration_number
			and not party.legal_registration_authority
		):
			rule(rule_id, f'{label} trade licence needs its issuing authority (e.g. DED, IFZA)')
	if m.payment_means_code == '30' and not m.payee_account:
		rule('IBR-192-AE', 'Credit transfer needs the payee IBAN in UAE E-Invoicing Settings')
	if m.currency != LOCAL_CURRENCY and not (m.exchange_rate and m.exchange_rate > 0):
		rule('IBR-159-AE', f'A {m.currency} invoice needs its exchange rate to AED')
	if m.is_credit_note and m.credit_note_reason_code and m.credit_note_reason_code not in CREDIT_NOTE_REASONS:
		rule('IBR-001-AE', f'Credit note reason {m.credit_note_reason_code!r} is not a PINT AE reason code')
	if m.is_credit_note and m.credit_note_reason_code in CREDIT_NOTE_REASONS:
		if m.credit_note_reason_code == VOLUME_DISCOUNT and m.billing_reference_id:
			rule('IBR-055-AE', 'A volume discount credit note must not reference an original invoice')
		if m.credit_note_reason_code != VOLUME_DISCOUNT and not m.billing_reference_id:
			rule('IBR-055-AE', 'A credit note must reference its original invoice (Return Against)')
	if m.is_credit_note and not m.credit_note_reason_code:
		rule('IBR-CN-REASON', 'Credit notes require a credit note reason code')
	if not m.lines:
		rule('IBR-LINES', 'At least one invoice line is required')
	for ln in m.lines:
		if ln.quantity <= 0:
			rule('IBR-LINE-QTY', f'Line {ln.id}: quantity must be greater than zero')
		if ln.vat_category == 'S' and ln.vat_rate != Decimal('5'):
			rule(
				'IBR-190-AE',
				f'Line {ln.id}: the standard rate is 5.00, not {ln.vat_rate} (is an Excise Tax row set as the Excise Tax Account?)',
			)
		if ln.vat_category not in VAT_CATEGORIES:
			rule('IBR-VAT-CAT', f'Line {ln.id}: unknown VAT category {ln.vat_category!r}')
		if ln.vat_category == 'E' and ln.exemption_reason_code not in EXEMPTION_REASONS:
			rule(
				'IBR-167-AE',
				f'Line {ln.id}: exempt supplies need a VAT exemption reason code ({", ".join(EXEMPTION_REASONS)})',
			)
		if ln.vat_category == 'AE':
			if not ln.rcm_nature_code:
				rule('IBR-166-AE', f'Line {ln.id}: reverse charge supplies need the type of goods (nature code)')
			elif ln.rcm_nature_code not in REVERSE_CHARGE_GOODS:
				rule(
					'IBR-006-AE',
					f'Line {ln.id}: reverse charge goods type must be one of {", ".join(REVERSE_CHARGE_GOODS)}',
				)
			if not ln.gtin:
				rule('IBR-174-AE', f'Line {ln.id}: reverse charge goods need a GTIN (Item barcode)')
		if ln.item_type_code == 'G' and not ln.hs_code:
			rule('IBR-ITEM-TYPE', f'Line {ln.id}: goods need an HS code on the Item')
		# PINT AE 1.0.5 (Change 6): the SAC code (BTAE-17) is optional, so Both needs the HS code only
		elif ln.item_type_code == 'B' and not ln.hs_code:
			rule('IBR-ITEM-TYPE', f'Line {ln.id}: items of type Both need an HS code on the Item')
	if q2(sum((ln.net_amount + ln.excise for ln in m.lines), Decimal('0'))) != m.line_extension_amount:
		rule('IBR-TOTALS', 'Sum of line net amounts does not equal the line extension amount')
	if q2(sum((s.tax_amount for s in m.tax_subtotals), Decimal('0'))) != m.tax_amount:
		rule('IBR-TOTALS', 'Sum of tax subtotals does not equal the total tax amount')
	return errors
