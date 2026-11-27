"""Shared helpers for the cutter tests (stdlib only, plus numpy/soundfile
from requirements.txt where noted)."""
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
TESTS = ROOT / "tests"
IS_WINDOWS = os.name == "nt"

# Words of the synthetic project: one word per tone burst [k+0.2, k+0.8).
# Umlauts and sharp s on purpose (cp1252 vs. UTF-8 on Windows).
WORDS = ["Grüße", "aus", "Köln", "äh", "ähm", "heute", "zeigen", "wir", "Straße", "Übung",
         "für", "dich", "Ende"]
DURATION = len(WORDS)          # seconds
# Project folder with umlaut and space: concat lists, ffmpeg arguments and
# JSON paths must survive it on Windows.
PROJECT = "Prüfung Ä ß"


def words_doc():
    return [{"id": "w%d" % k, "text": t, "start": round(k + 0.2, 3), "end": round(k + 0.8, 3),
             "confidence": 0.99} for k, t in enumerate(WORDS)]


def write_json(path, doc):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def copy_repo(dest):
    """Scripts, assets and agent in a temp folder. cockpit_setup.py writes
    .claude/settings.json next to scripts/, that must not hit the real clone."""
    dest = Path(dest)
    for name in ("scripts", "assets", "agent", "skills"):
        src = ROOT / name
        if src.exists():
            shutil.copytree(src, dest / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(ROOT / "requirements.txt", dest / "requirements.txt")
    return dest


def fake_claude_bin(dest):
    """Folder with a 'claude' that runs tests/fake_claude.py. On Windows a
    claude.cmd, exactly like an npm install of Claude Code."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    fake = TESTS / "fake_claude.py"
    if IS_WINDOWS:
        (dest / "claude.cmd").write_text(
            '@echo off\r\n"%s" -u "%s" %%*\r\n' % (sys.executable, fake), encoding="utf-8")
    else:
        script = dest / "claude"
        script.write_text('#!/bin/sh\nexec "%s" -u "%s" "$@"\n' % (sys.executable, fake),
                          encoding="utf-8")
        script.chmod(0o755)
    return dest


def free_port_pair():
    """Port p with p and p+2 free (cockpit + media listener)."""
    for _ in range(200):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            p = s.getsockname()[1]
        if p + 2 > 65535:
            continue
        try:
            with socket.socket() as s2:
                s2.bind(("127.0.0.1", p + 2))
            return p
        except OSError:
            continue
    raise RuntimeError("no free port pair")


class Http:
    def __init__(self, port, timeout=30):
        self.port = port
        self.timeout = timeout

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=self.timeout)
        try:
            hdrs = dict(headers or {})
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
                hdrs.setdefault("Content-Type", "application/json")
            conn.request(method, path, body=body, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, dict(resp.getheaders()), data
        finally:
            conn.close()

    def get(self, path, headers=None):
        return self.request("GET", path, headers=headers)

    def post(self, path, body=None, headers=None):
        return self.request("POST", path, body=body if body is not None else {}, headers=headers)

    def json(self, method, path, body=None, expect=200):
        status, _, data = self.request(method, path, body if body is not None else (
            {} if method == "POST" else None))
        text = data.decode("utf-8", "replace")
        if expect is not None and status != expect:
            raise AssertionError("%s %s -> %s, erwartet %s: %s" % (method, path, status, expect, text[:600]))
        return json.loads(text) if text.strip() else None


def wait_for(cond, timeout, step=0.25, what="condition"):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = cond()
            if last:
                return last
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(step)
    raise AssertionError("timeout waiting for %s (last: %r)" % (what, last))


def start_cockpit(argv, env, log_path, port):
    """Starts a cockpit server like the Kommandozentrale does and waits for /api/state."""
    log = open(log_path, "w", encoding="utf-8")
    kwargs = {}
    if IS_WINDOWS:
        # wie die Kommandozentrale (Node detached + windowsHide): ohne Konsole
        kwargs["creationflags"] = 0x00000008 | 0x00000200   # DETACHED_PROCESS | NEW_PROCESS_GROUP
    proc = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT, env=env, **kwargs)
    http = Http(port)

    def ready():
        if proc.poll() is not None:
            raise AssertionError("cockpit beendet (rc=%s): %s" % (proc.returncode, read_log(log_path)))
        status, _, _ = http.get("/api/state")
        return status == 200
    try:
        wait_for(ready, 60, what="cockpit /api/state")
    except Exception:
        stop(proc)
        log.close()
        raise
    proc._cutter_log = log  # noqa: SLF001
    return proc, http


def read_log(path, tail=4000):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return ""
    return text[-tail:] if tail else text


def stop(proc):
    if proc.poll() is None:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    log = getattr(proc, "_cutter_log", None)
    if log:
        log.close()


def sse_collect(port, path, seconds, until=None):
    """Reads a text/event-stream for up to `seconds` over a raw socket and
    returns the decoded terminal output (base64 payloads of data: lines)."""
    import base64
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    sock.sendall(("GET %s HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept: text/event-stream\r\n\r\n"
                  % path).encode("ascii"))
    sock.settimeout(0.5)
    raw = b""
    out = b""
    end = time.time() + seconds
    try:
        while time.time() < end:
            try:
                chunk = sock.recv(65536)
            except (socket.timeout, TimeoutError):
                chunk = None
            if chunk == b"":
                break
            if chunk:
                raw += chunk
                out = b""
                for line in raw.split(b"\n"):
                    if line.startswith(b"data: "):
                        try:
                            out += base64.b64decode(line[6:].strip())
                        except Exception:  # noqa: BLE001
                            pass
                if until and until(out):
                    break
    finally:
        sock.close()
    head = raw.split(b"\r\n", 1)[0]
    if b" 200 " not in head:
        raise AssertionError("SSE %s -> %r" % (path, head))
    return out.decode("utf-8", "replace")


def ffmpeg(*args, timeout=600):
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"] + [str(a) for a in args]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout)
    if r.returncode != 0:
        raise AssertionError("ffmpeg failed: %s\n%s" % (" ".join(cmd), r.stderr[-2000:]))


def ffprobe_json(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json",
                        str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise AssertionError("ffprobe failed: %s" % r.stderr[-1000:])
    return json.loads(r.stdout)


def tone_expr():
    # 220 Hz bursts [k+0.2, k+0.8): speech-like on/off pattern for solver and pause map
    return "0.4*sin(2*PI*220*t)*between(mod(t\\,1)\\,0.2\\,0.8)"


def make_source_video(path, width=1080, height=1920, duration=DURATION, offset=0.0):
    """Synthetic vertical clip, 30 fps, tone bursts. offset delays the audio pattern."""
    expr = tone_expr() if not offset else (
        "0.4*sin(2*PI*220*t)*between(mod(t-%.3f\\,1)\\,0.2\\,0.8)*gte(t\\,%.3f)" % (offset, offset))
    ffmpeg("-f", "lavfi", "-i", "testsrc2=size=%dx%d:rate=30:duration=%s" % (width, height, duration),
           "-f", "lavfi", "-i", "aevalsrc=%s:s=48000:d=%s" % (expr, duration),
           "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "128k", "-shortest", path)


def make_tone_wav(path, duration=DURATION, offset=0.0, sr=48000):
    expr = "0.4*sin(2*PI*220*t)*between(mod(t-%.3f\\,1)\\,0.2\\,0.8)*gte(t\\,%.3f)" % (offset, offset)
    ffmpeg("-f", "lavfi", "-i", "aevalsrc=%s:s=%d:d=%s" % (expr, sr, duration + offset),
           "-c:a", "pcm_s16le", path)


def make_broll_clip(path, duration=3):
    ffmpeg("-f", "lavfi", "-i", "mandelbrot=size=640x360:rate=30", "-t", duration,
           "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path)


def make_png(path, size=(320, 180), color=(212, 67, 106)):
    from PIL import Image
    Image.new("RGB", size, color).save(path)
