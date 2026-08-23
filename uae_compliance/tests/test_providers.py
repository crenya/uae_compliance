# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

import frappe
import responses
from frappe.tests.utils import FrappeTestCase

from uae_compliance.einvoice.providers import GenericAdapter, get_adapter, redact
from uae_compliance.tests.fixtures import get_settings, make_test_masters


class TestProviders(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def generic(self):
		s = get_settings()
		s.asp_provider = 'Generic'
		s.asp_base_url = 'https://asp.test/'
		s.api_key = 'k3y'
		return get_adapter(s)

	def test_selects_by_provider(self):
		self.assertIsInstance(self.generic(), GenericAdapter)
		self.assertEqual(get_adapter(get_settings()).name, 'Flick Network')

	def test_unknown_provider_falls_back_to_generic(self):
		s = frappe._dict(asp_provider='Nope', asp_base_url='https://x')
		self.assertIsInstance(get_adapter(s), GenericAdapter)

	@responses.activate
	def test_generic_submit_maps_statuses(self):
		a = self.generic()
		responses.add(responses.POST, 'https://asp.test/invoices', json={'document_id': 'D1'}, status=200)
		r = a.submit('<Invoice/>', None)
		self.assertEqual((r.integration_status, r.document_id, r.ok), ('Submitted', 'D1', True))
		self.assertEqual(responses.calls[0].request.headers['Authorization'], 'Bearer k3y')
		self.assertEqual(responses.calls[0].request.headers['Content-Type'], 'application/xml')
		responses.replace(responses.POST, 'https://asp.test/invoices', json={'error': 'bad'}, status=422)
		self.assertEqual(a.submit('<Invoice/>', None).integration_status, 'Rejected')
		responses.replace(responses.POST, 'https://asp.test/invoices', body='down', status=503)
		self.assertEqual(a.submit('<Invoice/>', None).integration_status, 'Resend')
		responses.replace(responses.POST, 'https://asp.test/invoices', body='nope', status=401)
		self.assertEqual(a.submit('<Invoice/>', None).integration_status, 'Resend')

	def test_generic_webhook_token_fallback(self):
		s = get_settings()
		s.asp_provider = 'Generic'
		s.webhook_secret = 'shh'
		a = get_adapter(s)
		self.assertTrue(a.verify_webhook(b'{}', {}, {'token': 'shh'}))
		self.assertFalse(a.verify_webhook(b'{}', {}, {'token': 'nope'}))
		self.assertFalse(a.verify_webhook(b'{}', {}, {}))
		self.assertEqual(a.map_webhook({'document_id': 'D1', 'status': 'ACCEPTED'})[:2], ('D1', 'Accepted'))

	def test_redact(self):
		self.assertNotIn('topsecret', redact('{"client_secret": "topsecret", "x": 1}'))
		self.assertNotIn('abc123', redact('Authorization: Bearer abc123'))
		self.assertNotIn('zzsecretzz', redact('{"access_token":"zzsecretzz"}'))
		self.assertIn('"x": 1', redact('{"client_secret": "topsecret", "x": 1}'))
