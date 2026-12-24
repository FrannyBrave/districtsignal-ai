"""Offline verification tests for Claude extraction ground truth and quote containment."""

from pathlib import Path

from scripts.eval_extraction import evaluate_extraction


def test_recorded_claude_extractions_match_ground_truth_and_source_quotes() -> None:
    report = evaluate_extraction()
    assert report["passed"] is True, report["failures"]
    assert report["signals_recorded"] == 6
    assert report["signals_expected"] == 6
    assert report["fields_passed"] == report["fields_checked"] == 54
    assert report["quotes_grounded"] == report["quotes_checked"] == 6
    assert report["failures"] == []


def test_eval_catches_ungrounded_evidence_quote(tmp_path: Path) -> None:
    bad_snapshot = Path("data/demo/demo_snapshot.sql").read_text(encoding="utf-8").replace(
        "Proposals are due January 15, 2027 at 2:00 PM local time.",
        "This fabricated quote does not exist anywhere in the source RFP.",
    )
    snap_file = tmp_path / "bad_snapshot.sql"
    snap_file.write_text(bad_snapshot, encoding="utf-8")

    report = evaluate_extraction(snapshot_path=snap_file)
    assert report["passed"] is False
    assert report["quotes_grounded"] == 5
    assert any("not found verbatim" in f for f in report["failures"])
