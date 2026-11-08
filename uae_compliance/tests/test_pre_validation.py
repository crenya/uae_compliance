# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Fynamics UAE release of 5 Nov 2026: pre-validation, the original document on a duplicate
submission, and the ASP's printable invoice."""

from unittest.mock import patch

import frappe
import requests
import responses
from frappe.tests.utils import FrappeTestCase

from uae_compliance.einvoice import api, asp_client
from uae_compliance.einvoice.providers import get_adapter
from uae_compliance.einvoice.providers.base import clear_token
from uae_compliance.einvoice.providers.fynamics import AUTH_PATH, INVOICE_XML_PATH, PRE_VALIDATE_PATH, STATUS_PATH
from uae_compliance.tests.fixtures import CUSTOMER, get_settings, make_sales_invoice, make_test_masters
from uae_compliance.uae_compliance.doctype.uae_sales_invoice_additional_fields.uae_sales_invoice_additional_fields import (
	get_latest_siaf,
)

BASE = 'https://fynamics.test/api/partner'
UUID = '123e4567-e89b-12d3-a456-426614174000'
SIAF = 'UAE Sales Invoice Additional Fields'


class TestFynamicsRelease(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def setUp(self):
		clear_token(get_settings().name)
		settings = get_settings()
		settings.asp_provider = 'Fynamics'
		settings.asp_base_url = BASE
		patcher = patch.object(asp_client, 'get_adapter', return_value=get_adapter(settings))
		patcher.start()
		self.addCleanup(patcher.stop)
		responses.start()
		self.addCleanup(responses.stop)
		self.addCleanup(responses.reset)
		responses.add(responses.POST, f'{BASE}{AUTH_PATH}', json={'success': 1, 'data': {'accessToken': 'T'}})

	def pre_validation_logs(self, name):
		return frappe.get_all(
			'UAE Integration Log', {'reference_name': name, 'request_type': 'Pre-validate'}, ['status_code']
		)

	def test_a_retry_of_a_delivered_invoice_is_accepted_not_rejected(self):
		siaf = get_latest_siaf(make_sales_invoice().name)
		responses.add(
			responses.POST,
			f'{BASE}{INVOICE_XML_PATH}',
			json={
				'success': 0,
				'message': 'Invoice number already exists for this seller. Please use a unique invoice number.',
				'data': {'messageUuid': UUID, 'documentStatus': 'SUCCESS', 'to_c5': {'status': 'SUCCESS'}},
			},
		)
		self.assertTrue(asp_client.submit_siaf(siaf.name))
		siaf.reload()
		self.assertEqual(
			(siaf.integration_status, siaf.document_id, siaf.reporting_status, siaf.docstatus),
			('Accepted', UUID, 'SUCCESS', 1),
		)
		self.assertEqual(frappe.db.get_value('Sales Invoice', siaf.sales_invoice, 'uae_document_id'), UUID)

	def test_a_draft_is_pre_validated_without_being_sent(self):
		draft = make_sales_invoice(submit=False)
		responses.add(
			responses.POST,
			f'{BASE}{PRE_VALIDATE_PATH}',
			json={
				'success': 1,
				'valid': False,
				'message': 'C2 Document validation failed',
				'validationResults': [{'rule': 'ibr-010', 'text': '[ibr-010]-Buyer postal address'}],
			},
		)
		result = api.pre_validate('Sales Invoice', draft.name)
		self.assertEqual(
			result,
			{
				'valid': False,
				'message': 'C2 Document validation failed',
				'errors': ['[ibr-010]-Buyer postal address'],
			},
		)
		self.assertIn(b'<Invoice', responses.calls[-1].request.body)
		self.assertFalse(any(call.request.url.endswith(INVOICE_XML_PATH) for call in responses.calls))
		self.assertEqual(self.pre_validation_logs(draft.name), [{'status_code': '200'}])
		self.assertFalse(get_latest_siaf(draft.name))

	def test_our_own_rule_errors_come_first_and_nothing_is_sent(self):
		old = frappe.db.get_value('Customer', CUSTOMER, 'uae_legal_registration_authority')
		frappe.db.set_value('Customer', CUSTOMER, 'uae_legal_registration_authority', '')
		self.addCleanup(frappe.db.set_value, 'Customer', CUSTOMER, 'uae_legal_registration_authority', old)
		result = api.pre_validate('Sales Invoice', make_sales_invoice(submit=False).name)
		self.assertIs(result['valid'], False)
		self.assertTrue(result['errors'])
		self.assertFalse(any(call.request.url.endswith(PRE_VALIDATE_PATH) for call in responses.calls))

	def test_an_unreachable_asp_is_reported_and_logged(self):
		draft = make_sales_invoice(submit=False)
		responses.add(responses.POST, f'{BASE}{PRE_VALIDATE_PATH}', body=requests.ConnectionError('down'))
		result = api.pre_validate('Sales Invoice', draft.name)
		self.assertIsNone(result['valid'])
		self.assertIn('could not be reached', result['message'])
		self.assertEqual(len(self.pre_validation_logs(draft.name)), 1)

	def test_only_e_invoiced_documents_are_pre_validated(self):
		self.assertRaises(frappe.ValidationError, api.pre_validate, 'Quotation', 'x')
		draft = make_sales_invoice(submit=False)
		frappe.set_user('Guest')
		try:
			self.assertRaises(frappe.PermissionError, api.pre_validate, 'Sales Invoice', draft.name)
		finally:
			frappe.set_user('Administrator')

	def test_the_asp_print_is_offered_once_accepted(self):
		siaf = get_latest_siaf(make_sales_invoice().name)
		self.assertRaises(frappe.ValidationError, api.asp_print_url, siaf.name)
		frappe.db.set_value(SIAF, siaf.name, {'integration_status': 'Accepted', 'document_id': UUID})
		responses.add(
			responses.GET,
			f'{BASE}{STATUS_PATH.format(uuid=UUID)}',
			json={'documentStatus': 'SUCCESS', 'print_url': 'https://fynamics.test/print/x'},
		)
		with patch.object(api, 'get_adapter', asp_client.get_adapter):
			self.assertEqual(api.asp_print_url(siaf.name), 'https://fynamics.test/print/x')

	def test_whitelisted(self):
		for fn in (api.pre_validate, api.asp_print_url):
			self.assertIn(fn, frappe.whitelisted, fn.__name__)
