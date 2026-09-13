// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

frappe.pages['uae-e-invoicing-sync'].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __('UAE E-Invoicing Sync'),
		single_column: true,
	});
	$(`<p class="text-muted">${__(
		'Submits every e-invoice record in status Ready For Batch or Resend to the ASP on the background "long" queue. The hourly scheduler does the same automatically.'
	)}</p>`).appendTo(page.body);
	page.set_primary_action(__('Sync Now'), () => {
		frappe.call({
			method: 'uae_compliance.einvoice.background_jobs.add_batch_to_background_queue',
			freeze: true,
			callback: () => {
				frappe.show_alert({ message: __('Sync job queued'), indicator: 'green' });
				frappe.msgprint(__('The sync job has been queued. Track progress in UAE Integration Log.'));
			},
		});
	});
};
