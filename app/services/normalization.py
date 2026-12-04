"""Pure normalization helpers for district names, domains, states and text."""

import hashlib
import re
from urllib.parse import urlparse

US_STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA",
    "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}
_STATE_CODES = set(US_STATES.values())

# Common district abbreviations, expanded so "Oakridge ISD" == "Oakridge Independent School District".
_ABBREVIATIONS = {
    "usd": "unified school district",
    "isd": "independent school district",
    "cisd": "consolidated independent school district",
    "sd": "school district",
    "ps": "public schools",
    "cusd": "community unit school district",
}


def normalize_state(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = value.strip()
    if cleaned.upper() in _STATE_CODES:
        return cleaned.upper()
    return US_STATES.get(cleaned.lower())


def normalize_domain(value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    raw = value.strip().lower()
    host = urlparse(raw if "://" in raw else f"//{raw}").hostname or ""
    host = host.removeprefix("www.").rstrip(".")
    return host or None


def normalize_name(value: str) -> str:
    words = re.sub(r"[^a-z0-9 ]+", " ", value.lower()).split()
    expanded = " ".join(_ABBREVIATIONS.get(w, w) for w in words)
    return re.sub(r"\s+", " ", expanded).strip()


def content_hash(text: str) -> str:
    """Hash of whitespace- and case-normalized text: catches exact reposts/copies."""
    normalized = re.sub(r"\s+", " ", text).strip().lower()
    return hashlib.sha256(normalized.encode()).hexdigest()
