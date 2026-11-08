// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

frappe.ui.form.on("UAE Sales Invoice Additional Fields", {
	refresh(frm) {
		if (frm.is_new()) return;
		if (
			["Ready For Batch", "Resend", "Failed"].includes(frm.doc.integration_status) &&
			frm.doc.docstatus === 0
		) {
			frm.add_custom_button(__("Submit to ASP"), () => {
				frappe.call({
					method: "uae_compliance.einvoice.api.submit_to_asp",
					args: { siaf_name: frm.doc.name },
					freeze: true,
					callback: (r) => {
						frappe.show_alert({
							message: __("Status: {0}", [r.message.integration_status]),
							indicator: r.message.ok ? "green" : "red",
						});
						frm.reload_doc();
					},
				});
			}).addClass("btn-primary");
		}
		if (["Accepted", "Accepted with warnings"].includes(frm.doc.integration_status)) {
			frm.add_custom_button(__("ASP Print"), () => {
				frappe.call({
					method: "uae_compliance.einvoice.api.asp_print_url",
					args: { siaf_name: frm.doc.name },
					callback: ({ message }) => window.open(message),
				});
			});
		}
		if (["Ready For Batch", "Resend", "Failed"].includes(frm.doc.integration_status)) {
			frm.add_custom_button(__("Validate with ASP"), () => {
				frappe.call({
					method: "uae_compliance.einvoice.api.pre_validate",
					args: {
						doctype: frm.doc.invoice_doctype || "Sales Invoice",
						name: frm.doc.sales_invoice,
					},
					freeze: true,
					callback: ({ message: result }) => {
						const lines = [result.message, ...result.errors].filter(Boolean);
						frappe.msgprint({
							title: result.valid
								? __("Passed validation")
								: __("Validation result"),
							indicator: result.valid
								? "green"
								: result.valid === false
								? "red"
								: "orange",
							message: lines
								.map((line) => frappe.utils.escape_html(line))
								.join("<br>"),
						});
					},
				});
			});
		}
		if (["Rejected", "Failed"].includes(frm.doc.integration_status) && frm.doc.is_latest) {
			frm.add_custom_button(__("Fix Rejection"), () => {
				frappe.confirm(
					__("Create a new e-invoice record for this invoice and retry?"),
					() => {
						frappe.call({
							method: "uae_compliance.einvoice.api.fix_rejection",
							args: { siaf_name: frm.doc.name },
							freeze: true,
							callback: (r) =>
								frappe.set_route(
									"Form",
									"UAE Sales Invoice Additional Fields",
									r.message
								),
						});
					}
				);
			});
		}
	},
	download_xml(frm) {
		window.open(
			`/api/method/uae_compliance.einvoice.api.download_xml?siaf_name=${encodeURIComponent(
				frm.doc.name
			)}`
		);
	},
});
