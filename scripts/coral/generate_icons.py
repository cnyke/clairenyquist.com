#!/usr/bin/env python3
"""Coral page, step 3: draw every icon in icons.json with Gemini, then cut it
out into the house icon format (black ink on transparent, 128 px tall, the
same masks the Audubon map tints per species).

Each drawing is generated with a style sheet of existing Nonhuman Neighbors
icons attached (style_ref.png), so the reef set matches the Audubon set.

Takes are never deleted: raw/<icon>/take_N.png accumulate, picks.json says
which take is live (default: newest). Hand-fixed icons go in hand/<icon>.png
and always win over generated ones.

Background removal: these are line drawings on white, so the cutout is
ink-from-luminance (alpha = darkness), not ML matting. That keeps interiors
transparent, which the page's tint step needs, and keeps thin lines crisp.
Specks are removed, the drawing is cropped with a margin, and any take whose
ink touches the frame edge is flagged as clipped.

Usage:
  python3 scripts/coral/generate_icons.py             draw missing icons, cut out all
  python3 scripts/coral/generate_icons.py --only parrotfish,moray
  python3 scripts/coral/generate_icons.py --retake parrotfish   new take, becomes live
  python3 scripts/coral/generate_icons.py --pick parrotfish=2   go back to take 2
  python3 scripts/coral/generate_icons.py --cut-only  re-run cutout/contact sheet only
  python3 scripts/coral/generate_icons.py --place svalbard   the Svalbard set
  python3 scripts/coral/generate_icons.py --place antarctica --cut-only --height 384
                     (scripts/coral/svalbard/icons.json -> public/images/svalbard-icons/)
API key: ~/.config/misq-video/gemini_api_key or GEMINI_API_KEY. Never printed.
"""
import argparse
import io
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
RAW = HERE / "raw"
HAND = HERE / "hand"
REVIEW = HERE / "review"
OUT = REPO / "public" / "images" / "coral-icons"
MANIFEST = HERE / "icons.json"
PICKS = HERE / "picks.json"
STYLE_REF = HERE / "style_ref.png"
SIZES = REPO / "public" / "data" / "coral_icon_sizes.json"
MODEL = "gemini-3.1-flash-image"
KEY_FILE = Path.home() / ".config" / "misq-video" / "gemini_api_key"
ICON_H = 128

STYLE = (
    "Draw {subject} as a single black-ink line-art icon in exactly the style of the "
    "attached reference sheet: bold, clean, even black outlines, coloring-book "
    "style, simple interior pattern lines, NO shading, NO gray, NO color, NO fill "
    "areas larger than a stripe or spot. Pure white background. One organism only, "
    "whole and centered, side or three-quarter view{view}, with generous white margin "
    "on every side so nothing touches the edge. No ground line, no water, no bubbles, "
    "no frame, no circle, no text, no shadow."
)


def api_key():
    k = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not k and KEY_FILE.exists():
        k = KEY_FILE.read_text().strip()
    if not k:
        sys.exit(f"No Gemini key: put it in {KEY_FILE} or export GEMINI_API_KEY")
    return k


def build_style_ref():
    if STYLE_REF.exists():
        return
    src = REPO / "public" / "images" / "species-icons"
    names = ["chickadee", "monarch", "turtle", "bumblebee", "milkweed", "raccoon",
             "orb-weaver", "slime-mold", "heron", "dragonfly", "mallard", "beetle",
             "bracket-fungus", "squirrel", "loon", "grasshopper"]
    rows = [names[:8], names[8:]]
    ims = [[Image.open(src / f"{n}.png").convert("RGBA") for n in r] for r in rows]
    w = max(sum(i.width for i in r) + 24 * (len(r) + 1) for r in ims)
    sheet = Image.new("RGBA", (w, len(rows) * (ICON_H + 24) + 24), "white")
    for ri, r in enumerate(ims):
        x = 24
        for im in r:
            sheet.alpha_composite(im, (x, 24 + ri * (ICON_H + 24)))
            x += im.width + 24
    sheet.convert("RGB").save(STYLE_REF)


def generate(client, types, icon, ref_bytes):
    prompt = STYLE.format(subject=icon["subject"], view=icon.get("view", ""))
    for attempt in range(4):
        try:
            resp = client.models.generate_content(
                model=MODEL,
                contents=[types.Part.from_bytes(data=ref_bytes, mime_type="image/png"), prompt],
                config=types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                    image_config=types.ImageConfig(aspect_ratio=icon.get("aspect", "1:1")),
                ),
            )
            for part in resp.candidates[0].content.parts:
                if part.inline_data and part.inline_data.data:
                    return Image.open(io.BytesIO(part.inline_data.data)).convert("RGB")
            print(f"  {icon['name']}: no image returned, retrying", file=sys.stderr)
        except Exception as e:  # rate limits, transient 5xx
            print(f"  {icon['name']}: {type(e).__name__}: {str(e)[:120]}", file=sys.stderr)
        time.sleep(4 * (attempt + 1))
    return None


def takes(name):
    d = RAW / name
    return sorted(d.glob("take_*.png"), key=lambda p: int(p.stem.split("_")[1])) if d.exists() else []


def cutout(img):
    """Line art on white -> (black-on-transparent RGBA, clipped?)."""
    g = np.asarray(img.convert("L"), dtype=np.float32)
    # paper level: Gemini's "white" is often slightly off-white or gray
    paper = np.percentile(g, 90)
    ink = np.clip((paper - 18 - g) / (paper - 18 - 40), 0, 1)  # 0 = paper, 1 = full ink
    mask = Image.fromarray((ink * 255).astype(np.uint8))
    # drop specks: anything that vanishes under a small opening
    solid = mask.point(lambda v: 255 if v > 90 else 0)
    keep = solid.filter(ImageFilter.MaxFilter(9))
    arr = np.minimum(np.asarray(mask), np.asarray(keep))
    a = Image.fromarray(arr)
    ys, xs = np.nonzero(arr > 60)
    if len(xs) == 0:
        return None, True
    h, w = arr.shape
    edge = 3
    clipped = bool(xs.min() < edge or ys.min() < edge or xs.max() >= w - edge or ys.max() >= h - edge)
    x0, x1 = np.percentile(xs, [0.05, 99.95]).astype(int)
    y0, y1 = np.percentile(ys, [0.05, 99.95]).astype(int)
    pad = int(0.03 * max(x1 - x0, y1 - y0)) + 2
    box = (max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad), min(h, y1 + pad))
    a = a.crop(box)
    black = Image.new("RGBA", a.size, (0, 0, 0, 255))
    black.putalpha(a)
    scale = ICON_H / black.height
    out = black.resize((max(1, round(black.width * scale)), ICON_H), Image.LANCZOS)
    return out, clipped


def contact_sheet(rows):
    REVIEW.mkdir(exist_ok=True)
    cols, cw, ch = 8, 220, 190
    sheet = Image.new("RGB", (cols * cw, ((len(rows) + cols - 1) // cols) * ch), "white")
    d = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/HelveticaNeue.ttc", 15)
    except OSError:
        font = ImageFont.load_default()
    for i, (name, im, note) in enumerate(rows):
        x, y = (i % cols) * cw, (i // cols) * ch
        if im is not None:
            t = im.copy()
            t.thumbnail((cw - 20, 140))
            sheet.paste(t, (x + (cw - t.width) // 2, y + 8), t)
        d.text((x + 10, y + 154), name, fill="black", font=font)
        if note:
            d.text((x + 10, y + 170), note, fill="#c2410c", font=font)
    sheet.save(REVIEW / "contact_sheet.png")
    return REVIEW / "contact_sheet.png"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--retake", default="")
    ap.add_argument("--pick", default="")
    ap.add_argument("--cut-only", action="store_true")
    ap.add_argument("--place", default="coral",
                    help="icon set: coral (this folder) or a subfolder such as svalbard")
    ap.add_argument("--height", type=int, default=128,
                    help="cut-out icon height in px (default 128; antarctica uses 384 for crisp popups)")
    a = ap.parse_args()
    global ICON_H
    ICON_H = a.height
    if a.place != "coral":
        global RAW, HAND, REVIEW, OUT, MANIFEST, PICKS, SIZES
        base = HERE / a.place
        RAW, HAND, REVIEW = base / "raw", base / "hand", base / "review"
        MANIFEST, PICKS = base / "icons.json", base / "picks.json"
        OUT = REPO / "public" / "images" / f"{a.place}-icons"
        SIZES = REPO / "public" / "data" / f"{a.place}_icon_sizes.json"

    icons = json.loads(MANIFEST.read_text())["icons"]
    picks = json.loads(PICKS.read_text()) if PICKS.exists() else {}
    if a.pick:
        for kv in a.pick.split(","):
            n, t = kv.split("=")
            picks[n] = int(t)
    only = set(filter(None, (a.only + "," + a.retake).split(",")))
    retake = set(filter(None, a.retake.split(",")))

    if not a.cut_only:
        build_style_ref()
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=api_key())
        ref = STYLE_REF.read_bytes()
        todo = [i for i in icons if (not only or i["name"] in only)
                and (i["name"] in retake or not takes(i["name"]))
                and not (HAND / f"{i['name']}.png").exists()]
        for n, icon in enumerate(todo, 1):
            print(f"[{n}/{len(todo)}] drawing {icon['name']}", file=sys.stderr)
            img = generate(client, types, icon, ref)
            if img is None:
                print(f"  {icon['name']}: FAILED, skipped", file=sys.stderr)
                continue
            d = RAW / icon["name"]
            d.mkdir(parents=True, exist_ok=True)
            k = len(takes(icon["name"])) + 1
            img.save(d / f"take_{k}.png")
            if icon["name"] in retake:
                picks[icon["name"]] = k

    PICKS.write_text(json.dumps(picks, indent=1, sort_keys=True))
    OUT.mkdir(parents=True, exist_ok=True)
    sizes, sheet_rows = {}, []
    for icon in icons:
        name = icon["name"]
        hand = HAND / f"{name}.png"
        if hand.exists():
            im = Image.open(hand).convert("RGBA")
            if im.height != ICON_H:
                im = im.resize((round(im.width * ICON_H / im.height), ICON_H), Image.LANCZOS)
            note = "hand"
        else:
            ts = takes(name)
            if not ts:
                sheet_rows.append((name, None, "MISSING"))
                continue
            k = picks.get(name, len(ts))
            im, clipped = cutout(Image.open(ts[k - 1]))
            if im is None:
                sheet_rows.append((name, None, "EMPTY"))
                continue
            note = f"take {k}/{len(ts)}" + ("  CLIPPED" if clipped else "")
        im.save(OUT / f"{name}.png", optimize=True)
        # marker size in page px: 20 px tall by default, icon may override
        h = icon.get("h", 20)
        sizes[name] = [max(8, round(h * im.width / im.height)), h]
        sheet_rows.append((name, im, note))
    SIZES.write_text(json.dumps(sizes, indent=1, sort_keys=True))
    print(f"cut {len(sizes)} icons -> {OUT.relative_to(REPO)}", file=sys.stderr)
    print(f"review: {contact_sheet(sheet_rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
