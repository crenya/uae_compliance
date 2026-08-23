# UAE E‑Invoicing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `uae_compliance` submit ERPNext Sales Invoices/Credit Notes as PINT AE documents to the FTA via an ASP (Flick Network or Generic REST), tracking status end-to-end, in the ksa_compliance standard design.

**Architecture:** Oman-style ASP adapter stack (SIAF + per-company Settings + Integration/Webhook Logs; `asp_client` never raises; `providers/` adapters) restyled to ksa_compliance conventions (custom/*.json fields, `is_latest`, `Ready For Batch`, hourly_long batch with per-doc commit, workspace/cards/charts/reports/sync page). A pure-Python `output_model` (Decimal, validated) feeds both the lxml PINT AE XML builder and the Flick JSON payload.

**Tech Stack:** Frappe/ERPNext v15, Python 3.14, lxml 6, requests, `responses` (tests), FrappeTestCase, ruff.

**Spec:** `docs/superpowers/specs/2026-08-23-uae-einvoicing-design.md`

## Global Constraints
- Bench: `/Users/sammishthundiyil/frappe-bench-15-qcs`; app path `apps/uae_compliance`; module name `UAE Compliance` (folder `uae_compliance/uae_compliance`).
- Dev/test site: `uae-dev.local` (create in Task 0). NEVER install or test on `avintek.local` (real data).
- Run tests with: `cd /Users/sammishthundiyil/frappe-bench-15-qcs && bench --site uae-dev.local run-tests --app uae_compliance --module <module>` (set `allow_tests: true` in site_config).
- Identifiers: `CustomizationID = urn:peppol:pint:billing-1@ae-1`, `ProfileID = urn:peppol:bis:billing`, endpoint scheme `0235`, tax scheme `VAT`, currency precision 2 (`Decimal.quantize('0.01', ROUND_HALF_UP)`), exchange rate 6 dp.
- VAT categories: `S`(5) `Z`(0) `E`(0) `O`(0) `AE`(0, tax amount forced 0). Doc types 380/381/480/81.
- Status vocabulary (SIAF.integration_status): `Ready For Batch | Submitted | Accepted | Accepted with warnings | Rejected | Resend | Failed`.
- Custom field prefix `uae_`; no Frappe fixtures; secrets are `Password` fields; log payloads redacted and truncated to 10 000 chars.
- Code style: ruff, line length 120, single quotes, tabs (Frappe default), file header `# Copyright (c) 2026, sammish and contributors` / `# For license information, please see license.txt`. Type hints on public functions. `export_python_type_annotations = True`.
- Every task ends with tests green and a commit on branch `develop`.

---

### Task 0: Dev site + app scaffold

**Files:**
- Modify: `uae_compliance/hooks.py`, `uae_compliance/__init__.py`, `pyproject.toml`
- Create: `uae_compliance/throw.py`, `uae_compliance/translation.py`, `uae_compliance/setup.py`, `uae_compliance/einvoice/__init__.py`, `uae_compliance/einvoice/providers/__init__.py` (empty for now), `uae_compliance/tests/__init__.py`, `uae_compliance/uae_compliance/custom/.gitkeep`

**Interfaces:**
- Produces: `uae_compliance.logger` (frappe logger named `uae_einvoice`), `uae_compliance.throw.fthrow(msg, title=None) -> NoReturn`, `uae_compliance.translation.ft(template: str, **kw) -> str`, `uae_compliance.setup.after_install()`, `after_migrate()`.

- [ ] **Step 1: Create the dev site**

```bash
cd /Users/sammishthundiyil/frappe-bench-15-qcs
MARIADB_ROOT_PW=frappe bench new-site uae-dev.local --mariadb-root-password frappe --admin-password admin --install-app erpnext --set-default 2>&1 | tail -5
bench --site uae-dev.local set-config allow_tests true
bench --site uae-dev.local list-apps
```
Expected: `frappe`, `erpnext` listed. (Do NOT install uae_compliance yet — DocTypes come in Task 1.)

- [ ] **Step 2: Write app-level modules**

`uae_compliance/__init__.py`:
```python
from frappe.utils.logger import get_logger

__version__ = '0.1.0'
logger = get_logger('uae_einvoice', max_size=1_000_000)
```
`uae_compliance/throw.py`:
```python
from typing import NoReturn
import frappe

def fthrow(msg: str, title: str | None = None) -> NoReturn:
	"""frappe.throw wrapper typed as NoReturn so call sites don't need dead returns."""
	frappe.throw(msg, title=title)
	raise AssertionError('unreachable')
```
`uae_compliance/translation.py`:
```python
from string import Template
from frappe import _

def ft(template: str, **kwargs) -> str:
	"""Translate then substitute $placeholders: ft('Invoice $name missing TRN', name=x)."""
	return Template(_(template)).safe_substitute(**kwargs)
```
`uae_compliance/setup.py`:
```python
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
```
`hooks.py` — replace the scaffold header and uncomment/add exactly:
```python
app_name = 'uae_compliance'
app_title = 'UAE Compliance'
app_publisher = 'sammish'
app_description = 'UAE FTA e-invoicing (PINT AE via Accredited Service Provider)'
app_email = 'sammish.thundiyil@gmail.com'
app_license = 'mit'
required_apps = ['erpnext']
export_python_type_annotations = True

doctype_js = {'Sales Invoice': 'public/js/sales_invoice.js'}

doc_events = {
	'Sales Invoice': {
		'validate': 'uae_compliance.einvoice.sales_invoice.validate',
		'on_submit': 'uae_compliance.einvoice.sales_invoice.on_submit',
		'before_cancel': 'uae_compliance.einvoice.sales_invoice.before_cancel',
	}
}

scheduler_events = {
	'hourly_long': [
		'uae_compliance.einvoice.background_jobs.sync_e_invoices',
		'uae_compliance.einvoice.background_jobs.sync_submitted_statuses',
	]
}

after_install = 'uae_compliance.setup.after_install'
after_migrate = 'uae_compliance.setup.after_migrate'
```
Keep the remaining commented boilerplate below. `pyproject.toml`: add `dependencies = ["lxml", "requests"]` under `[project]` and under `[tool.ruff]` set `line-length = 120`, `[tool.ruff.format] quote-style = "single"`, `indent-style = "tab"`.

- [ ] **Step 3: Smoke check imports**

```bash
cd /Users/sammishthundiyil/frappe-bench-15-qcs && env/bin/python -c "import uae_compliance, uae_compliance.hooks as h; print(h.doc_events['Sales Invoice']['on_submit'])"
```
Expected: `uae_compliance.einvoice.sales_invoice.on_submit`

- [ ] **Step 4: Commit**
```bash
git add -A && git commit -m "feat: app scaffold, hooks, logger, throw/translation helpers"
```

---

### Task 1: DocTypes (ksa standard model)

**Files:**
- Create under `uae_compliance/uae_compliance/doctype/`: `uae_additional_seller_ids/`, `uae_additional_buyer_ids/`, `uae_e_invoicing_settings/`, `uae_sales_invoice_additional_fields/`, `uae_integration_log/`, `uae_webhook_log/` — each with `__init__.py`, `<name>.json`, `<name>.py`, `test_<name>.py`; Settings and SIAF also `<name>.js`, SIAF also `<name>_list.js`.
- Template to copy field-layout conventions from: `/Users/sammishthundiyil/frappe-bench-15-qcs/apps/ksa_compliance/ksa_compliance/ksa_compliance/doctype/sales_invoice_additional_fields/sales_invoice_additional_fields.json` and `zatca_business_settings.json` (tabs, read_only, in_list_view, search_index, permissions).

**Interfaces:**
- Produces DocType names: `UAE Additional Seller IDs`, `UAE Additional Buyer IDs` (istable), `UAE E-Invoicing Settings`, `UAE Sales Invoice Additional Fields`, `UAE Integration Log`, `UAE Webhook Log`.
- Produces: `UAEEInvoicingSettings.for_company(company: str) -> UAEEInvoicingSettings | None` (Active+enabled), `for_invoice(sales_invoice: str)`, `UAESalesInvoiceAdditionalFields.create_for_invoice(si_name: str) -> doc` (unsaved), `get_latest_siaf(sales_invoice: str) -> doc | None`.

- [ ] **Step 1: Generate the JSON files via Frappe (so they are standard-exported)**

Create each DocType with `bench --site uae-dev.local execute` is not possible before the app is installed, so write the JSON by hand mirroring the KSA layout. Field lists (fieldname:fieldtype:options[:flags]):

*UAE Additional Seller IDs / Buyer IDs* (`istable:1`, `editable_grid:1`): `scheme_code:Data:reqd,in_list_view` (description "TL / EID / PAS / CD / FZ"), `id_value:Data:reqd,in_list_view`.

*UAE E-Invoicing Settings* (`autoname: format:{company}-{##}`, `naming_rule: Expression`, `title_field: company`, `track_changes:1`):
Tab `seller_tab` "Seller": `company:Link:Company:reqd,in_list_view,in_standard_filter`, `enabled:Check:default 1`, `status:Select:Active\nRevoked:default Active,read_only,in_list_view`, `column_break_1`, `trn:Data:reqd` (label "Tax Registration Number (TRN)"), `legal_registration_type:Select:\nTL\nEID\nPAS\nCD`, `legal_registration_number:Data`, `section_break_ids`, `additional_seller_ids:Table:UAE Additional Seller IDs`.
Tab `integration_tab` "Integration": `asp_provider:Select:Flick Network\nGeneric:reqd,default Flick Network,in_list_view`, `environment:Select:Sandbox\nProduction:reqd,default Sandbox`, `sync_mode:Select:Live\nBatches:default Batches`, `peppol_participant_id:Data:reqd` (description "e.g. 0235:100123456700003"), `column_break_2`, `asp_base_url:Data`, `auth_method:Select:OAuth Client Credentials\nAPI Key:default OAuth Client Credentials`, `client_id:Data`, `client_secret:Password`, `api_key:Password`, `section_break_token`, `access_token:Password:read_only`, `token_expires_at:Datetime:read_only`, `verify_credentials:Button`.
Tab `webhook_tab` "Webhook": `webhook_subscription_id:Data:read_only`, `webhook_secret:Password:read_only`, `register_webhook:Button`.
Permissions: System Manager rwcd (no delete — `on_trash` throws anyway), Accounts Manager rw.

*UAE Sales Invoice Additional Fields* (`is_submittable:1`, `autoname: format:{sales_invoice}-AdditionalFields-{##}`, `naming_rule: Expression`, `title_field: sales_invoice`, `track_changes:1`, `sort_field: modified`):
Tab `details_tab` "Details": `sales_invoice:Link:Sales Invoice:reqd,read_only,in_list_view,in_standard_filter,search_index`, `company:Link:Company:read_only,fetch_from sales_invoice.company,in_standard_filter`, `customer:Link:Customer:read_only,fetch_from sales_invoice.customer,in_list_view`, `column_break_a`, `integration_status:Select:Ready For Batch\nSubmitted\nAccepted\nAccepted with warnings\nRejected\nResend\nFailed:read_only,no_copy,in_list_view,in_standard_filter`, `is_latest:Check:read_only,no_copy,in_standard_filter`, `last_attempt:Datetime:read_only,no_copy`, `submitted_on:Datetime:read_only,no_copy`, `section_break_ids`, `uuid:Data:read_only,no_copy,search_index,unique`, `document_id:Data:read_only,no_copy,search_index`, `column_break_b`, `exchange_status:Data:read_only,no_copy`, `reporting_status:Data:read_only,no_copy`, `invoice_type_code:Data:read_only`, `profile_execution_id:Data:read_only`.
Tab `buyer_tab` "Buyer": `buyer_name:Data:read_only`, `buyer_trn:Data:read_only`, `buyer_peppol_id:Data:read_only`, `column_break_c`, `buyer_emirate:Data:read_only`, `buyer_country_code:Data:read_only`, `section_break_buyer_ids`, `additional_buyer_ids:Table:UAE Additional Buyer IDs:read_only`.
Tab `xml_tab` "XML": `invoice_xml:Code:XML:read_only`, `download_xml:Button`, `asp_payload:Code:JSON:read_only`, `asp_response:Code:JSON:read_only`.
Tab `validation_tab` "Validation": `validation_errors:Small Text:read_only`, `allow_submit:Check:hidden,read_only,no_copy`, `amended_from:Link:UAE Sales Invoice Additional Fields:read_only,no_copy`.
Permissions: System Manager rw + submit/cancel/amend, Accounts Manager rw submit, Accounts User read.

*UAE Integration Log* (`autoname: format:UINT-{#####}`, `sort_order DESC`): `request_type:Select:Authenticate\nVerify\nSubmit Invoice\nStatus Check\nFetch Document\nRegister Webhook\nOther:in_list_view,in_standard_filter`, `provider:Data:in_list_view`, `endpoint:Data`, `http_method:Data`, `status_code:Data:in_list_view,in_standard_filter`, `duration_ms:Int`, `column_break`, `reference_doctype:Link:DocType`, `reference_name:Dynamic Link:reference_doctype:in_list_view,search_index`, `section_break`, `request_payload:Code:JSON`, `response_payload:Code:JSON`, `error:Small Text`. Perms: System Manager rwd, Accounts Manager r.

*UAE Webhook Log* (`autoname: format:UWH-{#####}`): `event_type:Data:in_list_view`, `document_id:Data:in_list_view,search_index`, `siaf:Link:UAE Sales Invoice Additional Fields`, `column_break`, `status:Data`, `exchange_status:Data`, `reporting_status:Data`, `verified:Check:in_list_view`, `processed:Check:in_list_view,in_standard_filter`, `section_break`, `payload:Code:JSON`. Perms as Integration Log.

Every JSON: `"engine": "InnoDB"`, `"module": "UAE Compliance"`, `"doctype": "DocType"`, `"creation"`/`"modified"` = `2026-08-23 00:00:00.000000`, `"owner": "Administrator"`, `"field_order"` listing every fieldname in order.

- [ ] **Step 2: Controllers**

`uae_e_invoicing_settings.py`:
```python
from __future__ import annotations
import frappe
from frappe import _
from frappe.model.document import Document
from uae_compliance.throw import fthrow

SETTINGS = 'UAE E-Invoicing Settings'

class UAEEInvoicingSettings(Document):
	# begin: auto-generated types (run `bench --site uae-dev.local export-python-type-annotations` after install; paste block here)
	# end: auto-generated types

	def validate(self):
		self.trn = (self.trn or '').strip()
		if not (self.trn.isdigit() and len(self.trn) == 15):
			fthrow(_('TRN must be exactly 15 digits'))
		if self.peppol_participant_id and ':' not in self.peppol_participant_id:
			fthrow(_('Peppol Participant ID must be in the form scheme:identifier, e.g. 0235:100123456700003'))
		if self.status == 'Active':
			other = frappe.db.exists(SETTINGS, {'company': self.company, 'status': 'Active', 'name': ['!=', self.name]})
			if other:
				fthrow(_('An Active UAE E-Invoicing Settings record already exists for {0}: {1}').format(self.company, other))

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
```
`uae_sales_invoice_additional_fields.py`:
```python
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
		frappe.db.set_value(SIAF, {'sales_invoice': self.sales_invoice, 'is_latest': 1}, 'is_latest', 0, update_modified=False)

	def before_submit(self):
		if not self.allow_submit:
			fthrow(_('This record is submitted automatically once the ASP accepts the document.'))

	def before_cancel(self):
		fthrow(_('Cancel the Sales Invoice instead; e-invoice records are immutable.'))


def get_latest_siaf(sales_invoice: str) -> UAESalesInvoiceAdditionalFields | None:
	name = frappe.db.get_value(SIAF, {'sales_invoice': sales_invoice, 'is_latest': 1, 'docstatus': ['<', 2]}, 'name')
	return frappe.get_doc(SIAF, name) if name else None
```
Other four controllers: plain `class X(Document): pass` with the type-annotation markers.

- [ ] **Step 3: Tests** — `test_uae_e_invoicing_settings.py`:
```python
import frappe
from frappe.tests.utils import FrappeTestCase
from uae_compliance.tests.fixtures import make_test_masters, COMPANY

class TestUAEEInvoicingSettings(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass(); make_test_masters()

	def test_trn_must_be_15_digits(self):
		doc = frappe.get_doc({'doctype': 'UAE E-Invoicing Settings', 'company': COMPANY, 'trn': '123',
			'peppol_participant_id': '0235:1', 'asp_provider': 'Generic', 'environment': 'Sandbox', 'status': 'Revoked'})
		self.assertRaises(frappe.ValidationError, doc.insert)

	def test_only_one_active_per_company(self):
		doc = frappe.get_doc({'doctype': 'UAE E-Invoicing Settings', 'company': COMPANY, 'trn': '100000000000003',
			'peppol_participant_id': '0235:100000000000003', 'asp_provider': 'Generic', 'environment': 'Sandbox'})
		self.assertRaises(frappe.ValidationError, doc.insert)  # fixtures already created an Active one

	def test_cannot_delete(self):
		settings = frappe.get_doc('UAE E-Invoicing Settings', {'company': COMPANY})
		self.assertRaises(frappe.ValidationError, settings.delete)
```
`test_uae_sales_invoice_additional_fields.py`:
```python
import frappe
from frappe.tests.utils import FrappeTestCase
from uae_compliance.tests.fixtures import make_test_masters, make_sales_invoice
from uae_compliance.uae_compliance.doctype.uae_sales_invoice_additional_fields.uae_sales_invoice_additional_fields import (
	UAESalesInvoiceAdditionalFields, get_latest_siaf)

class TestUAESalesInvoiceAdditionalFields(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass(); make_test_masters()

	def test_is_latest_demotes_previous(self):
		si = make_sales_invoice()
		first = get_latest_siaf(si.name)
		second = UAESalesInvoiceAdditionalFields.create_for_invoice(si.name); second.insert()
		first.reload()
		self.assertEqual((first.is_latest, second.is_latest, second.integration_status), (0, 1, 'Ready For Batch'))
		self.assertTrue(second.uuid)

	def test_manual_submit_blocked(self):
		si = make_sales_invoice()
		siaf = get_latest_siaf(si.name)
		self.assertRaises(frappe.ValidationError, siaf.submit)
```
Also create `uae_compliance/tests/fixtures.py` now (used by every later task):
```python
from unittest.mock import patch
import frappe

COMPANY = '_Test UAE Co'; ABBR = '_TUC'; CUSTOMER = '_Test UAE Customer'; ITEM = '_Test UAE Service'
SELLER_TRN = '100000000000003'; BUYER_TRN = '100000000000011'

def ensure(doctype, name, doc):
	if not frappe.db.exists(doctype, name):
		frappe.get_doc(doc).insert(ignore_permissions=True)

def make_test_masters():
	ensure('Fiscal Year', '2026', {'doctype': 'Fiscal Year', 'year': '2026', 'year_start_date': '2026-01-01', 'year_end_date': '2026-12-31'})
	ensure('Customer Group', '_Test Customer Group', {'doctype': 'Customer Group', 'customer_group_name': '_Test Customer Group', 'parent_customer_group': 'All Customer Groups'})
	ensure('Territory', '_Test Territory', {'doctype': 'Territory', 'territory_name': '_Test Territory', 'parent_territory': 'All Territories'})
	ensure('Item Group', '_Test Item Group', {'doctype': 'Item Group', 'item_group_name': '_Test Item Group', 'parent_item_group': 'All Item Groups'})
	ensure('UOM', 'Nos', {'doctype': 'UOM', 'uom_name': 'Nos'})
	ensure('Company', COMPANY, {'doctype': 'Company', 'company_name': COMPANY, 'abbr': ABBR, 'default_currency': 'AED', 'country': 'United Arab Emirates', 'tax_id': SELLER_TRN})
	with patch('erpnext.selling.doctype.customer.customer.get_loyalty_programs', return_value=[]):
		ensure('Customer', CUSTOMER, {'doctype': 'Customer', 'customer_name': CUSTOMER, 'customer_group': '_Test Customer Group',
			'territory': '_Test Territory', 'tax_id': BUYER_TRN, 'uae_peppol_id': f'0235:{BUYER_TRN}',
			'uae_legal_registration_type': 'TL', 'uae_legal_registration_number': 'CN-1234567'})
	if not frappe.db.exists('Address', f'{CUSTOMER}-Billing'):
		frappe.get_doc({'doctype': 'Address', 'address_title': CUSTOMER, 'address_type': 'Billing', 'address_line1': 'Sheikh Zayed Road',
			'city': 'Dubai', 'country': 'United Arab Emirates', 'uae_emirate': 'DXB',
			'links': [{'link_doctype': 'Customer', 'link_name': CUSTOMER}]}).insert(ignore_permissions=True)
	ensure('Item', ITEM, {'doctype': 'Item', 'item_code': ITEM, 'item_name': ITEM, 'item_group': '_Test Item Group', 'stock_uom': 'Nos',
		'is_stock_item': 0, 'uae_item_type_code': 'S', 'uae_sac_code': '998313'})
	ensure('Account', f'VAT 5% - {ABBR}', {'doctype': 'Account', 'account_name': 'VAT 5%', 'parent_account': f'Duties and Taxes - {ABBR}',
		'company': COMPANY, 'account_type': 'Tax'})
	if not frappe.db.exists('UAE E-Invoicing Settings', {'company': COMPANY}):
		frappe.get_doc({'doctype': 'UAE E-Invoicing Settings', 'company': COMPANY, 'enabled': 1, 'trn': SELLER_TRN,
			'legal_registration_type': 'TL', 'legal_registration_number': 'CN-7654321', 'peppol_participant_id': f'0235:{SELLER_TRN}',
			'environment': 'Sandbox', 'sync_mode': 'Batches', 'asp_provider': 'Flick Network',
			'asp_base_url': 'https://flick.test', 'client_id': 'cid', 'client_secret': 'csecret'}).insert(ignore_permissions=True)

def make_sales_invoice(submit=True, **overrides):
	doc = {'doctype': 'Sales Invoice', 'company': COMPANY, 'customer': CUSTOMER, 'currency': 'AED', 'posting_date': '2026-08-20',
		'set_posting_time': 1, 'customer_address': f'{CUSTOMER}-Billing', 'uae_vat_category': 'Standard (S)',
		'items': [{'item_code': ITEM, 'qty': 2, 'rate': 100, 'income_account': f'Sales - {ABBR}', 'cost_center': f'Main - {ABBR}'}],
		'taxes': [{'charge_type': 'On Net Total', 'account_head': f'VAT 5% - {ABBR}', 'description': 'VAT 5%', 'rate': 5}]}
	doc.update(overrides)
	si = frappe.get_doc(doc); si.insert(ignore_permissions=True)
	if submit: si.submit()
	return si
```
(`make_sales_invoice` only works after Task 2 custom fields + Task 8 handlers; Task 1 tests that use it run green at the end of Task 8 — run `test_uae_e_invoicing_settings` now, rerun SIAF tests in Task 8.)

- [ ] **Step 4: Install app on dev site, export type annotations, run settings tests**
```bash
cd /Users/sammishthundiyil/frappe-bench-15-qcs && bench --site uae-dev.local install-app uae_compliance && bench --site uae-dev.local export-python-type-annotations uae_compliance 2>/dev/null || true
bench --site uae-dev.local run-tests --app uae_compliance --module uae_compliance.uae_compliance.doctype.uae_e_invoicing_settings.test_uae_e_invoicing_settings
```
Expected: 3 tests OK. Verify in DB: `bench --site uae-dev.local mariadb -e "show tables like 'tabUAE%'"` lists 6 tables.

- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: UAE e-invoicing doctypes (settings, SIAF, logs, id tables)"`

---

### Task 2: Custom fields (custom/*.json)

**Files:** Create `uae_compliance/uae_compliance/custom/{sales_invoice,sales_invoice_item,item,item_tax_template,customer,supplier,address,mode_of_payment}.json`.

**Interfaces:** Produces fieldnames listed in spec §5 (all `uae_*`).

- [ ] **Step 1: Create fields on dev site then export** — fastest standard path: create them with a one-off script, then `bench --site uae-dev.local export-customizations` equivalent:
```python
# run with: bench --site uae-dev.local execute uae_compliance.setup.dev_make_custom_fields   (temporary function, delete after export)
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
VAT = '\nStandard (S)\nZero Rated (Z)\nExempt (E)\nOut of Scope (O)\nReverse Charge (AE)'
FLAGS = ['free_trade_zone', 'deemed_supply', 'profit_margin', 'summary', 'continuous_supply', 'disclosed_agent', 'ecommerce', 'export']
def dev_make_custom_fields():
	si = [
		dict(fieldname='uae_einvoicing_section', fieldtype='Section Break', label='UAE E-Invoicing', insert_after='taxes_and_charges', collapsible=1),
		dict(fieldname='uae_vat_category', fieldtype='Select', label='VAT Category', options=VAT, insert_after='uae_einvoicing_section'),
		dict(fieldname='uae_vat_exemption_reason_code', fieldtype='Data', label='VAT Exemption Reason Code', insert_after='uae_vat_category', depends_on='eval:doc.uae_vat_category=="Exempt (E)"'),
		dict(fieldname='uae_rcm_nature_code', fieldtype='Data', label='Reverse Charge Nature Code', insert_after='uae_vat_exemption_reason_code', depends_on='eval:doc.uae_vat_category=="Reverse Charge (AE)"'),
		dict(fieldname='uae_tax_point_date', fieldtype='Date', label='Tax Point Date', insert_after='uae_rcm_nature_code'),
		dict(fieldname='uae_credit_note_reason_code', fieldtype='Data', label='Credit Note Reason Code', insert_after='uae_tax_point_date', depends_on='eval:doc.is_return'),
		dict(fieldname='uae_column_break', fieldtype='Column Break', insert_after='uae_credit_note_reason_code'),
		dict(fieldname='uae_status', fieldtype='Data', label='UAE E-Invoice Status', insert_after='uae_column_break', read_only=1, no_copy=1, allow_on_submit=1, in_standard_filter=1),
		dict(fieldname='uae_document_id', fieldtype='Data', label='ASP Document ID', insert_after='uae_status', read_only=1, no_copy=1, allow_on_submit=1),
		dict(fieldname='uae_record', fieldtype='Link', label='UAE E-Invoice Record', options='UAE Sales Invoice Additional Fields', insert_after='uae_document_id', read_only=1, no_copy=1, allow_on_submit=1),
		dict(fieldname='uae_transaction_section', fieldtype='Section Break', label='Invoice Transaction Type', insert_after='uae_record', collapsible=1),
	]
	prev = 'uae_transaction_section'
	for i, f in enumerate(FLAGS):
		si.append(dict(fieldname=f'uae_transaction_{f}', fieldtype='Check', label=f.replace('_', ' ').title(), insert_after=prev))
		prev = f'uae_transaction_{f}'
		if i == 3:
			si.append(dict(fieldname='uae_transaction_column_break', fieldtype='Column Break', insert_after=prev)); prev = 'uae_transaction_column_break'
	fields = {
		'Sales Invoice': si,
		'Sales Invoice Item': [dict(fieldname='uae_vat_category', fieldtype='Select', label='VAT Category', options=VAT, insert_after='item_tax_template')],
		'Item': [dict(fieldname='uae_item_type_code', fieldtype='Select', label='UAE Item Type', options='\nG\nS\nB', insert_after='item_group'),
			dict(fieldname='uae_hs_code', fieldtype='Data', label='HS Code', insert_after='uae_item_type_code'),
			dict(fieldname='uae_sac_code', fieldtype='Data', label='SAC Code', insert_after='uae_hs_code')],
		'Item Tax Template': [dict(fieldname='uae_vat_category', fieldtype='Select', label='VAT Category', options=VAT, insert_after='taxes'),
			dict(fieldname='uae_vat_exemption_reason_code', fieldtype='Data', label='VAT Exemption Reason Code', insert_after='uae_vat_category'),
			dict(fieldname='uae_rcm_nature_code', fieldtype='Data', label='Reverse Charge Nature Code', insert_after='uae_vat_exemption_reason_code')],
		'Customer': [dict(fieldname='uae_peppol_id', fieldtype='Data', label='Peppol ID', insert_after='tax_id'),
			dict(fieldname='uae_legal_registration_type', fieldtype='Select', label='Legal Registration Type', options='\nTL\nEID\nPAS\nCD', insert_after='uae_peppol_id'),
			dict(fieldname='uae_legal_registration_number', fieldtype='Data', label='Legal Registration Number', insert_after='uae_legal_registration_type')],
		'Address': [dict(fieldname='uae_emirate', fieldtype='Select', label='Emirate', options='\nAUH\nDXB\nSHJ\nAJM\nUAQ\nRAK\nFUJ', insert_after='country')],
		'Mode of Payment': [dict(fieldname='uae_payment_means_code', fieldtype='Select', label='Payment Means Code', options='\n10\n20\n30\n42\n48\n68\n97', insert_after='type')],
	}
	fields['Supplier'] = [dict(f, insert_after=f['insert_after']) for f in fields['Customer']]
	create_custom_fields(fields, update=True)
```
Then export: `bench --site uae-dev.local execute frappe.modules.utils.export_customizations --kwargs '{"module":"UAE Compliance","doctype":"Sales Invoice","sync_on_migrate":1}'` for each of the 8 doctypes (use `export_customizations(module, doctype, sync_on_migrate=1, with_permissions=0)`). Verify files appear in `uae_compliance/uae_compliance/custom/`. Delete `dev_make_custom_fields` from setup.py. **Important:** Custom Field records must have `module = UAE Compliance` for export to pick them up — set `dt_module` by passing `'module': 'UAE Compliance'` in each dict above.

- [ ] **Step 2: Verify sync path** — `bench --site uae-dev.local migrate` then `bench --site uae-dev.local mariadb -e "select fieldname from tabCustom\`Field\` where dt='Sales Invoice' and fieldname like 'uae_%'"` → 19 rows.
- [ ] **Step 3: Commit** `git add -A && git commit -m "feat: UAE custom fields via custom/*.json"`

---

### Task 3: Output model

**Files:** Create `uae_compliance/einvoice/output_model.py`, `uae_compliance/tests/test_output_model.py`.

**Interfaces:**
- Produces:
```python
@dataclass(frozen=True) class Address: street: str; additional_street: str; city: str; postal_zone: str; emirate: str; country_code: str
@dataclass(frozen=True) class Party: name: str; trn: str; peppol_id: str; legal_registration_type: str; legal_registration_number: str; address: Address | None; additional_ids: tuple[tuple[str, str], ...]
@dataclass(frozen=True) class InvoiceLine: id: str; name: str; description: str; quantity: Decimal; uom: str; unit_price: Decimal; net_amount: Decimal; vat_category: str; vat_rate: Decimal; tax_amount: Decimal; item_type_code: str; hs_code: str; sac_code: str; exemption_reason_code: str; rcm_nature_code: str
@dataclass(frozen=True) class TaxSubtotal: category: str; rate: Decimal; taxable_amount: Decimal; tax_amount: Decimal
@dataclass(frozen=True) class UAEInvoice: id, uuid, issue_date (date), issue_time (str HH:MM:SS), due_date, tax_point_date, invoice_type_code (str), currency, exchange_rate (Decimal|None), profile_execution_id (str 8 chars), buyer_reference, billing_reference_id, billing_reference_date, credit_note_reason_code, note, payment_means_code, seller: Party, buyer: Party, lines: tuple[InvoiceLine,...], tax_subtotals: tuple[TaxSubtotal,...], line_extension_amount, tax_exclusive_amount, tax_inclusive_amount, allowance_total_amount, tax_amount, rounding_amount, payable_amount (all Decimal)
class InvoiceValidationError(Exception): errors: list[str]
def q2(value) -> Decimal  # quantize 0.01 ROUND_HALF_UP
def category_code(label: str | None) -> str   # 'Standard (S)' -> 'S'; '' -> 'S'
def build_model(si, settings) -> UAEInvoice   # si = Sales Invoice doc, settings = UAE E-Invoicing Settings doc
def validate_model(model: UAEInvoice) -> list[str]  # returns rule messages; empty = valid
```
- Rules (each a prefixed message): `IBR-SELLER-TRN` seller TRN 15 digits; `IBR-SELLER-PEPPOL` seller peppol id; `IBR-BUYER-NAME`; `IBR-BUYER-ID` buyer needs TRN or Peppol id; `IBR-EMIRATE` emirate required when country_code == 'AE' (both parties' addresses if present); `IBR-LINE-QTY` qty > 0 unless credit note; `IBR-VAT-CAT` category in S/Z/E/O/AE; `IBR-EXEMPT-REASON` E needs exemption_reason_code; `IBR-RCM-NATURE` AE needs rcm_nature_code; `IBR-CN-REASON` 381/81 needs credit_note_reason_code; `IBR-ITEM-TYPE` G needs hs_code, S needs sac_code, B needs both; `IBR-TOTALS` sum(line net) == line_extension_amount and sum(subtotal tax) == tax_amount.
- VAT resolution per line: `line.uae_vat_category` → Item Tax Template `uae_vat_category` (via `item_tax_template`) → `si.uae_vat_category` → `S`. Rate: S → rate of the first `Sales Taxes and Charges` row (default 5), others 0. AE: tax_amount forced `Decimal('0.00')` even if rate > 0.
- invoice_type_code: `si.is_return` → `'81'` if every line category is `O` else `'381'`; otherwise `'480'` if every line `O` else `'380'`.
- profile_execution_id: concat of the 8 `uae_transaction_*` checkboxes in spec order as '0'/'1'.
- exchange_rate: `q6(si.conversion_rate)` when currency != 'AED' else None.
- Amounts from SI: line net = `q2(item.amount)`, line tax = `q2(net * rate / 100)`; `line_extension_amount = sum(net)`, `allowance_total_amount = q2(abs(si.discount_amount))`, `tax_exclusive_amount = q2(si.net_total)`, `tax_amount = sum(subtotal tax)`, `tax_inclusive_amount = tax_exclusive + tax_amount`, `rounding_amount = q2(si.rounding_adjustment)`, `payable_amount = tax_inclusive + rounding_amount`.
- Buyer from Customer + (si.customer_address or customer_primary_address); country mapping via `frappe.db.get_value('Country', name, 'code').upper()`; seller from Company + settings + company primary address (`frappe.db.get_value('Company', company, 'company_name')`, address via `erpnext.setup.doctype.company.company.get_default_company_address`).

- [ ] **Step 1: Write failing tests** (`tests/test_output_model.py`) — unit tests use in-memory `frappe._dict` SI/settings, NOT DB, plus one DB test via fixtures:
```python
from decimal import Decimal
from frappe.tests.utils import FrappeTestCase
import frappe
from uae_compliance.einvoice.output_model import build_model, validate_model, q2, category_code, InvoiceValidationError
from uae_compliance.tests.fixtures import make_test_masters, make_sales_invoice, COMPANY, SELLER_TRN, BUYER_TRN

class TestOutputModel(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass(); make_test_masters()

	def settings(self):
		return frappe.get_doc('UAE E-Invoicing Settings', {'company': COMPANY})

	def test_q2_half_up(self):
		self.assertEqual(q2('2.345'), Decimal('2.35')); self.assertEqual(q2(0.125), Decimal('0.13'))

	def test_category_code(self):
		self.assertEqual(category_code('Reverse Charge (AE)'), 'AE'); self.assertEqual(category_code(None), 'S')

	def test_standard_invoice_model(self):
		si = make_sales_invoice(submit=False)
		m = build_model(si, self.settings())
		self.assertEqual(m.invoice_type_code, '380'); self.assertEqual(m.profile_execution_id, '00000000')
		self.assertEqual(m.seller.trn, SELLER_TRN); self.assertEqual(m.buyer.trn, BUYER_TRN); self.assertEqual(m.buyer.address.emirate, 'DXB')
		self.assertEqual(m.line_extension_amount, Decimal('200.00')); self.assertEqual(m.tax_amount, Decimal('10.00'))
		self.assertEqual(m.payable_amount, Decimal('210.00')); self.assertEqual(m.tax_subtotals[0].category, 'S')
		self.assertEqual(validate_model(m), [])

	def test_reverse_charge_forces_zero_tax(self):
		si = make_sales_invoice(submit=False, uae_vat_category='Reverse Charge (AE)', uae_rcm_nature_code='RC01')
		m = build_model(si, self.settings())
		self.assertEqual(m.tax_amount, Decimal('0.00')); self.assertEqual(m.lines[0].vat_category, 'AE'); self.assertEqual(validate_model(m), [])

	def test_credit_note_needs_reason(self):
		si = make_sales_invoice(submit=False, is_return=1, items=[{'item_code': '_Test UAE Service', 'qty': -1, 'rate': 100,
			'income_account': 'Sales - _TUC', 'cost_center': 'Main - _TUC'}])
		m = build_model(si, self.settings())
		self.assertEqual(m.invoice_type_code, '381')
		self.assertTrue(any(e.startswith('IBR-CN-REASON') for e in validate_model(m)))

	def test_exempt_needs_reason_and_out_of_scope_type(self):
		si = make_sales_invoice(submit=False, uae_vat_category='Exempt (E)')
		self.assertTrue(any(e.startswith('IBR-EXEMPT-REASON') for e in validate_model(build_model(si, self.settings()))))
		si = make_sales_invoice(submit=False, uae_vat_category='Out of Scope (O)')
		self.assertEqual(build_model(si, self.settings()).invoice_type_code, '480')

	def test_transaction_flags(self):
		si = make_sales_invoice(submit=False, uae_transaction_free_trade_zone=1, uae_transaction_export=1)
		self.assertEqual(build_model(si, self.settings()).profile_execution_id, '10000001')

	def test_missing_buyer_ids_flagged(self):
		si = make_sales_invoice(submit=False)
		frappe.db.set_value('Customer', si.customer, {'tax_id': '', 'uae_peppol_id': ''})
		try:
			self.assertTrue(any(e.startswith('IBR-BUYER-ID') for e in validate_model(build_model(si, self.settings()))))
		finally:
			frappe.db.set_value('Customer', si.customer, {'tax_id': BUYER_TRN, 'uae_peppol_id': f'0235:{BUYER_TRN}'})
```
Note: `make_sales_invoice(submit=False)` needs the SI `validate` hook (Task 8) to be tolerant — until Task 8 exists the hook is absent, which is fine.

- [ ] **Step 2: Run → fails with ImportError.** `bench --site uae-dev.local run-tests --app uae_compliance --module uae_compliance.tests.test_output_model`
- [ ] **Step 3: Implement `output_model.py`** per the interface above. Skeleton of the core:
```python
from __future__ import annotations
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
import frappe
from frappe.utils import cint, flt

VAT_CATEGORIES = ('S', 'Z', 'E', 'O', 'AE')
TRANSACTION_FLAGS = ('free_trade_zone', 'deemed_supply', 'profit_margin', 'summary', 'continuous_supply', 'disclosed_agent', 'ecommerce', 'export')
DEFAULT_STANDARD_RATE = Decimal('5')

def q2(value) -> Decimal: return Decimal(str(value or 0)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
def q6(value) -> Decimal: return Decimal(str(value or 0)).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)
def category_code(label): 
	label = (label or '').strip()
	return label.rsplit('(', 1)[-1].rstrip(')').strip() if label else 'S'

class InvoiceValidationError(Exception):
	def __init__(self, errors): self.errors = list(errors); super().__init__('; '.join(self.errors))

# ... dataclasses exactly as in Interfaces ...

def build_model(si, settings) -> UAEInvoice:
	standard_rate = _standard_rate(si)
	lines = tuple(_line(idx, item, si, standard_rate) for idx, item in enumerate(si.get('items') or [], start=1))
	subtotals = _subtotals(lines)
	tax_amount = q2(sum((s.tax_amount for s in subtotals), Decimal('0')))
	line_extension = q2(sum((l.net_amount for l in lines), Decimal('0')))
	tax_exclusive = q2(si.get('net_total'))
	tax_inclusive = q2(tax_exclusive + tax_amount)
	rounding = q2(si.get('rounding_adjustment'))
	all_out_of_scope = bool(lines) and all(l.vat_category == 'O' for l in lines)
	is_return = cint(si.get('is_return'))
	type_code = ('81' if all_out_of_scope else '381') if is_return else ('480' if all_out_of_scope else '380')
	ref_date = si.get('return_against') and frappe.db.get_value('Sales Invoice', si.return_against, 'posting_date')
	return UAEInvoice(id=si.name, uuid='', issue_date=si.posting_date, issue_time=str(si.get('posting_time') or '00:00:00').split('.')[0],
		due_date=si.get('due_date') or si.posting_date, tax_point_date=si.get('uae_tax_point_date') or si.posting_date,
		invoice_type_code=type_code, currency=si.currency, exchange_rate=None if si.currency == 'AED' else q6(si.get('conversion_rate')),
		profile_execution_id=''.join('1' if cint(si.get(f'uae_transaction_{f}')) else '0' for f in TRANSACTION_FLAGS),
		buyer_reference=si.get('po_no') or si.name, billing_reference_id=si.get('return_against') or '', billing_reference_date=str(ref_date or ''),
		credit_note_reason_code=si.get('uae_credit_note_reason_code') or '', note=si.get('remarks') or '',
		payment_means_code=_payment_means(si), seller=_seller(si, settings), buyer=_buyer(si), lines=lines, tax_subtotals=subtotals,
		line_extension_amount=line_extension, tax_exclusive_amount=tax_exclusive, tax_inclusive_amount=tax_inclusive,
		allowance_total_amount=q2(abs(flt(si.get('discount_amount')))), tax_amount=tax_amount, rounding_amount=rounding,
		payable_amount=q2(tax_inclusive + rounding))
```
with `_line` (category resolution + AE zero tax + item codes from Item), `_subtotals` (group by (category, rate) sorted), `_seller`, `_buyer`, `_address`, `_payment_means` (from `si.payments[0].mode_of_payment` → `uae_payment_means_code` else `'30'`), and `validate_model` implementing each rule listed above. `_standard_rate`: first `si.taxes` row with `rate > 0` else `DEFAULT_STANDARD_RATE`.
- [ ] **Step 4: Run tests → all PASS.**
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: UAE invoice output model with PINT AE validation rules"`

---

### Task 4: PINT AE XML builder

**Files:** Create `uae_compliance/einvoice/pint_ae_builder.py`, `uae_compliance/einvoice/xsd/` (copy `UBL-Invoice-2.1.xsd`, add `UBL-CreditNote-2.1.xsd` from `apps/ksa_compliance/ksa_compliance/output_models/xsd/maindoc/` + the whole `common/` folder; download CreditNote xsd from https://docs.oasis-open.org/ubl/os-UBL-2.1/xsd/maindoc/UBL-CreditNote-2.1.xsd), `uae_compliance/tests/test_pint_ae_builder.py`.

**Interfaces:**
- Produces: `build_invoice_xml(model: UAEInvoice) -> str`, constants `CUSTOMIZATION_ID`, `PROFILE_ID`, `ENDPOINT_SCHEME = '0235'`, `validate_against_xsd(xml: str) -> list[str]` (lxml XMLSchema errors).

- [ ] **Step 1: Failing tests**
```python
from decimal import Decimal
from lxml import etree
import frappe
from frappe.tests.utils import FrappeTestCase
from uae_compliance.einvoice.output_model import build_model
from uae_compliance.einvoice.pint_ae_builder import build_invoice_xml, validate_against_xsd, CUSTOMIZATION_ID
from uae_compliance.tests.fixtures import make_test_masters, make_sales_invoice, COMPANY
NS = {'cbc': 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2', 'cac': 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2'}

class TestPintAeBuilder(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass(); make_test_masters()

	def xml(self, **kw):
		si = make_sales_invoice(submit=False, **kw)
		return build_invoice_xml(build_model(si, frappe.get_doc('UAE E-Invoicing Settings', {'company': COMPANY})))

	def test_header_identifiers(self):
		root = etree.fromstring(self.xml().encode())
		self.assertEqual(root.findtext('cbc:CustomizationID', namespaces=NS), CUSTOMIZATION_ID)
		self.assertEqual(root.findtext('cbc:ProfileID', namespaces=NS), 'urn:peppol:bis:billing')
		self.assertEqual(root.findtext('cbc:ProfileExecutionID', namespaces=NS), '00000000')
		self.assertEqual(root.findtext('cbc:InvoiceTypeCode', namespaces=NS), '380')
		self.assertEqual(root.findtext('cbc:TaxCurrencyCode', namespaces=NS), 'AED')

	def test_parties(self):
		root = etree.fromstring(self.xml().encode())
		ep = root.find('cac:AccountingSupplierParty/cac:Party/cbc:EndpointID', NS)
		self.assertEqual(ep.get('schemeID'), '0235')
		self.assertEqual(root.findtext('cac:AccountingSupplierParty/cac:Party/cac:PartyTaxScheme/cbc:CompanyID', namespaces=NS), '100000000000003')
		self.assertEqual(root.findtext('cac:AccountingCustomerParty/cac:Party/cac:PostalAddress/cbc:CountrySubentity', namespaces=NS), 'DXB')
		legal = root.find('cac:AccountingCustomerParty/cac:Party/cac:PartyLegalEntity/cbc:CompanyID', NS)
		self.assertEqual(legal.get('schemeAgencyID'), 'TL')

	def test_amounts_two_decimals(self):
		root = etree.fromstring(self.xml().encode())
		self.assertEqual(root.findtext('cac:TaxTotal/cbc:TaxAmount', namespaces=NS), '10.00')
		self.assertEqual(root.findtext('cac:LegalMonetaryTotal/cbc:PayableAmount', namespaces=NS), '210.00')
		self.assertEqual(root.find('cac:LegalMonetaryTotal/cbc:PayableAmount', NS).get('currencyID'), 'AED')

	def test_reverse_charge_zero_tax(self):
		root = etree.fromstring(self.xml(uae_vat_category='Reverse Charge (AE)', uae_rcm_nature_code='RC01').encode())
		self.assertEqual(root.findtext('cac:TaxTotal/cac:TaxSubtotal/cbc:TaxAmount', namespaces=NS), '0.00')
		self.assertEqual(root.findtext('cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory/cbc:ID', namespaces=NS), 'AE')

	def test_credit_note_root_and_billing_reference(self):
		original = make_sales_invoice()
		xml = self.xml(is_return=1, return_against=original.name, uae_credit_note_reason_code='CN01',
			items=[{'item_code': '_Test UAE Service', 'qty': -1, 'rate': 100, 'income_account': 'Sales - _TUC', 'cost_center': 'Main - _TUC'}])
		root = etree.fromstring(xml.encode())
		self.assertTrue(root.tag.endswith('}CreditNote'))
		self.assertEqual(root.findtext('cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID', namespaces=NS), original.name)
		self.assertEqual(root.findtext('cbc:CreditNoteTypeCode', namespaces=NS), '381')

	def test_schema_valid(self):
		self.assertEqual(validate_against_xsd(self.xml()), [])
```
- [ ] **Step 2: Run → ImportError.**
- [ ] **Step 3: Implement** (lxml, element order per UBL 2.1 schema — order matters for XSD validity):
Invoice: CustomizationID, ProfileID, ProfileExecutionID, ID, IssueDate, IssueTime, DueDate, InvoiceTypeCode, Note?, TaxPointDate, DocumentCurrencyCode, TaxCurrencyCode, BuyerReference, BillingReference?, AccountingSupplierParty, AccountingCustomerParty, PaymentMeans, TaxExchangeRate? (SourceCurrencyCode, TargetCurrencyCode AED, CalculationRate), AllowanceCharge? (when allowance_total_amount > 0: ChargeIndicator false, AllowanceChargeReason 'Discount', Amount, TaxCategory S), TaxTotal (TaxAmount + TaxSubtotal per subtotal: TaxableAmount, TaxAmount, TaxCategory{ID, Percent, TaxExemptionReasonCode? , TaxScheme/ID VAT}), LegalMonetaryTotal (LineExtensionAmount, TaxExclusiveAmount, TaxInclusiveAmount, AllowanceTotalAmount, PayableRoundingAmount, PayableAmount), InvoiceLine* (ID, InvoicedQuantity@unitCode, LineExtensionAmount, Item{Description, Name, CommodityClassification/ItemClassificationCode@listID='HS'|'SAC'?, ClassifiedTaxCategory{ID, Percent, TaxScheme/ID}}, Price/PriceAmount).
CreditNote: same with root `{urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2}CreditNote`, `CreditNoteTypeCode`, `CreditedQuantity`, `CreditNoteLine`; quantities emitted as absolute values.
Party: EndpointID@schemeID=0235 (peppol id part after ':'), PartyIdentification/ID@schemeID per additional id, PartyName/Name, PostalAddress{StreetName, AdditionalStreetName, CityName, PostalZone, CountrySubentity=emirate, Country/IdentificationCode}, PartyTaxScheme{CompanyID=trn, TaxScheme/ID VAT}, PartyLegalEntity{RegistrationName, CompanyID@schemeAgencyID=legal_registration_type}.
`validate_against_xsd`: parse with `etree.XMLSchema(etree.parse(xsd_path))` picking Invoice or CreditNote xsd by root tag; return `[str(e) for e in schema.error_log]`.
- [ ] **Step 4: Run → PASS.** If `test_schema_valid` fails, fix element ORDER (the XSD sequence is authoritative) — do not loosen the test.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: PINT AE UBL 2.1 builder with XSD validation"`

---

### Task 5: Provider contract + Generic adapter

**Files:** Create `uae_compliance/einvoice/providers/__init__.py`, `uae_compliance/einvoice/providers/base.py`, `uae_compliance/tests/test_providers.py`.

**Interfaces:**
```python
class AdapterError(Exception): ...                       # base for provider-raised errors
class AuthError(AdapterError): response: requests.Response | None
@dataclass class SubmitResult: ok: bool; status_code: int; document_id: str | None; body: str; url: str;
    integration_status: str   # 'Submitted' | 'Rejected' | 'Resend' | 'Accepted' | 'Accepted with warnings'
@dataclass class StatusResult: integration_status: str | None; exchange_status: str; reporting_status: str; body: str; url: str; status_code: int
class BaseAdapter:
    name: str
    def __init__(self, settings): ...
    def base_url(self) -> str
    def verify(self) -> tuple[bool, str]                 # credentials check for the Settings button
    def build_payload(self, model: UAEInvoice, siaf) -> str   # exact body to send (logged)
    def submit(self, payload: str, siaf) -> SubmitResult
    def get_status(self, document_id: str) -> StatusResult | None
    def register_webhook(self, callback_url: str) -> tuple[str, str] | None   # (subscription_id, secret)
    def verify_webhook(self, raw_body: bytes, headers: dict, query: dict) -> bool
    def map_webhook(self, payload: dict) -> tuple[str | None, str | None, str, str]  # (document_id, integration_status, exchange_status, reporting_status)
PROVIDERS = {'Generic': GenericAdapter, 'Flick Network': FlickAdapter}
def get_adapter(settings) -> BaseAdapter
REQUEST_TIMEOUT = (10, 60)
def redact(text: str) -> str   # masks values of keys client_secret/api_key/access_token/Authorization/secret
```
GenericAdapter: `POST {base}/invoices`, body XML, `Authorization: Bearer {api_key}`, `Content-Type: application/xml`; `document_id` from JSON `document_id|documentId|uuid`; 2xx → Submitted; 400/422 → Rejected; 401/403 → Resend (after logging); 408/429/5xx → Resend; `get_status` → None; `verify_webhook`: `query.get('token') == settings.get_password('webhook_secret')`; `map_webhook`: keys `document_id`, `status` lowercased via `{'accepted':'Accepted','accepted_with_warnings':'Accepted with warnings','rejected':'Rejected','failed':'Failed','submitted':'Submitted'}`.

- [ ] **Step 1: Tests** (use `responses`):
```python
import responses, frappe
from frappe.tests.utils import FrappeTestCase
from uae_compliance.einvoice.providers import get_adapter, GenericAdapter, redact
from uae_compliance.tests.fixtures import make_test_masters, COMPANY

class TestProviders(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass(); make_test_masters()

	def generic(self):
		s = frappe.get_doc('UAE E-Invoicing Settings', {'company': COMPANY}); s.asp_provider = 'Generic'; s.asp_base_url = 'https://asp.test'; return get_adapter(s)

	def test_selects_by_provider(self):
		self.assertIsInstance(self.generic(), GenericAdapter)
		self.assertEqual(get_adapter(frappe.get_doc('UAE E-Invoicing Settings', {'company': COMPANY})).name, 'Flick Network')

	@responses.activate
	def test_generic_submit_maps_statuses(self):
		a = self.generic()
		responses.add(responses.POST, 'https://asp.test/invoices', json={'document_id': 'D1'}, status=200)
		r = a.submit('<Invoice/>', None); self.assertEqual((r.integration_status, r.document_id), ('Submitted', 'D1'))
		responses.replace(responses.POST, 'https://asp.test/invoices', json={'error': 'bad'}, status=422)
		self.assertEqual(a.submit('<Invoice/>', None).integration_status, 'Rejected')
		responses.replace(responses.POST, 'https://asp.test/invoices', body='down', status=503)
		self.assertEqual(a.submit('<Invoice/>', None).integration_status, 'Resend')

	def test_redact(self):
		self.assertNotIn('topsecret', redact('{"client_secret": "topsecret", "x": 1}'))
		self.assertNotIn('abc', redact('Authorization: Bearer abc'))
```
- [ ] **Step 2: Run → fail. Step 3: Implement. Step 4: Run → PASS.**
- [ ] **Step 5: Commit** `git commit -am "feat: ASP adapter contract and Generic adapter"`

---

### Task 6: Flick Network adapter

**Files:** Create `uae_compliance/einvoice/providers/flick.py`, `uae_compliance/tests/test_flick_adapter.py`. Modify `providers/__init__.py` (register).

**Interfaces:** `FlickAdapter(BaseAdapter)` with `name = 'Flick Network'`, constants `SANDBOX_BASE_URL = 'https://sb-ae-api.flick.network'`, `PRODUCTION_BASE_URL = 'https://api.flick.network'` (override via `asp_base_url`), `TOKEN_PATH='/v1/oauth/token'`, `VERIFY_PATH='/v1/auth/verify'`, `DOCUMENTS_PATH='/v1/{pid}/documents'`, `WEBHOOK_PATH='/v1/webhooks/subscriptions'`; `build_flick_payload(model: UAEInvoice) -> dict`; `STATUS_MAP`.
- Auth: if `auth_method == 'API Key'` → header `X-Flick-Auth-Key: {api_key}`; else bearer from `access_token` stored encrypted on Settings with `token_expires_at` (minus 60 s safety, from `expires_in`, default 3600), obtained by `POST /v1/oauth/token` JSON `{grant_type:'client_credentials', client_id, client_secret}` → `access_token`; on 401 re-auth once (Oman fynamics pattern: `set_encrypted_password` / `get_decrypted_password`).
- submit: `POST {base}/v1/{participant_id}/documents` JSON `{"document": payload}`; 200/201/202 → document_id from `data.id|data.document_id|id`, integration_status from `_map(data)`; 400/422 → Rejected; 401 (after refresh)/403/408/429/5xx → Resend.
- get_status: `GET …/documents/{id}` → `data.{status,exchange_status,reporting_status}`.
- `_map(data)`: reporting_status in (`reported`,`completed`) → Accepted; `reported_with_warnings`/`warning` → Accepted with warnings; reporting `rejected` → Rejected; reporting `failed` or exchange `failed` → Failed; else (`pending`,`processing`,`received`,`delivered`,`sent`, blank) → Submitted.
- Payload: reference `build_uae_invoice_json` shape — keys `document_identifier, issue_date, issue_time, due_date, document_type, note, tax_point_date, document_currency, currency_exchange_rate?, buyer_reference, document_references[{id, issue_date}], receiving_party{trade_name, legal_name, peppol_id, vat_number, street_address, additional_street_address, city_address, postal_zone, emirates_code, country_code, identifiers[{type, value}]?}, invoice_lines[{id, invoiced_quantity, uom, line_extension_amount, name, description, commodity_code, hs_code, sac_code, vat_category, vat_percentage, unit_price, base_quantity:'1', vat_exemption_reason_code?, rcm_nature_code?}], legal_monetary_total{line_extension_amount, tax_exclusive_amount, tax_inclusive_amount, allowance_total_amount, charge_total_amount:'0.00', prepaid_amount:'0.00', payable_rounding_amount, payable_amount, currency_id}, invoice_totals (same 5 keys), payment_means[{payment_means_code}], metadata{is_ftz,is_deemed,is_margin,is_summary,is_continuous,is_dab,is_ecommerce,is_export}, credit_note_reason_code?`. Money as 2-dp strings.
- register_webhook: POST subscription with `endpoint` = callback_url, `event_types` = the 7 Flick events → `(data.uuid, data.secret)`.
- verify_webhook: header `X-Flick-Signature` (hex HMAC-SHA256 of raw body with webhook_secret) compared via `hmac.compare_digest`; if header absent, fall back to `query['token'] == secret`; otherwise False.
- map_webhook: `data = payload.get('data') or {}` → `(data.get('document_id') or data.get('id'), _map(data)… , exchange_status, reporting_status)`.

- [ ] **Step 1: Tests** cover: base url by environment; `build_flick_payload` shape for standard + AE + credit note (document_references + credit_note_reason_code); auth then submit (token cached → second submit makes no token call); 401 → re-auth once; submit 422 → Rejected, 503 → Resend; `get_status` mapping for reported/pending/failed; `verify_webhook` good/bad signature + token fallback; `map_webhook`. Use `responses` for all HTTP; assert `len(responses.calls)`.
- [ ] **Step 2–4: red → implement → green.**
- [ ] **Step 5: Commit** `git commit -am "feat: Flick Network ASP adapter"`

---

### Task 7: asp_client (status machine + logging)

**Files:** Create `uae_compliance/einvoice/asp_client.py`, `uae_compliance/tests/test_asp_client.py`.

**Interfaces:**
```python
SUBMITTABLE = ('Ready For Batch', 'Resend'); POLLABLE = ('Submitted',)
def submit_siaf(siaf_name: str) -> bool          # never raises
def poll_siaf_status(siaf_name: str) -> str | None
def set_status(siaf, status: str, *, document_id=None, exchange_status=None, reporting_status=None) -> None  # also mirrors uae_status/uae_document_id/uae_record onto SI
def log_exchange(siaf_or_none, *, request_type, provider, endpoint, http_method, status_code, request_payload, response_payload, duration_ms=None, error=None, reference=None) -> str
```
Behaviour of `submit_siaf`: load SIAF; skip unless status in SUBMITTABLE; settings via `UAEEInvoicingSettings.for_invoice`; rebuild model from SI (`build_model`) and if `invoice_xml` empty regenerate via builder and store; `validate_model` errors → `validation_errors`, status `Failed`, return False; adapter.build_payload → store `asp_payload`; try submit: `AuthError` → log (Authenticate) + `Resend`; `requests.RequestException` → log error + `Resend`; any other Exception → `frappe.log_error` + `Failed`. On result: log_exchange (redacted), set `asp_response`, `last_attempt=now`, `set_status(result.integration_status, document_id=…)`; if Submitted/Accepted*: `submitted_on=now`, `allow_submit=1`, `siaf.submit()` (ignore_permissions). Return `result.ok`.
`poll_siaf_status`: Submitted + document_id only; adapter.get_status; log; if changed → set_status; return new status or None.

- [ ] **Step 1: Tests** (patch `get_adapter` to return a stub adapter object with scripted `SubmitResult`/`StatusResult`; use fixtures + make_sales_invoice requires Task 8 — so for this task create SIAF directly via `create_for_invoice(si.name)` on an unsubmitted SI inserted with `submit=False`… SIAF needs a submitted SI? No: Link only. Use `make_sales_invoice(submit=False)`.) Cases: Submitted path sets document_id, submitted_on, docstatus 1, SI `uae_status`; Rejected keeps draft + response stored; transport error → Resend + Integration Log row with `error`; AuthError → Resend + log request_type Authenticate; validation errors → Failed + `validation_errors`; non-submittable status skipped (adapter not called); poll changes Submitted→Accepted and logs `Status Check`.
- [ ] **Step 2–4: red → implement → green.**
- [ ] **Step 5: Commit** `git commit -am "feat: asp_client status machine with integration logging"`

---

### Task 8: Sales Invoice handlers + desk API

**Files:** Create `uae_compliance/einvoice/sales_invoice.py`, `uae_compliance/einvoice/api.py`, `uae_compliance/tests/test_sales_invoice_flow.py`, `uae_compliance/tests/test_api.py`.

**Interfaces:**
```python
# sales_invoice.py
PROTECTED_STATUSES = ('Submitted', 'Accepted', 'Accepted with warnings')
def validate(doc, method=None)        # skip unless settings; if doc.flags.ignore_uae_validation skip; errors → fthrow with <ul> list
def on_submit(doc, method=None)       # create SIAF (status Ready For Batch, XML, buyer snapshot, invoice_type_code, profile_execution_id); generation errors → validation_errors + log_error, never raise; Live → frappe.enqueue(submit_siaf, queue='long', enqueue_after_commit=True, siaf_name=…)
def before_cancel(doc, method=None)   # fthrow if latest SIAF in PROTECTED_STATUSES
def create_siaf(doc) -> UAESalesInvoiceAdditionalFields
# api.py (all @frappe.whitelist())
def submit_to_asp(siaf_name) -> dict            # has_permission(SIAF,'write'); {'ok','integration_status'}
def fix_rejection(siaf_name) -> str             # only is_latest & status in (Rejected, Failed); new SIAF; returns name
def download_xml(siaf_name)                     # frappe.response.filename/filecontent/type='download'
def verify_credentials(settings_name) -> dict   # adapter.verify()
def register_webhook(settings_name) -> dict     # adapter.register_webhook(get_url('/api/method/uae_compliance.einvoice.webhook.asp_webhook')); stores id+secret
```
- [ ] **Step 1: Tests** — flow: on_submit creates SIAF with XML containing `@ae-1`, SI `uae_status == 'Ready For Batch'`, `uae_record` set; no SIAF when settings revoked (`status='Revoked'`, restore in finally); validate throws on invalid (customer without TRN/Peppol); generation failure (patch `build_invoice_xml` to raise) still submits and stores `validation_errors`; Live mode enqueues (patch `frappe.enqueue`, assert called with `submit_siaf`); before_cancel blocks when Submitted, allows when Ready. API: `submit_to_asp` returns shape; `fix_rejection` refuses non-latest, creates new is_latest SIAF; `download_xml` sets `frappe.response['filecontent']`. Also now run Task 1's SIAF tests.
- [ ] **Step 2–4: red → implement → green** (`bench --site uae-dev.local run-tests --app uae_compliance` full suite must pass).
- [ ] **Step 5: Commit** `git commit -am "feat: Sales Invoice e-invoice lifecycle hooks and desk API"`

---

### Task 9: Background jobs

**Files:** Create `uae_compliance/einvoice/background_jobs.py`, `uae_compliance/tests/test_background_jobs.py`.

**Interfaces:**
```python
def sync_e_invoices(batch_size: int = 100) -> dict   # {'attempted': n, 'submitted': m}; creation-cursor loop over SIAF docstatus 0, status in SUBMITTABLE, is_latest 1, ordered by creation; per doc try submit_siaf + frappe.db.commit() except → rollback + logger.error(exc_info=True)
def sync_submitted_statuses() -> dict                # {'checked': n, 'updated': m}
@frappe.whitelist() def add_batch_to_background_queue() -> None   # has_permission(SIAF,'write'); frappe.enqueue(sync_e_invoices, queue='long', timeout=3480, job_id='uae_compliance.sync_e_invoices', deduplicate=True)
```
Use `frappe.qb` for the query (KSA style). Tests: patch `submit_siaf` to record names → all Ready/Resend latest records attempted, Accepted and non-latest skipped, one raising exception does not stop the loop (and `frappe.db.rollback` patched/observed); `add_batch_to_background_queue` enqueues with dedup job id (patch `frappe.enqueue`).
- [ ] Steps red → green → `git commit -am "feat: hourly_long batch and status sync jobs"`

---

### Task 10: Webhook

**Files:** Create `uae_compliance/einvoice/webhook.py`, `uae_compliance/tests/test_webhook.py`.

**Interfaces:**
```python
MAX_BODY = 1_000_000
@frappe.whitelist(allow_guest=True, methods=['POST']) def asp_webhook() -> dict   # reads frappe.request.data/headers/args; 413 if too big; resolves settings by participant_id in body (fallback: the only Active settings if exactly one); adapter.verify_webhook → if False: log verified=0, frappe.throw(..., frappe.AuthenticationError) (HTTP 401)
def process_webhook(settings, payload: dict, verified: bool) -> str | None   # inserts UAE Webhook Log; adapter.map_webhook; finds SIAF by document_id (docstatus<2); set_status; marks processed=1; returns new status
```
Tests: valid HMAC signature → SIAF Submitted→Accepted, log processed/verified=1; bad signature → AuthenticationError + log verified=0, status unchanged; unknown document_id → log processed=0; oversized body → error. Build requests by setting `frappe.request` via `frappe.local.request = werkzeug Request(...)` or by calling `process_webhook` directly + a thin test for `asp_webhook` using `frappe.set_request`-style environ.
- [ ] Steps red → green → `git commit -am "feat: authenticated ASP webhook"`

---

### Task 11: Desk UI — JS, workspace, cards, charts, dashboard, reports, sync page

**Files:**
- Create `uae_compliance/public/js/sales_invoice.js`; `.../doctype/uae_sales_invoice_additional_fields/uae_sales_invoice_additional_fields.js` + `_list.js`; `.../doctype/uae_e_invoicing_settings/uae_e_invoicing_settings.js`.
- Create `uae_compliance/uae_compliance/workspace/uae_e_invoicing/uae_e_invoicing.json`, `number_card/{accepted_e_invoices,accepted_with_warnings_e_invoices,rejected_e_invoices,resend_e_invoices,ready_for_batch_e_invoices}/*.json`, `dashboard_chart/{e_invoice_integration_statistics,e_invoice_integration_log_status}/*.json`, `dashboard/uae_e_invoicing_overview/uae_e_invoicing_overview.json`, `report/uae_e_invoice_integration_details/{.json,.py,.js}`, `report/uae_e_invoice_integration_summary/{.json,.py,.js}`, `page/e_invoicing_sync/{.json,.js,__init__.py}`.
- Model each on the ksa_compliance counterpart (paths in the ksa survey: `number_card/accepted_invoices/`, `dashboard_chart/invoice_integration_statistics/`, `report/zatca_integration_details/`, `page/e_invoicing_sync/`, `workspace/zatca/zatca.json`) replacing DocType `Sales Invoice Additional Fields` → `UAE Sales Invoice Additional Fields`, statuses per Global Constraints, module `UAE Compliance`.

Sales Invoice JS behaviour: on refresh for submitted docs with `uae_record`: `frm.set_intro('<b>UAE E-Invoice Status: '+status+'</b>', color)` (green Accepted*, red Rejected/Failed, orange Resend, blue otherwise); button **Submit to ASP** (group "UAE E-Invoicing") when status in Ready For Batch/Resend/Failed → `frappe.call('uae_compliance.einvoice.api.submit_to_asp', {siaf_name: frm.doc.uae_record})` then `frm.reload_doc()`; button **Open E-Invoice Record**. SIAF JS: **Fix Rejection** (Rejected/Failed & is_latest) with `frappe.confirm`; **Download XML** → `window.open('/api/method/uae_compliance.einvoice.api.download_xml?siaf_name=' + encodeURIComponent(frm.doc.name))`. Settings JS: `verify_credentials` / `register_webhook` buttons → `frappe.call` to api and `frappe.msgprint` result. List indicators: Accepted green, Accepted with warnings yellow, Rejected/Failed red, Resend orange, Submitted blue, Ready For Batch grey.

Reports (.py): `execute(filters)` with `from_date`/`to_date`/`company`/`integration_status` filters, `frappe.qb` join SIAF↔Sales Invoice, columns invoice / posting_date / customer / grand_total / integration_status / document_id / last_attempt; `frappe.throw` if from_date > to_date; summary report groups by status; both return chart data (pie) like ksa.

- [ ] **Step 1:** write files. **Step 2:** `bench --site uae-dev.local migrate && bench build --app uae_compliance` → check `bench --site uae-dev.local mariadb -e "select name from tabWorkspace where name='UAE E-Invoicing'; select name from \`tabNumber Card\` where document_type='UAE Sales Invoice Additional Fields'; select name from tabReport where module='UAE Compliance'"` → 1 / 5 / 2 rows. Run both reports via `bench --site uae-dev.local execute frappe.desk.query_report.run --kwargs '{"report_name":"UAE E-Invoice Integration Details","filters":{"from_date":"2026-01-01","to_date":"2026-12-31"}}'` → JSON result, no traceback.
- [ ] **Step 3:** add `tests/test_reports.py` calling both reports' `execute()` with fixture data → rows include the fixture invoice; inverted dates raise.
- [ ] **Step 4: Commit** `git add -A && git commit -m "feat: desk UI, workspace, cards, charts, reports, sync page"`

---

### Task 12: End-to-end runtime verification (discriminating checks)

**Files:** Create `scratch fake ASP server` in scratchpad (not committed): a tiny `http.server` script answering Flick's `/v1/oauth/token`, `/v1/{pid}/documents` (returns `{"data": {"id": "DOC-1", "status": "received", "reporting_status": "pending"}}`), `/v1/{pid}/documents/DOC-1` (returns `reporting_status: reported`), and recording requests to a file.

- [ ] **Step 1:** start fake server on 127.0.0.1:9477; set fixture-like Settings on `uae-dev.local` for a real company (`_Test UAE Co` via `bench --site uae-dev.local execute uae_compliance.tests.fixtures.make_test_masters`), set `asp_base_url=http://127.0.0.1:9477`, `sync_mode=Batches`.
- [ ] **Step 2:** submit an invoice via `bench --site uae-dev.local execute uae_compliance.tests.fixtures.make_sales_invoice` (wrap with commit via a small `execute` helper) → check DB: SIAF row `Ready For Batch`, `invoice_xml` contains `@ae-1`, SI `uae_status`.
- [ ] **Step 3:** `bench --site uae-dev.local execute uae_compliance.einvoice.background_jobs.sync_e_invoices` → fake server log shows token + documents POST with JSON body containing `document_identifier`; DB: SIAF `Submitted`, docstatus 1, `document_id = DOC-1`; Integration Log rows (Authenticate + Submit Invoice) with secrets redacted (`grep -c csecret` on response/request payload = 0).
- [ ] **Step 4:** `execute ...sync_submitted_statuses` → SIAF `Accepted`; SI `uae_status = Accepted`; cancelling the SI via `execute` raises the protection error.
- [ ] **Step 5:** webhook: `curl -X POST http://localhost:8002/api/method/uae_compliance.einvoice.webhook.asp_webhook -H 'Host: uae-dev.local' -d '{...}'` with bad signature → HTTP 401 and Webhook Log `verified=0`; with correct HMAC → 200 and status change on a second Submitted invoice.
- [ ] **Step 6:** scheduler wiring: `bench --site uae-dev.local execute frappe.utils.scheduler.get_scheduler_events` (or `frappe.get_hooks('scheduler_events')`) shows both jobs under `hourly_long`; `bench --site uae-dev.local trigger-scheduler-event hourly_long` runs without traceback.
- [ ] **Step 7:** Record every command + output in `docs/VERIFICATION.md` (STATUS table per spec §8 of the developer protocol) and commit: `git add -A && git commit -m "docs: runtime verification log"`.
