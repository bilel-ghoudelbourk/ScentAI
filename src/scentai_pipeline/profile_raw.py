from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .catalog import ROOT_DIR

RAW_DIR = ROOT_DIR / "data" / "raw"
ARTIFACTS_DIR = ROOT_DIR / "artifacts"


def _read_text_lines(path: Path, encodings: tuple[str, ...] = ("utf-8-sig", "utf-8", "latin-1")) -> tuple[list[str], str]:
    last_error: Exception | None = None
    for encoding in encodings:
        try:
            return path.read_text(encoding=encoding).splitlines(), encoding
        except UnicodeDecodeError as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    raise RuntimeError(f"Unable to read {path}")


def _detect_csv_encoding_and_dialect(path: Path) -> tuple[str, csv.Dialect]:
    last_error: Exception | None = None
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with path.open("r", encoding=encoding, newline="") as handle:
                sample = handle.read(8192)
            if not sample:
                return encoding, csv.get_dialect("excel")
            first_line = sample.splitlines()[0] if sample.splitlines() else sample
            if first_line.count("|") > first_line.count(","):
                class PipeDialect(csv.Dialect):
                    delimiter = "|"
                    quotechar = '"'
                    doublequote = True
                    skipinitialspace = False
                    lineterminator = "\n"
                    quoting = csv.QUOTE_MINIMAL

                return encoding, PipeDialect
            if first_line.count(";") > first_line.count(","):
                class SemicolonDialect(csv.Dialect):
                    delimiter = ";"
                    quotechar = '"'
                    doublequote = True
                    skipinitialspace = False
                    lineterminator = "\n"
                    quoting = csv.QUOTE_MINIMAL

                return encoding, SemicolonDialect
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            except csv.Error:
                dialect = csv.get_dialect("excel")
            return encoding, dialect
        except UnicodeDecodeError as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    raise RuntimeError(f"Unable to read {path}")


def _profile_csv(path: Path) -> dict[str, Any]:
    encoding, dialect = _detect_csv_encoding_and_dialect(path)
    with path.open("r", encoding=encoding, newline="") as handle:
        reader = csv.reader(handle, dialect)
        header = next(reader, [])
        row_count = sum(1 for _ in reader)
    return {
        "file_type": "csv",
        "encoding": encoding,
        "delimiter": dialect.delimiter,
        "columns": header,
        "column_count": len(header),
        "row_count": row_count,
    }


def _profile_markdown(path: Path) -> dict[str, Any]:
    lines, encoding = _read_text_lines(path)
    return {
        "file_type": "markdown",
        "encoding": encoding,
        "line_count": len(lines),
    }


def _profile_parquet(path: Path) -> dict[str, Any]:
    return {
        "file_type": "parquet",
        "row_count": None,
        "profiling_note": "Install pyarrow or duckdb later to extract row counts and schema details.",
    }


def _profile_file(path: Path) -> dict[str, Any]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return _profile_csv(path)
    if suffix == ".md":
        return _profile_markdown(path)
    if suffix == ".parquet":
        return _profile_parquet(path)
    return {
        "file_type": suffix.lstrip(".") or "unknown",
        "profiling_note": "No profiler implemented for this file type yet.",
    }


def profile_raw_datasets() -> dict[str, Any]:
    sources: list[dict[str, Any]] = []
    for manifest_path in sorted(RAW_DIR.glob("*/manifest.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        source_dir = manifest_path.parent
        artifacts: list[dict[str, Any]] = []
        for artifact in manifest.get("artifacts", []):
            artifact_path = source_dir / artifact["filename"]
            profile = None
            if artifact_path.exists() and artifact["status"] in {"downloaded", "skipped_existing"}:
                profile = _profile_file(artifact_path)
            artifacts.append(
                {
                    "filename": artifact["filename"],
                    "status": artifact["status"],
                    "size_bytes": artifact_path.stat().st_size if artifact_path.exists() else None,
                    "profile": profile,
                }
            )
        sources.append(
            {
                "source_id": manifest["source_id"],
                "name": manifest["name"],
                "priority": manifest["priority"],
                "artifacts": artifacts,
            }
        )
    return {
        "generated_at": datetime.fromtimestamp(RAW_DIR.stat().st_mtime, tz=timezone.utc)
        .replace(microsecond=0)
        .isoformat(),
        "sources": sources,
    }


def write_raw_profile() -> Path:
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    output_path = ARTIFACTS_DIR / "raw_dataset_profile.json"
    payload = profile_raw_datasets()
    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return output_path
