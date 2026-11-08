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

// the ASP's full validation, without sending anything (shared with the e-invoice record form)
function uae_pre_validate(doctype, name) {
	frappe.call({
		method: "uae_compliance.einvoice.api.pre_validate",
		args: { doctype, name },
		freeze: true,
		freeze_message: __("Validating with the ASP..."),
		callback: ({ message: result }) => {
			const lines = [result.message, ...result.errors].filter(Boolean);
			frappe.msgprint({
				title: result.valid ? __("Passed validation") : __("Validation result"),
				indicator: result.valid ? "green" : result.valid === false ? "red" : "orange",
				message: lines.map((line) => frappe.utils.escape_html(line)).join("<br>"),
			});
		},
	});
}

frappe.ui.form.on("Sales Invoice", {
	refresh(frm) {
		// a draft can be checked before it is submitted (UAE companies only)
		if (frm.doc.docstatus === 0 && !frm.is_new()) {
			frappe.db.get_value("Company", frm.doc.company, "country").then(({ message }) => {
				if (message && message.country === "United Arab Emirates") {
					frm.add_custom_button(
						__("Validate with ASP"),
						() => uae_pre_validate(frm.doctype, frm.doc.name),
						__("UAE E-Invoicing")
					);
				}
			});
		}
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
		if (["Accepted", "Accepted with warnings"].includes(status)) {
			frm.add_custom_button(
				__("ASP Print"),
				() =>
					frappe.call({
						method: "uae_compliance.einvoice.api.asp_print_url",
						args: { siaf_name: frm.doc.uae_record },
						callback: ({ message }) => window.open(message),
					}),
				__("UAE E-Invoicing")
			);
		}
		if (UAE_SUBMITTABLE.includes(status)) {
			frm.add_custom_button(
				__("Validate with ASP"),
				() => uae_pre_validate(frm.doctype, frm.doc.name),
				__("UAE E-Invoicing")
			);
		}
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
