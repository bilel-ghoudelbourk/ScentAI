# Infrastructure roadmap

## Phase 0 — inventory and scoping

- freeze the catalog of known datasets,
- document scale, fields, license risk, and product value,
- validate `P0`, `P1`, and `P2` sources.

## Phase 1 — raw ingestion

- create one connector per source,
- store every extraction in `data/raw/<source_id>/`,
- add a manifest with timestamp, hash, and source URL.

## Phase 2 — shared staging layer

- harmonize types,
- standardize column names,
- convert notes and accords to arrays,
- prepare normalization dictionaries.

## Phase 3 — entity resolution

- build candidate keys,
- compute match scores,
- produce canonical clusters,
- isolate ambiguous cases for review.

## Phase 4 — perfume warehouse

- generate `master_perfumes`,
- generate relational tables,
- choose the active image per perfume,
- expose `parquet` and SQL outputs.

## Phase 5 — advanced enrichment

- add `similar`, `dupe`, and `inspiration`,
- plug in richer rating signals,
- generate fallback covers when needed,
- add data quality monitoring.

## Recommended first sprint

1. Download and store `P0` sources
2. Write ingestion manifests
3. Build the `staging_perfumes` schema
4. Create brand and concentration dictionaries
5. Run a first merge on a controlled subset
