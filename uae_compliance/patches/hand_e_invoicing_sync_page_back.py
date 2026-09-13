import frappe


def execute():
	"""The UAE sync page was renamed to `uae-e-invoicing-sync`: it used to share the name `e-invoicing-sync` with
	ksa_compliance's page, and whichever app synced last owned the Page row. Give the old row back to KSA when it is
	installed (its files serve that name); otherwise remove the orphan so the desk does not load a page that no longer
	exists.
	"""
	if not frappe.db.exists("Page", "e-invoicing-sync"):
		return
	if frappe.db.get_value("Page", "e-invoicing-sync", "module") != "UAE Compliance":
		return
	if "ksa_compliance" in frappe.get_installed_apps():
		frappe.db.set_value("Page", "e-invoicing-sync", "module", "KSA Compliance", update_modified=False)
	else:
		frappe.delete_doc("Page", "e-invoicing-sync", force=True, ignore_permissions=True)
