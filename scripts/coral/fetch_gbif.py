#!/usr/bin/env python3
"""Coral page, step 1: pull every GBIF occurrence for Moorea's reef.

Study area = the OpenStreetMap outline of Mo'orea (relation 10045248),
buffered out to REEF_KM so it takes in the lagoon, the barrier reef and
the top of the outer slope. By default the island's land is cut out
(keeping a 100 m shore band), leaving the ring of water; --with-land
keeps the whole island.

GBIF's search API stops at offset 100,000, so the query is split into
year windows (bisected until each is under the cap) and every page is
cached in cache/ so reruns are cheap.

Outputs (public/data/):
  coral_boundary.geojson     study-area ring + island outline
  coral_occurrences.csv      one row per species per ~10 m spot (see DEDUP)
  coral_species.csv          one row per species, with common name + counts

Usage:  python3 scripts/coral/fetch_gbif.py [--with-land] [--refresh]
        python3 scripts/coral/fetch_gbif.py --dwca ~/Downloads/0001234-....zip   (faster: a GBIF download)
"""
import argparse
import csv
import hashlib
import io
import json
import math
import sys
import time
from collections import defaultdict
from pathlib import Path

import requests
from shapely.geometry import Point, mapping, shape
from shapely.ops import transform

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CACHE = HERE / "cache"
OUT = REPO / "public" / "data"
UA = {"User-Agent": "species-map-builder/1.0"}
OSM_RELATION = 10045248
REEF_KM = 2.5
SHORE_KM = 0.1
DEDUP_DECIMALS = 4  # ~11 m: repeated transect counts at one site collapse
GBIF = "https://api.gbif.org/v1"


def cached_get(url, params=None, refresh=False):
    key = hashlib.sha1((url + json.dumps(params, sort_keys=True)).encode()).hexdigest()
    f = CACHE / f"{key}.json"
    if f.exists() and not refresh:
        return json.loads(f.read_text())
    for attempt in range(6):
        r = requests.get(url, params=params, headers=UA, timeout=60)
        if r.status_code == 200:
            CACHE.mkdir(exist_ok=True)
            f.write_text(r.text)
            return r.json()
        time.sleep(2 ** attempt)
    r.raise_for_status()


def study_area(marine_only):
    js = cached_get(
        "https://nominatim.openstreetmap.org/lookup",
        {"osm_ids": f"R{OSM_RELATION}", "format": "json", "polygon_geojson": 1},
    )
    island = shape(js[0]["geojson"])
    lat0 = island.centroid.y
    kx, ky = 111.32 * math.cos(math.radians(lat0)), 110.57  # km per degree
    to_km = lambda x, y, z=None: (x * kx, y * ky)
    to_deg = lambda x, y, z=None: (x / kx, y / ky)
    island_km = transform(to_km, island)
    ring = transform(to_deg, island_km.buffer(REEF_KM, 64))
    # marine clip keeps a SHORE_KM band of the coast: shoreline labs (Gump
    # Station, CRIOBE) georeference many reef specimens just onshore
    inland = transform(to_deg, island_km.buffer(-SHORE_KM, 64))
    area = ring.difference(inland) if marine_only else ring
    # query with the full ring always, so page caches serve both modes
    return island, ring.simplify(0.0002), area.simplify(0.0002)


def wkt_ccw(geom):
    # GBIF wants counter-clockwise outer rings; use the convex hull for the
    # query and clip precisely afterwards.
    hull = geom.convex_hull.exterior
    coords = list(hull.coords)
    from shapely.geometry import LinearRing
    if not LinearRing(coords).is_ccw:
        coords = coords[::-1]
    return "POLYGON((" + ",".join(f"{x:.5f} {y:.5f}" for x, y in coords) + "))"


def count(params):
    return cached_get(f"{GBIF}/occurrence/search", {**params, "limit": 0})["count"]


def windows(base, lo, hi):
    n = count({**base, "year": f"{lo},{hi}"})
    if n == 0:
        return []
    if n <= 99_000 or lo == hi:
        return [(f"{lo},{hi}", n)]
    mid = (lo + hi) // 2
    return windows(base, lo, mid) + windows(base, mid + 1, hi)


def fetch_all(base, refresh):
    wins = windows(base, 1700, time.gmtime().tm_year)
    nyear = count(base) - sum(n for _, n in wins)
    plan = [({"year": y}, n) for y, n in wins]
    if nyear > 0:
        # records with no year: ask for them separately via a date-less
        # filter is not possible, so page the undated remainder by dataset.
        print(f"  note: {nyear} records lack a year and are skipped", file=sys.stderr)
    for extra, n in plan:
        print(f"  year {extra['year']}: {n} records", file=sys.stderr)
        for off in range(0, n, 300):
            page = cached_get(
                f"{GBIF}/occurrence/search",
                {**base, **extra, "limit": 300, "offset": off},
                refresh,
            )
            yield from page["results"]


# How a record was made, for the dots page. Survey counts and naturalist
# sightings are both HUMAN_OBSERVATION in GBIF; the citizen-science datasets
# (iNaturalist, eBird) are split out by their keys.
NATURALIST = {"50c9509d-22c7-4a22-a47d-8c48425ef4a7", "4fa7b334-ce0d-4e88-aaae-2e0c138d049e"}


def method_of(rec):
    b = rec.get("basisOfRecord") or ""
    if b == "HUMAN_OBSERVATION":
        return "sighting" if rec.get("datasetKey") in NATURALIST else "survey"
    if b == "MATERIAL_SAMPLE":
        return "sample"
    if b in ("PRESERVED_SPECIMEN", "LIVING_SPECIMEN", "MATERIAL_CITATION"):
        return "specimen"
    return "other"


PHOTO_OK = ("creativecommons.org/licenses/by/", "creativecommons.org/licenses/by-nc/",
            "creativecommons.org/publicdomain/")


def first_photo(rec):
    for m in rec.get("media") or []:
        lic = (m.get("license") or "").replace("https://", "http://")
        # Smithsonian (NMNH) images refuse to load on other sites; skip them
        if "nmnh.si.edu" in (m.get("identifier") or ""):
            continue
        if m.get("type") == "StillImage" and m.get("identifier") and any(p in lic for p in PHOTO_OK):
            return m["identifier"], lic, m.get("rightsHolder") or m.get("creator") or rec.get("recordedBy") or ""
    return "", "", ""


def from_dwca(path):
    """Yield API-shaped records from a GBIF Darwin Core Archive download
    (the zip, or the folder it unzips to)."""
    import zipfile
    csv.field_size_limit(10**9)
    p = Path(path).expanduser()
    if p.is_dir():
        names = [x.name for x in p.iterdir()]
        opener = lambda n: open(p / n, "rb")
    else:
        z = zipfile.ZipFile(p)
        names = z.namelist()
        opener = z.open
    media = defaultdict(list)
    if "multimedia.txt" in names:
        with opener("multimedia.txt") as f:
            for m in csv.DictReader(io.TextIOWrapper(f, "utf-8"), delimiter="\t", quoting=csv.QUOTE_NONE):
                media[m["gbifID"]].append(m)
    dsnames = {}
    with opener("occurrence.txt") as f:
        for r in csv.DictReader(io.TextIOWrapper(f, "utf-8"), delimiter="\t", quoting=csv.QUOTE_NONE):
            if r.get("occurrenceStatus", "PRESENT").upper() == "ABSENT":
                continue
            try:
                lat, lon = float(r["decimalLatitude"]), float(r["decimalLongitude"])
            except (KeyError, ValueError):
                continue
            yield {
                "species": r.get("species") or "", "decimalLatitude": lat, "decimalLongitude": lon,
                "speciesKey": r.get("speciesKey") or "", "kingdom": r.get("kingdom", ""),
                "phylum": r.get("phylum", ""), "class": r.get("class", ""), "order": r.get("order", ""),
                "family": r.get("family", ""), "genus": r.get("genus", ""),
                "year": int(r["year"]) if (r.get("year") or "").isdigit() else None,
                "eventDate": r.get("eventDate", ""), "basisOfRecord": r.get("basisOfRecord", ""),
                "datasetKey": r.get("datasetKey", ""), "datasetName": r.get("datasetName", ""),
                "recordedBy": r.get("recordedBy", ""), "vernacularName": r.get("vernacularName", ""),
                "depth": r.get("depth", ""),
                "iucnRedListCategory": r.get("iucnRedListCategory", ""),
                "publishingCountry": r.get("publishingCountry", ""),
                "isSequenced": r.get("isSequenced", ""),
                "media": media.get(r["gbifID"], []),
            }


def common_name(species):
    """English common name: GBIF's vernacular names for the species, found
    through a name match (the 2026 backbone's alphanumeric keys have no
    vernacular endpoint, the match returns the legacy numeric key)."""
    try:
        m = cached_get(f"{GBIF}/species/match", {"name": species, "strict": "true"})
        k = m.get("usageKey") if m.get("rank") == "SPECIES" else None
        if not k:
            return ""
        js = cached_get(f"{GBIF}/species/{k}/vernacularNames", {"limit": 200})
    except requests.RequestException:
        return ""
    names = [v for v in js.get("results", []) if v.get("language") == "eng"]
    if not names:
        return ""
    tally = defaultdict(int)
    for v in names:
        tally[v["vernacularName"].strip()] += 1
    best = max(tally.items(), key=lambda kv: (kv[1], -len(kv[0])))[0]
    return best[:1].upper() + best[1:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--with-land", action="store_true", help="keep island records too")
    ap.add_argument("--refresh", action="store_true", help="ignore cached pages")
    ap.add_argument("--dwca", help="read a GBIF Darwin Core Archive zip instead of the API")
    a = ap.parse_args()

    a.marine_only = not a.with_land
    island, ring, area = study_area(a.marine_only)
    base = {
        "geometry": wkt_ccw(ring),
        "hasCoordinate": "true",
        "hasGeospatialIssue": "false",
        "occurrenceStatus": "PRESENT",
    }
    if a.dwca:
        records = from_dwca(a.dwca)
        print(f"reading {a.dwca}", file=sys.stderr)
    else:
        print(f"study area: {area.area:.4f} sq deg, query total {count(base)}", file=sys.stderr)
        records = fetch_all(base, a.refresh)

    rows, seen, datasets = [], {}, defaultdict(int)
    # depth page: only records with a depth, one row per species, spot and
    # whole meter of depth
    drows, dseen = [], {}
    # year page: one row per species, spot and year
    yrows, yseen = [], {}
    # combined page: one row per species, spot and value combination
    mrows, mseen = [], {}
    per_species = defaultdict(lambda: {"n": 0, "years": set(), "photo": None})
    meta = {}
    inat_names = {}
    for rec in records:
        sp = rec.get("species")
        lat, lon = rec.get("decimalLatitude"), rec.get("decimalLongitude")
        if not sp or lat is None or rec.get("basisOfRecord") == "FOSSIL_SPECIMEN":
            continue
        if not area.contains(Point(lon, lat)):
            continue
        datasets[rec.get("datasetKey") or ""] += 1
        photo = first_photo(rec)
        if rec.get("vernacularName") and rec.get("datasetKey") == "50c9509d-22c7-4a22-a47d-8c48425ef4a7":
            inat_names.setdefault(sp, rec["vernacularName"])
        s = per_species[sp]
        s["n"] += 1
        if rec.get("year"):
            s["years"].add(rec["year"])
        if photo[0] and not s["photo"]:
            s["photo"] = photo
        meta[sp] = {k: rec.get(k, "") for k in
                    ("speciesKey", "kingdom", "phylum", "class", "order", "family", "genus")}
        try:
            depth = float(rec.get("depth")) if rec.get("depth") not in (None, "") else None
        except (TypeError, ValueError):
            depth = None
        if depth is not None and depth >= 0:
            dkey = (sp, round(lat, DEDUP_DECIMALS), round(lon, DEDUP_DECIMALS), round(depth))
            if dkey in dseen:
                dseen[dkey]["n"] += 1
            else:
                drows.append({"species": sp, "lat": round(lat, 6), "lon": round(lon, 6),
                              "year": rec.get("year") or "", "depth": round(depth, 1), "n": 1,
                              "photo": photo[0], "photoLicense": photo[1], "photoBy": photo[2]})
                dseen[dkey] = drows[-1]
        yr = rec.get("year")
        if yr not in (None, ""):
            ykey = (sp, round(lat, DEDUP_DECIMALS), round(lon, DEDUP_DECIMALS), int(float(yr)))
            if ykey in yseen:
                yseen[ykey]["n"] += 1
            else:
                yrows.append({"species": sp, "lat": round(lat, 6), "lon": round(lon, 6),
                              "year": int(float(yr)), "n": 1,
                              "photo": photo[0], "photoLicense": photo[1], "photoBy": photo[2]})
                yseen[ykey] = yrows[-1]
        method = method_of(rec)
        mdepth = round(depth) if depth is not None and depth >= 0 else ""
        myear = int(float(yr)) if yr not in (None, "") else ""
        iucn = rec.get("iucnRedListCategory") or ""
        country = rec.get("publishingCountry") or ""
        seq = "1" if str(rec.get("isSequenced", "")).lower() == "true" else "0"
        mkey = (sp, round(lat, DEDUP_DECIMALS), round(lon, DEDUP_DECIMALS), myear, mdepth, method, country, seq)
        if mkey in mseen:
            mseen[mkey]["n"] += 1
        else:
            mrows.append({"species": sp, "lat": round(lat, 6), "lon": round(lon, 6), "year": myear,
                          "depth": round(depth, 1) if mdepth != "" else "", "method": method,
                          "iucn": iucn, "country": country, "seq": seq, "n": 1,
                          "photo": photo[0], "photoLicense": photo[1], "photoBy": photo[2]})
            mseen[mkey] = mrows[-1]
        key = (sp, round(lat, DEDUP_DECIMALS), round(lon, DEDUP_DECIMALS), method)
        if key in seen:
            seen[key]["n"] += 1
            continue
        rows.append({
            "species": sp, "kingdom": rec.get("kingdom", ""), "phylum": rec.get("phylum", ""),
            "class": rec.get("class", ""), "order": rec.get("order", ""),
            "family": rec.get("family", ""), "lat": round(lat, 6), "lon": round(lon, 6),
            "date": (rec.get("eventDate") or "")[:10], "year": rec.get("year") or "",
            "basisOfRecord": rec.get("basisOfRecord", ""), "datasetKey": rec.get("datasetKey", ""),
            "photo": photo[0], "photoLicense": photo[1], "photoBy": photo[2],
            "method": method, "n": 1,
        })
        seen[key] = rows[-1]

    print(f"{len(rows)} spots, {len(per_species)} species", file=sys.stderr)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:
        commons = dict(zip(sorted(meta), ex.map(common_name, sorted(meta))))
    for sp, n in inat_names.items():  # iNaturalist's English names fill gaps
        if not commons.get(sp):
            commons[sp] = n[:1].upper() + n[1:]
    print(f"  common names for {sum(bool(v) for v in commons.values())}/{len(meta)} species",
          file=sys.stderr)

    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "coral_occurrences.csv", "w", newline="") as f:
        # only what the page reads; taxonomy lives in coral_species.csv
        cols = ["species", "common", "lat", "lon", "year", "method", "n", "photo", "photoLicense", "photoBy"]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({**r, "common": commons.get(r["species"], "")})
    with open(OUT / "coral_depth.csv", "w", newline="") as f:
        cols = ["species", "common", "lat", "lon", "year", "depth", "n", "photo", "photoLicense", "photoBy"]
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in drows:
            w.writerow({**r, "common": commons.get(r["species"], "")})
    print(f"{len(drows)} depth spots, {sum(r['n'] for r in drows)} records with depth", file=sys.stderr)
    with open(OUT / "coral_moorea.csv", "w", newline="") as f:
        cols = ["species", "common", "lat", "lon", "year", "depth", "method", "iucn", "country", "seq", "n", "photo", "photoLicense", "photoBy"]
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in mrows:
            w.writerow({**r, "common": commons.get(r["species"], "")})
    print(f"{len(mrows)} combined spots, {sum(r['n'] for r in mrows)} records", file=sys.stderr)
    with open(OUT / "coral_years.csv", "w", newline="") as f:
        cols = ["species", "common", "lat", "lon", "year", "n", "photo", "photoLicense", "photoBy"]
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in yrows:
            w.writerow({**r, "common": commons.get(r["species"], "")})
    print(f"{len(yrows)} year spots, {sum(r['n'] for r in yrows)} records with a year", file=sys.stderr)
    with open(OUT / "coral_species.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["species", "common", "kingdom", "phylum", "class", "order", "family",
                    "genus", "records", "firstYear", "lastYear", "photo"])
        for sp, s in sorted(per_species.items(), key=lambda kv: -kv[1]["n"]):
            m = meta[sp]
            yrs = sorted(s["years"])
            w.writerow([sp, commons.get(sp, ""), m["kingdom"], m["phylum"], m["class"], m["order"],
                        m["family"], m["genus"], s["n"], yrs[0] if yrs else "",
                        yrs[-1] if yrs else "", (s["photo"] or ("",))[0]])
    (OUT / "coral_boundary.geojson").write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"role": "study-area", "reef_km": REEF_KM,
                                               "marine_only": a.marine_only},
             "geometry": mapping(area)},
            {"type": "Feature", "properties": {"role": "island"}, "geometry": mapping(island.simplify(0.0002))},
        ]}))
    with open(HERE / "datasets.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["datasetKey", "datasetName", "license", "records"])
        for k, c in sorted(datasets.items(), key=lambda kv: -kv[1]):
            ds = cached_get(f"{GBIF}/dataset/{k}") if k else {}
            w.writerow([k, ds.get("title", ""), ds.get("license", ""), c])
    print("wrote coral_occurrences.csv, coral_species.csv, coral_boundary.geojson, datasets.csv",
          file=sys.stderr)


if __name__ == "__main__":
    main()
