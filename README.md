# DistrictSignal

[![DistrictSignal CI](https://github.com/FrannyBrave/districtsignal-ai/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FrannyBrave/districtsignal-ai/actions/workflows/ci.yml)
[![Tests](https://img.shields.io/badge/tests-140%20passed-2ea44f)](https://github.com/FrannyBrave/districtsignal-ai/actions/workflows/ci.yml)
[![License: view-only, all rights reserved](https://img.shields.io/badge/license-view--only%20%7C%20all%20rights%20reserved-lightgrey)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Claude API](https://img.shields.io/badge/Claude-API-c4a484)](https://docs.anthropic.com/)
[![n8n](https://img.shields.io/badge/n8n-workflow-EA4B71?logo=n8n&logoColor=white)](n8n/districtsignal-signal-intake.json)
[![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)](Dockerfile)

Public school-district documents name a purchase long before a rep hears about it, and retyping them into the CRM creates duplicate companies. DistrictSignal extracts the buying signal, matches it to the HubSpot account, scores it, and prepares the company, note, and task. A rep approves every write. HubSpot changes only after that approval.

**[Live demo → districtsignal-ai.streamlit.app](https://districtsignal-ai.streamlit.app)**

Read-only, on synthetic districts. Claude extractions and HubSpot results are recorded from a developer test account. No credentials. No client results.

[![Live demo walkthrough: the GTM dashboard ranks synthetic districts, the view scrolls through buying signals, Account and Signal Intelligence opens Lakeshore County Schools with its score breakdown, then the CRM approval queue and integration monitoring](docs/demo/districtsignal-demo.gif)](https://districtsignal-ai.streamlit.app)

| GTM Intelligence Dashboard | Account & Signal Intelligence |
|---|---|
| ![GTM Intelligence Dashboard: synthetic districts ranked by score, with buying signals and actions awaiting approval](docs/screenshots/1-gtm-dashboard.png) | ![Account and signal intelligence: score breakdown, evidence quote, and HubSpot match for one district](docs/screenshots/2-account-signal-intelligence.png) |
| **CRM Action Center** | **Integration & Monitoring** |
| ![CRM Action Center: the queue of HubSpot companies, notes, and tasks waiting for a person to approve or reject](docs/screenshots/3-crm-action-center.png) | ![Integration and monitoring: HubSpot latency, Claude cost, workflow runs, and webhook deliveries](docs/screenshots/4-integration-monitoring.png) |

## Who it is for

Revenue teams, RevOps, and HubSpot agencies. The reference set is synthetic K-12 material: an RFP on a procurement portal, a budget line in board minutes, a state grant award. The job is the same wherever the buying signal lives in a document rather than a form fill: match it to the CRM account, judge whether it matters, and assign a follow-up before the deadline.

## What you get

1. Structured buying signals extracted from documents.
2. Each signal matched to a district account.
3. A score for relevance, urgency, and fit, with a line-by-line explanation.
4. An owner, priority, and due date.
5. The exact HubSpot company, note, and task that would be created.
6. A queue that waits for a person to approve or reject each write.

## Human approval

Three controls sit on the path to HubSpot:

- **Signed webhooks.** An automation such as n8n can submit a signal only with a valid HMAC-SHA256 signature over `timestamp.body` (`X-DistrictSignal-Timestamp` and `X-DistrictSignal-Signature`). Stale deliveries (default window 5 minutes), bodies over 64 KB, and repeats of the same `event_id` are rejected. A repeat returns the stored result.
- **A person approves the write.** Planning stores each company, note, and task as `pending_approval` with the payload frozen. Execute sends only approved actions, in dependency order, and only when `HUBSPOT_ALLOW_WRITES=true`.
- **Duplicates stay one record.** The same account, document, or signal is kept once. Planning the same follow-up again does not create a second company, note, or task. A POST that may have reached HubSpot is reconciled by domain, or by a `DSREF` token in the note or task, before any retry.

Point the app at the documents a team already watches and at a HubSpot sandbox or developer test account. Reps approve or reject in the queue. This repository is that loop on synthetic documents.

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
  M --> S[Score<br/>relevance, urgency, fit to tier]
  S --> R[Route<br/>owner, priority, due date]
  R -->|POST /crm/plan| Q[(crm_actions<br/>pending_approval)]
  Q -->|human approve / reject| Q
  Q -->|POST /crm/execute| H[HubSpot<br/>company, note, task]
  H -.->|ambiguous write| C[Reconcile by domain or<br/>DSREF token before any retry]
  DB[(SQLite: districts, signals, scores,<br/>actions, runs, api_calls, webhooks)] --- UI[Streamlit console<br/>4 views, API client only]
```

| Layer | What it does |
|---|---|
| **Claude extraction** (`app/integrations/claude`) | Official `anthropic` SDK, structured outputs from a Pydantic schema, model `claude-sonnet-5-5`. Every claim needs a verbatim evidence quote. The worst-case cost of a call is checked against the run budget (`CLAUDE_RUN_BUDGET_USD`, default $0.50) before the call. Duplicate document text is not sent again. |
| **Matching and scoring** (`app/services`) | District ID, then domain, then name + state, then fuzzy name + state at 0.92. Relevance 0–40, urgency 0–30, fit 0–30, each with an explanation. Hot is 70 and above, warm is 45 and above. Off-target signals are capped at cold and produce no CRM activity. |
| **Routing and CRM sync** | Rules set the action, owner, priority, and due date. Execute follows approval order: company, then note and task. |
| **HubSpot client** (`app/integrations/hubspot`) | CRM API `2026-09` (`HUBSPOT_API_VERSION`). Typed errors, bounded retries. A 429 or an idempotent 5xx can retry; a 403 does not. Calls log method, path with record IDs stripped, status, and latency. |
| **Monitoring** | `GET /monitoring/summary`: workflow runs, per-endpoint HubSpot latency (avg and p95), errors and retries, Claude tokens and cost, webhook deliveries, failures. |
| **UI** (`ui/`) | Streamlit, four views: GTM Dashboard, Account & Signal Intelligence, CRM Action Center, Integration & Monitoring. The UI only calls the API. |
| **Public demo mode** | `DEMO_MODE=true` clears every credential and live switch, rebuilds a temp database from `data/demo/demo_snapshot.sql`, and returns 403 for any non-GET request. |

API reference, routing table, and error codes: [docs/architecture.md](docs/architecture.md).

## Evaluation and tests

| Kind | What it covers |
|---|---|
| Live-verified | One approved run against Claude, and HubSpot writes on a developer test account, checked afterwards with read-only GETs. The n8n workflow was run locally with the n8n CLI. |
| Tests and CI | `pytest`: **140 passed**. [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs Ruff, that suite, `pip-audit --strict`, and the concurrent webhook load gate on push and pull request. HubSpot and Claude are fakes, so CI makes no network calls and spends nothing. |
| Recorded demo | The public demo replays `data/demo/demo_snapshot.sql`: extraction output, HubSpot object IDs, and latencies from those live runs. It makes no calls. Owner and reviewer IDs in the snapshot are pseudonymized. |
| Business impact | None claimed. Districts, documents, and dollar values are synthetic. |

**Claude extraction (one approved run, 2026-12-04, stored in the demo snapshot)**

- Model `claude-sonnet-5-5`: 5 documents produced 6 signals (5 stored, 1 duplicate).
- The recorded field check against ground truth written from the source text was **39/39**. A vague "Q1 2027" is stored with `deadline: null`.
- 8,331 input tokens and 1,343 output tokens. Cost **$0.0301** (snapshot total $0.030092) against a $0.50 cap. Per-document latency in the snapshot is 2.3–3.3 s.
- An off-target food-services RFP that had scored warm is capped at cold.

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

- **582.4 req/s** in 0.343 s. **0** transport errors and **0** 5xx (`180` × 200, `20` × 401).
- Latency: avg 40.0 ms, p50 41.2 ms, p95 55.7 ms, p99 56.9 ms.
- Idempotency: **130/130** unique events stored (`webhook_events`, `documents`, and `signals`), **50/50** duplicates returned as replays.

The same gate runs in CI via `scripts/load_test_webhooks.py --in-process --check-gates`.

## Setup

Python 3.11 or newer (`requires-python` in `pyproject.toml`). GitHub Actions and the Docker image both use Python 3.12.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
python scripts/load_test_webhooks.py --in-process --total-requests 200 --concurrency 25 --check-gates
```

**Docker.** The image listens on port 8010 (`uvicorn app.main:app`). `DEMO_MODE` defaults to true, and HubSpot writes and Claude extraction default to off.

```bash
docker build -t districtsignal-ai .
docker run -p 8010:8010 districtsignal-ai          # /health and /docs on port 8010
docker compose up --build                          # API on :8010, Streamlit on :8501
```

**Local demo (no credentials, no cost).** With `DISTRICTSIGNAL_API_URL` unset, the UI runs the API in-process in demo mode:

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

- **Synthetic data only.** There is no live source of district documents. A signal stores one deadline, so a secondary date such as a questions deadline is dropped.
- **Single-node auth.** Storage is SQLite. API access is one shared admin key. There are no user accounts or role-based approvals.
- **Partial monitoring history.** The demo's HubSpot metrics were rebuilt from the server log of the live write session. The first 403 and the later direct owner/country update are not in that log.
- **n8n is local.** The workflow was run with the n8n CLI on one machine. It has not been tested on a hosted n8n instance. Approval and execution stay manual.
- **Single-node load.** Inbound webhook concurrency is benchmarked in-process against SQLite WAL (200 requests, concurrency 25). Live HubSpot rate limits and multi-node scaling are not benchmarked.

## License

Copyright (c) 2026 Francesca (GitHub: FrannyBrave). All rights reserved.

This code is public for viewing and evaluation only. No permission is granted to copy, modify, distribute, sublicense, or use it commercially without a written license from the copyright holder.

Commercial, white-label, and agency licensing is available on request. Contact via the GitHub profile: https://github.com/FrannyBrave

The full notice is in [LICENSE](LICENSE).
