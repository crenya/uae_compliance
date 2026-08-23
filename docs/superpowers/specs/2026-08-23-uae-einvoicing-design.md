# UAE E‑Invoicing (`uae_compliance`) — Design Spec

**Date:** 2026‑08‑23 · **Status:** Approved · **Targets:** Frappe/ERPNext v15 (bench `frappe-bench-15-qcs`, Python 3.14)

## 1. Goal
Submit ERPNext Sales Invoices / Credit Notes from UAE companies to the FTA through an Accredited Service Provider (ASP) in the Peppol 5‑corner (DCTCE) model, generating a compliant **PINT AE UBL 2.1** document and tracking exchange/reporting status — following the **ksa_compliance standard design** (per‑company settings, SIAF with `is_latest`, batch/live sync, logs, workspace/cards/reports/sync page) on the **oman_compliance ASP‑adapter architecture**.

Decisions (user‑approved 2026‑08‑23):
- v1 ASP adapter: **Flick Network** (endpoints from reference repo `ERPGulf/uae_erpgulf`) + **Generic** REST adapter.
- v1 scope: **Sales Invoice outbound only** (380/381 family). Purchase/incoming, TDD, Pagero, POS, Arabic print format are out of scope.
- Canonical artifact: **PINT AE XML** stored on SIAF; adapter builds its own payload (Flick JSON) from the same output model.

## 2. Reference facts (verified)
- PINT AE v1.1.3: `CustomizationID = urn:peppol:pint:billing-1@ae-1`, `ProfileID = urn:peppol:bis:billing`; EndpointID scheme `0235`; tax scheme `VAT`; VAT categories S(5%)/Z/E/O/AE (AE: tax amount 0 even when rate/base ≠ 0); doc type codes 380/381/389/261/480/81; `ProfileExecutionID` = 8‑bit transaction flags (FTZ, deemed, margin, summary, continuous, disclosed‑agent, e‑commerce, export); legal‑registration schemeAgencyID TL/EID/PAS/CD.
- Flick (from reference repo): base `https://sb-ae-api.flick.network` (sandbox); `POST /v1/oauth/token` client_credentials → `access_token`; `GET /v1/auth/verify`; `POST /v1/{participant_id}/documents` body `{"document": {...}}`; `GET /v1/{participant_id}/documents/{id}` → `data.{status,exchange_status,reporting_status}`; `GET …/{id}/xml|pdf`; `POST /v1/webhooks/subscriptions` → `data.{uuid,secret}`; webhook body `{event, participant_id, data:{document_id,status,exchange_status,reporting_status,document_identifier}}`. Header alt: `X-Flick-Auth-Key`.

## 3. Module layout
```
uae_compliance/
├── __init__.py               __version__, logger = frappe.utils.logger.get_logger('uae_einvoice')
├── hooks.py                  see §7
├── throw.py, translation.py  fthrow / ft (KSA style)
├── setup.py                  after_install / after_migrate: sanity checks only (custom fields via custom/*.json)
├── einvoice/
│   ├── sales_invoice.py      validate / on_submit / before_cancel handlers
│   ├── output_model.py       dataclasses: Party, Address, InvoiceLine, TaxSubtotal, Totals, UAEInvoice; from_sales_invoice(); validate()
│   ├── pint_ae_builder.py    build_invoice_xml(model) -> str  (lxml)
│   ├── asp_client.py         submit_siaf(name) -> bool; poll_siaf_status(name); status machine; never raises
│   ├── providers/__init__.py Adapter contract, GenericAdapter, get_adapter(settings), PROVIDERS
│   ├── providers/flick.py    FlickAdapter
│   ├── background_jobs.py    sync_e_invoices(), sync_submitted_statuses(), add_batch_to_background_queue()
│   ├── webhook.py            asp_webhook() (guest POST, authenticated), process_webhook(payload)
│   └── api.py                whitelisted UI endpoints
├── public/js/sales_invoice.js
└── uae_compliance/           (module "UAE Compliance")
    ├── custom/*.json         custom fields + property setters (sync_on_migrate)
    ├── doctype/…             §4
    ├── workspace/uae_e_invoicing/, number_card/×5, dashboard_chart/×2, dashboard/overall_integration/
    ├── report/uae_e_invoice_integration_details/, report/uae_e_invoice_integration_summary/
    └── page/e_invoicing_sync/
tests/ (package `uae_compliance/tests`)
```

## 4. DocTypes
### 4.1 UAE E‑Invoicing Settings
autoname `format:{company}-{##}`, title_field company, track_changes. Fields:
company (Link, reqd) · status (Select Active/Revoked, default Active) · enabled (Check, default 1) · trn (Data, reqd; 15 digits) · legal_registration_type (Select TL/EID/PAS/CD) · legal_registration_number (Data) · peppol_participant_id (Data, reqd; e.g. `0235:100123456700003`) · environment (Select Sandbox/Production, reqd) · sync_mode (Select Live/Batches, default Batches) · asp_provider (Select `Flick Network`/`Generic`, reqd) · asp_base_url (Data) · auth_method (Select `OAuth Client Credentials`/`API Key`) · client_id (Data) · client_secret (Password) · api_key (Password) · access_token (Password, read‑only) · token_expires_at (Datetime, read‑only) · webhook_secret (Password, read‑only) · webhook_subscription_id (Data, read‑only) · additional_seller_ids (Table UAE Additional Seller IDs) · buttons: verify_credentials, register_webhook.
Rules: one Active record per company (validate); `on_trash` throws (revoke instead); `for_company(company)` / `for_invoice(si_name)` static lookups return Active+enabled only.

### 4.2 UAE Sales Invoice Additional Fields (SIAF)
is_submittable; autoname `format:{sales_invoice}-AdditionalFields-{##}`; perms System Manager read/write, Accounts Manager read (code uses ignore_permissions).
sales_invoice (Link SI, reqd, ro) · company · customer · is_latest (Check) · integration_status (Select `Ready For Batch|Submitted|Accepted|Accepted with warnings|Rejected|Resend|Failed`) · uuid (Data, unique index) · document_id (Data, indexed) · exchange_status (Data) · reporting_status (Data) · last_attempt (Datetime) · submitted_on (Datetime) · invoice_type_code (Data) · profile_execution_id (Data) · buyer_* snapshot (name, trn, peppol_id, emirate, country) · additional_buyer_ids (Table) · invoice_xml (Code XML) · asp_payload (Code JSON) · asp_response (Code JSON) · validation_errors (Small Text) · allow_submit (Check, hidden) · amended_from.
`before_insert`: status=Ready For Batch, is_latest=1, demote older SIAFs of same invoice. `before_submit`: throw unless `allow_submit`. `before_cancel`: throw (cancellation via SI flow only).

### 4.3 UAE Integration Log
`format:UINT-{#####}`; request_type (Select `Authenticate|Verify|Submit Invoice|Status Check|Fetch Document|Register Webhook|Other`) · provider · endpoint · http_method · status_code · reference_doctype/reference_name (Dynamic Link) · request_payload/response_payload (Code JSON, secrets redacted) · duration_ms · error (Small Text).

### 4.4 UAE Webhook Log
`format:UWH-{#####}`; event_type · document_id · status · exchange_status · reporting_status · verified (Check) · processed (Check) · payload (Code JSON) · siaf (Link).

### 4.5 Child tables
UAE Additional Seller IDs / UAE Additional Buyer IDs: scheme_code (Data, reqd; e.g. TL/EID/PAS/CD/FZ) · id_value (Data, reqd).

## 5. Custom fields (`uae_compliance/uae_compliance/custom/*.json`, prefix `uae_`)
- **Sales Invoice**: `uae_einvoicing_section` (Section Break, collapsible) · `uae_vat_category` (Select `\nStandard (S)\nZero Rated (Z)\nExempt (E)\nOut of Scope (O)\nReverse Charge (AE)`) · `uae_vat_exemption_reason_code` (Data) · `uae_rcm_nature_code` (Data) · `uae_tax_point_date` (Date) · `uae_credit_note_reason_code` (Data) · `uae_transaction_free_trade_zone`, `uae_transaction_deemed_supply`, `uae_transaction_profit_margin`, `uae_transaction_summary`, `uae_transaction_continuous_supply`, `uae_transaction_disclosed_agent`, `uae_transaction_ecommerce`, `uae_transaction_export` (Check ×8) · `uae_column_break` · `uae_status` (Data, ro, no_copy, allow_on_submit, in_standard_filter) · `uae_document_id` (Data, ro, no_copy, allow_on_submit) · `uae_record` (Link SIAF, ro, no_copy, allow_on_submit).
- **Sales Invoice Item**: `uae_vat_category` (Select, same options; blank = inherit invoice).
- **Item**: `uae_item_type_code` (Select `\nG\nS\nB`), `uae_hs_code`, `uae_sac_code` (Data).
- **Item Tax Template**: `uae_vat_category`, `uae_vat_exemption_reason_code`, `uae_rcm_nature_code`.
- **Customer**, **Supplier**: `uae_peppol_id` (Data), `uae_legal_registration_type` (Select TL/EID/PAS/CD), `uae_legal_registration_number` (Data).
- **Address**: `uae_emirate` (Select `\nAUH\nDXB\nSHJ\nAJM\nUAQ\nRAK\nFUJ`).
- **Mode of Payment**: `uae_payment_means_code` (Select UNTDID 4461: 10/20/30/42/48/68/97).

## 6. Output model → XML → adapter payload
`output_model.UAEInvoice.from_sales_invoice(si, settings)` reads SI + Company/Customer/Address and produces immutable dataclasses. All money is `Decimal` quantized `0.01 ROUND_HALF_UP`; exchange rate 6 dp when currency ≠ AED. Line VAT category resolution order: SI Item field → Item Tax Template → SI header → `S`. Tax subtotals grouped by (category, rate); AE category forces tax amount 0. Invoice type: `is_return` → 381 (with BillingReference to `return_against`), else 380; if header category O on all lines → 480/81. `ProfileExecutionID` from the 8 checkboxes. `validate()` raises `ValidationError` listing rule IDs (IBR‑style) for: missing seller TRN (15 digits) / participant id, missing buyer legal name, B2B buyer missing TRN **and** Peppol id, emirate missing on UAE addresses, line qty ≤ 0, unknown VAT category, exemption reason missing for E, rcm nature missing for AE, credit note missing reason code, FTZ flag with non‑FTZ buyer id.
`pint_ae_builder.build_invoice_xml(model)` → UBL 2.1 `Invoice`/`CreditNote` (lxml; namespaces Invoice‑2/CreditNote‑2, cac, cbc) with CustomizationID/ProfileID/ProfileExecutionID, ID, UUID, IssueDate/Time, DueDate, InvoiceTypeCode, DocumentCurrencyCode, TaxCurrencyCode AED, BuyerReference, BillingReference, AccountingSupplier/CustomerParty (EndpointID@0235, PartyIdentification, PartyTaxScheme CompanyID + `VAT`, PartyLegalEntity CompanyID@schemeAgencyID), PaymentMeans, TaxTotal/TaxSubtotal, LegalMonetaryTotal, InvoiceLine/CreditNoteLine with ClassifiedTaxCategory and CommodityClassification (HS/SAC) where present.
Adapters receive the **model + SIAF** and produce their payload: Generic posts the XML; Flick maps model → the JSON documented in §2 (document_identifier, issue_date/time, due_date, document_type, document_currency, currency_exchange_rate, tax_point_date, buyer_reference, invoice_period, document_references, receiving_party, invoice_lines, legal_monetary_total, invoice_totals, payment_means, metadata flags, credit_note_reason_code).

## 7. Runtime flow
- `hooks.doc_events["Sales Invoice"]`: `validate` → `einvoice.sales_invoice.validate` (no‑op unless company has Active+enabled settings; runs `UAEInvoice.from_sales_invoice(...).validate()` and throws the rule list — so bad invoices are caught before submit); `on_submit` → `create_siaf` (SIAF inserted with XML + validation; any generation error is written to `validation_errors` + Error Log and **does not block** submission); `before_cancel` → throw if latest SIAF status ∈ {Submitted, Accepted, Accepted with warnings}.
- Live mode: `frappe.enqueue(asp_client.submit_siaf, enqueue_after_commit=True, queue='long')`. Batch mode: scheduler `hourly_long` → `background_jobs.sync_e_invoices(batch_size=100)`: `frappe.qb` query status ∈ (Ready For Batch, Resend), docstatus 0, creation‑cursor pagination, try/except per doc with commit/rollback and `logger.error(exc_info=True)`.
- `asp_client.submit_siaf`: adapter.authenticate (if needed) → adapter.submit → log → map: 2xx with document id → `Submitted` (+document_id, submitted_on, exchange/reporting status if present); 4xx validation → `Rejected`; 401 after one refresh / 5xx / timeout / connection error → `Resend`; adapter raised unexpected → `Failed` + Error Log. Always sets `last_attempt`, mirrors `uae_status`/`uae_document_id`/`uae_record` to SI with `update_modified=False`. `Submitted` SIAFs are submitted (`allow_submit`) so they're immutable; Resend/Rejected/Failed stay draft.
- `background_jobs.sync_submitted_statuses` (same hourly_long list) polls `Submitted` SIAFs via adapter.get_status → Accepted / Accepted with warnings / Rejected / Failed / stays Submitted.
- `webhook.asp_webhook`: `allow_guest=True, methods=["POST"]`; resolves settings by `participant_id` in body; verifies `X-Flick-Signature`/shared secret (HMAC‑SHA256 of raw body with `webhook_secret`; if the provider sends no signature, require `?token=` equal to secret) — unverified → 401 and Webhook Log `verified=0`; verified → log, find SIAF by `document_id`, map status via adapter.STATUS_MAP, set processed=1; unknown document → processed=0.
- `api.fix_rejection(siaf)`: permission check, only `is_latest` Rejected/Failed; creates a new SIAF (rebuilds model/XML) and enqueues.
- `api.add_batch_to_background_queue()`: enqueue `sync_e_invoices` on `long`, deduplicated job id.

## 8. Status mapping (Flick)
`status`/`exchange_status`/`reporting_status` → `reported|completed|delivered|accepted|success|processed` → Accepted; `accepted_with_warnings|warning` → Accepted with warnings; `rejected|failed` (reporting/exchange) → Rejected if provider validation, Failed if exchange failure; `pending|queued|processing|sent|received` → Submitted. Unknown values stay Submitted and are logged.

## 9. UI (KSA standard)
- Workspace **UAE E‑Invoicing**: header, chart "Invoice Integration Statistics", 5 number cards (Accepted, Accepted with warnings, Rejected, Resend, Ready For Batch — filter `is_latest=1`), link cards (Settings / Transactions / Logs / Reports), shortcuts (Overall Integration dashboard, E‑Invoicing Sync page).
- Dashboard charts: SIAF donut by integration_status (`is_latest=1`); Integration Log pie by status_code.
- Reports (Script): Integration Details (per invoice, date filters, status filter, total row, pie) and Integration Summary (counts per status).
- Page **E‑Invoicing Sync**: primary action → `add_batch_to_background_queue`.
- Sales Invoice form JS: intro "UAE E‑Invoice Status: X" (green/red/blue) from `uae_status`; button **Submit to ASP** when status ∈ {Ready For Batch, Resend, Failed} and user has write on SIAF; link to SIAF.
- SIAF form JS: **Fix Rejection** (Rejected/Failed & is_latest), **Download XML**; list view indicators per status.

## 10. Security
Secrets are Password fields; logs redact `client_secret`, `api_key`, tokens, `Authorization` headers. Whitelisted endpoints check `frappe.has_permission` on SIAF/Settings. Webhook authenticated as §7; payload size capped (1 MB); no `frappe.db.commit()` inside request handlers (only the batch job). XML built with lxml (no string templating → no injection). Timeouts: connect 10 s / read 60 s.

## 11. Testing
`uae_compliance/tests/` with FrappeTestCase, `responses` for HTTP, `unittest.mock.patch` for enqueue. `fixtures.py::make_test_masters()` idempotently creates `_Test UAE Co` (AED, UAE), customer with TRN + Peppol id + address with emirate, item, tax template 5%, enabled Flick settings (sandbox URL, fake creds). Test files: `test_output_model.py` (positive + every validate() rule negative), `test_pint_ae_builder.py` (customization id, 0235, 2 dp, AE zero tax, 381 BillingReference, ProfileExecutionID, schema‑valid against bundled UBL 2.1 XSD), `test_flick_adapter.py` (auth, token cache/refresh on 401, payload shape, status map), `test_asp_client.py` (state machine incl. Resend/Rejected/Failed), `test_background_jobs.py`, `test_webhook.py` (bad signature 401, good → status), `test_sales_invoice_flow.py` (validate throws, on_submit creates SIAF, generation failure doesn't block, cancel protection, fix_rejection). Runtime verification on a fresh dev site in `frappe-bench-15-qcs` (not `avintek.local`).

## 12. Non‑goals (v1)
Purchase Invoice / incoming e‑invoices, TDD generation, Pagero adapter, POS Invoice, Arabic/bilingual print format, Peppol participant registration UI.

## 13. DocType design standard (user requirement 2026‑08‑23)
All DocTypes must match ksa_compliance conventions exactly: JSON exported by Frappe (not hand‑abbreviated), `engine: InnoDB`, `track_changes: 1` on masters, `title_field` set, tabbed layout (`Tab Break`s: Details / Buyer / XML / Validation on SIAF; Seller / Integration / Webhook on Settings), `Section Break`/`Column Break` pairs, derived fields `read_only: 1` + `no_copy: 1`, `in_list_view`/`in_standard_filter` on status + links, `search_index` on `uuid`, `document_id`, `sales_invoice`, `sort_field: modified`, explicit role permissions (System Manager, Accounts Manager, Accounts User read), `export_python_type_annotations = True` in hooks with the generated `if TYPE_CHECKING:` `DF` block in every controller, and a `test_<doctype>.py` alongside each DocType.
