# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

# import frappe
from frappe.model.document import Document


class UAEWebhookLog(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		document_id: DF.Data | None
		event_type: DF.Data | None
		exchange_status: DF.Data | None
		payload: DF.Code | None
		processed: DF.Check
		reporting_status: DF.Data | None
		siaf: DF.Link | None
		status: DF.Data | None
		verified: DF.Check
	# end: auto-generated types
	pass
