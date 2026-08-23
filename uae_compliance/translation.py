# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from string import Template

from frappe import _


def ft(template: str, **kwargs) -> str:
	"""Translate then substitute $placeholders: ft('Invoice $name missing TRN', name=x)."""
	return Template(_(template)).safe_substitute(**kwargs)
