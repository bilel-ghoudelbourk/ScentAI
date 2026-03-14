# ScentAI Master Dataset

ScentAI builds a multi-source, normalized, traceable perfume master dataset for search, recommendation, and olfactive similarity.

## What this repo contains

- ingestion and profiling code
- source registry and schema definitions
- merge logic for the master dataset
- documentation for data decisions, licensing, and GitHub-safe sharing

## What this repo does not publish

This repository is intentionally set up to **avoid publishing raw datasets, merged master tables, copied product images, or other high-risk source-derived assets**.

Public GitHub should contain:

- code
- docs
- configs
- ingestion manifests
- synthetic or hand-made examples only

Local/private storage should contain:

- `data/raw/`
- `data/staging/`
- `data/master/`
- copied image assets
- any record-level merged export built from scraped or license-unclear sources

See `docs/data-licensing.md` for the current audit and repo policy.

## Repository structure

```text
configs/   source catalogs, canonical schema, field mappings
data/      raw, staging, reference, and master data layers
docs/      dataset analysis, licensing, target design, roadmap
src/       Python helpers and pipeline modules
scripts/   runnable ingestion and bootstrap entrypoints
artifacts/ generated reports and intermediate outputs
```

## Current source strategy

Primary retained sources:

- `Parfumo` clean backbone
- `Kaggle Fragrantica` broad coverage
- `Kaggle Aromo` structured note expansion

Secondary retained enrichers:

- `doevent/perfume`
- `Goldenscent`
- `Fragrantica open combined`
- `FragDB sample`
- `Goldenscent reviews`

The rationale is documented in `docs/data-licensing.md` and the local analysis artifacts.

## Recommended pipeline

1. Collect every source into `data/raw/<source_id>/`
2. Track each raw source with a `manifest.json`
3. Normalize into a shared staging schema
4. Canonicalize brand, perfume name, concentration, and year
5. Resolve duplicates and merge into `master_perfumes`
6. Build related tables for notes, accords, relations, images, reviews, and provenance
7. Export local outputs to `parquet`, `csv`, and `sqlite`

## Start here

- Dataset analysis: `docs/dataset-analysis.md`
- Data licensing and GitHub policy: `docs/data-licensing.md`
- Master dataset design: `docs/master-dataset-design.md`
- Execution roadmap: `docs/project-roadmap.md`
- Source catalog: `configs/source_registry.json`

## Commands

- Profile raw datasets: `python scripts/profile_raw_datasets.py`
- Build the master database: `python scripts/build_master_database.py`

The local build produces:

- staging layer: `data/staging/staging_perfumes.csv`
- analytics exports: `data/staging/*.parquet` and `data/master/*.parquet`
- general parquet master table: `data/master/scentai_master.parquet`
- master tables: `data/master/*.csv`
- SQLite database: `data/master/scentai_master.db`
- build report: `artifacts/master_build_report.json`

## Important note

This repo is a technical/data engineering project, not legal advice. Before publishing any record-level perfume dataset or image layer, verify the license and upstream reuse rights for each source separately.
