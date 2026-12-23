#!/usr/bin/env python3
"""Pack a map's points CSV into the two gzipped binary files its page loads.

    python3 scripts/coral/pack_points.py antarctica
    python3 scripts/coral/pack_points.py svalbard

Run after that place's build_map.py. Reads public/data/<place>_points.csv
(kept as the plain-text copy of the data, and the fallback for browsers
without DecompressionStream) and writes:

  <place>_overview.bin.gz  drawn first: one dot per species group per small
                           square (the most-recorded species there), about
                           one dot per screen pixel at the opening zoom
  <place>_points.bin.gz    every dot, swapped in once it arrives; about a
                           third smaller than the gzipped CSV, and no text to
                           parse

Binary layout, little-endian, one array after another:
  uint32 N
  int32  originA, originB    the CSV's first two columns, in the CSV's units:
  uint32 step                value = q * step + origin
  uint16 qa[N], qb[N]
  uint16 sp[N]               species index into <place>_species.json
full file only:
  uint16 n[N]                records (1 when the CSV leaves it blank)
  uint16 y0[N], y1[N]        first and last year (0 = unknown)

Antarctica's columns are EPSG:3031 x, y in units of 100 m, packed at a 200 m
step so the 60 deg S edge fits in 16 bits; Svalbard's are lat, lon in
thousandths of a degree, packed exactly. Dots are already merged per 1 km
(Antarctica) or ~100 m (Svalbard) square, so nothing visible is lost.

The files are gzipped here, not by the server: GitHub Pages compresses text
types only, so the pages inflate them with DecompressionStream.
"""
import csv
import gzip
import json
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "public" / "data"
# per place: quantization step, and the overview square in CSV units
PLACES = {
    "antarctica": dict(step=2, cell=(100, 100)),  # 10 km squares
    "svalbard": dict(step=1, cell=(18, 90)),  # ~2 km at 78 deg N
}


def write(path, header, arrays):
    n = len(arrays[0])
    raw = (np.array([n], "<u4").tobytes() + np.array(header[:2], "<i4").tobytes()
           + np.array([header[2]], "<u4").tobytes() + b"".join(a.tobytes() for a in arrays))
    path.write_bytes(gzip.compress(raw, 9, mtime=0))
    print(f"{path.relative_to(REPO)}: {n:,} dots, {path.stat().st_size / 1e6:.2f} MB")


def main(place):
    cfg = PLACES[place]
    groups = np.array([s[2] for s in json.loads((DATA / f"{place}_species.json").read_text())])
    with open(DATA / f"{place}_points.csv", newline="") as f:
        rows = list(csv.reader(f))[1:]
    a = np.array([int(r[0]) for r in rows])
    b = np.array([int(r[1]) for r in rows])
    sp = np.array([int(r[2]) for r in rows])
    n = np.array([int(r[3] or 1) for r in rows])
    y0 = np.array([int(r[4] or 0) for r in rows])
    y1 = np.array([int(r[5] or r[4] or 0) for r in rows])
    step = cfg["step"]
    oa, ob = int(a.min()), int(b.min())
    qa = np.round((a - oa) / step)
    qb = np.round((b - ob) / step)
    assert qa.max() <= 65535 and qb.max() <= 65535, "coordinates don't fit 16 bits; raise step"
    assert n.max() <= 65535 and sp.max() <= 65535
    header = (oa, ob, step)

    write(DATA / f"{place}_points.bin.gz", header,
          [qa.astype("<u2"), qb.astype("<u2"), sp.astype("<u2"),
           n.astype("<u2"), y0.astype("<u2"), y1.astype("<u2")])

    # Overview: per group and square, the dot with the most records, kept in
    # the CSV's order so the overplotting matches the full map
    ca, cb = cfg["cell"]
    best = {}
    for i in range(len(a)):
        k = (groups[sp[i]], a[i] // ca, b[i] // cb)
        if k not in best or n[i] > n[best[k]]:
            best[k] = i
    keep = np.array(sorted(best.values()))
    write(DATA / f"{place}_overview.bin.gz", header,
          [qa[keep].astype("<u2"), qb[keep].astype("<u2"), sp[keep].astype("<u2")])


if __name__ == "__main__":
    for p in sys.argv[1:] or PLACES:
        main(p)
