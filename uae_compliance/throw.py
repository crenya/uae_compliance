# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from typing import NoReturn

import frappe


def fthrow(msg: str, title: str | None = None, exc: type[Exception] = frappe.ValidationError) -> NoReturn:
	"""frappe.throw wrapper typed as NoReturn so call sites don't need dead returns."""
	frappe.throw(msg, exc=exc, title=title)
	raise AssertionError('unreachable')
