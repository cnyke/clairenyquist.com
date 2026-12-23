#!/usr/bin/env python3
"""Coral page, step 2: give every species an icon, a group and a color.

Reads public/data/coral_species.csv (from fetch_gbif.py) and icons.json.

Icon: the most specific taxon that names an icon wins, genus first, then
family, order, class, phylum, kingdom. Species nothing matches fall to
their group's default icon and are listed in review/unmatched.csv, ranked
by record count, so new drawings can be added where they matter most.

Color: the color you'd name if asked "what color is a parrotfish?",
estimated per species by Gemini (cached in colors.json, batches of 120),
then pushed dark enough to read on the pale basemap. color_overrides.json
({"Genus species" or "Genus": "#hex"}) always wins; edit it by hand.

Writes public/data/coral_taxa.json: {species: [icon, group, color, rank]}.

Usage:  python3 scripts/coral/assign_taxa.py [--no-colors]
"""
import argparse
import colorsys
import csv
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SPECIES = REPO / "public" / "data" / "coral_species.csv"
OUT = REPO / "public" / "data" / "coral_taxa.json"
COLORS = HERE / "colors.json"
OVERRIDES = HERE / "color_overrides.json"
KEY_FILE = Path.home() / ".config" / "misq-video" / "gemini_api_key"
TEXT_MODEL = "gemini-3.5-flash"

# group: (default icon, fallback color, test on the species row)
GROUPS = [
    ("Fishes", "fish", "#2f7fb8", lambda r: r["class"] in ("Actinopterygii", "Teleostei", "Elasmobranchii", "Actinopteri", "Chondrichthyes")),
    ("Marine mammals", "dolphin", "#5b6b7a", lambda r: r["class"] == "Mammalia"),
    ("Reptiles", "sea-turtle", "#4f7a4a", lambda r: r["class"] in ("Reptilia", "Testudines", "Squamata")),
    ("Birds", "bird", "#7a6a55", lambda r: r["class"] == "Aves"),
    ("Corals & kin", "coral", "#d0702f", lambda r: r["phylum"] in ("Cnidaria", "Ctenophora")),
    ("Mollusks", "mollusk", "#b5823a", lambda r: r["phylum"] == "Mollusca"),
    ("Crustaceans", "crustacean", "#d64f3a", lambda r: r["phylum"] == "Arthropoda" and r["class"] not in ("Insecta", "Arachnida")),
    ("Echinoderms", "sea-star", "#8a4fc4", lambda r: r["phylum"] == "Echinodermata"),
    ("Sponges & sea squirts", "sponge", "#c9a20a", lambda r: r["phylum"] in ("Porifera",) or r["class"] in ("Ascidiacea", "Thaliacea")),
    ("Algae & seagrass", "algae", "#2fae57", lambda r: r["kingdom"] in ("Plantae", "Chromista", "Bacteria", "Protozoa",
                                                           "Pseudomonadati", "Methanobacteriati", "Bacillati")),
    ("Worms & small things", "bristle-worm", "#c2507a", lambda r: True),
]


def readable(hexcolor):
    """Keep the hue, but darken until the ink has at least ~3:1 contrast
    against the pale basemap (relative luminance <= 0.25), the depth of the
    Audubon page's colors. Near-grays stay gray instead of turning muddy."""
    h = hexcolor.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    hh, l, s = colorsys.rgb_to_hls(r, g, b)
    if s < 0.2:
        s = min(s, 0.12)

    def lum(rgb):
        lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    rgb = colorsys.hls_to_rgb(hh, l, s)
    while lum(rgb) > 0.25 and l > 0.05:
        l -= 0.01
        rgb = colorsys.hls_to_rgb(hh, l, s)
    return "#%02x%02x%02x" % tuple(round(v * 255) for v in rgb)


def gemini_colors(rows, cache):
    todo = [r for r in rows if r["species"] not in cache]
    if not todo:
        return
    k = os.environ.get("GEMINI_API_KEY") or (KEY_FILE.read_text().strip() if KEY_FILE.exists() else "")
    if not k:
        print("no Gemini key; colors fall back to group colors", file=sys.stderr)
        return
    from concurrent.futures import ThreadPoolExecutor
    from google import genai
    from google.genai import types
    # a hung call must not stall the run: 2-minute timeout, 4 batches at once
    client = genai.Client(api_key=k, http_options=types.HttpOptions(timeout=120_000))

    def one(batch):
        lines = "\n".join(f"{r['species']} | {r['common'] or '-'} | {r['family']}" for r in batch)
        prompt = (
            "For each organism below (scientific name | common name | family), give the single "
            "dominant color a naturalist would name if asked what color it is in life, as a hex "
            "code. Use its most typical living coloration (for corals, the living colony, not the "
            "white skeleton). Answer ONLY as JSON: {\"Scientific name\": \"#rrggbb\", ...}.\n\n" + lines
        )
        for attempt in range(3):
            try:
                resp = client.models.generate_content(model=TEXT_MODEL, contents=prompt)
                return batch, json.loads(re.search(r"\{.*\}", resp.text, re.S).group(0))
            except Exception as e:
                print(f"  color batch: {type(e).__name__}: {str(e)[:100]}", file=sys.stderr)
        return batch, {}

    batches = [todo[i:i + 120] for i in range(0, len(todo), 120)]
    done = 0
    with ThreadPoolExecutor(4) as ex:
        for batch, got in ex.map(one, batches):
            for r in batch:
                c = got.get(r["species"], "")
                if re.fullmatch(r"#[0-9a-fA-F]{6}", c or ""):
                    cache[r["species"]] = c.lower()
            done += len(batch)
            COLORS.write_text(json.dumps(cache, indent=0, sort_keys=True))
            print(f"  colors {done}/{len(todo)}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-colors", action="store_true")
    a = ap.parse_args()
    icons = json.loads((HERE / "icons.json").read_text())["icons"]
    by_taxon = {}
    for ic in icons:
        for t in ic["match"]:
            by_taxon.setdefault(t, ic)
    rank_of = {ic["name"]: ic["rank"] for ic in icons}
    rows = list(csv.DictReader(open(SPECIES)))
    cache = json.loads(COLORS.read_text()) if COLORS.exists() else {}
    if not a.no_colors:
        gemini_colors(rows, cache)
    over = json.loads(OVERRIDES.read_text()) if OVERRIDES.exists() else {}

    out, unmatched, usage = {}, Counter(), Counter()
    for r in rows:
        gname, gicon, gcolor, _ = next(g for g in GROUPS if g[3](r))
        icon = None
        for rank in ("genus", "family", "order", "class", "phylum", "kingdom"):
            ic = by_taxon.get(r.get(rank, ""))
            if ic:
                icon = ic["name"]
                break
        if icon is None or icon in (gicon,):
            unmatched[(gname, r["class"], r["order"], r["family"])] += int(r["records"])
        icon = icon or gicon
        sp = r["species"]
        genus = sp.split(" ")[0]
        color = over.get(sp) or over.get(genus) or (readable(cache[sp]) if sp in cache else gcolor)
        out[sp] = [icon, gname, color, rank_of.get(icon, 4)]
        usage[icon] += int(r["records"])
    OUT.write_text(json.dumps(out, separators=(",", ":"), sort_keys=True))
    (HERE / "review").mkdir(exist_ok=True)
    with open(HERE / "review" / "unmatched.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["group", "class", "order", "family", "records"])
        for k, n in unmatched.most_common():
            w.writerow([*k, n])
    with open(HERE / "review" / "icon_usage.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["icon", "records"])
        for ic in icons:
            w.writerow([ic["name"], usage.get(ic["name"], 0)])
    unused = [ic["name"] for ic in icons if not usage.get(ic["name"])]
    print(f"{len(out)} species -> {OUT.relative_to(REPO)}; "
          f"{sum(unmatched.values())} records on group-default icons; "
          f"{len(unused)} icons unused: {' '.join(unused)}", file=sys.stderr)


if __name__ == "__main__":
    main()
