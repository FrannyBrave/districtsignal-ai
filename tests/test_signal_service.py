import httpx
import pytest

from app.integrations.claude.extractor import ExtractionNotConfiguredError
from app.services.district_service import DistrictService
from app.services.signal_service import SignalService
from app.storage import repository as repo
from tests.conftest import TODAY, FakeExtractor, hubspot_companies_json, load_synthetic, make_client


@pytest.fixture
def prepared_db(db):
    DistrictService(db).ingest_file("data/synthetic/districts.json")
    DistrictService(db).match_hubspot(make_client(lambda r: httpx.Response(200, json=hubspot_companies_json())))
    return db


def process(db, extractor=None, documents=None):
    extractor = extractor or FakeExtractor()
    docs = documents if documents is not None else load_synthetic("documents")["documents"]
    return SignalService(db, extractor, today=TODAY).process(docs, provenance="synthetic"), extractor


def test_full_pipeline_on_synthetic_documents(prepared_db) -> None:
    result, extractor = process(prepared_db)

    assert result.documents_processed == 5
    assert result.signals_created == 4
    assert result.signals_duplicate == 1  # SYN-DOC-004 repost of RFP 2027-014
    assert result.signals_unmatched_district == 0
    assert extractor.calls == ["SYN-DOC-001", "SYN-DOC-002", "SYN-DOC-003", "SYN-DOC-004", "SYN-DOC-005"]

    signals = {s.document_id: s for s in SignalService(prepared_db, None).list_signals(include_duplicates=True)}
    assert signals["SYN-DOC-004"].is_duplicate and signals["SYN-DOC-004"].duplicate_of == signals["SYN-DOC-001"].id
    assert signals["SYN-DOC-004"].score is None  # duplicates are not scored twice
    assert signals["SYN-DOC-001"].district_id == "SYN-AZ-0001"
    assert signals["SYN-DOC-001"].score["tier"] == "hot"
    assert signals["SYN-DOC-003"].score["relevance"] == 5  # food services: off-target
    assert all(s.data_provenance == "synthetic" for s in signals.values())


def test_account_scores_rank_by_strongest_signal(prepared_db) -> None:
    process(prepared_db)
    scores = SignalService(prepared_db, None).account_scores()

    ranked = [(a.district_id, a.top_score, a.tier) for a in scores]
    assert ranked[:4] == [
        ("SYN-AZ-0001", 89, "hot"),   # 40 relevance + 22 urgency (42 days) + 27 fit (15 value + 7 size + 5 CRM)
        ("SYN-GA-0005", 71, "hot"),   # 40 + 6 (no dated deadline) + 25 (large budget, large district)
        ("SYN-CO-0002", 70, "hot"),   # 40 + 8 (208 days) + 22
        ("SYN-TX-0003", 65, "cold"),  # 5 (food services) + 30 + 30: urgent and large, capped: off-target
    ]
    westbrook = scores[0]
    assert westbrook.hubspot_company_id == "376515002048"
    assert westbrook.active_signals == 1  # the duplicate repost is not counted
    cedar = next(a for a in scores if a.district_id == "SYN-OR-0004")
    assert (cedar.tier, cedar.top_score) == ("no_signals", None)


def test_rerun_skips_processed_documents_and_costs_nothing(prepared_db) -> None:
    process(prepared_db)
    result, extractor = process(prepared_db)
    assert extractor.calls == []
    assert result.documents_skipped_already_processed == 5 and result.signals_created == 0


def test_identical_text_is_not_sent_to_claude_twice(prepared_db) -> None:
    doc = load_synthetic("documents")["documents"][0]
    copy = {**doc, "doc_id": "SYN-DOC-COPY", "text": "  " + doc["text"].upper() + "\n"}
    result, extractor = process(prepared_db, documents=[doc, copy])
    assert extractor.calls == ["SYN-DOC-001"]
    assert result.documents_duplicate_content == 1
    assert repo.get_document(prepared_db, "SYN-DOC-COPY")["duplicate_of"] == "SYN-DOC-001"


def test_failed_extraction_is_reported_and_retried_next_run(prepared_db) -> None:
    result, _ = process(prepared_db, FakeExtractor(fail_on={"SYN-DOC-002"}))
    assert result.documents_processed == 4
    assert result.documents_failed == [{"doc_id": "SYN-DOC-002", "error": "simulated outage"}]

    retry, extractor = process(prepared_db)
    assert extractor.calls == ["SYN-DOC-002"] and retry.signals_created == 1


def test_unmatched_district_is_kept_without_link(prepared_db) -> None:
    unknown = {"X-1": {"signals": [{**load_synthetic_signal(), "district_name": "Riverbend Schools",
                                    "district_state": "NM"}]}}
    docs = [{"doc_id": "X-1", "doc_type": "rfp", "title": "t", "text": "Riverbend Schools RFP"}]
    result, _ = process(prepared_db, FakeExtractor(unknown), documents=docs)
    assert result.signals_unmatched_district == 1
    signal = SignalService(prepared_db, None).list_signals()[0]
    assert signal.district_id is None and signal.score["opportunity_fit"] < 20


def test_budget_guard_stops_calls_before_overspending(prepared_db) -> None:
    # Worst case $0.20/call, actual $0.15/call, budget $0.50. Call 3 is allowed ($0.30 spent + 0.20 = 0.50);
    # call 4 would risk $0.45 + 0.20 > 0.50, so it and call 5 are never made.
    extractor = FakeExtractor(cost_per_call=0.15, max_cost=0.20)
    docs = load_synthetic("documents")["documents"]
    result = SignalService(prepared_db, extractor, today=TODAY, budget_usd=0.50).process(docs, provenance="synthetic")
    assert extractor.calls == ["SYN-DOC-001", "SYN-DOC-002", "SYN-DOC-003"]
    assert result.cost_usd == pytest.approx(0.45) and result.cost_usd <= 0.50
    assert [f["doc_id"] for f in result.documents_failed] == ["SYN-DOC-004", "SYN-DOC-005"]
    assert all("run budget" in f["error"] for f in result.documents_failed)


def test_usage_is_recorded_per_document(prepared_db) -> None:
    result, _ = process(prepared_db)
    assert result.input_tokens == 5000 and result.output_tokens == 2500
    row = repo.get_document(prepared_db, "SYN-DOC-001")
    assert (row["model"], row["input_tokens"], row["latency_ms"]) == ("claude-sonnet-5-5", 1000, 1200)


def test_processing_without_claude_configured_fails_clearly(prepared_db) -> None:
    with pytest.raises(ExtractionNotConfiguredError, match="CLAUDE_EXTRACTION_ENABLED"):
        SignalService(prepared_db, None).process([], provenance="synthetic")


def test_ranking_puts_tier_before_total(prepared_db) -> None:
    process(prepared_db)
    ordered = [(s.score["tier"], s.score["total"]) for s in SignalService(prepared_db, None).list_signals()]
    assert ordered == sorted(ordered, key=lambda t: ({"hot": 0, "warm": 1, "cold": 2}[t[0]], -t[1]))
    assert ordered[-1] == ("cold", 65)


def test_rescore_applies_current_rules_without_extraction(prepared_db) -> None:
    process(prepared_db)
    prepared_db.execute("UPDATE signal_scores SET tier = 'warm', total = 1")
    extractor = FakeExtractor()
    result = SignalService(prepared_db, extractor, today=TODAY).rescore()
    assert result["signals_changed"] == 4 and extractor.calls == []
    tiers = {s.document_id: s.score["tier"] for s in SignalService(prepared_db, None).list_signals()}
    assert tiers["SYN-DOC-003"] == "cold" and tiers["SYN-DOC-001"] == "hot"


def test_runs_are_recorded(prepared_db) -> None:
    process(prepared_db)
    runs = repo.list_runs(prepared_db)
    assert [r["run_type"] for r in runs] == ["process_signals", "match_hubspot", "ingest_districts"]
    assert all(r["status"] == "succeeded" for r in runs)


def load_synthetic_signal() -> dict:
    from tests.conftest import CANNED_EXTRACTIONS

    return dict(CANNED_EXTRACTIONS["SYN-DOC-001"]["signals"][0])
