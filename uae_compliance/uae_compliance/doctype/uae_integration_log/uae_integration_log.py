# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

# import frappe
from frappe.model.document import Document


class UAEIntegrationLog(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		duration_ms: DF.Int
		endpoint: DF.Data | None
		error: DF.SmallText | None
		http_method: DF.Data | None
		provider: DF.Data | None
		reference_doctype: DF.Link | None
		reference_name: DF.DynamicLink | None
		request_payload: DF.Code | None
		request_type: DF.Literal["Authenticate", "Verify", "Submit Invoice", "Status Check", "Fetch Document", "Register Webhook", "Other"]
		response_payload: DF.Code | None
		status_code: DF.Data | None
	# end: auto-generated types
	pass
