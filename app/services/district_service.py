"""District ingestion, normalization, duplicate detection and HubSpot account matching."""

import hashlib
import sqlite3
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

from app.integrations.hubspot.client import HubSpotClient
from app.services.datasets import load_dataset
from app.services.matching import MatchKey, find_match
from app.services.normalization import normalize_domain, normalize_name, normalize_state
from app.services.runs import tracked_run
from app.storage import repository as repo

Provenance = Literal["synthetic", "verified_public"]


class RawDistrict(BaseModel):
    district_id: str | None = None
    name: str = Field(min_length=2)
    domain: str | None = None
    city: str | None = None
    state: str
    enrollment: int | None = Field(default=None, ge=0)
    schools: int | None = Field(default=None, ge=0)

    @field_validator("state")
    @classmethod
    def _valid_state(cls, v: str) -> str:
        if normalize_state(v) is None:
            raise ValueError(f"unknown US state: {v!r}")
        return v


class District(BaseModel):
    id: str
    name: str
    domain: str | None
    city: str | None
    state: str
    enrollment: int | None
    schools: int | None
    data_provenance: Provenance
    hubspot_company_id: str | None = None
    hubspot_match_method: str | None = None
    hubspot_owner_id: str | None = None


class DuplicateRecord(BaseModel):
    row: int
    name: str
    duplicate_of: str
    matched_on: str


class IngestResult(BaseModel):
    run_id: int
    data_provenance: Provenance
    received: int
    stored: int
    duplicates: list[DuplicateRecord]
    invalid: list[dict]


class MatchResult(BaseModel):
    run_id: int
    hubspot_companies: int
    matched: list[dict]
    unmatched_districts: list[str]


def _fallback_id(normalized_name: str, state: str) -> str:
    """Deterministic ID for records that arrive without a stable identifier."""
    digest = hashlib.sha1(f"{normalized_name}|{state}".encode()).hexdigest()[:10]
    return f"UNK-{state}-{digest}"


def row_to_district(row: sqlite3.Row) -> District:
    return District(**{k: row[k] for k in District.model_fields})


class DistrictService:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def ingest_file(self, path: str) -> IngestResult:
        records, provenance = load_dataset(path, "districts")
        return self.ingest(records, provenance=provenance)

    def ingest(self, records: list[dict], *, provenance: Provenance) -> IngestResult:
        with tracked_run(self._conn, "ingest_districts") as stats:
            known: dict[str, dict] = {}  # canonical id -> normalized record
            keys: list[MatchKey] = [
                MatchKey(ref=r["id"], district_id=r["id"], domain=r["domain"],
                         normalized_name=r["normalized_name"], state=r["state"])
                for r in repo.list_districts(self._conn)
            ]
            duplicates: list[DuplicateRecord] = []
            invalid: list[dict] = []

            for i, raw in enumerate(records):
                try:
                    rec = RawDistrict.model_validate(raw)
                except ValidationError as exc:
                    invalid.append({"row": i, "errors": [e["msg"] for e in exc.errors()]})
                    continue

                state = normalize_state(rec.state)
                norm_name = normalize_name(rec.name)
                key = MatchKey(ref="", district_id=rec.district_id, domain=normalize_domain(rec.domain),
                               normalized_name=norm_name, state=state)
                match = find_match(key, keys)

                record = {
                    "id": match.ref if match else (rec.district_id or _fallback_id(norm_name, state)),
                    "name": rec.name.strip(),
                    "normalized_name": norm_name,
                    "domain": key.domain,
                    "city": rec.city.strip() if rec.city else None,
                    "state": state,
                    "enrollment": rec.enrollment,
                    "schools": rec.schools,
                    "data_provenance": provenance,
                }
                if match and match.ref in known:
                    # Duplicate within this batch: keep the first record, fill only its gaps.
                    duplicates.append(DuplicateRecord(row=i, name=rec.name, duplicate_of=match.ref,
                                                      matched_on=match.method))
                    first = known[match.ref]
                    for field, value in record.items():
                        if first.get(field) is None and value is not None:
                            first[field] = value
                    continue

                known[record["id"]] = record
                if not match:
                    keys.append(key.model_copy(update={"ref": record["id"], "district_id": record["id"]}))

            for record in known.values():
                repo.upsert_district(self._conn, record)

            stats.update(received=len(records), stored=len(known), duplicates=len(duplicates),
                         invalid=len(invalid))
            return IngestResult(run_id=stats["run_id"], data_provenance=provenance, received=len(records),
                                stored=len(known), duplicates=duplicates, invalid=invalid)

    def match_hubspot(self, hubspot: HubSpotClient) -> MatchResult:
        """Read-only: pages through all HubSpot companies and links each district to one."""
        with tracked_run(self._conn, "match_hubspot") as stats:
            companies, after = [], None
            while True:
                page = hubspot.list_companies(limit=100, after=after,
                                              properties=["name", "domain", "state", "hubspot_owner_id"])
                companies.extend(page.results)
                after = page.paging.next.after if page.paging and page.paging.next else None
                if not after:
                    break

            company_keys = [
                MatchKey.build(c.id, domain=c.properties.get("domain"), name=c.properties.get("name"),
                               state=c.properties.get("state"))
                for c in companies
            ]
            matched, unmatched = [], []
            for row in repo.list_districts(self._conn):
                target = MatchKey(ref=row["id"], domain=row["domain"], normalized_name=row["normalized_name"],
                                  state=row["state"])
                m = find_match(target, company_keys)
                repo.set_hubspot_match(self._conn, row["id"], m.ref if m else None, m.method if m else None)
                owner = next((c.properties.get("hubspot_owner_id") for c in companies if m and c.id == m.ref), None)
                repo.set_hubspot_owner(self._conn, row["id"], owner)
                if m:
                    matched.append({"district_id": row["id"], "hubspot_company_id": m.ref, "method": m.method})
                else:
                    unmatched.append(row["id"])

            stats.update(hubspot_companies=len(companies), matched=len(matched), unmatched=len(unmatched))
            return MatchResult(run_id=stats["run_id"], hubspot_companies=len(companies), matched=matched,
                               unmatched_districts=unmatched)

    def list(self) -> list[District]:
        return [row_to_district(r) for r in repo.list_districts(self._conn)]

    def get(self, district_id: str) -> District | None:
        row = repo.get_district(self._conn, district_id)
        return row_to_district(row) if row else None
