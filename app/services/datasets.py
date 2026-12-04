"""Load a JSON dataset file that declares its provenance (synthetic vs verified public data)."""

import json
from pathlib import Path


class DatasetError(Exception):
    """The dataset file is missing, unreadable, or does not declare valid provenance."""


def load_dataset(path: str, records_key: str) -> tuple[list[dict], str]:
    try:
        payload = json.loads(Path(path).read_text())
    except FileNotFoundError as exc:
        raise DatasetError(f"Dataset file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise DatasetError(f"Dataset file is not valid JSON: {path} ({exc.msg}, line {exc.lineno})") from exc
    provenance = payload.get("data_provenance")
    if provenance not in ("synthetic", "verified_public"):
        raise DatasetError(f"{path} must declare data_provenance: 'synthetic' or 'verified_public'")
    records = payload.get(records_key)
    if not isinstance(records, list):
        raise DatasetError(f"{path} must contain a '{records_key}' list")
    return records, provenance
