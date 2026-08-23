# uae_compliance — Runtime Verification Log

**Date:** 2026-08-23 · **Site:** `uae-dev.local` (fresh, frappe 15.113.1 / erpnext 15.114.0, Python 3.14.6) · **Branch:** develop

STATUS: **COMPLETE for v1 scope against a fake ASP** — see "Not verified" for what still needs the real Flick sandbox.

## Automated tests
`bench --site uae-dev.local run-tests --app uae_compliance` → **Ran 89 tests … OK** (exit code 0).
Modules: output model (14), PINT AE builder incl. XSD validity for Invoice + CreditNote (8), providers (5), Flick adapter (12), asp_client (10), Sales Invoice flow (11), API (6), background jobs (4), webhook (8), reports (4), DocType tests (7).

## End-to-end (real hooks, real HTTP, fake Flick server on 127.0.0.1:9477)
| # | Check | Method | Actual output | Proves |
|---|---|---|---|---|
| 1 | custom/*.json sync | deleted `Address-uae_emirate` Custom Field, `bench migrate` | field re-created with module `UAE Compliance` | fields install from JSON, not from the dev helper |
| 2 | Sales Invoice submit → SIAF | `bench execute uae_compliance.tests.fixtures.make_sales_invoice`; SQL | SIAF `Ready For Batch`, docstatus 0, is_latest 1, invoice_xml 4286 chars containing `billing-1@ae-1`, SI `uae_status=Ready For Batch`, `uae_record` set | doc_events wiring + XML generation on the real path |
| 3 | Batch submit | `bench execute …background_jobs.sync_e_invoices` | `{"attempted": 1, "submitted": 1}`; fake server log: `POST /v1/oauth/token` then `POST /v1/0235:100000000000003/documents` with `Authorization: Bearer FAKE-TOKEN` and JSON body keys `document_identifier, issue_date, …`; SIAF `Submitted`, docstatus 1, document_id `DOC-E2E-1`; SI mirrored | OAuth + submit + state machine + SIAF auto-submit |
| 4 | Log redaction | SQL `instr(request_payload,'csecret')`, `instr(response_payload,'FAKE-TOKEN')` on UAE Integration Log | both 0 | secrets never reach the audit log |
| 5 | Status poll | `bench execute …sync_submitted_statuses` | first run `{"checked":1,"updated":0}` → **bug found** (poller filtered docstatus=0); after fix `{"checked":1,"updated":1}`, SIAF `Accepted/delivered/reported`, SI `Accepted`, Integration Log `Status Check 200 GET` | polling path; regression test hardened to use a submitted record |
| 6 | Cancel protection | `bench execute frappe.client.cancel` on the Submitted invoice | `ValidationError: … already transmitted … (status: Submitted) and cannot be cancelled`; SI docstatus still 1 | before_cancel hook |
| 7 | Webhook auth (HTTP) | `bench --site uae-dev.local serve --port 8002`; curl POST | no signature → **HTTP 401** `unauthorized`; bad `X-Flick-Signature` → **401**; Webhook Log rows `verified=0, processed=0`; SIAF unchanged | unauthenticated callbacks cannot change state, but are audited |
| 8 | Webhook success (HTTP) | curl with HMAC-SHA256 of raw body using the stored webhook_secret | **HTTP 200** `{"status":"ok","integration_status":"Accepted"}`; SIAF `ACC-SINV-2026-00003` → `Accepted/delivered/reported`; SI `Accepted`; Webhook Log `verified=1, processed=1, siaf=…-08` | signature verification + status update over the real endpoint |
| 9 | Scheduler wiring | `frappe.get_hooks('scheduler_events')`; `tabScheduled Job Type`; importlib resolve | both jobs under `hourly_long`; job types `Hourly Long, stopped=0`; all 6 hook methods callable | hooks resolve to real code |
| 10 | Desk UI | Playwright screenshots (workspace, dashboard, Sales Invoice form, SIAF list) | workspace shows chart (Accepted 2 / Submitted 1), 5 number cards, 4 link cards; dashboard shows cards + 2 charts; SI form shows green "UAE E-Invoice Status: Accepted" intro + "UAE E-Invoicing" menu | UI artifacts sync and render with live data |
| 11 | Reports | `frappe.desk.query_report.run` for both reports | rows + pie chart + summary returned, no traceback | script reports execute |

## Not verified (no evidence available)
- **Real Flick Network API**: endpoints/payload/auth/webhook-signature scheme are taken from the ERPGulf reference app, not from Flick documentation. The HMAC header name `X-Flick-Signature` and token response shape are assumptions. Must be confirmed against the Flick sandbox before go-live.
- **PINT AE schematron** (business rules beyond XSD): only UBL 2.1 XSD validity is checked. Run the official PINT AE schematron / ASP validator before go-live.
- **Live sync mode in a real worker**: enqueue is unit-tested (mocked); background workers were not running on the dev bench.
- **Performance** of the batch job on large queues: NOT MEASURED.
- **Upgrade path** on a site with existing data (e.g. avintek.local): not run — only a fresh install was exercised.

## Remaining risks
- Out-of-scope for v1: Purchase/incoming invoices, TDD, POS Invoice, Arabic print format.
- `is_your_company_address` etc. come from ERPNext's after_install; on a fresh site created with Redis down that step had to be re-run manually (environment issue, not app code).

## Next action
Obtain Flick sandbox credentials → set them in UAE E-Invoicing Settings → "Verify Credentials" → submit one invoice → compare the actual API behaviour with `providers/flick.py` assumptions and adjust.
