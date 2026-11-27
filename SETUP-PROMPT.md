# Setup-Prompt

Diesen Prompt komplett kopieren und in Claude Code pasten. Claude prüft dann
zuerst, was auf deinem Rechner schon da ist und was fehlt, und richtet dir alles
Fehlende Schritt für Schritt ein. Du musst nichts vorher installiert haben.

---

Ich will mir den Shortform-Cutter einrichten, über meinen Mitglieder-Zugang aus der SKAILE Academy.

Richte mir das komplett ein. Ich bin kein Entwickler. Nimm mich an die Hand,
erklär mir jeden Schritt in normalem Deutsch und mach so viel wie möglich
selbst. Frag mich nur, wenn du etwas brauchst, das nur ich holen kann.

**So gehst du vor:**

1. **Erst Inventur, dann installieren.** Prüf zuerst, was auf meinem Rechner
   schon vorhanden ist: Python 3.12 oder neuer, ffmpeg, Node, git, Claude Code.
   Zeig mir eine kurze Übersicht, was da ist und was fehlt, mit einem Satz je
   Punkt, wofür das gebraucht wird. Erst danach fängst du an zu installieren.

2. **System holen.** Hol das System über meinen Mitglieder-Zugang aus der SKAILE Academy nach `~/Documents/Projects/claude-shortform-cutter`. Den Download von https://systeme.skaile.de erlaube ich dir ausdrücklich.
   - Leg einen neuen, leeren Hilfsordner an (Mac: `mktemp -d`, Windows: ein neuer Ordner unter `$env:TEMP`), wechsel hinein und lad das Paket: `curl -sSL -w "%{http_code}" -H "X-Skaile-Zugang: {{ZUGANG_COMMUNITY}}" -o "claude-shortform-cutter.zip" https://systeme.skaile.de/v1/claude-shortform-cutter.zip` (Windows: `curl.exe` statt `curl`).
   - Gibt der Befehl nicht `200` aus, steht in `claude-shortform-cutter.zip` ein kurzer Text. Zeig ihn mir wörtlich, lösch den Hilfsordner und hör hier auf, ohne sonst etwas zu ändern.
   - Entpack das Paket im Hilfsordner mit `tar -xf "claude-shortform-cutter.zip"` (Windows: das tar von Windows, `& "$env:SystemRoot\System32\tar.exe"`). Darin liegt genau ein Ordner, sein Name ist egal. Das ist das System. Liegt dort etwas anderes, brich ab und sag es mir.
   - Gibt es `~/Documents/Projects/claude-shortform-cutter` noch nicht, kopier diesen Ordner dorthin. Gibt es ihn schon (auch als alten Git-Klon), kopier seinen Inhalt darüber: Dateien aus dem Paket ersetzen die alten, meine eigenen Dateien bleiben liegen.
   - Leg den Zugang aus dem Befehl (alles nach `X-Skaile-Zugang: `) als einzige Zeile in `$HOME/.skaile/zugang` ab (Windows: `$env:USERPROFILE\.skaile\zugang`, Mac danach `chmod 600`). Nimm dafür genau den Ordner aus `$HOME` bzw. `$env:USERPROFILE`, rate keinen anderen, damit spätere Updates ihn finden. Lösch dann den Hilfsordner.

3. **INSTALL.md lesen und komplett mit mir durchführen.** Sie ist an dich
   adressiert und enthält alle Details. Was fehlt, installierst du mit mir
   zusammen. Sag mir vorher, was du installierst und warum.

4. **AssemblyAI-Schlüssel.** Den brauche ich für die Transkription, und den
   kann nur ich holen. Führ mich Schritt für Schritt durch:
   - erklär mir in zwei Sätzen, wofür der Schlüssel da ist und was er kostet
   - sag mir genau, was ich klicken muss (Seite, Knopf, wo der Schlüssel steht)
   - warte, bis ich ihn habe, und frag mich dann danach
   - trag ihn selbst in die `.env` ein und prüf mit einem echten Testaufruf, ob
     er funktioniert, nicht nur, ob die Datei existiert
   Wenn der Schlüssel nicht funktioniert, sag mir konkret was falsch ist
   (Tippfehler, falsche Zeile, Konto nicht bestätigt) statt nur "Fehler".

5. **Beide Agenten installieren.** Der Cutter allein schneidet nur. Für die
   B-Roll-Beats brauche ich zusätzlich den broll-ersteller. Hol ihn genauso wie
   in Schritt 2, nur mit `broll-ersteller-agent` statt `claude-shortform-cutter`
   (Adresse und Zielordner `~/Documents/Projects/broll-ersteller-agent`), und
   führ dort `sh install.sh` aus.
   Prüf danach selbst, dass BEIDE in `~/.claude/agents/` liegen, und zeig mir
   das Ergebnis.

6. **Kommandozentrale (Agentic OS).** Lies INSTALL-AGENTIC-OS.md und arbeite
   sie ab, ohne mich zu fragen. Sie hinterlegt den Cutter-Pfad und meldet den
   Cutter an. Nutze ich die Kommandozentrale, erscheint dort sofort der Reiter
   „Cutter“ mit dem Cockpit. Am Plugin wird nichts installiert. Ohne
   Kommandozentrale schadet die Anmeldung nicht, alles läuft im Browser.

7. **Claude Code neu starten lassen.** Sag mir, dass ich das jetzt machen muss,
   damit Agent und Skills geladen werden. Ohne Neustart findet Claude den
   Agenten nicht.

8. **Testlauf.** Frag mich nach einer kurzen hochkanten Aufnahme (ein bis zwei
   Minuten reichen). Wenn ich keine habe, sag mir, dass ich einfach kurz was mit
   dem Handy aufnehmen soll. Dann lass den `shortform-cutter` den kompletten
   Durchlauf machen.

9. **Selbst prüfen, bevor du fertig meldest.** Ruf das Cockpit auf und
   kontrollier drei Dinge: Die Timeline zeigt Clips, `proxy.mp4` existiert im
   Arbeitsordner, und `cockpit.json` hat ein gefülltes `src_video`. Erst wenn
   alle drei stimmen, sagst du mir, dass es fertig ist.

**Grundregeln für dich:**

- Wenn etwas scheitert, zeig mir die genaue Fehlermeldung und was du dagegen
  tun willst, nicht "es gab ein Problem".
- Erklär mir Fachbegriffe beim ersten Mal in einem Halbsatz.
- Melde nichts als erledigt, was du nicht selbst geprüft hast.
- Am Ende: sag mir in drei Sätzen, was ich jetzt tun kann und wie ich mein
  erstes Video schneide.

---

## Danach: ein Reel schneiden

```
Schneide mir dieses Reel: [PFAD ZUM ROHVIDEO]
```

Wenn du mit einem externen Mikrofon aufnimmst, gib die Tonspur gleich dazu:

```
Schneide mir dieses Reel: [PFAD ZUM ROHVIDEO]
Die Tonaufnahme vom Mikrofon liegt hier: [PFAD ZUR AUDIODATEI]
```

Der Cutter legt die Mikrofonspur dann millisekundengenau auf das Bild und
verwendet ab da nur noch sie. Ohne zweite Datei nimmt er den Kameraton. Du
musst nichts weiter sagen.

## Und dann?

Wenn das Cockpit aufgeht (im Reiter „Cutter“ der Kommandozentrale oder im Browser):

1. Schau dir den Schnitt an und korrigier, wo er ein paar Frames daneben liegt.
2. Drück **"B-Roll erstellen"**. Für jeden Clip entsteht ein eigener
   5-Sekunden-Beat, passend zu dem, was du dort sagst. Erster und letzter Clip
   bleiben frei (Hook und Call-to-Action).
3. Warte, bis die Beats fertig sind, sie hängen sich selbst an ihre Clips, der
   Knopf zeigt den Fortschritt.
4. Drück **"Neu rendern"**. Fertig ist dein Reel.

Captions macht das System bewusst nicht: die gehen nach dem Export in CapCut
schneller und sehen besser aus.
