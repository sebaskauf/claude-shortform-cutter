# Installation — an Claude adressiert

Diese Datei ist an dich, Claude, gerichtet. Der Nutzer ist in der Regel kein
Entwickler. Führ ihn durch, erklär in normalem Deutsch, mach so viel wie möglich
selbst, und melde nichts als erledigt, was du nicht geprüft hast.

## Schritt 0 — Inventur, bevor du irgendetwas installierst

Prüf zuerst alles und zeig dem Nutzer eine Übersicht. Erst danach installierst
du.

```bash
python3 --version
python3.12 --version 2>/dev/null || echo "python3.12 nicht als eigener Befehl"
py -3.12 --version 2>/dev/null || true      # Windows: der Python-Starter
ffmpeg -version 2>/dev/null | head -1 || echo "ffmpeg FEHLT"
node --version 2>/dev/null || echo "node FEHLT"
git --version
```

Sag ihm zu jedem Punkt einen Satz, wofür es gebraucht wird:

| Baustein | wofür |
|---|---|
| Python 3.12+ | die Schnitt-Werkzeuge |
| ffmpeg | Video schneiden und rendern |
| Node | die B-Roll-Beats (HyperFrames) |
| git | das Repo holen und aktuell halten |

Was fehlt, installierst du zusammen mit ihm:

- **macOS:** `brew install python@3.12 ffmpeg node`
  (kein Homebrew? Dann zuerst: `/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"`)
- **Windows 10/11:** Claude Code nutzt für Befehle die Git Bash, darum ist
  **Git für Windows Pflicht**. Fehlendes installierst du mit winget:
  `winget install -e --id Python.Python.3.12` (nie das Python aus dem
  Microsoft Store; auf Laptops mit ARM-Prozessor, etwa Snapdragon, mit
  `--architecture x64`, weil es faster-whisper nicht für ARM gibt), `winget install -e --id Gyan.FFmpeg`,
  `winget install -e --id OpenJS.NodeJS.LTS`, `winget install -e --id Git.Git`.
  Danach ein NEUES Terminal öffnen und `ffmpeg -version` prüfen. Setzt winget
  den PATH für ffmpeg nicht, das Zip „essentials“ von
  https://www.gyan.dev/ffmpeg/builds/ nach `C:\ffmpeg` entpacken (dann liegt
  `C:\ffmpeg\bin\ffmpeg.exe` da, das Cockpit findet es dort auch ohne PATH).
  Blockiert die Windows-Sicherheit (Smart App Control) ffmpeg, nimm genau
  diesen Build von gyan.dev und schalte die Sicherheitsfunktion nicht aus.
  Erwartung ehrlich setzen: Gerendert wird mit libx264 statt mit der
  Apple-Hardware, das dauert spürbar länger. Das Cockpit läuft unter Windows
  komplett, auch die Claude-Spalte (über `pywinpty`, kommt mit
  `requirements.txt`). Nur das Weiterlaufen einer Claude-Sitzung über einen
  Projektwechsel hinaus gibt es dort nicht (dafür bräuchte es tmux).
- **Debian/Ubuntu:** `sudo apt update && sudo apt install python3.12 python3.12-venv ffmpeg nodejs git`
  (Linux ist ungetestet, sag das ehrlich.)

Sag vorher, was du installierst und wie lange es ungefähr dauert. Homebrew beim
ersten Mal kann zehn Minuten brauchen — das soll ihn nicht erschrecken.

## Schritt 1 — Python-Umgebung

Im Repo-Ordner:

```bash
python3.12 -m venv .venv312
.venv312/bin/pip install --upgrade pip
.venv312/bin/pip install -r requirements.txt
```

Unter Windows (Git Bash) liegen die Programme der Umgebung in `Scripts/`
statt `bin/`. `Activate.ps1` nie aufrufen (die Execution Policy blockt es),
immer direkt die Python der Umgebung:

```bash
py -3.12 -m venv .venv312 || python -m venv .venv312
.venv312/Scripts/python -m pip install --upgrade pip
.venv312/Scripts/python -m pip install -r requirements.txt
```

Danach **prüfen, nicht annehmen**:

```bash
.venv312/bin/python -c "import numpy, soundfile, PIL, rapidfuzz, cv2; print('ok')"
# Windows:
.venv312/Scripts/python -c "import numpy, soundfile, PIL, rapidfuzz, cv2, winpty; print('ok')"
```

In allen Skills und Befehlen gilt unter Windows `.venv312/Scripts/python`
statt `.venv312/bin/python`.

Kommt kein `ok`, ist die Installation fehlgeschlagen. Zeig die Ausgabe und
behebe es, bevor du weitermachst.

## Schritt 2 — AssemblyAI-Schlüssel

Das ist der einzige Schritt, den nur der Nutzer machen kann. Führ ihn wirklich
durch, statt nur einen Link zu nennen.

**Sag ihm zuerst das hier:**

> Für die Transkription braucht das System einen Zugang zu AssemblyAI — das ist
> der Dienst, der aus deinem Video den Text macht, inklusive der Versprecher.
> Ohne die kann das System nicht erkennen, wo du dich verhaspelt und neu
> angesetzt hast. Das Konto ist kostenlos und bringt ein Startguthaben mit, mit
> dem du erstmal ohne Kreditkarte loslegen kannst. Ein Video von zehn Minuten
> kostet davon nur Cent-Beträge.

**Dann führ ihn Klick für Klick:**

1. Geh auf **assemblyai.com** und klick oben rechts auf **Sign Up**.
2. Registrier dich mit E-Mail oder Google-Konto.
3. Nach der Anmeldung landest du im Dashboard. Dort steht gleich oben
   **"Your API key"** mit einer langen Zeichenfolge daneben.
4. Klick auf das Kopier-Symbol daneben.
5. Sag mir Bescheid, wenn du ihn hast.

**Warte hier wirklich, bis er antwortet.** Mach nicht weiter, während er noch
sucht.

Wenn er den Schlüssel hat, trag ihn selbst ein:

```bash
cp .env.example .env
```

Dann in der `.env` die Zeile `AAI_KEY=` um seinen Schlüssel ergänzen — der
Feldname muss exakt `AAI_KEY` heißen, so sucht ihn der Code.

**Und prüf ihn mit einem echten Aufruf**, nicht nur ob die Datei existiert:

```bash
curl -s -H "authorization: <SCHLÜSSEL>" https://api.assemblyai.com/v2/transcript?limit=1 | head -c 200
```

Kommt eine JSON-Antwort zurück, stimmt der Schlüssel. Kommt `{"error":...}`
oder `Unauthorized`, sag konkret was los ist:

- **Unauthorized / invalid** → Der Schlüssel ist falsch kopiert. Häufig ist ein
  Leerzeichen am Anfang oder Ende mit drin. Lass ihn nochmal kopieren.
- **Nichts kommt zurück** → keine Internetverbindung oder Tippfehler in der URL.
- **Konto nicht bestätigt** → Er muss erst die Bestätigungsmail anklicken.

## Schritt 3 — Agent installieren

```bash
mkdir -p ~/.claude/agents
cp agent/shortform-cutter.md ~/.claude/agents/
```

Öffne die kopierte Datei danach und ersetz jede Erwähnung von `scripts/` durch
den **absoluten Pfad** dieses Repos, damit der Agent seine Werkzeuge findet.
Beispiel: `scripts/audio_sync.py` wird zu
`/Users/<name>/Documents/Projects/claude-shortform-cutter/scripts/audio_sync.py`
(Windows: `C:/Users/<name>/Documents/Projects/claude-shortform-cutter/scripts/audio_sync.py`).

## Schritt 4 — Skills installieren

```bash
mkdir -p ~/.claude/skills
cp -r skills/* ~/.claude/skills/
```

## Schritt 5 — Den broll-ersteller mitinstallieren

Ohne ihn läuft der Schnitt vollständig, aber es entstehen keine B-Roll-Beats.

```bash
# Nur mit deinem Mitglieder-Zugang aus der SKAILE Academy (steht im Setup-Prompt):
mkdir -p ~/Documents/Projects/broll-ersteller-agent && cd ~/Documents/Projects/broll-ersteller-agent
curl -sSL -w "%{http_code}\n" -H "X-Skaile-Zugang: $(cat ~/.skaile/zugang)" -o paket.zip https://systeme.skaile.de/v1/broll-ersteller-agent.zip
tar -xf paket.zip --strip-components=1 && rm paket.zip
sh install.sh
```

Prüf danach selbst und zeig dem Nutzer das Ergebnis:

```bash
ls ~/.claude/agents/ | grep -E "shortform-cutter|broll-ersteller"
```

Beide Namen müssen erscheinen.

⚠️ **Wichtig für später:** Der Cutter beauftragt den broll-ersteller über
`claude -p --agent broll-ersteller`. Setz dabei **niemals** `--permission-mode`.
Der Agent bringt seinen eigenen mit. Ein überschriebener Modus nimmt ihm die
Rechte, Programme auszuführen — er wartet dann unbeaufsichtigt ewig auf eine
Freigabe, die niemand geben kann, und sieht dabei aus, als würde er arbeiten.

## Schritt 6 — Claude Code neu starten

Agent und Skills werden beim Start geladen. Sag dem Nutzer ausdrücklich, dass er
Claude Code jetzt einmal beenden und neu öffnen muss. Ohne Neustart findet
Claude den Agenten nicht, und ihr sucht beide an der falschen Stelle.

## Schritt 7 — Testlauf

Frag nach einer kurzen hochkanten Aufnahme (ein bis zwei Minuten). Hat er keine,
sag ihm, er soll einfach kurz etwas mit dem Handy aufnehmen — Inhalt egal.

Lass dann den `shortform-cutter` den kompletten Durchlauf machen.

**Fertig ist es erst, wenn du diese drei Dinge selbst geprüft hast:**

1. Das Cockpit geht im Browser auf **und die Timeline zeigt Clips**
2. `proxy.mp4` existiert im Arbeitsordner
3. `cockpit.json` hat ein gefülltes `src_video`

Genau diese drei fehlten in einem echten Lauf und machten das Ergebnis
unbenutzbar, obwohl der Agent "Cockpit läuft" gemeldet hatte. Prüf sie, bevor du
etwas meldest.

## Zum Schluss

Sag dem Nutzer in drei Sätzen, was er jetzt tun kann:

> Dein Setup steht. Um ein Video zu schneiden, sagst du mir einfach: "Schneide
> mir dieses Reel: <Pfad zur Datei>". Wenn du mit einem externen Mikrofon
> aufnimmst, gib die Tonspur gleich mit dazu.

## Bekannte Stolpersteine

**Das Cockpit zeigt keine Clips.** Schau in die Statuszeile unten im Cockpit.
Ein Typfehler in `cockpit_overrides.json` (etwa `"broll": {}` statt `[]`) bricht
das Zeichnen der Timeline ab, bevor der erste Clip entsteht — sichtbar nur dort,
nicht in der Browser-Konsole.

**Die Overlay-Vorschau bleibt aus.** Dann wurde der Server ohne Quellvideo
gestartet. Es gehört als fünftes Argument dazu.

**Änderungen am Cockpit wirken nicht.** Ein laufender Server hat den alten Code
im Speicher. Beende ihn wirklich und prüf, dass kein zweiter weiterläuft:
`pgrep -f cockpit_server` (Windows: `netstat -ano | findstr :8766`, dann
`taskkill //PID <pid> //F` in der Git Bash).

**Der Schnitt klingt an vielen Nähten hart.** Erster Verdacht ist die
Sprech-Schwelle bei externem Mikrofon — siehe Gesetz 13 im Agent-File.
