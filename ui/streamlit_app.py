"""DistrictSignal AI - GTM console.   streamlit run ui/streamlit_app.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from app.services.enrichment import enrich_district  # noqa: E402
from ui.backend import Backend, BackendError  # noqa: E402
from ui.sandbox import DemoCrmSandbox  # noqa: E402

st.set_page_config(page_title="DistrictSignal AI", page_icon="📡", layout="wide")

CUSTOM_CSS = """
<style>
  .block-container {
    padding-top: 2rem;
    padding-bottom: 2.5rem;
    max-width: 1280px;
  }
  /* Elevated KPI cards - crisp on both wide and narrow screens */
  [data-testid="stMetric"] {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-top: 3px solid #1B365D;
    border-radius: 10px;
    padding: 12px 14px;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.05);
  }
  [data-testid="stMetricLabel"] p {
    color: #475569 !important;
    font-weight: 600 !important;
    font-size: 0.78rem !important;
    white-space: normal !important;
    overflow: visible !important;
    text-overflow: clip !important;
    line-height: 1.25 !important;
  }
  [data-testid="stMetricValue"] {
    color: #0F172A !important;
    font-weight: 700 !important;
    font-size: 1.4rem !important;
  }
  [data-testid="stMetricValue"] > div {
    overflow: visible !important;
    text-overflow: clip !important;
  }
  /* Clean bordered containers and expanders */
  [data-testid="stExpander"] {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 10px;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  }
  [data-testid="stVerticalBlockBorderWrapper"] {
    background: #FFFFFF;
    border-radius: 10px;
  }
  /* Sidebar brand badge */
  [data-testid="stSidebar"] {
    border-right: 1px solid #E2E8F0;
  }
  .ds-hero-card {
    background: linear-gradient(135deg, #1B365D 0%, #1E3A5F 62%, #0F766E 100%);
    color: #FFFFFF;
    border-radius: 12px;
    padding: 20px 24px;
    margin: 0.5rem 0 1rem 0;
    box-shadow: 0 4px 14px rgba(27, 54, 93, 0.14);
  }
  .ds-hero-kicker {
    font-size: 0.72rem;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: #99F6E4;
    margin-bottom: 6px;
  }
  .ds-hero-body {
    font-size: 0.96rem;
    line-height: 1.55;
    color: #F1F5F9;
    margin: 0 0 12px 0;
  }
  .ds-pill-row {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .ds-pill {
    display: inline-block;
    font-size: 0.78rem;
    font-weight: 600;
    padding: 4px 10px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.14);
    border: 1px solid rgba(255, 255, 255, 0.24);
    color: #FFFFFF;
  }
  .ds-step-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
    gap: 12px;
    align-items: stretch;
  }
  .ds-step-card {
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-left: 3px solid #0F766E;
    border-radius: 8px;
    padding: 12px 14px;
    overflow-wrap: normal;
    word-break: normal;
  }
  .ds-step-num {
    font-size: 0.72rem;
    font-weight: 800;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: #0F766E;
    margin-bottom: 4px;
  }
  .ds-step-title {
    font-size: 0.92rem;
    font-weight: 700;
    color: #1B365D;
    margin-bottom: 4px;
  }
  .ds-step-text {
    font-size: 0.84rem;
    line-height: 1.45;
    color: #334155;
    margin: 0;
  }
  .ds-sidebar-brand {
    font-size: 1.05rem;
    font-weight: 800;
    color: #1B365D;
    letter-spacing: 0.01em;
    margin-bottom: 2px;
  }
  .ds-sidebar-sub {
    font-size: 0.78rem;
    color: #64748B;
    margin-bottom: 12px;
  }
</style>
"""

TIER_ICON = {"hot": "🔴 Hot", "warm": "🟠 Warm", "cold": "🔵 Cold", "no_signals": "None"}
STATUS_LABELS = {
    "pending_approval": "Pending Approval",
    "approved": "Approved",
    "succeeded": "Succeeded",
    "failed": "Failed",
    "needs_reconciliation": "Needs Reconciliation",
    "rejected": "Rejected",
}
SIGNAL_TYPE_LABELS = {
    "rfp": "RFP",
    "grant_award": "Grant Award",
    "budget_allocation": "Budget Allocation",
    "planned_procurement": "Planned Procurement",
    "other": "Other",
}
DOC_TYPE_LABELS = {
    "rfp": "RFP",
    "funding_announcement": "Funding Announcement",
    "board_minutes": "Board Minutes",
}
ACTION_TYPE_LABELS = {
    "create_company": "Create Company",
    "update_company": "Update Company",
    "create_note": "Create Note",
    "create_task": "Create Task",
}
ROUTE_LABELS = {
    "account_owner": "Account Owner",
    "new_account": "New Account",
    "unowned_account": "Unowned Account",
    "watchlist": "Watchlist",
    "note_only": "Note Only",
    "ignore": "Ignore",
}
WORKFLOW_LABELS = {
    "ingest_districts": "Ingest Districts",
    "match_hubspot": "Match HubSpot",
    "process_signals": "Process Signals",
    "rescore_signals": "Rescore Signals",
    "crm_plan": "CRM Plan",
    "crm_execute": "CRM Execute",
}
MATCH_LABELS = {
    "domain": "Domain Match",
    "name_state": "Name + State Match",
    "district_id": "District ID Match",
    "fuzzy_name_state": "Fuzzy Name Match",
    "created": "Created via DistrictSignal",
}


def fmt_label(mapping: dict[str, str], value: str | None, fallback: str = "N/A") -> str:
    if not value:
        return fallback
    return mapping.get(value, value.replace("_", " ").title())


def fmt_ts(value: str | None) -> str:
    if not value:
        return "-"
    return value.replace("T", " ").replace("+00:00", " UTC")


def fmt_ts_short(value: str | None) -> str:
    if not value:
        return "-"
    return value.replace("T", " ")[:16]


STAT_LABELS = {
    "succeeded": "Succeeded",
    "failed": "Failed",
    "waiting": "Waiting",
    "reconciled": "Reconciled",
    "needs_reconciliation": "Needs Reconciliation",
    "signals_considered": "Signals Reviewed",
    "actions_created": "Actions Created",
    "actions_already_planned": "Already Planned",
    "changed": "Scores Updated",
    "processed": "Processed",
    "skipped": "Skipped",
    "dup_content": "Duplicate Docs",
    "created": "Created",
    "dup_signals": "Duplicate Signals",
    "unmatched": "Unmatched",
    "budget_usd": "Budget Cap",
    "cost_usd": "AI Cost",
    "input_tokens": "Input Tokens",
    "output_tokens": "Output Tokens",
    "hubspot_companies": "HubSpot Companies",
    "matched": "Matched",
    "received": "Received",
    "stored": "Stored",
    "duplicates": "Duplicates",
    "invalid": "Invalid",
    "document_id": "Document",
    "status": "Status",
    "signals_created": "Signals Created",
    "signals_duplicate": "Duplicate Signals",
    "signals_unmatched_district": "Unmatched Districts",
}

CATEGORY_LABELS = {
    "literacy_curriculum": "Literacy Curriculum",
    "math_curriculum": "Math Curriculum",
    "assessment": "Assessment",
    "intervention": "Intervention",
    "professional_development": "Professional Development",
    "food_services": "Food Services",
    "facilities": "Facilities",
    "transportation": "Transportation",
    "hardware": "Hardware",
    "special_education": "Special Education",
    "student_services": "Student Services",
    "edtech_platform": "EdTech Platform",
}


def fmt_explanation(line: str) -> str:
    """Replace snake_case category keys and lowercase tier tags in score explanations."""
    text = line
    for raw, clean in CATEGORY_LABELS.items():
        text = text.replace(raw, clean)
    for raw, clean in (("→ hot.", "→ Hot."), ("→ warm.", "→ Warm."), ("→ cold.", "→ Cold."), ("capped at cold:", "capped at Cold:")):
        text = text.replace(raw, clean)
    return text


def fmt_run_stats(stats: dict | None) -> str:
    if not stats:
        return "-"
    parts = []
    for k, v in stats.items():
        if k == "run_id" or isinstance(v, (dict, list)):
            continue
        label = STAT_LABELS.get(k, k.replace("_", " ").title())
        if k.endswith("_usd") and isinstance(v, (int, float)):
            parts.append(f"{label}: ${v:.4f}")
        elif k == "status" and isinstance(v, str):
            parts.append(f"{label}: {v.replace('_', ' ').title()}")
        else:
            parts.append(f"{label}: {v}")
    return " · ".join(parts) if parts else "-"


@st.cache_resource
def backend() -> Backend:
    return Backend()


api = backend()


def get_sandbox() -> DemoCrmSandbox:
    if "demo_sandbox" not in st.session_state:
        st.session_state["demo_sandbox"] = DemoCrmSandbox(api.get("/crm/actions"))
    return st.session_state["demo_sandbox"]


def render_sidebar_about() -> None:
    with st.sidebar:
        st.markdown(
            '<div class="ds-sidebar-brand">DistrictSignal AI</div>'
            '<div class="ds-sidebar-sub">K-12 Signal Intelligence &amp; HubSpot Governance</div>',
            unsafe_allow_html=True,
        )
        st.markdown("**Built by Francesca Djoufack**")
        st.markdown(
            "- [GitHub Profile](https://github.com/FrannyBrave)\n"
            "- [Repository & Docs](https://github.com/FrannyBrave/districtsignal-ai)\n"
            "- [Email](mailto:winniebrave9@gmail.com)"
        )


def table(rows: list[dict], columns: dict[str, str], **kwargs) -> None:
    """Show selected fields with readable headers and full-width layout."""
    if not rows:
        st.caption("Nothing here yet.")
        return
    df = pd.DataFrame(rows)
    df = df[[c for c in columns if c in df.columns]].rename(columns=columns)
    st.dataframe(df, hide_index=True, width="stretch", **kwargs)


def mode_banner() -> None:
    if api.demo:
        st.info(
            "**Public demo** on synthetic K-12 school districts with recorded Claude extractions and HubSpot "
            "results from a developer test account. Backend API calls are read-only; the CRM Action Center "
            "includes a safe in-session sandbox so you can test approvals and simulated writes.",
            icon="🧪",
        )


# ---------------------------------------------------------------- 1. dashboard
def dashboard() -> None:
    st.title("GTM Intelligence Dashboard")
    mode_banner()

    st.markdown(
        """
        <div class="ds-hero-card">
          <div class="ds-hero-kicker">K-12 EdTech Signal Intelligence &amp; CRM Deduplication</div>
          <p class="ds-hero-body">
            DistrictSignal monitors public school-district RFPs, state grants, and board budgets, extracts
            structured buying signals with verbatim source quotes, matches each district to HubSpot to prevent
            duplicate accounts, and queues CRM updates for rep approval.
          </p>
          <div class="ds-pill-row">
            <span class="ds-pill">🔴 Hot: 70-100 (Urgent CRM Action)</span>
            <span class="ds-pill">🟠 Warm: 45-69 (Standard Outreach)</span>
            <span class="ds-pill">🔵 Cold: &lt;45 or Off-Target (No CRM Writes)</span>
            <span class="ds-pill">✅ Human-in-the-Loop Approval Gate</span>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.expander("How to explore this demo (3 quick steps)", expanded=True):
        st.markdown(
            """
            <div class="ds-step-grid">
              <div class="ds-step-card">
                <div class="ds-step-num">Step 01</div>
                <div class="ds-step-title">Review Prioritized Accounts</div>
                <p class="ds-step-text">Compare ranked K-12 districts below by score, HubSpot match status, and next action.</p>
              </div>
              <div class="ds-step-card">
                <div class="ds-step-num">Step 02</div>
                <div class="ds-step-title">Inspect Evidence &amp; Enrichment</div>
                <p class="ds-step-text">Open <strong>Account &amp; Signal Intelligence</strong> to view verbatim quotes, score math, and enriched buyer personas.</p>
              </div>
              <div class="ds-step-card">
                <div class="ds-step-num">Step 03</div>
                <div class="ds-step-title">Test the Approval Sandbox</div>
                <p class="ds-step-text">Open <strong>CRM Action Center</strong> to approve, reject, and simulate HubSpot execution safely in your browser.</p>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    accounts = api.get("/accounts/scores")
    signals = api.get("/signals")
    mon = api.get("/monitoring/summary")
    pending_count = (
        get_sandbox().counts_by_status().get("pending_approval", 0)
        if api.demo
        else mon["crm_actions_by_status"].get("pending_approval", 0)
    )
    with_signals = [a for a in accounts if a["active_signals"]]
    c = st.columns(4)
    c[0].metric("Accounts with Signals", f"{len(with_signals)} / {len(accounts)}")
    c[1].metric("Hot Accounts (70+)", sum(a["tier"] == "hot" for a in accounts))
    c[2].metric("Awaiting Approval", pending_count)
    c[3].metric("AI Extraction Cost", f"${mon['ai']['total_cost_usd']:.4f}")

    st.subheader("Prioritized Accounts")
    account_rows = []
    for a in accounts:
        account_rows.append({
            **a,
            "tier_label": TIER_ICON.get(a["tier"], a["tier"]),
            "in_crm": "Yes" if a["hubspot_company_id"] else "No",
        })
    table(
        account_rows,
        {
            "district_name": "District",
            "tier_label": "Tier",
            "top_score": "Score",
            "active_signals": "Signals",
            "in_crm": "In HubSpot",
            "recommended_action": "Recommended Action",
            "top_signal_summary": "Top Signal Summary",
        },
        column_config={
            "Score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d"),
            "Recommended Action": st.column_config.TextColumn(width="large"),
            "Top Signal Summary": st.column_config.TextColumn(width="large"),
        },
    )

    st.subheader("Buying Signals")
    signal_rows = []
    for s in signals:
        signal_rows.append({
            **s,
            "type_label": fmt_label(SIGNAL_TYPE_LABELS, s["signal_type"]),
            "total": (s["score"] or {}).get("total"),
            "tier_label": TIER_ICON.get((s["score"] or {}).get("tier"), "-"),
        })
    table(
        signal_rows,
        {
            "district_name": "District",
            "type_label": "Signal Type",
            "tier_label": "Tier",
            "total": "Score",
            "deadline": "Deadline",
            "estimated_value_usd": "Est. Value",
            "summary": "Summary",
        },
        column_config={
            "Est. Value": st.column_config.NumberColumn(format="$%d"),
            "Summary": st.column_config.TextColumn(width="large"),
        },
    )


# ---------------------------------------------------------------- 2. account & signal intelligence
def intelligence() -> None:
    st.title("Account & Signal Intelligence")
    mode_banner()
    accounts = {a["district_id"]: a for a in api.get("/accounts/scores")}
    labels = {k: f"{a['district_name']} ({TIER_ICON.get(a['tier'], a['tier'])})" for k, a in accounts.items()}
    district_id = st.selectbox("Select school district", list(accounts), format_func=labels.get)
    d = api.get(f"/districts/{district_id}")
    a = accounts[district_id]
    signals = api.get(f"/districts/{district_id}/signals")
    enriched = enrich_district(d, signals)

    with st.container(border=True):
        left, right = st.columns([2, 1])
        with left:
            st.subheader(d["name"])
            st.write(
                f"{d['city']}, {d['state']} · {d['enrollment'] or '?':,} students · {d['schools'] or '?'} schools · "
                f"`{d['domain']}` · Data provenance: **{d['data_provenance'].replace('_', ' ').title()}**"
            )
            st.markdown(
                f"**Recommended action:** {a['recommended_action']}  \n"
                f"**Routing rule:** {fmt_label(ROUTE_LABELS, a['route'])}"
            )
        with right:
            st.markdown("**HubSpot CRM Match**")
            if d["hubspot_company_id"]:
                st.write(
                    f"Company ID: `{d['hubspot_company_id']}`  \n"
                    f"Matched by: **{fmt_label(MATCH_LABELS, d['hubspot_match_method'])}**  \n"
                    f"Account owner: `{d['hubspot_owner_id'] or 'Unassigned'}`"
                )
            else:
                st.write("Not yet in HubSpot (routing proposes creating a new company only for Hot signals).")

    with st.container(border=True):
        st.markdown("**Enriched K-12 GTM Profile** *(derived from district attributes & signal categories)*")
        budget = enriched["est_edtech_budget_range_usd"]
        budget_str = f"${budget[0]:,} - ${budget[1]:,}/yr" if budget else "N/A"
        avg_str = f"{enriched['avg_students_per_school']:,}" if enriched["avg_students_per_school"] else "N/A"
        e1, e2, e3 = st.columns(3)
        e1.markdown(f"**District Segment**  \n{enriched['size_band']}")
        e2.markdown(f"**Est. EdTech Budget**  \n{budget_str}")
        e3.markdown(f"**Avg Students / School**  \n{avg_str}")
        st.caption(
            f"**Likely Buying Committee:** {', '.join(enriched['buying_committee'])} · "
            f"**Procurement Window:** {enriched['fiscal_cycle']}"
        )

    st.subheader("Extracted Buying Signals & Evidence")
    if not signals:
        st.caption("No buying signals recorded for this district.")
    for s in signals:
        score = s["score"] or {}
        type_label = fmt_label(SIGNAL_TYPE_LABELS, s["signal_type"])
        with st.expander(
            f"{TIER_ICON.get(score.get('tier'), '-')} · {score.get('total', '-')}/100 · "
            f"{type_label} · {s['reference_id'] or s['document_id']}",
            expanded=True,
        ):
            st.write(s["summary"])
            st.markdown(f"> \"{s['evidence']}\"")
            doc = api.get(f"/documents/{s['document_id']}")
            src = f"[{doc['title']}]({doc['source_url']})" if doc["source_url"] else doc["title"]
            doc_type_label = fmt_label(DOC_TYPE_LABELS, doc["doc_type"])
            st.caption(
                f"Source: {src} · {doc_type_label} · Published {doc['published_date']} · "
                f"Matched by {fmt_label(MATCH_LABELS, s['district_match_method'])}"
                + (
                    f" · Extracted by {doc['model']} ({doc['input_tokens']}+{doc['output_tokens']} tokens, "
                    f"${doc['cost_usd']:.4f}, {doc['latency_ms']} ms)"
                    if doc["model"]
                    else " · Structured webhook input (no AI call)"
                )
            )
            cols = st.columns(3)
            cols[0].metric("Relevance", f"{score.get('relevance', '-')}/40")
            cols[1].metric("Urgency", f"{score.get('urgency', '-')}/30")
            cols[2].metric("Opportunity Fit", f"{score.get('opportunity_fit', '-')}/30")
            for line in score.get("explanation", []):
                st.markdown(f"- {fmt_explanation(line)}")
            pred = s.get("prediction")
            if pred:
                st.divider()
                st.markdown("**Predictive Qualification Model (Explainable Log-Odds Attribution)**")
                p_cols = st.columns(3)
                delta_pp = (pred["probability"] - pred["base_rate"]) * 100
                p_cols[0].metric(
                    "Predicted Probability",
                    f"{pred['probability']:.0%}",
                    f"{delta_pp:+.0f} pp vs base",
                )
                p_cols[1].metric("Base Rate", f"{pred['base_rate']:.0%}")
                p_cols[2].metric("Confidence", pred["confidence_band"].title())
                st.info(pred["seller_summary"])
                contrib_rows = [
                    {
                        "Feature": c["label"],
                        "Impact (pp)": c["pp_impact"],
                        "Log-Odds": round(c["log_odds_contribution"], 3),
                        "Direction": c["direction"].title(),
                    }
                    for c in pred.get("contributions", [])
                    if abs(c["pp_impact"]) >= 0.5
                ]
                if contrib_rows:
                    st.dataframe(contrib_rows, use_container_width=True, hide_index=True)
                st.caption(
                    f"Model v{pred['model_version']} · Trained on {pred['data_provenance']} historical outcomes "
                    "(portfolio demo, not real customer win rates)."
                )
            cats = [CATEGORY_LABELS.get(c, c.replace("_", " ").title()) for c in s["product_categories"]]
            meta = {
                "Categories": ", ".join(cats),
                "Deadline": s["deadline"],
                "Est. Value": f"${s['estimated_value_usd']:,}" if s["estimated_value_usd"] else None,
                "Funding": s["funding_source"],
            }
            st.caption(" · ".join(f"{k}: {v}" for k, v in meta.items() if v))


# ---------------------------------------------------------------- 3. CRM action center
def action_center() -> None:
    st.title("CRM Action Center")
    mode_banner()
    h = api.health
    in_sandbox = api.demo
    sandbox = get_sandbox() if in_sandbox else None
    district_names = {d["id"]: d["name"] for d in api.get("/districts")}

    if in_sandbox:
        st.success(
            "**Interactive Demo Sandbox enabled:** You can plan, approve, reject, and simulate executing "
            "HubSpot writes right here. All changes stay inside your browser session and never touch a live CRM.",
            icon="✅",
        )
    else:
        st.caption(
            f"HubSpot writes: **{'Enabled' if h['writes_enabled'] else 'Disabled'}** · "
            "Every write requires human approval; payloads are frozen at plan time."
        )

    c = st.columns([1.2, 1.3, 1.1, 2.4])
    if in_sandbox and sandbox is not None:
        if c[0].button("Plan actions (idempotent)", help="Re-run routing over scored signals"):
            res = sandbox.plan()
            st.session_state["sandbox_plan_msg"] = res["message"]
            st.rerun()
        approved_count = sandbox.counts_by_status().get("approved", 0)
        if c[1].button(
            f"Execute approved ({approved_count})",
            type="primary",
            disabled=approved_count == 0,
            help="Simulate HubSpot API writes in dependency order for approved actions",
        ):
            res = sandbox.execute()
            st.session_state["sandbox_exec_result"] = res
            st.rerun()
        if c[2].button("Reset sandbox", help="Restore initial demo snapshot queue"):
            sandbox.reset()
            st.session_state.pop("sandbox_exec_result", None)
            st.session_state.pop("sandbox_plan_msg", None)
            st.rerun()

        if "sandbox_plan_msg" in st.session_state:
            st.info(st.session_state.pop("sandbox_plan_msg"))
        if "sandbox_exec_result" in st.session_state:
            exec_res = st.session_state.pop("sandbox_exec_result")
            st.success(f"Simulated {len(exec_res['succeeded'])} HubSpot write(s) in dependency order.")
            st.json(exec_res, expanded=False)
    else:
        if c[0].button("Plan actions (read-only)", help="Route scored signals into proposals"):
            run(lambda: api.post("/crm/plan"), "Planned")
        if c[1].button("Execute approved", disabled=not h["writes_enabled"], type="primary"):
            run(lambda: api.post("/crm/execute"), "Executed")

    status_options = list(STATUS_LABELS.keys())
    selected_status = st.segmented_control(
        "Filter by status",
        status_options,
        format_func=lambda s: STATUS_LABELS[s],
        default=None,
    )
    if in_sandbox and sandbox is not None:
        all_actions = sandbox.list_actions()
        actions = sandbox.list_actions(selected_status)
    else:
        all_actions = api.get("/crm/actions")
        actions = api.get("/crm/actions", **({"status": selected_status} if selected_status else {}))

    action_rows = []
    for a in actions:
        action_rows.append({
            **a,
            "status_label": fmt_label(STATUS_LABELS, a["status"]),
            "action_label": fmt_label(ACTION_TYPE_LABELS, a["action_type"]),
            "district_label": district_names.get(a["district_id"], a["district_id"]),
            "route_label": fmt_label(ROUTE_LABELS, a["route"]),
            "hubspot_label": a["hubspot_object_id"] or "-",
            "reviewer_label": a["reviewed_by"] or "-",
            "executed_label": fmt_ts_short(a["executed_at"]),
            "error_label": a["last_error"] or "None",
        })
    has_any_error = any(a.get("last_error") for a in actions)
    action_cols = {
        "id": "#",
        "status_label": "Status",
        "action_label": "Action",
        "district_label": "District",
        "route_label": "Route",
        "hubspot_label": "HubSpot ID",
        "attempts": "Tries",
        "reviewer_label": "Reviewer",
        "executed_label": "Executed (UTC)",
    }
    if has_any_error:
        action_cols["error_label"] = "Last Error"
    table(
        action_rows,
        action_cols,
        column_config={
            "#": st.column_config.NumberColumn(width="small"),
            "Tries": st.column_config.NumberColumn(width="small"),
            "Status": st.column_config.TextColumn(width="small"),
            "Action": st.column_config.TextColumn(width="small"),
            "Route": st.column_config.TextColumn(width="small"),
            "HubSpot ID": st.column_config.TextColumn(width="small"),
            "Reviewer": st.column_config.TextColumn(width="small"),
            "Executed (UTC)": st.column_config.TextColumn(width="small"),
            "Last Error": st.column_config.TextColumn(width="large"),
        },
    )

    pending = [a for a in all_actions if a["status"] == "pending_approval"]
    with st.form("review"):
        st.markdown("**Review Pending Proposals**")
        ids = st.multiselect(
            "Select pending actions to review",
            [a["id"] for a in pending],
            format_func=lambda i: next(
                f"#{a['id']} {fmt_label(ACTION_TYPE_LABELS, a['action_type'])} · "
                f"{district_names.get(a['district_id'], a['district_id'])}"
                for a in pending
                if a["id"] == i
            ),
        )
        r1, r2 = st.columns(2)
        reviewer = r1.text_input("Reviewer", value="demo-reviewer" if in_sandbox else "")
        note = r2.text_input("Note", placeholder="Required when rejecting an action")
        b = st.columns(2)
        approve = b[0].form_submit_button("Approve selected", disabled=not pending)
        reject = b[1].form_submit_button("Reject selected", disabled=not pending)

    if approve or reject:
        if not ids:
            st.warning("Select at least one pending action above first.")
        elif in_sandbox and sandbox is not None:
            try:
                res = sandbox.review(ids, approve=approve, reviewer=reviewer, note=note)
                st.success(
                    f"{'Approved' if approve else 'Rejected'} {len(res['updated'])} action(s) in demo sandbox."
                )
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
        else:
            body = {"action_ids": ids, "reviewer": reviewer, "note": note or None}
            run(lambda: api.post(f"/crm/actions/{'approve' if approve else 'reject'}", body), "Reviewed")

    st.subheader("Action Payloads & Audit Details")
    for a in actions:
        label_header = (
            f"#{a['id']} {fmt_label(ACTION_TYPE_LABELS, a['action_type'])} · "
            f"{district_names.get(a['district_id'], a['district_id'])} · "
            f"{fmt_label(STATUS_LABELS, a['status'])}"
        )
        with st.expander(label_header):
            st.write(a["routing_reason"])
            if a["depends_on"]:
                st.caption(f"Dependency: runs after action #{a['depends_on']} succeeds.")
            if a.get("review_note"):
                st.caption(f"Review note: {a['review_note']}")
            if a.get("last_error"):
                st.warning(f"Last error: {a['last_error']}")
            st.json(a["payload"], expanded=False)
            st.caption(
                f"Reviewed by: {a['reviewed_by'] or '-'} ({fmt_ts(a['reviewed_at'])}) · "
                f"HubSpot object: {a['hubspot_object_id'] or '-'} · Attempts: {a['attempts']}"
            )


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
    c[0].metric("HubSpot Calls", m["api"]["total_calls"])
    c[1].metric("Failures", len(m["failures"]))
    c[2].metric("Claude Cost", f"${m['ai']['total_cost_usd']:.4f}")
    c[3].metric("Webhooks", len(m["webhooks"]))

    st.subheader("Operational Overview")
    ch1, ch2 = st.columns(2)
    with ch1:
        with st.container(border=True):
            st.markdown("**CRM Actions by Status**")
            status_counts = get_sandbox().counts_by_status() if api.demo else m["crm_actions_by_status"]
            if status_counts:
                status_df = pd.DataFrame(
                    [{"Status": fmt_label(STATUS_LABELS, k), "Actions": v} for k, v in status_counts.items()]
                ).set_index("Status")
                st.bar_chart(status_df, color=["#1B365D"])
            else:
                st.caption("No CRM actions recorded yet.")
    with ch2:
        with st.container(border=True):
            st.markdown("**HubSpot Latency (ms)**")
            endpoints = m["api"]["endpoints"]
            if endpoints:
                lat_df = pd.DataFrame(
                    [
                        {
                            "Endpoint": f"{e['method']} {e['path'].split('/')[-1]}",
                            "Avg ms": e["avg_ms"],
                            "p95 ms": e["p95_ms"],
                        }
                        for e in endpoints
                    ]
                ).set_index("Endpoint")
                st.bar_chart(lat_df, stack=False, color=["#1B365D", "#0F766E"])
            else:
                st.caption("No HubSpot API calls recorded yet.")

    st.subheader("Workflow History")
    run_rows = []
    for r in m["runs"]:
        run_rows.append({
            **r,
            "workflow_label": fmt_label(WORKFLOW_LABELS, r["run_type"]),
            "status_label": fmt_label(STATUS_LABELS, r["status"]),
            "started_label": fmt_ts(r["started_at"]),
            "summary": fmt_run_stats(r["stats"]),
        })
    table(
        run_rows,
        {
            "id": "Run #",
            "workflow_label": "Workflow",
            "status_label": "Status",
            "started_label": "Started",
            "summary": "Result Summary",
            "error": "Error",
        },
        column_config={"Result Summary": st.column_config.TextColumn(width="large")},
    )

    st.subheader("HubSpot API Performance")
    table(
        m["api"]["endpoints"],
        {
            "method": "Method",
            "path": "Endpoint",
            "calls": "Calls",
            "errors": "Errors",
            "retries": "Retries",
            "avg_ms": "Avg ms",
            "p95_ms": "p95 ms",
        },
        column_config={"Endpoint": st.column_config.TextColumn(width="large")},
    )

    st.subheader("AI Usage & Cost")
    table(
        m["ai"]["by_model"],
        {
            "model": "Model",
            "calls": "Calls",
            "input_tokens": "Input Tokens",
            "output_tokens": "Output Tokens",
            "cost_usd": "Cost (USD)",
            "avg_latency_ms": "Avg Latency (ms)",
        },
        column_config={"Cost (USD)": st.column_config.NumberColumn(format="$%.4f")},
    )

    st.subheader("Recorded Failures")
    failure_rows = [
        {
            **f,
            "kind_label": f["kind"].replace("_", " ").title(),
            "when_label": fmt_ts(f["when"]),
        }
        for f in m["failures"]
    ]
    table(
        failure_rows,
        {"kind_label": "Kind", "when_label": "When", "what": "What", "detail": "Detail"},
        column_config={"Detail": st.column_config.TextColumn(width="large")},
    )

    st.subheader("Webhook Activity (n8n -> /webhooks/signals)")
    webhook_rows = []
    for w in m["webhooks"]:
        outcome = fmt_run_stats({k: v for k, v in w["result"].items() if k != "signal_ids"})
        webhook_rows.append({
            **w,
            "received_label": fmt_ts(w["received_at"]),
            "outcome": outcome,
        })
    table(
        webhook_rows,
        {"event_id": "Event ID", "source": "Source", "received_label": "Received", "outcome": "Outcome"},
        column_config={"Outcome": st.column_config.TextColumn(width="large")},
    )
    st.caption(
        "Requests are HMAC-SHA256 signed with a 5-minute replay window; redelivering the same event ID "
        "returns the stored result instead of ingesting twice."
    )


st.markdown(CUSTOM_CSS, unsafe_allow_html=True)
render_sidebar_about()

st.navigation([
    st.Page(dashboard, title="GTM Dashboard", icon="📊", default=True),
    st.Page(intelligence, title="Account & Signal Intelligence", icon="🔎", url_path="intelligence"),
    st.Page(action_center, title="CRM Action Center", icon="✅", url_path="actions"),
    st.Page(monitoring, title="Integration & Monitoring", icon="📈", url_path="monitoring"),
]).run()
