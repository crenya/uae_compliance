# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Fynamics adapter, written against its UAE OpenAPI document and the replies the
same API gives live on Fynamics Oman (camelCase token, HTTP 200 rejections)."""

import base64
from urllib.parse import parse_qs

import responses
from frappe.tests.utils import FrappeTestCase

from uae_compliance.einvoice.providers import AuthError, get_adapter
from uae_compliance.einvoice.providers.base import clear_token
from uae_compliance.einvoice.providers.fynamics import (
	AUTH_PATH,
	INVOICE_XML_PATH,
	PRE_VALIDATE_PATH,
	PRODUCTION_BASE_URL,
	SANDBOX_BASE_URL,
	STATUS_PATH,
	FynamicsAdapter,
)
from uae_compliance.tests.fixtures import get_settings, make_test_masters

BASE = 'https://fynamics.test/api/partner'
XML = '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"/>'
UUID = '123e4567-e89b-12d3-a456-426614174000'


class TestFynamicsAdapter(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def setUp(self):
		clear_token(get_settings().name)

	def adapter(self) -> FynamicsAdapter:
		settings = get_settings()
		settings.asp_provider = 'Fynamics'
		settings.asp_base_url = BASE  # never depend on whatever URL the site is configured with
		return get_adapter(settings)

	def add_token(self, token='T0K'):
		# live Fynamics (Oman) answers in camelCase, unlike its documented access_token
		responses.add(
			responses.POST,
			f'{BASE}{AUTH_PATH}',
			json={'success': 1, 'data': {'accessToken': token, 'accessTokenExpire': 21600}},
		)

	def test_provider_is_registered_and_base_url_follows_environment(self):
		settings = get_settings()
		settings.asp_provider = 'Fynamics'
		settings.asp_base_url = ''
		self.assertIsInstance(get_adapter(settings), FynamicsAdapter)
		self.assertEqual(FynamicsAdapter(settings).base_url(), SANDBOX_BASE_URL)
		settings.environment = 'Production'
		self.assertEqual(FynamicsAdapter(settings).base_url(), PRODUCTION_BASE_URL)
		settings.asp_base_url = 'https://prod.test/api/partner/'
		self.assertEqual(FynamicsAdapter(settings).base_url(), 'https://prod.test/api/partner')

	@responses.activate
	def test_submit_posts_our_xml_with_a_cached_token(self):
		self.add_token()
		responses.add(
			responses.POST,
			f'{BASE}{INVOICE_XML_PATH}',
			json={
				'status': 'success',
				'uuid': UUID,
				'message': 'Document validated and queued to send to the recipient',
			},
		)
		adapter = self.adapter()
		result = adapter.submit(XML, None)
		self.assertEqual((result.ok, result.document_id, result.integration_status), (True, UUID, 'Submitted'))
		auth = responses.calls[0].request
		expected = base64.b64encode(b'cid:csecret').decode()
		self.assertEqual(auth.headers['Authorization'], f'Basic {expected}')
		self.assertEqual(parse_qs(auth.body)['grant_type'], ['client_credentials'])
		sent = responses.calls[1].request
		self.assertEqual(
			(sent.headers['Authorization'], sent.headers['Content-Type']), ('Bearer T0K', 'application/xml')
		)
		self.assertEqual(sent.body, XML.encode())
		adapter.submit(XML, None)
		self.assertEqual(len([call for call in responses.calls if call.request.url.endswith(AUTH_PATH)]), 1)

	@responses.activate
	def test_http_200_rejections_are_rejections(self):
		self.add_token()
		responses.add(
			responses.POST, f'{BASE}{INVOICE_XML_PATH}', json={'success': 0, 'message': 'Invoice number already exists'}
		)
		responses.add(
			responses.POST,
			f'{BASE}{INVOICE_XML_PATH}',
			json={
				'messageUuid': UUID,
				'documentStatus': 'FAILED',
				'from_c2': {'validationResults': [{'flag': 'fatal', 'text': '[ibr-010]-Buyer postal address'}]},
				'to_c5': {'status': 'FAILED'},
			},
		)
		duplicate = self.adapter().submit(XML, None)
		self.assertEqual((duplicate.ok, duplicate.integration_status), (False, 'Rejected'))
		failed = self.adapter().submit(XML, None)
		self.assertEqual((failed.ok, failed.integration_status, failed.document_id), (False, 'Rejected', UUID))
		self.assertIn('ibr-010', failed.body)
		self.assertEqual(failed.reporting_status, 'FAILED')

	@responses.activate
	def test_reauthenticates_once_on_401(self):
		self.add_token('OLD')
		self.add_token('NEW')
		responses.add(responses.POST, f'{BASE}{INVOICE_XML_PATH}', body='expired', status=401)
		responses.add(responses.POST, f'{BASE}{INVOICE_XML_PATH}', json={'status': 'success', 'uuid': UUID})
		result = self.adapter().submit(XML, None)
		self.assertEqual(result.document_id, UUID)
		self.assertEqual(responses.calls[-1].request.headers['Authorization'], 'Bearer NEW')

	@responses.activate
	def test_auth_failure_raises_and_server_errors_resend(self):
		responses.add(responses.POST, f'{BASE}{AUTH_PATH}', json={'error': 'invalid_client'}, status=401)
		self.assertRaises(AuthError, self.adapter().submit, XML, None)
		self.assertEqual(self.adapter().verify()[0], False)
		responses.replace(responses.POST, f'{BASE}{AUTH_PATH}', json={'success': 1, 'data': {'accessToken': 'T'}})
		responses.add(responses.POST, f'{BASE}{INVOICE_XML_PATH}', body='busy', status=503)
		result = self.adapter().submit(XML, None)
		self.assertEqual((result.ok, result.integration_status), (False, 'Resend'))

	@responses.activate
	def test_status_maps_document_status_and_hops(self):
		self.add_token()
		url = f'{BASE}{STATUS_PATH.format(uuid=UUID)}'
		for document_status, expected in (
			('QUEUED', 'Submitted'),
			('SUCCESS', 'Accepted'),
			('FAILED', 'Rejected'),
			('ODD', None),
		):
			responses.add(
				responses.GET,
				url,
				json={'documentStatus': document_status, 'to_c3': {'status': 'SUCCESS'}, 'to_c5': {'status': 'QUEUED'}},
			)
			result = self.adapter().get_status(UUID)
			self.assertEqual(result.integration_status, expected, document_status)
			self.assertEqual((result.exchange_status, result.reporting_status), ('SUCCESS', 'QUEUED'))
			responses.reset()
			self.add_token()
		responses.add(responses.GET, url, json={'message': 'getDocumentStatus not found'}, status=404)
		self.assertIsNone(self.adapter().get_status(UUID).integration_status)

	@responses.activate
	def test_a_duplicate_takes_over_the_original_document(self):
		"""Live 2026-11-08: a resubmitted invoice number answers success 0 with the original's report."""
		self.add_token()
		original = {
			'messageUuid': UUID,
			'documentStatus': 'SUCCESS',
			'from_c2': {'message': 'C2 Document validation done', 'validationResults': []},
			'to_c3': {'status': 'SUCCESS'},
			'to_c5': {'status': 'SUCCESS'},
			'print_url': 'https://fynamics.test/print/x',
		}
		message = 'Invoice number already exists for this seller. Please use a unique invoice number.'
		responses.add(
			responses.POST, f'{BASE}{INVOICE_XML_PATH}', json={'success': 0, 'message': message, 'data': original}
		)
		result = self.adapter().submit(XML, None)
		self.assertEqual(
			(result.ok, result.integration_status, result.document_id, result.exchange_status, result.reporting_status),
			(True, 'Accepted', UUID, 'SUCCESS', 'SUCCESS'),
		)
		# the original still on its way, or refused, stays so
		for document_status, expected, ok in (('QUEUED', 'Submitted', True), ('FAILED', 'Rejected', False)):
			responses.replace(
				responses.POST,
				f'{BASE}{INVOICE_XML_PATH}',
				json={'success': 0, 'message': message, 'data': dict(original, documentStatus=document_status)},
			)
			result = self.adapter().submit(XML, None)
			self.assertEqual((result.ok, result.integration_status, result.document_id), (ok, expected, UUID))

	@responses.activate
	def test_pre_validate_sends_our_xml_and_lists_every_error(self):
		self.add_token()
		url = f'{BASE}{PRE_VALIDATE_PATH}'
		responses.add(
			responses.POST,
			url,
			json={'success': 1, 'valid': True, 'message': 'Invoice passed the validation without errors.'},
		)
		passed = self.adapter().pre_validate(XML)
		self.assertEqual((passed.valid, passed.errors), (True, []))
		sent = responses.calls[-1].request
		self.assertEqual((sent.headers['Content-Type'], sent.body), ('application/xml', XML.encode()))
		responses.replace(
			responses.POST,
			url,
			json={
				'success': 1,
				'valid': False,
				'message': 'C2 Document validation failed',
				'validationResults': [
					{'flag': 'fatal', 'rule': 'ibr-co-15', 'text': '[ibr-co-15]-Invoice total amount with Tax'},
					{'flag': 'fatal', 'rule': 'ibr-010', 'text': '[ibr-010]-Buyer postal address'},
				],
			},
		)
		failed = self.adapter().pre_validate(XML)
		self.assertEqual((failed.valid, failed.message), (False, 'C2 Document validation failed'))
		self.assertEqual(
			failed.errors,
			['[ibr-co-15]-Invoice total amount with Tax', '[ibr-010]-Buyer postal address'],
		)
		responses.replace(
			responses.POST, url, json={'success': 0, 'message': "User doesn't have access to the Seller VAT"}
		)
		refused = self.adapter().pre_validate(XML)
		self.assertEqual((refused.valid, refused.message), (False, "User doesn't have access to the Seller VAT"))

	@responses.activate
	def test_status_carries_the_print_url(self):
		self.add_token()
		responses.add(
			responses.GET,
			f'{BASE}{STATUS_PATH.format(uuid=UUID)}',
			json={'documentStatus': 'SUCCESS', 'print_url': 'https://fynamics.test/print/x'},
		)
		self.assertEqual(self.adapter().get_status(UUID).print_url, 'https://fynamics.test/print/x')
