# UAE Compliance

UAE VAT e-invoicing for ERPNext v15 (branch `main`) and v16 (branch `version-16`).

The UAE e-invoicing system (Ministerial Decisions No. 243 and 244 of 2025) uses the **Peppol 5-corner model**: invoices are written in **PINT AE** (UBL 2.1), exchanged through an **Accredited Service Provider (ASP)**, and reported by the ASP to the Federal Tax Authority (FTA). There is no direct ERP-to-FTA connection. This app turns ERPNext Sales Invoices into PINT AE e-invoices, sends them through your ASP, follows their status, and receives your suppliers' e-invoices.

| Phase | Who | ASP appointed by | Mandatory from |
|---|---|---|---|
| Pilot / voluntary | Selected taxpayers, volunteers | | 1 July 2026 |
| 1 | Revenue of AED 50 million or more | 30 October 2026 (extended from 31 July by the May 2026 amendment) | 1 January 2027 |
| 2 | Revenue below AED 50 million | 31 March 2027 | 1 July 2027 |
| Government | In-scope government entities | 31 March 2027 | 1 October 2027 |

Dates are from the Ministry of Finance announcements. Check the current decision text before relying on them.

Invoices follow **PINT AE 1.0.5**, mandatory from 3 December 2026. A reverse-charge invoice with a document discount gives the discount the 5% rate from that day (aligned-ibrp-ae-06); before it, 1.0.4 requires 0%.

Only **B2B and B2G** are in scope. B2C sales are not e-invoiced, and no QR code is required.

## What it does

**Sales e-invoices (outgoing)**
- Sales Invoice → Tax Invoice (380), or Commercial Invoice (480) when every line is out of scope.
- Credit notes (381 / 81) against an ERPNext invoice, with the FTA reason code (Article 61(1) cases A–E, or VD for a volume discount).
- Transaction-type flags (free zone, deemed supply, profit margin, summary, continuous supply, disclosed agent, e-commerce, export).
- **FTA-only documents** (PINT AE predefined participants): a deemed supply is reported with `0235:9900000097`, a buyer not subject to UAE e-invoicing with `0235:9900000098`, and an export to a buyer not on Peppol with `0235:9900000099` and the deliver-to address. These documents go to the FTA only, not to a buyer.
- **Self-billing**: a supplier's tax invoices issued by us under a self-billing agreement, as 389 / 261, from the Purchase Invoice.
- **Foreign currency**: an invoice in another currency also states its VAT, its total with VAT and each line in AED, at the invoice's exchange rate.
- Standard, zero-rated, exempt, out-of-scope and reverse-charge lines, with their reason and nature codes.
- Submit gate: an invoice that would fail PINT AE validation cannot be submitted, and the message names the rule (e.g. *IBR-143-AE*).
- Sending: on submit (*Live*), or hourly (*Batches*). Temporary failures are marked *Resend* and retried.
- A transmitted e-invoice cannot be cancelled. Reverse it with a credit note.

**Supplier e-invoices (incoming)**
- Fetched hourly from the ASP and stored as *UAE Incoming E-Invoice*, with the ASP and FTA status.
- Drafted as a Purchase Invoice, never submitted automatically:
  - supplier matched by Peppol ID, then TRN;
  - expense account from Item → Item Group → Brand → settings;
  - totals exactly as the supplier e-invoiced them.
- A supplier credit note becomes a return against the original bill. Anything unclear is marked *Needs Review*.

**Monitoring**
- **E-Invoicing** workspace:
  - dashboard and integration chart;
  - number cards for accepted, rejected, pending and failed e-invoices, credit notes, and incoming e-invoices to review;
  - Integration Details and Summary reports;
  - the **UAE E-Invoicing Readiness** report;
  - the E-Invoicing Sync page.
- Every ASP call is logged (*UAE Integration Log*); tokens and secrets are masked.
- **Alerts**: a Failed or Rejected e-invoice, or a supplier e-invoice needing review, notifies the users of the company's *Alert Role*, in the desk and by email.

## Requirements

- Frappe and ERPNext **v15** (branch `main`), or **v16.5x and later** (branch `version-16`)
- A contract with an FTA-accredited ASP, with sandbox credentials first, then production. Supported providers:
  - **Fynamics** (ASP ID 159905; implemented and tested live in the sandbox)
  - Flick Network and a generic REST ASP (adapters)
- The company's TRN, trade licence (number and issuing authority) and complete address

## Installation

```bash
cd ~/frappe-bench
bench get-app https://github.com/crenya/uae_compliance.git            # v15
bench get-app --branch version-16 https://github.com/crenya/uae_compliance.git  # v16
bench --site your-site install-app uae_compliance
bench --site your-site migrate
bench restart
```

On install and on every migrate, the app creates its custom fields (from `uae_compliance/uae_compliance/custom/*.json`) and the **E-Invoicing** workspace (Frappe 15; on Frappe 16 the sidebars below replace it).

On Frappe 16 the app has its own desk: a **UAE Compliance** tile on `/desk` and in the apps menu, and an icon rail with three sidebars, **UAE E-Invoicing** (the Overall Integration Dashboard first, then settings, invoices, e-invoices, sync and logs), **UAE E-Invoicing Reports** and **UAE E-Invoicing Setup**. The app opens on the Overall Integration Dashboard; there is no E-Invoicing workspace (Home) on Frappe 16. The tile, rail and sidebars are generated by `scripts/gen_desk.py`; edit its `SPEC` and run `python3 scripts/gen_desk.py` from the app folder, then migrate.

The scheduler must be running (`bench --site your-site enable-scheduler`). Every hour, the app uses it to:
- send pending e-invoices;
- poll statuses;
- fetch supplier e-invoices.

## Configuration

Work through these steps in the **sandbox** first.

### 1. Company

- **Tax ID**: the 15-digit TRN.
- **Company address** (*is your company address*): Address Line 1, City and **Emirate** (IBR-143-AE).

### 2. UAE E-Invoicing Settings (one Active record per company)

| Field | Value |
|---|---|
| Enabled | ✔ |
| TRN | 15 digits |
| Legal Registration Type / Number / Authority | Usually TL, the trade licence number, and its issuing authority, e.g. `DED`, `DMCC` or `IFZA` (IBR-172-AE) |
| Payee Account (IBAN) | The account buyers pay into. Required for credit transfer, payment means 30 (IBR-192-AE). |
| ASP Provider | Fynamics |
| Environment | Sandbox, later Production |
| ASP Base URL | Blank for Fynamics. The URL follows Environment. |
| Client ID / Client Secret | Fynamics OAuth credentials (BAO → Profile → OAuth Credentials) |
| Peppol Participant ID | `0235:` + the 10-digit TIN, i.e. the first 10 digits of the TRN. A full TRN is cut to its TIN. |
| Sync Mode | *Live* (send on submit) or *Batches* (hourly) |
| Alert Role | Who is alerted on failures (default *Accounts Manager*) |
| Fetch Incoming E-Invoices | ✔ to receive supplier e-invoices |
| Default Expense Account / Input VAT Account | Used for drafted Purchase Invoices |

Use **Verify Credentials** to test the login. Fynamics tokens are obtained with OAuth client credentials, stored encrypted, and refreshed automatically. Fynamics sends no webhooks, so statuses are polled.

### 3. Customers

- **Tax ID**: the buyer's 15-digit TRN.
- **Peppol ID**: only when it differs from `0235:<TIN>`. Leave it blank for an export buyer that is not on Peppol.
- **Not Subject to UAE E-Invoicing**: tick for a buyer outside the UAE e-invoicing rules. Its invoices are reported to the FTA only, and it needs no TRN or Peppol ID.
- **Legal Registration Type / Number / Authority** (IBR-101-AE).
- **Address**: for a UAE buyer, with its **Emirate**.

### 4. Suppliers

- **Tax ID** (TRN) and, if known, **Peppol ID**. Incoming e-invoices are matched on these. An unknown supplier leaves the e-invoice *Needs Review*, with a *Create Supplier* button.

### 5. Items

- **UAE Item Type**:
  - *G* goods need the **HS Code**;
  - *S* services: the **SAC Code** is optional (PINT AE 1.0.5);
  - *B* both need the **HS Code**; the SAC Code is optional.
- UOMs map to UN/ECE codes (Nos → C62, Kg → KGM, Hour → HUR, …). Other UOMs are sent as C62 unless their name is already a code.

### 6. Taxes

- Set **VAT Category** on the Item Tax Template: Standard (S), Zero Rated (Z), Exempt (E), Out of Scope (O) or Reverse Charge (AE). A line or the invoice can override it.
- Exempt lines need a **VAT Exemption Reason Code** (IBR-167-AE), one of `DL8.46.1` certain financial services, `DL8.46.2` residential units, `DL8.46.3` bare land, `DL8.46.4` local passenger transport. An invoice with only exempt / out-of-scope lines is sent as a 480 (credit note 81), as IBR-151-AE requires.
- Reverse-charge lines (domestic goods under Art. 48) need the **Reverse Charge Nature Code**, the goods type: `DL8.48.3.1` crude or refined oil, `DL8.48.3.2` natural gas, `DL8.48.3.3` pure hydrocarbons, `DL8.48.8.1` gold and diamonds, `DL8.48.8.2` electronic devices, `DL8.48.8.3` metal scrap (IBR-006/166-AE). The item also needs its **GTIN** as a barcode (IBR-174-AE), and the buyer its TRN.
- **Excise goods** (tobacco, energy drinks, sweetened drinks, e-smoking): set the **Excise Tax Account** in UAE E-Invoicing Settings. Add the excise row on that account, then the VAT row *On Previous Row Total*: VAT is charged on the price with excise (FDL Art. 34). PINT AE has no excise element, so the excise is reported as an *Excise Tax* charge on its line, inside the line amount. Without the setting, an excise row would be read as VAT; the gate stops that (IBR-190-AE, standard rate 5.00).
- **Mode of Payment → Payment Means Code** (UNTDID 4461, e.g. 10 cash, 30 credit transfer, 48 card). Default: 30.

### 7. Credit notes and exports

- **Credit note**: *Create → Return / Credit Note*. Choose the **Credit Note Reason Code**:
  - `DL8.61.1.A` supply cancelled
  - `DL8.61.1.B` tax treatment changed
  - `DL8.61.1.C` consideration altered
  - `DL8.61.1.D` goods or consideration returned
  - `DL8.61.1.E` tax charged in error
  - `VD` volume discount, which carries no reference to an original invoice
- **Export**: tick **Export** on the Sales Invoice. Give a shipping address (or a customer address) with street, city, region and country (IBR-152-AE).
- **Deemed supply** (a supply without consideration): tick **Deemed Supply** on the Sales Invoice. It is reported to the FTA only.
- **Foreign currency**: the Sales Invoice's exchange rate converts the AED amounts. It must be set (IBR-159-AE).

### 8. Advances

UAE Electronic Invoicing Guidelines V1.1, Appendix 5: a tax invoice is issued when the advance is received, and the final invoice covers only the balance.

1. **Advance received**: issue an ordinary Sales Invoice for the advance (e.g. 1,000 + VAT 50), and receive the payment against it. It is e-invoiced as a tax invoice (380) like any other.
2. **Final invoice**: invoice the full supply (e.g. 10,000) and add the advance under **Advance Deductions** (advance invoice and the amount without VAT).
   - The amount comes off as the additional discount, so ERPNext charges VAT on the balance only (9,000 + VAT 450 = 9,450 due).
   - The e-invoice reports the advance as an *Advance payment adjustment* allowance, quotes the advance invoice (IBT-025/026) and notes it. No PrepaidAmount is used.
   - In the books, revenue is 1,000 + 9,000 and VAT 50 + 450, with no VAT counted twice.
3. Checks before submit:
   - the advance invoice is submitted, of the same customer and company, and e-invoiced;
   - it is not deducted beyond its amount;
   - the final invoice has a single VAT category;
   - credit notes cannot deduct advances.

Do not take advances as a Payment Entry with *Advance Taxes and Charges*. ERPNext does not reverse that VAT on the final invoice, so the VAT would be counted twice.

### 9. Self-billing

MoF E-Invoicing Guidelines 10.3: under an agreement with a VAT-registered supplier, the buyer issues the supplier's tax invoices. The specification is PINT AE-SB (`selfbilling-1@ae-1`); it has the same rules as billing, with types 389 (self-billed tax invoice) and 261 (self-billed tax credit note).

1. On the **Supplier**:
   - tick **Self-Billing Agreement**;
   - fill in the TRN, Peppol ID if different, and Legal Registration Type / Number / Authority;
   - add an address with its emirate;
   - add a **Bank Account** with the IBAN. The supplier is the payee (IBR-192-AE).
2. Submit the **Purchase Invoice** as usual. It is e-invoiced by us: the supplier is the seller and our company the buyer.
   - It goes through the same gate, record (*UAE Sales Invoice Additional Fields*, Invoice Type *Purchase Invoice*), sending and status flow as a Sales Invoice.
   - The Purchase Invoice shows the badge *UAE E-Invoice Status (self-billed)*.
3. A **return** (debit note in ERPNext) becomes a self-billed credit note (261) against the original. Choose the **Credit Note Reason Code**.
4. Out-of-scope or exempt-only supplies cannot be self-billed: there is no self-billed commercial invoice.

Fynamics lists our own self-billed documents in our inbox as *SELF_BILLING*. They are linked to their Purchase Invoice, not drafted again.

### 10. Tax Group transactions (Ministerial Decision 197/2026)

Business transactions between members of the same VAT Tax Group are **Excluded Transactions for 24 months from 1 January 2027** (to 31 December 2028), and are not e-invoiced.

- Tick **Member of our VAT Tax Group** on the Customer (and on the Supplier, for self-billing). A party with the company's own TRN is treated as a member too: a Tax Group is registered as a single Taxable Person (FDL Art. 1, 14).
- Such an invoice dated inside the window skips the e-invoicing rules and is not sent. The invoice shows *UAE E-Invoice Status: Excluded (Tax Group)*.
- From 1 January 2029 these transactions are e-invoiced again, with no change needed.

### 11. Check before go-live

- Run the **UAE E-Invoicing Readiness** report. It lists everything that would stop the company's e-invoices:
  - settings, credentials and scheduler;
  - the company address;
  - customers without a TRN, Peppol ID or emirate;
  - goods and items of type Both without an HS code.
- Go live when the report is empty, apart from the Environment row you are about to change.
- Send one invoice, one credit note and one export in the sandbox. Follow them under *E-Invoices*.

## Going live (sandbox → production)

Fynamics production process (Fynamics UAE Production Readiness Checklist):

1. **Client, in EmaraTax:** nominate Fynamics as the ASP, **ASP ID 159905**.
2. **Send Fynamics the BAO details:**
   - admin name, email and phone;
   - company name, TRN, and address with ZIP;
   - tentative start date.

   Or reply *Use sandbox details*.
3. **Fynamics** provisions the production account within one business day.
4. **In the production BAO (https://uae.fynamicstax.com/bao):**
   - log in and review the plan;
   - add the company's **VAT (TRN)**;
   - take the production OAuth Client ID / Secret.
5. **UAE E-Invoicing Settings:**
   - Environment = **Production**, with ASP Base URL blank;
   - production Client ID / Secret.
6. **Replace any sandbox placeholders**, such as a test trade-licence authority or IBAN, with the real values.
7. Rotate any credentials that were shared during testing.
8. Run **UAE E-Invoicing Readiness**. It must be empty.
9. Send one low-value invoice and confirm that it is *Accepted*.
10. Make sure the scheduler is running, and that the **Alert Role** has users with working email (an outgoing Email Account is set up).

The rate limit is 300 requests per minute per IP. Invoices are sent one at a time, well below it.

## Daily operation

**E-invoice statuses** (on the Sales Invoice and its *UAE Sales Invoice Additional Fields* record)

| Status | Meaning | Action |
|---|---|---|
| Ready For Batch | Waiting for the next batch | none, or **Submit to ASP** |
| Submitted | Validated by the ASP, being delivered / reported | none |
| Accepted | Delivered and reported to the FTA | none |
| Resend | Temporary failure, retried in the next batch | none |
| Failed / Rejected | Needs a person; the alert says why | fix the data, then **Fix Rejection** on the e-invoice record (creates a new attempt), or reverse with a credit note |

**Incoming statuses**
- Received → Draft Created or **Needs Review** → **Processed** (the Purchase Invoice is submitted). The Purchase Invoice shows the badge *Supplier E-Invoice: <status>*.
- Cancelling or deleting the draft sets the record back to Received, so it can be drafted again.
- *ASP Status* and *FTA Reporting (C5)* show the supplier e-invoice's own status.

**Before submitting:** *UAE E-Invoicing → Validate with ASP* on a draft Sales Invoice (or on an e-invoice record waiting to be sent) runs our own checks, then the ASP's full PINT AE / FTA validation, and lists every error at once. Nothing is stored or sent.

**Sending twice is safe.** If an invoice reaches the ASP but the reply is lost (a timeout), the retry is answered "Invoice number already exists"; the record then takes over the original document's id and status (e.g. Accepted) instead of turning Rejected.

**ASP Print** (on an Accepted invoice) opens the ASP's PDF, in the print template set as default on its portal.

To run the batch now, use the **E-Invoicing Sync** page.

## Known limitations

Checked against PINT AE (PDK 1.4.4) and the Fynamics UAE sandbox on 11 October 2026.

| Topic | Status |
|---|---|
| **Debit notes, prepayment invoices** | Not part of PINT AE (only types 380/480 and 381/81). Advances are handled as below, under *Advances*. |
| **B2C, QR code** | Out of scope of the UAE mandate. |

## Development

```bash
bench --site test-site run-tests --app uae_compliance
```

Format and lint only the files you change (`pre-commit run --files <files>`): the repository is not formatted as a whole.

Tests cover the builder, the submit gate, ASP transport, retries, credit notes, exports, incoming e-invoices, reports, the workspace and alerts. Several cases use documents that Fynamics accepted live. See `docs/VERIFICATION.md` for the runtime verification log and `docs/UAE_EINVOICING_STUDY.md` for the mandate study.

## License

MIT
