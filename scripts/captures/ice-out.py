"""Scripted Ice Out video: the lake radar playing from 1855 to 2026.

The clip opens on the finished 2026 picture (also the card poster), then
replays every spring from 1855 and lands back on 2026, so the loop is
seamless. Run from the repo root after `npm run build`:

    python3 scripts/captures/ice-out.py
    python3 scripts/gifify.py public/videos/ice-out.mp4 \
        --slug ice-out --width 600 --no-bounce --vivid 1.0 --force
"""
import sys, os, time, threading, functools, socket, subprocess, tempfile, shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gifify import Chrome
from http.server import HTTPServer, SimpleHTTPRequestHandler
from PIL import Image

S = tempfile.gettempdir()
FPS = 30
HOLD = 2         # frames per year
START_HOLD = 30  # the full 2026 picture before the replay begins
END_HOLD = 45    # linger on 2026 before the loop restarts
OUT = 600        # card is 600 x 600; frames are written at 2x

os.chdir("dist")
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
httpd = HTTPServer(("127.0.0.1", port), functools.partial(SimpleHTTPRequestHandler))
threading.Thread(target=httpd.serve_forever, daemon=True).start()

ch = Chrome(os.path.join(S, ".icecap"))
frames = []
try:
    ch.send("Page.enable"); ch.send("Runtime.enable")
    ch.send("Emulation.setDeviceMetricsOverride", width=1100, height=1000,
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
    # the radar's own square (the front svg), not the side panel
    x, y, w, h = ch.js("""(function(){
        var r = document.querySelectorAll('#radar svg')[1].getBoundingClientRect();
        return [r.x, r.y, r.width, r.height];})()""")
    print("radar box:", (x, y, w, h))

    sety = """(function(v){
        var sl = document.getElementById('year');
        sl.value = v;
        sl.dispatchEvent(new Event('input'));
        return sl.value;})(%d)"""

    def grab():
        shot = ch.shot()
        crop = shot.crop((int(x * 2), int(y * 2), int((x + w) * 2), int((y + h) * 2)))
        return crop.resize((2 * OUT, 2 * OUT), Image.LANCZOS)

    ch.js(sety % 2026); time.sleep(0.15)
    frames += [grab()] * START_HOLD
    for yr in range(1855, 2027):
        ch.js(sety % yr)
        time.sleep(0.04)
        frames += [grab()] * (END_HOLD if yr == 2026 else HOLD)
finally:
    ch.close(); httpd.shutdown()

tmp = tempfile.mkdtemp(prefix="ice-")
for i, f in enumerate(frames):
    f.save(os.path.join(tmp, "f%05d.png" % i))
os.chdir("..")
subprocess.run(["scripts/png2mp4", tmp, "public/videos/ice-out.mp4",
                str(FPS), "0.07"], check=True)
shutil.rmtree(tmp, ignore_errors=True)
# Card poster: the first frame (the finished 2026 picture), at retina card width
frames[0].save("public/images/gifs/ice-out-poster.webp", quality=85)
print("frames:", len(frames))
