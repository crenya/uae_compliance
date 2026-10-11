# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document

from uae_compliance.throw import fthrow

SETTINGS = 'UAE E-Invoicing Settings'


class UAEEInvoicingSettings(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		from uae_compliance.uae_compliance.doctype.uae_additional_seller_ids.uae_additional_seller_ids import (
			UAEAdditionalSellerIDs,
		)

		access_token: DF.Password | None
		additional_seller_ids: DF.Table[UAEAdditionalSellerIDs]
		alert_role: DF.Link | None
		api_key: DF.Password | None
		asp_base_url: DF.Data | None
		asp_provider: DF.Literal['Flick Network', 'Fynamics', 'Generic']
		auth_method: DF.Literal['OAuth Client Credentials', 'API Key']
		client_id: DF.Data | None
		client_secret: DF.Password | None
		company: DF.Link
		enabled: DF.Check
		environment: DF.Literal['Sandbox', 'Production']
		excise_account: DF.Link | None
		incoming_enabled: DF.Check
		incoming_expense_account: DF.Link | None
		incoming_fetched_upto: DF.Date | None
		incoming_lookback_days: DF.Int
		input_vat_account: DF.Link | None
		legal_registration_authority: DF.Data | None
		legal_registration_number: DF.Data | None
		payee_account_id: DF.Data | None
		legal_registration_type: DF.Literal['', 'TL', 'EID', 'PAS', 'CD']
		peppol_participant_id: DF.Data
		status: DF.Literal['Active', 'Revoked']
		sync_mode: DF.Literal['Live', 'Batches']
		token_expires_at: DF.Datetime | None
		trn: DF.Data
		webhook_secret: DF.Password | None
		webhook_subscription_id: DF.Data | None
	# end: auto-generated types

	def validate(self):
		self.trn = (self.trn or '').strip()
		if not (self.trn.isdigit() and len(self.trn) == 15):
			fthrow(_('TRN must be exactly 15 digits'))
		if self.peppol_participant_id and ':' not in self.peppol_participant_id:
			fthrow(_('Peppol Participant ID must be in the form scheme:identifier, e.g. 0235:100123456700003'))
		if self.status == 'Active':
			other = frappe.db.exists(
				SETTINGS, {'company': self.company, 'status': 'Active', 'name': ['!=', self.name or '']}
			)
			if other:
				fthrow(
					_('An Active UAE E-Invoicing Settings record already exists for {0}: {1}').format(
						self.company, other
					)
				)

	def on_trash(self):
		fthrow(_('UAE E-Invoicing Settings cannot be deleted. Set Status to Revoked instead.'))

	@staticmethod
	def for_company(company: str) -> UAEEInvoicingSettings | None:
		name = frappe.db.get_value(SETTINGS, {'company': company, 'status': 'Active', 'enabled': 1}, 'name')
		return frappe.get_doc(SETTINGS, name) if name else None

	@staticmethod
	def for_invoice(sales_invoice: str) -> UAEEInvoicingSettings | None:
		company = frappe.db.get_value('Sales Invoice', sales_invoice, 'company')
		return UAEEInvoicingSettings.for_company(company) if company else None
