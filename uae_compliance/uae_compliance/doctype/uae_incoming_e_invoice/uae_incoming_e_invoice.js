// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

frappe.ui.form.on("UAE Incoming E-Invoice", {
	refresh(frm) {
		if (frm.is_new()) return;

		if (!frm.doc.supplier) {
			frm.add_custom_button(__("Create Supplier"), () =>
				frappe.new_doc("Supplier", {
					supplier_name: frm.doc.supplier_name,
					tax_id: frm.doc.supplier_trn,
					uae_peppol_id: frm.doc.sender_peppol_id,
				})
			);
		}

		if (!frm.doc.purchase_invoice) {
			frm.add_custom_button(__("Create Purchase Invoice"), () =>
				frappe.call({
					method: "uae_compliance.einvoice.incoming.create_purchase_invoice",
					args: { incoming_name: frm.doc.name },
					freeze: true,
					callback(r) {
						frm.reload_doc();
						if (r.message) frappe.set_route("Form", "Purchase Invoice", r.message);
					},
				})
			);
		}
	},
});
