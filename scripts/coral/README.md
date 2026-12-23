# Coral page pipeline (src/pages/coral.astro)

The Nonhuman Neighbors map, made for the lagoon and reef of Mo'orea.

Run from the repo root, in order:

1. `python3 scripts/coral/fetch_gbif.py --dwca ~/Downloads/<gbif-download>.zip`
   Reads a GBIF Darwin Core Archive (or, without `--dwca`, pages the API,
   which is very slow for this area). Clips to 2.5 km around the coast, land
   out except a 100 m shore band (`--with-land` keeps the island). Drops
   fossils. Writes `public/data/coral_occurrences.csv`, `coral_species.csv`,
   `coral_boundary.geojson`, and `scripts/coral/datasets.csv` for the sources
   block.
2. `python3 scripts/coral/assign_taxa.py`
   Species -> icon (most specific taxon in `icons.json`), group, color
   (Gemini estimate, cached in `colors.json`; `color_overrides.json` wins),
   size rank. Writes `public/data/coral_taxa.json`. Check
   `review/unmatched.csv` for big groups stuck on a default icon.
3. `python3 scripts/coral/generate_icons.py`
   Draws every icon in `icons.json` that has no take yet, then cuts all of
   them out to `public/images/coral-icons/` and writes
   `public/data/coral_icon_sizes.json`. Review `review/contact_sheet.png`.
   - redraw one: `--retake moray`  (old takes are kept in `raw/`)
   - go back: `--pick moray=1`
   - hand-fixed drawing: put it at `hand/<name>.png`; it always wins
   - just re-cut: `--cut-only`

Adding an icon: add an entry to `icons.json` (name, subject, rank 1-6,
match taxa, aspect, marker height h), then run steps 3 and 2.

Gemini key: `~/.config/misq-video/gemini_api_key` (shared with the video
pipelines). Never print it.
