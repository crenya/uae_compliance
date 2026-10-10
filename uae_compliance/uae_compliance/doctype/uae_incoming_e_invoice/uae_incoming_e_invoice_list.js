// Copyright (c) 2026, sammish and contributors
// For license information, please see license.txt

frappe.listview_settings["UAE Incoming E-Invoice"] = {
	get_indicator(doc) {
		const colors = {
			Received: "blue",
			"Draft Created": "blue",
			"Needs Review": "orange",
			Processed: "green",
			Error: "red",
		};
		return [__(doc.status), colors[doc.status] || "gray", `status,=,${doc.status}`];
	},
};
