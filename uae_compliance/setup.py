# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

import frappe

from uae_compliance import logger

REQUIRED_DOCTYPES = ('UAE E-Invoicing Settings', 'UAE Sales Invoice Additional Fields')


def after_install():
	_check()


def after_migrate():
	_check()


def _check():
	for dt in REQUIRED_DOCTYPES:
		if not frappe.db.exists('DocType', dt):
			logger.error(f'uae_compliance: DocType {dt} missing after install/migrate')
