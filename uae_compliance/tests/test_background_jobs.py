# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from uae_compliance.einvoice import background_jobs
from uae_compliance.tests.fixtures import make_sales_invoice, make_test_masters
from uae_compliance.uae_compliance.doctype.uae_sales_invoice_additional_fields.uae_sales_invoice_additional_fields import (
	UAESalesInvoiceAdditionalFields,
	get_latest_siaf,
)


class TestBackgroundJobs(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def setUp(self):
		# isolate from records created by other test classes
		frappe.db.sql("update `tabUAE Sales Invoice Additional Fields` set integration_status='Accepted' where docstatus<2")

	def test_sync_submits_pending_latest_only(self):
		ready = get_latest_siaf(make_sales_invoice().name)
		resend = get_latest_siaf(make_sales_invoice().name)
		resend.db_set('integration_status', 'Resend')
		accepted = get_latest_siaf(make_sales_invoice().name)
		accepted.db_set('integration_status', 'Accepted')
		old = get_latest_siaf(make_sales_invoice().name)
		UAESalesInvoiceAdditionalFields.create_for_invoice(old.sales_invoice).insert()  # demotes `old`
		newer = get_latest_siaf(old.sales_invoice)

		attempted = []
		with patch.object(background_jobs, 'submit_siaf', side_effect=lambda n: attempted.append(n) or True), patch.object(
			background_jobs.frappe.db, 'commit'
		):
			result = background_jobs.sync_e_invoices(batch_size=2)
		self.assertEqual(sorted(attempted), sorted([ready.name, resend.name, newer.name]))
		self.assertEqual(result, {'attempted': 3, 'submitted': 3})

	def test_one_failure_does_not_stop_the_loop(self):
		a = get_latest_siaf(make_sales_invoice().name)
		b = get_latest_siaf(make_sales_invoice().name)
		attempted = []

		def boom(name):
			attempted.append(name)
			if name == a.name:
				raise RuntimeError('boom')
			return True

		with patch.object(background_jobs, 'submit_siaf', side_effect=boom), patch.object(background_jobs.frappe.db, 'commit'), patch.object(
			background_jobs.frappe.db, 'rollback'
		) as rollback:
			result = background_jobs.sync_e_invoices()
		self.assertEqual(sorted(attempted), sorted([a.name, b.name]))
		self.assertTrue(rollback.called)
		self.assertEqual(result, {'attempted': 2, 'submitted': 1})

	def test_sync_submitted_statuses(self):
		# A Submitted record is a *submitted* document (docstatus 1) — the poller must select those, not drafts.
		s = get_latest_siaf(make_sales_invoice().name)
		s.db_set({'integration_status': 'Submitted', 'document_id': 'DOC-1', 'allow_submit': 1})
		s.reload()
		s.submit()
		self.assertEqual(s.docstatus, 1)
		draft = get_latest_siaf(make_sales_invoice().name)
		draft.db_set({'integration_status': 'Submitted', 'document_id': 'DOC-2'})  # inconsistent draft: must be ignored
		with patch.object(background_jobs, 'poll_siaf_status', return_value='Accepted') as poll, patch.object(background_jobs.frappe.db, 'commit'):
			result = background_jobs.sync_submitted_statuses()
		poll.assert_called_once_with(s.name)
		self.assertEqual(result, {'checked': 1, 'updated': 1})

	def test_add_batch_to_background_queue(self):
		self.assertIn(background_jobs.add_batch_to_background_queue, frappe.whitelisted)
		with patch.object(background_jobs.frappe, 'enqueue') as enqueue:
			background_jobs.add_batch_to_background_queue()
		kwargs = enqueue.call_args.kwargs
		self.assertEqual((kwargs['queue'], kwargs['deduplicate']), ('long', True))
		self.assertEqual(kwargs['job_id'], 'uae_compliance.sync_e_invoices')
