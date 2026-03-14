from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import DatasetSource

ROOT_DIR = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT_DIR / "configs"


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_source_registry_payload() -> dict[str, Any]:
    return _load_json(CONFIG_DIR / "source_registry.json")


def load_source_registry() -> list[DatasetSource]:
    payload = load_source_registry_payload()
    return [
        DatasetSource(
            source_id=item["source_id"],
            name=item["name"],
            source_url=item["source_url"],
            priority=item["priority"],
            estimated_records=item["estimated_records"],
            source_type=item["source_type"],
            license=item["license"],
            status=item["status"],
            download_access=item["download"]["access"],
        )
        for item in payload["sources"]
    ]


def load_master_schema() -> dict[str, Any]:
    return _load_json(CONFIG_DIR / "master_schema.json")


def load_field_mapping() -> dict[str, Any]:
    return _load_json(CONFIG_DIR / "field_mapping.json")
