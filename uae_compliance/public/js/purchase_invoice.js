// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

frappe.ui.form.on("Purchase Invoice", {
	refresh(frm) {
		if (frm.doc.uae_incoming_record) {
			frm.add_custom_button(
				__("Incoming E-Invoice"),
				() =>
					frappe.set_route(
						"Form",
						"UAE Incoming E-Invoice",
						frm.doc.uae_incoming_record
					),
				__("UAE E-Invoicing")
			);
		}
	},
});
