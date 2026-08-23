# UAE Compliance

UAE FTA e-invoicing for ERPNext v15: generates **PINT AE (UBL 2.1)** documents from Sales Invoices / Credit Notes and transmits them through an **Accredited Service Provider** (Peppol 5-corner model). Follows the `ksa_compliance` standard design (per-company settings, Sales Invoice Additional Fields with `is_latest`, batch/live sync, integration & webhook logs, workspace/dashboard/reports).

## Features
- `UAE E-Invoicing Settings` per company: TRN, Peppol participant ID, ASP provider (**Flick Network** / Generic), OAuth or API key, Live or Batches sync, webhook registration.
- On Sales Invoice submit: PINT AE rule validation (IBR-style messages), `UAE Sales Invoice Additional Fields` record with the XML (XSD-valid Invoice / CreditNote), buyer snapshot, transaction-type code.
- Status machine `Ready For Batch → Submitted → Accepted / Accepted with warnings / Rejected / Resend / Failed`, mirrored onto the Sales Invoice; transmitted invoices cannot be cancelled.
- Hourly batch submission + status polling (`hourly_long`), "Submit to ASP" / "Fix Rejection" buttons, authenticated webhook (`/api/method/uae_compliance.einvoice.webhook.asp_webhook`).
- Workspace **UAE E-Invoicing** with integration chart, number cards, reports and the E-Invoicing Sync page.

## Install
```bash
bench get-app uae_compliance
bench --site <site> install-app uae_compliance
```
Custom fields are installed from `uae_compliance/uae_compliance/custom/*.json` on install/migrate.

## Tests
```bash
bench --site <dev-site> run-tests --app uae_compliance
```
See `docs/VERIFICATION.md` for the runtime verification log and `docs/superpowers/specs/` for the design.

## License
MIT
