# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from unittest.mock import patch

import frappe
import requests
from frappe.tests.utils import FrappeTestCase

from uae_compliance.einvoice import asp_client
from uae_compliance.einvoice.providers import AuthError, StatusResult, SubmitResult
from uae_compliance.tests.fixtures import make_sales_invoice, make_test_masters
from uae_compliance.uae_compliance.doctype.uae_sales_invoice_additional_fields.uae_sales_invoice_additional_fields import (
	UAESalesInvoiceAdditionalFields,
)


class StubAdapter:
	name = 'Stub'

	def __init__(self, submit_result=None, status_result=None, raises=None):
		self.submit_result = submit_result
		self.status_result = status_result
		self.raises = raises
		self.calls = []

	def build_payload(self, model, siaf):
		return f'{{"document_identifier": "{model.id}", "client_secret": "hidden"}}'

	def submit(self, payload, siaf):
		self.calls.append(('submit', payload))
		if self.raises:
			raise self.raises
		return self.submit_result

	def get_status(self, document_id):
		self.calls.append(('status', document_id))
		if self.raises:
			raise self.raises
		return self.status_result


def submitted(document_id='DOC-1', status='Submitted', code=200):
	return SubmitResult(
		ok=code < 300,
		status_code=code,
		document_id=document_id,
		body=f'{{"data": {{"id": "{document_id}"}}}}',
		url='https://flick.test/v1/x/documents',
		integration_status=status,
		exchange_status='received',
		reporting_status='pending',
	)


class TestAspClient(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def siaf(self, **kw):
		si = make_sales_invoice(submit=False, **kw)
		doc = UAESalesInvoiceAdditionalFields.create_for_invoice(si.name)
		doc.insert()
		return doc

	def logs(self, siaf):
		return frappe.get_all(
			'UAE Integration Log',
			{'reference_name': siaf.name},
			['request_type', 'status_code', 'request_payload', 'response_payload', 'error'],
			order_by='creation',
		)

	def run_submit(self, siaf, adapter):
		with patch.object(asp_client, 'get_adapter', return_value=adapter):
			ok = asp_client.submit_siaf(siaf.name)
		siaf.reload()
		return ok

	def test_submitted_path(self):
		siaf = self.siaf()
		adapter = StubAdapter(submit_result=submitted())
		self.assertTrue(self.run_submit(siaf, adapter))
		self.assertEqual(siaf.integration_status, 'Submitted')
		self.assertEqual(siaf.document_id, 'DOC-1')
		self.assertEqual(siaf.docstatus, 1)
		self.assertTrue(siaf.submitted_on and siaf.last_attempt)
		self.assertIn('urn:peppol:pint:billing-1@ae-1', siaf.invoice_xml)
		self.assertIn('document_identifier', siaf.asp_payload)
		self.assertEqual((siaf.exchange_status, siaf.reporting_status), ('received', 'pending'))
		si = frappe.db.get_value(
			'Sales Invoice', siaf.sales_invoice, ['uae_status', 'uae_document_id', 'uae_record'], as_dict=True
		)
		self.assertEqual((si.uae_status, si.uae_document_id, si.uae_record), ('Submitted', 'DOC-1', siaf.name))
		logs = self.logs(siaf)
		self.assertEqual([log.request_type for log in logs], ['Submit Invoice'])
		self.assertNotIn('hidden', logs[0].request_payload)

	def test_rejected_stays_draft(self):
		siaf = self.siaf()
		self.assertFalse(self.run_submit(siaf, StubAdapter(submit_result=submitted(None, 'Rejected', 422))))
		self.assertEqual((siaf.integration_status, siaf.docstatus), ('Rejected', 0))
		self.assertIn('"data"', siaf.asp_response)

	def test_transport_error_resend(self):
		siaf = self.siaf()
		self.assertFalse(self.run_submit(siaf, StubAdapter(raises=requests.ConnectionError('down'))))
		self.assertEqual(siaf.integration_status, 'Resend')
		logs = self.logs(siaf)
		self.assertEqual(len(logs), 1)
		self.assertIn('down', logs[0].error)

	def test_auth_error_resend(self):
		siaf = self.siaf()
		self.assertFalse(self.run_submit(siaf, StubAdapter(raises=AuthError('bad creds'))))
		self.assertEqual(siaf.integration_status, 'Resend')
		self.assertEqual(self.logs(siaf)[0].request_type, 'Authenticate')

	def test_unexpected_error_failed(self):
		siaf = self.siaf()
		self.assertFalse(self.run_submit(siaf, StubAdapter(raises=RuntimeError('boom'))))
		self.assertEqual(siaf.integration_status, 'Failed')

	def test_validation_errors_block_submit(self):
		siaf = self.siaf(uae_vat_category='Exempt (E)')  # missing exemption reason
		adapter = StubAdapter(submit_result=submitted())
		self.assertFalse(self.run_submit(siaf, adapter))
		self.assertEqual(siaf.integration_status, 'Failed')
		self.assertIn('IBR-167-AE', siaf.validation_errors)
		self.assertEqual(adapter.calls, [])

	def test_non_submittable_skipped(self):
		siaf = self.siaf()
		siaf.db_set('integration_status', 'Accepted')
		adapter = StubAdapter(submit_result=submitted())
		self.assertFalse(self.run_submit(siaf, adapter))
		self.assertEqual(adapter.calls, [])

	def test_resend_is_retried(self):
		siaf = self.siaf()
		siaf.db_set('integration_status', 'Resend')
		self.assertTrue(self.run_submit(siaf, StubAdapter(submit_result=submitted())))
		self.assertEqual(siaf.integration_status, 'Submitted')

	def test_poll_updates_status(self):
		siaf = self.siaf()
		self.run_submit(siaf, StubAdapter(submit_result=submitted()))
		result = StatusResult(
			integration_status='Accepted',
			exchange_status='delivered',
			reporting_status='reported',
			body='{}',
			url='u',
			status_code=200,
		)
		with patch.object(asp_client, 'get_adapter', return_value=StubAdapter(status_result=result)):
			self.assertEqual(asp_client.poll_siaf_status(siaf.name), 'Accepted')
		siaf.reload()
		self.assertEqual((siaf.integration_status, siaf.reporting_status), ('Accepted', 'reported'))
		self.assertEqual(frappe.db.get_value('Sales Invoice', siaf.sales_invoice, 'uae_status'), 'Accepted')
		self.assertEqual(self.logs(siaf)[-1].request_type, 'Status Check')

	def test_poll_unchanged_returns_none(self):
		siaf = self.siaf()
		self.run_submit(siaf, StubAdapter(submit_result=submitted()))
		result = StatusResult(
			integration_status='Submitted',
			exchange_status='',
			reporting_status='pending',
			body='{}',
			url='u',
			status_code=200,
		)
		with patch.object(asp_client, 'get_adapter', return_value=StubAdapter(status_result=result)):
			self.assertIsNone(asp_client.poll_siaf_status(siaf.name))
