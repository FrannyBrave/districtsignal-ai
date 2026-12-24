"""Tests for the interactive demo sandbox and K-12 GTM district enrichment."""

import pytest

from app.services.enrichment import enrich_district
from ui.sandbox import DemoCrmSandbox


def _sample_actions() -> list[dict]:
    return [
        {
            "id": 1,
            "action_type": "create_company",
            "status": "pending_approval",
            "district_id": "SYN-GA-0005",
            "hubspot_company_id": None,
            "depends_on": None,
            "route": "new_account",
            "routing_reason": "Hot signal on new district",
            "payload": {"properties": {"name": "Lakeshore County Schools"}},
            "attempts": 0,
            "last_error": None,
            "hubspot_object_id": None,
            "reviewed_by": None,
            "reviewed_at": None,
            "review_note": None,
            "executed_at": None,
        },
        {
            "id": 2,
            "action_type": "create_task",
            "status": "pending_approval",
            "district_id": "SYN-GA-0005",
            "hubspot_company_id": None,
            "depends_on": 1,
            "route": "new_account",
            "routing_reason": "Follow-up task",
            "payload": {"subject": "Follow up"},
            "attempts": 0,
            "last_error": None,
            "hubspot_object_id": None,
            "reviewed_by": None,
            "reviewed_at": None,
            "review_note": None,
            "executed_at": None,
        },
    ]


def test_sandbox_enforces_dependency_order_and_idempotency() -> None:
    sb = DemoCrmSandbox(_sample_actions())
    # Approve only the dependent task first -> must wait on create_company
    sb.review([2], approve=True, reviewer="demo-reviewer")
    first = sb.execute()
    assert first["succeeded"] == []
    assert first["waiting_on_dependency"] == [2]

    # Approve create_company -> executes both in dependency order
    sb.review([1], approve=True, reviewer="demo-reviewer")
    second = sb.execute()
    assert [s["action_type"] for s in second["succeeded"]] == ["create_company", "create_task"]
    actions = {a["id"]: a for a in sb.list_actions()}
    assert actions[1]["hubspot_object_id"].startswith("sim-hs-co-")
    assert actions[2]["hubspot_company_id"] == actions[1]["hubspot_object_id"]

    # Re-executing sends nothing twice; re-planning creates zero duplicates
    assert sb.execute()["succeeded"] == []
    assert sb.plan()["actions_created"] == 0

    # Reset restores original pending state
    sb.reset()
    assert sb.counts_by_status() == {"pending_approval": 2}


def test_sandbox_requires_reviewer_and_rejection_note() -> None:
    sb = DemoCrmSandbox(_sample_actions())
    with pytest.raises(ValueError, match="reviewer"):
        sb.review([1], approve=True, reviewer="   ")
    with pytest.raises(ValueError, match="rejection note"):
        sb.review([1], approve=False, reviewer="demo-reviewer", note="")
    res = sb.review([1], approve=False, reviewer="demo-reviewer", note="Out of territory")
    assert res["updated"] == [1]
    assert sb.list_actions("rejected")[0]["review_note"] == "Out of territory"


def test_enrich_district_maps_segment_budget_and_personas() -> None:
    district = {"id": "SYN-AZ-0001", "enrollment": 18400, "schools": 27}
    signals = [{"product_categories": ["literacy_curriculum", "assessment"]}]
    enriched = enrich_district(district, signals)

    assert "Enterprise" in enriched["size_band"]
    assert enriched["avg_students_per_school"] == round(18400 / 27)
    assert enriched["est_edtech_budget_range_usd"] == [18400 * 45, 18400 * 75]
    assert "Chief Academic Officer" in enriched["buying_committee"]
    assert "Director of Assessment & Accountability" in enriched["buying_committee"]
    assert enriched["enrichment_source"] == "derived_k12_firmographics"
