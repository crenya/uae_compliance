// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

frappe.query_reports['UAE E-Invoice Integration Details'] = {
	filters: [
		{ fieldname: 'company', label: __('Company'), fieldtype: 'Link', options: 'Company', default: frappe.defaults.get_user_default('Company') },
		{ fieldname: 'from_date', label: __('From Date'), fieldtype: 'Date', default: frappe.datetime.month_start(), reqd: 1 },
		{ fieldname: 'to_date', label: __('To Date'), fieldtype: 'Date', default: frappe.datetime.month_end(), reqd: 1 },
		{
			fieldname: 'integration_status',
			label: __('Integration Status'),
			fieldtype: 'Select',
			options: '\nReady For Batch\nSubmitted\nAccepted\nAccepted with warnings\nRejected\nResend\nFailed',
		},
	],
};
