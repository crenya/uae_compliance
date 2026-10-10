# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

import hashlib
import hmac
import json

import frappe
import responses
from frappe.tests.utils import FrappeTestCase

from uae_compliance.einvoice.output_model import build_model
from uae_compliance.einvoice.providers import AuthError, get_adapter
from uae_compliance.einvoice.providers.base import clear_token
from uae_compliance.einvoice.providers.flick import (
	PRODUCTION_BASE_URL,
	SANDBOX_BASE_URL,
	FlickAdapter,
	build_flick_payload,
)
from uae_compliance.tests.fixtures import ABBR, ITEM, SELLER_TRN, get_settings, make_sales_invoice, make_test_masters

BASE = 'https://flick.test'
PID = f'0235:{SELLER_TRN}'
RETURN_ITEMS = [
	{'item_code': ITEM, 'qty': -1, 'rate': 100, 'income_account': f'Sales - {ABBR}', 'cost_center': f'Main - {ABBR}'}
]


class TestFlickAdapter(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def setUp(self):
		clear_token(get_settings().name)

	def settings(self):
		s = get_settings()
		s.asp_base_url = BASE  # never depend on whatever URL the site is configured with
		return s

	def adapter(self) -> FlickAdapter:
		return get_adapter(self.settings())

	def model(self, **kw):
		return build_model(make_sales_invoice(submit=False, **kw), get_settings())

	def add_token(self):
		responses.add(
			responses.POST, f'{BASE}/v1/oauth/token', json={'access_token': 'T0K', 'expires_in': 3600}, status=200
		)

	def test_base_url_by_environment(self):
		s = get_settings()
		s.asp_base_url = ''
		self.assertEqual(FlickAdapter(s).base_url(), SANDBOX_BASE_URL)
		s.environment = 'Production'
		self.assertEqual(FlickAdapter(s).base_url(), PRODUCTION_BASE_URL)
		s.asp_base_url = 'https://custom.test/'
		self.assertEqual(FlickAdapter(s).base_url(), 'https://custom.test')

	def test_payload_shape_standard(self):
		p = build_flick_payload(self.model())
		self.assertEqual(p['document_type'], '380')
		self.assertEqual(p['document_currency'], 'AED')
		self.assertNotIn('currency_exchange_rate', p)
		self.assertEqual(p['receiving_party']['vat_number'], '100000000000011')
		self.assertEqual(p['receiving_party']['emirates_code'], 'DXB')
		self.assertEqual(p['receiving_party']['identifiers'], [{'type': 'TL', 'value': 'CN-1234567'}])
		line = p['invoice_lines'][0]
		self.assertEqual(
			(line['vat_category'], line['vat_percentage'], line['line_extension_amount']), ('S', '5.00', '200.00')
		)
		self.assertEqual((line['commodity_code'], line['sac_code']), ('S', '998313'))
		self.assertEqual(p['legal_monetary_total']['payable_amount'], '210.00')
		self.assertEqual(p['metadata']['is_export'], False)
		self.assertEqual(p['payment_means'], [{'payment_means_code': '30'}])
		json.dumps(p)  # must be serialisable

	def test_payload_reverse_charge_and_credit_note(self):
		p = build_flick_payload(
			self.model(uae_vat_category='Reverse Charge (AE)', uae_rcm_nature_code='RC01 - Imports')
		)
		self.assertEqual(p['invoice_lines'][0]['rcm_nature_code'], 'RC01')
		self.assertEqual(p['invoice_lines'][0]['vat_category'], 'AE')
		original = make_sales_invoice()
		p = build_flick_payload(
			self.model(
				is_return=1,
				return_against=original.name,
				uae_credit_note_reason_code='DL8.61.1.D - Goods or consideration returned',
				items=RETURN_ITEMS,
			)
		)
		self.assertEqual(p['document_type'], '381')
		self.assertEqual(p['document_references'][0]['id'], original.name)
		self.assertEqual(p['credit_note_reason_code'], 'DL8.61.1.D')
		self.assertEqual(p['invoice_lines'][0]['invoiced_quantity'], '1')

	@responses.activate
	def test_auth_then_submit_and_token_cache(self):
		self.add_token()
		responses.add(
			responses.POST,
			f'{BASE}/v1/{PID}/documents',
			json={'data': {'id': 'DOC-1', 'status': 'received', 'reporting_status': 'pending'}},
			status=200,
		)
		a = self.adapter()
		r = a.submit(json.dumps(build_flick_payload(self.model())), None)
		self.assertEqual((r.ok, r.document_id, r.integration_status), (True, 'DOC-1', 'Submitted'))
		self.assertEqual(responses.calls[1].request.headers['Authorization'], 'Bearer T0K')
		self.assertEqual(json.loads(responses.calls[1].request.body)['document']['document_type'], '380')
		a.submit(json.dumps(build_flick_payload(self.model())), None)
		self.assertEqual(len([c for c in responses.calls if c.request.url.endswith('/oauth/token')]), 1)

	@responses.activate
	def test_reauth_once_on_401(self):
		self.add_token()
		responses.add(responses.POST, f'{BASE}/v1/{PID}/documents', body='expired', status=401)
		responses.add(responses.POST, f'{BASE}/v1/{PID}/documents', json={'data': {'id': 'DOC-2'}}, status=201)
		r = self.adapter().submit('{}', None)
		self.assertEqual(r.document_id, 'DOC-2')
		self.assertEqual(len([c for c in responses.calls if c.request.url.endswith('/oauth/token')]), 2)

	@responses.activate
	def test_auth_failure_raises(self):
		responses.add(responses.POST, f'{BASE}/v1/oauth/token', json={'error': 'invalid_client'}, status=401)
		with self.assertRaises(AuthError):
			self.adapter().submit('{}', None)

	@responses.activate
	def test_submit_error_mapping(self):
		self.add_token()
		responses.add(responses.POST, f'{BASE}/v1/{PID}/documents', json={'errors': ['IBR-001']}, status=422)
		self.assertEqual(self.adapter().submit('{}', None).integration_status, 'Rejected')
		responses.replace(responses.POST, f'{BASE}/v1/{PID}/documents', body='oops', status=500)
		self.assertEqual(self.adapter().submit('{}', None).integration_status, 'Resend')

	@responses.activate
	def test_api_key_auth(self):
		s = self.settings()
		s.auth_method = 'API Key'
		s.api_key = 'XK'
		responses.add(responses.POST, f'{BASE}/v1/{PID}/documents', json={'data': {'id': 'DOC-3'}}, status=200)
		FlickAdapter(s).submit('{}', None)
		self.assertEqual(responses.calls[0].request.headers['X-Flick-Auth-Key'], 'XK')
		self.assertNotIn('Authorization', responses.calls[0].request.headers)

	@responses.activate
	def test_get_status_mapping(self):
		self.add_token()
		url = f'{BASE}/v1/{PID}/documents/DOC-1'
		a = self.adapter()
		for reporting, expected in (
			('reported', 'Accepted'),
			('pending', 'Submitted'),
			('failed', 'Failed'),
			('rejected', 'Rejected'),
		):
			responses.upsert(
				responses.GET,
				url,
				json={'data': {'id': 'DOC-1', 'reporting_status': reporting, 'exchange_status': 'delivered'}},
				status=200,
			)
			self.assertEqual(a.get_status('DOC-1').integration_status, expected, reporting)
		responses.upsert(responses.GET, url, json={}, status=404)
		self.assertIsNone(a.get_status('DOC-1').integration_status)

	def test_verify_webhook(self):
		s = get_settings()
		s.webhook_secret = 'whsec'
		a = FlickAdapter(s)
		body = b'{"event":"document.reporting.reported"}'
		sig = hmac.new(b'whsec', body, hashlib.sha256).hexdigest()
		self.assertTrue(a.verify_webhook(body, {'X-Flick-Signature': sig}, {}))
		self.assertFalse(a.verify_webhook(body, {'X-Flick-Signature': 'bad'}, {}))
		self.assertTrue(a.verify_webhook(body, {}, {'token': 'whsec'}))
		self.assertFalse(a.verify_webhook(body, {}, {}))

	def test_map_webhook(self):
		a = self.adapter()
		doc_id, status, exchange, reporting = a.map_webhook(
			{
				'event': 'document.reporting.reported',
				'data': {'document_id': 'DOC-9', 'exchange_status': 'delivered', 'reporting_status': 'reported'},
			}
		)
		self.assertEqual((doc_id, status, exchange, reporting), ('DOC-9', 'Accepted', 'delivered', 'reported'))
		self.assertEqual(a.map_webhook({'data': {'id': 'X', 'exchange_status': 'failed'}})[1], 'Failed')

	@responses.activate
	def test_register_webhook(self):
		self.add_token()
		responses.add(
			responses.POST,
			f'{BASE}/v1/webhooks/subscriptions',
			json={'data': {'uuid': 'SUB-1', 'secret': 's3'}},
			status=201,
		)
		self.assertEqual(self.adapter().register_webhook('https://erp.test/api/method/x'), ('SUB-1', 's3'))
		body = json.loads(responses.calls[-1].request.body)
		self.assertEqual(body['endpoint'], 'https://erp.test/api/method/x')
		self.assertIn('document.reporting.reported', body['event_types'])
