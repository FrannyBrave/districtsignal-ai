"""Build data/demo/demo_snapshot.sql: the recorded state the public demo serves.

  python scripts/build_demo_snapshot.py [--hubspot-log server.log]

Starts from a copy of the local database (live Claude extraction + authorized HubSpot test writes), then:
  * backfills api_calls from a server log of the live run (lines written by the HubSpot client),
  * delivers the n8n workflow's sample payload through the real signed webhook endpoint (plus one replay),
  * replaces reviewer names and HubSpot owner IDs with stable pseudonyms.
No paid API is called and nothing is sent to HubSpot: the copy runs with every credential blanked.
"""

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
LOG_LINE = re.compile(r"^(\S+ \S+),\d+ INFO app\.integrations\.hubspot\.client: hubspot (\w+) (\S+) -> (\d+) "
                      r"\((\d+) ms, attempt (\d+)\)")


def backfill_api_calls(db: str, log_path: Path) -> int:
    from app.storage import repository as repo
    from app.storage.db import connect
    conn, n = connect(db), 0
    for line in log_path.read_text().splitlines():
        if m := LOG_LINE.match(line):
            when, method, path, status, ms, attempt = m.groups()
            repo.insert_api_call(conn, {
                "service": "hubspot", "method": method, "path": re.sub(r"/\d+(?=/|$)", "/{id}", path),
                "status_code": int(status), "latency_ms": int(ms), "attempt": int(attempt),
                "error": None if int(status) < 400 else f"HTTP {status}",
                # log timestamps are local time on the machine that ran the server
                "created_at": datetime.strptime(when, "%Y-%m-%d %H:%M:%S").astimezone(UTC).isoformat()})
            n += 1
    conn.close()
    return n


def deliver_n8n_sample(db: str) -> list[int]:
    secret = secrets.token_hex(16)
    os.environ.update({"DATABASE_PATH": db, "WEBHOOK_SECRET": secret, "ADMIN_API_KEY": "", "DEMO_MODE": "false",
                       "HUBSPOT_ACCESS_TOKEN": "", "HUBSPOT_ALLOW_WRITES": "false", "ANTHROPIC_API_KEY": "",
                       "CLAUDE_EXTRACTION_ENABLED": "false"})
    from fastapi.testclient import TestClient

    from app.api.security import sign
    from app.main import create_app
    workflow = json.loads((ROOT / "n8n/districtsignal-signal-intake.json").read_text())
    code = next(n for n in workflow["nodes"] if n["type"] == "n8n-nodes-base.code")["parameters"]["jsCode"]
    payload = json.loads(re.search(r"const payload = (\{.*?\});\n", code, re.S).group(1))
    body = json.dumps(payload).encode()
    statuses = []
    with TestClient(create_app()) as client:
        for _ in range(2):  # second delivery is a replay: must return the stored result, not re-ingest
            ts = str(int(time.time()))
            r = client.post("/webhooks/signals", content=body, headers={
                "Content-Type": "application/json", "X-DistrictSignal-Timestamp": ts,
                "X-DistrictSignal-Signature": sign(secret, ts, body)})
            statuses.append(r.status_code)
    return statuses


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source-db", default=str(ROOT / "data/districtsignal.db"))
    ap.add_argument("--hubspot-log", type=Path)
    ap.add_argument("--out", default=str(ROOT / "data/demo/demo_snapshot.sql"))
    args = ap.parse_args()

    work = Path(tempfile.mkdtemp()) / "snapshot.db"
    shutil.copy(args.source_db, work)
    from app.storage.db import connect, init_db
    conn = connect(str(work))
    init_db(conn)
    conn.close()

    calls = backfill_api_calls(str(work), args.hubspot_log) if args.hubspot_log else 0
    webhook = deliver_n8n_sample(str(work))

    conn = sqlite3.connect(work)
    for (name,) in conn.execute("SELECT DISTINCT reviewed_by FROM crm_actions WHERE reviewed_by IS NOT NULL").fetchall():
        alias = "reviewer-" + hashlib.sha256(name.encode()).hexdigest()[:6]
        conn.execute("UPDATE crm_actions SET reviewed_by = ? WHERE reviewed_by = ?", (alias, name))
    for action_id, note in conn.execute("SELECT id, review_note FROM crm_actions WHERE review_note IS NOT NULL").fetchall():
        conn.execute("UPDATE crm_actions SET review_note = ? WHERE id = ?",
                     (re.sub(r"\s*\b\d{6,}\b", "", note), action_id))  # e.g. a HubSpot account ID typed in a note
    conn.commit()
    owners = {r[0] for r in conn.execute("SELECT hubspot_owner_id FROM districts WHERE hubspot_owner_id IS NOT NULL")}
    owners |= {r[0] for r in conn.execute("SELECT json_extract(payload, '$.owner_id') FROM crm_actions "
                                          "WHERE json_extract(payload, '$.owner_id') IS NOT NULL")}
    owners |= {r[0] for r in conn.execute("SELECT json_extract(payload, '$.properties.hubspot_owner_id') "
                                          "FROM crm_actions WHERE json_extract(payload, "
                                          "'$.properties.hubspot_owner_id') IS NOT NULL")}
    dump = "\n".join(conn.iterdump()) + "\n"
    for owner in owners:
        dump = dump.replace(owner, "owner-" + hashlib.sha256(owner.encode()).hexdigest()[:6])
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(dump, encoding="utf-8")
    conn.close()
    print(f"snapshot -> {args.out} (api_calls backfilled: {calls}, webhook deliveries: {webhook})")


if __name__ == "__main__":
    main()
