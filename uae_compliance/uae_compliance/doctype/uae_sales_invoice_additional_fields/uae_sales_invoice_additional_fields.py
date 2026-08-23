# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from __future__ import annotations

import uuid as uuidlib

import frappe
from frappe import _
from frappe.model.document import Document

from uae_compliance.throw import fthrow

SIAF = 'UAE Sales Invoice Additional Fields'
READY = 'Ready For Batch'


class UAESalesInvoiceAdditionalFields(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		from uae_compliance.uae_compliance.doctype.uae_additional_buyer_ids.uae_additional_buyer_ids import (
			UAEAdditionalBuyerIDs,
		)

		additional_buyer_ids: DF.Table[UAEAdditionalBuyerIDs]
		allow_submit: DF.Check
		amended_from: DF.Link | None
		asp_payload: DF.Code | None
		asp_response: DF.Code | None
		buyer_country_code: DF.Data | None
		buyer_emirate: DF.Data | None
		buyer_name: DF.Data | None
		buyer_peppol_id: DF.Data | None
		buyer_trn: DF.Data | None
		company: DF.Link | None
		customer: DF.Link | None
		document_id: DF.Data | None
		exchange_status: DF.Data | None
		integration_status: DF.Literal["Ready For Batch", "Submitted", "Accepted", "Accepted with warnings", "Rejected", "Resend", "Failed"]
		invoice_type_code: DF.Data | None
		invoice_xml: DF.Code | None
		is_latest: DF.Check
		last_attempt: DF.Datetime | None
		profile_execution_id: DF.Data | None
		reporting_status: DF.Data | None
		sales_invoice: DF.Link
		submitted_on: DF.Datetime | None
		uuid: DF.Data | None
		validation_errors: DF.SmallText | None
	# end: auto-generated types

	@staticmethod
	def create_for_invoice(sales_invoice: str) -> UAESalesInvoiceAdditionalFields:
		doc = frappe.new_doc(SIAF)
		doc.sales_invoice = sales_invoice
		doc.flags.ignore_permissions = True
		return doc

	def before_insert(self):
		self.integration_status = READY
		self.is_latest = 1
		self.uuid = self.uuid or str(uuidlib.uuid4())
		frappe.db.set_value(
			SIAF, {'sales_invoice': self.sales_invoice, 'is_latest': 1}, 'is_latest', 0, update_modified=False
		)

	def before_submit(self):
		if not self.allow_submit:
			fthrow(_('This record is submitted automatically once the ASP accepts the document.'))

	def before_cancel(self):
		fthrow(_('Cancel the Sales Invoice instead; e-invoice records are immutable.'))


def get_latest_siaf(sales_invoice: str) -> UAESalesInvoiceAdditionalFields | None:
	name = frappe.db.get_value(
		SIAF, {'sales_invoice': sales_invoice, 'is_latest': 1, 'docstatus': ['<', 2]}, 'name'
	)
	return frappe.get_doc(SIAF, name) if name else None
