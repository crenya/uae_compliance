# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Scheduler jobs (hooks.scheduler_events["hourly_long"]) and the desk "sync now" entry point."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.query_builder import Order

from uae_compliance import logger
from uae_compliance.einvoice.asp_client import POLLABLE, SUBMITTABLE, poll_siaf_status, submit_siaf
from uae_compliance.einvoice.incoming import fetch_for_settings
from uae_compliance.throw import fthrow

SIAF = 'UAE Sales Invoice Additional Fields'
SETTINGS = 'UAE E-Invoicing Settings'
JOB_ID = 'uae_compliance.sync_e_invoices'


def _pending(statuses, after_creation=None, limit=100, docstatus=0):
	"""Latest SIAFs in `statuses` (draft for submission; submitted for polling), paged by a creation-datetime cursor.

	A cursor (not OFFSET) is used because each submit changes a row's status and
	would shift numeric offsets, skipping records."""
	siaf = frappe.qb.DocType(SIAF)
	query = (
		frappe.qb.from_(siaf)
		.select(siaf.name, siaf.creation)
		.where((siaf.docstatus == docstatus) & (siaf.is_latest == 1) & siaf.integration_status.isin(list(statuses)))
		.orderby(siaf.creation, order=Order.asc)
		.orderby(siaf.name, order=Order.asc)
		.limit(limit)
	)
	if after_creation:
		query = query.where(siaf.creation > after_creation)
	return query.run(as_dict=True)


def sync_e_invoices(batch_size: int = 100) -> dict:
	"""Submit every Ready For Batch / Resend record. Commits per record so one
	failure (rolled back and logged) cannot undo the others."""
	attempted = submitted = 0
	cursor = None
	while True:
		rows = _pending(SUBMITTABLE, cursor, batch_size)
		if not rows:
			break
		for row in rows:
			attempted += 1
			try:
				if submit_siaf(row.name):
					submitted += 1
				frappe.db.commit()
			except Exception:
				frappe.db.rollback()
				logger.error(f'sync_e_invoices: {row.name} raised', exc_info=True)
		cursor = rows[-1].creation
	logger.info(f'sync_e_invoices: attempted {attempted}, submitted {submitted}')
	return {'attempted': attempted, 'submitted': submitted}


def sync_submitted_statuses(batch_size: int = 100) -> dict:
	"""Poll the ASP for documents still marked Submitted (covers providers without callbacks)."""
	checked = updated = 0
	cursor = None
	while True:
		rows = _pending(POLLABLE, cursor, batch_size, docstatus=1)  # Submitted records are docstatus 1
		if not rows:
			break
		for row in rows:
			checked += 1
			try:
				if poll_siaf_status(row.name):
					updated += 1
				frappe.db.commit()
			except Exception:
				frappe.db.rollback()
				logger.error(f'sync_submitted_statuses: {row.name} raised', exc_info=True)
		cursor = rows[-1].creation
	logger.info(f'sync_submitted_statuses: checked {checked}, updated {updated}')
	return {'checked': checked, 'updated': updated}


def fetch_incoming_documents() -> None:
	"""Fetch supplier e-invoices for every company that has it enabled."""
	for name in frappe.get_all(SETTINGS, {'enabled': 1, 'status': 'Active', 'incoming_enabled': 1}, pluck='name'):
		try:
			fetch_for_settings(frappe.get_doc(SETTINGS, name))
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			logger.error(f'fetch_incoming_documents: {name} raised', exc_info=True)


@frappe.whitelist()
def add_batch_to_background_queue() -> None:
	"""Desk "E-Invoicing Sync" page: run the batch now on the long queue (deduplicated)."""
	if not frappe.has_permission(SIAF, 'write'):
		fthrow(_('Not permitted to run the UAE e-invoicing sync'), exc=frappe.PermissionError)
	frappe.enqueue(
		'uae_compliance.einvoice.background_jobs.sync_e_invoices',
		queue='long',
		timeout=3480,
		job_id=JOB_ID,
		deduplicate=True,
	)
