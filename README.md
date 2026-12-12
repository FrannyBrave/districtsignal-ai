# DistrictSignal AI — GTM Intelligence & CRM Automation

AI-powered account intelligence, buying-signal detection, HubSpot CRM integration, and revenue workflow
automation using Python, FastAPI, Claude, SQL, and webhooks.

**Live demo:** [districtsignal-ai.streamlit.app](https://districtsignal-ai.streamlit.app) · read-only, synthetic data, no credentials

## The business problem

Companies selling into K-12 school districts lose deals to timing. Buying signals are scattered across
hundreds of public sources: an RFP posted on a procurement portal, a budget line approved in board minutes,
a state grant award. Reps find them late or not at all. When they do find one, someone still has to match
it to the right CRM account, judge whether it matters, and assign a follow-up before the deadline passes.

DistrictSignal AI automates that loop:
1. Extract structured buying signals from documents with Claude.
2. Match each signal to a district account.
3. Score it for relevance, urgency and fit.
4. Route it to the right owner.
5. Propose the exact HubSpot company, note and task to create.
6. Wait for a human to approve each write before anything reaches the CRM.

## Screenshots

| GTM Intelligence Dashboard | Account & Signal Intelligence |
|---|---|
| ![Dashboard](docs/screenshots/1-gtm-dashboard.png) | ![Intelligence](docs/screenshots/2-account-signal-intelligence.png) |
| **CRM Action Center** | **Integration & Monitoring** |
| ![Action Center](docs/screenshots/3-crm-action-center.png) | ![Monitoring](docs/screenshots/4-integration-monitoring.png) |

## Architecture

```mermaid
flowchart LR
  subgraph Sources
    D[Public documents<br/>RFPs, board minutes, grants]
    N[n8n workflow<br/>HMAC-signed]
  end
  D -->|POST /signals/process| X[Claude extraction<br/>structured outputs, budget cap]
  N -->|POST /webhooks/signals| W[Webhook<br/>signature, replay window, event_id]
  X --> M[Match district → account<br/>ID, domain, name+state, fuzzy]
  W --> M
  M --> S[Score<br/>relevance, urgency, fit → tier]
  S --> R[Route<br/>owner, priority, due date]
  R -->|POST /crm/plan| Q[(crm_actions<br/>pending_approval)]
  Q -->|human approve / reject| Q
  Q -->|POST /crm/execute| H[HubSpot<br/>company, note, task]
  H -.->|ambiguous write| C[Reconcile by domain or<br/>DSREF token before any retry]
  DB[(SQLite: districts, signals, scores,<br/>actions, runs, api_calls, webhooks)] --- UI[Streamlit console<br/>4 views, API client only]
```

## Technical implementation

| Layer | What it does |
|---|---|
| **Claude extraction** (`app/integrations/claude`) | Official `anthropic` SDK with structured outputs (a Pydantic schema), `claude-sonnet-5-5`. Every claim needs a verbatim evidence quote. Before each call, the worst-case cost is checked against the run budget. Duplicate documents are never re-sent. |
| **Matching and scoring** (`app/services`) | District ID → domain → name+state → fuzzy (≥ 0.92). Scores: relevance 0–40, urgency 0–30, fit 0–30, each with a line-by-line explanation. Off-target signals are capped at cold. |
| **Routing and CRM sync** | Rules decide the action, owner, priority and due date. Actions are stored as `pending_approval` with the exact payload frozen. Execute runs only approved actions, in dependency order, and only with `HUBSPOT_ALLOW_WRITES=true`. |
| **HubSpot client** (`app/integrations/hubspot`) | CRM API `2026-09`, typed errors, bounded retries. A POST that may have reached HubSpot is never repeated blindly: it is reconciled first, by domain or by a `DSREF` token in the note or task body. Every call's method, path with record IDs stripped, status and latency is recorded. |
| **Webhook and n8n** | HMAC-SHA256 over `timestamp.body`, a 5-minute replay window, a 64 KB limit, and atomic `event_id` idempotency (`SQLite WAL` + `BEGIN IMMEDIATE` transaction guard) so concurrent redeliveries never produce 500s or duplicate signals. The n8n workflow is in `n8n/`. |
| **Monitoring** | `/monitoring/summary`: workflow runs, per-endpoint HubSpot latency (avg and p95), errors and retries, Claude tokens and cost, webhook deliveries, failures. |
| **UI** (`ui/`) | Streamlit, four views. It only calls the API, so all logic stays in the backend. |
| **Public demo mode** | `DEMO_MODE=true` forces every credential and live switch off, rebuilds a temp DB from the recorded snapshot, and returns 403 for any non-GET request. |

Full API reference and design notes: [docs/architecture.md](docs/architecture.md).

## How each result was verified

| Kind | What it covers |
|---|---|
| 🟢 **Live-verified** | Real calls to Claude and to a HubSpot **developer test account**, run once each with explicit approval, and checked afterwards with read-only GETs. Real n8n runs locally. |
| 🧪 **Mocked tests & CI** | `pytest`: **140 tests** automated on push/PR via [`.github/workflows/ci.yml`](.github/workflows/ci.yml) alongside Ruff linting, `pip-audit`, and the concurrent webhook load & idempotency gate. HubSpot and Claude are replaced with mock transports and fakes, so there are no network calls and no cost. |
| 📼 **Recorded demonstration** | The public demo replays the database state produced by the live runs: real extraction output, real HubSpot object IDs and latencies. It makes no calls. Owner and reviewer IDs are pseudonymized. |
| ⚪ **Simulated business impact** | None claimed. All districts, documents and dollar values are synthetic, and no pipeline or revenue numbers are presented. |

## Measured results (2026-12-04)

**Claude extraction (🟢 live, one approved run)**
- Model `claude-sonnet-5-5`: 5 documents produced 6 signals.
- **39/39 field checks** passed against ground truth written from the source text, not from Claude's output.
- No values were invented. A vague "Q1 2027" correctly became `deadline: null`.
- 8,331 input and 1,343 output tokens. **$0.0301** against a $0.50 cap, 2.3–3.3 s per document.
- One scoring flaw found and fixed: an off-target food-services RFP had scored "warm". It is now capped at cold.

**HubSpot CRM (🟢 live, developer test account, every write individually authorized)**

| Check | Result |
|---|---|
| Reads | List, pagination, get and 404 match HubSpot's raw responses. An invalid token returns 502 `hubspot_auth_failed`. The token never appears in logs. |
| Approval enforced | Execute with all 9 proposals pending sent **0** requests. |
| Missing scope | The first attempt returned `403 MISSING_SCOPES`. That is a definite failure, so it was not retried or reconciled, and a search confirmed nothing was created. |
| Update one blank field | Westbrook `country` was set. Every other property is unchanged when compared field by field. |
| Create company | Domain search found no match, then company `376965617396` was created. |
| Note and task | Note `433882707650` and task `433880662742`, both associated with the new company. The task has an owner, `HIGH` priority and a due date. |
| Duplicate prevention | Re-plan recreated none of the 9 proposals. Re-execute sent 0 requests. Domain search finds the new company, and a `DSREF` token search finds the note and task. |
| Owner fix | The new company was first created without owner or country. The code now sets both, and the record was updated with an authorized, verified `PATCH`. |
| Scopes needed | `crm.objects.companies.read` and `crm.objects.companies.write`. No separate notes or tasks scope was required. |

**n8n (🟢 live, n8n 2.50.7 via `npx`, CLI execution)**
- The real workflow was imported and executed twice against a scratch copy of the database.
- **Run 1:** the signed webhook was accepted, the signal ingested, 3 actions planned and the pending list returned.
- **Run 2:** the redelivery returned the stored result. There was still 1 event and 1 signal, and 0 new actions.
- HubSpot received GETs only.
- This run exposed a monitoring bug: the call recorder was blocked by a request's open DB transaction. It was fixed, with a regression test.

**Tests & Concurrent Webhook Load Benchmark (🧪):**
- `pytest`: **140 passed** (including mutation checks for unsafe retries, skipped webhook signature checks, and missing demo write blocks, plus concurrent duplicate-burst regression tests).
- **Concurrent HMAC webhook load test** (`scripts/load_test_webhooks.py`, 200 signed requests, concurrency 25, 25% concurrent duplicate `event_id` bursts, 10% invalid HMAC signatures; saved in [`docs/benchmarks/webhook_load_test.json`](docs/benchmarks/webhook_load_test.json)):
  - **Throughput:** **582.4 req/s** (`0.343s`), **0 × 5xx** (`180 × 200 OK`, `20 × 401 Unauthorized`).
  - **Latency:** **avg 40.0 ms**, **p50 41.2 ms**, **p95 55.7 ms**, **p99 56.9 ms**.
  - **Race-condition idempotency:** **130/130** unique events stored cleanly (`130` `webhook_events`, `130` `documents`, `130` `signals`), **50/50** concurrent duplicates replayed with `duplicate_event: true`.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
python scripts/load_test_webhooks.py --in-process --total-requests 200 --concurrency 25 --check-gates
```

**Docker & Docker Compose (API on `:8010` + Streamlit UI on `:8501`, safe `DEMO_MODE=true` default):**

```bash
docker build -t districtsignal-ai .
docker run -p 8010:8010 districtsignal-ai          # /health + /docs on port 8010
# Or run both API and Streamlit console together:
docker compose up --build
```

**Public demo (no credentials, no cost):** run `streamlit run ui/streamlit_app.py`. With no
`DISTRICTSIGNAL_API_URL` set, the UI runs the API in-process in demo mode.

**Live mode (your own HubSpot developer test account):**

```bash
cp .env.example .env        # HUBSPOT_ACCESS_TOKEN, ADMIN_API_KEY, WEBHOOK_SECRET, ROUTING_DEFAULT_OWNER_ID
uvicorn app.main:app --port 8010                       # API docs at http://localhost:8010/docs
DISTRICTSIGNAL_API_URL=http://localhost:8010 DISTRICTSIGNAL_ADMIN_API_KEY=... streamlit run ui/streamlit_app.py
```

Some features are off by default:
- **CRM writes:** need `HUBSPOT_ALLOW_WRITES=true`.
- **Paid Claude calls:** need `CLAUDE_EXTRACTION_ENABLED=true` and `ANTHROPIC_API_KEY`.

**n8n** (no Docker needed):

```bash
export N8N_BLOCK_ENV_ACCESS_IN_NODE=false DISTRICTSIGNAL_BASE_URL=http://127.0.0.1:8010 \
       DISTRICTSIGNAL_WEBHOOK_SECRET=... DISTRICTSIGNAL_ADMIN_API_KEY=...
npx n8n import:workflow --input=n8n/districtsignal-signal-intake.json
npx n8n execute --id=<imported workflow id>      # or open the editor with `npx n8n`
```

**Deploying the demo:** the live demo runs `ui/streamlit_app.py` on Streamlit Community Cloud (Python 3.14). It
needs no secrets. To refresh the recorded data, run `python scripts/build_demo_snapshot.py`.

## Known limitations

- **Synthetic data only.** There is no live source of district documents yet, and a signal stores one
  deadline, so secondary dates such as a questions deadline are dropped.
- **Single-node, simple auth.** Storage is SQLite, API access is one shared admin key, and there are no user
  accounts or role-based approvals.
- **Partial monitoring history.** The demo's HubSpot metrics were rebuilt from the server log of the live write
  session. The first 403 attempt and the later direct owner/country update aren't in that log, so the
  monitoring data doesn't include them.
- **n8n runs locally only.** The workflow was run with the n8n CLI on one machine; it hasn't been tested on a
  hosted n8n instance. Approval and execution stay manual by design.
- **Single-node load scope.** Inbound HMAC webhook concurrency and race-condition idempotency are benchmarked in-process against SQLite WAL (200 requests, concurrency 25), but live upstream HubSpot rate-limit load and multi-node distributed scaling haven't been benchmarked.
