# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

import hashlib
import hmac
import json

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils.password import set_encrypted_password
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from uae_compliance.einvoice import webhook
from uae_compliance.tests.fixtures import SELLER_TRN, get_settings, make_sales_invoice, make_test_masters
from uae_compliance.uae_compliance.doctype.uae_sales_invoice_additional_fields.uae_sales_invoice_additional_fields import (
	get_latest_siaf,
)

SECRET = 'whsec-test'


def event(document_id, reporting='reported', exchange='delivered'):
	return {
		'event': 'document.reporting.reported',
		'participant_id': f'0235:{SELLER_TRN}',
		'data': {'document_id': document_id, 'status': 'completed', 'exchange_status': exchange, 'reporting_status': reporting},
	}


class TestWebhook(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()
		set_encrypted_password('UAE E-Invoicing Settings', get_settings().name, SECRET, 'webhook_secret')

	def submitted_siaf(self, document_id):
		siaf = get_latest_siaf(make_sales_invoice().name)
		siaf.db_set({'integration_status': 'Submitted', 'document_id': document_id})
		return siaf

	def call(self, payload, signature=None, query=''):
		body = json.dumps(payload).encode()
		headers = {'Content-Type': 'application/json'}
		if signature is not None:
			headers['X-Flick-Signature'] = signature
		env = EnvironBuilder(method='POST', path='/api/method/uae_compliance.einvoice.webhook.asp_webhook', data=body, headers=headers, query_string=query).get_environ()
		previous = getattr(frappe.local, 'request', None)
		frappe.local.request = Request(env)
		frappe.local.response = frappe._dict()
		try:
			return webhook.asp_webhook()
		finally:
			frappe.local.request = previous

	def sign(self, payload):
		return hmac.new(SECRET.encode(), json.dumps(payload).encode(), hashlib.sha256).hexdigest()

	def logs(self, document_id):
		return frappe.get_all('UAE Webhook Log', {'document_id': document_id}, ['verified', 'processed', 'siaf'], order_by='creation')

	def test_valid_signature_updates_status(self):
		siaf = self.submitted_siaf('WH-1')
		payload = event('WH-1')
		result = self.call(payload, self.sign(payload))
		self.assertEqual(result['integration_status'], 'Accepted')
		siaf.reload()
		self.assertEqual((siaf.integration_status, siaf.exchange_status, siaf.reporting_status), ('Accepted', 'delivered', 'reported'))
		self.assertEqual(frappe.db.get_value('Sales Invoice', siaf.sales_invoice, 'uae_status'), 'Accepted')
		log = self.logs('WH-1')[-1]
		self.assertEqual((log.verified, log.processed, log.siaf), (1, 1, siaf.name))

	def test_bad_signature_rejected_and_logged(self):
		siaf = self.submitted_siaf('WH-2')
		payload = event('WH-2')
		result = self.call(payload, 'deadbeef')
		self.assertEqual((result['status'], frappe.local.response['http_status_code']), ('unauthorized', 401))
		siaf.reload()
		self.assertEqual(siaf.integration_status, 'Submitted')
		self.assertEqual(self.logs('WH-2')[-1].verified, 0)

	def test_missing_signature_rejected(self):
		payload = event('WH-3')
		self.assertEqual(self.call(payload)['status'], 'unauthorized')
		self.assertEqual(frappe.local.response['http_status_code'], 401)

	def test_token_query_fallback(self):
		siaf = self.submitted_siaf('WH-4')
		self.call(event('WH-4', reporting='failed'), query=f'token={SECRET}')
		siaf.reload()
		self.assertEqual(siaf.integration_status, 'Failed')

	def test_unknown_document_logged_unprocessed(self):
		payload = event('WH-unknown')
		self.assertIsNone(self.call(payload, self.sign(payload))['integration_status'])
		self.assertEqual(self.logs('WH-unknown')[-1].processed, 0)

	def test_invalid_json_rejected(self):
		env = EnvironBuilder(method='POST', path='/x', data=b'{not json', headers={'Content-Type': 'application/json'}).get_environ()
		frappe.local.request = Request(env)
		frappe.local.response = frappe._dict()
		try:
			self.assertRaises(frappe.ValidationError, webhook.asp_webhook)
		finally:
			frappe.local.request = None

	def test_oversized_body_rejected(self):
		env = EnvironBuilder(method='POST', path='/x', data=b'x' * (webhook.MAX_BODY + 1)).get_environ()
		frappe.local.request = Request(env)
		frappe.local.response = frappe._dict()
		try:
			self.assertRaises(frappe.ValidationError, webhook.asp_webhook)
		finally:
			frappe.local.request = None

	def test_late_pending_event_does_not_regress_accepted(self):
		siaf = self.submitted_siaf('WH-5')
		payload = event('WH-5')
		self.call(payload, self.sign(payload))
		pending = event('WH-5', reporting='pending')
		self.call(pending, self.sign(pending))
		siaf.reload()
		self.assertEqual(siaf.integration_status, 'Accepted')
		self.assertEqual(self.logs('WH-5')[-1].processed, 1)
