"""Pure-function tests: normalization, account matching, scoring."""

import pytest

from app.services.matching import MatchKey, find_match
from app.services.normalization import content_hash, normalize_domain, normalize_name, normalize_state
from app.services.scoring import ScoreInput, score_signal
from tests.conftest import TODAY


@pytest.mark.parametrize(("raw", "expected"), [("Arizona", "AZ"), ("az", "AZ"), (" Texas ", "TX"),
                                               ("District of Columbia", "DC"), ("Narnia", None), (None, None)])
def test_normalize_state(raw, expected) -> None:
    assert normalize_state(raw) == expected


@pytest.mark.parametrize(("raw", "expected"), [
    ("https://www.Westbrook.example/", "westbrook.example"),
    ("westbrook.example", "westbrook.example"),
    ("http://westbrook.example/procurement?x=1", "westbrook.example"),
    ("", None), (None, None),
])
def test_normalize_domain(raw, expected) -> None:
    assert normalize_domain(raw) == expected


def test_normalize_name_expands_abbreviations() -> None:
    assert normalize_name("Oakridge ISD") == normalize_name("Oakridge Independent School District")
    assert normalize_name("Westbrook U.S.D.") != normalize_name("Westbrook USD")  # dotted form is not guessed
    assert normalize_name("  Summit Valley Public Schools ") == "summit valley public schools"


def test_content_hash_ignores_whitespace_and_case() -> None:
    assert content_hash("RFP  2027-014\nDue Jan 15") == content_hash("rfp 2027-014 due jan 15")
    assert content_hash("RFP 2027-014") != content_hash("RFP 2027-015")


CANDIDATES = [
    MatchKey.build("hs-1", domain="westbrook.example", name="Westbrook Unified School District", state="Arizona"),
    MatchKey.build("hs-3", domain="oakbridge.example", name="Oakridge Independent School District", state="Texas"),
]


def test_match_prefers_stable_id_then_domain() -> None:
    by_id = MatchKey.build("x", district_id="SYN-1", domain="westbrook.example")
    pool = [MatchKey.build("d-1", district_id="SYN-1"), *CANDIDATES]
    assert find_match(by_id, pool).method == "district_id"
    assert find_match(MatchKey.build("x", domain="https://www.westbrook.example"), CANDIDATES).ref == "hs-1"


def test_match_falls_back_to_name_and_state() -> None:
    # Real case from the HubSpot test account: the CRM domain (oakbridge) differs from the district's.
    target = MatchKey.build("x", domain="oakridgeisd.example", name="Oakridge ISD", state="TX")
    assert find_match(target, CANDIDATES).model_dump() == {"ref": "hs-3", "method": "name_state"}


def test_fuzzy_match_requires_same_state_and_high_similarity() -> None:
    assert find_match(MatchKey.build("x", name="Westbrook Unified School Distrct", state="AZ"),
                      CANDIDATES).method == "name_state_fuzzy"
    assert find_match(MatchKey.build("x", name="Westbrook Unified School District", state="CA"), CANDIDATES) is None
    assert find_match(MatchKey.build("x", name="Eastbrook Elementary", state="AZ"), CANDIDATES) is None


def test_hot_signal_score_and_explanation() -> None:
    score = score_signal(ScoreInput(product_categories=["literacy_curriculum", "assessment"],
                                    deadline="2026-12-20", estimated_value_usd=1_200_000,
                                    district_enrollment=18_400, in_crm=True), today=TODAY)
    assert (score.relevance, score.urgency, score.opportunity_fit) == (40, 30, 27)
    assert score.total == 97 and score.tier == "hot"
    assert any("core product fit" in line for line in score.explanation)
    assert score.explanation[-1] == "Total 97/100 → hot."


def test_irrelevant_large_signal_stays_cold() -> None:
    score = score_signal(ScoreInput(product_categories=["food_services"], deadline="2026-12-30",
                                    estimated_value_usd=4_500_000, district_enrollment=31_500, in_crm=True),
                         today=TODAY)
    # Live-run finding: this scored 65 ("warm") before the off-target cap.
    assert (score.relevance, score.total, score.tier) == (5, 65, "cold")
    assert score.explanation[-1] == "Total 65/100, but capped at cold: outside our offering."


@pytest.mark.parametrize(("deadline", "points"), [
    ("2026-12-01", 0), ("2027-01-03", 30), ("2027-03-01", 22), ("2027-05-30", 14), ("2027-12-31", 8),
    (None, 6), ("soon", 6),
])
def test_urgency_bands(deadline, points) -> None:
    score = score_signal(ScoreInput(product_categories=[], deadline=deadline, estimated_value_usd=None,
                                    district_enrollment=None, in_crm=False), today=TODAY)
    assert score.urgency == points
