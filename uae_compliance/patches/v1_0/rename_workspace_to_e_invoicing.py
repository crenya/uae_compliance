# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

import frappe

OLD_WORKSPACE = 'UAE E-Invoicing'


def execute():
	"""The workspace was renamed to "E-Invoicing"; migrate syncs the new one but
	never deletes the old record, which would leave two sidebar entries."""
	if frappe.db.exists('Workspace', OLD_WORKSPACE) and frappe.db.exists('Workspace', 'E-Invoicing'):
		frappe.delete_doc('Workspace', OLD_WORKSPACE, ignore_permissions=True, force=True)
