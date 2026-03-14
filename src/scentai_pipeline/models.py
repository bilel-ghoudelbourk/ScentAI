from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class DatasetSource:
    source_id: str
    name: str
    source_url: str
    priority: str
    estimated_records: int | None
    source_type: str
    license: str
    status: str
    download_access: str


@dataclass(slots=True, frozen=True)
class CanonicalField:
    name: str
    type: str
    required: bool
    description: str
