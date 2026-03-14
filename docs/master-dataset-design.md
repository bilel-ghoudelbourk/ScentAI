# Master dataset design

## Principle

Sources should never be merged directly into one final table.
The pipeline has three levels:

1. `raw`: source-faithful copy,
2. `staging`: shared schema and harmonized types,
3. `master`: canonical entities and deduplicated relations.

## Target entities

### `master_perfumes`

Main canonical product table.

Recommended fields:

- `perfume_id`
- `canonical_name`
- `display_name`
- `brand`
- `concentration`
- `release_year`
- `gender`
- `perfumer_list`
- `description`
- `rating`
- `rating_count`
- `longevity`
- `sillage`
- `season`
- `occasion`
- `image_url`
- `image_source`
- `official_image_url`
- `community_image_url`
- `generated_cover_url`
- `source_list`
- `source_urls`
- `source_confidence`
- `raw_external_ids`

### `perfume_notes`

- `perfume_id`
- `note_name`
- `note_role` (`top`, `heart`, `base`, `unknown`)
- `source_name`
- `confidence`

### `perfume_accords`

- `perfume_id`
- `accord_name`
- `weight`
- `source_name`

### `perfume_relations`

- `perfume_id_1`
- `perfume_id_2`
- `relation_type` (`similar`, `dupe`, `inspiration`, `reminds_of`)
- `source_name`
- `confidence`

### `perfume_images`

- `perfume_id`
- `image_url`
- `image_type` (`official`, `community`, `generated`)
- `source_name`
- `license_status`
- `priority_rank`

### `perfume_sources`

- `perfume_id`
- `source_name`
- `source_url`
- `raw_external_id`
- `first_seen_at`
- `last_seen_at`
- `record_hash`

## Minimum normalization rules

### Brand

- remove case-only variation,
- strip non-discriminating punctuation,
- consolidate known aliases,
- keep `brand_display_name` if needed.

### Perfume name

- remove a repeated brand prefix,
- isolate concentration,
- keep a `display_name` version,
- build a `match_name` version for entity resolution.

### Notes and accords

- convert all lists to arrays,
- preserve raw source text in `raw`,
- build synonym dictionaries in `data/reference/`,
- avoid losing variants before final mapping.

## Matching strategy

### Candidate key

`normalize(brand) + normalize(name) + concentration`

### Recommended score

- `0.40`: perfume name similarity
- `0.25`: brand similarity
- `0.10`: concentration match
- `0.10`: year proximity
- `0.15`: note / accord overlap

### Decision thresholds

- `>= 0.90`: automatic merge
- `0.75 - 0.89`: semi-automatic review
- `< 0.75`: keep as separate entities

## Merge logic

- choose `display_name` from the cleanest source,
- choose canonical `brand` from the brand dictionary,
- merge notes and accords through deduplicated union,
- aggregate descriptions with a primary and secondary version,
- choose `image_url` with priority license > quality > stability,
- keep every contributing source in `source_list`.

## Image policy

### Priority order

1. `official_image_url`
2. `community_image_url`
3. `generated_cover_url`

### Product rule

`image_url` is always the active asset used by the application, but the pipeline must keep every image variant and its provenance.
