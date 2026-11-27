"""Endpoint checks shared by the simulated and the real cockpit test.

Each check talks HTTP to a running cockpit_server.py exactly like the
browser does (same routes, same payloads as scripts/cockpit/index.html and
scripts/cockpit/vendor/provider-terminal.js)."""
import json
import os
import time
from pathlib import Path

from helpers import read_json, wait_for

VENDOR = ("xterm.js", "xterm.css", "addon-fit.js", "provider-terminal.js")


def check_page_and_vendor(t, http):
    status, headers, body = http.get("/")
    t.assertEqual(status, 200)
    t.assertIn("text/html", headers.get("Content-Type", ""))
    html = body.decode("utf-8")
    t.assertIn("claudeTermHost", html)
    # every /vendor/ file the page loads must be served (provider-terminal.js was a 404)
    import re
    referenced = set(re.findall(r'/vendor/([A-Za-z0-9_.-]+)', html))
    t.assertTrue(set(VENDOR) <= referenced | set(VENDOR))
    for name in sorted(referenced | set(VENDOR)):
        st, hd, data = http.get("/vendor/" + name)
        t.assertEqual(st, 200, "/vendor/%s -> %s" % (name, st))
        t.assertGreater(len(data), 100, name)
    st, _, _ = http.get("/favicon.ico")
    t.assertEqual(st, 204)
    st, _, _ = http.get("/vendor/nicht-da.js")
    t.assertEqual(st, 404)


def check_state(t, http, workdir):
    state = http.json("GET", "/api/state")
    t.assertTrue(state["segments"], "keine Segmente im State")
    t.assertTrue(state["words"], "keine Woerter im State")
    t.assertEqual(state["paths"]["workdir"], str(workdir))
    t.assertIn("Grüße", json.dumps(state, ensure_ascii=False))
    t.assertEqual(len(state["jointTimes"]), len(state["segments"]) - 1)
    t.assertIn("health", state)
    t.assertIsNotNone(state["mediaBase"])
    peaks = http.json("GET", "/api/peaks")
    t.assertTrue(peaks["peaks"])
    t.assertEqual(peaks["sr_eff"], 50)
    if len(state["segments"]) > 1:
        st, hd, wav = http.get("/api/joint_audio?k=0")
        t.assertEqual(st, 200)
        t.assertEqual(hd.get("Content-Type"), "audio/wav")
        t.assertTrue(wav.startswith(b"RIFF"))
    st, _, _ = http.get("/api/joint_audio?k=999")
    t.assertEqual(st, 400)
    t.assertEqual(http.json("GET", "/api/render_status"), {"status": "idle"})
    ag = http.json("GET", "/api/agent_status")
    t.assertIn("sessions", ag)
    return state


def check_media(t, http, media_port):
    """Range requests like the <video> element, on the media listener port."""
    from helpers import Http
    media = Http(media_port)
    for route in ("/media/proxy.mp4", "/media/source.mp4", "/media/audio48k.wav"):
        st, hd, data = media.get(route, headers={"Range": "bytes=0-1023"})
        t.assertEqual(st, 206, route)
        t.assertEqual(len(data), 1024, route)
        t.assertTrue(hd.get("Content-Range", "").startswith("bytes 0-1023/"), route)
        st, hd, data = media.get(route, headers={"Range": "bytes=-16"})
        t.assertEqual(st, 206, route)
        t.assertEqual(len(data), 16)
    st, _, _ = media.get("/media/proxy.mp4", headers={"Range": "bytes=999999999-"})
    t.assertEqual(st, 416)
    st, _, _ = media.get("/media/broll_slot_7.mp4")
    t.assertEqual(st, 404)


def check_terminal_api(t, http):
    st = http.json("GET", "/api/term/state")
    t.assertEqual(st["provider"], "claude")
    t.assertEqual(http.json("POST", "/api/term/provider", {"provider": "claude"})["ok"], True)
    err = http.json("POST", "/api/term/provider", {"provider": "codex"}, expect=400)
    t.assertIn("Claude", err["error"])
    t.assertTrue(http.json("POST", "/api/term/resize", {"provider": "claude", "cols": 100, "rows": 30})["ok"])
    # CSRF guard: a foreign origin must not drive the terminal
    status, _, _ = http.request("POST", "/api/term/input", body={"data": ""},
                                headers={"Origin": "http://evil.example"})
    t.assertEqual(status, 403)


def check_overrides_roundtrip(t, http, workdir):
    state = http.json("GET", "/api/state")
    # Jedes Segment in zwei Clips teilen (wie W im Cockpit): so gibt es Hook,
    # Body-Clips und CTA, und der B-Roll-Auftrag hat etwas zu tun.
    clips = []
    for s in state["segments"]:
        mid = round((s["in"] + s["out"]) / 2, 3)
        for a, b in ((s["in"], mid), (mid, s["out"])):
            clips.append({"id": "c%d" % len(clips), "in": a, "out": b, "gain": 0})
    ovr = dict(state["overrides"])
    ovr["timeline_clips"] = clips
    ovr["base_mtime"] = state["overridesMtime"]
    res = http.json("POST", "/api/overrides", ovr)
    t.assertTrue(res["ok"])
    saved = read_json(Path(workdir) / "cockpit_overrides.json")
    t.assertEqual(len(saved["timeline_clips"]), len(clips))
    # stale tab: an old base_mtime must not overwrite, it goes to a sidecar
    stale = dict(ovr, base_mtime=1.0)
    status, _, data = http.post("/api/overrides", stale)
    t.assertEqual(status, 409, data[:300])
    side = json.loads(data.decode("utf-8"))["saved_to"]
    t.assertTrue(os.path.exists(side))
    os.remove(side)
    # second save creates a history backup
    state = http.json("GET", "/api/state")
    ovr["base_mtime"] = state["overridesMtime"]
    t.assertTrue(http.json("POST", "/api/overrides", ovr)["ok"])
    hist = Path(workdir) / "backups" / "hist"
    t.assertTrue(hist.is_dir() and any(hist.iterdir()))
    return clips


def check_captions_save(t, http, workdir):
    caps = [{"start": 0.2, "end": 1.0, "text": "Grüße aus Köln", "size": 62},
            {"start": 1.2, "end": 2.0, "text": "Straße 🚀"}]
    res = http.json("POST", "/api/captions", caps)
    t.assertEqual(res["n"], 2)
    t.assertEqual(read_json(Path(workdir) / "captions_sf.json")[1]["text"], "Straße 🚀")
    status, _, _ = http.post("/api/captions", {"kein": "array"})
    t.assertEqual(status, 400)


def _browser_name(name):
    """X-Dateiname wie index.html: encodeURIComponent, %20 wieder als Leerzeichen."""
    from urllib.parse import quote
    return quote(name, safe="-_.!~*'()").replace("%20", " ")


def _browser_url(url):
    from urllib.parse import quote
    return quote(url, safe="/")


def check_uploads(t, http, workdir, png_bytes):
    # Bildschirmfoto-Namen haben auf Mac und Windows Leerzeichen, oft Umlaute
    name = "Bildschirmfoto Grüße 16.30.12.png"
    st, _, data = http.request("POST", "/api/medien_upload", body=png_bytes,
                               headers={"X-Dateiname": _browser_name(name),
                                        "Content-Type": "application/octet-stream"})
    t.assertEqual(st, 200, data[:300])
    res = json.loads(data)
    t.assertEqual(os.path.basename(res["file"]), name)
    t.assertTrue(os.path.exists(res["file"]))
    st, hd, img = http.get(_browser_url(res["url"]))
    t.assertEqual(st, 200, res["url"])
    t.assertEqual(img, png_bytes)
    st, _, data = http.request("POST", "/api/medien_upload", body=png_bytes,
                               headers={"X-Dateiname": _browser_name("Hook Bild.png"),
                                        "X-Ziel": "firstframe"})
    t.assertEqual(st, 200, data[:300])
    ff = json.loads(data)
    t.assertTrue(ff["kandidaten"])
    res = http.json("POST", "/api/first_frame", {"name": "Hook Bild.png"})
    t.assertTrue(res["ok"])
    lay = read_json(Path(workdir) / "sf_layout.json")
    t.assertTrue(lay["hook"]["hf"]["file"].endswith("Hook Bild.png"))
    st, _, _ = http.get(_browser_url(ff["kandidaten"][0]["url"]))
    t.assertEqual(st, 200)
    st, _, _ = http.request("POST", "/api/medien_upload", body=b"x",
                            headers={"X-Dateiname": "boese.exe"})
    t.assertEqual(st, 400)
    return res


def check_broll_request(t, http, workdir, expect_terminal):
    res = http.json("POST", "/api/broll_request",
                    {"provider": "claude", "start": 0.5, "end": 2.5, "prompt": "Grafik zu Köln"})
    t.assertTrue(res["ok"])
    t.assertEqual(res["terminal"], expect_terminal)
    req = read_json(res["request"])
    t.assertEqual(req["typ"], "broll_auftrag")
    t.assertEqual(req["wunsch_von_sebastian"], "Grafik zu Köln")
    st, _, _ = http.post("/api/broll_request", {"start": 2, "end": 1})
    t.assertEqual(st, 400)


def wait_render(t, http, timeout=600):
    def done():
        s = http.json("GET", "/api/render_status")
        return s if s["status"] in ("done", "failed") else None
    res = wait_for(done, timeout, step=1.0, what="render")
    t.assertEqual(res["status"], "done", res.get("log"))
    return res


def check_no_tracebacks(t, log_text):
    t.assertNotIn("Traceback", log_text, log_text[-3000:])
    # ungelesene POST-Bodies landeten frueher als "naechste Anfrage" im Server
    t.assertNotIn("Bad request syntax", log_text)
    t.assertNotIn("Bad HTTP/0.9 request type", log_text)
    t.assertNotIn("UnicodeEncodeError", log_text)
    t.assertNotIn("UnicodeDecodeError", log_text)


def sleep(s):
    time.sleep(s)
