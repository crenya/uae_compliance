# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Frappe 16 desk: the Overall Integration Dashboard replaces the E-Invoicing workspace (Home)."""

import json

import frappe
from frappe.tests.utils import FrappeTestCase

from uae_compliance.patches.v16_0.remove_e_invoicing_workspace import WORKSPACES, execute

DASHBOARD = 'UAE E-Invoicing Overview'


def sidebar_items(title):
	path = frappe.get_app_path('uae_compliance', 'uae_compliance', 'sidebar', frappe.scrub(title))
	with open(f'{path}/{frappe.scrub(title)}.json') as f:
		return json.load(f)['items']


class TestDesk(FrappeTestCase):
	def test_the_app_opens_on_the_overall_integration_dashboard(self):
		first = sidebar_items('UAE E-Invoicing')[0]
		self.assertEqual(
			(first['label'], first['link_type'], first['link_to']),
			('Overall Integration Dashboard', 'Dashboard', DASHBOARD),
		)
		self.assertFalse([item for item in sidebar_items('UAE E-Invoicing') if item.get('link_type') == 'Workspace'])
		[app] = frappe.get_hooks('add_to_apps_screen', app_name='uae_compliance')
		self.assertEqual(app['route'], '/desk/dashboard-view/UAE%20E-Invoicing%20Overview')

	def test_the_dashboard_carries_every_number_card(self):
		cards = [row.card for row in frappe.get_doc('Dashboard', DASHBOARD).cards]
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

	def test_the_home_shortcuts_are_in_the_sidebar(self):
		links = {item.get('link_to') for item in sidebar_items('UAE E-Invoicing')}
		for target in (
			'UAE E-Invoicing Settings',
			'UAE Sales Invoice Additional Fields',
			'Sales Invoice',
			'Purchase Invoice',
			'UAE Integration Log',
			'UAE Webhook Log',
			'UAE Incoming E-Invoice',
			'uae-e-invoicing-sync',
		):
			self.assertIn(target, links)

	def test_the_patch_removes_the_workspace(self):
		for name in WORKSPACES:
			if not frappe.db.exists('Workspace', name):
				frappe.get_doc(
					{'doctype': 'Workspace', 'label': name, 'title': name, 'module': 'UAE Compliance', 'public': 1}
				).insert(ignore_permissions=True)
		execute()
		self.assertFalse([name for name in WORKSPACES if frappe.db.exists('Workspace', name)])
