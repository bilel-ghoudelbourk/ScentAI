# Perfume dataset analysis

Inventory date: March 14, 2026.

## Executive summary

The strongest path to a robust master dataset is not picking one source. It is combining:

1. a large structured backbone for perfume identity,
2. a source rich in notes and accords,
3. a source with images and product copy,
4. a relational source for `similar` and `dupe` graph modeling.

At this stage, the best starting core is:

- `parfumo_tidytuesday` for scale and clean structure,
- `fragrantica_open_combined` for notes, accords, descriptions, and votes,
- `goldenscent_final_df` for images, concentration, size, pricing, and product text,
- `fragdb_sample` to shape the long-term relational warehouse model.

## Audited inventory

| Source ID | Source | Scale | Strengths | Weaknesses | Images | Relations | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `parfumo_tidytuesday` | TidyTuesday mirror of a Parfumo dataset | 59,325 perfumes | brand, perfume, concentration, 4 accords, top/middle/base notes, perfumer, year, rating, votes | no images, no explicit longevity/sillage, upstream rights must be reviewed | no | no | best open canonical backbone `P0` |
| `fragrantica_open_combined` | Open Fragrantica-derived CSV | ~1,466 perfumes | full notes, accords, description, image, source URL, rating, votes, longevity, sillage, price value | small volume, partial coverage, source license must be reviewed | yes | no | excellent bootstrap `P0` |
| `goldenscent_final_df` | Goldenscent ecommerce dataset | ~6,440 products | name, designer, concentration, size, sex, type, price, discount, description, olfactive family, raw note text, image, product URL | weak community signals, note text often unstructured | yes | no | strong catalog/image enrichment `P0` |
| `goldenscent_reviews` | Goldenscent reviews | ~489 reviews | rating, review text, date | low coverage, cannot stand alone for product identity | no | no | useful as a review fact table `P1` |
| `fragdb_sample` | FragDB sample dataset | up to 122,367 fragrances announced for full version | rich relational model, product/brand/accord/note/perfumer tables, highly normalized, ideal warehouse reference | sample only, public reuse limited, full version commercial | yes | yes | strongest relational target `P0` |
| `doevent_perfume` | Hugging Face `doevent/perfume` | 26.1k rows | brand, perfume name, rating, gender, type, image URL, description, ingredients, olfactive family/subfamily, year, origin | shallower community depth, ingredients quality needs audit | yes | light | very good image + taxonomy enrichment `P1` |
| `perfume_description_metadata` | Hugging Face `MrBob23/perfume-description` | 255 rows | descriptions, notes, accords, gender ratings, seasonal ratings, value ratings, image URLs | small dataset, better for enrichment than backbone use | yes | no | targeted enrichment `P2` |
| `fragrantica_36k_notes` | Fragrantica 36k perfume / 2,145 scent graph repo | 36,969 perfumes | broad coverage, strong for perfume-note graph building | thinner product metadata, image support unclear | unclear | light | note-similarity complement `P1` |
| `kaggle_fragrantica_direct` | Direct Kaggle Fragrantica dataset | audit after download | likely one of the richest Fragrantica candidates | exact schema still unverified, Kaggle/upstream terms need review | likely | likely | strong candidate `P1` |
| `kaggle_aromo_direct` | Direct Kaggle Aromo dataset | audit after download | good multilingual expansion candidate | exact schema unverified, quality and normalization still unknown | likely | light | candidate `P2` |

## Maximum coverage by field family

### Canonical identity

- `name`, `brand`, `concentration`, `release_year`, `gender` are best covered by Parfumo, Goldenscent, `doevent/perfume`, and FragDB.

### Olfactive structure

- `top_notes`, `heart_notes`, `base_notes` are best covered by Parfumo and the open Fragrantica-derived CSV.
- `main_accords` are strongly covered by Parfumo, the Fragrantica-derived CSV, FragDB, and `perfume_description_metadata`.
- `olfactive_family` / `olfactive_subfamily` are especially strong in Goldenscent and `doevent/perfume`.

### Community signals

- `rating`, `rating_count` are well covered by Parfumo, the Fragrantica-derived CSV, and likely FragDB.
- `longevity`, `sillage`, `price_value`, `gender_vote` are currently strongest in Fragrantica-derived data and any future targeted enrichment.

### Relations

- `similar_perfumes`, `dupes`, `inspiration` should be modeled as separate tables, ideally from FragDB full or targeted Parfumo/Fragrantica extraction.

### Media

- `image_url` is strongest in Goldenscent, the Fragrantica-derived CSV, `doevent/perfume`, `perfume_description_metadata`, and likely FragDB.
- `image_license` is unclear across most public sources, so provenance and a generated fallback strategy are required.

## Maximum fields to target in the master dataset

### Main table: `master_perfumes`

- `perfume_id`
- `canonical_name`
- `display_name`
- `brand`
- `concentration`
- `release_year`
- `gender`
- `perfumer_list`
- `top_notes`
- `heart_notes`
- `base_notes`
- `main_accords`
- `olfactive_family`
- `olfactive_subfamily`
- `description`
- `rating`
- `rating_count`
- `longevity`
- `sillage`
- `season`
- `occasion`
- `similar_perfumes`
- `dupes`
- `image_url`
- `image_source`
- `official_image_url`
- `community_image_url`
- `generated_cover_url`
- `source_list`
- `source_urls`
- `source_confidence`
- `raw_external_ids`

### Relational tables to create from day one

- `perfume_sources`
- `perfume_notes`
- `perfume_accords`
- `perfume_relations`
- `perfume_images`
- `perfume_reviews`
- `brands`
- `perfumers`

## Recommended integration order

### Batch A — fastest usable base

1. `parfumo_tidytuesday`
2. `fragrantica_open_combined`
3. `goldenscent_final_df`
4. `goldenscent_reviews`
5. `doevent_perfume`

### Batch B — warehouse upgrade

6. `fragdb_sample`
7. `fragrantica_36k_notes`

### Batch C — deeper audit and licensing work

8. `kaggle_fragrantica_direct`
9. `kaggle_aromo_direct`
10. `FragDB` full if budget and licensing are approved

## Risks and constraints

- Public perfume images are rarely free to republish.
- Datasets derived from Fragrantica or Parfumo require review before public release.
- `similar`, `dupe`, `inspiration`, `longevity`, and `sillage` will likely need targeted enrichment or licensed data.
- Perfume names should be canonicalized with concentration before deduplication.

## Practical conclusion

If we optimize for value versus effort in phase 1:

- use Parfumo as the canonical backbone,
- plug in Fragrantica-derived data for fine olfactive signals,
- plug in Goldenscent and `doevent/perfume` for images and product copy,
- shape the warehouse around FragDB even if the full version comes later.

## Verified sources

- TidyTuesday Parfumo: https://github.com/rfordatascience/tidytuesday/tree/main/data/2024/2024-12-10
- Kaggle Parfumo dataset: https://www.kaggle.com/datasets/olgagmiufana1/parfumo-fragrance-dataset
- Open Fragrantica-derived repo: https://github.com/sir-omoreno/perfume_designer_app
- Goldenscent / perfume recommender repo: https://github.com/rawanalqarni/Perfumes_Recommender
- FragDB sample: https://huggingface.co/datasets/FragDBnet/fragrance-database
- Hugging Face `doevent/perfume`: https://huggingface.co/datasets/doevent/perfume
- Hugging Face `MrBob23/perfume-description`: https://huggingface.co/datasets/MrBob23/perfume-description
- Fragrantica 36k repo: https://github.com/rdemarqui/perfume_recommender
- Kaggle Fragrantica direct: https://www.kaggle.com/datasets/olgagmiufana1/fragranticacom-fragrance-dataset
- Kaggle Aromo direct: https://www.kaggle.com/datasets/olgagmiufana1/aromoru-fragrance-dataset
