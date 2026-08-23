# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from uae_compliance.einvoice import api
from uae_compliance.tests.fixtures import get_settings, make_sales_invoice, make_test_masters
from uae_compliance.uae_compliance.doctype.uae_sales_invoice_additional_fields.uae_sales_invoice_additional_fields import (
	get_latest_siaf,
)


class TestApi(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def test_whitelisted(self):
		for fn in (api.submit_to_asp, api.fix_rejection, api.download_xml, api.verify_credentials, api.register_webhook):
			self.assertIn(fn, frappe.whitelisted, fn.__name__)

	def test_submit_to_asp_shape(self):
		siaf = get_latest_siaf(make_sales_invoice().name)
		with patch.object(api, 'submit_siaf', return_value=True) as submit:
			result = api.submit_to_asp(siaf.name)
		submit.assert_called_once_with(siaf.name)
		self.assertEqual(set(result), {'ok', 'integration_status'})

	def test_submit_requires_permission(self):
		siaf = get_latest_siaf(make_sales_invoice().name)
		frappe.set_user('Guest')
		try:
			self.assertRaises(frappe.PermissionError, api.submit_to_asp, siaf.name)
		finally:
			frappe.set_user('Administrator')

	def test_fix_rejection_creates_new_latest(self):
		siaf = get_latest_siaf(make_sales_invoice().name)
		self.assertRaises(frappe.ValidationError, api.fix_rejection, siaf.name)  # not rejected yet
		siaf.db_set('integration_status', 'Rejected')
		new_name = api.fix_rejection(siaf.name)
		new = frappe.get_doc('UAE Sales Invoice Additional Fields', new_name)
		siaf.reload()
		self.assertEqual((siaf.is_latest, new.is_latest, new.integration_status), (0, 1, 'Ready For Batch'))
		self.assertIn('@ae-1', new.invoice_xml)
		self.assertRaises(frappe.ValidationError, api.fix_rejection, siaf.name)  # no longer latest

	def test_download_xml(self):
		siaf = get_latest_siaf(make_sales_invoice().name)
		api.download_xml(siaf.name)
		self.assertEqual(frappe.response['type'], 'download')
		self.assertIn('@ae-1', frappe.response['filecontent'])
		self.assertTrue(frappe.response['filename'].endswith('.xml'))

	def test_register_webhook_stores_secret(self):
		settings = get_settings()
		with patch('uae_compliance.einvoice.providers.flick.FlickAdapter.register_webhook', return_value=('SUB-9', 'sec9')):
			result = api.register_webhook(settings.name)
		self.assertEqual(result['subscription_id'], 'SUB-9')
		self.assertIn('/api/method/uae_compliance.einvoice.webhook.asp_webhook', result['callback_url'])
		self.assertEqual(frappe.db.get_value('UAE E-Invoicing Settings', settings.name, 'webhook_subscription_id'), 'SUB-9')
		self.assertEqual(frappe.get_doc('UAE E-Invoicing Settings', settings.name).get_password('webhook_secret'), 'sec9')
