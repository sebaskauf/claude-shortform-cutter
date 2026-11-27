"""Echter Durchlauf ohne Transkription: ffmpeg, alle Schnitt- und Render-
Skripte, das Cockpit als eigener Prozess und jeder HTTP-Endpunkt.

Kostet nichts: kein AssemblyAI, kein Whisper, kein Claude. Das Testvideo
entsteht per ffmpeg (lavfi), die Woerter sind synthetisch, `claude` ist
tests/fake_claude.py (unter Windows als claude.cmd wie bei einer
npm-Installation).

Auf Windows wird das Cockpit wie von der Kommandozentrale gestartet: ohne
Konsole (DETACHED_PROCESS). Der Projektordner heisst "Prüfung Ä ß", die
Quelldatei "Quelle Grüße.mov".

Braucht ffmpeg/ffprobe im PATH. Ohne ffmpeg wird uebersprungen, ausser
CUTTER_E2E_REQUIRED=1 (CI), dann schlaegt der Test fehl.
"""
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import (DURATION, IS_WINDOWS, PROJECT, TESTS, copy_repo,  # noqa: E402
                     fake_claude_bin, ffmpeg, ffprobe_json, free_port_pair, make_broll_clip,
                     make_png, make_source_video, read_json, read_log, sse_collect, start_cockpit,
                     stop, wait_for, words_doc, write_json)
import cockpit_checks as cc  # noqa: E402

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
REQUIRED = os.environ.get("CUTTER_E2E_REQUIRED") == "1"


def video_stream(info):
    return next(s for s in info["streams"] if s["codec_type"] == "video")


@unittest.skipUnless(HAVE_FFMPEG or REQUIRED, "ffmpeg fehlt (CUTTER_E2E_REQUIRED=1 erzwingt den Test)")
class PipelineAndCockpit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not HAVE_FFMPEG:
            raise AssertionError("ffmpeg/ffprobe nicht im PATH")
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(cls.tmp.name)
        cls.base = base
        cls.repo = copy_repo(base / "repo")
        cls.scripts = cls.repo / "scripts"
        cls.wd = cls.repo / "work" / PROJECT
        cls.wd.mkdir(parents=True)
        (base / "Videos").mkdir()
        cls.src = base / "Videos" / "Quelle Grüße.mov"
        cls.bindir = fake_claude_bin(base / "bin")
        env = dict(os.environ)
        env["PATH"] = str(cls.bindir) + os.pathsep + env.get("PATH", "")
        env["CUTTER_NO_REVEAL"] = "1"
        env.pop("TMUX", None)
        env.pop("PYTHONUTF8", None)          # das Cockpit muss das selbst richten
        env.pop("PYTHONIOENCODING", None)
        if not IS_WINDOWS:
            (base / "tmux").mkdir()
            env["TMUX_TMPDIR"] = str(base / "tmux")   # eigener tmux-Server, nie der des Nutzers
        cls.env = env
        cls.proc = None
        cls.port = free_port_pair()

    @classmethod
    def tearDownClass(cls):
        if cls.proc is not None:
            stop(cls.proc)
        if not IS_WINDOWS and shutil.which("tmux"):
            subprocess.run(["tmux", "kill-server"], env=cls.env, capture_output=True)
        for name in ("cockpit.log",):
            p = cls.base / name
            if p.exists():
                print("\n--- %s (Ende) ---\n%s" % (name, read_log(p)[-1500:]))
        cls.tmp.cleanup()

    # ------------------------------------------------------------------ helpers
    def py(self, script, *args, timeout=900, ok=(0,)):
        r = subprocess.run([sys.executable, str(self.scripts / script)] + [str(a) for a in args],
                           capture_output=True, env=self.env, timeout=timeout)
        out = r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")
        self.assertIn(r.returncode, ok, "%s rc=%s\n%s" % (script, r.returncode, out[-3000:]))
        for bad in ("Traceback", "UnicodeEncodeError", "UnicodeDecodeError"):
            self.assertNotIn(bad, out, "%s:\n%s" % (script, out[-3000:]))
        return out

    # ------------------------------------------------------------ pipeline
    def test_01_source_and_audio(self):
        make_source_video(self.src)
        for sr, name in ((16000, "audio16k.wav"), (48000, "audio48k.wav")):
            ffmpeg("-i", self.src, "-vn", "-ac", "1", "-ar", sr, "-c:a", "pcm_s16le", self.wd / name)
        info = ffprobe_json(self.src)
        self.assertAlmostEqual(float(info["format"]["duration"]), DURATION, delta=0.2)
        self.assertEqual(video_stream(info)["height"], 1920)

    def test_02_decisions_and_solver(self):
        write_json(self.wd / "words_aai.json", words_doc())
        write_json(self.wd / "global_cuts.json", {"sections": [
            {"from_id": "w3", "to_id": "w4", "confidence": 0.95, "reason": "Füllwörter äh ähm"}]})
        write_json(self.wd / "win_results.json", [])
        self.py("merge_decisions.py", self.wd / "words_aai.json", self.wd / "global_cuts.json",
                self.wd / "win_results.json", self.wd)
        dec = read_json(self.wd / "decisions.json")
        self.assertEqual(dec["cut_word_ids"], ["w3", "w4"])
        self.py("solver_v5.py", self.wd / "audio48k.wav", self.wd / "words_aai.json",
                self.wd / "decisions.json", self.wd)
        segs = read_json(self.wd / "segments_v5.json")["segments"]
        self.assertGreaterEqual(len(segs), 2)
        self.assertTrue(all(s["out"] > s["in"] for s in segs))

    def test_03_pause_map(self):
        self.py("pause_map.py", self.wd, "--src", self.src)
        pm = read_json(self.wd / "pause_map.json")
        self.assertTrue(pm)

    def test_04_cut_proxy(self):
        self.py("cut_v5.py", self.src, self.wd / "segments_v5.json", self.wd / "proxy.mp4", "proxy")
        info = ffprobe_json(self.wd / "proxy.mp4")
        kinds = {s["codec_type"] for s in info["streams"]}
        self.assertEqual(kinds, {"video", "audio"})
        keep = sum(s["out"] - s["in"] for s in read_json(self.wd / "segments_v5.json")["segments"])
        self.assertAlmostEqual(float(info["format"]["duration"]), keep, delta=0.25)

    def test_05_review_list(self):
        write_json(self.wd / "qa_stage_a.json", [
            {"pass": True, "fails": [], "out": 3.0, "heard_pre": "", "heard_post": ""},
            {"pass": False, "fails": ["joint_not_silent(0.3)"], "out": 3.0,
             "heard_pre": "Grüße aus Köln", "heard_post": "heute zeigen"},
            {"pass": False, "fails": ["text_mismatch(Straße)"], "out": 9.0,
             "heard_pre": "Straße", "heard_post": "Übung"}])
        write_json(self.wd / "gegenleser.json", {"issues": []})
        self.py("generate_review.py", self.wd, self.wd / "segments_v5.json", self.wd / "qa_stage_a.json",
                self.wd / "gegenleser.json", self.wd / "REVIEW-LISTE.md")
        text = (self.wd / "REVIEW-LISTE.md").read_text(encoding="utf-8")
        self.assertIn("Straße", text)

    def test_06_cockpit_setup(self):
        out = self.py("cockpit_setup.py", self.wd, "--src", self.src, ok=(0, 2))
        ck = read_json(self.wd / "cockpit.json")
        self.assertEqual(ck["src_video"], str(self.src))
        self.assertTrue((self.wd / "broll_sync.json").exists())
        self.assertTrue((self.wd / ".protect_main.mov").exists(), out)
        self.assertEqual(os.stat(self.src).st_nlink, 2, "Quellschutz per Hardlink")

    def test_07_playback_proxy(self):
        self.py("build_playback_proxy.py", self.wd)
        info = ffprobe_json(self.wd / "edit_intra_main.mp4")
        self.assertEqual(video_stream(info)["width"], 1080)

    def test_08_audio_sync_and_background_proxy(self):
        """Externes Mikrofon: Versatz messen, Master bauen, Proxy im Hintergrund
        (abgekoppelter Prozess), proxy_fertig.py wartet und benennt um."""
        import numpy as np
        import soundfile as sf
        wd2 = self.repo / "work" / "Mikrofon Test"
        wd2.mkdir(parents=True)
        sr, dur, shift = 48000, 30.0, 0.3
        rng = np.random.default_rng(7)
        t = np.arange(int((dur + 1) * sr)) / sr
        gate = np.zeros_like(t)
        pos = 0.0
        while pos < dur + 1:
            on, off = rng.uniform(0.15, 0.6), rng.uniform(0.1, 0.5)
            gate[(t >= pos) & (t < pos + on)] = 1.0
            pos += on + off
        mic = (0.4 * np.sin(2 * np.pi * 180 * t) * gate).astype("float32")
        sf.write(str(self.base / "mic.wav"), mic, sr)
        cam = mic[int(shift * sr):int(shift * sr) + int(dur * sr)] * 0.5   # Kamera startet 0,3 s spaeter
        sf.write(str(self.base / "cam.wav"), cam.astype("float32"), sr)
        video = self.base / "Videos" / "kamera klein.mov"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=size=360x640:rate=30:duration=%s" % dur,
               "-i", self.base / "cam.wav", "-c:v", "libx264", "-preset", "ultrafast",
               "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", video)
        self.py("audio_sync.py", video, self.base / "mic.wav", wd2)
        doc = read_json(wd2 / "audio_sync.json")
        self.assertAlmostEqual(abs(doc["versatz_s"]), shift, delta=0.02, msg=doc)
        self.assertTrue((wd2 / "master_mic.mov").exists())
        self.assertTrue((wd2 / "audio48k.wav").exists())
        # Der Hintergrund-Encode (abgekoppelter Prozess) legt seine .part-Datei an
        wait_for(lambda: (wd2 / "edit_intra_main.mp4.part").exists()
                 or (wd2 / "edit_intra_main.mp4").exists(), 60, what="Hintergrund-Proxy")
        self.py("proxy_fertig.py", wd2, "--warte-max-sekunden", "240", timeout=300)
        self.assertTrue((wd2 / "edit_intra_main.mp4").exists(), read_log(wd2 / "proxy_bau.log"))

    def test_09_sync_pass_without_overlay_needs_no_opencv(self):
        """cockpit_setup.py legt immer eine broll_sync.json an. Ohne Quellen und
        Slots kopiert der Pass nur (shutil statt cp) und braucht kein opencv."""
        cfg = self.base / "leer" / "broll_sync.json"
        write_json(cfg, {"sources": [], "pip": {}})
        segs = self.base / "leer" / "segments_effective.json"
        write_json(segs, {"segments": read_json(self.wd / "segments_v5.json")["segments"]})
        out = self.base / "leer" / "sync out.mp4"
        block = ("import sys, runpy, importlib.abc\n"
                 "class B(importlib.abc.MetaPathFinder):\n"
                 "    def find_spec(self, n, p, t=None):\n"
                 "        if n.split('.')[0] == 'cv2': raise ImportError('cv2 blockiert')\n"
                 "sys.meta_path.insert(0, B())\n"
                 "sys.argv = sys.argv[1:]\n"
                 "runpy.run_path(sys.argv[0], run_name='__main__')\n")
        r = subprocess.run([sys.executable, "-c", block, str(self.scripts / "broll_sync_pass.py"),
                            str(self.wd / "proxy.mp4"), str(segs), str(cfg), str(out)],
                           capture_output=True, env=self.env, timeout=300)
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        self.assertEqual(r.returncode, 0, text[-2000:])
        self.assertIn("uebersprungen", text)
        self.assertEqual(out.stat().st_size, (self.wd / "proxy.mp4").stat().st_size)

    # ------------------------------------------------------------ cockpit
    def test_10_cockpit_starts(self):
        # Ports erst jetzt waehlen: in den Minuten davor kann eine ausgehende
        # Verbindung den Nachbarport aus dem dynamischen Bereich belegen.
        type(self).port = free_port_pair()
        argv = [sys.executable, str(self.scripts / "cockpit_server.py"), str(self.wd),
                str(self.wd / "segments_v5.json"), str(self.wd / "qa_stage_a.json"),
                str(self.port), str(self.src)]
        type(self).proc, type(self).http = start_cockpit(argv, self.env, self.base / "cockpit.log", self.port)
        log = read_log(self.base / "cockpit.log")
        self.assertIn("Werkzeuge ok", log)
        self.assertIn("Playback-Proxy aktiv", log)
        # Media-Listener: eigener Port (port+2), sonst faellt der Server bewusst
        # auf den Hauptport zurueck. Die Tests folgen dem, was der Browser bekommt.
        base = self.http.json("GET", "/api/state")["mediaBase"]
        type(self).media_port = int(base.rsplit(":", 1)[1]) if base else self.port

    def test_11_page_vendor_state_media(self):
        cc.check_page_and_vendor(self, self.http)
        state = cc.check_state(self, self.http, self.wd)
        self.assertTrue(state["playbackProxy"])
        self.assertTrue(state["health"]["srcVideo"])
        self.assertTrue(state["health"]["tools"]["ffmpeg"])
        self.assertTrue(state["health"]["tools"]["claude"])
        cc.check_media(self, self.http, self.media_port)

    def test_12_claude_pane(self):
        """Echtes Terminal: unter Windows ConPTY (pywinpty) + claude.cmd, sonst PTY/tmux."""
        text = sse_collect(self.port, "/api/term/stream?provider=claude", 40,
                           until=lambda b: b"FAKE-CLAUDE-READY" in b and b"CUTTER_WORKDIR=" in b)
        self.assertIn("FAKE-CLAUDE-READY", text, text[-2000:])
        self.assertIn("shortform-cutter", text)
        state = self.http.json("GET", "/api/term/state")
        self.assertTrue(state["providers"]["claude"]["alive"], state)
        cc.check_terminal_api(self, self.http)
        payload = base64.b64encode("hallo welt\r".encode("utf-8")).decode("ascii")
        self.assertTrue(self.http.json("POST", "/api/term/input", {"provider": "claude", "data": payload})["ok"])
        text = sse_collect(self.port, "/api/term/stream?provider=claude", 30,
                           until=lambda b: b"ECHO:hallo welt" in b)
        self.assertIn("ECHO:hallo welt", text, text[-2000:])

    def test_13_edit_and_save(self):
        cc.check_overrides_roundtrip(self, self.http, self.wd)

    def test_14_broll_request_reaches_terminal(self):
        cc.check_broll_request(self, self.http, self.wd, expect_terminal=True)
        text = sse_collect(self.port, "/api/term/stream?provider=claude", 30,
                           until=lambda b: b"B-ROLL-AUFTRAG" in b and b"ECHO:" in b)
        self.assertIn("B-ROLL-AUFTRAG", text)

    def test_15_broll_order_and_headless_claude(self):
        res = self.http.json("POST", "/api/broll_auftrag", {})
        self.assertTrue(res["ok"], res)
        self.assertGreaterEqual(res["auftrag"].get("clip_count", 0), 2, res)
        st = self.http.json("GET", "/api/broll_starten_status")
        self.assertTrue(st["ok"])
        res = self.http.json("POST", "/api/broll_starten", {"provider": "claude"})
        if res.get("zustand") == "fertig":
            self.skipTest("keine offenen Beats")
        self.assertTrue(res["gesendet"], res)
        log = self.wd / "broll_lauf.log"

        def headless_done():
            txt = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
            return txt if '"fake_claude": "headless"' in txt else None
        txt = wait_for(headless_done, 60, what="claude -p im broll_lauf.log")
        doc = json.loads(txt.strip().splitlines()[-1])
        args = doc["args"]
        # JSON-Argumente muessen unter Windows (cmd.exe /c claude.cmd) unversehrt ankommen
        self.assertIn('{"disableAllHooks": true}', args)
        self.assertIn('{"mcpServers": {}}', args)
        self.assertIn("broll-ersteller", args)
        self.assertGreater(doc["brief_chars"], 20)

    def test_16_render_longform_chain_while_streaming(self):
        """Neu rendern ohne sf_layout.json (rerender.py + broll_sync_pass.py mit
        freiem B-Roll-Slot), waehrend der Browser proxy.mp4 noch streamt."""
        broll = self.wd / "eigene broll" / "beat 1.mp4"
        broll.parent.mkdir(exist_ok=True)
        make_broll_clip(broll)
        state = self.http.json("GET", "/api/state")
        ovr = dict(state["overrides"])
        ovr["broll"] = [{"kind": "free", "file": str(broll), "start": 0.5, "end": 2.0,
                         "src_in": 0.0, "name": "Beat Köln", "anchor": 0.5}]
        ovr["base_mtime"] = state["overridesMtime"]
        self.assertTrue(self.http.json("POST", "/api/overrides", ovr)["ok"])
        before = os.path.getmtime(self.wd / "proxy.mp4")
        # wie das <video>-Element: Datei anfordern, nur den Anfang lesen, Verbindung offen lassen
        sock = socket.create_connection(("127.0.0.1", self.media_port), timeout=10)
        sock.sendall(b"GET /media/proxy.mp4 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        sock.recv(32768)
        try:
            res = self.http.json("POST", "/api/rerender", {})
            self.assertEqual(res["status"], "started")
            done = cc.wait_render(self, self.http)
        finally:
            sock.close()
        self.assertIn("FERTIG", done["log"])
        self.assertGreater(os.path.getmtime(self.wd / "proxy.mp4"), before)
        log = (self.wd / "rerender.log").read_text(encoding="utf-8", errors="replace")
        self.assertIn("[sync]", log, log[-2000:])
        cc.check_no_tracebacks(self, log)
        info = ffprobe_json(self.wd / "proxy.mp4")
        self.assertEqual({s["codec_type"] for s in info["streams"]}, {"video", "audio"})

    def test_17_captions_sync(self):
        res = self.http.json("POST", "/api/captions_sync", {})
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["captions"])
        joined = " ".join(c["text"] for c in res["captions"])
        self.assertIn("Köln", joined)
        self.assertNotIn("ähm", joined)            # geschnittene Woerter fehlen

    def test_18_captions_edit_and_uploads(self):
        caps = read_json(self.wd / "captions_sf.json")
        caps[0]["text"] = caps[0]["text"] + " 🚀"
        self.assertEqual(self.http.json("POST", "/api/captions", caps)["n"], len(caps))
        png = self.base / "p.png"
        make_png(png, size=(800, 450))
        cc.check_uploads(self, self.http, self.wd, png.read_bytes())   # legt sf_layout.json an
        self.assertTrue(self.http.json("GET", "/api/state")["sfMode"])

    def test_19_render_shortform(self):
        lay = read_json(self.wd / "sf_layout.json")
        lay["title"] = {"lines": ["Grüße aus Köln", "für dich"], "font": "/System/Library/Fonts/gibtsnicht.ttf"}
        lay["pill"] = {"text": "Folge für mehr"}
        lay["caption"] = {"uppercase": True}
        write_json(self.wd / "sf_layout.json", lay)
        state = self.http.json("GET", "/api/state")
        ovr = dict(state["overrides"])
        ovr["broll"] = [dict(ovr["broll"][0], clip_idx=1, speed="fit",
                             geo={"x": 0.5, "y": 0.25, "w": 0.8},
                             mask={"w": 0.9, "h": 0.9, "r": 24, "f": 4})]
        ovr["base_mtime"] = state["overridesMtime"]
        self.assertTrue(self.http.json("POST", "/api/overrides", ovr)["ok"])
        res = self.http.json("POST", "/api/rerender", {})
        self.assertEqual(res["status"], "started")
        done = cc.wait_render(self, self.http)
        log = (self.wd / "rerender.log").read_text(encoding="utf-8", errors="replace")
        self.assertIn("[rebuild_sf] FERTIG", log, log[-2000:])
        self.assertIn("Maske", log)
        self.assertIn("Captions:", log)
        cc.check_no_tracebacks(self, log)
        info = ffprobe_json(self.wd / "proxy.mp4")
        v = video_stream(info)
        self.assertEqual((v["width"], v["height"]), (1080, 1920))
        self.assertIn("FERTIG", done["log"])

    def test_20_export(self):
        res = self.http.json("POST", "/api/export", {})
        self.assertEqual(res["status"], "started")
        done = cc.wait_render(self, self.http)
        self.assertTrue(done.get("export_da"), done)
        info = ffprobe_json(done["export"])
        v = video_stream(info)
        self.assertEqual(v["r_frame_rate"], "60/1")
        self.assertEqual((v["width"], v["height"]), (1080, 1920))

    def test_21_terminal_restart_and_session_end(self):
        self.assertTrue(self.http.json("POST", "/api/term/restart", {"provider": "claude"})["ok"])
        text = sse_collect(self.port, "/api/term/stream?provider=claude", 40,
                           until=lambda b: b"FAKE-CLAUDE-READY" in b)
        self.assertIn("FAKE-CLAUDE-READY", text)
        self.assertTrue(self.http.json("POST", "/api/term/kill_session", {"provider": "claude"})["ok"])

    def test_22_setup_check_only(self):
        out = self.py("cockpit_setup.py", self.wd, "--check-only", ok=(0, 2))
        self.assertIn("cockpit.json", out)

    def test_23_browser_smoke(self):
        """Die Seite im echten Chromium: kein JS-Fehler, Timeline mit Clips,
        Caption-Spur, Claude-Spalte zeigt das Terminal, Inspector-Reiter geht.
        Braucht playwright (CI: CUTTER_BROWSER_REQUIRED=1), sonst uebersprungen."""
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            if os.environ.get("CUTTER_BROWSER_REQUIRED") == "1":
                raise
            self.skipTest("playwright nicht installiert")
        page_errors, console_errors, bad_responses = [], [], []
        shot = Path(os.environ.get("CUTTER_SCREENSHOT_DIR") or self.base) / (
            "cockpit-%s.png" % ("windows" if IS_WINDOWS else sys.platform))
        with sync_playwright() as p:
            # Echter Edge (Windows) bzw. Chrome (macOS), wenn installiert: nur die
            # haben H.264, das Chromium von Playwright zeigt das Video schwarz.
            browser, engine = None, "chromium"
            for channel in (("msedge", "chrome") if IS_WINDOWS else ("chrome",)):
                try:
                    browser, engine = p.chromium.launch(channel=channel), channel
                    break
                except Exception:  # noqa: BLE001
                    continue
            if browser is None:
                browser = p.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1600, "height": 1000})
                page.on("pageerror", lambda e: page_errors.append(str(e)))
                page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
                page.on("response", lambda r: bad_responses.append("%s %s" % (r.status, r.url))
                        if r.status >= 400 else None)
                page.goto("http://127.0.0.1:%d/" % self.port)
                page.wait_for_selector(".clip.vclip", timeout=30000)
                clips = page.locator(".clip.vclip").count()
                term_text = ""
                for _ in range(90):
                    term_text = page.locator("#claudeTermHost").inner_text()
                    # beide Zeilen schreibt tests/fake_claude.py; je nach Breite der
                    # Spalte und tmux-Neuzeichnen ist nur die letzte sichtbar
                    if "FAKE-CLAUDE-READY" in term_text or "CUTTER_WORKDIR=" in term_text:
                        break
                    page.wait_for_timeout(500)
                exit_visible = page.locator("#claudeExit").is_visible()
                status = page.locator("#providerStatus").inner_text()
                summary = page.locator("#statSummary").inner_text()
                page.click("#tabInspector")
                inspector_visible = page.locator("#inspectorPane").is_visible()
                page.click("#tabClaude")
                caps = page.locator(".cap-clip").count()
                video_ok = None
                if engine != "chromium":
                    # Vorschau: ein <video> hat Bilddaten (Breite > 0, readyState >= 2)
                    try:
                        page.wait_for_function(
                            "() => [...document.querySelectorAll('video')].some("
                            "v => v.readyState >= 2 && v.videoWidth > 0)", timeout=30000)
                        video_ok = True
                    except Exception:  # noqa: BLE001
                        video_ok = False
                page.wait_for_timeout(1500)
                page.screenshot(path=str(shot))
            finally:
                browser.close()
        print("\n[browser] engine=%s video=%s clips=%d captions=%d status=%r summary=%r exit_overlay=%s screenshot=%s"
              % (engine, video_ok, clips, caps, status, summary, exit_visible, shot))
        if video_ok is not None:
            self.assertTrue(video_ok, "Vorschau-Video laedt nicht (%s)" % engine)
        self.assertTrue("FAKE-CLAUDE-READY" in term_text or "CUTTER_WORKDIR=" in term_text,
                        "Claude-Spalte leer: %r | console=%r | log=%s"
                      % (term_text[:300], console_errors[:5], read_log(self.base / "cockpit.log", 2500)))
        self.assertFalse(exit_visible, "Claude-Spalte zeigt 'Session beendet'")
        self.assertEqual(page_errors, [], "JS-Fehler im Cockpit")
        self.assertGreaterEqual(clips, 2)
        self.assertGreater(caps, 0, "Caption-Spur leer")
        self.assertTrue(inspector_visible, "Inspector-Reiter oeffnet nicht")
        self.assertIn("Claude", status)
        self.assertFalse(summary.startswith("Fehler"), summary)
        # 404 nur fuer bewusst fehlende Medien (z. B. kein Sync-B-Roll) erlaubt, nie fuer Code
        code_fails = [r for r in bad_responses if "/vendor/" in r or r.endswith("/") or "/api/" in r]
        self.assertEqual(code_fails, [], bad_responses)
        real_console = [c for c in console_errors if "Failed to load resource" not in c]
        self.assertEqual(real_console, [], console_errors)

    def test_99_cockpit_log_clean(self):
        log = read_log(self.base / "cockpit.log", tail=None)
        cc.check_no_tracebacks(self, log)


if __name__ == "__main__":
    unittest.main(verbosity=2)
