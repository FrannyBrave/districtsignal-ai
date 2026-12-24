"""Deterministic K-12 GTM account enrichment.

Enriches each district record with firmographic tiering, transparent EdTech budget benchmarks,
likely buying-committee personas, and K-12 fiscal procurement timing based on district attributes
and active buying signals. All enriched attributes are explicitly labeled as derived estimates.
"""

from __future__ import annotations

from typing import Any

CATEGORY_PERSONAS: dict[str, list[str]] = {
    "literacy_curriculum": ["Chief Academic Officer", "Director of Curriculum & Instruction", "K-5 Literacy Coordinator"],
    "math_curriculum": ["Chief Academic Officer", "Director of Mathematics & STEM", "Director of Curriculum & Instruction"],
    "assessment": ["Director of Assessment & Accountability", "Chief Academic Officer", "Director of Instructional Technology"],
    "intervention": ["Director of Student Support Services", "MTSS / Intervention Coordinator", "Chief Academic Officer"],
    "professional_development": ["Director of Professional Learning", "Chief Academic Officer"],
    "edtech_platform": ["Chief Technology Officer", "Director of Instructional Technology"],
    "devices_hardware": ["Chief Technology Officer", "Director of IT Infrastructure"],
}

DEFAULT_PERSONAS = ["Chief Academic Officer", "Chief Technology Officer", "Director of Procurement"]


def enrich_district(district: dict[str, Any], signals: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Return a structured GTM enrichment profile for a K-12 district."""
    enrollment = int(district.get("enrollment") or 0)
    schools = int(district.get("schools") or 0)

    if enrollment >= 15_000:
        size_band = "Enterprise / Large Urban (15k+ students)"
        per_pupil_low, per_pupil_high = 45, 75
    elif enrollment >= 5_000:
        size_band = "Mid-Market District (5k to 15k students)"
        per_pupil_low, per_pupil_high = 40, 65
    elif enrollment > 0:
        size_band = "Small / Regional District (<5k students)"
        per_pupil_low, per_pupil_high = 35, 55
    else:
        size_band = "Unclassified (enrollment missing)"
        per_pupil_low, per_pupil_high = 0, 0

    est_low = enrollment * per_pupil_low if enrollment else None
    est_high = enrollment * per_pupil_high if enrollment else None

    personas: list[str] = []
    seen: set[str] = set()
    for sig in signals or []:
        for cat in sig.get("product_categories") or []:
            for title in CATEGORY_PERSONAS.get(cat, []):
                if title not in seen:
                    seen.add(title)
                    personas.append(title)
    if not personas:
        personas = list(DEFAULT_PERSONAS)

    avg_students_per_school = round(enrollment / schools) if enrollment and schools else None

    return {
        "district_id": district.get("id"),
        "size_band": size_band,
        "avg_students_per_school": avg_students_per_school,
        "est_edtech_budget_range_usd": [est_low, est_high] if est_low and est_high else None,
        "buying_committee": personas[:4],
        "fiscal_cycle": "K-12 July 1 to June 30 fiscal year (board approvals peak Q1/Q2)",
        "enrichment_source": "derived_k12_firmographics",
    }
