#!/usr/bin/env python3
"""Shortform-Render-Hook fuers Cut-Cockpit (Fork): baut proxy.mp4 komplett neu
aus den Cockpit-Daten des Workdirs.

Quellen im Workdir:
  cockpit_overrides.json  timeline_clips [{id,in,out,gain}] = Schnitt (Quellzeiten)
                          broll [{start,end,file,src_in,speed?,...}] = Karten (Cut-Timeline)
  captions_sf.json        [{start,end,text,size?,words?:[{t0,t1,w}]}]
  sf_layout.json          Layout-Konstanten (Zonen, Karten-Geometrie, Hook-Assets,
                          Titel, Pill, Caption-Stil)

Kette: Schnitt -> Karten-Zwischenclips (Tempo-Fit via setpts) -> Caption-Layer
(PIL, Wort-Karaoke mit Pink-Box) -> Ein-Pass-Composite -> proxy.mp4 (atomar).
Usage: rebuild_sf.py <workdir> <src_video>
"""
import json
import os
import re
import subprocess
import sys
import time

import numpy as np  # noqa: F401  (Haltung: gleiche venv wie Pipeline)
from PIL import Image, ImageDraw, ImageFont

_T0 = time.time()   # Renderdauer, damit der Nutzer sie schwarz auf weiss hat

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rerender as _rr  # noqa: E402  (Look-Tabelle — EINE Implementierung)
# font_path heisst hier _system_font: weiter unten steht font_path = CAP_STYLE["font"]
from cutter_platform import ffconcat_file_line, open_path, replace_file  # noqa: E402
from cutter_platform import font_path as _system_font  # noqa: E402

WORKDIR = os.path.abspath(sys.argv[1])
SRC = os.path.abspath(sys.argv[2])
# EXPORT-MODUS (04.09.): derselbe Renderweg, nur mit 60 fps und einem eigenen
# Ziel statt proxy.mp4. des Nutzers Rohmaterial ist 60p — der Talking Head
# bekommt damit echte 60 Bilder, die B-Roll-Karten (HyperFrames, 30p) werden
# verdoppelt. Ohne die Schalter bleibt alles exakt wie vorher.
ARGS = sys.argv[3:]
EXPORT = "--export" in ARGS
FPS = 60 if EXPORT else 30
if "--fps" in ARGS:
    FPS = int(ARGS[ARGS.index("--fps") + 1])
ZIEL = None
if "--out" in ARGS:
    ZIEL = os.path.abspath(ARGS[ARGS.index("--out") + 1])
W, H = 1080, 1920


def load(name, default):
    p = os.path.join(WORKDIR, name)
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def run(cmd, label):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        sys.stderr.write((r.stderr or "")[-3000:])
        raise SystemExit(f"[rebuild_sf] {label} fehlgeschlagen (rc={r.returncode})")
    return r


def probe_dur(path):
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", path], f"probe {path}")
    return float(r.stdout.strip())


ovr = load("cockpit_overrides.json", {})
clips = ovr.get("timeline_clips") or []
slots = [b for b in (ovr.get("broll") or [])
         if b.get("file") and ((b.get("end", 0) > b.get("start", 0))
                               or b.get("clip_id") is not None
                               or b.get("clip_idx") is not None)]
caps = load("captions_sf.json", [])
lay = load("sf_layout.json", {})
if not clips:
    raise SystemExit("[rebuild_sf] keine timeline_clips in cockpit_overrides.json")

_aud = lay.get("audio") or {}
# Der Regler im Cockpit nimmt den Standardpegel nur zurueck (0 = Standard).
_gain_db = float(((ovr.get("audio") or {}).get("gain_db")) or 0)
_gain_db = max(-24.0, min(0.0, _gain_db))
LUFS = float(_aud.get("lufs", -11.0)) + _gain_db     # lauter als der -14-Standard
PEAK = float(_aud.get("peak", -1.0))      # True Peak, knapp unter Vollausschlag
print(f"[rebuild_sf] {len(clips)} Schnitt-Clips, {len(slots)} B-Roll-Slots, {len(caps)} Text-Clips", flush=True)
print(f"[rebuild_sf] Ton: {LUFS} LUFS, Spitzen bis {PEAK} dB", flush=True)

tmpdir = os.path.join(WORKDIR, "rebuild_sf")
os.makedirs(tmpdir, exist_ok=True)

# --- 1) Schnitt ------------------------------------------------------------
seg_files = []
concat_list = os.path.join(tmpdir, "concat.txt")
with open(concat_list, "w", encoding="utf-8") as lf:
    for i, c in enumerate(clips):
        a, b = float(c["in"]), float(c["out"])
        d = b - a
        if d <= 0.03:
            continue
        out = os.path.join(tmpdir, f"seg{i:02d}.mp4")
        gain = float(c.get("gain") or 0)
        af = (f"afade=t=in:st=0:d=0.03,afade=t=out:st={max(0, d-0.03):.4f}:d=0.03,"
              f"aformat=sample_rates=48000:channel_layouts=mono")
        if abs(gain) > 0.01:
            af = f"volume={gain}dB," + af
        # FARB-LOOK (01.09.): kompletter CapCut-Regler-Satz pro Clip —
        # identische Tabelle wie Longform-Render + Cockpit-Preview.
        # Bildversatz (04.09.) vor dem Look: scale+crop statt reinem scale,
        # sobald der Clip ein oy traegt. Ohne oy exakt wie vorher.
        vf = _rr.build_geo_filter(c, 1080, 1920) + ",fps=30" + _rr.build_look_filter(c)
        run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{a:.4f}", "-t", f"{d:.4f}", "-i", SRC,
             "-vf", vf, "-af", af,
             "-c:v", "libx264", "-crf", "17", "-preset", "fast", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "192k", out], f"Schnitt seg{i}")
        lf.write(ffconcat_file_line(out))
        seg_files.append((out, d))
        print(f"[rebuild_sf] seg{i:02d}: {a:.2f}+{d:.2f}", flush=True)

cut_raw = os.path.join(tmpdir, "cut_raw.mp4")
cut = os.path.join(tmpdir, "cut.mp4")
run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", concat_list,
     "-c", "copy", cut_raw], "concat")
# LAUTSTAERKE (04.09.): -14 LUFS ist Streaming-Standard und klang zu leise.
# des Nutzers CapCut-Verfahren ist "so weit aufdrehen, bis die lautesten Stellen
# an die orange Marke stossen" — hohe Spitzen ohne Uebersteuern. Nachgebaut mit
# -11 LUFS und True Peak -1,0 dB; ueber sf_layout.json -> audio.lufs/audio.peak
# und den Regler im Cockpit (audio.gain_db, nur leiser) anpassbar.
#
# ZWEI DURCHGAENGE (04.09.): Ein einzelner loudnorm-Lauf schaetzt nur und
# verfehlte das Ziel um rund 4 dB — gemessen an tag212 (-15,1 statt -11 LUFS)
# und sf0912 (-14,6). Deshalb erst messen, dann mit den gemessenen Werten
# normalisieren; damit trifft der Pegel wirklich.
_mess = subprocess.run(
    ["ffmpeg", "-hide_banner", "-nostats", "-i", cut_raw,
     "-af", f"loudnorm=I={LUFS}:TP={PEAK}:LRA=11:print_format=json",
     "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace")
_af = f"loudnorm=I={LUFS}:TP={PEAK}:LRA=11"
try:
    _blk = re.search(r"\{[^{}]*input_i[^{}]*\}", _mess.stderr, re.S).group(0)
    _m = json.loads(_blk)
    _af = ("loudnorm="
           f"I={LUFS}:TP={PEAK}:LRA=11"
           f":measured_I={_m['input_i']}:measured_TP={_m['input_tp']}"
           f":measured_LRA={_m['input_lra']}:measured_thresh={_m['input_thresh']}"
           f":offset={_m['target_offset']}:linear=true:print_format=summary")
    print(f"[rebuild_sf] Ton gemessen: {_m['input_i']} LUFS -> Ziel {LUFS}", flush=True)
except Exception as _e:                      # nie am Ton scheitern
    print(f"[rebuild_sf] Ton-Messung fehlgeschlagen ({_e}) — einfacher Durchgang", flush=True)
# LIMITER dahinter (04.09.): loudnorm haelt seine True-Peak-Vorgabe nicht
# zuverlaessig ein — der erste Export landete bei -0,10 dBTP statt -1,0 und
# waere beim Transkodieren der Plattform in die Uebersteuerung gelaufen.
# alimiter garantiert die Decke, ohne den Pegel darunter anzutasten.
_limit = 10 ** (PEAK / 20.0)
_af += f",alimiter=level_in=1:level_out=1:limit={_limit:.4f}:attack=5:release=50:level=disabled"
run(["ffmpeg", "-y", "-loglevel", "error", "-i", cut_raw, "-c:v", "copy",
     # -ar 48000 ist Pflicht: loudnorm gibt sonst mit ueberhoehter Rate aus und
     # der AAC-Encoder landet bei 96 kHz (groesser, und nicht jeder Player mag es).
     "-af", _af, "-ar", "48000",
     "-c:a", "aac", "-b:a", "192k", cut], "loudnorm")
dur_total = probe_dur(cut)
seg_bounds = []
t = 0.0
for _, d in seg_files:
    seg_bounds.append((t, t + d))
    t += d
print(f"[rebuild_sf] Schnitt: {dur_total:.2f}s", flush=True)

# --- clip-gebundene Slots (03.09.) -----------------------------------------
# Ein B-Roll gehoert zu genau einem Clip und fuellt ihn exakt aus. Die Grenzen
# kommen deshalb IMMER aus dem geschnittenen Clip (seg_bounds = gemessene
# Dauern nach dem Schnitt), nie aus gespeicherten Zeiten. Korrigiert der Nutzer
# den Schnitt nach, passt speed:"fit" das Tempo automatisch an die neue Laenge
# an — ohne das B-Roll neu zu bauen.
_by_id = {c.get("id"): i for i, c in enumerate(clips) if c.get("id") is not None}
_gebunden = 0
for b in slots:
    ci = _by_id.get(b.get("clip_id"))
    if ci is None:
        ci = b.get("clip_idx")
    if ci is None or not (0 <= ci < len(seg_bounds)):
        continue
    b["start"], b["end"] = seg_bounds[ci]
    _gebunden += 1
if _gebunden:
    print(f"[rebuild_sf] {_gebunden} Slot(s) an ihren Clip gebunden", flush=True)

# --- Layout-Zonen ----------------------------------------------------------
body_t0 = seg_bounds[0][1] if len(seg_bounds) > 1 else 0.0
body_t1 = seg_bounds[-1][0] if len(seg_bounds) > 1 else dur_total
video_yoff = int(lay.get("video_yoff", 572))
card = lay.get("card", {"w": 1316, "h": 740, "x": -118, "y": 0})

# --- 2) Karten-Zwischenclips ----------------------------------------------
card_specs = []
for i, b in enumerate(slots):
    f = b["file"]
    if not os.path.exists(f):
        print(f"[rebuild_sf] WARNUNG: Slot-Datei fehlt, übersprungen: {f}", flush=True)
        continue
    t0, t1 = float(b["start"]), float(b["end"])
    t1 = min(t1, dur_total)
    d = t1 - t0
    if d <= 0.05:
        continue
    src_in = max(0.0, float(b.get("src_in") or 0))
    out = os.path.join(tmpdir, f"card{i:02d}.mp4")
    # FREIE GEOMETRIE (03.09.): importierte Medien tragen geo {x,y,w} in
    # normalisierten Design-Koordinaten (0..1, x/y = Mittelpunkt, w = Breite
    # relativ zu 1080). Ohne geo gilt die Karten-Standardlage aus sf_layout.
    geo = b.get("geo") or None
    if geo:
        gw = max(0.05, min(3.0, float(geo.get("w", 0.8))))
        ziel_w = int(round(gw * W / 2) * 2)
        ziel_h = -2                                   # Seitenverhaeltnis behalten
    else:
        ziel_w, ziel_h = card["w"], card["h"]
    if b.get("speed") == "fit":
        rest = max(0.1, probe_dur(f) - src_in)
        factor = d / rest
        vf = (f"scale={ziel_w}:{ziel_h},setpts=PTS*{factor:.6f},fps={FPS}")
        print(f"[rebuild_sf] card{i:02d}: Tempo-Fit x{1/factor:.2f} ({rest:.2f}s -> {d:.2f}s)", flush=True)
    else:
        vf = f"scale={ziel_w}:{ziel_h},tpad=stop_mode=clone:stop_duration=10,fps={FPS}"
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{src_in:.3f}", "-i", f,
         "-vf", vf, "-t", f"{d:.4f}", "-an",
         "-c:v", "libx264", "-crf", "17", "-preset", "fast", out], f"card{i}")
    # MASKE (05.09.): Rechteck wie in CapCut — w/h Anteil des Mediums (symmetrisch
    # um den Masken-Mittelpunkt), x/y Versatz des Mittelpunkts, r Eckenrundung,
    # f weiche Kante. Ohne Rundung/Kante reicht ein crop (kein Alpha noetig);
    # sonst PIL-Alphabild + alphamerge, Ausgabe mit Alphakanal (qtrle/argb).
    # Die Karte ist im Design-Raum 1:1 (ziel_w = gw*1080), r/f sind Karten-Pixel.
    # Player rechnet dieselbe Zeichnung in maskAnwenden()/maskDataUrl().
    mask_off = (0, 0)
    mk = (b.get("mask") or {}) if geo else {}
    mw_f = max(0.05, min(1.0, float(mk.get("w", 1) or 1)))
    mh_f = max(0.05, min(1.0, float(mk.get("h", 1) or 1)))
    mx_f = max(-0.5, min(0.5, float(mk.get("x", 0) or 0)))
    my_f = max(-0.5, min(0.5, float(mk.get("y", 0) or 0)))
    m_r = max(0.0, min(400.0, float(mk.get("r", 0) or 0)))
    m_f = max(0.0, min(200.0, float(mk.get("f", 0) or 0)))
    maske_aktiv = (mw_f < 0.999 or mh_f < 0.999 or m_r > 0 or m_f > 0
                   or abs(mx_f) > 0.0005 or abs(my_f) > 0.0005)
    if maske_aktiv:
        _pr = run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                   "-show_entries", "stream=width,height", "-of", "csv=p=0", out], f"probe card{i}")
        cw, ch = [int(v) for v in _pr.stdout.strip().split(",")[:2]]
        mw = max(2, int(round(cw * mw_f / 2)) * 2)
        mh = max(2, int(round(ch * mh_f / 2)) * 2)
        cx = cw / 2.0 + mx_f * cw
        cy = ch / 2.0 + my_f * ch
        x0 = int(round(cx - mw / 2.0)); y0 = int(round(cy - mh / 2.0))
        x0 = max(0, min(cw - mw, x0)); y0 = max(0, min(ch - mh, y0))
        # Mittelpunkt der Maske relativ zur Karten-Mitte -> Overlay-Versatz
        mask_off = ((x0 + mw / 2.0) - cw / 2.0, (y0 + mh / 2.0) - ch / 2.0)
        masked = os.path.join(tmpdir, f"card{i:02d}_mask.mov")
        if m_r <= 0 and m_f <= 0:
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", out,
                 "-vf", f"crop={mw}:{mh}:{x0}:{y0}",
                 "-c:v", "libx264", "-crf", "17", "-preset", "fast", "-pix_fmt", "yuv420p",
                 masked], f"card{i} mask-crop")
        else:
            from PIL import ImageFilter
            fe = m_r * 0 + m_f                     # Einrueckung = Federbreite
            rr = max(0.0, m_r - fe)
            rr = min(rr, (mw - 2 * fe) / 2.0, (mh - 2 * fe) / 2.0)
            im = Image.new("L", (mw, mh), 0)
            dr = ImageDraw.Draw(im)
            box = [fe, fe, mw - fe - 1, mh - fe - 1]
            if rr > 0:
                dr.rounded_rectangle(box, radius=rr, fill=255)
            else:
                dr.rectangle(box, fill=255)
            if fe > 0:
                im = im.filter(ImageFilter.GaussianBlur(fe))
            mpng = os.path.join(tmpdir, f"card{i:02d}_mask.png")
            im.save(mpng)
            # -loop 1 ist ein endloser Eingang; -shortest beendet den Lauf damit
            # NICHT zuverlaessig (im Test aufgehaengt, 06.09.). Deshalb harte
            # Dauer -t = Kartenlaenge, dann ist das Ende eindeutig.
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", out,
                 "-framerate", str(FPS), "-loop", "1", "-i", mpng,
                 "-filter_complex",
                 f"[0:v]crop={mw}:{mh}:{x0}:{y0},format=rgba[c];[1:v]format=gray[m];[c][m]alphamerge[o]",
                 "-map", "[o]", "-t", f"{d:.4f}", "-r", str(FPS),
                 "-c:v", "qtrle", "-pix_fmt", "argb", masked],
                f"card{i} mask-alpha")
        out = masked
        print(f"[rebuild_sf] card{i:02d}: Maske {mw}x{mh} @({x0},{y0}) r={m_r:.0f} f={m_f:.0f}", flush=True)
    card_specs.append((out, t0, t1, geo, mask_off))

# --- 3) Caption-Layer (PIL, Wort-Karaoke + Pink-Box) -----------------------
capdir = os.path.join(tmpdir, "cap_png")
os.makedirs(capdir, exist_ok=True)
import caption_style as _cs  # noqa: E402  (EINE Zeichenfunktion fuer Render + Vorschau)
CAP_STYLE = _cs.load_style(lay)
font_path = CAP_STYLE["font"]
PINK = tuple(lay.get("caption", {}).get("pink", [212, 67, 106])) + (255,)
STROKE = int(lay.get("caption", {}).get("stroke", 7))
Y_BODY = int(lay.get("caption", {}).get("y_body", 787))
Y_FULL = int(lay.get("caption", {}).get("y_full", 1205))


def norm_words(text):
    return [w for w in re.split(r"\s+", (text or "").strip()) if w]


def cap_states(c):
    """Zustaende (words, aktiver Index, t0, t1) einer Text-Gruppe."""
    t0, t1 = float(c["start"]), float(c["end"])
    words = norm_words(c.get("text", ""))
    if not words:
        return []
    stored = c.get("words") or []
    if len(stored) == len(words) and all(
            (s.get("w") or "").strip() == words[k] for k, s in enumerate(stored)):
        st0, st1 = stored[0]["t0"], stored[-1]["t1"]
        if st0 >= t0 - 0.3 and st1 <= t1 + 0.3:
            # ABSOLUTE Wort-Zeiten (CapCut-Prinzip, captions_from_words.py):
            # exakt der Sprache folgen statt aufs Seitenfenster zu skalieren
            # (Skalieren = sichtbarer Karaoke-Drift, sobald das Fenster nicht
            # exakt sitzt). Identische Logik im Player (capWordTimes).
            times = [(max(t0, s["t0"]), min(t1, max(s["t0"] + 0.03, s["t1"])))
                     for s in stored]
        else:
            span = max(0.05, st1 - st0)
            times = [(t0 + (s["t0"] - st0) / span * (t1 - t0),
                      t0 + (s["t1"] - st0) / span * (t1 - t0)) for s in stored]
    else:
        lens = [max(1, len(w)) for w in words]
        tot = sum(lens)
        times, acc = [], t0
        for L in lens:
            nxt = acc + (t1 - t0) * L / tot
            times.append((acc, nxt))
            acc = nxt
    out = []
    for j in range(len(words)):
        s0 = times[j][0] if j else t0
        s1 = times[j + 1][0] - 0.01 if j + 1 < len(words) else t1
        if s1 <= s0:
            s1 = s0 + 0.04
        out.append((words, j, s0, s1))
    return out


_measure = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
entries = []
blank = os.path.join(capdir, "blank.png")
Image.new("RGBA", (W, H), (0, 0, 0, 0)).save(blank)
for gi, c in enumerate(sorted(caps, key=lambda x: float(x.get("start", 0)))):
    size = int(c.get("size") or 62)
    # Position: normalisierte x/y aus dem Player-Editing, sonst Zonen-Default
    y_mid = int(float(c["y"]) * H) if c.get("y") is not None else (
        Y_BODY if body_t0 <= float(c["start"]) < body_t1 else Y_FULL)
    x_mid = int(float(c["x"]) * W) if c.get("x") is not None else (W // 2)
    for (words, j, s0, s1) in cap_states(c):
        # EINE Zeichenfunktion fuer Render + Vorschau (caption_style.py)
        img = _cs.draw_caption(W, H, words, j, size, CAP_STYLE, x_mid, y_mid)
        p = os.path.join(capdir, f"g{gi:03d}_{j}.png")
        img.save(p)
        entries.append((p, s0, s1))

entries.sort(key=lambda e: e[1])
cap_concat = os.path.join(capdir, "concat.txt")
with open(cap_concat, "w", encoding="utf-8") as f:
    cursor = 0.0
    lines = []
    for p, s0, s1 in entries:
        if s0 > cursor + 0.001:
            lines.append((blank, s0 - cursor))
        lines.append((p, max(0.04, s1 - s0)))
        cursor = max(cursor, s1)
    if cursor < dur_total:
        lines.append((blank, dur_total - cursor))
    for p, d in lines:
        f.write(ffconcat_file_line(p) + f"duration {d:.4f}\n")
    f.write(ffconcat_file_line(lines[-1][0]))
cap_layer = os.path.join(tmpdir, "cap_layer.mov")
run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", cap_concat,
     "-fps_mode", "vfr", "-c:v", "png", cap_layer], "cap_layer")
print(f"[rebuild_sf] Captions: {len(entries)} Zustaende", flush=True)

# --- 4) Statische Assets (Hook + Titel + Pill) -----------------------------
def title_png():
    t = lay.get("title") or {}
    if not t.get("lines"):
        return None
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    f1 = ImageFont.truetype(_system_font(t.get("font"), "bold"), int(t.get("size", 69)))
    y = int(t.get("y", 268))
    for ln in t["lines"]:
        tw = dr.textlength(ln, font=f1)
        dr.text(((W - tw) / 2, y), ln, font=f1, fill=(0, 0, 0, 255),
                stroke_width=8, stroke_fill=(255, 255, 255, 255))
        y += int(t.get("line_h", 93))
    p = os.path.join(tmpdir, "title.png")
    img.save(p)
    return p


def pill_png():
    t = lay.get("pill") or {}
    if not t.get("text"):
        return None
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    f1 = ImageFont.truetype(_system_font(t.get("font"), "bold"), int(t.get("size", 66)))
    txt = t["text"]
    tw = dr.textlength(txt, font=f1)
    asc, desc = f1.getmetrics()
    cx, cy = W / 2, int(t.get("y", 300))
    dr.rounded_rectangle([cx - tw/2 - 46, cy - (asc+desc)/2 - 26,
                          cx + tw/2 + 46, cy + (asc+desc)/2 + 26], radius=30,
                         fill=(255, 255, 255, 255))
    dr.text((cx - tw/2, cy - (asc+desc)/2), txt, font=f1, fill=(0, 0, 0, 255))
    p = os.path.join(tmpdir, "pill.png")
    img.save(p)
    return p


TITLE, PILL = title_png(), pill_png()
hook = lay.get("hook") or {}

# --- 5) Composite ----------------------------------------------------------
inputs = ["-i", cut]
for spec in card_specs:                 # (pfad, t0, t1, geo, mask_off) — nur der Pfad zaehlt
    inputs += ["-i", spec[0]]
idx = len(card_specs) + 1
extra = []
def add_input(path):
    global idx
    inputs.extend(["-loop", "1", "-i", path])
    i = idx
    idx += 1
    return i

i_hf = add_input(hook["hf"]["file"]) if hook.get("hf", {}).get("file") and os.path.exists(hook.get("hf", {}).get("file", "")) else None
i_logo = add_input(hook["logo"]["file"]) if hook.get("logo", {}).get("file") and os.path.exists(hook.get("logo", {}).get("file", "")) else None
i_title = add_input(TITLE) if TITLE else None
i_pill = add_input(PILL) if PILL else None
inputs += ["-i", cap_layer]
i_cap = idx

fc = [f"color=white:s={W}x{H}:r={FPS}:d={dur_total:.3f}[bg]",
      "[0:v]setsar=1[v0]",
      f"[bg][v0]overlay=x=0:y='if(between(t,{body_t0:.3f},{body_t1:.3f}),{video_yoff},0)':shortest=1[base]"]
prev = "[base]"
for i, (cpath, t0, t1, geo, mask_off) in enumerate(card_specs):
    fc.append(f"[{i+1}:v]setpts=PTS-STARTPTS+{t0:.3f}/TB[cd{i}]")
    if geo:
        # Mittelpunkt in Design-Koordinaten -> ffmpeg rechnet die Ecke selbst
        # (overlay_w/h kennt die tatsaechliche Groesse nach dem Skalieren).
        # mask_off verschiebt auf den Masken-Mittelpunkt, sonst (0,0).
        gx = max(-0.5, min(1.5, float(geo.get("x", 0.5))))
        gy = max(-0.5, min(1.5, float(geo.get("y", 0.5))))
        ox = f"{gx * W + mask_off[0]:.0f}-overlay_w/2"
        oy = f"{gy * H + mask_off[1]:.0f}-overlay_h/2"
    else:
        ox, oy = str(card.get("x", -118)), str(card.get("y", 0))
    fc.append(f"{prev}[cd{i}]overlay=x='{ox}':y='{oy}':"
              f"enable='between(t,{t0:.3f},{t1:.3f})':eof_action=pass[b{i}]")
    prev = f"[b{i}]"
if i_hf is not None:
    hf = hook["hf"]
    fc.append(f"[{i_hf}:v]scale={hf.get('scale_w', 919)}:-1[hf]")
    fc.append(f"{prev}[hf]overlay=x={hf.get('x', 80)}:y={hf.get('y', 1215)}:enable='lte(t,{body_t0:.3f})'[hh]")
    prev = "[hh]"
if i_logo is not None:
    lg = hook["logo"]
    fc.append(f"[{i_logo}:v]scale={lg.get('scale_w', 460)}:-1[lg]")
    fc.append(f"{prev}[lg]overlay=x={lg.get('x', 310)}:y={lg.get('y', 1738)}:enable='lte(t,{body_t0:.3f})'[ll]")
    prev = "[ll]"
if i_title is not None:
    fc.append(f"{prev}[{i_title}:v]overlay=0:0:enable='lte(t,{float((lay.get('title') or {}).get('show_s', 2.33)):.2f})'[tt]")
    prev = "[tt]"
if i_pill is not None:
    from_end = float((lay.get("pill") or {}).get("from_end_s", 2.34))
    fc.append(f"{prev}[{i_pill}:v]overlay=0:0:enable='gte(t,{max(0, dur_total - from_end):.3f})'[pp]")
    prev = "[pp]"
fc.append(f"{prev}[{i_cap}:v]overlay=0:0:eof_action=pass,format=yuv420p[vout]")

final_tmp = os.path.join(tmpdir, "proxy_new.mp4")
# Export darf laenger rechnen: langsameres Preset, etwas feineres CRF und
# High-Profile-Ausgabe fuer Instagram/TikTok. Der Arbeits-Proxy bleibt schnell.
_crf = "16" if EXPORT else "17"
_preset = "slow" if EXPORT else "fast"
_extra = ["-profile:v", "high", "-level", "4.2", "-movflags", "+faststart",
          "-x264-params", "keyint=120:min-keyint=60"] if EXPORT else []
run(["ffmpeg", "-y", "-loglevel", "warning"] + inputs + [
    "-filter_complex", ";".join(fc), "-map", "[vout]", "-map", "0:a",
    "-c:v", "libx264", "-crf", _crf, "-preset", _preset, "-pix_fmt", "yuv420p",
    "-r", str(FPS)] + _extra + [
    "-c:a", "copy", "-t", f"{dur_total:.3f}", final_tmp], "Composite")

proxy = ZIEL or os.path.join(WORKDIR, "proxy.mp4")
os.makedirs(os.path.dirname(proxy), exist_ok=True)
replace_file(final_tmp, proxy)
print(f"[rebuild_sf] FERTIG: {os.path.basename(proxy)} ({probe_dur(proxy):.2f}s, "
      f"{FPS} fps) in {time.time()-_T0:.0f}s Renderzeit", flush=True)
if EXPORT:
    # Fertige Datei gleich im Finder/Explorer zeigen — der Nutzer laedt sie
    # von dort hoch. CUTTER_NO_REVEAL=1 (Tests, CI) laesst das Fenster zu.
    if os.environ.get("CUTTER_NO_REVEAL") != "1":
        open_path(proxy, reveal=True)
