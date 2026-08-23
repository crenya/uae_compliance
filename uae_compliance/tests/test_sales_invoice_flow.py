# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from uae_compliance.einvoice import sales_invoice as handlers
from uae_compliance.tests.fixtures import BUYER_TRN, COMPANY, get_settings, make_sales_invoice, make_test_masters
from uae_compliance.uae_compliance.doctype.uae_sales_invoice_additional_fields.uae_sales_invoice_additional_fields import (
	get_latest_siaf,
)


class TestSalesInvoiceFlow(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def test_on_submit_creates_siaf_with_xml(self):
		si = make_sales_invoice()
		siaf = get_latest_siaf(si.name)
		self.assertIsNotNone(siaf)
		self.assertEqual(siaf.integration_status, 'Ready For Batch')
		self.assertIn('urn:peppol:pint:billing-1@ae-1', siaf.invoice_xml)
		self.assertEqual(siaf.invoice_type_code, '380')
		self.assertEqual(siaf.profile_execution_id, '00000000')
		self.assertEqual((siaf.buyer_trn, siaf.buyer_emirate, siaf.buyer_country_code), (BUYER_TRN, 'DXB', 'AE'))
		self.assertEqual(siaf.validation_errors or '', '')
		si.reload()
		self.assertEqual((si.uae_status, si.uae_record), ('Ready For Batch', siaf.name))

	def test_no_siaf_when_settings_revoked(self):
		settings = get_settings()
		frappe.db.set_value('UAE E-Invoicing Settings', settings.name, 'status', 'Revoked')
		try:
			si = make_sales_invoice()
			self.assertIsNone(get_latest_siaf(si.name))
			self.assertFalse(si.uae_status)
		finally:
			frappe.db.set_value('UAE E-Invoicing Settings', settings.name, 'status', 'Active')

	def test_no_siaf_for_non_uae_company(self):
		si = make_sales_invoice(submit=False)
		with patch.object(handlers.UAEEInvoicingSettings, 'for_company', return_value=None):
			si.submit()
		self.assertIsNone(get_latest_siaf(si.name))

	def test_validate_throws_with_rule_list(self):
		si = make_sales_invoice(submit=False, uae_vat_category='Exempt (E)')
		with self.assertRaises(frappe.ValidationError) as ctx:
			si.submit()
		self.assertIn('IBR-EXEMPT-REASON', str(ctx.exception))

	def test_validate_skipped_when_flagged(self):
		si = make_sales_invoice(submit=False, uae_vat_category='Exempt (E)')
		si.flags.ignore_uae_validation = True
		si.submit()
		siaf = get_latest_siaf(si.name)
		self.assertIn('IBR-EXEMPT-REASON', siaf.validation_errors)

	def test_generation_failure_does_not_block_submit(self):
		si = make_sales_invoice(submit=False)
		with patch.object(handlers, 'build_invoice_xml', side_effect=RuntimeError('lxml exploded')):
			si.submit()
		self.assertEqual(si.docstatus, 1)
		siaf = get_latest_siaf(si.name)
		self.assertIsNotNone(siaf)
		self.assertIn('lxml exploded', siaf.validation_errors)
		self.assertFalse(siaf.invoice_xml)

	def test_live_mode_enqueues_submit(self):
		settings = get_settings()
		frappe.db.set_value('UAE E-Invoicing Settings', settings.name, 'sync_mode', 'Live')
		try:
			with patch.object(handlers.frappe, 'enqueue') as enqueue:
				si = make_sales_invoice()
			self.assertTrue(enqueue.called)
			kwargs = enqueue.call_args.kwargs
			self.assertEqual(kwargs['siaf_name'], get_latest_siaf(si.name).name)
			self.assertTrue(kwargs['enqueue_after_commit'])
		finally:
			frappe.db.set_value('UAE E-Invoicing Settings', settings.name, 'sync_mode', 'Batches')

	def test_batch_mode_does_not_enqueue(self):
		with patch.object(handlers.frappe, 'enqueue') as enqueue:
			make_sales_invoice()
		self.assertFalse(enqueue.called)

	def test_before_cancel_blocks_reported(self):
		si = make_sales_invoice()
		get_latest_siaf(si.name).db_set('integration_status', 'Submitted')
		self.assertRaises(frappe.ValidationError, si.cancel)

	def test_cancel_allowed_when_ready(self):
		si = make_sales_invoice()
		si.cancel()
		self.assertEqual(si.docstatus, 2)

	def test_submit_is_idempotent(self):
		si = make_sales_invoice()
		handlers.on_submit(si)  # second call (e.g. re-run of hooks) must not create a second record
		self.assertEqual(frappe.db.count('UAE Sales Invoice Additional Fields', {'sales_invoice': si.name}), 1)
