"""DistrictSignal AI – GTM console.   streamlit run ui/streamlit_app.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from ui.backend import Backend, BackendError  # noqa: E402

st.set_page_config(page_title="DistrictSignal AI", layout="wide")
TIER_ICON = {"hot": "🔴 hot", "warm": "🟠 warm", "cold": "🔵 cold", "no_signals": "– none"}


@st.cache_resource
def backend() -> Backend:
    return Backend()


api = backend()


def table(rows: list[dict], columns: dict[str, str], **kwargs) -> None:
    """Show selected fields with readable headers."""
    if not rows:
        st.caption("Nothing here yet.")
        return
    df = pd.DataFrame(rows)
    df = df[[c for c in columns if c in df.columns]].rename(columns=columns)
    st.dataframe(df, hide_index=True, width="stretch", **kwargs)


def mode_banner() -> None:
    if api.demo:
        st.info("**Public demo** – synthetic districts with *recorded* Claude extractions and HubSpot results "
                "from a developer test account. Read-only: no credentials, no paid calls, no CRM writes.",
                icon="🧪")


# ---------------------------------------------------------------- 1. dashboard
def dashboard() -> None:
    st.title("GTM Intelligence Dashboard")
    mode_banner()
    accounts = api.get("/accounts/scores")
    signals = api.get("/signals")
    mon = api.get("/monitoring/summary")
    with_signals = [a for a in accounts if a["active_signals"]]
    c = st.columns(4)
    c[0].metric("Accounts with signals", f"{len(with_signals)} / {len(accounts)}")
    c[1].metric("Hot accounts", sum(a["tier"] == "hot" for a in accounts))
    c[2].metric("Actions awaiting approval", mon["crm_actions_by_status"].get("pending_approval", 0))
    c[3].metric("AI extraction cost", f"${mon['ai']['total_cost_usd']:.4f}")

    st.subheader("Prioritized accounts")
    for a in accounts:
        a["tier_label"] = TIER_ICON.get(a["tier"], a["tier"])
        a["in_crm"] = "✓" if a["hubspot_company_id"] else "—"
    table(accounts, {"district_name": "District", "tier_label": "Tier", "top_score": "Score",
                     "active_signals": "Signals", "in_crm": "In HubSpot", "recommended_action": "Recommended action",
                     "top_signal_summary": "Top signal"},
          column_config={"Score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d")})

    st.subheader("Buying signals")
    for s in signals:
        s["total"] = (s["score"] or {}).get("total")
        s["tier_label"] = TIER_ICON.get((s["score"] or {}).get("tier"), "–")
    table(signals, {"district_name": "District", "signal_type": "Type", "tier_label": "Tier", "total": "Score",
                    "deadline": "Deadline", "estimated_value_usd": "Value (USD)", "summary": "Summary"},
          column_config={"Value (USD)": st.column_config.NumberColumn(format="$%d")})


# ---------------------------------------------------------------- 2. account & signal intelligence
def intelligence() -> None:
    st.title("Account & Signal Intelligence")
    mode_banner()
    accounts = {a["district_id"]: a for a in api.get("/accounts/scores")}
    labels = {k: f"{a['district_name']} ({TIER_ICON.get(a['tier'], a['tier'])})" for k, a in accounts.items()}
    district_id = st.selectbox("District", list(accounts), format_func=labels.get)
    d = api.get(f"/districts/{district_id}")
    a = accounts[district_id]

    left, right = st.columns([2, 1])
    with left:
        st.subheader(d["name"])
        st.write(f"{d['city']}, {d['state']} · {d['enrollment'] or '?':,} students · {d['schools'] or '?'} schools · "
                 f"`{d['domain']}` · data: **{d['data_provenance']}**")
        st.markdown(f"**Recommended action:** {a['recommended_action']}  \n`route: {a['route'] or 'n/a'}`")
    with right:
        st.markdown("**CRM match**")
        if d["hubspot_company_id"]:
            st.write(f"HubSpot company `{d['hubspot_company_id']}`  \nmatched by: `{d['hubspot_match_method']}`  \n"
                     f"owner: `{d['hubspot_owner_id'] or 'unassigned'}`")
        else:
            st.write("Not in HubSpot (routing creates the account only for hot signals).")

    signals = api.get(f"/districts/{district_id}/signals")
    if not signals:
        st.caption("No buying signals for this district.")
    for s in signals:
        score = s["score"] or {}
        with st.expander(f"{TIER_ICON.get(score.get('tier'), '–')} · {score.get('total', '–')}/100 · "
                         f"{s['signal_type']} · {s['reference_id'] or s['document_id']}", expanded=True):
            st.write(s["summary"])
            st.markdown(f"> {s['evidence']}")
            doc = api.get(f"/documents/{s['document_id']}")
            src = f"[{doc['title']}]({doc['source_url']})" if doc["source_url"] else doc["title"]
            st.caption(f"Source: {src} · {doc['doc_type']} · published {doc['published_date']} · "
                       f"district matched by `{s['district_match_method']}`"
                       + (f" · extracted by {doc['model']} ({doc['input_tokens']}+{doc['output_tokens']} tokens, "
                          f"${doc['cost_usd']:.4f}, {doc['latency_ms']} ms)" if doc["model"] else
                          " · structured input (no AI call)"))
            cols = st.columns(3)
            cols[0].metric("Relevance", f"{score.get('relevance', '–')}/40")
            cols[1].metric("Urgency", f"{score.get('urgency', '–')}/30")
            cols[2].metric("Opportunity fit", f"{score.get('opportunity_fit', '–')}/30")
            for line in score.get("explanation", []):
                st.markdown(f"- {line}")
            meta = {"Products": ", ".join(s["product_categories"]), "Deadline": s["deadline"],
                    "Value": f"${s['estimated_value_usd']:,}" if s["estimated_value_usd"] else None,
                    "Funding": s["funding_source"]}
            st.caption(" · ".join(f"{k}: {v}" for k, v in meta.items() if v))


# ---------------------------------------------------------------- 3. CRM action center
def action_center() -> None:
    st.title("CRM Action Center")
    mode_banner()
    h = api.health
    read_only = api.demo
    st.caption(f"HubSpot writes: **{'enabled' if h['writes_enabled'] else 'disabled'}** · "
               "every write needs human approval; payloads are frozen at plan time.")

    c = st.columns([1, 1, 3])
    if c[0].button("Plan actions (read-only)", disabled=read_only, help="Route scored signals into proposals"):
        run(lambda: api.post("/crm/plan"), "Planned")
    if c[1].button("Execute approved", disabled=read_only or not h["writes_enabled"], type="primary"):
        run(lambda: api.post("/crm/execute"), "Executed")

    status = st.segmented_control("Status", ["pending_approval", "approved", "succeeded", "failed",
                                             "needs_reconciliation", "rejected"], default=None)
    actions = api.get("/crm/actions", **({"status": status} if status else {}))
    table(actions, {"id": "#", "status": "Status", "action_type": "Action", "district_id": "District",
                    "route": "Route", "hubspot_object_id": "HubSpot ID", "attempts": "Attempts",
                    "reviewed_by": "Reviewed by", "executed_at": "Executed", "last_error": "Last error"})

    pending = [a for a in actions if a["status"] == "pending_approval"]
    with st.form("review"):
        st.markdown("**Review**")
        ids = st.multiselect("Pending actions", [a["id"] for a in pending],
                             format_func=lambda i: next(f"#{a['id']} {a['action_type']} · {a['district_id']}"
                                                        for a in pending if a["id"] == i))
        reviewer = st.text_input("Reviewer")
        note = st.text_input("Note (required to reject)")
        b = st.columns(2)
        approve = b[0].form_submit_button("Approve", disabled=read_only)
        reject = b[1].form_submit_button("Reject", disabled=read_only)
    if approve or reject:
        body = {"action_ids": ids, "reviewer": reviewer, "note": note or None}
        run(lambda: api.post(f"/crm/actions/{'approve' if approve else 'reject'}", body), "Reviewed")

    st.subheader("Action details")
    for a in actions:
        with st.expander(f"#{a['id']} {a['action_type']} · {a['district_id']} · {a['status']}"):
            st.write(a["routing_reason"])
            if a["depends_on"]:
                st.caption(f"Runs after action #{a['depends_on']}")
            st.json(a["payload"], expanded=False)
            st.caption(f"Reviewed by {a['reviewed_by'] or '—'} {a['reviewed_at'] or ''} · "
                       f"HubSpot object {a['hubspot_object_id'] or '—'} · attempts {a['attempts']}")


def run(call, label: str) -> None:
    try:
        st.success(label)
        st.json(call(), expanded=False)
    except BackendError as exc:
        st.error(f"{exc.status}: {exc}")


# ---------------------------------------------------------------- 4. integration & monitoring
def monitoring() -> None:
    st.title("Integration & Monitoring")
    mode_banner()
    m = api.get("/monitoring/summary")
    c = st.columns(4)
    c[0].metric("HubSpot API calls", m["api"]["total_calls"])
    c[1].metric("Failures recorded", len(m["failures"]))
    c[2].metric("Claude cost", f"${m['ai']['total_cost_usd']:.4f}")
    c[3].metric("Webhook deliveries", len(m["webhooks"]))

    st.subheader("Workflow history")
    for r in m["runs"]:
        r["summary"] = ", ".join(f"{k}={v}" for k, v in (r["stats"] or {}).items()
                                 if not isinstance(v, (dict, list)))
    table(m["runs"], {"id": "Run", "run_type": "Workflow", "status": "Status", "started_at": "Started",
                      "summary": "Result", "error": "Error"})

    st.subheader("HubSpot API performance")
    table(m["api"]["endpoints"], {"method": "Method", "path": "Endpoint", "calls": "Calls", "errors": "Errors",
                                  "retries": "Retries", "avg_ms": "Avg ms", "p95_ms": "p95 ms"})

    st.subheader("AI usage and cost")
    table(m["ai"]["by_model"], {"model": "Model", "calls": "Calls", "input_tokens": "Input tokens",
                                "output_tokens": "Output tokens", "cost_usd": "Cost (USD)",
                                "avg_latency_ms": "Avg latency ms"})

    st.subheader("Failures")
    table(m["failures"], {"kind": "Kind", "when": "When", "what": "What", "detail": "Detail"})

    st.subheader("Webhook activity (n8n → /webhooks/signals)")
    for w in m["webhooks"]:
        w["outcome"] = ", ".join(f"{k}={v}" for k, v in w["result"].items() if k != "signal_ids")
    table(m["webhooks"], {"event_id": "Event", "source": "Source", "received_at": "Received", "outcome": "Outcome"})
    st.caption("Requests are HMAC-SHA256 signed with a 5-minute replay window; a redelivered event_id returns the "
               "stored result instead of ingesting twice.")


st.navigation([
    st.Page(dashboard, title="GTM Dashboard", icon="📊", default=True),
    st.Page(intelligence, title="Account & Signal Intelligence", icon="🔎", url_path="intelligence"),
    st.Page(action_center, title="CRM Action Center", icon="✅", url_path="actions"),
    st.Page(monitoring, title="Integration & Monitoring", icon="📈", url_path="monitoring"),
]).run()
