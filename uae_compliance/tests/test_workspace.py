# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""The E-Invoicing workspace replaces UAE E-Invoicing and carries the Oman-style insights."""

import frappe
from frappe.tests.utils import FrappeTestCase

from uae_compliance.patches.v1_0.rename_workspace_to_e_invoicing import OLD_WORKSPACE, execute


class TestEInvoicingWorkspace(FrappeTestCase):
	def test_workspace_cards_and_shortcuts(self):
		"""Verify the workspace includes the expected number cards and leading shortcuts."""
		workspace = frappe.get_doc('Workspace', 'E-Invoicing')
		cards = [row.number_card_name for row in workspace.number_cards]
		for card in (
			'Accepted E-Invoices',
			'Rejected E-Invoices',
			'Pending E-Invoices',
			'Credit Notes',
			'Failed E-Invoices',
			'Incoming E-Invoices To Review',
		):
			self.assertIn(card, cards)
			self.assertTrue(frappe.db.exists('Number Card', card), card)
		self.assertEqual(
			[row.label for row in workspace.shortcuts][:3],
			['Overall Integration Dashboard', 'E-Invoicing Settings', 'E-Invoices'],
		)

	def test_patch_removes_the_old_workspace(self):
		"""Verify the patch deletes the old workspace and preserves E-Invoicing."""
		# a site migrated before the rename still has it; otherwise recreate it
		if not frappe.db.exists('Workspace', OLD_WORKSPACE):
			old = frappe.copy_doc(frappe.get_doc('Workspace', 'E-Invoicing'))
			old.update({'label': OLD_WORKSPACE, 'title': OLD_WORKSPACE})
			old.insert(ignore_permissions=True)
		self.assertTrue(frappe.db.exists('Workspace', OLD_WORKSPACE))
		execute()
		self.assertFalse(frappe.db.exists('Workspace', OLD_WORKSPACE))
		self.assertTrue(frappe.db.exists('Workspace', 'E-Invoicing'))
