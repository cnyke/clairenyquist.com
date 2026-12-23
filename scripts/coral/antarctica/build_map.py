#!/usr/bin/env python3
"""Antarctica page (src/pages/antarctica.astro): occurrences -> compact map data.

Reads the GBIF simple-CSV download (DOI 10.15468/dl.8zjhyt: country =
Antarctica (AQ), occurrence status present, with coordinates, no geospatial
issues) and writes:

  public/data/antarctica_species.json   one entry per species:
      [name, common, group, icon, color, records]
  public/data/antarctica_points.csv     one row per species per spot (see --decimals):
      x, y (EPSG:3031 polar stereographic, units of 100 m), species index,
      records, first year, last year
  public/data/antarctica_groups.json    group order, base colors, record counts
  scripts/coral/antarctica/datasets.csv record counts per dataset, for credits

The simple-CSV format has no multimedia file and no common names; the page
shows no photos, and the common-name field stays empty.

Drops fossils, absent records, records with no coordinates or no species
name. Microbes (bacteria and archaea, nearly all from DNA samples) are
left out unless --with-microbes.

Color: every species gets its own color from its group's hue family
(hashed from the name, so it is stable across rebuilds).
Icon: most specific taxon matched in antarctica/icons.json.

Usage:  python3 scripts/coral/antarctica/build_map.py "~/Downloads/Antarctica GBIF (12.23.26).csv"
"""
import argparse
import colorsys
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
OUT = REPO / "public" / "data"

MICROBE_KINGDOMS = {"Bacteria", "Archaea", "Pseudomonadati", "Bacillati", "Thermoproteati",
                    "Methanobacteriati", "Fusobacteriati", "Thermotogati", "Nanobdellati",
                    "Promethearchaeati"}

# group: (default icon, base hue in degrees, test). Order = legend order.
GROUPS = [
    ("Mammals", "weddell-seal", 0, lambda r: r["class"] == "Mammalia"),
    ("Birds", "petrel", 28, lambda r: r["class"] == "Aves"),
    ("Fishes", "fish", 215, lambda r: r["class"] in ("Teleostei", "Actinopterygii", "Actinopteri",
                                                     "Elasmobranchii", "Chondrichthyes", "Myxini")),
    ("Insects, spiders & mites", "insect", 50, lambda r: r["class"] in ("Insecta", "Arachnida", "Collembola", "Entognatha")),
    ("Sea invertebrates", "crustacean", 300, lambda r: r["kingdom"] == "Animalia"),
    ("Flowering plants & ferns", "flower", 105, lambda r: r["phylum"] == "Tracheophyta"),
    ("Mosses", "moss", 150, lambda r: r["phylum"] in ("Bryophyta", "Marchantiophyta", "Anthocerotophyta")),
    ("Lichens & fungi", "lichen", 75, lambda r: r["kingdom"] == "Fungi"),
    ("Algae & plankton", "diatom", 180, lambda r: r["kingdom"] in ("Plantae", "Chromista", "Protozoa")),
    ("Microbes", "diatom", 265, lambda r: r["kingdom"] in MICROBE_KINGDOMS),
    ("Other", "bristle-worm", 0, lambda r: True),
]

COLS = ["gbifID", "species", "kingdom", "phylum", "class", "order", "family", "genus",
        "decimalLatitude", "decimalLongitude", "year", "basisOfRecord", "occurrenceStatus",
        "datasetKey", "datasetName", "vernacularName", "recordedBy"]


def h01(s, salt):
    d = hashlib.md5((salt + s).encode()).digest()
    return int.from_bytes(d[:4], "big") / 2**32


def species_color(name, hue, group):
    """Group hue +/- 22 degrees, lightness and saturation varied per species;
    kept dark enough to read on white land and gray sea."""
    if group == "Other":
        return "#6b7280"
    hh = ((hue + (h01(name, "h") - 0.5) * 44) % 360) / 360
    l = 0.30 + 0.22 * h01(name, "l")
    s = 0.55 + 0.40 * h01(name, "s")
    r, g, b = colorsys.hls_to_rgb(hh, l, s)
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--with-microbes", action="store_true")
    ap.add_argument("--grid", type=float, default=1000,
                    help="merge a species' records within one grid cell this many meters wide, in the polar projection")
    ap.add_argument("--track-grid", type=float, default=10000,
                    help="coarser cell for MACHINE_OBSERVATION records (satellite tags on seals, penguins, "
                         "whales), whose millions of track fixes would otherwise swamp the map")
    a = ap.parse_args()
    src = Path(a.folder).expanduser()
    csv.field_size_limit(10**9)

    icons = json.loads((HERE / "icons.json").read_text())["icons"]
    by_taxon = {}
    for ic in icons:
        for t in ic["match"]:
            by_taxon.setdefault(t, ic["name"])

    from pyproj import Transformer
    to3031 = Transformer.from_crs(4326, 3031, always_xy=True)
    G = a.grid
    spots = {}  # (sp, lat, lon) -> [n, y0, y1]
    sp_rec = {}  # species -> taxonomy row
    sp_n = Counter()
    sp_common = {}
    datasets = Counter()
    ds_name = {}
    dropped = Counter()
    with open(src, encoding="utf-8", newline="") as f:
        rd = csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
        head = next(rd)
        ix = [head.index(c) if c in head else None for c in COLS]
        for row in rd:
            r = {c: (row[i] if i is not None and i < len(row) else "") for c, i in zip(COLS, ix)}
            if r["occurrenceStatus"].upper() == "ABSENT":
                dropped["absent"] += 1
                continue
            if r["basisOfRecord"] == "FOSSIL_SPECIMEN":
                dropped["fossil"] += 1
                continue
            sp = r["species"]
            if not sp:
                dropped["no species name"] += 1
                continue
            if not a.with_microbes and r["kingdom"] in MICROBE_KINGDOMS:
                dropped["microbe"] += 1
                continue
            try:
                lat, lon = float(r["decimalLatitude"]), float(r["decimalLongitude"])
            except ValueError:
                dropped["no coordinates"] += 1
                continue
            if lat > -45:  # stray points far outside the region
                dropped["outside"] += 1
                continue
            X, Y = to3031.transform(lon, lat)
            g = a.track_grid if r["basisOfRecord"] == "MACHINE_OBSERVATION" else G
            key = (sp, round(X / g) * g, round(Y / g) * g)
            y = int(r["year"]) if r["year"].isdigit() else 0
            s = spots.get(key)
            if s is None:
                spots[key] = [1, y, y, X, Y]
            else:
                s[0] += 1
                s[3] += X
                s[4] += Y
                if y:
                    if not s[1] or y < s[1]:
                        s[1] = y
                    if y > s[2]:
                        s[2] = y
            sp_n[sp] += 1
            if sp not in sp_rec:
                sp_rec[sp] = r
            if r["vernacularName"] and sp not in sp_common:
                sp_common[sp] = r["vernacularName"]
            datasets[r["datasetKey"]] += 1
            ds_name.setdefault(r["datasetKey"], r["datasetName"])

    names = sorted(sp_n, key=lambda s: -sp_n[s])
    idx = {s: i for i, s in enumerate(names)}
    gname = [g[0] for g in GROUPS]
    species_out, g_records, g_species = [], Counter(), Counter()
    for s in names:
        r = sp_rec[s]
        g = next(g for g in GROUPS if g[3](r))
        icon = next((by_taxon[r[k]] for k in ("genus", "family", "order", "class", "phylum", "kingdom")
                     if r[k] in by_taxon), g[1])
        species_out.append([s, sp_common.get(s, ""), gname.index(g[0]), icon,
                            species_color(s, g[2], g[0]), sp_n[s]])
        g_records[g[0]] += sp_n[s]
        g_species[g[0]] += 1

    # each species' group as an index into groups.json, which lists only
    # the groups that have records (the page reads group names from there)
    present = [g[0] for g in GROUPS if g_records[g[0]]]
    for row in species_out:
        row[2] = present.index(gname[row[2]])

    OUT.joinpath("antarctica_species.json").write_text(
        json.dumps(species_out, ensure_ascii=False, separators=(",", ":")))
    groups_out = [{"name": g[0], "color": species_color("", g[2], g[0]) if g[0] == "Other"
                   else "#%02x%02x%02x" % tuple(round(c * 255) for c in colorsys.hls_to_rgb(g[2] / 360, 0.42, 0.75)),
                   "records": g_records[g[0]], "species": g_species[g[0]]}
                  for g in GROUPS if g_records[g[0]]]
    OUT.joinpath("antarctica_groups.json").write_text(json.dumps(groups_out, indent=1))
    with open(OUT / "antarctica_points.csv", "w", newline="") as f:
        w = csv.writer(f)
        # x, y: the mean position of the cell's records in EPSG:3031, in
        # units of 100 m (cell centers would line the dots up in a lattice)
        w.writerow(["x", "y", "sp", "n", "y0", "y1"])
        # common species first, rarer ones drawn on top
        for (sp, gx, gy), (n, y0, y1, sx, sy) in sorted(spots.items(), key=lambda kv: idx[kv[0][0]]):
            w.writerow([round(sx / n / 100), round(sy / n / 100), idx[sp], n if n > 1 else "", y0 or "", y1 if y1 != y0 else ""])
    with open(HERE / "datasets.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["datasetKey", "datasetName", "records"])
        for k, n in datasets.most_common():
            w.writerow([k, ds_name.get(k, ""), n])

    print(f"{sum(sp_n.values()):,} records, {len(names):,} species, {len(spots):,} dots")
    print("dropped:", dict(dropped))
    for g in groups_out:
        print(f"  {g['name']}: {g['records']:,} records, {g['species']:,} species")


if __name__ == "__main__":
    main()
