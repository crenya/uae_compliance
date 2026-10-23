// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

const UAE_PURCHASE_STATUS_COLORS = {
	Accepted: "green",
	"Accepted with warnings": "green",
	Processed: "green",
	Rejected: "red",
	Failed: "red",
	Error: "red",
	"Needs Review": "orange",
	Resend: "orange",
	Submitted: "blue",
	"Ready For Batch": "blue",
	Received: "blue",
	"Draft Created": "blue",
};

frappe.ui.form.on("Purchase Invoice", {
	refresh(frm) {
		// a supplier e-invoice we received
		if (frm.doc.uae_incoming_record) {
			frappe.db
				.get_value("UAE Incoming E-Invoice", frm.doc.uae_incoming_record, "status")
				.then(({ message }) => {
					const status = (message && message.status) || "Received";
					frm.set_intro(
						`<b>${__("Supplier E-Invoice")}: ${__(status)}</b>`,
						UAE_PURCHASE_STATUS_COLORS[status] || "blue"
					);
				});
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
		// a self-billed purchase within our Tax Group (MD 197/2026): not e-invoiced
		if (frm.doc.docstatus === 1 && (frm.doc.uae_status || "").startsWith("Excluded")) {
			frm.set_intro(
				`<b>${__("UAE E-Invoice Status (self-billed)")}: ${__(
					frm.doc.uae_status
				)}</b> — ${__("not e-invoiced (Ministerial Decision 197/2026)")}`,
				"gray"
			);
		}
		// a self-billed e-invoice we issued for the supplier
		if (frm.doc.docstatus === 1 && frm.doc.uae_record) {
			const status = frm.doc.uae_status || "Ready For Batch";
			frm.set_intro(
				`<b>${__("UAE E-Invoice Status (self-billed)")}: ${__(status)}</b>`,
				UAE_PURCHASE_STATUS_COLORS[status] || "blue"
			);
			frm.add_custom_button(
				__("Open E-Invoice Record"),
				() =>
					frappe.set_route(
						"Form",
						"UAE Sales Invoice Additional Fields",
						frm.doc.uae_record
					),
				__("UAE E-Invoicing")
			);
		}
	},
});
