# Data layers

- `data/raw/`: source-faithful extracts, one folder per source.
- `data/staging/`: harmonized schema, cleaned types, standardized arrays.
- `data/reference/`: taxonomies, note dictionaries, brand aliases, mappings.
- `data/master/`: canonical output tables ready for downstream products.

Each source should keep its own subdirectory and an ingestion manifest.

GitHub policy for this repository:

- keep raw, staging, and master datasets local/private
- allow `manifest.json` files to stay versioned for provenance
- do not commit copied image assets or full derived exports by default

See `docs/data-licensing.md` for the current license and sharing review.
