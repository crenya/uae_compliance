// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

frappe.listview_settings['UAE Sales Invoice Additional Fields'] = {
	add_fields: ['integration_status'],
	get_indicator(doc) {
		const colors = {
			Accepted: 'green',
			'Accepted with warnings': 'yellow',
			Rejected: 'red',
			Failed: 'red',
			Resend: 'orange',
			Submitted: 'blue',
			'Ready For Batch': 'gray',
		};
		const status = doc.integration_status || 'Ready For Batch';
		return [__(status), colors[status] || 'gray', `integration_status,=,${status}`];
	},
};
