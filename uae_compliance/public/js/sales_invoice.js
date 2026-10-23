// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

const UAE_STATUS_COLORS = {
	Accepted: "green",
	"Accepted with warnings": "green",
	Rejected: "red",
	Failed: "red",
	Resend: "orange",
	Submitted: "blue",
	"Ready For Batch": "blue",
};
const UAE_SUBMITTABLE = ["Ready For Batch", "Resend", "Failed"];

frappe.ui.form.on("Sales Invoice", {
	refresh(frm) {
		// an Excluded Transaction (MD 197/2026): not e-invoiced
		if (frm.doc.docstatus === 1 && (frm.doc.uae_status || "").startsWith("Excluded")) {
			frm.set_intro(
				`<b>${__("UAE E-Invoice Status")}: ${__(frm.doc.uae_status)}</b> — ${__(
					"not e-invoiced (Ministerial Decision 197/2026)"
				)}`,
				"gray"
			);
			return;
		}
		if (frm.doc.docstatus !== 1 || !frm.doc.uae_record) return;
		const status = frm.doc.uae_status || "Ready For Batch";
		frm.set_intro(
			`<b>${__("UAE E-Invoice Status")}: ${__(status)}</b>`,
			UAE_STATUS_COLORS[status] || "blue"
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
		if (
			UAE_SUBMITTABLE.includes(status) &&
			frappe.model.can_write("UAE Sales Invoice Additional Fields")
		) {
			frm.add_custom_button(
				__("Submit to ASP"),
				() => {
					frappe.call({
						method: "uae_compliance.einvoice.api.submit_to_asp",
						args: { siaf_name: frm.doc.uae_record },
						freeze: true,
						freeze_message: __("Submitting to ASP..."),
						callback: (r) => {
							frappe.show_alert({
								message: __("Status: {0}", [r.message.integration_status]),
								indicator: r.message.ok ? "green" : "red",
							});
							frm.reload_doc();
						},
					});
				},
				__("UAE E-Invoicing")
			);
		}
	},
});
