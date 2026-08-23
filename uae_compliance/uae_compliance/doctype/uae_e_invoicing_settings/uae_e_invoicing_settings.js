// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

frappe.ui.form.on('UAE E-Invoicing Settings', {
	verify_credentials(frm) {
		if (frm.is_dirty()) return frappe.msgprint(__('Save the settings first.'));
		frappe.call({
			method: 'uae_compliance.einvoice.api.verify_credentials',
			args: { settings_name: frm.doc.name },
			freeze: true,
			callback: (r) => frappe.msgprint({ message: r.message.message, indicator: r.message.ok ? 'green' : 'red', title: __('Verify Credentials') }),
		});
	},
	register_webhook(frm) {
		if (frm.is_dirty()) return frappe.msgprint(__('Save the settings first.'));
		frappe.call({
			method: 'uae_compliance.einvoice.api.register_webhook',
			args: { settings_name: frm.doc.name },
			freeze: true,
			callback: (r) => {
				frappe.msgprint(__('Webhook registered: {0}<br>Callback: {1}', [r.message.subscription_id, r.message.callback_url]));
				frm.reload_doc();
			},
		});
	},
});
