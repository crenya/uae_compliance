# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Incoming supplier e-invoices -> draft Purchase Invoices.

The documents are the replies Fynamics UAE gave live on 2026-10-10
(fixtures_fynamics_received.json, print links cut to TOKEN): the day list
names parties by TRN, and a credit note's reason is Invoice.DiscrepancyResponse."""

import copy
import json
import os
from unittest.mock import patch

import frappe
import responses
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, today

from uae_compliance.einvoice.incoming import INCOMING, create_purchase_invoice, fetch_for_settings
from uae_compliance.einvoice.providers import get_adapter
from uae_compliance.einvoice.providers.base import clear_token
from uae_compliance.einvoice.providers.fynamics import AUTH_PATH, RECEIVED_PATH
from uae_compliance.tests.fixtures import ABBR, COMPANY, ITEM, SELLER_TRN, ensure, get_settings, make_test_masters

BASE_URL = 'https://fynamics.test.invalid/api/partner'
SUPPLIER = '_Test UAE Supplier'
SUPPLIER_TRN = '100000000000029'
VAT_ACCOUNT = f'VAT 5% - {ABBR}'
ENQUEUE = 'uae_compliance.einvoice.alerts.enqueue_create_notification'

with open(os.path.join(os.path.dirname(__file__), 'fixtures_fynamics_received.json')) as f:
	RECEIVED = json.load(f)


def received(kind='invoice', uuid='in-0001', **changes):
	"""A live document re-addressed to the test parties, with dotted-path changes
	to its requestPayload, e.g. {'Invoice.InvoiceNumber': 'X'}."""
	wrapper = copy.deepcopy(RECEIVED[kind])
	wrapper['uuid'] = uuid
	payload = wrapper['requestPayload']
	payload['AccountingSupplierParty'].update({'EndpointID': SUPPLIER_TRN[:10], 'PartyTaxCompanyID': SUPPLIER_TRN})
	payload['AccountingCustomerParty'].update({'EndpointID': SELLER_TRN[:10], 'PartyTaxCompanyID': SELLER_TRN})
	for line in payload['InvoiceLine']:
		line['Item']['BuyersItemID'] = ITEM
	for path, value in changes.items():
		*parents, key = path.split('.')
		target = payload
		for part in parents:
			target = target[int(part)] if isinstance(target, list) else target[part]
		target[key] = value
	return wrapper


class IncomingCase(FrappeTestCase):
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
			{'doctype': 'Supplier', 'supplier_name': SUPPLIER, 'supplier_group': group, 'tax_id': SUPPLIER_TRN},
		)

	def setUp(self):
		super().setUp()
		# fetch commits per day; keep every test inside its own rollback
		commit = patch.object(frappe.db, 'commit')
		commit.start()
		self.addCleanup(commit.stop)
		frappe.db.savepoint('incoming_test')
		self.addCleanup(frappe.db.rollback, save_point='incoming_test')
		enqueue = patch(ENQUEUE)
		self.alerts = enqueue.start()
		self.addCleanup(enqueue.stop)
		self.settings_name = get_settings().name
		self.expense = frappe.db.get_value('Account', {'company': COMPANY, 'root_type': 'Expense', 'is_group': 0})
		self.configure(
			asp_provider='Fynamics',
			asp_base_url=BASE_URL,
			incoming_enabled=1,
			incoming_fetched_upto=today(),
			input_vat_account=VAT_ACCOUNT,
			incoming_expense_account=self.expense,
		)
		clear_token(self.settings_name)

	def configure(self, **values):
		for field, value in values.items():
			old = frappe.db.get_value('UAE E-Invoicing Settings', self.settings_name, field)
			frappe.db.set_value('UAE E-Invoicing Settings', self.settings_name, field, value)
			self.addCleanup(frappe.db.set_value, 'UAE E-Invoicing Settings', self.settings_name, field, old)

	def serve(self, *documents, receiver=SELLER_TRN, einvoice_type='PURCHASE'):
		"""Mock the inbox: auth, today's list (parties by TRN, as live) and each document."""
		responses.reset()
		responses.add(
			responses.POST,
			f'{BASE_URL}{AUTH_PATH}',
			json={'success': 1, 'data': {'accessToken': 'tok', 'accessTokenExpire': 3600}},
		)
		responses.add(
			responses.GET,
			f'{BASE_URL}{RECEIVED_PATH}/{today()}',
			json={
				'data': [
					{
						'uuid': doc['uuid'],
						'senderId': SUPPLIER_TRN,
						'receiverId': receiver,
						'einvoiceType': einvoice_type,
					}
					for doc in documents
				]
			},
		)
		# after a first fetch the job resumes from yesterday
		responses.add(
			responses.GET, f'{BASE_URL}{RECEIVED_PATH}/{add_days(today(), -1)}', json={'message': 'Record not found.'}
		)
		for doc in documents:
			responses.add(responses.GET, f'{BASE_URL}{RECEIVED_PATH}/{doc["uuid"]}', json=doc)

	def fetch(self):
		fetch_for_settings(get_settings())

	def incoming(self, document_id):
		return frappe.get_doc(INCOMING, {'document_id': document_id})


class TestAdapter(IncomingCase):
	@responses.activate
	def test_empty_day_replies_are_no_documents(self):
		self.serve()
		responses.add(responses.GET, f'{BASE_URL}{RECEIVED_PATH}/2026-10-02', json={'message': 'Record not found.'})
		responses.add(responses.GET, f'{BASE_URL}{RECEIVED_PATH}/2026-10-03', status=404, json={})
		adapter = get_adapter(get_settings())
		self.assertEqual(adapter.list_received('2026-10-02')[0], [])
		self.assertEqual(adapter.list_received('2026-10-03')[0], [])

	def test_live_invoice_parses(self):
		parsed = get_adapter(get_settings()).parse_received(received())
		self.assertEqual((parsed.number, parsed.type_code, parsed.currency), ('NTC-UAE-PROBE-3', '380', 'AED'))
		self.assertEqual((parsed.supplier.trn, parsed.supplier.endpoint), (SUPPLIER_TRN, SUPPLIER_TRN[:10]))
		self.assertEqual((parsed.line_net, parsed.tax, parsed.tax_inclusive), (200, 10, 210))
		self.assertEqual((parsed.lines[0].qty, parsed.lines[0].unit_code), (2, 'C62'))
		self.assertIsNone(parsed.billing_reference)
		self.assertTrue(parsed.print_url.endswith('/TOKEN'))
		# Fynamics validated the supplier's e-invoice and reported it to the FTA
		self.assertEqual((parsed.asp_status, parsed.reporting_status), ('Accepted', 'SUCCESS'))

	def test_live_credit_note_carries_its_reason_and_original(self):
		parsed = get_adapter(get_settings()).parse_received(received('credit_note'))
		self.assertEqual((parsed.type_code, parsed.reason), ('381', 'DL8.61.1.D'))
		self.assertEqual(parsed.billing_reference.id, 'NTC-UAE-PROBE-3')


class TestFetch(IncomingCase):
	@responses.activate
	def test_live_invoice_becomes_a_draft_purchase_invoice(self):
		self.serve(received())
		self.fetch()
		incoming = self.incoming('in-0001')
		self.assertEqual((incoming.status, incoming.supplier), ('Draft Created', SUPPLIER))
		self.assertEqual(incoming.sender_peppol_id, f'0235:{SUPPLIER_TRN[:10]}')
		self.assertEqual((incoming.asp_status, incoming.reporting_status), ('Accepted', 'SUCCESS'))
		invoice = frappe.get_doc('Purchase Invoice', incoming.purchase_invoice)
		self.assertEqual(invoice.docstatus, 0)
		self.assertEqual((invoice.bill_no, str(invoice.bill_date)), ('NTC-UAE-PROBE-3', '2026-08-20'))
		self.assertEqual(invoice.uae_incoming_record, incoming.name)
		[line] = invoice.items
		self.assertEqual((line.item_code, line.qty, line.rate, line.uom), (ITEM, 2, 100, 'Nos'))
		self.assertEqual(line.expense_account, self.expense)
		[vat] = invoice.taxes
		self.assertEqual((vat.charge_type, vat.account_head, vat.tax_amount), ('Actual', VAT_ACCOUNT, 10))
		# owed exactly as the supplier e-invoiced it, never rounded
		self.assertEqual((invoice.grand_total, invoice.rounding_adjustment), (210, 0))
		self.alerts.assert_not_called()

	@responses.activate
	def test_fetching_again_stores_nothing_new(self):
		self.serve(received())
		self.fetch()
		self.serve(received())
		self.fetch()
		self.assertEqual(frappe.db.count(INCOMING, {'document_id': 'in-0001'}), 1)
		self.assertEqual(frappe.db.count('Purchase Invoice', {'bill_no': 'NTC-UAE-PROBE-3', 'docstatus': 0}), 1)

	@responses.activate
	def test_our_own_self_billed_invoice_is_linked_not_drafted(self):
		"""Fynamics lists a self-billed invoice we issued as the buyer in our inbox as SELF_BILLING
		(live 2026-10-11): it is linked to its Purchase Invoice, not drafted again."""
		from uae_compliance.tests.test_self_billing import TestSelfBilling, make_purchase_invoice

		TestSelfBilling.setUpClass()
		ours = make_purchase_invoice(submit=True, bill_no='SB-INBOX-1').reload()
		frappe.db.set_value('UAE Sales Invoice Additional Fields', ours.uae_record, 'document_id', 'in-ours')
		self.serve(
			received(uuid='in-ours'),
			received(uuid='in-stray', **{'Invoice.InvoiceNumber': 'SB-X'}),
			einvoice_type='SELF_BILLING',
		)
		self.fetch()
		incoming = self.incoming('in-ours')
		self.assertEqual((incoming.status, incoming.purchase_invoice), ('Processed', ours.name))
		self.assertEqual(frappe.db.count('Purchase Invoice', {'bill_no': 'NTC-UAE-PROBE-3'}), 0)
		stray = self.incoming('in-stray')
		self.assertEqual((stray.status, stray.purchase_invoice), ('Needs Review', None))

	@responses.activate
	def test_documents_for_another_trn_are_skipped(self):
		self.serve(received(uuid='in-other'), receiver='100000000000037')
		self.fetch()
		self.assertFalse(frappe.db.exists(INCOMING, {'document_id': 'in-other'}))

	@responses.activate
	def test_fetch_moves_the_window_to_yesterday(self):
		self.configure(incoming_fetched_upto=None, incoming_lookback_days=1)
		self.serve()
		self.fetch()
		self.assertEqual(
			[call.request.url.rsplit('/', 1)[1] for call in responses.calls if RECEIVED_PATH in call.request.url],
			[add_days(today(), -1), today()],
		)
		self.assertEqual(
			str(frappe.db.get_value('UAE E-Invoicing Settings', self.settings_name, 'incoming_fetched_upto')),
			add_days(today(), -1),
		)

	@responses.activate
	def test_auth_failure_is_logged_not_raised(self):
		responses.add(responses.POST, f'{BASE_URL}{AUTH_PATH}', status=401, json={'error': 'invalid_client'})
		self.fetch()
		log = frappe.get_last_doc('UAE Integration Log', {'reference_name': self.settings_name})
		self.assertEqual((log.request_type, log.status_code), ('Fetch Document', '401'))
		self.assertEqual(str(get_settings().incoming_fetched_upto), today(), 'the window stays for the next run')


class TestDraft(IncomingCase):
	@responses.activate
	def test_unknown_supplier_waits_for_review_then_drafts(self):
		other = '100000000000045'
		self.serve(received(uuid='in-unknown', **{'AccountingSupplierParty.PartyTaxCompanyID': other}))
		self.fetch()
		incoming = self.incoming('in-unknown')
		self.assertEqual(incoming.status, 'Needs Review')
		self.assertIn(other, incoming.review_notes)
		self.assertFalse(incoming.purchase_invoice)
		self.assertEqual(self.alerts.call_count, 1)
		# retrying before the supplier exists does not alert again
		create_purchase_invoice(incoming.name)
		self.assertEqual((self.incoming('in-unknown').status, self.alerts.call_count), ('Needs Review', 1))

		frappe.db.set_value('Supplier', SUPPLIER, 'uae_peppol_id', f'0235:{SUPPLIER_TRN[:10]}')
		self.addCleanup(frappe.db.set_value, 'Supplier', SUPPLIER, 'uae_peppol_id', None)
		self.assertTrue(create_purchase_invoice(incoming.name))
		self.assertEqual(self.incoming('in-unknown').status, 'Draft Created')

	@responses.activate
	def test_unmatched_item_is_drafted_for_review(self):
		self.serve(
			received(
				uuid='in-item',
				**{
					'Invoice.InvoiceNumber': 'SUP-INV-2',
					'InvoiceLine.0.Item.Name': 'Spare part',
					'InvoiceLine.0.Item.BuyersItemID': '',
					'InvoiceLine.0.Item.SellersItemID': 'SP-9',
				},
			)
		)
		self.fetch()
		incoming = self.incoming('in-item')
		self.assertEqual(incoming.status, 'Needs Review')
		self.assertIn('no matching item', incoming.review_notes)
		line = frappe.get_doc('Purchase Invoice', incoming.purchase_invoice).items[0]
		self.assertEqual((line.item_code, line.item_name, line.expense_account), (None, 'Spare part', self.expense))

	@responses.activate
	def test_live_credit_note_is_a_return_against_the_original(self):
		self.serve(received())
		self.fetch()
		original = frappe.get_doc('Purchase Invoice', self.incoming('in-0001').purchase_invoice)
		original.submit()

		self.serve(received('credit_note', uuid='in-credit'))
		self.fetch()
		incoming = self.incoming('in-credit')
		self.assertEqual(
			(incoming.status, incoming.reason_code, incoming.billing_reference_id),
			('Draft Created', 'DL8.61.1.D', 'NTC-UAE-PROBE-3'),
		)
		returned = frappe.get_doc('Purchase Invoice', incoming.purchase_invoice)
		self.assertEqual((returned.is_return, returned.return_against), (1, original.name))
		self.assertEqual((returned.items[0].qty, returned.grand_total), (-1, -105))

	@responses.activate
	def test_fractional_quantity_of_a_whole_unit_keeps_the_amount(self):
		self.addCleanup(frappe.db.set_value, 'UOM', 'Nos', 'must_be_whole_number', 0)
		frappe.db.set_value('UOM', 'Nos', 'must_be_whole_number', 1)
		self.serve(received(uuid='in-frac', **{'InvoiceLine.0.InvoicedQuantity': '2.5'}))
		self.fetch()
		line = frappe.get_doc('Purchase Invoice', self.incoming('in-frac').purchase_invoice).items[0]
		self.assertEqual((line.qty, line.amount), (1, 200))

	@responses.activate
	def test_existing_purchase_invoice_is_linked_not_duplicated(self):
		self.serve(received(uuid='in-dup-a'))
		self.fetch()
		first = self.incoming('in-dup-a').purchase_invoice
		self.serve(received(uuid='in-dup-b'))
		self.fetch()
		self.assertEqual(self.incoming('in-dup-b').purchase_invoice, first)

	@responses.activate
	def test_submit_and_cancel_follow_the_purchase_invoice(self):
		self.serve(received(uuid='in-life'))
		self.fetch()
		invoice = frappe.get_doc('Purchase Invoice', self.incoming('in-life').purchase_invoice)
		invoice.submit()
		self.assertEqual(self.incoming('in-life').status, 'Processed')
		invoice.cancel()
		incoming = self.incoming('in-life')
		self.assertEqual((incoming.status, incoming.purchase_invoice), ('Received', None))

	@responses.activate
	def test_totals_that_differ_from_the_e_invoice_need_review(self):
		self.serve(received(uuid='in-total', **{'TaxTotal.TaxAmount': '7.00'}))
		self.fetch()
		incoming = self.incoming('in-total')
		self.assertEqual(incoming.status, 'Needs Review')
		self.assertIn('differs from the e-invoice total', incoming.review_notes)

	@responses.activate
	def test_owed_amount_is_never_rounded(self):
		self.serve(
			received(
				uuid='in-fils',
				**{
					'Invoice.InvoiceNumber': 'SUP-INV-FILS',
					'TaxTotal.TaxAmount': '10.40',
					'LegalMonetaryTotal.TaxInclusiveAmount': '210.40',
				},
			)
		)
		self.fetch()
		incoming = self.incoming('in-fils')
		invoice = frappe.get_doc('Purchase Invoice', incoming.purchase_invoice)
		self.assertEqual(incoming.status, 'Draft Created')
		self.assertEqual((invoice.rounding_adjustment, invoice.rounded_total or invoice.grand_total), (0, 210.4))

	@responses.activate
	def test_missing_input_vat_account_needs_review(self):
		self.configure(input_vat_account=None)
		self.serve(received(uuid='in-novat'))
		self.fetch()
		self.assertIn('Input VAT Account', self.incoming('in-novat').review_notes)

	@responses.activate
	def test_two_suppliers_with_one_trn_need_review(self):
		twin = '_Test UAE Supplier Twin'
		group = frappe.db.get_value('Supplier', SUPPLIER, 'supplier_group')
		ensure(
			'Supplier',
			twin,
			{'doctype': 'Supplier', 'supplier_name': twin, 'supplier_group': group, 'tax_id': SUPPLIER_TRN},
		)
		self.addCleanup(frappe.db.set_value, 'Supplier', twin, 'disabled', 1)
		frappe.db.set_value('Supplier', twin, 'disabled', 0)
		self.serve(received(uuid='in-twin'))
		self.fetch()
		incoming = self.incoming('in-twin')
		self.assertEqual(incoming.status, 'Needs Review')
		self.assertIn('Several suppliers', incoming.review_notes)
