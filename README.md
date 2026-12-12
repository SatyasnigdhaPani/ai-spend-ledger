# AI spend ledger: why doesn't your tracker match the invoice?

Teams tag their LLM calls to see who spends what. Then the provider invoice arrives and the totals
disagree. This project imports the invoice and your tagged calls, splits the difference into causes,
charges every invoiced dollar to a team (or to "Unallocated"), and exports the invoice as
[FOCUS 1.5](https://focus.finops.org/docs/specification/v1-5/) rows.

Tracking LLM cost is not new. The part this project concentrates on is the reconciliation.

> The bundled data is **synthetic**, with errors planted on purpose. No real billing is included.

## What it reports

For the demo month of November 2026 the invoice is $223.50 and the tracker says $347.66.

| Cause | How it is known |
|---|---|
| Keys that never log | measured: key appears in provider usage, never in your logs |
| Calls logged twice | measured: repeated request ID |
| Cached tokens mispriced by the tracker | measured: tracker rate against the rate actually billed |
| Wrong tracker price list | measured: same, for non-cached tokens |
| Credits and refunds, non-token charges | measured: read from the invoice |
| Billed calls that timed out | **estimated**: timeouts × that key's average call cost, capped by the unexplained usage |
| Other unlogged calls | **estimated**: whatever unlogged usage is left on a logging key |
| Unexplained | the remainder, so causes always add up to the gap |

## How well it works

`python -m ledger.evaluate` generates 30 months with random error rates and compares the report with
the planted truth.

| Cause | Average true size | Average error |
|---|---|---|
| Cached-token mispricing | $140.69 | $0.06 |
| Untagged keys | $21.48 | $0.00 |
| Price list | $17.54 | $0.04 |
| Timeouts (estimated) | $4.46 | $0.66 |
| Other unlogged (estimated) | $5.11 | $0.66 |

0.71% of the planted dollars land in the wrong cause.

**Read this number carefully.** I wrote both the generator and the engine, so they share assumptions
about what can go wrong. It shows the causes can be separated when they behave as modelled. It says
nothing about accuracy on a real invoice.

## Run it

Needs Python 3.11+ and Node 24+. PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
cd web; npm install; npm run build; cd ..
.venv\Scripts\python -m uvicorn ledger.api:app --port 8000
```

Open http://localhost:8000. Demo data loads on first start. Tests: `.venv\Scripts\python -m pytest`.

With PostgreSQL and ClickHouse instead of SQLite and DuckDB: `docker compose up --build`.

## Design

```
provider usage API ─┐
provider cost API  ─┼─> usage, invoice, call rows ──> reconcile ──> FastAPI ──> React
your tagged calls  ─┘   (ClickHouse or DuckDB)        allocate
                        key owners, budgets
                        (PostgreSQL or SQLite)
```

* Billed rates are derived from the invoice (cost ÷ tokens), so the report does not rely on a
  hard-coded price list being right.
* Token types are normalised. OpenAI counts cached tokens inside input tokens; Anthropic reports
  them separately. Anthropic's cost report is in cents.
* Re-importing a window replaces it.
* Call events are not de-duplicated in storage, because duplicates are one of the findings.

## Tag your calls

```python
from ledger.sdk import Tracker, http_sink

tracker = Tracker(api_key_id="apikey_01...", sink=http_sink("http://localhost:8000"))
message = tracker.call(client.messages.create, team="Support", feature="ticket-replies",
                       model="claude-opus-5-5", max_tokens=1024,
                       messages=[{"role": "user", "content": "Summarise this ticket: ..."}])
```

## Real data

```powershell
$env:LEDGER_DEMO = "0"; $env:LEDGER_DATA = "data-real"
.venv\Scripts\python -m ledger.importer anthropic 2026-12-01 2026-12-12
```

Set `ANTHROPIC_ADMIN_KEY` or `OPENAI_ADMIN_KEY` first. An Anthropic Admin key needs a Console
organization. Keep keys out of the repository.

## Limits

* The provider connectors are written from the API reference and have only been tested against
  example responses, never a real organization. The format of OpenAI cost line items is assumed.
* Anthropic now calls the usage and cost endpoints used here legacy; moving to the Usage and Cost
  Analytics API is open work.
* The FOCUS export fills a subset of columns and has not been run through the FOCUS validator.
* PostgreSQL and ClickHouse are exercised by the CI workflow, not by the unit tests.
* Batch, fast and long-context price tiers and data-residency multipliers are not modelled.
* The wrapper cannot see the SDK's automatic retries and does not handle streaming.
* Reconciliation runs in Python over one month of rows. It is not built for very large volumes.
