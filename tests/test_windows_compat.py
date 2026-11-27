"""Windows-Regressionstest. Laeuft auf macOS, Linux und Windows, ohne ffmpeg.

Drei Teile:
1. Statische Pruefungen ueber alle Skripte (POSIX-Importe, -vsync,
   VideoToolbox, macOS-Befehle, Kodierung, fehlende Dateien).
2. Einheitentests fuer scripts/cutter_platform.py.
3. Simuliertes Windows: das Cockpit startet mit blockiertem fcntl/pty/termios
   und IS_WINDOWS=True, alle Endpunkte werden abgefragt.

Der echte Lauf auf Windows ist test_pipeline_e2e.py (GitHub Actions,
windows-latest). Nach jeder Aenderung an den Skripten laufen lassen:

    .venv312/bin/python -m unittest discover -s tests -v
    (Windows: .venv312\\Scripts\\python -m unittest discover -s tests -v)
"""
import ast
import errno
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import (DURATION, PROJECT, ROOT, SCRIPTS, TESTS, Http, copy_repo,  # noqa: E402
                     fake_claude_bin, free_port_pair, read_log, sse_collect, start_cockpit,
                     stop, words_doc, write_json)
import cockpit_checks as cc  # noqa: E402

sys.path.insert(0, str(SCRIPTS))
import cutter_platform  # noqa: E402

POSIX_ONLY = {"fcntl", "pty", "termios", "tty", "resource", "grp", "pwd"}
PY_FILES = sorted(SCRIPTS.glob("*.py"))
# Programme (werden direkt gestartet). cutter_session_hook.py ist ein reiner
# POSIX-Hook (nur mit tmux registriert) und laeuft bewusst ohne venv.
NO_PLATFORM_IMPORT = {"cutter_platform.py", "cutter_session_hook.py", "frame_timed_screen_slots.py"}


def tree(path):
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


class StaticChecks(unittest.TestCase):
    def test_no_unguarded_posix_imports(self):
        """fcntl/pty/termios nur innerhalb eines if-Zweigs (IS_WINDOWS-Weiche)."""
        bad = []
        for path in PY_FILES:
            for node in tree(path).body:
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module.split(".")[0]]
                bad += ["%s:%d import %s" % (path.name, node.lineno, n) for n in names if n in POSIX_ONLY]
        self.assertEqual(bad, [])

    def test_no_vsync_flag(self):
        """ffmpeg >= 8 kennt -vsync nicht mehr, -fps_mode gibt es seit 5.1."""
        bad = ["%s:%d" % (p.name, n.lineno) for p in PY_FILES for n in ast.walk(tree(p))
               if isinstance(n, ast.Constant) and n.value == "-vsync"]
        self.assertEqual(bad, [])

    def test_videotoolbox_only_behind_platform_check(self):
        bad = []
        for path in PY_FILES:
            lines = path.read_text(encoding="utf-8").splitlines()
            for n in ast.walk(tree(path)):
                if isinstance(n, ast.Constant) and n.value in ("h264_videotoolbox", "hevc_videotoolbox"):
                    window = "\n".join(lines[max(0, n.lineno - 6):n.lineno + 3])
                    if "darwin" not in window and "hardware_encoders()" not in window:
                        bad.append("%s:%d %s" % (path.name, n.lineno, n.value))
        self.assertEqual(bad, [])

    def test_no_posix_only_commands(self):
        """open, cp, lsof, xdg-open, caffeinate als Befehl gibt es unter Windows nicht."""
        bad = []
        for path in PY_FILES:
            if path.name == "cutter_platform.py":
                continue
            for n in ast.walk(tree(path)):
                if isinstance(n, ast.List) and n.elts and isinstance(n.elts[0], ast.Constant):
                    if n.elts[0].value in ("open", "cp", "mv", "rm", "lsof", "xdg-open", "caffeinate", "ps"):
                        bad.append("%s:%d %s" % (path.name, n.lineno, n.elts[0].value))
        self.assertEqual(bad, [])

    def test_text_io_is_utf8(self):
        """Ohne encoding nimmt Python unter Windows cp1252: Umlaut-Pfade und JSON brechen."""
        bad = []
        for path in PY_FILES:
            for n in ast.walk(tree(path)):
                if not isinstance(n, ast.Call):
                    continue
                kws = {k.arg for k in n.keywords}
                fn = n.func
                if isinstance(fn, ast.Name) and fn.id == "open" and "encoding" not in kws:
                    mode = None
                    if len(n.args) > 1 and isinstance(n.args[1], ast.Constant):
                        mode = n.args[1].value
                    for k in n.keywords:
                        if k.arg == "mode" and isinstance(k.value, ast.Constant):
                            mode = k.value.value
                    if not (mode and "b" in mode):
                        bad.append("%s:%d open()" % (path.name, n.lineno))
                if (isinstance(fn, ast.Attribute) and fn.attr in ("run", "check_output", "Popen", "call")
                        and ("text" in kws or "universal_newlines" in kws) and "encoding" not in kws):
                    bad.append("%s:%d subprocess.%s(text=True)" % (path.name, n.lineno, fn.attr))
                if isinstance(fn, ast.Attribute) and fn.attr in ("read_text", "write_text") and "encoding" not in kws:
                    bad.append("%s:%d %s()" % (path.name, n.lineno, fn.attr))
        self.assertEqual(bad, [])

    def test_programs_import_cutter_platform(self):
        """Nur der Import schaltet unter Windows UTF-8-Ausgabe und Konsolen-Unterdrueckung ein."""
        missing = [p.name for p in PY_FILES if p.name not in NO_PLATFORM_IMPORT
                   and "cutter_platform" not in p.read_text(encoding="utf-8")]
        self.assertEqual(missing, [])

    def test_no_colon_path_join(self):
        bad = []
        for path in PY_FILES:
            for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if "PATH" in line and re.search(r'["\']:["\']', line):
                    bad.append("%s:%d" % (path.name, i))
        self.assertEqual(bad, [], "PATH mit os.pathsep trennen (Windows: ';')")

    def test_concat_lines_use_helper(self):
        """ffconcat-Zeilen nur ueber ffconcat_file_line (Anfuehrungszeichen im Pfad)."""
        bad = []
        for path in PY_FILES:
            for n in ast.walk(tree(path)):
                if isinstance(n, ast.JoinedStr) and n.values and isinstance(n.values[0], ast.Constant) \
                        and str(n.values[0].value).startswith("file '"):
                    bad.append("%s:%d" % (path.name, n.lineno))
        self.assertEqual(bad, [])

    def test_referenced_scripts_exist(self):
        """Jede "<name>.py", die ein Skript startet oder importiert, liegt im Repo."""
        names = set()
        for path in PY_FILES:
            for n in ast.walk(tree(path)):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.fullmatch(r"[a-z0-9_]+\.py", n.value):
                    names.add(n.value)
                if isinstance(n, ast.Import):
                    names |= {a.name + ".py" for a in n.names if (SCRIPTS / (a.name + ".py")).exists()
                              or a.name in ("caption_style", "rerender", "audio_measure", "cutter_platform",
                                            "frame_timed_screen_slots", "captions_from_words")}
                if isinstance(n, ast.ImportFrom) and n.module in ("audio_measure", "cutter_platform",
                                                                  "frame_timed_screen_slots", "rerender"):
                    names.add(n.module + ".py")
        missing = sorted(x for x in names if not (SCRIPTS / x).exists())
        self.assertEqual(missing, [])

    def test_vendor_files_exist_and_are_served(self):
        html = (SCRIPTS / "cockpit" / "index.html").read_text(encoding="utf-8")
        referenced = set(re.findall(r'/vendor/([A-Za-z0-9_.-]+)', html))
        server = (SCRIPTS / "cockpit_server.py").read_text(encoding="utf-8")
        for name in referenced:
            self.assertTrue((SCRIPTS / "cockpit" / "vendor" / name).exists(), name)
            self.assertIn('"%s"' % name, server, "VENDOR_FILES kennt %s nicht" % name)

    def test_caption_font_in_repo(self):
        self.assertTrue((ROOT / "assets" / "fonts" / "Inter-Black.ttf").exists())

    def test_requirements_pins(self):
        req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertRegex(req, r"(?m)^av==18\.0\.0")
        self.assertRegex(req, r'(?m)^pywinpty==[0-9.]+; sys_platform == "win32"$')
        self.assertRegex(req, r"(?m)^opencv-python==[0-9.]+")
        for line in req.splitlines():
            line = line.split("#")[0].strip()
            if line:
                self.assertIn("==", line, "nicht gepinnt: " + line)

    def test_server_windows_switches(self):
        src = (SCRIPTS / "cockpit_server.py").read_text(encoding="utf-8")
        self.assertIn("allow_reuse_address = not IS_WINDOWS", src)
        self.assertIn("class _Server(ThreadingHTTPServer)", src)
        self.assertIn('TERM_AGENT = "shortform-cutter"', src)
        self.assertIn("open_shared_read(path)", src)
        self.assertNotIn("lsof -ti :%d | xargs kill\" %", src)

    def test_all_scripts_compile(self):
        for path in PY_FILES + sorted(TESTS.glob("*.py")):
            compile(path.read_text(encoding="utf-8"), str(path), "exec")


class PlatformHelpers(unittest.TestCase):
    def test_ffconcat_line(self):
        line = cutter_platform.ffconcat_file_line(os.path.join("x", "O'Brien Grüße", "a.mp4"))
        self.assertTrue(line.startswith("file '") and line.endswith("'\n"))
        self.assertIn("O'\\''Brien Grüße", line)
        self.assertNotIn("\\\\", line)

    def test_font_fallback_exists(self):
        self.assertTrue(os.path.exists(cutter_platform.font_path("/gibt/es/nicht.ttf", "bold")) or
                        not any(os.path.exists(c) for c in cutter_platform._FONT_CANDIDATES["bold"]))
        sys.path.insert(0, str(SCRIPTS))
        import caption_style
        st = caption_style.load_style({"caption": {"font": "/System/Library/Fonts/gibtsnicht.ttf"}})
        self.assertTrue(os.path.exists(st["font"]), st["font"])

    def test_replace_cross_device(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "a"), os.path.join(d, "b")
            Path(src).write_text("neu", encoding="utf-8")
            Path(dst).write_text("alt", encoding="utf-8")
            real = os.replace
            calls = {"n": 0}

            def fake(a, b):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise OSError(errno.EXDEV, "cross-device link")
                return real(a, b)
            with mock.patch.object(cutter_platform.os, "replace", fake):
                cutter_platform.replace_file(src, dst)
            self.assertEqual(Path(dst).read_text(encoding="utf-8"), "neu")
            self.assertFalse(os.path.exists(src))

    def test_replace_retries_when_busy_on_windows(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "a"), os.path.join(d, "b")
            Path(src).write_text("neu", encoding="utf-8")
            real = os.replace
            calls = {"n": 0}

            def fake(a, b):
                calls["n"] += 1
                if calls["n"] < 3:
                    raise PermissionError(13, "in use")
                return real(a, b)
            # POSIX-Umbenennen gesperrt simulieren (z. B. FAT32/exFAT-Stick), dann greift das Warten
            with mock.patch.object(cutter_platform, "IS_WINDOWS", True), \
                    mock.patch.object(cutter_platform, "_posix_rename_windows", lambda a, b: False), \
                    mock.patch.object(cutter_platform.os, "replace", fake):
                cutter_platform.replace_file(src, dst, timeout=5)
            self.assertEqual(calls["n"], 3)

    def test_claude_cmd_goes_through_cmd_exe(self):
        with mock.patch.object(cutter_platform, "IS_WINDOWS", True), \
                mock.patch.object(cutter_platform.shutil, "which", lambda n: r"C:\npm\claude.CMD"):
            cmd = cutter_platform.claude_command()
        self.assertEqual(cmd[-1], r"C:\npm\claude.CMD")
        self.assertIn("/c", cmd)
        with mock.patch.object(cutter_platform, "IS_WINDOWS", True), \
                mock.patch.object(cutter_platform.shutil, "which", lambda n: r"C:\u\.local\bin\claude.exe"):
            self.assertEqual(cutter_platform.claude_command(), [r"C:\u\.local\bin\claude.exe"])

    def test_no_window_popen_sets_flag(self):
        seen = {}

        class Base:
            def __init__(self, *a, **kw):
                seen.update(kw)
        with mock.patch.object(cutter_platform.subprocess, "Popen", Base):
            cutter_platform._no_window_popen()
            cutter_platform.subprocess.Popen(["x"])
            self.assertEqual(seen["creationflags"], cutter_platform.CREATE_NO_WINDOW)
            seen.clear()
            cutter_platform.subprocess.Popen(["x"], creationflags=0x200)
            self.assertEqual(seen["creationflags"], 0x200)

    def test_extend_tool_path_uses_pathsep(self):
        with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(["a", "b"])}):
            cutter_platform.extend_tool_path()
            self.assertTrue(os.environ["PATH"].endswith(os.pathsep.join(["a", "b"])))
            self.assertNotIn("::", os.environ["PATH"])

    @unittest.skipUnless(os.name == "nt", "nur auf echtem Windows")
    def test_windows_replace_while_shared_reader_open(self):
        with tempfile.TemporaryDirectory() as d:
            target, new = os.path.join(d, "proxy.mp4"), os.path.join(d, "neu.mp4")
            Path(target).write_bytes(b"A" * 100000)
            Path(new).write_bytes(b"B" * 100)
            with cutter_platform.open_shared_read(target) as f:
                self.assertEqual(f.read(10), b"A" * 10)
                cutter_platform.replace_file(new, target, timeout=2)
                self.assertEqual(f.read(10), b"A" * 10)   # alter Inhalt bleibt lesbar
            self.assertEqual(Path(target).read_bytes(), b"B" * 100)

    @unittest.skipUnless(os.name == "nt", "nur auf echtem Windows")
    def test_windows_runtime_is_utf8(self):
        out = subprocess.run([sys.executable, "-c",
                              "import sys; sys.path.insert(0, r'%s'); import cutter_platform, os;"
                              "print('\\u26a0 Grüße', os.environ.get('PYTHONUTF8'))" % SCRIPTS],
                             capture_output=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.decode("utf-8").strip(), "\u26a0 Grüße 1")


def tiny_project(base):
    """Projekt ohne ffmpeg: WAV per soundfile, Medien als Platzhalter-Bytes."""
    import numpy as np
    import soundfile as sf
    wd = Path(base) / "work" / PROJECT
    wd.mkdir(parents=True)
    sr = 48000
    t = np.arange(int(DURATION * sr)) / sr
    gate = ((t % 1.0) >= 0.2) & ((t % 1.0) < 0.8)
    sf.write(str(wd / "audio48k.wav"), (0.4 * np.sin(2 * np.pi * 220 * t) * gate).astype("float32"), sr)
    write_json(wd / "words_aai.json", words_doc())
    write_json(wd / "decisions.json", {"cut_word_ids": ["w3", "w4"]})
    segs = [{"in": 0.1, "out": 2.9, "first_id": "w0", "last_id": "w2"},
            {"in": 4.9, "out": DURATION - 0.1, "first_id": "w5", "last_id": "w%d" % (DURATION - 1)}]
    write_json(wd / "segments_v5.json", {"segments": segs, "keep_s": 10.6, "total_s": DURATION})
    write_json(wd / "qa_stage_a.json", [])
    (wd / "proxy.mp4").write_bytes(os.urandom(300000))
    src = wd / "quelle.mov"
    src.write_bytes(os.urandom(200000))
    return wd, src


@unittest.skipIf(os.name == "nt", "auf echtem Windows laeuft stattdessen test_pipeline_e2e")
class SimulatedWindowsCockpit(unittest.TestCase):
    """cockpit_server.py mit IS_WINDOWS=True und ohne fcntl/pty/termios."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.repo = copy_repo(base / "repo")
        cls.wd, cls.src = tiny_project(cls.repo)
        bindir = fake_claude_bin(base / "bin")
        cls.port = free_port_pair()
        env = dict(os.environ)
        env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
        env["PYTHONUTF8"] = "1"
        cls.log = base / "cockpit_sim.log"
        argv = [sys.executable, str(TESTS / "sim_windows_cockpit.py"),
                "--scripts=" + str(cls.repo / "scripts"),
                str(cls.wd), str(cls.wd / "segments_v5.json"), str(cls.wd / "qa_stage_a.json"),
                str(cls.port), str(cls.src)]
        cls.proc, cls.http = start_cockpit(argv, env, cls.log, cls.port)

    @classmethod
    def tearDownClass(cls):
        stop(cls.proc)
        cls.tmp.cleanup()

    def test_1_simulation_active(self):
        log = read_log(self.log)
        self.assertIn("Windows-Simulation aktiv", log)
        self.assertNotIn("tmux new-session", log)

    def test_2_page_vendor_state_media(self):
        cc.check_page_and_vendor(self, self.http)
        cc.check_state(self, self.http, self.wd)
        cc.check_media(self, self.http, self.port + 2)

    def test_3_terminal_without_pywinpty_shows_hint(self):
        text = sse_collect(self.port, "/api/term/stream?provider=claude", 4,
                           until=lambda b: b"pywinpty" in b)
        self.assertIn("pywinpty", text)
        state = self.http.json("GET", "/api/term/state")
        self.assertFalse(state["providers"]["claude"]["alive"])
        self.assertEqual(self.http.json("POST", "/api/term/input", {"data": "aGFsbG8="})["ok"], False)
        cc.check_terminal_api(self, self.http)
        self.assertTrue(self.http.json("POST", "/api/term/restart", {"provider": "claude"})["ok"])
        self.assertTrue(self.http.json("POST", "/api/term/kill_session", {"provider": "claude"})["ok"])

    def test_4_edit_save_upload(self):
        cc.check_overrides_roundtrip(self, self.http, self.wd)
        cc.check_captions_save(self, self.http, self.wd)
        from helpers import make_png
        png = Path(self.tmp.name) / "p.png"
        make_png(png)
        cc.check_uploads(self, self.http, self.wd, png.read_bytes())
        cc.check_broll_request(self, self.http, self.wd, expect_terminal=False)

    def test_5_no_tracebacks(self):
        cc.check_no_tracebacks(self, read_log(self.log, tail=None))


if __name__ == "__main__":
    unittest.main(verbosity=2)
