"""Homepage cards and Instagram Reels for the species-record maps.

    python3 scripts/captures/species-maps.py moorea            # card -> public/videos/moorea.mp4
    python3 scripts/captures/species-maps.py svalbard --reel   # Reel -> media/svalbard-reel.mp4
    python3 scripts/captures/species-maps.py antarctica --check
    python3 scripts/captures/species-maps.py svalbard --still  # still card -> public/images/gifs/svalbard-still.webp

Pages: moorea, svalbard, antarctica. Run from the repo root after
`npm run build`. The card zooms in while a cursor glides across the dots
and the nearest creatures gather around it. The Reel (540x960 css @2x =
1080x1920) zooms in from the opening view, glides the cursor, pins the
ring with a click, opens one creature's card, then shows the legend
filter (and, on Mo'orea, recolors the dots by year and Red List).
--check only saves screenshots of the opening and target views.
"""
import sys, os, time, threading, functools, socket, subprocess, tempfile, shutil, math, argparse
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gifify import Chrome
from http.server import ThreadingHTTPServer as HTTPServer, SimpleHTTPRequestHandler

ap = argparse.ArgumentParser()
ap.add_argument("page", choices=["moorea", "svalbard", "antarctica"])
ap.add_argument("--reel", action="store_true")
ap.add_argument("--check", action="store_true")
ap.add_argument("--still", action="store_true")
args = ap.parse_args()
PAGE = args.page

# Per page: where to zoom (lat, lon, zoom levels to travel), the cursor's
# glide (fractions of the frame), and the group the Reel filters to.
CONF = {
    "moorea": dict(target=(-17.478, -149.835), zoom_card=2.0, zoom_reel=2.4, glide_y=0.50, group=None),
    "svalbard": dict(target=(79.35, 11.7), reel_target=(78.93, 11.93), zoom_card=2.7, zoom_reel=3.4, glide_y=0.50, group=1),
    "antarctica": dict(target=(-64.8, -63.5), zoom_card=3.6, zoom_reel=3, glide_y=0.50, group=1),
}[PAGE]
READY = "/ in view/.test((document.getElementById('stat-line')||{}).textContent||'')"
FPS = 30
if args.reel:
    W, H, OUT = 540, 960, "media/%s-reel.mp4" % PAGE
else:
    W, H, OUT = 538, 720, "public/videos/%s.mp4" % PAGE

S = tempfile.gettempdir()
os.chdir("dist")
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
httpd = HTTPServer(("127.0.0.1", port), functools.partial(SimpleHTTPRequestHandler))
threading.Thread(target=httpd.serve_forever, daemon=True).start()

ch = Chrome(os.path.join(S, ".speciescap-" + PAGE))
frames = []

def snap():
    frames.append(ch.shot())

def mouse(kind, x, y, **kw):
    ch.send("Input.dispatchMouseEvent", type=kind, x=x, y=y, **kw)
    ch.js("window.__cur&&(window.__cur.style.transform='translate(%fpx,%fpx)')" % (x, y))

def click(x, y, hold_frames=0):
    mouse("mouseMoved", x, y)
    ch.js("window.__cur&&window.__cur.classList.add('down')")
    mouse("mousePressed", x, y, button="left", clickCount=1)
    mouse("mouseReleased", x, y, button="left", clickCount=1)
    time.sleep(0.05); snap(); snap(); snap()
    ch.js("window.__cur&&window.__cur.classList.remove('down')")

def hold(sec):
    for _ in range(int(sec * FPS)):
        time.sleep(1 / FPS); snap()

def ease(t):
    return t * t * (3 - 2 * t)

def glide(x0, y0, x1, y1, sec, wave=0):
    n = int(sec * FPS)
    for i in range(n):
        e = ease(i / (n - 1))
        x = x0 + (x1 - x0) * e
        y = y0 + (y1 - y0) * e + wave * math.sin(e * math.pi * 2)
        mouse("mouseMoved", x, y)
        time.sleep(0.06); snap()


def wait_icons(ch):
    # every drawing loaded before recording (they load in the background)
    last, still = -1, 0
    for _ in range(120):
        n = ch.js("performance.getEntriesByType('resource').filter(function(e){return /-icons\\//.test(e.name)}).length")
        still = still + 1 if n == last else 0
        last = n
        if still >= 4: break
        time.sleep(0.5)
    time.sleep(1)

try:
    ch.send("Page.enable"); ch.send("Runtime.enable")
    ch.send("Page.addScriptToEvaluateOnNewDocument", source="""
        (function(){
            var val;
            Object.defineProperty(window, 'L', {
                configurable: true,
                get: function(){ return val; },
                set: function(v){
                    val = v;
                    if (v && v.map && !v.__wrapped) {
                        var orig = v.map;
                        v.map = function(){ var m = orig.apply(v, arguments); window.__map = m; return m; };
                        v.__wrapped = true;
                    }
                }
            });
        })();
    """)
    ch.send("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=2, mobile=False)
    # the Mo'orea card shows the Red List colors
    query = "?by=iucn" if (PAGE == "moorea" and not args.reel) else ""
    ch.send("Page.navigate", url="http://127.0.0.1:%d/%s/%s" % (port, PAGE, query))
    ok = False
    for _ in range(240):
        ok = ch.js("!!(window.__map && (%s))" % READY)
        if ok: break
        time.sleep(0.5)
    if not ok: raise RuntimeError("map never appeared")
    time.sleep(2)
    wait_icons(ch)

    # Map fills the frame. Cards: no controls at all. Reels: keep the
    # legend (a feature worth showing), lose zoom buttons and attribution
    # (the Reel caption credits GBIF and the basemaps).
    ch.js("""(function(reel){
        var el = document.getElementById('map');
        var wrap = el.parentElement;
        document.body.appendChild(wrap);
        wrap.style.cssText = 'position:fixed!important;inset:0!important;margin:0!important;z-index:9999';
        ['position:absolute','inset:0','width:100vw','height:100vh','border-radius:0','border:0']
            .forEach(function(d){ var kv = d.split(':'); el.style.setProperty(kv[0], kv[1], 'important'); });
        var st = document.createElement('style');
        st.textContent = reel
          ? '.leaflet-control-zoom,.leaflet-control-attribution,#touch-hint{display:none!important}'
            + '#__cur{position:fixed;left:0;top:0;z-index:100000;pointer-events:none;width:22px;height:22px;margin:-3px 0 0 -4px}'
            + '#__cur.down path{fill:#111}'
          : '.leaflet-control-container{display:none!important}';
        document.head.appendChild(st);
        Array.prototype.forEach.call(document.body.children, function(sib){ if (sib !== wrap) sib.style.display = 'none'; });
        if (reel) {
            var c = document.createElement('div'); c.id = '__cur';
            c.innerHTML = '<svg viewBox="0 0 22 22" width="22" height="22"><path d="M3 2 L3 18 L7.5 14 L10.5 20.5 L13 19.4 L10.1 13 L16 13 Z" fill="#fff" stroke="#111" stroke-width="1.4" stroke-linejoin="round"/></svg>';
            document.body.appendChild(c); window.__cur = c;
            c.style.transform = 'translate(-50px,-50px)';
        }
        window.__map.options.zoomSnap = 0;
        window.__map.invalidateSize();
        return 1;})(%s)""" % ("true" if args.reel else "false"))
    time.sleep(1.5)
    if PAGE == "antarctica" and not args.reel:
        # all the way out: the whole continent and ocean ring in frame
        ch.js("window.__map.setView([-90,0], window.__map.getZoom()-0.6, {animate:false}); 1"); time.sleep(2)
    target = CONF.get("reel_target", CONF["target"]) if args.reel else CONF["target"]
    ch.js("""(function(){var m=window.__map; window.__z0=m.getZoom(); window.__c0=m.getCenter();
        window.__t=L.latLng(%f,%f); return 1;})()""" % target)
    ZOOM = CONF["zoom_reel"] if args.reel else CONF["zoom_card"]
    setf = """(function(t){var m=window.__map, e=t*t*(3-2*t);
        m.setView([window.__c0.lat+(window.__t.lat-window.__c0.lat)*e, window.__c0.lng+(window.__t.lng-window.__c0.lng)*e],
                  window.__z0+%f*e, {animate:false}); return 1;})(%%f)""" % ZOOM

    if args.still:
        # a still card: zoomed in, the web of creatures in the middle
        if PAGE == "moorea":
            time.sleep(2)   # the whole island as it opens, Red List colors, no ring
        else:
            ch.js(setf % 1.0); time.sleep(4)
            mouse("mouseMoved", W * 0.5 - 6, H * 0.5); time.sleep(0.4)
            mouse("mouseMoved", W * 0.5, H * 0.5); time.sleep(1.5)
        im = ch.shot().convert("RGB")
        out = "../public/images/gifs/%s-still.webp" % PAGE
        im.save(out, "WEBP", quality=82, method=6)
        print(out, im.size)
        raise SystemExit

    if args.check:
        ch.shot().save(os.path.join(S, PAGE + "_check0.png"))
        ch.js(setf % 1.0); time.sleep(3)
        mouse("mouseMoved", W * 0.5, H * CONF["glide_y"]); time.sleep(1)
        ch.shot().save(os.path.join(S, PAGE + "_check1.png"))
        print(os.path.join(S, PAGE + "_check0.png"), os.path.join(S, PAGE + "_check1.png"))
        raise SystemExit

    if PAGE == "svalbard" and not args.reel:
        # the card shows mammals only, so the polar bears come through
        ch.js("document.querySelectorAll('.method-legend .legend-row')[0].click(); 1")
        time.sleep(1.5)
    # Warm pass: every tile cached before the real capture
    for i in range(0, 60, 3):
        ch.js(setf % (i / 59)); time.sleep(0.15)
    time.sleep(1.5)
    ch.js(setf % 0.0); time.sleep(2)
    if not args.reel and PAGE == "moorea": time.sleep(1)

    def zoom_in(sec):
        n = int(sec * FPS)
        for i in range(n):
            ch.js(setf % (i / (n - 1))); time.sleep(0.05); snap()
        time.sleep(1.2)  # dots redraw on moveend

    y = H * CONF["glide_y"]
    if not args.reel and PAGE == "moorea":
        # whole island in frame (no cursor drawn): an unseen pointer rounds the reef, clicks to
        # hold the creatures, opens one creature's card, then rounds on
        c = ch.js("(function(){var m=window.__map;var c=m.latLngToContainerPoint([-17.535,-149.838]);"
                  "var n=m.latLngToContainerPoint([-17.474,-149.838]);var e=m.latLngToContainerPoint([-17.535,-149.762]);"
                  "return [c.x,c.y,c.y-n.y,e.x-c.x];})()")
        def ring(a0, a1, sec):
            n = int(sec * FPS)
            for i in range(n):
                a = a0 + (a1 - a0) * i / n
                mouse("mouseMoved", c[0] + c[3] * math.cos(a), c[1] + c[2] * math.sin(a))
                time.sleep(0.06); snap()
        top = -math.pi / 2
        ring(top - 1.1, top, 3.2)     # into the north shore
        px, py = c[0], c[1] - c[2]
        click(px, py); hold(1.1)
        r = ch.js("""(function(){var a=[...document.querySelectorAll('#critter-ring .critter')];
            if(!a.length) return null; var b=a[0].getBoundingClientRect(); return [b.x+b.width/2,b.y+b.height/2];})()""")
        if r:
            glide(px, py, r[0], r[1], 1.5)
            click(r[0], r[1]); time.sleep(2.5); hold(3.6)
            ch.js("(document.getElementById('species-popup-close')||{click(){}}).click()")
            click(px, py)  # unpin
            glide(r[0], r[1], px, py, 1.2)
        ring(top, top + 2 * math.pi - 1.1, 8.8)   # on round, back to the start
    elif not args.reel and PAGE == "antarctica":
        hold(1.6); zoom_in(4.0); hold(0.8)   # dots only, no cursor; the bounce
        # brings it back out to pause on the whole thing again
    elif not args.reel:
        zoom_in(2.4)
        hold(0.2)
        glide(W * 0.2, y, W * 0.8, y, 3.2, wave=30)
    else:
        hold(1.0)
        zoom_in(3.5)
        hold(0.4)
        # the cursor wanders in and the nearest creatures gather
        glide(W * 0.85, H * 0.30, W * 0.30, y, 3.0, wave=25)
        glide(W * 0.30, y, W * 0.55, y - 20, 2.0)
        hold(0.8)
        # click: the ring holds still
        cx, cy = W * 0.55, y - 20
        click(cx, cy); hold(0.6)
        # click one creature: its card (photo when there is one)
        r = ch.js("""(function(){var a=[...document.querySelectorAll('#critter-ring .critter')];
            if(!a.length) return null; var b=a[0].getBoundingClientRect(); return [b.x+b.width/2,b.y+b.height/2];})()""")
        if r:
            glide(cx, cy, r[0], r[1], 0.9)
            click(r[0], r[1]); time.sleep(2.5); hold(2.6)
            ch.js("(document.getElementById('species-popup-close')||{click(){}}).click()")
            hold(0.3)
        if PAGE == "moorea":
            # recolor: year, then Red List
            for k in ("year", "iucn"):
                ch.js("document.querySelector('#var-picker [data-var=\"%s\"]').click()" % k)
                time.sleep(0.8); hold(1.0)
                mouse("mouseMoved", cx + 40, cy + 30); time.sleep(0.5)
                glide(cx + 40, cy + 30, cx - 30, cy - 10, 1.4); hold(0.6)
        else:
            # legend: show only one group, then everything again
            q = "document.querySelectorAll('.method-legend .legend-row')[%d]" % CONF["group"]
            b = ch.js("(function(){var b=%s.getBoundingClientRect();return [b.x+30,b.y+b.height/2];})()" % q)
            glide(cx, cy, b[0], b[1], 1.2)
            click(b[0], b[1]); time.sleep(1.2); hold(1.2)
            glide(b[0], b[1], cx, cy, 1.2); hold(1.2)
            a = ch.js("(function(){var e=document.querySelector('.method-legend .legend-all');var b=e.getBoundingClientRect();return [b.x+b.width/2,b.y+b.height/2];})()")
            glide(cx, cy, a[0], a[1], 1.0)
            click(a[0], a[1]); time.sleep(1.2); hold(0.8)
        # back out to the opening view, so the Reel loops
        n = int(2.5 * FPS)
        mouse("mouseMoved", -50, -50)
        for i in range(n):
            ch.js(setf % (1 - i / (n - 1))); time.sleep(0.05); snap()
        time.sleep(1.2); hold(0.8)
finally:
    ch.close(); httpd.shutdown()

if not args.reel and PAGE != "moorea":  # the circle already loops
    frames = frames + frames[-2:0:-1]  # bounce
tmp = tempfile.mkdtemp(prefix="speciescap-")
for i, f in enumerate(frames):
    f.save(os.path.join(tmp, "f%05d.png" % i))
os.chdir("..")
subprocess.run(["scripts/png2mp4", tmp, OUT, str(FPS), "0.07"], check=True)
shutil.rmtree(tmp, ignore_errors=True)
if not args.reel:
    # retina first-frame poster for the card
    frames[0].convert("RGB").save("public/images/gifs/%s-poster.webp" % PAGE, "WEBP", quality=85)
print(OUT, "frames:", len(frames))
