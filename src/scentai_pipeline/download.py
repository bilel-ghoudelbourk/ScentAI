from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .catalog import ROOT_DIR, load_source_registry_payload

RAW_DIR = ROOT_DIR / "data" / "raw"
ARTIFACTS_DIR = ROOT_DIR / "artifacts"
DEFAULT_PRIORITIES = ("P0",)
CHUNK_SIZE = 1024 * 1024


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _download_file(url: str, destination: Path, timeout: int) -> int:
    request = Request(
        url,
        headers={
            "User-Agent": "ScentAI/0.1 dataset bootstrap",
            "Accept": "*/*",
        },
    )
    total_bytes = 0
    with urlopen(request, timeout=timeout) as response, destination.open("wb") as handle:
        while chunk := response.read(CHUNK_SIZE):
            handle.write(chunk)
            total_bytes += len(chunk)
    return total_bytes


def _manual_report_entry(source: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_id": source["source_id"],
        "name": source["name"],
        "priority": source["priority"],
        "source_url": source["source_url"],
        "manual_steps": source["download"].get("manual_steps", []),
    }


def _select_sources(
    payload: dict[str, Any],
    source_ids: list[str],
    priorities: list[str],
    include_manual: bool,
) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    source_lookup = {source["source_id"]: source for source in payload["sources"]}

    if source_ids:
        for source_id in source_ids:
            if source_id not in source_lookup:
                raise KeyError(f"Unknown source_id: {source_id}")
            selected.append(source_lookup[source_id])
        return selected

    allowed_priorities = set(priorities or DEFAULT_PRIORITIES)
    for source in payload["sources"]:
        if source["priority"] not in allowed_priorities:
            continue
        if source["download"]["access"] == "manual" and not include_manual:
            continue
        selected.append(source)
    return selected


def _write_manifest(source_dir: Path, manifest: dict[str, Any]) -> None:
    manifest_path = source_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _download_source(source: dict[str, Any], force: bool, timeout: int) -> dict[str, Any]:
    source_dir = RAW_DIR / source["source_id"]
    source_dir.mkdir(parents=True, exist_ok=True)

    artifact_results: list[dict[str, Any]] = []
    for artifact in source["download"].get("artifacts", []):
        destination = source_dir / artifact["filename"]
        if destination.exists() and not force:
            artifact_results.append(
                {
                    "filename": artifact["filename"],
                    "url": artifact["url"],
                    "format": artifact["format"],
                    "status": "skipped_existing",
                    "size_bytes": destination.stat().st_size,
                    "sha256": _sha256_file(destination),
                    "downloaded_at": None,
                }
            )
            continue

        try:
            size_bytes = _download_file(artifact["url"], destination, timeout=timeout)
        except (HTTPError, URLError) as exc:
            if destination.exists():
                destination.unlink()
            artifact_results.append(
                {
                    "filename": artifact["filename"],
                    "url": artifact["url"],
                    "format": artifact["format"],
                    "status": "failed",
                    "error": str(exc),
                }
            )
            continue

        artifact_results.append(
            {
                "filename": artifact["filename"],
                "url": artifact["url"],
                "format": artifact["format"],
                "status": "downloaded",
                "size_bytes": size_bytes,
                "sha256": _sha256_file(destination),
                "downloaded_at": _utc_now(),
            }
        )

    manifest = {
        "source_id": source["source_id"],
        "name": source["name"],
        "source_url": source["source_url"],
        "upstream_url": source.get("upstream_url"),
        "priority": source["priority"],
        "download_access": source["download"]["access"],
        "generated_at": _utc_now(),
        "artifacts": artifact_results,
    }
    _write_manifest(source_dir, manifest)
    return manifest


def _write_manual_report(entries: list[dict[str, Any]]) -> Path | None:
    if not entries:
        return None
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = ARTIFACTS_DIR / "manual_download_sources.json"
    report_path.write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Download known perfume datasets into data/raw.")
    parser.add_argument(
        "--source",
        action="append",
        dest="source_ids",
        default=[],
        help="Download a specific source_id. Can be provided multiple times.",
    )
    parser.add_argument(
        "--priority",
        action="append",
        dest="priorities",
        default=[],
        help="Filter by source priority, for example P0 or P1. Defaults to P0.",
    )
    parser.add_argument(
        "--include-manual",
        action="store_true",
        help="Include manual-only sources in the selection and emit a manual download report.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-download files even if they already exist.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=120,
        help="Network timeout in seconds for each file download.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the selected sources without downloading any file.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    payload = load_source_registry_payload()
    try:
        selected_sources = _select_sources(
            payload=payload,
            source_ids=args.source_ids,
            priorities=args.priorities,
            include_manual=args.include_manual,
        )
    except KeyError as exc:
        parser.error(str(exc))
        return 2

    if not selected_sources:
        print("No sources matched the selection.", file=sys.stderr)
        return 1

    manual_entries: list[dict[str, Any]] = []
    failed = 0

    for source in selected_sources:
        access = source["download"]["access"]
        if args.dry_run:
            print(f"{source['source_id']} [{source['priority']}] access={access}")
            continue

        if access == "manual":
            manual_entries.append(_manual_report_entry(source))
            print(f"Manual source queued: {source['source_id']}")
            continue

        manifest = _download_source(source=source, force=args.force, timeout=args.timeout)
        artifact_statuses = [artifact["status"] for artifact in manifest["artifacts"]]
        print(f"Processed {source['source_id']}: {artifact_statuses}")
        if any(status == "failed" for status in artifact_statuses):
            failed += 1

    report_path = _write_manual_report(manual_entries)
    if report_path is not None:
        print(f"Manual download report written to {report_path}")

    if args.dry_run:
        return 0
    if failed:
        return 1
    return 0
