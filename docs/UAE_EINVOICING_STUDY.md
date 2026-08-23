# UAE E‑Invoicing — Study & Design Document

**App:** `uae_compliance` (Frappe/ERPNext v15)
**Prepared:** 2026‑07‑15
**Purpose:** Study the UAE e‑invoicing mandate and the Pagero platform, benchmark against our existing `ksa_compliance` and `oman_compliance` apps, and define the architecture for a new `uae_compliance` app that connects ERPNext to the UAE FTA via an Accredited Service Provider (ASP).

> **Bottom line up front:** UAE uses the **Peppol 5‑corner (DCTCE) model with an ASP as the mandatory middle‑man** — the same architecture as Oman's Fawtara, and **unlike** Saudi ZATCA's direct‑to‑authority model. Our `oman_compliance` app is therefore the correct template. `uae_compliance` is essentially "Oman's app re‑pointed at PINT **AE** and a UAE‑accredited ASP (e.g. Pagero)." This is confirmed by the client conversation: *"In UAE we need to connect a middle man unlike in Saudi… which is what we call ASP."*

---

## 1. The UAE E‑Invoicing Mandate

### 1.1 Model — DCTCE / Peppol 5‑corner
The UAE Federal Tax Authority (FTA) and Ministry of Finance (MoF) have adopted a **Decentralised Continuous Transaction Control and Exchange (DCTCE)** model built on the **Peppol network**. A standard Peppol exchange has four corners:

```
  Corner 1            Corner 2              Corner 3            Corner 4
  Supplier   ──►   Supplier's ASP   ──►   Buyer's ASP   ──►   Buyer
 (ERPNext)        (Access Point)         (Access Point)     (their ERP)
                        │
                        ▼   Corner 5
                    FTA (tax authority) — receives Tax Data Document (TDD)
```

The UAE adds a **fifth corner: the FTA**, which receives tax data (the **Tax Data Document, TDD**) as invoices move through the network. The supplier's ASP is responsible for transmitting the TDD to the FTA in near‑real‑time.

**Key consequence for us:** ERPNext does **not** talk to the FTA directly. It talks to an **ASP** (our "middle man"). All authority connectivity, Peppol addressing/SMP lookup, and TDD reporting are the ASP's responsibility. Our job is to generate a **compliant PINT AE XML** and hand it to the ASP.

### 1.2 Standard — PINT AE
- Invoices must be structured **XML** conforming to **PINT AE** (Peppol International Invoice — UAE), based on **UBL 2.1**.
- **Customization ID:** `urn:peppol:pint:billing-1@ae-1` (analogous to Oman's `...@om-1`).
- **Tax Data Document (TDD):** separate Peppol artefact the ASP reports to the FTA for CTC purposes.
- **Data dictionary:** 135+ elements; ~51 mandatory fields for a standard tax invoice, grouped as invoice details, seller details, buyer details, document totals, tax breakdown, and line items (MoF mandatory‑fields spec v1.0, Feb 2026).
- **UAE specifics:** TRN carried in `cac:PartyTaxScheme` with `schemeID="UAE_TRN"`; **VAT standard rate 5%** (0% zero‑rated, exempt, out‑of‑scope categories also apply); Arabic `cbc:LanguageID` for bilingual invoices.

### 1.3 Timeline
| Phase | Date | Scope |
|---|---|---|
| Pilot / Voluntary | **1 Jul 2026** | Voluntary issue/exchange/report of e‑invoices & credit notes |
| ASP appointment deadline | **31 Jul 2026** | Businesses ≥ AED 50m revenue must have appointed an ASP |
| Mandatory — Large taxpayers | **1 Jan 2027** | Annual revenue ≥ AED 50m |
| Mandatory — Remaining businesses | **1 Jul 2027** | All other in‑scope businesses (SMEs) |

**Scope:** B2B and B2G initially. **B2C is excluded** at this stage.

### 1.4 ASP accreditation
An ASP must be an active Peppol‑certified provider, have passed OpenPeppol conformance tests, and have ≥ 2 years' experience. The taxpayer must appoint an accredited ASP before their deadline. **Pagero** (Thomson Reuters) is one such provider (global Peppol network operator).

---

## 2. Pagero (the platform in the client's link)

**What it is:** Pagero (a Thomson Reuters company) runs a global Peppol network / e‑invoicing service — a **"connect once, reach everybody"** access‑point operator. In UAE terms, **Pagero is a candidate ASP** (Corner 2).

**Integration surface relevant to us** (from `pagero.github.io` Connectivity Toolkit):
- **REST Web APIs** — JSON resources; applications integrate with the Pagero Network over HTTPS. This is the adapter we would implement (submit document, poll/receive status).
- **Document formats** — Pagero Universal Format (PUF) based on **UBL 2.3**; but for UAE they accept/validate **PINT AE**. A free **Pagero Document Validator** verifies compliance before go‑live.
- **Auth & transport** — REST + bearer/credentials over HTTPS; also AS2 / SFTP options (not needed for our REST adapter).
- **Solutions** — E‑Invoicing, AR/AP automation, P2P/O2C (we only need the E‑Invoicing send/receive path).

**What we still need from Pagero before coding the live adapter:**
1. Sandbox base URL + API credentials (key/secret or OAuth client).
2. Exact submit endpoint + payload envelope (raw PINT AE XML vs. wrapped JSON).
3. Status callback mechanism — webhook vs. polling — and status vocabulary.
4. Whether Pagero performs Peppol participant registration/SMP on our behalf (it should).

Until those exist, we build against a **Generic REST adapter** (exactly as `oman_compliance` does) and slot Pagero in as a named adapter later.

---

## 3. Benchmark: KSA vs Oman vs UAE

| Dimension | **KSA (`ksa_compliance`)** | **Oman (`oman_compliance`)** | **UAE (`uae_compliance`) — target** |
|---|---|---|---|
| Authority | ZATCA | OTA (Fawtara) | FTA / MoF |
| Model | **Direct** ERP→ZATCA (phase 2 API + CSR/certs) | **5‑corner via ASP** | **5‑corner DCTCE via ASP** |
| Standard | ZATCA UBL 2.1 + cryptographic stamp/QR | **PINT OM** (UBL 2.1) `...@om-1` | **PINT AE** (UBL 2.1) `...@ae-1` |
| Middle‑man | None (direct + CLI/certs) | ASP (Fynamics/GoRoute/Generic) | **ASP (Pagero / others)** |
| Crypto | CSR, private key, signed QR, ZATCA CLI | None (ASP handles Peppol transport) | None (ASP handles Peppol transport) |
| Currency precision | SAR (2 dp) | OMR (**3 dp**) | **AED (2 dp)** |
| Reporting | Clearance/Reporting to ZATCA | ASP → OTA | ASP → FTA (**TDD**) |
| Best template? | Too heavy (crypto/CLI we don't need) | ✅ **Direct fit** | — |

**Conclusion:** Fork the **Oman** architecture. Drop nothing structural; re‑point identifiers, currency precision, TRN scheme, and provider list.

---

## 4. Oman app architecture (the template we will copy)

`oman_compliance` is a clean, well‑factored ASP app. Structure worth replicating verbatim:

```
oman_compliance/
├── hooks.py                     # doc_events, scheduler, after_install/migrate
├── setup/                       # programmatic custom-field creation (no fixtures)
├── fawtara/
│   ├── sales_invoice.py         # on_submit / before_cancel handlers
│   ├── pint_om_builder.py       # UBL 2.1 XML generation (lxml)
│   ├── asp_client.py            # generic transport; status transitions; never raises
│   ├── providers/__init__.py    # per-ASP adapters (Generic/Fynamics/GoRoute)
│   ├── background_jobs.py        # hourly sync of Ready/Resend queue
│   ├── webhook.py               # async ASP status callbacks
│   └── api.py
└── oman_compliance/doctype/
    ├── oman_e_invoicing_settings          # per-company config (VATIN, env, ASP)
    ├── fawtara_sales_invoice_additional_fields   # per-invoice XML + status
    ├── fawtara_integration_log            # request/response audit trail
    ├── fawtara_webhook_log                # inbound callbacks
    ├── fawtara_incoming_e_invoice         # receiving corner → Purchase Invoice
    ├── fawtara_additional_seller_ids
    └── fawtara_additional_buyer_ids
```

**Design patterns to keep** (all proven in Oman):
- **Adapter pattern for ASPs** — `providers/__init__.py` owns everything provider‑specific (endpoint, headers, payload, doc‑id extraction); `asp_client.py` owns everything common. Switching ASP = one Select field, zero code change elsewhere.
- **Failure isolation** — e‑invoice generation/submission errors are logged, never block Sales Invoice submission (`submit_siaf` never raises; errors → Integration Log / Error Log).
- **Programmatic custom fields** on `after_install`/`after_migrate` — no fixtures to sync.
- **Cancellation protection** — invoices already reported cannot be cancelled; force a credit note.
- **Queue + hourly retry** — statuses `Ready → Submitted → Accepted / Rejected / Resend`.
- **Full audit trail** — every ASP exchange logged.

---

## 5. Proposed `uae_compliance` architecture

Mirror Oman, renaming `fawtara`→`einvoice` (or keep a neutral module name) and `Oman`→`UAE`.

### 5.1 Module layout
```
uae_compliance/
├── hooks.py
├── setup/                         # custom fields on Sales Invoice, Customer, Company
├── einvoice/
│   ├── sales_invoice.py           # on_submit → build XML → create SIAF (status Ready)
│   │                               # before_cancel → block if already reported
│   ├── pint_ae_builder.py         # ← PINT AE UBL 2.1 (customization @ae-1, AED 2dp, UAE_TRN)
│   ├── asp_client.py              # generic transport, status machine, never raises
│   ├── providers/__init__.py      # GenericAdapter + PageroAdapter (+ others)
│   ├── background_jobs.py         # hourly sync Ready/Resend
│   ├── webhook.py                 # ASP status callbacks → update invoice status
│   └── tdd_builder.py             # (roadmap) Tax Data Document for FTA reporting
└── uae_compliance/doctype/
    ├── uae_e_invoicing_settings
    ├── uae_sales_invoice_additional_fields
    ├── uae_integration_log
    ├── uae_webhook_log
    ├── uae_incoming_e_invoice
    ├── uae_additional_seller_ids
    └── uae_additional_buyer_ids
```

### 5.2 Key DocTypes

**UAE E‑Invoicing Settings** (per company):
| Field | Type | Notes |
|---|---|---|
| company | Link | one enabled record per company |
| enabled | Check | |
| trn | Data | UAE Tax Registration Number (15 digits) |
| environment | Select | Sandbox / Production |
| peppol_participant_id | Data | our registered Peppol endpoint ID |
| asp_provider | Select | **Pagero** / Generic / … |
| asp_base_url | Data | from ASP |
| api_key / api_secret / access_token | Password | ASP credentials |
| additional_seller_ids | Table | extra scheme IDs |

**UAE Sales Invoice Additional Fields** (per invoice): `sales_invoice`, `company`, `customer`, `integration_status` (Ready/Submitted/Accepted/Accepted with warnings/Rejected/Resend/Failed), `uuid`, `document_id`, `submitted_on`, `invoice_xml`, `tdd_xml`, `asp_response`, `additional_buyer_ids`.

**UAE Integration Log** / **UAE Webhook Log** / **UAE Incoming E‑Invoice** — copy Oman 1:1.

### 5.3 hooks.py (shape)
```python
required_apps = ["erpnext"]
doctype_js = {"Sales Invoice": "public/js/sales_invoice.js"}
after_install = "uae_compliance.setup.after_install"
after_migrate = "uae_compliance.setup.after_migrate"
doc_events = {
    "Sales Invoice": {
        "on_submit": "uae_compliance.einvoice.sales_invoice.on_submit",
        "before_cancel": "uae_compliance.einvoice.sales_invoice.before_cancel",
    },
}
scheduler_events = {"hourly": ["uae_compliance.einvoice.background_jobs.sync_pending_invoices"]}
```

### 5.4 What differs from Oman (the actual work)
1. **`pint_ae_builder.py`** — customization ID `...@ae-1`; **AED, 2‑decimal** amounts (Oman is OMR/3dp); TRN in `PartyTaxScheme/schemeID="UAE_TRN"`; UAE VAT categories (S=5%, Z=0, E, O); bilingual (Arabic) `LanguageID` support; 51 mandatory fields per MoF spec v1.0.
2. **`tdd_builder.py`** — Tax Data Document (`urn:peppol:...:ae`) for FTA CTC reporting (roadmap; ASP may generate it).
3. **`providers/PageroAdapter`** — Pagero REST endpoint/auth/payload once sandbox creds exist.
4. **Custom fields** — TRN scheme labels, Emirates/place‑of‑supply if required by PINT AE.
5. **Validation** — run generated XML through the Pagero Document Validator and official PINT AE schematron before go‑live.

---

## 6. Open questions / dependencies (needed for the quote)

1. **Which ASP?** Pagero (client's link) vs. others accredited by FTA. Drives the live adapter + commercial contract. *ASP contract is a client cost, separate from our dev.*
2. **Sandbox access** — need Pagero (or chosen ASP) sandbox URL + credentials + API docs to build/test the live adapter.
3. **Client scope** — B2B/B2G only (B2C excluded). Confirm which company/companies and revenue band (drives the Jan‑2027 vs Jul‑2027 deadline).
4. **Receiving corner** — do we need inbound e‑invoice → Purchase Invoice now, or send‑only for v1?
5. **PINT AE spec version** — confirm current published version + mandatory‑fields spec revision at build time (spec is recent/evolving).
6. **Print format & Arabic** — bilingual invoice print format needed?

---

## 7. Recommended plan of work

| Phase | Deliverable | Depends on |
|---|---|---|
| 0 | Fork `oman_compliance` structure → `uae_compliance` skeleton (doctypes, hooks, settings, logs, queue, webhook) | — |
| 1 | `pint_ae_builder.py` — PINT AE UBL 2.1 (AED 2dp, UAE_TRN, 51 mandatory fields) + Generic adapter; validate against Pagero validator | PINT AE spec |
| 2 | `PageroAdapter` live transport + status callbacks; sandbox end‑to‑end | Pagero sandbox creds |
| 3 | TDD generation / FTA reporting confirmation; receiving corner; print formats; dashboard | ASP behaviour confirmed |
| 4 | Schematron validation, test suite (mirror Oman's 21 tests), pilot go‑live (voluntary phase from 1 Jul 2026) | — |

**Effort anchor:** because Oman already solved the same 5‑corner/ASP problem, Phase 0 is largely a rename; the real engineering is Phase 1 (PINT AE builder) and Phase 2 (Pagero adapter). This is a strong basis for the einvoicing quote pitstop requested.

---

## Sources
- UAE mandate, PINT AE, ASP / 5‑corner: [Avalara](https://www.avalara.com/blog/en/europe/2026/03/uae-e-invoicing-mandate-2026-readiness-asp-pint-ae.html), [ClearTax UAE](https://www.cleartax.com/ae/e-invoicing-uae), [KPMG](https://kpmg.com/us/en/taxnewsflash/news/2026/02/uae-technical-guidance-mandatory-e-invoicing-fields.html), [Grant Thornton UAE](https://www.grantthornton.ae/insights/articles2/e-invoicing-in-the-uae-legal-foundations-phased-rollout-and-strategic-implications/)
- Timeline / scope / penalties: [Hawksford](https://www.hawksford.com/insights-and-guides/uae-e-invoicing), [einvoicing.ae](https://einvoicing.ae/timeline-and-scope/), [RTCSuite](https://rtcsuite.com/e-invoicing-uae/)
- PINT AE technical spec & TDD: [Peppol PINT AE Billing](https://docs.peppol.eu/poac/ae/v1.0.1/pint-ae/bis/), [Peppol PINT AE TDD](https://docs.peppol.eu/tdd/ae/v1.0.1/pint-ae-tdd/), [OSForBiz PINT‑AE](https://osforbiz.com/peppol-pint-ae)
- Pagero: [Pagero Connectivity Toolkit](https://pagero.github.io/)
- FTA portal: [tax.gov.ae](https://tax.gov.ae/)
- Internal references: `oman_compliance` (frappe-bench-oman), `ksa_compliance` (frappe-bench-15-qcs)
