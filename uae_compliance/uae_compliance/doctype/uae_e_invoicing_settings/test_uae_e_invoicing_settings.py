# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

import frappe
from frappe.tests.utils import FrappeTestCase

# Our fixtures create the UAE masters; ERPNext's generic Customer test records trip a
# MariaDB-version bug in the Loyalty Program lookup, so skip dependency auto-creation.
test_ignore = ['Customer', 'Sales Invoice', 'Company', 'Supplier']

from uae_compliance.tests.fixtures import COMPANY, make_test_masters


class TestUAEEInvoicingSettings(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_test_masters()

	def _doc(self, **kw):
		d = {
			'doctype': 'UAE E-Invoicing Settings',
			'company': COMPANY,
			'trn': '100000000000003',
			'peppol_participant_id': '0235:100000000000003',
			'asp_provider': 'Generic',
			'environment': 'Sandbox',
		}
		d.update(kw)
		return frappe.get_doc(d)

	def test_trn_must_be_15_digits(self):
		self.assertRaises(frappe.ValidationError, self._doc(trn='123', status='Revoked').insert)

	def test_peppol_id_needs_scheme(self):
		self.assertRaises(frappe.ValidationError, self._doc(peppol_participant_id='1234', status='Revoked').insert)

	def test_only_one_active_per_company(self):
		# fixtures already created an Active record for COMPANY
		self.assertRaises(frappe.ValidationError, self._doc().insert)

	def test_revoked_duplicate_allowed_and_not_returned_by_lookup(self):
		from uae_compliance.uae_compliance.doctype.uae_e_invoicing_settings.uae_e_invoicing_settings import (
			UAEEInvoicingSettings,
		)

		revoked = self._doc(status='Revoked').insert()
		active = UAEEInvoicingSettings.for_company(COMPANY)
		self.assertIsNotNone(active)
		self.assertNotEqual(active.name, revoked.name)

	def test_cannot_delete(self):
		settings = frappe.get_doc('UAE E-Invoicing Settings', {'company': COMPANY, 'status': 'Active'})
		self.assertRaises(frappe.ValidationError, settings.delete)
