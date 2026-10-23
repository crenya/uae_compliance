# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Transactions the Electronic Invoicing System excludes for a period.

Ministerial Decision No. 197 of 2026 (amending MD 243/2025): business transactions between
members of the same Tax Group are Excluded Transactions for twenty-four months commencing
1 January 2027. A Tax Group is registered as a single Taxable Person (FDL 8/2017 Art. 1, 14),
so a party carrying our own TRN is a member, as is any party flagged as one."""

from __future__ import annotations

from datetime import date

import frappe
from frappe.utils import cint, getdate

TAX_GROUP_EXCLUDED_FROM = date(2027, 1, 1)
TAX_GROUP_EXCLUDED_UNTIL = date(2028, 12, 31)
EXCLUDED_STATUS = 'Excluded (Tax Group)'


def tax_group_excluded(doc, settings) -> bool:
	"""A Sales Invoice to, or a self-billed Purchase Invoice from, a member of our Tax Group,
	dated inside the exclusion window."""
	posting_date = doc.get('posting_date')
	if not posting_date or not (TAX_GROUP_EXCLUDED_FROM <= getdate(posting_date) <= TAX_GROUP_EXCLUDED_UNTIL):
		return False
	party_type = 'Supplier' if doc.get('doctype') == 'Purchase Invoice' else 'Customer'
	party = doc.get(party_type.lower())
	if not party:
		return False
	member, trn = frappe.db.get_value(party_type, party, ['uae_tax_group_member', 'tax_id']) or (0, '')
	our_trn = (settings.get('trn') or '').strip()
	party_trn = (doc.get('tax_id') or trn or '').strip()
	return bool(cint(member)) or bool(our_trn and party_trn == our_trn)
