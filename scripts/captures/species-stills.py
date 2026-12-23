"""Instagram stills (4:5, 1080x1350) of the species-record maps.

    python3 scripts/captures/species-stills.py [outdir]

Run from the repo root after `npm run build`. Each shot sets a page, a
color scheme, a center, zoom levels in from the page's opening view, and
optionally a cursor point (a fraction of the frame) where the ring of
nearest creatures gathers. No controls, no legend: the picture only.
"""
import sys, os, time, threading, functools, socket, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gifify import Chrome
from http.server import ThreadingHTTPServer as HTTPServer, SimpleHTTPRequestHandler

OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "media/instagram-stills")
os.makedirs(OUT, exist_ok=True)
W, H = 540, 675

SHOTS = [
    # name, page, query, center, zoom in, cursor (x, y) or None
    ("moorea-depth-ring", "moorea", "?by=depth", (-17.478, -149.835), 2.2, (0.5, 0.5)),
    ("moorea-redlist-island", "moorea", "?by=iucn", (-17.537, -149.838), 0.0, None),
    ("moorea-year-ring", "moorea", "?by=year", (-17.487, -149.826), 2.0, (0.5, 0.52)),
    ("moorea-redlist-ring", "moorea", "?by=iucn", (-17.478, -149.86), 2.2, (0.5, 0.5)),
    ("svalbard-archipelago", "svalbard", "", (78.6, 20.0), 0.6, None),
    ("svalbard-kongsfjorden-ring", "svalbard", "", (78.93, 11.93), 3.4, (0.5, 0.5)),
    ("antarctica-continent", "antarctica", "", (-90, 0), 0.0, None),
    ("antarctica-peninsula-ring", "antarctica", "", (-64.8, -63.5), 3.0, (0.5, 0.5)),
    # art: no cursor, just the patterns the records make
    ("art-antarctica-ross-sea-tracks", "antarctica", "", (-74.0, 175.0), 1.6, None),
    ("art-antarctica-weddell-sea", "antarctica", "", (-70.0, -40.0), 1.4, None),
    ("art-antarctica-east-coast", "antarctica", "", (-66.5, 110.0), 1.8, None),
    ("art-svalbard-barents-tracks", "svalbard", "", (76.5, 28.0), 1.4, None),
    ("art-svalbard-isfjorden", "svalbard", "", (78.2, 15.4), 2.6, None),
    ("art-moorea-year-island", "moorea", "?by=year", (-17.537, -149.838), 0.0, None),
    ("art-moorea-depth-north-shore", "moorea", "?by=depth", (-17.484, -149.84), 1.4, None),
    ("art-moorea-method-island", "moorea", "?by=method", (-17.537, -149.838), 0.0, None),
]
only = set(sys.argv[2:])

os.chdir("dist")
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
httpd = HTTPServer(("127.0.0.1", port), functools.partial(SimpleHTTPRequestHandler))
threading.Thread(target=httpd.serve_forever, daemon=True).start()

HOOK = """(function(){var val;Object.defineProperty(window,'L',{configurable:true,get:function(){return val;},
  set:function(v){val=v;if(v&&v.map&&!v.__wrapped){var o=v.map;v.map=function(){var m=o.apply(v,arguments);window.__map=m;return m;};v.__wrapped=true;}}});})();"""
CLEAN = """(function(){var el=document.getElementById('map');var wrap=el.parentElement;document.body.appendChild(wrap);
  wrap.style.cssText='position:fixed!important;inset:0!important;margin:0!important;z-index:9999';
  ['position:absolute','inset:0','width:100vw','height:100vh','border-radius:0','border:0'].forEach(function(d){var kv=d.split(':');el.style.setProperty(kv[0],kv[1],'important');});
  var st=document.createElement('style');st.textContent='.leaflet-control-container,#touch-hint{display:none!important}';document.head.appendChild(st);
  Array.prototype.forEach.call(document.body.children,function(sib){if(sib!==wrap)sib.style.display='none';});
  window.__map.options.zoomSnap=0;window.__map.invalidateSize();return 1;})()"""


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
    for name, page, query, center, dz, cur in SHOTS:
        if only and name not in only: continue
        ch = Chrome(os.path.join(tempfile.gettempdir(), ".speciesstill-" + page))
        try:
            ch.send("Page.enable"); ch.send("Runtime.enable")
            ch.send("Page.addScriptToEvaluateOnNewDocument", source=HOOK)
            ch.send("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=2, mobile=False)
            ch.send("Page.navigate", url="http://127.0.0.1:%d/%s/%s" % (port, page, query))
            for _ in range(240):
                if ch.js("!!(window.__map && / in view/.test((document.getElementById('stat-line')||{}).textContent||''))"): break
                time.sleep(0.5)
            time.sleep(2)
            wait_icons(ch)
            ch.js(CLEAN); time.sleep(1.5)
            ch.js("(function(){var m=window.__map;m.setView([%f,%f], m.getZoom()+%f, {animate:false});return 1;})()" % (center[0], center[1], dz))
            time.sleep(5)   # tiles, dots, drawings
            if cur:
                x, y = W * cur[0], H * cur[1]
                ch.send("Input.dispatchMouseEvent", type="mouseMoved", x=x - 8, y=y)
                time.sleep(0.4)
                ch.send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
                time.sleep(3)
                # nudge again so any drawing that arrived late is in place
                ch.send("Input.dispatchMouseEvent", type="mouseMoved", x=x + 1, y=y)
                time.sleep(2)
            im = ch.shot().convert("RGB")
            path = os.path.join(OUT, name + ".png")
            im.save(path)
            print(path, im.size)
        finally:
            ch.close()
finally:
    httpd.shutdown()
