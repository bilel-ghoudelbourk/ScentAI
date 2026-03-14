from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import html
import json
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:  # pragma: no cover - optional dependency
    pa = None
    pq = None

from .catalog import ROOT_DIR

RAW_DIR = ROOT_DIR / "data" / "raw"
STAGING_DIR = ROOT_DIR / "data" / "staging"
MASTER_DIR = ROOT_DIR / "data" / "master"
ARTIFACTS_DIR = ROOT_DIR / "artifacts"

SOURCE_PRIORITY = {
    "fragdb_sample": 100,
    "parfumo_tidytuesday": 95,
    "kaggle_fragrantica_direct": 93,
    "fragrantica_open_combined": 90,
    "kaggle_aromo_direct": 88,
    "goldenscent_final_df": 85,
    "doevent_perfume": 80,
}

IMAGE_PRIORITY = {
    "goldenscent_final_df": 100,
    "fragrantica_open_combined": 95,
    "fragdb_sample": 90,
    "parfumo_tidytuesday": 40,
    "doevent_perfume": 30,
}

CONCENTRATION_ALIASES = {
    "eau de parfum": "EDP",
    "eau de toilette": "EDT",
    "eau de cologne": "EDC",
    "extrait de parfum": "Extrait",
    "parfum": "Parfum",
    "extrait": "Extrait",
    "edp": "EDP",
    "edt": "EDT",
    "edc": "EDC",
    "cologne": "Cologne",
    "парфюмерная вода": "EDP",
    "туалетная вода": "EDT",
    "духи": "Parfum",
    "одеколон": "EDC",
}

NAME_NOISE_PATTERNS = [
    r"\bfor women and men\b",
    r"\bfor women\b",
    r"\bfor men\b",
    r"\bpour femme\b",
    r"\bpour homme\b",
    r"\bwomen\b",
    r"\bmen\b",
    r"\bunisex\b",
    r"\bgift set\b",
    r"\bset\b",
    r"\b\d+\s*ml\b",
]


@dataclass(slots=True)
class RelationCandidate:
    source_id: str
    source_external_id: str
    relation_type: str
    target_source_id: str
    target_external_id: str
    confidence: float


@dataclass(slots=True)
class ReviewCandidate:
    source_id: str
    source_name: str
    raw_external_id: str
    match_brand: str
    match_name: str
    rating: float | None
    review_text: str
    review_date: str | None
    review_hash: str


@dataclass(slots=True)
class StagingPerfumeRecord:
    source_id: str
    source_name: str
    source_priority: int
    raw_external_id: str
    source_record_url: str | None
    display_name: str
    brand: str
    canonical_name: str
    match_name: str
    match_brand: str
    concentration: str | None
    release_year: int | None
    gender: str | None
    perfumer_list: list[str] = field(default_factory=list)
    top_notes: list[str] = field(default_factory=list)
    heart_notes: list[str] = field(default_factory=list)
    base_notes: list[str] = field(default_factory=list)
    other_notes: list[str] = field(default_factory=list)
    main_accords: list[str] = field(default_factory=list)
    olfactive_family: list[str] = field(default_factory=list)
    olfactive_subfamily: list[str] = field(default_factory=list)
    description: str | None = None
    rating: float | None = None
    rating_count: int | None = None
    longevity: str | None = None
    sillage: str | None = None
    season: list[str] = field(default_factory=list)
    occasion: list[str] = field(default_factory=list)
    official_image_url: str | None = None
    community_image_url: str | None = None
    generated_cover_url: str | None = None


@dataclass(slots=True)
class Cluster:
    perfume_id: str
    source_ids: set[str] = field(default_factory=set)
    source_urls: set[str] = field(default_factory=set)
    raw_external_ids: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    display_name: str = ""
    display_name_score: int = -1
    brand: str = ""
    brand_score: int = -1
    canonical_name: str = ""
    match_name: str = ""
    match_brand: str = ""
    concentration: str | None = None
    concentration_score: int = -1
    year_counter: Counter[int] = field(default_factory=Counter)
    gender_counter: Counter[str] = field(default_factory=Counter)
    perfumer_counter: Counter[str] = field(default_factory=Counter)
    top_notes: Counter[str] = field(default_factory=Counter)
    heart_notes: Counter[str] = field(default_factory=Counter)
    base_notes: Counter[str] = field(default_factory=Counter)
    other_notes: Counter[str] = field(default_factory=Counter)
    accord_counter: Counter[str] = field(default_factory=Counter)
    family_counter: Counter[str] = field(default_factory=Counter)
    subfamily_counter: Counter[str] = field(default_factory=Counter)
    season_counter: Counter[str] = field(default_factory=Counter)
    occasion_counter: Counter[str] = field(default_factory=Counter)
    descriptions: list[tuple[int, str]] = field(default_factory=list)
    rating_weighted_sum: float = 0.0
    rating_weight: int = 0
    longevity_counter: Counter[str] = field(default_factory=Counter)
    sillage_counter: Counter[str] = field(default_factory=Counter)
    image_candidates: list[tuple[int, str, str, str]] = field(default_factory=list)


def resolve_existing_path(*candidates: Path) -> Path:
    for candidate in candidates:
        if candidate.exists():
            return candidate
    joined = ", ".join(str(candidate) for candidate in candidates)
    raise FileNotFoundError(f"No source file found. Checked: {joined}")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def clean_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = html.unescape(str(value)).replace("\xa0", " ").strip()
    if normalized.lower() in {"", "na", "n/a", "none", "null", "unknown"}:
        return None
    normalized = re.sub(r"<[^>]+>", " ", normalized)
    normalized = clean_whitespace(normalized)
    return normalized or None


def strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    return "".join(character for character in normalized if not unicodedata.combining(character))


def slugify(value: str) -> str:
    ascii_value = strip_accents(value).lower()
    ascii_value = re.sub(r"[^a-z0-9]+", "-", ascii_value)
    return ascii_value.strip("-")


def normalize_match_brand(value: str | None) -> str:
    text_value = clean_text(value) or ""
    text_value = re.sub(r"\s*-\s*perfume\b", "", text_value, flags=re.IGNORECASE)
    text_value = re.sub(r"^\s*by\s+", "", text_value, flags=re.IGNORECASE)
    text_value = strip_accents(text_value).lower().replace("&", " and ")
    text_value = re.sub(r"[\W_]+", " ", text_value, flags=re.UNICODE)
    return clean_whitespace(text_value)


def normalize_concentration(value: str | None) -> str | None:
    text_value = clean_text(value)
    if text_value is None:
        return None
    lowered_text = clean_whitespace(text_value.lower())
    for phrase, canonical in CONCENTRATION_ALIASES.items():
        if phrase in lowered_text:
            return canonical
    normalized = strip_accents(text_value).lower()
    normalized = re.sub(r"[\W_]+", " ", normalized, flags=re.UNICODE)
    normalized = clean_whitespace(normalized)
    for phrase, canonical in CONCENTRATION_ALIASES.items():
        if phrase in normalized:
            return canonical
    return text_value.title()


def normalize_match_name(value: str | None, brand: str | None = None) -> str:
    text_value = clean_text(value) or ""
    lowered = strip_accents(text_value).lower()
    if brand:
        brand_value = strip_accents(clean_text(brand) or "").lower()
        if brand_value and lowered.startswith(brand_value):
            lowered = lowered[len(brand_value) :].strip()
    lowered = lowered.replace("&", " and ")
    for pattern in NAME_NOISE_PATTERNS:
        lowered = re.sub(pattern, " ", lowered, flags=re.IGNORECASE)
    for phrase in CONCENTRATION_ALIASES:
        lowered = re.sub(rf"\b{re.escape(phrase)}\b", " ", lowered, flags=re.IGNORECASE)
    lowered = re.sub(r"[\W_]+", " ", lowered, flags=re.UNICODE)
    lowered = clean_whitespace(lowered)
    return lowered


def parse_int(value: Any) -> int | None:
    text_value = clean_text(str(value) if value is not None else None)
    if text_value is None:
        return None
    try:
        parsed = int(float(text_value))
    except ValueError:
        return None
    return parsed


def parse_float(value: Any) -> float | None:
    text_value = clean_text(str(value) if value is not None else None)
    if text_value is None:
        return None
    try:
        return float(text_value)
    except ValueError:
        return None


def parse_float_flexible(value: Any) -> float | None:
    text_value = clean_text(str(value) if value is not None else None)
    if text_value is None:
        return None
    match = re.search(r"-?\d+(?:[.,]\d+)?", text_value)
    if not match:
        return None
    numeric_text = match.group(0)
    if "," in numeric_text and "." not in numeric_text:
        numeric_text = numeric_text.replace(",", ".")
    try:
        return float(numeric_text)
    except ValueError:
        return None


def parse_count(value: Any) -> int | None:
    text_value = clean_text(str(value) if value is not None else None)
    if text_value is None:
        return None
    digits = re.findall(r"\d+", text_value)
    if not digits:
        return None
    try:
        return int("".join(digits))
    except ValueError:
        return None


def parse_literal(value: str | None) -> Any:
    text_value = clean_text(value)
    if text_value is None:
        return None
    if not text_value.startswith(("[", "{", "(")):
        return None
    try:
        return ast.literal_eval(text_value)
    except (ValueError, SyntaxError):
        return None


def split_text_list(value: str | None) -> list[str]:
    text_value = clean_text(value)
    if text_value is None:
        return []
    literal = parse_literal(text_value)
    if isinstance(literal, list):
        return [item for item in (clean_text(str(entry)) for entry in literal) if item]
    if isinstance(literal, dict):
        return [key for key, _score in sorted(literal.items(), key=lambda item: float(item[1]), reverse=True)]
    parts = re.split(r"\s*[;,]\s*", text_value)
    cleaned_parts = [clean_text(part) for part in parts]
    return [part for part in cleaned_parts if part]


def sort_unique(values: Iterable[str]) -> list[str]:
    unique_values = []
    seen: set[str] = set()
    for value in values:
        cleaned = clean_text(value)
        if cleaned is None:
            continue
        lowered = cleaned.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        unique_values.append(cleaned)
    return unique_values


def dominant_label_from_mapping(value: str | None) -> str | None:
    text_value = clean_text(value)
    if text_value is None:
        return None
    literal = parse_literal(text_value)
    if isinstance(literal, dict) and literal:
        label, _count = max(literal.items(), key=lambda item: float(item[1]))
        return clean_text(str(label))
    best_label = None
    best_score = -1.0
    for chunk in text_value.split(";"):
        if ":" not in chunk:
            continue
        parts = [part.strip() for part in chunk.split(":") if part.strip()]
        if len(parts) < 2:
            continue
        label = clean_text(parts[0])
        numeric_values: list[float] = []
        for part in parts[1:]:
            try:
                numeric_values.append(float(part))
            except ValueError:
                continue
        if label is None or not numeric_values:
            continue
        score = numeric_values[0]
        if score > best_score:
            best_score = score
            best_label = label
    return best_label


def top_labels_from_mapping(value: str | None, limit: int = 2) -> list[str]:
    text_value = clean_text(value)
    if text_value is None:
        return []
    literal = parse_literal(text_value)
    if isinstance(literal, dict) and literal:
        ordered = sorted(literal.items(), key=lambda item: float(item[1]), reverse=True)
        return [clean_text(str(label)) for label, _score in ordered[:limit] if clean_text(str(label))]
    ranked_labels: list[tuple[str, float]] = []
    for chunk in text_value.split(";"):
        parts = [part.strip() for part in chunk.split(":") if part.strip()]
        if len(parts) < 2:
            continue
        label = clean_text(parts[0])
        numeric_values: list[float] = []
        for part in parts[1:]:
            try:
                numeric_values.append(float(part))
            except ValueError:
                continue
        if label is None or not numeric_values:
            continue
        ranked_labels.append((label, numeric_values[0]))
    ranked_labels.sort(key=lambda item: item[1], reverse=True)
    return [label for label, _score in ranked_labels[:limit]]


def parse_rating_and_count(value: str | None, fallback_count: Any = None) -> tuple[float | None, int | None]:
    text_value = clean_text(value)
    if text_value and ";" in text_value:
        parts = text_value.split(";")
        rating_value = parse_float(parts[0])
        rating_count = parse_int(parts[1]) if len(parts) > 1 else parse_int(fallback_count)
        return rating_value, rating_count
    return parse_float(text_value), parse_int(fallback_count)


def parse_fragdb_brand(value: str | None) -> str | None:
    text_value = clean_text(value)
    if text_value is None:
        return None
    return clean_text(text_value.split(";")[0])


def parse_fragdb_perfumers(value: str | None) -> list[str]:
    text_value = clean_text(value)
    if text_value is None:
        return []
    tokens = [token.strip() for token in text_value.split(";") if token.strip()]
    names = []
    for token in tokens:
        if re.fullmatch(r"p\d+", token.lower()):
            continue
        names.append(token)
    return sort_unique(names)


def parse_fragdb_notes_pyramid(value: str | None) -> dict[str, list[str]]:
    text_value = clean_text(value)
    if text_value is None:
        return {"top": [], "middle": [], "base": []}
    notes_by_role: dict[str, list[str]] = {"top": [], "middle": [], "base": []}
    for role in ("top", "middle", "base"):
        pattern = rf"{role}\((.*?)\)(?=(?:top|middle|base)\(|$)"
        match = re.search(pattern, text_value, flags=re.IGNORECASE)
        if not match:
            continue
        section = match.group(1)
        extracted_notes = []
        for entry in section.split(";"):
            note_name = clean_text(entry.split(",")[0] if "," in entry else entry)
            if note_name:
                extracted_notes.append(note_name)
        notes_by_role[role] = sort_unique(extracted_notes)
    return notes_by_role


def parse_fragdb_accords(value: str | None, accord_lookup: dict[str, str]) -> list[str]:
    text_value = clean_text(value)
    if text_value is None:
        return []
    accords = []
    for chunk in text_value.split(";"):
        accord_id = chunk.split(":")[0].strip()
        accord_name = accord_lookup.get(accord_id)
        if accord_name:
            accords.append(accord_name)
    return sort_unique(accords)


def split_family_text(value: str | None) -> list[str]:
    text_value = clean_text(value)
    if text_value is None:
        return []
    parts = re.split(r"[,/]|(?<!^)\s+(?=[A-Z])", text_value)
    cleaned_parts = [clean_text(part.title()) for part in parts]
    return [part for part in cleaned_parts if part]


def normalize_gender(value: str | None) -> str | None:
    text_value = clean_text(value)
    if text_value is None:
        return None
    lowered = strip_accents(text_value).lower()
    if lowered in {"for women and men", "women and men", "unisex"}:
        return "unisex"
    if lowered in {"for women", "women", "female"}:
        return "women"
    if lowered in {"for men", "men", "male"}:
        return "men"
    if lowered in {"more female", "more women"}:
        return "women"
    if lowered in {"more male"}:
        return "men"
    return text_value.lower()


def parse_parfumo_perfumers(value: str | None) -> list[str]:
    text_value = clean_text(value)
    if text_value is None:
        return []
    return sort_unique(re.split(r"\s*/\s*", text_value))


def parse_notes_from_string(value: str | None) -> list[str]:
    text_value = clean_text(value)
    if text_value is None:
        return []
    return sort_unique(re.split(r"\s*,\s*", text_value))


def parse_notes_clause(value: str | None) -> list[str]:
    text_value = clean_text(value)
    if text_value is None:
        return []
    text_value = re.sub(r"\s+\band\b\s+", ", ", text_value, flags=re.IGNORECASE)
    return sort_unique(re.split(r"\s*,\s*", text_value))


def parse_year_from_description(value: str | None) -> int | None:
    text_value = clean_text(value)
    if text_value is None:
        return None
    match = re.search(r"\b(?:launched|released|introduced)\s+in\s+(\d{4})\b", text_value, flags=re.IGNORECASE)
    if not match:
        return None
    return parse_int(match.group(1))


def parse_family_from_description(value: str | None) -> list[str]:
    text_value = clean_text(value)
    if text_value is None:
        return []
    match = re.search(r"\bis an?\s+(.+?)\s+fragrance\b", text_value, flags=re.IGNORECASE)
    if not match:
        return []
    return split_family_text(match.group(1))


def parse_fragrantica_description_notes(value: str | None) -> dict[str, list[str]]:
    text_value = clean_text(value)
    if text_value is None:
        return {"top": [], "middle": [], "base": []}

    patterns = {
        "top": r"Top notes?\s+(?:are|is)\s+(.+?)(?=;\s*(?:middle|heart)\s+notes?\s+(?:are|is)|;\s*base\s+notes?\s+(?:are|is)|\.$|$)",
        "middle": r"(?:Middle|Heart)\s+notes?\s+(?:are|is)\s+(.+?)(?=;\s*base\s+notes?\s+(?:are|is)|\.$|$)",
        "base": r"Base\s+notes?\s+(?:are|is)\s+(.+?)(?=\.$|$)",
    }
    parsed: dict[str, list[str]] = {"top": [], "middle": [], "base": []}
    for role, pattern in patterns.items():
        match = re.search(pattern, text_value, flags=re.IGNORECASE)
        if match:
            parsed[role] = parse_notes_clause(match.group(1))
    return parsed


def parse_fragrantica_direct_identity(raw_name: str | None, url: str | None, gender: str | None) -> tuple[str | None, str | None]:
    clean_name = clean_text(raw_name)
    clean_url = clean_text(url)
    brand = None
    slug_name = None
    if clean_url:
        match = re.search(r"/perfume/([^/]+)/([^/]+?)-\d+\.html", clean_url)
        if match:
            brand = clean_text(match.group(1).replace("-", " "))
            slug_name = clean_text(match.group(2).replace("-", " "))

    working_name = clean_name or slug_name
    if working_name is None:
        return None, brand

    gender_text = clean_text(gender)
    if gender_text:
        working_name = re.sub(rf"{re.escape(gender_text)}\s*$", "", working_name, flags=re.IGNORECASE).strip()

    if brand:
        working_name = re.sub(rf"{re.escape(brand)}\s*$", "", working_name, flags=re.IGNORECASE).strip()

    display_name = clean_text(working_name) or slug_name or clean_name
    return display_name, brand


def is_useful_image_url(value: str | None) -> bool:
    text_value = clean_text(value)
    return bool(text_value and text_value.startswith("http"))


def is_perfume_product_type(value: str | None) -> bool:
    text_value = clean_text(value)
    if text_value is None:
        return True
    lowered = strip_accents(text_value).lower()
    if "set" in lowered or "room spray" in lowered or "home" in lowered:
        return False
    if "perfume" in lowered or "fragrance" in lowered:
        return True
    return lowered in {"edp", "edt", "parfum", "extrait", "cologne"}


def safe_external_id(*parts: Any) -> str:
    joined = "|".join(str(part) for part in parts if clean_text(str(part)) is not None)
    return joined or hashlib.sha1(repr(parts).encode("utf-8")).hexdigest()[:16]


def stable_hash(payload: Any) -> str:
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(serialized.encode("utf-8")).hexdigest()


def build_perfume_id(match_brand: str, match_name: str, concentration: str | None) -> str:
    key = f"{match_brand}|{match_name}|{concentration or 'unknown'}"
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]
    slug = slugify(f"{match_brand}-{match_name}-{concentration or 'unknown'}")[:50]
    return f"perf_{slug}_{digest}"


def value_selection_score(source_priority: int, value: str | None) -> int:
    if not value:
        return -1
    score = source_priority * 10
    score += min(len(value), 60)
    if value.isupper():
        score -= 10
    return score


def canonicalize_record(
    source_id: str,
    source_name: str,
    raw_external_id: str,
    source_record_url: str | None,
    display_name: str,
    brand: str,
    concentration: str | None = None,
    release_year: int | None = None,
    gender: str | None = None,
    perfumer_list: list[str] | None = None,
    top_notes: list[str] | None = None,
    heart_notes: list[str] | None = None,
    base_notes: list[str] | None = None,
    other_notes: list[str] | None = None,
    main_accords: list[str] | None = None,
    olfactive_family: list[str] | None = None,
    olfactive_subfamily: list[str] | None = None,
    description: str | None = None,
    rating: float | None = None,
    rating_count: int | None = None,
    longevity: str | None = None,
    sillage: str | None = None,
    season: list[str] | None = None,
    occasion: list[str] | None = None,
    official_image_url: str | None = None,
    community_image_url: str | None = None,
    generated_cover_url: str | None = None,
) -> StagingPerfumeRecord | None:
    clean_display_name = clean_text(display_name)
    clean_brand = clean_text(brand)
    if clean_display_name is None or clean_brand is None:
        return None
    normalized_concentration = normalize_concentration(concentration)
    match_brand = normalize_match_brand(clean_brand)
    match_name = normalize_match_name(clean_display_name, clean_brand)
    if not match_brand or not match_name:
        return None
    source_priority = SOURCE_PRIORITY[source_id]
    return StagingPerfumeRecord(
        source_id=source_id,
        source_name=source_name,
        source_priority=source_priority,
        raw_external_id=raw_external_id,
        source_record_url=clean_text(source_record_url),
        display_name=clean_display_name,
        brand=clean_brand,
        canonical_name=match_name,
        match_name=match_name,
        match_brand=match_brand,
        concentration=normalized_concentration,
        release_year=release_year,
        gender=normalize_gender(gender),
        perfumer_list=sort_unique(perfumer_list or []),
        top_notes=sort_unique(top_notes or []),
        heart_notes=sort_unique(heart_notes or []),
        base_notes=sort_unique(base_notes or []),
        other_notes=sort_unique(other_notes or []),
        main_accords=sort_unique(main_accords or []),
        olfactive_family=sort_unique(olfactive_family or []),
        olfactive_subfamily=sort_unique(olfactive_subfamily or []),
        description=clean_text(description),
        rating=rating,
        rating_count=rating_count,
        longevity=clean_text(longevity),
        sillage=clean_text(sillage),
        season=sort_unique(season or []),
        occasion=sort_unique(occasion or []),
        official_image_url=clean_text(official_image_url),
        community_image_url=clean_text(community_image_url),
        generated_cover_url=clean_text(generated_cover_url),
    )


def load_csv_rows(path: Path, delimiter: str = ",") -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=delimiter)
        return list(reader)


def load_parfumo_records() -> tuple[list[StagingPerfumeRecord], list[RelationCandidate], list[ReviewCandidate]]:
    path = RAW_DIR / "parfumo_tidytuesday" / "parfumo_data_clean.csv"
    rows = load_csv_rows(path)
    staging_records: list[StagingPerfumeRecord] = []
    for row in rows:
        record = canonicalize_record(
            source_id="parfumo_tidytuesday",
            source_name="Parfumo Fragrance Dataset (TidyTuesday mirror)",
            raw_external_id=safe_external_id(row.get("Number"), row.get("URL")),
            source_record_url=row.get("URL"),
            display_name=row.get("Name", ""),
            brand=row.get("Brand", ""),
            concentration=row.get("Concentration"),
            release_year=parse_int(row.get("Release_Year")),
            perfumer_list=parse_parfumo_perfumers(row.get("Perfumers")),
            top_notes=parse_notes_from_string(row.get("Top_Notes")),
            heart_notes=parse_notes_from_string(row.get("Middle_Notes")),
            base_notes=parse_notes_from_string(row.get("Base_Notes")),
            main_accords=parse_notes_from_string(row.get("Main_Accords")),
            rating=parse_float_flexible(row.get("Rating_Value")),
            rating_count=parse_count(row.get("Rating_Count")),
        )
        if record:
            staging_records.append(record)
    return staging_records, [], []


def load_kaggle_fragrantica_records() -> tuple[list[StagingPerfumeRecord], list[RelationCandidate], list[ReviewCandidate]]:
    path = resolve_existing_path(RAW_DIR / "kaggle_fragrantica_direct" / "fra_perfumes.csv")
    rows = load_csv_rows(path)
    staging_records: list[StagingPerfumeRecord] = []
    for row in rows:
        display_name, brand = parse_fragrantica_direct_identity(row.get("Name"), row.get("url"), row.get("Gender"))
        description = row.get("Description")
        parsed_notes = parse_fragrantica_description_notes(description)
        record = canonicalize_record(
            source_id="kaggle_fragrantica_direct",
            source_name="Kaggle Fragrantica.com Fragrance Dataset",
            raw_external_id=safe_external_id(row.get("url")),
            source_record_url=row.get("url"),
            display_name=display_name or row.get("Name", ""),
            brand=brand or "",
            release_year=parse_year_from_description(description),
            gender=row.get("Gender"),
            perfumer_list=split_text_list(row.get("Perfumers")),
            top_notes=parsed_notes["top"],
            heart_notes=parsed_notes["middle"],
            base_notes=parsed_notes["base"],
            main_accords=split_text_list(row.get("Main Accords")),
            olfactive_family=parse_family_from_description(description),
            description=description,
            rating=parse_float_flexible(row.get("Rating Value")),
            rating_count=parse_count(row.get("Rating Count")),
        )
        if record:
            staging_records.append(record)
    return staging_records, [], []


def load_fragrantica_open_records() -> tuple[list[StagingPerfumeRecord], list[RelationCandidate], list[ReviewCandidate]]:
    path = RAW_DIR / "fragrantica_open_combined" / "perfume_data_combined.csv"
    rows = load_csv_rows(path)
    staging_records: list[StagingPerfumeRecord] = []
    for row in rows:
        record = canonicalize_record(
            source_id="fragrantica_open_combined",
            source_name="Fragrantica-derived combined CSV",
            raw_external_id=safe_external_id(row.get("company"), row.get("name")),
            source_record_url=None,
            display_name=row.get("name", ""),
            brand=row.get("company", ""),
            gender=row.get("for_gender"),
            top_notes=split_text_list(row.get("top notes")),
            heart_notes=split_text_list(row.get("middle notes")),
            base_notes=split_text_list(row.get("base notes")),
            main_accords=split_text_list(row.get("main accords")),
            description=row.get("description"),
            rating=parse_float_flexible(row.get("rating")),
            rating_count=parse_count(row.get("number_votes")),
            longevity=dominant_label_from_mapping(row.get("longevity")),
            sillage=dominant_label_from_mapping(row.get("sillage")),
            community_image_url=row.get("image"),
        )
        if record:
            staging_records.append(record)
    return staging_records, [], []


def load_goldenscent_records() -> tuple[list[StagingPerfumeRecord], list[RelationCandidate], list[ReviewCandidate]]:
    path = RAW_DIR / "goldenscent_final_df" / "final_df.csv"
    rows = load_csv_rows(path)
    staging_records: list[StagingPerfumeRecord] = []
    for row in rows:
        if not is_perfume_product_type(row.get("Product_Type")):
            continue
        record = canonicalize_record(
            source_id="goldenscent_final_df",
            source_name="Goldenscent product dataset",
            raw_external_id=safe_external_id(row.get("Brand"), row.get("Name"), row.get("Size")),
            source_record_url=None,
            display_name=row.get("Name", ""),
            brand=row.get("Brand", ""),
            concentration=row.get("Concentration"),
            release_year=parse_int(row.get("Year")),
            gender=row.get("Gender"),
            top_notes=parse_notes_from_string(row.get("Top_note")),
            heart_notes=parse_notes_from_string(row.get("Middle_note")),
            base_notes=parse_notes_from_string(row.get("Base_note")),
            main_accords=parse_notes_from_string(row.get("Fragrance_Family")),
            olfactive_family=parse_notes_from_string(row.get("Fragrance_Family")),
            description=row.get("Description"),
            rating=parse_float_flexible(row.get("Rate")),
            rating_count=parse_count(row.get("Rating_count")),
            season=[],
            occasion=parse_notes_from_string(row.get("Character_x")),
            community_image_url=row.get("image"),
        )
        if record:
            staging_records.append(record)
    return staging_records, [], []


def load_kaggle_aromo_records() -> tuple[list[StagingPerfumeRecord], list[RelationCandidate], list[ReviewCandidate]]:
    path = resolve_existing_path(
        RAW_DIR / "kaggle_aromo_direct" / "aromo_ru.csv",
        RAW_DIR / "aromo-ru-fragrance-dataset" / "aromo_ru.csv",
    )
    rows = load_csv_rows(path, delimiter=";")
    staging_records: list[StagingPerfumeRecord] = []
    for row in rows:
        record = canonicalize_record(
            source_id="kaggle_aromo_direct",
            source_name="Kaggle Aromo.ru Fragrance Dataset",
            raw_external_id=safe_external_id(row.get("url")),
            source_record_url=row.get("url"),
            display_name=row.get("name", ""),
            brand=row.get("brand", ""),
            concentration=row.get("type"),
            release_year=parse_int(row.get("year")),
            perfumer_list=split_text_list(row.get("perfumers")),
            top_notes=split_text_list(row.get("top_notes")),
            heart_notes=split_text_list(row.get("middle_notes")),
            base_notes=split_text_list(row.get("bottom_notes")),
            other_notes=split_text_list(row.get("users_notes")),
            main_accords=split_text_list(row.get("families")),
            olfactive_family=split_text_list(row.get("families")),
            rating=parse_float_flexible(row.get("rating_value")),
            rating_count=parse_count(row.get("rating_count")),
        )
        if record:
            staging_records.append(record)
    return staging_records, [], []


def load_fragdb_support_tables() -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    brand_lookup: dict[str, str] = {}
    for row in load_csv_rows(RAW_DIR / "fragdb_sample" / "brands.csv", delimiter="|"):
        brand_lookup[str(row.get("id"))] = clean_text(row.get("name")) or str(row.get("id"))

    accord_lookup: dict[str, str] = {}
    for row in load_csv_rows(RAW_DIR / "fragdb_sample" / "accords.csv", delimiter="|"):
        accord_lookup[str(row.get("id"))] = clean_text(row.get("name")) or str(row.get("id"))

    perfumer_lookup: dict[str, str] = {}
    for row in load_csv_rows(RAW_DIR / "fragdb_sample" / "perfumers.csv", delimiter="|"):
        perfumer_lookup[str(row.get("id"))] = clean_text(row.get("name")) or str(row.get("id"))

    return brand_lookup, accord_lookup, perfumer_lookup


def load_fragdb_records() -> tuple[list[StagingPerfumeRecord], list[RelationCandidate], list[ReviewCandidate]]:
    _brand_lookup, accord_lookup, _perfumer_lookup = load_fragdb_support_tables()
    rows = load_csv_rows(RAW_DIR / "fragdb_sample" / "fragrances.csv", delimiter="|")
    staging_records: list[StagingPerfumeRecord] = []
    relation_candidates: list[RelationCandidate] = []
    for row in rows:
        rating_value, rating_count = parse_rating_and_count(row.get("rating"), fallback_count=row.get("reviews_count"))
        parsed_notes = parse_fragdb_notes_pyramid(row.get("notes_pyramid"))
        also_like_targets = [target for target in (clean_text(item) for item in (row.get("also_like") or "").split(";")) if target]
        reminds_of_targets = [
            chunk.split(":")[0].strip()
            for chunk in (row.get("reminds_of") or "").split(";")
            if clean_text(chunk)
        ]
        record = canonicalize_record(
            source_id="fragdb_sample",
            source_name="FragDB sample dataset",
            raw_external_id=safe_external_id(row.get("pid")),
            source_record_url=row.get("url"),
            display_name=row.get("name", ""),
            brand=parse_fragdb_brand(row.get("brand")) or "",
            release_year=parse_int(row.get("year")),
            gender=row.get("gender"),
            perfumer_list=parse_fragdb_perfumers(row.get("perfumers")),
            top_notes=parsed_notes["top"],
            heart_notes=parsed_notes["middle"],
            base_notes=parsed_notes["base"],
            main_accords=parse_fragdb_accords(row.get("accords"), accord_lookup),
            description=row.get("description"),
            rating=rating_value,
            rating_count=rating_count,
            longevity=dominant_label_from_mapping(row.get("longevity")),
            sillage=dominant_label_from_mapping(row.get("sillage")),
            season=top_labels_from_mapping(row.get("season"), limit=2),
            occasion=top_labels_from_mapping(row.get("time_of_day"), limit=2),
            community_image_url=row.get("main_photo"),
        )
        if record is None:
            continue
        staging_records.append(record)

        for target_pid in also_like_targets:
            relation_candidates.append(
                RelationCandidate(
                    source_id="fragdb_sample",
                    source_external_id=record.raw_external_id,
                    relation_type="similar",
                    target_source_id="fragdb_sample",
                    target_external_id=target_pid,
                    confidence=0.8,
                )
            )
        for target_pid in reminds_of_targets:
            relation_candidates.append(
                RelationCandidate(
                    source_id="fragdb_sample",
                    source_external_id=record.raw_external_id,
                    relation_type="inspiration",
                    target_source_id="fragdb_sample",
                    target_external_id=target_pid,
                    confidence=0.7,
                )
            )
    return staging_records, relation_candidates, []


def load_doevent_records() -> tuple[list[StagingPerfumeRecord], list[RelationCandidate], list[ReviewCandidate], list[str]]:
    warnings: list[str] = []
    if pq is None:
        warnings.append("pyarrow is not installed; doevent_perfume was skipped.")
        return [], [], [], warnings

    path = RAW_DIR / "doevent_perfume" / "pefume.parquet"
    table = pq.read_table(path)
    rows = table.to_pylist()
    staging_records: list[StagingPerfumeRecord] = []
    for row in rows:
        image_name = clean_text(row.get("image_name"))
        community_image_url = image_name if image_name and image_name.startswith("http") else None
        record = canonicalize_record(
            source_id="doevent_perfume",
            source_name="Hugging Face doevent/perfume",
            raw_external_id=safe_external_id(row.get("brand"), row.get("name_perfume"), row.get("years")),
            source_record_url=None,
            display_name=row.get("name_perfume", ""),
            brand=row.get("brand", ""),
            release_year=parse_int(row.get("years")),
            gender=row.get("gender"),
            other_notes=split_text_list(row.get("ingredients")),
            olfactive_family=split_family_text(row.get("family")),
            olfactive_subfamily=split_family_text(row.get("subfamily")),
            main_accords=split_family_text(row.get("fragrances")),
            description=row.get("description"),
            community_image_url=community_image_url,
        )
        if record:
            staging_records.append(record)
    return staging_records, [], [], warnings


def load_goldenscent_reviews() -> list[ReviewCandidate]:
    rows = load_csv_rows(RAW_DIR / "goldenscent_reviews" / "Reviews_Dataset.csv")
    review_candidates: list[ReviewCandidate] = []
    for row in rows:
        brand = clean_text(row.get("Brand")) or ""
        name = clean_text(row.get("Name")) or ""
        match_brand = normalize_match_brand(brand)
        match_name = normalize_match_name(name, brand)
        if not match_brand or not match_name:
            continue
        review_text = clean_text(row.get("Review"))
        if review_text is None:
            continue
        payload = {
            "brand": brand,
            "name": name,
            "review": review_text,
            "date": clean_text(row.get("Date")),
            "user": clean_text(row.get("Username")),
            "title": clean_text(row.get("Title")),
        }
        review_candidates.append(
            ReviewCandidate(
                source_id="goldenscent_reviews",
                source_name="Goldenscent review dataset",
                raw_external_id=safe_external_id(row.get("Unnamed: 0"), row.get("Username"), row.get("Date")),
                match_brand=match_brand,
                match_name=match_name,
                rating=parse_float_flexible(row.get("User_rating")),
                review_text=review_text,
                review_date=clean_text(row.get("Date")),
                review_hash=stable_hash(payload),
            )
        )
    return review_candidates


def load_all_sources() -> tuple[list[StagingPerfumeRecord], list[RelationCandidate], list[ReviewCandidate], list[str]]:
    all_records: list[StagingPerfumeRecord] = []
    all_relations: list[RelationCandidate] = []
    all_reviews: list[ReviewCandidate] = []
    warnings: list[str] = []

    loaders = [
        load_parfumo_records,
        load_kaggle_fragrantica_records,
        load_fragrantica_open_records,
        load_kaggle_aromo_records,
        load_goldenscent_records,
        load_fragdb_records,
    ]
    for loader in loaders:
        records, relations, reviews = loader()
        all_records.extend(records)
        all_relations.extend(relations)
        all_reviews.extend(reviews)

    doevent_records, doevent_relations, doevent_reviews, doevent_warnings = load_doevent_records()
    all_records.extend(doevent_records)
    all_relations.extend(doevent_relations)
    all_reviews.extend(doevent_reviews)
    warnings.extend(doevent_warnings)

    all_reviews.extend(load_goldenscent_reviews())
    return all_records, all_relations, all_reviews, warnings


def select_or_create_cluster(
    record: StagingPerfumeRecord,
    clusters: dict[str, Cluster],
    exact_index: dict[str, str],
    name_index: dict[str, list[str]],
) -> str:
    exact_key = f"{record.match_brand}|{record.match_name}|{record.concentration or 'unknown'}"
    existing_cluster_id = exact_index.get(exact_key)
    if existing_cluster_id:
        return existing_cluster_id

    candidate_cluster_id: str | None = None
    best_score = 0.0
    for cluster_id in name_index.get(record.match_name, []):
        cluster = clusters[cluster_id]
        brand_similarity = SequenceMatcher(None, record.match_brand, cluster.match_brand).ratio()
        concentration_match = int(record.concentration == cluster.concentration)
        concentration_compatible = record.concentration == cluster.concentration or not record.concentration or not cluster.concentration
        year_bonus = 0.0
        if record.release_year and cluster.year_counter:
            cluster_year = cluster.year_counter.most_common(1)[0][0]
            if abs(cluster_year - record.release_year) <= 1:
                year_bonus = 0.05
        if brand_similarity < 0.88 or not concentration_compatible:
            continue
        score = brand_similarity + (0.08 * concentration_match) + year_bonus
        if score > best_score:
            best_score = score
            candidate_cluster_id = cluster_id

    if candidate_cluster_id:
        return candidate_cluster_id

    perfume_id = build_perfume_id(record.match_brand, record.match_name, record.concentration)
    suffix = 1
    while perfume_id in clusters:
        suffix += 1
        perfume_id = f"{perfume_id}_{suffix}"
    return perfume_id


def merge_counter(counter: Counter[str], values: Iterable[str], weight: int = 1) -> None:
    for value in values:
        cleaned = clean_text(value)
        if cleaned is None:
            continue
        counter[cleaned] += weight


def merge_record_into_cluster(cluster: Cluster, record: StagingPerfumeRecord) -> None:
    cluster.source_ids.add(record.source_id)
    if record.source_record_url:
        cluster.source_urls.add(record.source_record_url)
    cluster.raw_external_ids[record.source_id].append(record.raw_external_id)

    display_name_score = value_selection_score(record.source_priority, record.display_name)
    if display_name_score > cluster.display_name_score:
        cluster.display_name = record.display_name
        cluster.display_name_score = display_name_score
        cluster.canonical_name = record.canonical_name

    brand_score = value_selection_score(record.source_priority, record.brand)
    if brand_score > cluster.brand_score:
        cluster.brand = record.brand
        cluster.brand_score = brand_score
        cluster.match_brand = record.match_brand
        cluster.match_name = record.match_name

    if record.concentration:
        concentration_score = value_selection_score(record.source_priority, record.concentration)
        if concentration_score > cluster.concentration_score:
            cluster.concentration = record.concentration
            cluster.concentration_score = concentration_score

    if record.release_year:
        cluster.year_counter[record.release_year] += 1
    if record.gender:
        cluster.gender_counter[record.gender] += 1
    merge_counter(cluster.perfumer_counter, record.perfumer_list)
    merge_counter(cluster.top_notes, record.top_notes)
    merge_counter(cluster.heart_notes, record.heart_notes)
    merge_counter(cluster.base_notes, record.base_notes)
    merge_counter(cluster.other_notes, record.other_notes)
    merge_counter(cluster.accord_counter, record.main_accords)
    merge_counter(cluster.family_counter, record.olfactive_family)
    merge_counter(cluster.subfamily_counter, record.olfactive_subfamily)
    merge_counter(cluster.season_counter, record.season)
    merge_counter(cluster.occasion_counter, record.occasion)

    if record.description:
        cluster.descriptions.append((record.source_priority, record.description))

    if record.rating is not None:
        weight = record.rating_count if record.rating_count and record.rating_count > 0 else 1
        cluster.rating_weighted_sum += record.rating * weight
        cluster.rating_weight += weight

    if record.longevity:
        cluster.longevity_counter[record.longevity] += record.source_priority
    if record.sillage:
        cluster.sillage_counter[record.sillage] += record.source_priority

    for image_type, image_value in (
        ("official", record.official_image_url),
        ("community", record.community_image_url),
        ("generated", record.generated_cover_url),
    ):
        if not is_useful_image_url(image_value):
            continue
        priority = IMAGE_PRIORITY.get(record.source_id, 50) + (10 if image_type == "official" else 0)
        cluster.image_candidates.append((priority, record.source_id, image_type, image_value))


def counter_top_values(counter: Counter[str], limit: int = 12) -> list[str]:
    return [value for value, _count in counter.most_common(limit)]


def preferred_description(cluster: Cluster) -> str | None:
    if not cluster.descriptions:
        return None
    ranked = sorted(cluster.descriptions, key=lambda item: (item[0], len(item[1])), reverse=True)
    return ranked[0][1]


def pick_primary_image(cluster: Cluster) -> tuple[str | None, str | None, str | None, str | None]:
    if not cluster.image_candidates:
        return None, None, None, None
    seen_urls: set[str] = set()
    deduplicated = []
    for candidate in sorted(cluster.image_candidates, key=lambda item: item[0], reverse=True):
        if candidate[3] in seen_urls:
            continue
        seen_urls.add(candidate[3])
        deduplicated.append(candidate)
    primary = deduplicated[0]
    official = next((candidate[3] for candidate in deduplicated if candidate[2] == "official"), None)
    community = next((candidate[3] for candidate in deduplicated if candidate[2] == "community"), None)
    generated = next((candidate[3] for candidate in deduplicated if candidate[2] == "generated"), None)
    return primary[3], primary[1], official, community or generated


def build_staging_rows(records: list[StagingPerfumeRecord]) -> list[dict[str, Any]]:
    rows = []
    for record in records:
        rows.append(
            {
                "source_id": record.source_id,
                "raw_external_id": record.raw_external_id,
                "source_record_url": record.source_record_url,
                "display_name": record.display_name,
                "brand": record.brand,
                "match_name": record.match_name,
                "match_brand": record.match_brand,
                "concentration": record.concentration,
                "release_year": record.release_year,
                "gender": record.gender,
                "perfumer_list": json.dumps(record.perfumer_list, ensure_ascii=False),
                "top_notes": json.dumps(record.top_notes, ensure_ascii=False),
                "heart_notes": json.dumps(record.heart_notes, ensure_ascii=False),
                "base_notes": json.dumps(record.base_notes, ensure_ascii=False),
                "other_notes": json.dumps(record.other_notes, ensure_ascii=False),
                "main_accords": json.dumps(record.main_accords, ensure_ascii=False),
                "olfactive_family": json.dumps(record.olfactive_family, ensure_ascii=False),
                "olfactive_subfamily": json.dumps(record.olfactive_subfamily, ensure_ascii=False),
                "description": record.description,
                "rating": record.rating,
                "rating_count": record.rating_count,
                "longevity": record.longevity,
                "sillage": record.sillage,
                "season": json.dumps(record.season, ensure_ascii=False),
                "occasion": json.dumps(record.occasion, ensure_ascii=False),
                "community_image_url": record.community_image_url,
            }
        )
    return rows


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = list(rows[0].keys())
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_parquet(path: Path, rows: list[dict[str, Any]]) -> bool:
    if pa is None or pq is None:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        if path.exists():
            path.unlink()
        return False
    table = pa.Table.from_pylist(rows)
    pq.write_table(table, path)
    return True


def create_sqlite_table(connection: sqlite3.Connection, table_name: str, columns: list[str]) -> None:
    connection.execute(f'DROP TABLE IF EXISTS "{table_name}"')
    quoted_columns = ", ".join(f'"{column}" TEXT' for column in columns)
    connection.execute(f'CREATE TABLE "{table_name}" ({quoted_columns})')


def write_sqlite_table(connection: sqlite3.Connection, table_name: str, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    columns = list(rows[0].keys())
    create_sqlite_table(connection, table_name, columns)
    placeholders = ", ".join("?" for _ in columns)
    quoted_columns = ", ".join(f'"{column}"' for column in columns)
    values = [[serialize_value(row.get(column)) for column in columns] for row in rows]
    connection.executemany(f'INSERT INTO "{table_name}" ({quoted_columns}) VALUES ({placeholders})', values)


def serialize_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def build_master_database() -> dict[str, Any]:
    MASTER_DIR.mkdir(parents=True, exist_ok=True)
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

    staging_records, relation_candidates, review_candidates, warnings = load_all_sources()
    staging_rows = build_staging_rows(staging_records)
    write_csv(STAGING_DIR / "staging_perfumes.csv", staging_rows)

    clusters: dict[str, Cluster] = {}
    exact_index: dict[str, str] = {}
    name_index: dict[str, list[str]] = defaultdict(list)
    source_record_to_cluster: dict[tuple[str, str], str] = {}
    loose_key_to_cluster: dict[tuple[str, str], str] = {}

    for record in sorted(staging_records, key=lambda item: item.source_priority, reverse=True):
        cluster_id = select_or_create_cluster(record, clusters, exact_index, name_index)
        if cluster_id not in clusters:
            clusters[cluster_id] = Cluster(perfume_id=cluster_id)
            name_index[record.match_name].append(cluster_id)
        cluster = clusters[cluster_id]
        merge_record_into_cluster(cluster, record)
        exact_index[f"{record.match_brand}|{record.match_name}|{record.concentration or 'unknown'}"] = cluster_id
        source_record_to_cluster[(record.source_id, record.raw_external_id)] = cluster_id
        loose_key_to_cluster[(record.match_brand, record.match_name)] = cluster_id

    master_rows: list[dict[str, Any]] = []
    perfume_notes_rows: list[dict[str, Any]] = []
    perfume_accord_rows: list[dict[str, Any]] = []
    perfume_source_rows: list[dict[str, Any]] = []
    perfume_image_rows: list[dict[str, Any]] = []

    relation_rows: list[dict[str, Any]] = []
    relation_sets: defaultdict[str, set[str]] = defaultdict(set)
    dupe_sets: defaultdict[str, set[str]] = defaultdict(set)

    for relation in relation_candidates:
        source_cluster_id = source_record_to_cluster.get((relation.source_id, relation.source_external_id))
        target_cluster_id = source_record_to_cluster.get((relation.target_source_id, relation.target_external_id))
        if source_cluster_id is None or target_cluster_id is None or source_cluster_id == target_cluster_id:
            continue
        relation_rows.append(
            {
                "perfume_id_1": source_cluster_id,
                "perfume_id_2": target_cluster_id,
                "relation_type": relation.relation_type,
                "source_name": relation.source_id,
                "confidence": f"{relation.confidence:.2f}",
            }
        )
        if relation.relation_type == "similar":
            relation_sets[source_cluster_id].add(target_cluster_id)
        if relation.relation_type == "dupe":
            dupe_sets[source_cluster_id].add(target_cluster_id)

    review_rows: list[dict[str, Any]] = []
    for review in review_candidates:
        cluster_id = loose_key_to_cluster.get((review.match_brand, review.match_name))
        if cluster_id is None:
            continue
        review_rows.append(
            {
                "perfume_id": cluster_id,
                "source_name": review.source_name,
                "rating": review.rating,
                "review_text": review.review_text,
                "review_date": review.review_date,
                "review_hash": review.review_hash,
            }
        )

    seen_source_rows: set[tuple[str, str, str]] = set()
    for record in staging_records:
        cluster_id = source_record_to_cluster.get((record.source_id, record.raw_external_id))
        if cluster_id is None:
            continue
        source_row_key = (cluster_id, record.source_id, record.raw_external_id)
        if source_row_key in seen_source_rows:
            continue
        seen_source_rows.add(source_row_key)
        record_hash = stable_hash(
            {
                "perfume_id": cluster_id,
                "source_name": record.source_id,
                "raw_external_id": record.raw_external_id,
                "source_record_url": record.source_record_url,
            }
        )
        perfume_source_rows.append(
            {
                "perfume_id": cluster_id,
                "source_name": record.source_id,
                "source_url": record.source_record_url,
                "raw_external_id": record.raw_external_id,
                "first_seen_at": utc_now_iso(),
                "last_seen_at": utc_now_iso(),
                "record_hash": record_hash,
            }
        )

    for cluster_id, cluster in sorted(clusters.items()):
        release_year = cluster.year_counter.most_common(1)[0][0] if cluster.year_counter else None
        gender = cluster.gender_counter.most_common(1)[0][0] if cluster.gender_counter else None
        rating = round(cluster.rating_weighted_sum / cluster.rating_weight, 4) if cluster.rating_weight else None
        primary_image_url, image_source, official_image_url, community_image_url = pick_primary_image(cluster)
        generated_cover_url = None
        similar_perfumes = sorted(relation_sets.get(cluster_id, set()))
        dupes = sorted(dupe_sets.get(cluster_id, set()))

        master_rows.append(
            {
                "perfume_id": cluster_id,
                "canonical_name": cluster.canonical_name or cluster.match_name,
                "display_name": cluster.display_name,
                "brand": cluster.brand,
                "concentration": cluster.concentration,
                "release_year": release_year,
                "gender": gender,
                "perfumer_list": json.dumps(counter_top_values(cluster.perfumer_counter, limit=8), ensure_ascii=False),
                "top_notes": json.dumps(counter_top_values(cluster.top_notes), ensure_ascii=False),
                "heart_notes": json.dumps(counter_top_values(cluster.heart_notes), ensure_ascii=False),
                "base_notes": json.dumps(counter_top_values(cluster.base_notes), ensure_ascii=False),
                "main_accords": json.dumps(counter_top_values(cluster.accord_counter, limit=8), ensure_ascii=False),
                "olfactive_family": json.dumps(counter_top_values(cluster.family_counter, limit=6), ensure_ascii=False),
                "olfactive_subfamily": json.dumps(counter_top_values(cluster.subfamily_counter, limit=6), ensure_ascii=False),
                "description": preferred_description(cluster),
                "rating": rating,
                "rating_count": cluster.rating_weight or None,
                "longevity": cluster.longevity_counter.most_common(1)[0][0] if cluster.longevity_counter else None,
                "sillage": cluster.sillage_counter.most_common(1)[0][0] if cluster.sillage_counter else None,
                "season": json.dumps(counter_top_values(cluster.season_counter, limit=3), ensure_ascii=False),
                "occasion": json.dumps(counter_top_values(cluster.occasion_counter, limit=4), ensure_ascii=False),
                "similar_perfumes": json.dumps(similar_perfumes, ensure_ascii=False),
                "dupes": json.dumps(dupes, ensure_ascii=False),
                "image_url": primary_image_url,
                "image_source": image_source,
                "official_image_url": official_image_url,
                "community_image_url": community_image_url,
                "generated_cover_url": generated_cover_url,
                "source_list": json.dumps(sorted(cluster.source_ids), ensure_ascii=False),
                "source_urls": json.dumps(sorted(cluster.source_urls), ensure_ascii=False),
                "source_confidence": round(min(0.55 + (0.1 * len(cluster.source_ids)), 0.95), 2),
                "raw_external_ids": json.dumps({key: sorted(set(values)) for key, values in cluster.raw_external_ids.items()}, ensure_ascii=False),
            }
        )

        for note_name in counter_top_values(cluster.top_notes):
            perfume_notes_rows.append(
                {
                    "perfume_id": cluster_id,
                    "note_name": note_name,
                    "note_role": "top",
                    "source_name": "merged",
                    "confidence": cluster.top_notes[note_name],
                }
            )
        for note_name in counter_top_values(cluster.heart_notes):
            perfume_notes_rows.append(
                {
                    "perfume_id": cluster_id,
                    "note_name": note_name,
                    "note_role": "heart",
                    "source_name": "merged",
                    "confidence": cluster.heart_notes[note_name],
                }
            )
        for note_name in counter_top_values(cluster.base_notes):
            perfume_notes_rows.append(
                {
                    "perfume_id": cluster_id,
                    "note_name": note_name,
                    "note_role": "base",
                    "source_name": "merged",
                    "confidence": cluster.base_notes[note_name],
                }
            )
        for note_name in counter_top_values(cluster.other_notes):
            perfume_notes_rows.append(
                {
                    "perfume_id": cluster_id,
                    "note_name": note_name,
                    "note_role": "unknown",
                    "source_name": "merged",
                    "confidence": cluster.other_notes[note_name],
                }
            )
        for accord_name in counter_top_values(cluster.accord_counter, limit=8):
            perfume_accord_rows.append(
                {
                    "perfume_id": cluster_id,
                    "accord_name": accord_name,
                    "weight": cluster.accord_counter[accord_name],
                    "source_name": "merged",
                }
            )
        for priority, source_name, image_type, image_url in sorted(cluster.image_candidates, key=lambda item: item[0], reverse=True):
            perfume_image_rows.append(
                {
                    "perfume_id": cluster_id,
                    "image_url": image_url,
                    "image_type": image_type,
                    "source_name": source_name,
                    "license_status": "review_required",
                    "priority_rank": priority,
                }
            )

    write_csv(MASTER_DIR / "master_perfumes.csv", master_rows)
    write_csv(MASTER_DIR / "perfume_notes.csv", perfume_notes_rows)
    write_csv(MASTER_DIR / "perfume_accords.csv", perfume_accord_rows)
    write_csv(MASTER_DIR / "perfume_relations.csv", relation_rows)
    write_csv(MASTER_DIR / "perfume_images.csv", perfume_image_rows)
    write_csv(MASTER_DIR / "perfume_sources.csv", perfume_source_rows)
    write_csv(MASTER_DIR / "perfume_reviews.csv", review_rows)

    parquet_outputs: dict[str, str] = {}
    parquet_jobs = {
        "staging_perfumes_parquet": (STAGING_DIR / "staging_perfumes.parquet", staging_rows),
        "scentai_master_parquet": (MASTER_DIR / "scentai_master.parquet", master_rows),
        "master_perfumes_parquet": (MASTER_DIR / "master_perfumes.parquet", master_rows),
        "perfume_notes_parquet": (MASTER_DIR / "perfume_notes.parquet", perfume_notes_rows),
        "perfume_accords_parquet": (MASTER_DIR / "perfume_accords.parquet", perfume_accord_rows),
        "perfume_relations_parquet": (MASTER_DIR / "perfume_relations.parquet", relation_rows),
        "perfume_images_parquet": (MASTER_DIR / "perfume_images.parquet", perfume_image_rows),
        "perfume_sources_parquet": (MASTER_DIR / "perfume_sources.parquet", perfume_source_rows),
        "perfume_reviews_parquet": (MASTER_DIR / "perfume_reviews.parquet", review_rows),
    }
    if pa is None or pq is None:
        warnings.append("pyarrow is not available; parquet exports were skipped.")
    else:
        for output_key, (output_path, output_rows) in parquet_jobs.items():
            if write_parquet(output_path, output_rows):
                parquet_outputs[output_key] = str(output_path)

    database_path = MASTER_DIR / "scentai_master.db"
    connection = sqlite3.connect(database_path)
    try:
        write_sqlite_table(connection, "master_perfumes", master_rows)
        write_sqlite_table(connection, "perfume_notes", perfume_notes_rows)
        write_sqlite_table(connection, "perfume_accords", perfume_accord_rows)
        write_sqlite_table(connection, "perfume_relations", relation_rows)
        write_sqlite_table(connection, "perfume_images", perfume_image_rows)
        write_sqlite_table(connection, "perfume_sources", perfume_source_rows)
        write_sqlite_table(connection, "perfume_reviews", review_rows)
        connection.commit()
    finally:
        connection.close()

    build_report = {
        "generated_at": utc_now_iso(),
        "warnings": warnings,
        "counts": {
            "staging_perfumes": len(staging_records),
            "master_perfumes": len(master_rows),
            "perfume_notes": len(perfume_notes_rows),
            "perfume_accords": len(perfume_accord_rows),
            "perfume_relations": len(relation_rows),
            "perfume_images": len(perfume_image_rows),
            "perfume_sources": len(perfume_source_rows),
            "perfume_reviews": len(review_rows),
        },
        "source_counts": dict(Counter(record.source_id for record in staging_records)),
        "output_files": {
            "staging_perfumes_csv": str(STAGING_DIR / "staging_perfumes.csv"),
            "master_database": str(database_path),
            "master_perfumes_csv": str(MASTER_DIR / "master_perfumes.csv"),
            "perfume_notes_csv": str(MASTER_DIR / "perfume_notes.csv"),
            "perfume_accords_csv": str(MASTER_DIR / "perfume_accords.csv"),
            "perfume_relations_csv": str(MASTER_DIR / "perfume_relations.csv"),
            "perfume_images_csv": str(MASTER_DIR / "perfume_images.csv"),
            "perfume_sources_csv": str(MASTER_DIR / "perfume_sources.csv"),
            "perfume_reviews_csv": str(MASTER_DIR / "perfume_reviews.csv"),
            **parquet_outputs,
        },
    }
    report_path = ARTIFACTS_DIR / "master_build_report.json"
    report_path.write_text(json.dumps(build_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return build_report


def build_parser() -> argparse.ArgumentParser:
    return argparse.ArgumentParser(description="Build the ScentAI master perfume database from raw datasets.")


def main(argv: list[str] | None = None) -> int:
    _parser = build_parser()
    build_report = build_master_database()
    print(json.dumps(build_report["counts"], indent=2))
    return 0
