# Architecture and reference

## Layers (HubSpot read path)

```
HTTP request
   │
   ▼
app/api/routes/*.py          Routes: validate input (Query/Path), call a service, return a model
   │   Depends(get_company_service)      ← app/api/deps.py
   ▼
app/services/company_service.py   Business logic: maps HubSpot records → our Company model
   │
   ▼
app/integrations/hubspot/client.py   External integration: auth header, timeout, HTTP, error translation
   │   httpx.Client (one per app, created in main.lifespan)
   ▼
HubSpot CRM API  /crm/objects/2026-09/companies
```

Each layer knows only the one below it:

* **Routes** don't know HubSpot exists. They only know `CompanyService`.
* **The service** doesn't know about HTTP. It calls client methods and reshapes the data.
* **The client** doesn't know about FastAPI. It raises typed `HubSpotError`s.
* **`main.py`** turns those errors into JSON responses (`ERROR_MAP`).

This split lets each piece be tested alone, and lets the CRM be swapped or storage added without rewriting routes.

## Request lifecycle: `GET /companies?limit=2`

1. Uvicorn receives the HTTP request and hands it to FastAPI.
2. FastAPI matches the route `list_companies`. It validates `limit` (1–100) and returns a 422 itself if `limit` is invalid. HubSpot is not called in that case.
3. FastAPI resolves the dependency: `get_company_service` → `CompanyService(app.state.hubspot_client)`.
4. The service calls `HubSpotClient.list_companies(limit=2)`.
5. The client builds `GET https://api.hubapi.com/crm/objects/2026-09/companies?limit=2&properties=...`
   with `Authorization: Bearer <token>`. It sends the request with a 10 s timeout.
6. The client handles the outcome:
   * **2xx:** the JSON is validated into `HubSpotCompanyPage`.
   * **Non-2xx or network failure:** the client raises a typed error.
7. The service maps the result to `CompanyList`. `next_cursor` comes from `paging.next.after`.
8. FastAPI serialises the result to JSON. If an error was raised instead, the exception handler in `main.py` builds the error JSON.

## Security decisions

* The token comes only from the environment or `.env`. It is held as a Pydantic `SecretStr`, so it prints as `**********`.
* Logs record method, path, status, duration and HubSpot `correlationId`. They never record headers or bodies.
* A test checks that the token never appears in log output.
* `.env` is git-ignored. `.env.example` holds placeholders only.
* Writes are blocked twice. The company routes expose no write endpoints, and the client refuses writes unless `HUBSPOT_ALLOW_WRITES=true`.

## Verified against HubSpot docs (Dec 2026)

* The CRM API uses date-based versions. `2026-09` is current. `/crm/v3/...` is still supported.
  The version is configurable through `HUBSPOT_API_VERSION`.
* Endpoints:
  * list: `GET /crm/objects/2026-09/companies`
  * get: `GET .../companies/{companyId}`
  * create: `POST .../companies`, with body `properties` + `associations`
  * update: `PATCH .../companies/{companyId}`, with body `properties`
* Auth uses `Authorization: Bearer`. Service Keys are the recommended option for new single-account integrations, because legacy private-app creation was sunset in Oct 2026.
* **Not confirmed:** the docs state no maximum `limit` for 2026-09, so we cap it at 100, the long-standing v3 maximum. Our code maps errors on HTTP status, not `category`.

Observed live against the test account:

* A 401 carries `category: INVALID_AUTHENTICATION` and a `correlationId`.
* A 403 for a scope the token lacks carries `category: MISSING_SCOPES`.
* A 404 for a missing company ID has an empty body and no `correlationId`.
* Service Keys (`pat-na2-…`) work against `api.hubapi.com`, including for na2-hosted accounts.

## Signal extraction, matching, and scoring

```
routes/districts.py, routes/signals.py
   ▼
services/district_service.py   ingest → normalize → dedup → upsert; HubSpot matching (read-only)
services/signal_service.py     doc dedup → Claude extract → match district → signal dedup → score → store
services/normalization.py, matching.py, scoring.py   pure functions (no I/O)
   ▼
integrations/claude/extractor.py   anthropic SDK, structured outputs, typed errors
integrations/hubspot/client.py     unchanged
storage/db.py, repository.py       sqlite3: districts, documents, signals, signal_scores, runs
```

* Every processing endpoint runs inside `tracked_run`, which records its status, stats and any error in `runs`. A failed run is rolled back.
* If extraction fails for a document, that document isn't stored, so the next run retries it.

## Webhooks and approval-gated CRM sync

```
routes/webhooks.py  ──(HMAC verify, idempotent event_id)──▶ signal_service.ingest_structured
routes/crm.py (X-API-Key) ──▶ services/crm_sync_service.py
    plan    : signals → services/routing.py → crm_actions (pending_approval)  [HubSpot GET only]
    review  : approve / reject (who, when, note recorded)
    execute : approved actions → hubspot client (search → create/update, notes, tasks)
integrations/hubspot/client.py: bounded retries (safe-to-repeat rules), notes/tasks with association types 190/192
```

## Console, monitoring, and public demo

```
ui/streamlit_app.py ──► ui/backend.py ──► FastAPI (HTTP to DISTRICTSIGNAL_API_URL, or in-process TestClient)
                                            │
   GET /accounts/scores, /signals, /districts/{id}, /documents/{id}, /crm/actions, /monitoring/summary
   POST /crm/plan, /crm/actions/approve|reject, /crm/execute      (live mode only)

HubSpotClient(on_call=...) ──► api_calls table   (method, templated path, status, latency, attempt; no bodies)
services/monitoring.py      ──► summary over runs, api_calls, documents (Claude cost), webhook_events, crm_actions

DEMO_MODE=true: Settings nulls every credential and live switch; startup rebuilds a temp DB from
data/demo/demo_snapshot.sql; middleware returns 403 for any non-GET; GET /crm/actions needs no key.
```

The UI renders what the API returns: scores, tiers, recommended actions and routing decisions all come
from the backend services, never from the frontend.


## API reference

| Method | Path | Notes |
|---|---|---|
| GET | `/health` | Liveness. Never calls HubSpot. |
| GET | `/companies?limit=10&after=<cursor>` | Lists companies. `next_cursor` in the response feeds the next `after`. |
| GET | `/companies/{id}` | Gets one company by its HubSpot record ID. |

| Method | Path | What it does |
|---|---|---|
| POST | `/districts/ingest` | Loads `data/synthetic/districts.json`, normalizes it, and removes duplicates. |
| POST | `/districts/match-hubspot` | Links each district to a HubSpot company (read-only). |
| GET | `/districts`, `/districts/{id}`, `/districts/{id}/signals` | Read districts and their signals. |
| POST | `/signals/process` | Runs Claude extraction, then matching, duplicate detection and scoring. **Calls the paid Claude API.** |
| GET | `/signals?min_score=&district_id=&include_duplicates=`, `/signals/{id}` | Read signals, each with its score and explanation. |
| GET | `/accounts/scores` | Districts ranked by their strongest signal. |
| GET | `/runs` | Execution history. |

### Signals: matching, duplicates, scoring

* **Data provenance:** every dataset declares `data_provenance`, either `synthetic` or `verified_public`, and every stored district and signal carries it.
  * All data in `data/synthetic/` is **synthetic**: fictional districts and documents.
  * Synthetic district IDs use a `SYN-` prefix, so they can't be mistaken for real NCES IDs.
  * Synthetic URLs use the reserved `.example` domain.
  * No verified public data is included yet.
* **Account matching** tries these keys in order: district ID, then web domain, then name + state (exact), then name + state (fuzzy, ≥ 0.92).
* **Duplicates:**
  * Accounts: the same district ID, domain, or name + state.
  * Documents: identical text, after normalizing case and whitespace. These are never sent to Claude.
  * Signals: the same district + type + solicitation number. If there is no number, the deadline or the value is used instead.
* **Scoring** (`app/services/scoring.py`):
  * Relevance 0–40: product fit with a K-12 literacy/math/assessment offering.
  * Urgency 0–30: days until the deadline.
  * Opportunity fit 0–30: value, district size, and whether the district is already in the CRM.
  * Tiers: hot ≥ 70, warm ≥ 45.
  * Each score comes with an explanation.
* **Claude** (`app/integrations/claude/extractor.py`):
  * Uses the official `anthropic` SDK with `messages.parse` structured outputs (Pydantic schema).
  * Model: `claude-sonnet-5-5`, effort `medium`.
  * Server-side refusal fallback is enabled.
  * Disabled until both `ANTHROPIC_API_KEY` and `CLAUDE_EXTRACTION_ENABLED=true` are set.
  * Documents that were already processed are never re-sent.

### CRM sync

```
webhook / Claude pipeline → scored signals → POST /crm/plan (reads HubSpot, writes nothing)
   → crm_actions: pending_approval → human approve/reject → POST /crm/execute (needs HUBSPOT_ALLOW_WRITES=true)
```

| Method | Path | Notes |
|---|---|---|
| POST | `/webhooks/signals` | Accepts structured signals. HMAC-signed (`X-DistrictSignal-Timestamp` and `X-DistrictSignal-Signature: sha256=<hmac of "ts.body">`). Rejects requests older than 5 minutes, bodies over 64 KB, and duplicate `event_id`s. Never calls Claude or HubSpot. |
| POST | `/crm/plan` | Routes each scored signal into proposed actions: `create_company`, `update_company` (fills blank fields only), `create_note`, `create_task`. |
| GET | `/crm/actions?status=` | Review queue. Each action shows the exact payload that will be sent. |
| POST | `/crm/actions/approve`, `/crm/actions/reject` | Body: `{"action_ids": [...], "reviewer": "...", "note": "..."}`. A note is required to reject. |
| POST | `/crm/execute` | Sends approved actions in dependency order. Returns 403 while writes are disabled. |

All `/crm/*` routes require the `X-API-Key: $ADMIN_API_KEY` header.

**Routing rules** (`app/services/routing.py`):

| Signal | District in HubSpot? | Result |
|---|---|---|
| Off-target, any tier | either | Ignored |
| Cold | yes | Note only |
| Cold | no | Ignored |
| Warm | no | Watchlist (no CRM activity) |
| Hot or warm | yes, has owner | Note, plus a task for the account owner |
| Hot or warm | yes, no owner | Note, plus a task for `ROUTING_DEFAULT_OWNER_ID` (or unassigned) |
| Hot | no | Create the company, then a note and a task |

* Task priority is HIGH for hot signals and MEDIUM for warm ones.
* Task due date:
  * hot with a deadline within 90 days: 1 day
  * other hot signals: 2 days
  * warm signals: 5 days

**Safety and reliability:**
* Writes need both a human approval and `HUBSPOT_ALLOW_WRITES=true`.
* Every action has a unique dedupe key, so re-planning never duplicates anything.
* Before creating a company, `create_company` searches HubSpot by domain. If a match exists, it links to that company instead.
* Retries:
  * At most `HUBSPOT_MAX_ATTEMPTS` (3), with exponential backoff and `Retry-After` capped at 10 s.
  * POSTs are retried only after a 429 or when the request never left the machine. A POST that may have reached HubSpot is never repeated blindly.
  * A failed action can be re-run up to `CRM_ACTION_MAX_ATTEMPTS` (3) times. Each attempt's error is stored.
* Notes and tasks built from synthetic data are labelled `[SYNTHETIC]`.

### Monitoring and document reads

| Method | Path | Notes |
|---|---|---|
| GET | `/monitoring/summary` | Runs, HubSpot call performance (per endpoint: calls, errors, retries, avg/p95 ms), Claude tokens and cost, webhook deliveries, failures. |
| GET | `/documents/{id}` | Source document of a signal, with its extraction model, tokens, cost and latency. |

`/accounts/scores` also returns `route` and `recommended_action`, produced by the same routing rules the CRM planner uses.
`/health` reports `demo_mode` and `writes_enabled`.

### Error responses

Every HubSpot failure returns the same JSON shape:
`{"error": {"code", "message", "hubspot_status", "correlation_id"}}`

| Situation | Our status | `code` |
|---|---|---|
| No token configured | 503 | `hubspot_not_configured` |
| Token invalid or expired (HubSpot 401) | 502 | `hubspot_auth_failed` |
| Missing scope (HubSpot 403) | 502 | `hubspot_missing_scopes` |
| Record not found | 404 | `not_found` |
| Rate limited | 429 (+ `Retry-After`) | `hubspot_rate_limited` |
| HubSpot too slow | 504 | `hubspot_timeout` |
| HubSpot 5xx or network failure | 502 | `hubspot_error` |

### HubSpot setup (developer test account only)

1. In your HubSpot developer account, go to **Development → Testing → Test Accounts → Create developer test account**.
2. In the **test account**, create a token with the `crm.objects.companies.read` scope.
   * New accounts: use **Settings → Integrations → Service Keys**.
   * Legacy private apps can no longer be created (HubSpot sunset, Oct 2026). An existing one's token still works.
3. Put the token in `.env` as `HUBSPOT_ACCESS_TOKEN=...`. Never commit it, paste it in chat, or log it.
4. Add a few sample companies in the HubSpot UI.
