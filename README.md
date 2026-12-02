# Freight Audit Agent

Freight Audit Agent helps teams review carrier invoices before payment. It reads CSV and Excel files, flags potential billing issues, and creates an Excel report for follow-up.

## Build status

**Local pilot tested. Private staging is pending.** The public GitHub repository provides the core audit engine, the configured carrier examples, and the local Streamlit interface. The newer pilot release candidate (`37894da`) was tested separately and is still on a local branch. It adds automatic invoice recognition, a simpler results screen, and browser-bound report downloads for the HTTPS pilot.

| Verification | Result |
| --- | --- |
| Full release candidate regression | 2,550 tests passed in the development workspace |
| Clean checkout | 2,548 passed and 2 skipped because the private demo workbook was absent |
| Local HTTPS browser pilot | Invoice upload, audit execution, and Excel download verified |
| Private staging | Reverse proxy and deployment acceptance pending |

In one pilot run, the app processed **460 invoice lines** and flagged **5 potential duplicate charges**. All 460 lines had partial validation because supporting evidence was unavailable for that run.

## How it works

1. **Upload an invoice.** The local browser interface accepts CSV and Excel files. The current GitHub checkout uses a configured carrier profile. In the newer pilot, users can upload an invoice first and enter the carrier name.
2. **Identify the invoice fields.** The newer pilot looks for recognized tracking or waybill and billed-total headings. It can locate the header row and worksheet automatically. If it finds competing matches or cannot identify both required fields, it asks for a clearer file.
3. **Run the checks.** The engine reviews invoice lines for potential duplicates, credits, reversals, and adjustments. Configured carrier workflows can also check rates, weight, contract pricing, delivery, surcharges, and taxes when the relevant evidence is available. The new automatic recognition flow currently runs invoice-only checks.
4. **Review the results and download the report.** The pilot browser shows the number of lines audited, the payment treatment, and whether validation is incomplete. The Excel report includes an audit summary, findings, invoice data, and payment decisions by line. The engine also writes a local audit run log.

Swiftline, Corvant, and Northbridge Express are **fictional demo carriers**. They illustrate how profiles and mappings work. Additional configured carriers can be added using the instructions in [Adding a carrier](docs/adding_a_carrier.md).

## Run the GitHub version locally

Use Python 3.12. On macOS or Linux:

```bash
git clone https://github.com/Sobishi/freight-audit-agent.git
cd freight-audit-agent
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### Run the included demo invoice

```bash
python main.py tests/fixtures/carriers/swiftline_invoice.csv \
  --carrier swiftline --output pilot_audit.xlsx
```

This processes the included Swiftline CSV and writes the report to `pilot_audit.xlsx`. Run `python main.py --help` for the full list of inputs and options.

### Open the local browser interface

```bash
mkdir -p "$HOME/.freight_audit_agent/workspaces"
python -m streamlit run web/app.py --server.address 127.0.0.1
```

Open the local URL printed in the terminal. Select a demo carrier and upload its matching invoice. For example, use **Swiftline** with `tests/fixtures/carriers/swiftline_invoice.csv`.

### Run the tests

```bash
python -m pytest tests/ -q --tb=short
```

The test total depends on the revision and the available fixtures. The private workbook is excluded from Git.

## How to use the results

- Treat potential duplicates and exposure as amounts to investigate before making a claim.
- Read payment treatment together with decision completeness. A line marked **Proceed** with **Partial** validation still requires review before payment.
- Supply the applicable rate cards, contract terms, and other evidence before drawing conclusions about carrier charges. The application supports payment review and does not execute payments.

See [Rule IDs and run logs](docs/rule_ids_and_run_logs.md) for details on audit rules and local run records.
