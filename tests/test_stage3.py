"""Stage 3: retries, routing, approval-gated CRM sync, webhook security, n8n workflow. No network."""

import json
import re
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_hubspot_client
from app.api.routes.webhooks import SignalWebhook
from app.api.security import sign
from app.config import get_settings
from app.integrations.hubspot.errors import (
    HubSpotRateLimitError,
    HubSpotTimeoutError,
    HubSpotUnavailableError,
    HubSpotWritesDisabledError,
)
from app.main import create_app
from app.services.crm_sync_service import CrmSyncService
from app.services.district_service import DistrictService
from app.services.routing import RouteInput, route_signal
from app.services.signal_service import SignalService
from app.storage import repository as repo
from tests.conftest import TODAY, FakeExtractor, hubspot_companies_json, load_synthetic, make_client

OWNER = "90001"


# ---------- bounded retries ----------


def _seq(*responses):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        r = responses[min(len(calls), len(responses)) - 1]
        if isinstance(r, Exception):
            raise r
        return r

    return handler, calls


def test_429_is_retried_with_retry_after_then_succeeds() -> None:
    handler, calls = _seq(httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, json={"results": []}))
    sleeps: list[float] = []
    make_client(handler, sleeps).list_companies()
    assert len(calls) == 2 and sleeps == [2.0]


def test_retries_are_bounded() -> None:
    handler, calls = _seq(httpx.Response(429))
    sleeps: list[float] = []
    with pytest.raises(HubSpotRateLimitError):
        make_client(handler, sleeps).list_companies()
    assert len(calls) == 3 and sleeps == [0.5, 1.0]  # 3 attempts, exponential backoff between them


def test_retry_after_is_capped() -> None:
    handler, _ = _seq(httpx.Response(429, headers={"Retry-After": "3600"}), httpx.Response(200, json={"results": []}))
    sleeps: list[float] = []
    make_client(handler, sleeps).list_companies()
    assert sleeps == [10.0]


def test_get_retries_5xx_but_post_does_not() -> None:
    handler, calls = _seq(httpx.Response(503), httpx.Response(200, json={"results": []}))
    make_client(handler).list_companies()
    assert len(calls) == 2

    handler, calls = _seq(httpx.Response(503), httpx.Response(200, json={"id": "1"}))
    with pytest.raises(HubSpotUnavailableError):
        make_client(handler, hubspot_allow_writes=True).create_note("1", "x", TODAY_DT)
    assert len(calls) == 1  # a POST that may have been processed is never repeated blindly


def test_post_retries_only_when_request_never_sent() -> None:
    handler, calls = _seq(httpx.ConnectError("refused"), httpx.Response(201, json={"id": "77"}))
    assert make_client(handler, hubspot_allow_writes=True).create_note("1", "x", TODAY_DT) == "77"
    assert len(calls) == 2

    handler, calls = _seq(httpx.ReadTimeout("slow"))
    with pytest.raises(HubSpotTimeoutError):
        make_client(handler, hubspot_allow_writes=True).create_note("1", "x", TODAY_DT)
    assert len(calls) == 1


# ---------- notes and tasks payloads ----------

from datetime import UTC, datetime, timedelta  # noqa: E402

TODAY_DT = datetime(2026, 12, 4, 15, tzinfo=UTC)


def test_note_and_task_payloads_associate_to_company() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json={"id": "555"})

    client = make_client(handler, hubspot_allow_writes=True)
    client.create_note("376515002048", "<p>hi</p>", TODAY_DT)
    client.create_task("376515002048", subject="S", body="B", due=TODAY_DT, priority="HIGH", owner_id=OWNER)

    note, task = (json.loads(r.read()) for r in seen)
    assert seen[0].url.path == "/crm/objects/2026-09/notes"
    assert note["associations"][0] == {"to": {"id": "376515002048"},
                                       "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": 190}]}
    assert seen[1].url.path == "/crm/objects/2026-09/tasks"
    assert task["associations"][0]["types"][0]["associationTypeId"] == 192
    assert task["properties"] | {} == {**task["properties"], "hs_task_status": "NOT_STARTED",
                                       "hs_task_priority": "HIGH", "hubspot_owner_id": OWNER}


def test_note_and_task_refused_when_writes_disabled() -> None:
    client = make_client(lambda r: (_ for _ in ()).throw(AssertionError("no request")))
    with pytest.raises(HubSpotWritesDisabledError):
        client.create_note("1", "x", TODAY_DT)
    with pytest.raises(HubSpotWritesDisabledError):
        client.create_task("1", subject="s", body="b", due=TODAY_DT, priority="LOW", owner_id=None)


# ---------- routing ----------


@pytest.mark.parametrize(("tier", "relevance", "urgency", "company", "owner", "route", "task_owner", "due"), [
    ("hot", 40, 22, "c1", OWNER, "account_owner", OWNER, 1),
    ("hot", 40, 8, "c1", OWNER, "account_owner", OWNER, 2),
    ("warm", 40, 30, "c1", None, "unowned_account", "default", 5),
    ("hot", 40, 22, None, None, "new_account", "default", 1),
    ("warm", 40, 22, None, None, "watchlist", None, None),
    ("cold", 25, 6, "c1", OWNER, "note_only", None, None),
    ("cold", 25, 6, None, None, "ignore", None, None),
    ("cold", 5, 30, "c1", OWNER, "ignore", None, None),  # off-target: never touches the CRM
])
def test_routing_rules(tier, relevance, urgency, company, owner, route, task_owner, due) -> None:
    d = route_signal(RouteInput(tier=tier, relevance=relevance, urgency=urgency, hubspot_company_id=company,
                                account_owner_id=owner, default_owner_id="default"))
    assert (d.route, d.task_owner_id, d.task_due_in_days) == (route, task_owner, due)
    assert d.reason


# ---------- plan / approve / execute ----------


def hubspot_handler(*, owners: dict[str, str] | None = None, blank_city: str | None = None,
                    existing_domains: set[str] | None = None, fail_paths: set[str] | None = None,
                    log: list | None = None):
    owners = owners or {}
    companies = {c["id"]: c for c in hubspot_companies_json()["results"]}

    def handler(request: httpx.Request) -> httpx.Response:
        if log is not None:
            log.append((request.method, request.url.path))
        path = request.url.path
        if fail_paths and any(path.endswith(p) for p in fail_paths) and request.method == "POST":
            return httpx.Response(400, json={"message": "Property values were not valid", "category": "VALIDATION_ERROR"})
        if request.method == "GET" and path.endswith("/companies"):
            return httpx.Response(200, json=hubspot_companies_json())
        if request.method == "GET":
            cid = path.rsplit("/", 1)[-1]
            c = json.loads(json.dumps(companies[cid]))
            c["properties"]["hubspot_owner_id"] = owners.get(cid)
            if cid == blank_city:
                c["properties"]["city"] = ""
            return httpx.Response(200, json=c)
        if path.endswith("/companies/search"):
            domain = json.loads(request.read())["filterGroups"][0]["filters"][0]["value"]
            hit = [{"id": "999", "properties": {"domain": domain}}] if domain in (existing_domains or set()) else []
            return httpx.Response(200, json={"results": hit})
        if request.method == "POST" and path.endswith("/companies"):
            return httpx.Response(201, json={"id": "8001", "properties": json.loads(request.read())["properties"]})
        if request.method == "PATCH":
            return httpx.Response(200, json={"id": path.rsplit("/", 1)[-1], "properties": {}})
        return httpx.Response(201, json={"id": f"obj-{len(log or [])}"})

    return handler


@pytest.fixture
def scored_db(db):
    DistrictService(db).ingest_file("data/synthetic/districts.json")
    DistrictService(db).match_hubspot(make_client(hubspot_handler()))
    docs = load_synthetic("documents")["documents"]
    SignalService(db, FakeExtractor(), today=TODAY).process(docs, provenance="synthetic")
    return db


def plan(db, **handler_kwargs):
    svc = CrmSyncService(db, default_owner_id="default-owner", today=TODAY)
    return svc, svc.plan(make_client(hubspot_handler(**handler_kwargs)))


def test_plan_routes_signals_and_writes_nothing(scored_db) -> None:
    log: list = []
    svc, result = plan(scored_db, owners={"376515002048": OWNER}, log=log)

    assert all(method == "GET" for method, _ in log)
    # AZ hot+owned, GA hot not in CRM, CO hot unowned, TX off-target; the canned data has no cold-relevant signal
    assert result.routes == {"account_owner": 1, "new_account": 1, "unowned_account": 1, "ignore": 1}
    actions = svc.list_actions("pending_approval")
    kinds = sorted((a.district_id, a.action_type) for a in actions)
    assert kinds == sorted([
        ("SYN-AZ-0001", "update_company"), ("SYN-AZ-0001", "create_note"), ("SYN-AZ-0001", "create_task"),
        ("SYN-CO-0002", "update_company"), ("SYN-GA-0005", "create_company"), ("SYN-GA-0005", "create_note"), ("SYN-GA-0005", "create_task"),
        ("SYN-CO-0002", "create_note"), ("SYN-CO-0002", "create_task"),
    ])
    az_task = next(a for a in actions if a.district_id == "SYN-AZ-0001" and a.action_type == "create_task")
    assert az_task.payload["owner_id"] == OWNER and az_task.payload["priority"] == "HIGH"
    assert az_task.payload["subject"].startswith("[SYNTHETIC]")
    assert next(a for a in actions if a.action_type == "update_company").payload == {
        "properties": {"country": "United States"}}  # only the blank field; existing values untouched
    assert repo.get_district(scored_db, "SYN-AZ-0001")["hubspot_owner_id"] == OWNER
    note = next(a for a in actions if a.action_type == "create_note")
    assert "[SYNTHETIC TEST DATA]" in note.payload["body_html"] and "Why this score" in note.payload["body_html"]
    ga = {a.action_type: a for a in actions if a.district_id == "SYN-GA-0005"}
    assert ga["create_note"].depends_on == ga["create_company"].id
    assert ga["create_company"].payload["properties"]["state"] == "Georgia"
    assert ga["create_company"].payload["properties"]["country"] == "United States"
    assert ga["create_company"].payload["properties"].get("hubspot_owner_id") == ga["create_task"].payload["owner_id"]
    assert not any(a.district_id == "SYN-TX-0003" for a in actions)


def test_replanning_never_duplicates(scored_db) -> None:
    plan(scored_db)
    _, second = plan(scored_db)
    assert second.actions_created == 0 and second.actions_already_planned == 9


def test_update_only_fills_blank_fields(scored_db) -> None:
    svc, _ = plan(scored_db, blank_city="376884264677")
    updates = svc.list_actions()
    update = next(a for a in updates if a.action_type == "update_company")
    co = [a for a in updates if a.action_type == "update_company" and a.district_id == "SYN-CO-0002"]
    assert co[0].payload == {"properties": {"city": "Denver", "country": "United States"}}
    assert "never overwritten" in co[0].routing_reason


def test_execute_refused_while_writes_disabled(scored_db) -> None:
    svc, _ = plan(scored_db)
    svc.review([a.id for a in svc.list_actions()], approve=True, reviewer="tester", note=None)
    log: list = []
    with pytest.raises(HubSpotWritesDisabledError):
        svc.execute(make_client(hubspot_handler(log=log)))
    assert log == []
    assert all(a.status == "approved" for a in svc.list_actions())


def test_execute_runs_only_approved_actions_in_dependency_order(scored_db) -> None:
    svc, _ = plan(scored_db)
    ga = {a.action_type: a.id for a in svc.list_actions() if a.district_id == "SYN-GA-0005"}
    az = [a.id for a in svc.list_actions() if a.district_id == "SYN-AZ-0001"]
    svc.review(list(ga.values()), approve=True, reviewer="reviewer-a", note="test")
    svc.review(az, approve=False, reviewer="reviewer-a", note="not now")

    log: list = []
    result = svc.execute(make_client(hubspot_handler(log=log), hubspot_allow_writes=True))

    posts = [p for m, p in log if m == "POST"]
    assert posts == ["/crm/objects/2026-09/companies/search", "/crm/objects/2026-09/companies",
                     "/crm/objects/2026-09/notes", "/crm/objects/2026-09/tasks"]
    assert [s["action_type"] for s in result.succeeded] == ["create_company", "create_note", "create_task"]
    assert repo.get_district(scored_db, "SYN-GA-0005")["hubspot_company_id"] == "8001"
    actions = {a.id: a for a in svc.list_actions()}
    assert actions[ga["create_task"]].hubspot_company_id == "8001"
    assert all(actions[i].status == "rejected" for i in az)

    log.clear()
    again = svc.execute(make_client(hubspot_handler(log=log), hubspot_allow_writes=True))
    assert again.succeeded == [] and log == []  # nothing is ever sent twice


def test_create_company_links_existing_instead_of_duplicating(scored_db) -> None:
    svc, _ = plan(scored_db)
    create = next(a for a in svc.list_actions() if a.action_type == "create_company")
    svc.review([create.id], approve=True, reviewer="tester", note=None)
    log: list = []
    svc.execute(make_client(hubspot_handler(existing_domains={"lakeshore.example"}, log=log), hubspot_allow_writes=True))
    assert ("POST", "/crm/objects/2026-09/companies") not in log
    assert repo.get_district(scored_db, "SYN-GA-0005")["hubspot_company_id"] == "999"


def test_failed_action_is_logged_and_retried_up_to_limit(scored_db) -> None:
    svc, _ = plan(scored_db)
    note = next(a for a in svc.list_actions() if a.district_id == "SYN-AZ-0001" and a.action_type == "create_note")
    svc.review([note.id], approve=True, reviewer="tester", note=None)
    failing = make_client(hubspot_handler(fail_paths={"/notes"}), hubspot_allow_writes=True)
    for attempt in (1, 2, 3):
        result = svc.execute(failing)
        assert result.failed[0]["attempts"] == attempt
    assert svc.execute(failing).failed == []  # attempts exhausted: no more calls
    final = next(a for a in svc.list_actions() if a.id == note.id)
    assert (final.status, final.attempts) == ("failed", 3) and "not valid" in final.last_error
    assert [r["run_type"] for r in repo.list_runs(scored_db)][:4] == ["crm_execute"] * 4


def _approve_az_note(db, now=None):
    svc = CrmSyncService(db, default_owner_id="default-owner", today=TODAY, now=now)
    svc.plan(make_client(hubspot_handler()))
    note = next(a for a in svc.list_actions() if a.district_id == "SYN-AZ-0001" and a.action_type == "create_note")
    svc.review([note.id], approve=True, reviewer="tester", note=None)
    return svc, note


def test_ambiguous_write_is_reconciled_not_resent(scored_db) -> None:
    svc, note = _approve_az_note(scored_db)
    posts: list = []

    def timeout_on_note(request: httpx.Request) -> httpx.Response:
        posts.append(request.url.path)
        raise httpx.ReadTimeout("no response", request=request)

    first = svc.execute(make_client(timeout_on_note, hubspot_allow_writes=True))
    assert first.needs_reconciliation[0]["id"] == note.id and posts == ["/crm/objects/2026-09/notes"]
    sent_body = None

    # Next run: HubSpot search finds the note (it was created despite the timeout) -> marked done, NOT re-sent.
    def search_finds_it(request: httpx.Request) -> httpx.Response:
        posts.append(request.url.path)
        token = json.loads(request.read())["filterGroups"][0]["filters"][0]["value"]
        return httpx.Response(200, json={"results": [{"id": "n-42", "properties": {"hs_note_body": f"..{token}.."}}]})

    second = svc.execute(make_client(search_finds_it, hubspot_allow_writes=True))
    assert second.reconciled == [{"id": note.id, "action_type": "create_note", "hubspot_object_id": "n-42"}]
    assert posts[1:] == ["/crm/objects/2026-09/notes/search"]
    final = next(a for a in svc.list_actions() if a.id == note.id)
    assert (final.status, final.hubspot_object_id) == ("succeeded", "n-42")


def test_unresolved_write_waits_for_grace_then_becomes_retryable(scored_db) -> None:
    clock = {"now": datetime.now(UTC)}
    svc, note = _approve_az_note(scored_db, now=lambda: clock["now"])
    svc.execute(make_client(lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("x", request=r)),
                            hubspot_allow_writes=True))
    log: list = []
    empty_search = hubspot_handler(log=log)  # search returns nothing; note POST would succeed

    held = svc.execute(make_client(empty_search, hubspot_allow_writes=True))
    assert held.needs_reconciliation and ("POST", "/crm/objects/2026-09/notes") not in log

    clock["now"] += timedelta(minutes=3)
    retried = svc.execute(make_client(empty_search, hubspot_allow_writes=True))
    assert [s["id"] for s in retried.succeeded] == [note.id]
    assert log.count(("POST", "/crm/objects/2026-09/notes")) == 1


def test_written_objects_carry_reference_token(scored_db) -> None:
    svc, note = _approve_az_note(scored_db)
    bodies: list = []

    def capture(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.read()))
        return httpx.Response(201, json={"id": "n-1"})

    svc.execute(make_client(capture, hubspot_allow_writes=True))
    assert f"DSREF{note.id:06d}" in bodies[0]["properties"]["hs_note_body"]


def test_review_only_touches_pending_actions(scored_db) -> None:
    svc, _ = plan(scored_db)
    first = svc.list_actions()[0].id
    svc.review([first], approve=False, reviewer="tester", note="no")
    result = svc.review([first], approve=True, reviewer="tester", note=None)
    assert result == {"updated": [], "skipped_not_pending": [first]}


# ---------- webhook + API auth ----------

SECRET = "test-webhook-secret-value"
ADMIN = "test-admin-key-value"


def webhook_payload(event_id: str = "evt-0000001") -> dict:
    workflow = json.load(open("n8n/districtsignal-signal-intake.json"))
    code = next(n for n in workflow["nodes"] if n["type"] == "n8n-nodes-base.code")["parameters"]["jsCode"]
    payload = json.loads(re.search(r"const payload = (\{.*?\});\n", code).group(1))
    return {**payload, "event_id": event_id}


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("ADMIN_API_KEY", ADMIN)
    get_settings.cache_clear()
    app = create_app()
    app.dependency_overrides[get_hubspot_client] = lambda: make_client(hubspot_handler(owners={"376515002048": OWNER}))
    with TestClient(app) as c:
        c.post("/districts/ingest")
        yield c


def post_webhook(client, payload: dict, *, secret: str = SECRET, ts: str | None = None, raw: bytes | None = None):
    body = raw if raw is not None else json.dumps(payload).encode()
    ts = ts or str(int(time.time()))
    return client.post("/webhooks/signals", content=body, headers={
        "Content-Type": "application/json", "X-DistrictSignal-Timestamp": ts,
        "X-DistrictSignal-Signature": sign(secret, ts, body)})


def test_n8n_workflow_payload_is_valid() -> None:
    workflow = json.load(open("n8n/districtsignal-signal-intake.json"))
    names = [n["name"] for n in workflow["nodes"]]
    chain = [workflow["connections"][n]["main"][0][0]["node"] for n in names[:-1]]
    assert chain == names[1:]  # nodes run in a single straight line
    event = SignalWebhook.model_validate(webhook_payload())
    assert event.data_provenance == "synthetic" and event.signals[0].district_name == "Cedar Falls School District"
    http = [n for n in workflow["nodes"] if n["type"] == "n8n-nodes-base.httpRequest"]
    assert {n["parameters"]["method"] for n in http} == {"POST", "GET"}
    assert not any("/crm/execute" in n["parameters"]["url"] or "/approve" in n["parameters"]["url"] for n in http)


def test_signed_webhook_stores_scored_signal_without_claude(api) -> None:
    r = post_webhook(api, webhook_payload())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["signals_created"] == 1 and body["duplicate_event"] is False
    signal = api.get(f"/signals/{body['signal_ids'][0]}").json()
    assert signal["district_id"] == "SYN-OR-0004" and signal["score"]["tier"] == "hot"


def test_webhook_replay_is_idempotent(api) -> None:
    first = post_webhook(api, webhook_payload()).json()
    second = post_webhook(api, webhook_payload())
    assert second.status_code == 200 and second.json()["duplicate_event"] is True
    assert second.json()["signal_ids"] == first["signal_ids"]
    # Same document under a new event id: stored once.
    third = post_webhook(api, webhook_payload("evt-0000002")).json()
    assert third["status"] == "already_processed" and third["signal_ids"] == []


@pytest.mark.parametrize("case", ["bad_secret", "stale", "missing", "tampered"])
def test_webhook_rejects_unauthenticated_requests(api, case) -> None:
    payload = webhook_payload()
    if case == "bad_secret":
        r = post_webhook(api, payload, secret="wrong")
    elif case == "stale":
        r = post_webhook(api, payload, ts=str(int(time.time()) - 3600))
    elif case == "missing":
        r = api.post("/webhooks/signals", json=payload)
    else:
        ts = str(int(time.time()))
        body = json.dumps(payload).encode()
        r = api.post("/webhooks/signals", content=body.replace(b"Cedar", b"Ceder"), headers={
            "X-DistrictSignal-Timestamp": ts, "X-DistrictSignal-Signature": sign(SECRET, ts, body)})
    assert r.status_code == 401
    assert api.get("/signals").json() == []


def test_webhook_validates_size_and_shape(api) -> None:
    assert post_webhook(api, {}, raw=b"{" + b" " * 70_000 + b"}").status_code == 413
    bad = webhook_payload()
    bad["signals"][0]["signal_type"] = "lottery"
    assert post_webhook(api, bad).status_code == 422


def test_webhook_disabled_without_secret() -> None:
    with TestClient(create_app()) as c:
        r = c.post("/webhooks/signals", content=b"{}", headers={"X-DistrictSignal-Timestamp": "1",
                                                                  "X-DistrictSignal-Signature": "sha256=x"})
    assert r.status_code == 503


def test_crm_endpoints_require_admin_key(api) -> None:
    assert api.post("/crm/plan").status_code == 401
    assert api.get("/crm/actions", headers={"X-API-Key": "wrong"}).status_code == 401
    assert api.post("/crm/plan", headers={"X-API-Key": ADMIN}).status_code == 200


def test_full_api_flow_webhook_plan_approve_execute_refused(api) -> None:
    h = {"X-API-Key": ADMIN}
    api.post("/districts/match-hubspot")
    post_webhook(api, webhook_payload())
    plan_result = api.post("/crm/plan", headers=h).json()
    assert plan_result["routes"] == {"new_account": 1}  # Cedar Falls: hot, not in HubSpot
    pending = api.get("/crm/actions", params={"status": "pending_approval"}, headers=h).json()
    assert [a["action_type"] for a in pending] == ["create_company", "create_note", "create_task"]
    ids = [a["id"] for a in pending]
    assert api.post("/crm/actions/reject", headers=h, json={"action_ids": ids, "reviewer": "fr"}).status_code == 422
    approved = api.post("/crm/actions/approve", headers=h, json={"action_ids": ids, "reviewer": "reviewer-a"}).json()
    assert approved["updated"] == ids
    r = api.post("/crm/execute", headers=h)
    assert r.status_code == 403 and r.json()["error"]["code"] == "writes_disabled"
