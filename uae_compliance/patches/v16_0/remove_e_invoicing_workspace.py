# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

import frappe

# the workspace and the name it had before it was renamed to E-Invoicing
WORKSPACES = ('E-Invoicing', 'UAE E-Invoicing')


def execute():
	"""On Frappe 16 the UAE E-Invoicing sidebars and the Overall Integration Dashboard replace
	the E-Invoicing workspace (its Home page)."""
	for workspace in WORKSPACES:
		if frappe.db.exists('Workspace', workspace):
			frappe.delete_doc('Workspace', workspace, ignore_permissions=True, force=True)
