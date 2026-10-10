# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

"""Tell the accounts team when an e-invoice needs a person: the ASP rejected it or
it failed to build or send. The alert is a desk notification, emailed as each
user's notification settings allow."""

from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

SETTINGS = 'UAE E-Invoicing Settings'
DEFAULT_ALERT_ROLE = 'Accounts Manager'
ALERT_STATUSES = ('Failed', 'Rejected')


def recipients(company: str) -> list[str]:
	"""Email addresses of the enabled desk users holding the company's alert role."""
	role = frappe.db.get_value(SETTINGS, {'company': company, 'status': 'Active'}, 'alert_role') or DEFAULT_ALERT_ROLE
	users = frappe.get_all('Has Role', {'role': role, 'parenttype': 'User'}, pluck='parent')
	return frappe.get_all(
		'User', {'name': ['in', users or ['']], 'enabled': 1, 'user_type': 'System User'}, pluck='email'
	)


def alert(company: str, doctype: str, name: str, subject: str, content: str) -> None:
	"""Notify the company's alert role about a document that needs a person."""
	users = recipients(company)
	if not users:
		return
	enqueue_create_notification(
		users,
		{
			'type': 'Alert',
			'document_type': doctype,
			'document_name': name,
			'subject': subject,
			'email_content': content,
			'from_user': 'Administrator',
		},
	)


def alert_record(siaf, status: str) -> None:
	alert(
		siaf.company,
		siaf.doctype,
		siaf.name,
		_('UAE e-invoice {0} {1}: {2}').format(siaf.sales_invoice, _(status).lower(), siaf.name),
		reason(siaf),
	)


def reason(siaf) -> str:
	"""Our own validation errors, else the ASP's validation texts, else its raw reply."""
	if siaf.get('validation_errors'):
		return siaf.validation_errors
	response = siaf.get('asp_response') or ''
	try:
		body = json.loads(response)
	except ValueError:
		return response[:1000]
	results = (body.get('from_c2') or {}).get('validationResults') if isinstance(body, dict) else None
	texts = [r.get('text') for r in results or [] if isinstance(r, dict) and r.get('text')]
	return '\n'.join(texts) or response[:1000]
