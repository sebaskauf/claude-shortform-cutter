# INSTALL-AGENTIC-OS.md: Shortform-Cutter und Agentic OS

> **An Claude:** Diese Datei ist an dich adressiert. Lies sie ganz, bevor du
> etwas tust. Kurz: Am Agentic-OS-Plugin wird nichts geladen, gebaut,
> kopiert oder ersetzt. Das Cut-Cockpit läuft immer im Browser.

## Was gilt

- **Kommandozentrale (aktuelle Fassung, Kennung `agentic-os-claude`).** Sie
  hat keinen CUTTER-Reiter. Das Cut-Cockpit öffnet sich im Browser auf
  `127.0.0.1:8766`. Den Agenten `shortform-cutter` startet dein User dort
  über „Neuer Chat“, Gruppe „Agenten“.
- **Alte Terminal-Fassung (Kennung `agentic-os`).** Sie wird nicht mehr
  ausgeliefert. Lade sie nicht, bau sie nicht aus dem Quellcode und ersetz
  keine Datei in `.obsidian/plugins/agentic-os/` oder
  `.obsidian/plugins/agentic-os-claude/`. Hat dein User sie noch, zeigt ihr
  eingebauter CUTTER-Reiter einen Cutter nach Schritt 1. Empfiehl ihm
  trotzdem den Umstieg auf die Kommandozentrale (Prompt aus „System 2: Dein
  Agentic OS“ bzw. „Phase 4 · 3. Deine Kommandozentrale“).
- Lad nichts aus `github.com/sebaskauf/agentic-os/releases` herunter. Diese
  Datei braucht keinen Download.

## Schritt 1: Cutter-Pfad hinterlegen

Der alte CUTTER-Reiter liest genau eine Datei, `~/.claude-video-cutter-path`,
und zeigt genau einen Cutter. Der Shortform-Cutter legt seinen Pfad deshalb
immer in seiner eigenen Datei ab und trägt sich in die gemeinsame Datei nur
ein, wenn dort noch kein anderer Cutter steht (unter Windows in Git Bash
`pwd -W` statt `pwd`):

```bash
echo "$(pwd)" > ~/.claude-shortform-cutter-path
if [ -s ~/.claude-video-cutter-path ] && [ "$(cat ~/.claude-video-cutter-path)" != "$(pwd)" ]; then
  echo "BELEGT: ~/.claude-video-cutter-path zeigt auf $(cat ~/.claude-video-cutter-path)"
else
  echo "$(pwd)" > ~/.claude-video-cutter-path
fi
```

Meldet der Block `BELEGT`, steht dort schon der Longform-Cutter. Überschreib
die Datei nicht ungefragt. Nur wenn dein User ausdrücklich den
Shortform-Cutter im alten Reiter will: `echo "$(pwd)" > ~/.claude-video-cutter-path`.
In der Kommandozentrale spielt die Datei keine Rolle.

## Schritt 2: Deinem User sagen, wo er was findet

Sag ihm in höchstens drei Sätzen:

1. Das Cut-Cockpit öffnet sich nach jedem Schnitt im Browser
   (`127.0.0.1:8766`), auch wenn er in der Kommandozentrale arbeitet.
2. Einen Schnitt startet er in der Kommandozentrale über „Neuer Chat“ →
   Agent `shortform-cutter`, ohne Kommandozentrale in Claude Code.
3. Nur falls er noch die alte Terminal-Fassung hat: Nach einem Neuladen von
   Obsidian zeigt ihr CUTTER-Reiter den eingetragenen Cutter. Neue Funktionen
   kommen nur noch in die Kommandozentrale.

Mehr ist hier nicht zu tun.
