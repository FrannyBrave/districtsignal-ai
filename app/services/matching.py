"""Account matching: stable identifiers first, then progressively weaker keys.

Order (strongest first):
  1. district_id (e.g. NCES LEA ID)          -> method "district_id"
  2. normalized web domain                   -> method "domain"
  3. normalized name + state, exact          -> method "name_state"
  4. normalized name + state, fuzzy >= 0.92  -> method "name_state_fuzzy"
"""

from collections.abc import Iterable
from difflib import SequenceMatcher

from pydantic import BaseModel

from app.services.normalization import normalize_domain, normalize_name, normalize_state

FUZZY_THRESHOLD = 0.92


class MatchKey(BaseModel):
    """The comparable identity of any account-like record (district, CRM company, signal)."""

    ref: str  # the record's own ID in its source system
    district_id: str | None = None
    domain: str | None = None
    normalized_name: str | None = None
    state: str | None = None

    @classmethod
    def build(
        cls,
        ref: str,
        *,
        district_id: str | None = None,
        domain: str | None = None,
        name: str | None = None,
        state: str | None = None,
    ) -> "MatchKey":
        return cls(
            ref=ref,
            district_id=district_id,
            domain=normalize_domain(domain),
            normalized_name=normalize_name(name) if name else None,
            state=normalize_state(state),
        )


class Match(BaseModel):
    ref: str
    method: str


def find_match(target: MatchKey, candidates: Iterable[MatchKey]) -> Match | None:
    pool = list(candidates)

    if target.district_id:
        for c in pool:
            if c.district_id == target.district_id:
                return Match(ref=c.ref, method="district_id")
    if target.domain:
        for c in pool:
            if c.domain == target.domain:
                return Match(ref=c.ref, method="domain")
    if target.normalized_name and target.state:
        same_state = [c for c in pool if c.state == target.state and c.normalized_name]
        for c in same_state:
            if c.normalized_name == target.normalized_name:
                return Match(ref=c.ref, method="name_state")
        best = max(
            same_state,
            key=lambda c: SequenceMatcher(None, c.normalized_name, target.normalized_name).ratio(),
            default=None,
        )
        if best and SequenceMatcher(None, best.normalized_name, target.normalized_name).ratio() >= FUZZY_THRESHOLD:
            return Match(ref=best.ref, method="name_state_fuzzy")
    return None
