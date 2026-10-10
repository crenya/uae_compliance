// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

frappe.query_reports['UAE E-Invoicing Readiness'] = {
	filters: [
		{
			fieldname: 'company',
			label: __('Company'),
			fieldtype: 'Link',
			options: 'Company',
			reqd: 1,
			default: frappe.defaults.get_user_default('Company'),
		},
	],
};
