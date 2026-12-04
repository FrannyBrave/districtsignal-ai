"""Stage 4: demo-mode lockdown, API call monitoring, recommendations, and one end-to-end flow. No network."""

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_hubspot_client
from app.config import Settings, get_settings
from app.integrations.hubspot.client import HubSpotClient
from app.main import create_app
from app.services.monitoring import api_call_recorder
from tests.conftest import make_client, make_settings
from tests.test_stage3 import ADMIN, OWNER, SECRET, hubspot_handler, post_webhook, webhook_payload


# ---------- demo mode ----------

@pytest.fixture
def demo(monkeypatch, tmp_path):
    # Real-looking credentials and live switches in the environment: demo mode must ignore all of them.
    for name, value in {"DEMO_MODE": "true", "DEMO_DATABASE_PATH": str(tmp_path / "demo.db"),
                        "HUBSPOT_ACCESS_TOKEN": "pat-na2-should-never-be-used", "HUBSPOT_ALLOW_WRITES": "true",
                        "ANTHROPIC_API_KEY": "sk-ant-should-never-be-used", "CLAUDE_EXTRACTION_ENABLED": "true",
                        "ADMIN_API_KEY": "admin", "WEBHOOK_SECRET": "secret"}.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        yield c


def test_demo_mode_forces_every_credential_and_switch_off(demo) -> None:
    s = get_settings()
    assert (s.hubspot_access_token, s.anthropic_api_key, s.admin_api_key, s.webhook_secret) == (None,) * 4
    assert not s.hubspot_allow_writes and not s.claude_extraction_enabled
    assert demo.get("/health").json() | {} == {"status": "ok", "service": "DistrictSignal AI",
                                               "hubspot_configured": False, "demo_mode": True,
                                               "writes_enabled": False}


def test_demo_serves_recorded_snapshot_read_only(demo) -> None:
    accounts = demo.get("/accounts/scores").json()
    assert accounts[0]["tier"] == "hot" and accounts[0]["recommended_action"]
    actions = demo.get("/crm/actions").json()  # no X-API-Key needed for reads in demo
    assert {a["status"] for a in actions} >= {"succeeded"}
    assert all(a["reviewed_by"] is None or a["reviewed_by"].startswith("reviewer-") for a in actions)
    summary = demo.get("/monitoring/summary").json()
    assert summary["ai"]["total_cost_usd"] > 0 and summary["api"]["total_calls"] > 0 and summary["webhooks"]
    signal = demo.get("/signals").json()[0]
    assert demo.get(f"/documents/{signal['document_id']}").status_code == 200


@pytest.mark.parametrize("path", ["/crm/plan", "/crm/execute", "/crm/actions/approve", "/signals/process",
                                  "/signals/rescore", "/webhooks/signals", "/districts/ingest",
                                  "/districts/match-hubspot"])
def test_demo_blocks_every_write_and_paid_call(demo, path) -> None:
    r = demo.post(path, headers={"X-API-Key": "admin"}, json={})
    assert r.status_code == 403 and r.json()["error"]["code"] == "demo_read_only"


def test_demo_cannot_reach_hubspot(demo) -> None:
    assert demo.get("/companies").json()["error"]["code"] == "hubspot_not_configured"


def test_snapshot_contains_no_secrets_or_personal_names() -> None:
    text = open("data/demo/demo_snapshot.sql", encoding="utf-8").read()
    for needle in ("pat-na", "sk-ant", "Bearer", "@"):
        assert needle not in text, needle


def test_demo_snapshot_pseudonymizes_owners_and_reviewers(demo) -> None:
    owners = {d["hubspot_owner_id"] for d in demo.get("/districts").json()} - {None}
    reviewers = {a["reviewed_by"] for a in demo.get("/crm/actions").json()} - {None}
    assert owners and all(o.startswith("owner-") for o in owners)
    assert reviewers and all(r.startswith("reviewer-") for r in reviewers)


# ---------- monitoring ----------

def test_every_hubspot_attempt_is_recorded_without_ids_or_bodies() -> None:
    calls: list[dict] = []
    responses = iter([httpx.Response(503), httpx.Response(200, json={"id": "123", "properties": {}})])
    client = HubSpotClient(make_settings(), transport=httpx.MockTransport(lambda r: next(responses)),
                           sleep=lambda _: None, on_call=calls.append)
    client.get_company("376515002048")
    assert [(c["path"], c["status_code"], c["attempt"]) for c in calls] == [
        ("/crm/objects/2026-09/companies/{id}", 503, 1), ("/crm/objects/2026-09/companies/{id}", 200, 2)]
    assert set(calls[0]) == {"service", "method", "path", "status_code", "latency_ms", "attempt", "error"}


def test_recorder_never_blocks_on_a_busy_database_and_loses_nothing(tmp_path) -> None:
    import sqlite3
    import time as _time

    from app.storage.db import connect, init_db
    path = str(tmp_path / "busy.db")
    init_db(connect(path))
    holder = sqlite3.connect(path)
    holder.execute("BEGIN IMMEDIATE")  # what a request does while it waits on HubSpot
    recorder = api_call_recorder(path)
    started = _time.perf_counter()
    recorder({"service": "hubspot", "method": "GET", "path": "/x", "status_code": 200, "latency_ms": 5,
              "attempt": 1, "error": None})
    assert _time.perf_counter() - started < 1
    holder.rollback()
    recorder.flush()
    assert connect(path).execute("SELECT COUNT(*) FROM api_calls").fetchone()[0] == 1


def test_recorder_failure_never_breaks_a_call() -> None:
    def broken(_): raise RuntimeError("db down")
    client = HubSpotClient(make_settings(), on_call=broken, sleep=lambda _: None,
                           transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"id": "1", "properties": {}})))
    assert client.get_company("1").id == "1"


# ---------- end to end: webhook -> plan -> approve -> execute -> monitoring ----------

def test_end_to_end_signal_to_crm_with_monitoring(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("ADMIN_API_KEY", ADMIN)
    monkeypatch.setenv("ROUTING_DEFAULT_OWNER_ID", OWNER)
    get_settings.cache_clear()
    db_path = get_settings().database_path
    hubspot = HubSpotClient(make_settings(hubspot_allow_writes=True), sleep=lambda _: None,
                            transport=httpx.MockTransport(hubspot_handler(owners={"376515002048": OWNER})),
                            on_call=api_call_recorder(db_path))
    app = create_app()
    app.dependency_overrides[get_hubspot_client] = lambda: hubspot
    h = {"X-API-Key": ADMIN}
    with TestClient(app) as c:
        c.post("/districts/ingest")
        c.post("/districts/match-hubspot")
        assert post_webhook(c, webhook_payload()).status_code == 200

        cedar = next(a for a in c.get("/accounts/scores").json() if a["district_id"] == "SYN-OR-0004")
        assert cedar["route"] == "new_account" and "create the account" in cedar["recommended_action"]

        c.post("/crm/plan", headers=h)
        assert c.post("/crm/execute", headers=h).json()["succeeded"] == []  # nothing approved yet
        ids = [a["id"] for a in c.get("/crm/actions", headers=h).json()]
        c.post("/crm/actions/approve", headers=h, json={"action_ids": ids, "reviewer": "qa"})
        result = c.post("/crm/execute", headers=h).json()
        assert [s["action_type"] for s in result["succeeded"]] == ["create_company", "create_note", "create_task"]
        create = next(a for a in c.get("/crm/actions", headers=h).json() if a["action_type"] == "create_company")
        assert create["payload"]["properties"]["hubspot_owner_id"] == OWNER
        assert c.post("/crm/execute", headers=h).json()["succeeded"] == []  # never sent twice

        m = c.get("/monitoring/summary").json()
        assert m["crm_actions_by_status"] == {"succeeded": 3}
        sent = {(e["method"], e["path"]) for e in m["api"]["endpoints"]}
        assert {("POST", "/crm/objects/2026-09/companies"), ("POST", "/crm/objects/2026-09/notes"),
                ("POST", "/crm/objects/2026-09/tasks")} <= sent
        assert m["webhooks"][0]["event_id"] == webhook_payload()["event_id"]
        assert {r["run_type"] for r in m["runs"]} >= {"crm_plan", "crm_execute"}
        assert m["failures"] == []


# ---------- UI ----------

def test_streamlit_dashboard_renders_in_demo(monkeypatch, tmp_path) -> None:
    from streamlit.testing.v1 import AppTest
    monkeypatch.delenv("DISTRICTSIGNAL_API_URL", raising=False)
    monkeypatch.setenv("DEMO_DATABASE_PATH", str(tmp_path / "ui-demo.db"))
    get_settings.cache_clear()
    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "ui/streamlit_app.py"), default_timeout=60).run()
    assert not at.exception
    assert at.title[0].value == "GTM Intelligence Dashboard"
    assert "Public demo" in at.info[0].value
