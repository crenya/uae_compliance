# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

import frappe
from frappe.tests.utils import FrappeTestCase

# Our fixtures create the UAE masters; ERPNext's generic Customer test records trip a
# MariaDB-version bug in the Loyalty Program lookup, so skip dependency auto-creation.
test_ignore = ['Customer', 'Sales Invoice', 'Company', 'Supplier']

from uae_compliance.tests.fixtures import make_sales_invoice, make_test_masters
from uae_compliance.uae_compliance.doctype.uae_sales_invoice_additional_fields.uae_sales_invoice_additional_fields import (
	UAESalesInvoiceAdditionalFields,
	get_latest_siaf,
)


class TestUAESalesInvoiceAdditionalFields(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def test_is_latest_demotes_previous(self):
		si = make_sales_invoice()
		first = get_latest_siaf(si.name)
		self.assertIsNotNone(first)
		second = UAESalesInvoiceAdditionalFields.create_for_invoice(si.name)
		second.insert()
		first.reload()
		self.assertEqual((first.is_latest, second.is_latest, second.integration_status), (0, 1, 'Ready For Batch'))
		self.assertTrue(second.uuid)
		self.assertEqual(get_latest_siaf(si.name).name, second.name)

	def test_manual_submit_blocked(self):
		si = make_sales_invoice()
		siaf = get_latest_siaf(si.name)
		self.assertRaises(frappe.ValidationError, siaf.submit)
