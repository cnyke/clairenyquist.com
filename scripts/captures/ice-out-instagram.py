"""Instagram videos of Ice Out, every label on.

    python3 scripts/captures/ice-out-instagram.py          # grid post, 1080 x 1350 (4:5)
    python3 scripts/captures/ice-out-instagram.py --story  # Stories, 1080 x 1920 (9:16)


The key sits above the radar, lake names and date rings stay on, and the
chart runs 1855 forward to 2026 and back again in 18 s, so it loops seamlessly.
Run from the repo root after `npm run build`:

Writes media/ice-out-grid.mp4 or media/ice-out-story.mp4 (media/ is not committed).
"""
import sys, os, time, threading, functools, socket, subprocess, tempfile, shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gifify import Chrome
from http.server import HTTPServer, SimpleHTTPRequestHandler
from PIL import Image, ImageDraw, ImageFont

S = tempfile.gettempdir()
FPS = 30
TOTAL = 18 * FPS   # forward and back in 18 s
START_HOLD = 9     # 0.3 s on 1855 (the loop point)
TURN_HOLD = 21     # 0.7 s on 2026 before heading back
STORY = "--story" in sys.argv
OUT_W, OUT_H = (1080, 1920) if STORY else (1080, 1350)
# Stories cover the top ~250px and bottom ~340px with their own buttons;
# keep the chart in the band between
SAFE_TOP, SAFE_BOTTOM = (250, 340) if STORY else (0, 0)
SLUG = "ice-out-story" if STORY else "ice-out-grid"
# Big title above the chart, same blue and face as the gallery card
TITLE = "ICE OUT"
_FACE = os.path.expanduser("~/Library/Fonts/SpaceGrotesk-Bold.ttf")
# One size for both lines: as big as allowed, but the wider line
# ("on MN lakes") must fit the frame width with a margin
_size = 200 if STORY else 150
while _size > 40 and ImageFont.truetype(_FACE, _size).getlength("on MN lakes") > OUT_W - 2 * 60:
    _size -= 2
TITLE_FONT = ImageFont.truetype(_FACE, _size)
TITLE_COLOR = (0x1d, 0x4e, 0xd8)
# Line under the chart: same face, size and blue as the title, so the two read
# as one phrase, "ICE OUT ... on MN lakes"
FOOTER = "on MN lakes"
FOOTER_FONT = TITLE_FONT
FOOTER_COLOR = TITLE_COLOR

os.chdir("dist")
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
httpd = HTTPServer(("127.0.0.1", port), functools.partial(SimpleHTTPRequestHandler))
threading.Thread(target=httpd.serve_forever, daemon=True).start()

ch = Chrome(os.path.join(S, ".iceig"))
frames = []
try:
    ch.send("Page.enable"); ch.send("Runtime.enable")
    ch.send("Emulation.setDeviceMetricsOverride", width=1100, height=1100,
            deviceScaleFactor=2, mobile=False)
    ch.send("Page.navigate", url="http://127.0.0.1:%d/ice-out/" % port)

    ok = False
    for _ in range(60):
        ok = ch.js("!!document.querySelector('#radar circle.dot')")
        if ok: break
        time.sleep(0.5)
    if not ok: raise RuntimeError("radar never appeared")
    time.sleep(1.0)

    ch.js("document.getElementById('radar').scrollIntoView({block:'center'})")
    time.sleep(0.5)
    # the key row (above the radar) through the bottom of the radar, radar's width
    x0, y0, x1, y1 = ch.js("""(function(){
        var svg = document.querySelectorAll('#radar svg')[1].getBoundingClientRect();
        var keyRow = document.getElementById('radar').parentElement.previousElementSibling;
        var key = keyRow.getBoundingClientRect();
        var a = keyRow.firstElementChild.getBoundingClientRect();
        var z = keyRow.lastElementChild.getBoundingClientRect();
        return [Math.min(svg.left, a.left - 10), key.top - 6,
                Math.max(svg.right, z.right + 10), svg.bottom];})()""")
    print("capture box:", (x0, y0, x1, y1))

    sety = """(function(v){
        var sl = document.getElementById('year');
        sl.value = v;
        sl.dispatchEvent(new Event('input'));
        return sl.value;})(%d)"""

    def grab():
        shot = ch.shot()
        crop = shot.crop((int(x0 * 2), int(y0 * 2), int(x1 * 2), int(y1 * 2)))
        # title on top, chart below, both inside the safe band, centered
        margin = 50
        frame = Image.new("RGB", (OUT_W, OUT_H), "white")
        d = ImageDraw.Draw(frame)
        tb = d.textbbox((0, 0), TITLE, font=TITLE_FONT)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        fb = d.textbbox((0, 0), FOOTER, font=FOOTER_FONT)
        fw, fh = fb[2] - fb[0], fb[3] - fb[1]
        gap = 36
        band = OUT_H - SAFE_TOP - SAFE_BOTTOM - 2 * margin
        scale = min((OUT_W - 2 * margin) / crop.width,
                    (band - th - fh - 2 * gap) / crop.height)
        c = crop.resize((round(crop.width * scale), round(crop.height * scale)), Image.LANCZOS)
        top = SAFE_TOP + margin + (band - (th + gap + c.height + gap + fh)) // 2
        d.text(((OUT_W - tw) // 2 - tb[0], top - tb[1]), TITLE, font=TITLE_FONT, fill=TITLE_COLOR)
        frame.paste(c, ((OUT_W - c.width) // 2, top + th + gap))
        fy = top + th + gap + c.height + gap
        d.text(((OUT_W - fw) // 2 - fb[0], fy - fb[1]), FOOTER, font=FOOTER_FONT, fill=FOOTER_COLOR)
        return frame

    # one picture per year; a year looks the same going forward or back
    shots = {}
    for yr in range(1855, 2027):
        ch.js(sety % yr)
        time.sleep(0.15 if yr == 1855 else 0.04)
        shots[yr] = grab()

    # 1855 -> 2026 -> 1855, spreading the frames left after the two holds
    # evenly over the 342 year steps
    steps = list(range(1856, 2027)) + list(range(2025, 1854, -1))
    per = (TOTAL - START_HOLD - TURN_HOLD) / len(steps)
    frames += [shots[1855]] * START_HOLD
    acc = 0.0
    for k, yr in enumerate(steps):
        acc += per
        n = int(round(acc)) - int(round(acc - per))
        frames += [shots[yr]] * n
        if yr == 2026 and k == 170:
            frames += [shots[2026]] * TURN_HOLD
finally:
    ch.close(); httpd.shutdown()

tmp = tempfile.mkdtemp(prefix="iceig-")
for i, f in enumerate(frames):
    f.save(os.path.join(tmp, "f%05d.png" % i))
os.chdir("..")
os.makedirs("media", exist_ok=True)
subprocess.run(["scripts/png2mp4", tmp, "media/%s.mp4" % SLUG,
                str(FPS), "0.07"], check=True)
shutil.rmtree(tmp, ignore_errors=True)
print("frames:", len(frames), "seconds:", round(len(frames) / FPS, 1))
