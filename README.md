# DistrictSignal

[![DistrictSignal CI](https://github.com/FrannyBrave/districtsignal-ai/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FrannyBrave/districtsignal-ai/actions/workflows/ci.yml)
[![Tests](https://img.shields.io/badge/tests-146%20passed-2ea44f)](https://github.com/FrannyBrave/districtsignal-ai/actions/workflows/ci.yml)
[![License: Portfolio Review](https://img.shields.io/badge/license-portfolio%20review-lightgrey)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Claude API](https://img.shields.io/badge/Claude-API-c4a484)](https://docs.anthropic.com/)
[![n8n](https://img.shields.io/badge/n8n-workflow-EA4B71?logo=n8n&logoColor=white)](n8n/districtsignal-signal-intake.json)
[![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)](Dockerfile)

Public school-district documents name a purchase long before a rep hears about it, and retyping them into the CRM creates duplicate companies. DistrictSignal extracts the buying signal, matches it to the HubSpot account, scores it, enriches K-12 buyer personas, and prepares the company, note, and task. A rep approves every write. HubSpot changes only after that approval.

**[Live demo -> districtsignal-ai.streamlit.app](https://districtsignal-ai.streamlit.app)**

Runs on synthetic K-12 districts with recorded Claude extractions and HubSpot results from a developer test account. The backend API is strictly read-only, and the CRM Action Center includes an interactive browser sandbox so visitors can test approvals, rejections, and simulated HubSpot execution safely with zero live writes.

[![Live demo walkthrough: the GTM dashboard ranks synthetic districts, the view scrolls through buying signals, Account and Signal Intelligence opens Lakeshore County Schools with its score breakdown, then the CRM approval queue and integration monitoring](docs/demo/districtsignal-demo.gif)](https://districtsignal-ai.streamlit.app)

| GTM Intelligence Dashboard | Account & Signal Intelligence |
|---|---|
| ![GTM Intelligence Dashboard: synthetic districts ranked by score, with buying signals and actions awaiting approval](docs/screenshots/1-gtm-dashboard.png) | ![Account and signal intelligence: score breakdown, evidence quote, and HubSpot match for one district](docs/screenshots/2-account-signal-intelligence.png) |
| **CRM Action Center** | **Integration & Monitoring** |
| ![CRM Action Center: the queue of HubSpot companies, notes, and tasks waiting for a person to approve or reject](docs/screenshots/3-crm-action-center.png) | ![Integration and monitoring: HubSpot latency, Claude cost, workflow runs, and webhook deliveries](docs/screenshots/4-integration-monitoring.png) |

## Why I built this

The hardest CRM problems are rarely about missing dashboards. They happen upstream when buying signals sit buried in public RFPs, board minutes, and grant announcements, where manual entry creates duplicate accounts and unchecked AI workflows push noisy or unverified records straight into HubSpot. I built DistrictSignal to show how AI extraction and CRM operations work together when data reliability comes first: verbatim quotes tied back to source documents, deterministic deduplication and scoring rules, and a human approval queue that keeps revenue teams in control of every write.

## Who it is for

K-12 EdTech revenue teams, RevOps analysts, and sales operations teams. The reference set is synthetic K-12 material: an RFP on a procurement portal, a budget line in board minutes, and a state grant award. The pattern applies wherever buying signals live in documents rather than inbound form fills: match to the CRM account, score relevance and urgency, enrich likely buyer personas, and assign follow-up before the deadline.

## Key decision

I made every HubSpot write wait for a rep's approval and kept scoring and deduplication rule-based instead of letting the model decide. It's slower than auto-syncing, but one duplicate or wrong account in the CRM costs a revenue team more trust than a few extra clicks.

## What you get

1. Structured buying signals extracted from documents with verbatim source quotes.
2. Each signal matched to a district account (ID, domain, normalized name+state, fuzzy match).
3. Transparent 0-100 scoring across Relevance (0-40), Urgency (0-30), and Opportunity Fit (0-30), with Hot (70+), Warm (45-69), and Cold (<45 or off-target) tiers.
4. Explainable ML qualification probability (L2-regularized Logistic Regression trained via IRLS on synthetic K-12 pipeline outcomes) with exact additive log-odds & percentage-point feature attributions so sellers see *why* each action is recommended.
5. Deterministic K-12 GTM enrichment (district size segment, estimated EdTech budget band, likely buying committee titles, and fiscal cycle).
6. Exact HubSpot company, note, and task payloads frozen for human review — including predictive probability and top feature drivers inside the draft note.
7. An interactive approval queue (and safe browser sandbox in the hosted demo) that blocks duplicate writes.

## Human approval

Three controls sit on the path to HubSpot:

- **Signed webhooks.** An automation such as n8n can submit a signal only with a valid HMAC-SHA256 signature over `timestamp.body` (`X-DistrictSignal-Timestamp` and `X-DistrictSignal-Signature`). Stale deliveries (default window 5 minutes), bodies over 64 KB, and repeats of the same `event_id` are rejected. A repeat returns the stored result.
- **A person approves the write.** Planning stores each company, note, and task as `pending_approval` with the payload frozen. Execute sends only approved actions, in dependency order, and only when `HUBSPOT_ALLOW_WRITES=true`.
- **Duplicates stay one record.** The same account, document, or signal is kept once. Planning the same follow-up again does not create a second company, note, or task. A POST that may have reached HubSpot is reconciled by domain, or by a `DSREF` token in the note or task, before any retry.

## Architecture

```mermaid
flowchart LR
  subgraph Sources
    D[Public documents<br/>RFPs, board minutes, grants]
    N[n8n workflow<br/>HMAC-signed]
  end
  D -->|POST /signals/process| X[Claude extraction<br/>structured outputs, budget cap]
  N -->|POST /webhooks/signals| W[Webhook<br/>signature, replay window, event_id]
  X --> M[Match district to account<br/>ID, domain, name+state, fuzzy]
  W --> M
  M --> S[Score & enrich<br/>relevance, urgency, fit, buyer personas]
  S --> R[Route<br/>owner, priority, due date]
  R -->|POST /crm/plan| Q[(crm_actions<br/>pending_approval)]
  Q -->|human approve / reject| Q
  Q -->|POST /crm/execute| H[HubSpot<br/>company, note, task]
  H -.->|ambiguous write| C[Reconcile by domain or<br/>DSREF token before any retry]
  DB[(SQLite: districts, signals, scores,<br/>actions, runs, api_calls, webhooks)] --- UI[Streamlit console<br/>4 views + interactive demo sandbox]
```

| Layer | What it does |
|---|---|
| **Claude extraction** (`app/integrations/claude`) | Official `anthropic` SDK, structured outputs from a Pydantic schema, model `claude-sonnet-5-5`. Every claim requires a verbatim evidence quote, and the system prompt treats document text strictly as untrusted data to resist prompt injection. Worst-case cost is checked against `CLAUDE_RUN_BUDGET_USD` (default $0.50) before calling. |
| **Matching, scoring & enrichment** (`app/services`) | District ID, domain, name + state, then fuzzy name + state at 0.92. Relevance 0-40, urgency 0-30, fit 0-30, each with an explanation. Hot is 70+, warm is 45-69, off-target signals are capped at cold. `enrichment.py` derives K-12 size bands, budget benchmarks, and buying-committee titles. |
| **Routing and CRM sync** | Rules set the action, owner, priority, and due date. Execute follows approval order: company, then note and task. |
| **HubSpot client** (`app/integrations/hubspot`) | CRM API `2026-09` (`HUBSPOT_API_VERSION`). Typed errors, bounded retries. A 429 or idempotent 5xx can retry; a 403 does not. Calls log method, path with record IDs stripped, status, and latency. |
| **Monitoring** | `GET /monitoring/summary`: workflow runs, per-endpoint HubSpot latency (avg and p95), errors and retries, Claude tokens and cost, webhook deliveries, failures, plus operational charts in the UI. |
| **UI & Demo Sandbox** (`ui/`) | Streamlit with four views (GTM Dashboard, Account & Signal Intelligence, CRM Action Center, Integration & Monitoring). In `DEMO_MODE=true`, the backend API stays strictly read-only (403 on all writes) while `ui/sandbox.py` gives each visitor an isolated in-session sandbox to test approvals and simulated execution. |

API reference, routing table, and error codes: [docs/architecture.md](docs/architecture.md).

## Evaluation and tests

| Kind | What it covers |
|---|---|
| Live-verified | One approved run against Claude, and HubSpot writes on a developer test account, checked afterwards with read-only GETs. The n8n workflow was run locally with the n8n CLI. |
| Tests and CI | `pytest`: **146 passed**. [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs Ruff, pytest, the offline Claude extraction & quote-grounding gate (`scripts/eval_extraction.py --check-gates`), `pip-audit --strict`, and the concurrent webhook load gate on push and pull request. |
| Recorded demo | The public demo replays `data/demo/demo_snapshot.sql`: extraction output, HubSpot object IDs, and latencies from those live runs. Owner and reviewer IDs are pseudonymized. |
| Business impact | None claimed. Districts, documents, and dollar values are synthetic. |

**Claude extraction & quote grounding (reproducible offline via [`scripts/eval_extraction.py`](scripts/eval_extraction.py) and [`evals/ground_truth.json`](evals/ground_truth.json))**

- Model `claude-sonnet-5-5` (recorded run 2026-12-04): 5 documents produced 6 signals (5 stored, 1 duplicate).
- **54/54 structured fields** match `evals/ground_truth.json` (signal type, district, state, reference ID, product categories, dollar value, deadline, funding source, and duplicate flag). A vague "Q1 2027" is stored with `deadline: null`.
- **6/6 verbatim evidence quotes** verified as exact substrings of their source documents in `data/synthetic/documents.json`.
- 8,331 input tokens and 1,343 output tokens. Cost **$0.0301** (snapshot total $0.030092) against a $0.50 cap. Per-document latency in the snapshot is 2.3-3.3 s.
- An off-target food-services RFP that scored warm is capped at cold.

**HubSpot (developer test account, each write authorized)**

| Check | Result |
|---|---|
| Reads | List, pagination, get, and 404 match HubSpot's responses. An invalid token returns 502 `hubspot_auth_failed`. The token does not appear in logs. |
| Approval enforced | Execute while proposals were still pending sent no writes. |
| Missing scope | The first write attempt returned `403 MISSING_SCOPES`. That status is not retried. A search confirmed nothing was created. |
| Create | Company `376965617396`, note `433882707650`, and task `433880662742`, associated, with an owner, `HIGH` priority, and a due date. A later authorized update set blank country and owner fields and left every other property unchanged. |
| Duplicates | Re-plan recreated none of the proposals. Re-execute sent no further requests. Domain search finds the company. A `DSREF` token search finds the note and task. |
| Scopes | `crm.objects.companies.read` and `crm.objects.companies.write`. |

**n8n (local CLI)**

The workflow in `n8n/districtsignal-signal-intake.json` was imported and executed twice against a scratch copy of the database. The first run was accepted, the signal ingested, and actions planned. The second run was the same event: one event, one signal, no new actions. HubSpot saw GETs only. That run exposed a monitoring bug (the call recorder blocked on an open request transaction). It is fixed, and `test_recorder_never_blocks_on_a_busy_database_and_loses_nothing` covers it.

**Webhook load (in-process, saved in [`docs/benchmarks/webhook_load_test.json`](docs/benchmarks/webhook_load_test.json))**

200 signed requests, concurrency 25, 25% duplicate `event_id`s, 10% invalid signatures:

- **582.4 req/s** in 0.343 s. **0** transport errors and **0** 5xx (`180` x 200, `20` x 401).
- Latency: avg 40.0 ms, p50 41.2 ms, p95 55.7 ms, p99 56.9 ms.
- Idempotency: **130/130** unique events stored (`webhook_events`, `documents`, and `signals`), **50/50** duplicates returned as replays.

The same gate runs in CI via `scripts/load_test_webhooks.py --in-process --check-gates`.

## Setup

Python 3.11 or newer (`requires-python` in `pyproject.toml`). GitHub Actions and the Docker image both use Python 3.12.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
python scripts/eval_extraction.py --check-gates
python scripts/load_test_webhooks.py --in-process --total-requests 200 --concurrency 25 --check-gates
```

**Docker.** The image listens on port 8010 (`uvicorn app.main:app`). `DEMO_MODE` defaults to true, and HubSpot writes and Claude extraction default to off.

```bash
docker build -t districtsignal-ai .
docker run -p 8010:8010 districtsignal-ai          # /health and /docs on port 8010
docker compose up --build                          # API on :8010, Streamlit on :8501
```

**Local demo (no credentials, no cost).** With `DISTRICTSIGNAL_API_URL` unset, the UI runs the API in-process in demo mode with the interactive browser sandbox:

```bash
streamlit run ui/streamlit_app.py
```

**Live mode (your own HubSpot developer test account).** Settings load from `.env` in the working directory.

```bash
cp .env.example .env
# Fill HUBSPOT_ACCESS_TOKEN, ADMIN_API_KEY, WEBHOOK_SECRET, and optionally ROUTING_DEFAULT_OWNER_ID.
uvicorn app.main:app --port 8010
DISTRICTSIGNAL_API_URL=http://localhost:8010 DISTRICTSIGNAL_ADMIN_API_KEY=... streamlit run ui/streamlit_app.py
```

- CRM writes also need `HUBSPOT_ALLOW_WRITES=true`.
- Paid Claude calls also need `CLAUDE_EXTRACTION_ENABLED=true` and `ANTHROPIC_API_KEY`.

**n8n.** The workflow reads `DISTRICTSIGNAL_BASE_URL`, `DISTRICTSIGNAL_WEBHOOK_SECRET`, and `DISTRICTSIGNAL_ADMIN_API_KEY`. n8n blocks environment access in code nodes unless `N8N_BLOCK_ENV_ACCESS_IN_NODE=false`.

```bash
export N8N_BLOCK_ENV_ACCESS_IN_NODE=false \
  DISTRICTSIGNAL_BASE_URL=http://127.0.0.1:8010 \
  DISTRICTSIGNAL_WEBHOOK_SECRET=... \
  DISTRICTSIGNAL_ADMIN_API_KEY=...
npx n8n import:workflow --input=n8n/districtsignal-signal-intake.json
npx n8n execute --id=<imported workflow id>      # or open the editor with npx n8n
```

**Hosted demo.** [districtsignal-ai.streamlit.app](https://districtsignal-ai.streamlit.app) runs `ui/streamlit_app.py` with no secrets. To rebuild the recorded snapshot from a local database, run `python scripts/build_demo_snapshot.py`.

## Known limitations

- **Synthetic data only.** There is no live scraper of district procurement portals. Enrichment attributes (size band, budget benchmarks, buying committee) are deterministically derived from synthetic district attributes. A signal stores one deadline, so a secondary date such as a questions deadline is dropped.
- **Single-node auth.** Storage is SQLite. API access is one shared admin key. There are no user accounts or role-based approvals.
- **Partial monitoring history.** The demo's HubSpot metrics were rebuilt from the server log of the live write session. The first 403 and the later direct owner/country update are not in that log.
- **n8n is local.** The workflow was run with the n8n CLI on one machine. It has not been tested on a hosted n8n instance. Approval and execution stay manual.
- **Single-node load.** Inbound webhook concurrency is benchmarked in-process against SQLite WAL (200 requests, concurrency 25). Live HubSpot rate limits and multi-node scaling are not benchmarked.

## License

Copyright (c) 2026 Francesca Djoufack (GitHub: [FrannyBrave](https://github.com/FrannyBrave)). All rights reserved.

This repository is shared publicly for portfolio review, hiring evaluation, and educational inspection. See [LICENSE](LICENSE) for details.
