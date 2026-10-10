# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""A rejected or failed e-invoice alerts the users of the company's alert role."""

import json
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from uae_compliance.einvoice.asp_client import set_status
from uae_compliance.tests.fixtures import COMPANY, make_sales_invoice, make_test_masters
from uae_compliance.uae_compliance.doctype.uae_sales_invoice_additional_fields.uae_sales_invoice_additional_fields import (
	UAESalesInvoiceAdditionalFields,
)

ALERT_USER = 'uae-alerts@example.com'
ENQUEUE = 'uae_compliance.einvoice.alerts.enqueue_create_notification'


def make_user(email, role):
	if not frappe.db.exists('User', email):
		frappe.get_doc(
			{'doctype': 'User', 'email': email, 'first_name': email.split('@')[0], 'send_welcome_email': 0}
		).insert(ignore_permissions=True)
	user = frappe.get_doc('User', email)
	user.add_roles(role)
	return user


class TestAlerts(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()
		make_user(ALERT_USER, 'Accounts Manager')

	def siaf(self):
		doc = UAESalesInvoiceAdditionalFields.create_for_invoice(make_sales_invoice(submit=False).name)
		doc.insert()
		return doc

	def alerts(self, action):
		with patch(ENQUEUE) as enqueue:
			action()
		return enqueue.call_args_list

	def test_rejection_alerts_once_with_the_asp_reason(self):
		siaf = self.siaf()
		siaf.db_set(
			'asp_response',
			json.dumps(
				{
					'documentStatus': 'FAILED',
					'from_c2': {'validationResults': [{'text': '[ibr-143-ae] seller address'}]},
				}
			),
		)
		calls = self.alerts(lambda: set_status(siaf, 'Rejected'))
		self.assertEqual(len(calls), 1)
		users, doc = calls[0].args
		self.assertIn(ALERT_USER, users)
		self.assertIn(siaf.sales_invoice, doc['subject'])
		self.assertIn('ibr-143-ae', doc['email_content'])
		self.assertEqual(self.alerts(lambda: set_status(siaf, 'Rejected')), [], 'no second alert without a change')

	def test_progress_does_not_alert_and_failure_does(self):
		siaf = self.siaf()
		self.assertEqual(self.alerts(lambda: set_status(siaf, 'Submitted')), [])
		self.assertEqual(self.alerts(lambda: set_status(siaf, 'Accepted')), [])
		siaf.db_set('validation_errors', 'IBR-SELLER-TRN: Seller TRN must be 15 digits')
		calls = self.alerts(lambda: set_status(siaf, 'Failed'))
		self.assertEqual(len(calls), 1)
		self.assertIn('IBR-SELLER-TRN', calls[0].args[1]['email_content'])

	def test_alert_role_comes_from_settings(self):
		auditor = make_user('uae-alerts-auditor@example.com', 'Auditor')
		name = frappe.db.get_value('UAE E-Invoicing Settings', {'company': COMPANY, 'status': 'Active'})
		frappe.db.set_value('UAE E-Invoicing Settings', name, 'alert_role', 'Auditor')
		self.addCleanup(frappe.db.set_value, 'UAE E-Invoicing Settings', name, 'alert_role', None)
		users = self.alerts(lambda: set_status(self.siaf(), 'Rejected'))[0].args[0]
		self.assertIn(auditor.email, users)
		self.assertNotIn(ALERT_USER, users)
