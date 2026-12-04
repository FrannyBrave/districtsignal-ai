import httpx
import pytest

from app.services.datasets import DatasetError
from app.services.district_service import DistrictService
from app.storage import repository as repo
from tests.conftest import hubspot_companies_json, load_synthetic, make_client


def test_ingest_synthetic_dataset_normalizes_and_dedups(db) -> None:
    result = DistrictService(db).ingest_file("data/synthetic/districts.json")

    assert result.data_provenance == "synthetic"
    assert (result.received, result.stored, len(result.invalid)) == (7, 5, 0)
    assert {(d.name, d.duplicate_of, d.matched_on) for d in result.duplicates} == {
        ("Westbrook USD", "SYN-AZ-0001", "domain"),
        ("Summit Valley Public Schools ", "SYN-CO-0002", "district_id"),
    }
    westbrook = DistrictService(db).get("SYN-AZ-0001")
    assert westbrook.domain == "westbrook.example"  # https://www. stripped
    assert westbrook.state == "AZ"  # "Arizona" -> code
    assert westbrook.data_provenance == "synthetic"


def test_reingest_is_idempotent(db) -> None:
    service = DistrictService(db)
    service.ingest_file("data/synthetic/districts.json")
    second = service.ingest_file("data/synthetic/districts.json")
    assert second.stored == 5
    assert len(service.list()) == 5


def test_invalid_records_are_reported_not_stored(db) -> None:
    result = DistrictService(db).ingest(
        [{"name": "Nowhere SD", "state": "Narnia"}, {"name": "X", "state": "TX"},
         {"name": "Good District", "state": "TX", "domain": "good.example"}],
        provenance="synthetic",
    )
    assert result.stored == 1
    assert [i["row"] for i in result.invalid] == [0, 1]
    assert result.invalid[0]["errors"][0].endswith("unknown US state: 'Narnia'")


def test_record_without_id_gets_deterministic_id(db) -> None:
    rec = [{"name": "Pine Hill School District", "state": "OR"}]
    first = DistrictService(db).ingest(rec, provenance="synthetic")
    ids = [d.id for d in DistrictService(db).list()]
    assert ids[0].startswith("UNK-OR-")
    DistrictService(db).ingest(rec, provenance="synthetic")
    assert [d.id for d in DistrictService(db).list()] == ids and first.stored == 1


def test_dataset_must_declare_provenance(db, tmp_path) -> None:
    bad = tmp_path / "d.json"
    bad.write_text('{"districts": []}')
    with pytest.raises(DatasetError, match="data_provenance"):
        DistrictService(db).ingest_file(str(bad))
    with pytest.raises(DatasetError, match="not found"):
        DistrictService(db).ingest_file(str(tmp_path / "missing.json"))


def test_match_hubspot_links_accounts_read_only(db) -> None:
    DistrictService(db).ingest_file("data/synthetic/districts.json")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=hubspot_companies_json())

    result = DistrictService(db).match_hubspot(make_client(handler))

    assert all(r.method == "GET" for r in seen)
    assert {(m["district_id"], m["hubspot_company_id"], m["method"]) for m in result.matched} == {
        ("SYN-AZ-0001", "376515002048", "domain"),
        ("SYN-CO-0002", "376884264677", "domain"),
        ("SYN-TX-0003", "376917182140", "name_state"),  # CRM domain differs; name+state still matches
    }
    assert sorted(result.unmatched_districts) == ["SYN-GA-0005", "SYN-OR-0004"]


def test_match_hubspot_follows_pagination(db) -> None:
    DistrictService(db).ingest_file("data/synthetic/districts.json")
    companies = hubspot_companies_json()["results"]

    def handler(request: httpx.Request) -> httpx.Response:
        i = int(request.url.params.get("after", "0"))
        page = {"results": [companies[i]]}
        if i + 1 < len(companies):
            page["paging"] = {"next": {"after": str(i + 1)}}
        return httpx.Response(200, json=page)

    result = DistrictService(db).match_hubspot(make_client(handler))
    assert result.hubspot_companies == 3 and len(result.matched) == 3


def test_failed_run_is_recorded(db) -> None:
    DistrictService(db).ingest_file("data/synthetic/districts.json")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "bad token"})

    with pytest.raises(Exception):
        DistrictService(db).match_hubspot(make_client(handler))
    last = repo.list_runs(db)[0]
    assert (last["run_type"], last["status"]) == ("match_hubspot", "failed")
    assert "HubSpotAuthError" in last["error"]
    assert load_synthetic("districts")["data_provenance"] == "synthetic"
