#!/usr/bin/env python3
"""Beleg-Check fuer Dirigent-Laufdateien (seit 09.12.2026, nach Codex-Review ueberarbeitet).

Zweck: "fertig" meldet nicht mehr die Session aus dem Gedaechtnis, sondern
dieses Skript. Jeder Planschritt traegt einen Pruefbefehl, das Skript fuehrt
alle aus und vergleicht mit der Erwartung.

Format in der Laufdatei (Codeblock am Zeilenanfang, Info-String "belege",
geschlossen von einer Zeile, die nur ``` enthaelt):

    ```belege
    # Kommentarzeilen und Leerzeilen sind erlaubt
    B1 [= 0] cat dist/index.html | grep -c '"'
    B2 [exit 0] python3 werkzeuge/stand-check/stand_check.py kunde-x
    B3 [enthaelt BEFUND: sauber] python3 ... 2>&1
    B4 [>= 17] ls dist/*.html | wc -l
    ```

Erwartungen:
    exit N        Exit-Code des Befehls ist N (N unter 126)
    = X           Ausgabe (stdout, ohne Rand-Leerraum) ist genau X
                  (ist X eine Zahl, wird exakt als Dezimalzahl verglichen)
    >= N, <= N    Ausgabe ist eine Zahl und erfuellt den Vergleich
    enthaelt X    Ausgabe enthaelt X

Strenge Regeln gegen falsches Gruen (Codex-Review 09.12.2026):
    - bash laeuft mit pipefail: scheitert ein Glied der Pipe, zaehlt das.
    - Jede Ausgabe auf stderr macht den Beleg NICHT GEMESSEN. Wer stderr
      braucht, leitet bewusst um (2>&1). Nie 2>/dev/null: das versteckt
      genau die Fehler, die dieser Check fangen soll.
    - Ausgabe-Erwartungen (=, >=, <=, enthaelt) gelten nur bei Exit 0.
      Einzige Ausnahme: Exit 1 mit Ausgabe 0 (so endet grep -c ohne Treffer).
    - Exit 126 und hoeher (Befehl nicht ausfuehrbar, unbekannt, Signal)
      ist immer NICHT GEMESSEN, auch wenn die Erwartung genau das nennt.
    - Nach jedem Befehl wird seine ganze Prozessgruppe beendet, auch nach
      einem Zeitlimit (keine weiterlaufenden Kindprozesse).

Status je Beleg:
    BELEGT          Erwartung erfuellt
    NICHT BELEGT    Befehl lief sauber, Erwartung nicht erfuellt
    NICHT GEMESSEN  Befehl lief nicht sauber oder Zeile unlesbar. Nie ein Gruen.

Gesamt-Exit: 1 wenn ein Beleg NICHT BELEGT ist, sonst 2 wenn einer NICHT
GEMESSEN ist, gar keiner gefunden wurde oder das Zurueckschreiben scheitert,
sonst 0. Die Schlusszeile BELEG-STAND kommt erst, wenn auch das Schreiben
geklappt hat.

Grenze: GRUEN heisst nur "alle erkannten Belege erfuellen ihre Erwartung".
Ob jeder Planschritt ueberhaupt einen Beleg hat, prueft das Skript nicht.
Das prueft die Session an der Plantabelle (Spalte "Beleg (Befehl)").

Die Befehle laufen per bash im Wurzelordner (Elternordner von
.planning/, Standard: aktueller Ordner). Sie stammen aus der eigenen Laufdatei und haben damit dasselbe
Vertrauen wie ein Befehl, den die Session selbst ausfuehrt. Deshalb nimmt das
Skript nur Dateien DIRIGENT-LAUF-*.md direkt in <wurzel>/.planning/, keine
Symlinks.

Aufruf:
    python3 beleg_check.py .planning/DIRIGENT-LAUF-....md
    ... --schreiben     Ergebnis-Tabelle in die Laufdatei (Block zwischen den
                        eigenen Zeilen <!-- beleg-stand:anfang --> und
                        <!-- beleg-stand:ende -->, sonst ans Ende)
    ... --wurzel ORDNER Wurzelordner, falls nicht der aktuelle Ordner
    ... --timeout 600   Zeitlimit je Befehl in Sekunden (Standard 600)
    python3 beleg_check.py --selbsttest
"""

import datetime
import decimal
import os
import re
import signal
import subprocess
import sys
import tempfile

ZEITLIMIT_STANDARD = 600
ANFANG = "<!-- beleg-stand:anfang -->"
ENDE = "<!-- beleg-stand:ende -->"
ZEILE_RE = re.compile(r"^(B\d+)\s+\[([^\]]+)\]\s+(\S.*)$")
ZAHL_RE = re.compile(r"^-?\d+(\.\d+)?$")
ZAUN_RE = re.compile(r"^(`{3,}|~{3,})(.*)$")

BELEGT, NICHT_BELEGT, NICHT_GEMESSEN = "BELEGT", "NICHT BELEGT", "NICHT GEMESSEN"


def pruefe_pfad(pfad, wurzel):
    """Gibt den aufgeloesten Pfad zurueck oder wirft ValueError."""
    if os.path.islink(pfad):
        raise ValueError("Laufdatei ist ein Symlink: %s" % pfad)
    echt = os.path.realpath(pfad)
    planung = os.path.join(os.path.realpath(wurzel), ".planning")
    if os.path.dirname(echt) != planung:
        raise ValueError("Laufdatei liegt nicht direkt in %s: %s" % (planung, echt))
    name = os.path.basename(echt)
    if not re.fullmatch(r"DIRIGENT-LAUF-[A-Za-z0-9._-]+\.md", name):
        raise ValueError("Dateiname passt nicht zu DIRIGENT-LAUF-*.md: %s" % name)
    if not os.path.isfile(echt):
        raise ValueError("Laufdatei fehlt: %s" % echt)
    return echt


def lies_belege(text):
    """Liefert (belege, fehler). belege: Liste (id, erwartung, befehl).
    fehler: Liste (name, grund) fuer unlesbare oder doppelte Zeilen.
    Andere Codebloecke werden mitverfolgt, damit ein belege-Block als Beispiel
    in einem aeusseren Block nicht ausgefuehrt wird. Nur '\\n' trennt Zeilen,
    damit U+2028 in einem Befehl ihn nicht zerteilt."""
    belege, fehler, gesehen = [], [], set()
    zustand, fremd, start = None, None, 0
    for nr, zeile in enumerate(text.split("\n"), 1):
        zeile = zeile.rstrip("\r")
        zaun = ZAUN_RE.match(zeile)
        if zustand == "belege":
            if zeile.rstrip() == "```":
                zustand = None
                continue
            if zaun:
                fehler.append(("Zeile %d" % nr, "Zaun im belege-Block, nur ``` allein schliesst: %s" % zeile[:40]))
                continue
            inhalt = zeile.strip()
            if not inhalt or inhalt.startswith("#"):
                continue
            m = ZEILE_RE.match(inhalt)
            if not m:
                fehler.append(("Zeile %d" % nr, "unlesbar: %s" % inhalt[:80]))
                continue
            bid, erw, befehl = m.group(1), m.group(2).strip(), m.group(3).strip()
            if bid in gesehen:
                fehler.append(("%s (Zeile %d)" % (bid, nr), "ID doppelt, Zeile nicht ausgefuehrt"))
                continue
            gesehen.add(bid)
            belege.append((bid, erw, befehl))
        elif zustand == "fremd":
            if zaun and zaun.group(1)[0] == fremd[0] and len(zaun.group(1)) >= fremd[1] \
                    and not zaun.group(2).strip():
                zustand = None
        elif zaun:
            start = nr
            if zaun.group(1) == "```" and zaun.group(2).strip() == "belege":
                zustand = "belege"
            else:
                zustand, fremd = "fremd", (zaun.group(1)[0], len(zaun.group(1)))
    if zustand == "belege":
        fehler.append(("Block", "belege-Block ab Zeile %d ohne schliessendes ```" % start))
    elif zustand == "fremd":
        fehler.append(("Block", "Codeblock ab Zeile %d nie geschlossen, Belege danach waeren unsichtbar" % start))
    return belege, fehler


def als_zahl(s):
    s = s.strip()
    if not ZAHL_RE.match(s):
        return None
    return decimal.Decimal(s)


def bewerte(erwartung, rc, ausgabe):
    """Gibt (status, grund) zurueck. rc ist hier immer ein sauberer Exit (< 126)."""
    aus = ausgabe.strip()
    m = re.fullmatch(r"exit\s+(-?\d+)", erwartung)
    if m:
        soll = int(m.group(1))
        return (BELEGT, "") if rc == soll else (NICHT_BELEGT, "Exit %d statt %d" % (rc, soll))
    # Ausgabe-Erwartungen: nur bei Exit 0, oder Exit 1 mit Ausgabe 0 (grep -c ohne Treffer)
    if rc != 0 and not (rc == 1 and als_zahl(aus) == 0):
        return NICHT_GEMESSEN, "Exit %d bei Ausgabe-Erwartung, Ausgabe zaehlt nicht" % rc
    m = re.fullmatch(r"(>=|<=)\s*(-?\d+(?:\.\d+)?)", erwartung)
    if m:
        ist = als_zahl(aus)
        if ist is None:
            return NICHT_GEMESSEN, "Zahl erwartet, Ausgabe war %r" % aus[:60]
        soll = decimal.Decimal(m.group(2))
        ok = ist >= soll if m.group(1) == ">=" else ist <= soll
        return (BELEGT, "") if ok else (NICHT_BELEGT, "%s %s nicht erfuellt" % (aus, erwartung))
    m = re.fullmatch(r"=\s*(.+)", erwartung)
    if m:
        soll = m.group(1).strip()
        if als_zahl(soll) is not None:
            ist = als_zahl(aus)
            if ist is None:
                return NICHT_GEMESSEN, "Zahl erwartet, Ausgabe war %r" % aus[:60]
            ok = ist == als_zahl(soll)
        else:
            ok = aus == soll
        return (BELEGT, "") if ok else (NICHT_BELEGT, "Ausgabe %r statt %r" % (aus[:60], soll))
    m = re.fullmatch(r"enthaelt\s+(.+)", erwartung)
    if m:
        soll = m.group(1).strip()
        return (BELEGT, "") if soll in ausgabe else (NICHT_BELEGT, "%r fehlt in der Ausgabe" % soll)
    return NICHT_GEMESSEN, "Erwartung unbekannt: %r" % erwartung


def _gruppe_beenden(pid):
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def fuehre_aus(befehl, wurzel, zeitlimit):
    """Gibt (rc, stdout, stderr) zurueck, rc None bei Zeitlimit.
    Eigene Prozessgruppe, die danach immer ganz beendet wird."""
    p = subprocess.Popen(["bash", "-o", "pipefail", "-c", befehl], cwd=wurzel,
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, errors="replace", start_new_session=True)
    try:
        aus, err = p.communicate(timeout=zeitlimit)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        _gruppe_beenden(p.pid)
        aus, err = p.communicate()
        rc = None
    _gruppe_beenden(p.pid)
    return rc, aus, err


def pruefe(text, wurzel, zeitlimit):
    belege, fehler = lies_belege(text)
    ergebnisse = []
    for name, grund in fehler:
        ergebnisse.append((name, "", NICHT_GEMESSEN, grund, 0.0))
    for bid, erw, befehl in belege:
        t0 = datetime.datetime.now()
        rc, aus, err = fuehre_aus(befehl, wurzel, zeitlimit)
        dauer = (datetime.datetime.now() - t0).total_seconds()
        if rc is None:
            status, grund = NICHT_GEMESSEN, "Zeitlimit %d s ueberschritten" % zeitlimit
        elif rc >= 126 or rc < 0:
            status, grund = NICHT_GEMESSEN, "Befehl nicht ausfuehrbar oder abgebrochen (Exit %d): %s" % (
                rc, err.strip()[:80])
        elif err.strip():
            status, grund = NICHT_GEMESSEN, "Fehlerausgabe: %s" % err.strip()[:80]
        else:
            status, grund = bewerte(erw, rc, aus)
        ergebnisse.append((bid, erw, status, grund, dauer))
    return ergebnisse


def gesamt(ergebnisse):
    if not ergebnisse:
        return 2, "BELEG-STAND: NICHT GEMESSEN (kein belege-Block oder keine Belege gefunden)"
    stati = [e[2] for e in ergebnisse]
    n_ok = stati.count(BELEGT)
    kopf = "%d von %d belegt" % (n_ok, len(stati))
    if NICHT_BELEGT in stati:
        return 1, "BELEG-STAND: ROT (%s)" % kopf
    if NICHT_GEMESSEN in stati:
        return 2, "BELEG-STAND: NICHT GEMESSEN (%s, das ist kein Gruen)" % kopf
    return 0, "BELEG-STAND: GRUEN (%s)" % kopf


def tabelle(ergebnisse, schluss):
    zeit = datetime.datetime.now().strftime("%d.%m.%Y %H:%M")
    z = ["Stand vom Skript `beleg_check.py`, %s. Nicht von Hand aendern." % zeit, "",
         "| Beleg | Erwartung | Status | Grund | Dauer |", "|---|---|---|---|---|"]
    for bid, erw, status, grund, dauer in ergebnisse:
        grund = grund.replace("|", "/").replace("\n", " ")
        z.append("| %s | %s | %s | %s | %.0f s |" % (bid, erw.replace("|", "/"), status, grund, dauer))
    z += ["", "**%s**" % schluss]
    return "\n".join(z)


def schreibe_stand(pfad, gelesen, block):
    """Schreibt den Stand-Block. Wirft ValueError oder OSError, nie still."""
    with open(pfad, encoding="utf-8", newline="") as f:
        jetzt = f.read()
    if jetzt != gelesen:
        raise ValueError("Laufdatei wurde waehrend der Pruefung geaendert, nichts geschrieben. Neu laufen lassen.")
    zeilen = gelesen.split("\n")
    anf = [i for i, z in enumerate(zeilen) if z.strip() == ANFANG]
    end = [i for i, z in enumerate(zeilen) if z.strip() == ENDE]
    neu_block = [ANFANG] + block.split("\n") + [ENDE]
    if not anf and not end:
        neu = gelesen.rstrip("\n") + "\n\n## Beleg-Stand\n" + "\n".join(neu_block) + "\n"
    elif len(anf) == 1 and len(end) == 1 and anf[0] < end[0]:
        dazwischen = zeilen[anf[0]:end[0] + 1]
        if any(ZAUN_RE.match(z.rstrip("\r")) for z in dazwischen):
            raise ValueError("Zwischen den beleg-stand-Markierungen steht ein Codeblock, nichts geschrieben")
        neu = "\n".join(zeilen[:anf[0]] + neu_block + zeilen[end[0] + 1:])
    else:
        raise ValueError("beleg-stand-Markierungen nicht genau ein Paar (Anfang %d, Ende %d), nichts geschrieben"
                         % (len(anf), len(end)))
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(pfad), prefix=".beleg-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(neu)
        os.replace(tmp, pfad)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)  # eigene, gerade angelegte Hilfsdatei
        raise


def lauf(pfad, wurzel, zeitlimit, schreiben):
    echt = pruefe_pfad(pfad, wurzel)
    with open(echt, encoding="utf-8", newline="") as f:
        text = f.read()
    ergebnisse = pruefe(text, os.path.realpath(wurzel), zeitlimit)
    code, schluss = gesamt(ergebnisse)
    for bid, erw, status, grund, dauer in ergebnisse:
        print("  %-15s %-4s [%s] %s" % (status, bid, erw, grund))
    if schreiben:
        try:
            schreibe_stand(echt, text, tabelle(ergebnisse, schluss))
        except (ValueError, OSError) as e:
            print("BELEG-STAND: NICHT GEMESSEN (Zurueckschreiben gescheitert: %s)" % e)
            return 2
        print("Geschrieben in %s" % echt)
    print(schluss)
    return code


def selbsttest():
    fehler, n = [], 0

    def soll(name, bedingung):
        nonlocal n
        n += 1
        if not bedingung:
            fehler.append(name)
            print("FEHLER: %s" % name)

    def still(fn, *a):
        import io
        import contextlib
        puffer = io.StringIO()
        with contextlib.redirect_stdout(puffer):
            try:
                rc = fn(*a)
            except Exception as e:  # Absturz ist ein Pruef-Fehler, kein Durchlauf
                rc = "Absturz %r" % e
        return rc, puffer.getvalue()

    def status(text, wurzel, zeitlimit=2):
        try:
            return {e[0]: e for e in pruefe(text, wurzel, zeitlimit)}
        except Exception as e:
            soll("pruefe() stuerzt ab: %r" % e, False)
            return {}

    with tempfile.TemporaryDirectory() as wurzel:
        planung = os.path.join(wurzel, ".planning")
        os.mkdir(planung)
        trenner = " "
        pidfile = os.path.join(wurzel, "pid")
        pidfile2 = os.path.join(wurzel, "pid2")
        inhalt = "\n".join([
            "# Test", "", "```belege", "# Kommentar", "",
            "B1 [= 0] printf 0",
            "B2 [= 0] printf 3",
            "B3 [>= 2] echo 5",
            "B4 [<= 2] echo 5",
            "B5 [exit 0] true",
            "B6 [exit 0] false",
            "B7 [= 0] grep -c x /gibt/es/nicht/datei",
            "B8 [enthaelt sauber] echo 'BEFUND: sauber'",
            "B9 [exit 0] sleep 5",
            "B10 [exit 0] befehl_den_es_nicht_gibt_xyz",
            "das ist keine Belegzeile",
            "B1 [exit 0] true",
            "B11 [= 2] printf 'a\\nb\\n' | wc -l",
            "B12 [enthaelt a%sb] printf 'a%sb'" % (trenner, trenner),
            "B13 [= gleich] echo gleich",
            "B14 [= 1.5] echo 1.50",
            "B15 [exit 1] false",
            "B16 [irgendwas 3] true",
            "B17 [>= 5] echo 5",
            "B18 [<= 5] echo 5",
            "B19 [= gleich] echo ungleich",
            "B20 [>= 1] echo abc",
            # Codex-Review 09.12.2026, je Fund ein Fall
            "B21 [exit 0] befehl_den_es_nicht_gibt_xyz | wc -l",
            "B22 [= 0] cat /gibt/es/nicht/datei | grep -c x",
            "B23 [enthaelt sauber] echo sauber; exit 2",
            "B24 [= 9007199254740992] printf 9007199254740993",
            "B25 [<= 9007199254740992] printf 9007199254740993",
            "B26 [exit 127] befehl_den_es_nicht_gibt_xyz",
            "B27 [exit 0] echo nur-stderr >&2",
            "B28 [= 0] printf 'a\\n' | grep -c x",
            "B29 [exit 0] sleep 30 & echo $! > %s; wait" % pidfile,
            "B30 [= 0.000000000000000000000000000000000000001] echo 0",
            # Mutanten-Runde: je Schutzschicht ein Fall, den nur sie faengt
            "B32 [exit 0] false | true",
            "B33 [enthaelt sauber] echo sauber; exit 1",
            "B34 [exit 0] exit 130",
            "B35 [exit 0] sleep 30 >/dev/null 2>&1 & echo $! > %s" % pidfile2,
            "```oops",
            "B31 [exit 0] false",
            "```",
            "> ```belege", "> B90 [exit 0] true", "> ```",
            "   ```belege", "B92 [exit 0] true", "   ```",
            "````markdown", "```belege", "B93 [exit 0] true", "```", "````",
            "```python", "B91 [exit 0] true", "```",
        ]) + "\n"
        erg = status(inhalt, wurzel)
        erwartet = {
            "B1": BELEGT, "B2": NICHT_BELEGT, "B3": BELEGT, "B4": NICHT_BELEGT,
            "B5": BELEGT, "B6": NICHT_BELEGT, "B7": NICHT_GEMESSEN, "B8": BELEGT,
            "B9": NICHT_GEMESSEN, "B10": NICHT_GEMESSEN, "B11": BELEGT, "B12": BELEGT,
            "B13": BELEGT, "B14": BELEGT, "B15": BELEGT, "B16": NICHT_GEMESSEN,
            "B17": BELEGT, "B18": BELEGT, "B19": NICHT_BELEGT, "B20": NICHT_GEMESSEN,
            "B21": NICHT_GEMESSEN, "B22": NICHT_GEMESSEN, "B23": NICHT_GEMESSEN,
            "B24": NICHT_BELEGT, "B25": NICHT_BELEGT, "B26": NICHT_GEMESSEN,
            "B27": NICHT_GEMESSEN, "B28": BELEGT, "B29": NICHT_GEMESSEN,
            "B30": NICHT_BELEGT, "B31": NICHT_BELEGT, "B32": NICHT_BELEGT,
            "B33": NICHT_GEMESSEN, "B34": NICHT_GEMESSEN, "B35": BELEGT,
        }
        for bid, st in erwartet.items():
            ist = erg.get(bid, (0, 0, "fehlt"))[2]
            soll("%s erwartet %s, ist %s" % (bid, st, ist), ist == st)
        soll("unlesbare Zeile gemeldet", any(k.startswith("Zeile") for k in erg))
        soll("doppelte ID gemeldet", any("(Zeile" in k for k in erg if k.startswith("B1 ")))
        soll("Zaun ```oops im Block gemeldet und Block laeuft weiter", "B31" in erg and
             sum(1 for k in erg if k.startswith("Zeile")) >= 2)
        soll("Zitat, eingerueckt, aeusserer Beispielblock und python-Block nicht gelesen",
             not any(b in erg for b in ("B90", "B91", "B92", "B93")))
        def lebt_noch(datei_mit_pid):
            try:
                with open(datei_mit_pid) as f:
                    kind = int(f.read().strip())
            except (OSError, ValueError):
                return None
            try:
                os.kill(kind, 0)
            except ProcessLookupError:
                return False
            os.kill(kind, signal.SIGKILL)
            return True
        soll("Kindprozess nach Zeitlimit beendet", lebt_noch(pidfile) is False)
        soll("Zeitlimit wartet nicht auf Kinder (B29 unter 10 s)", erg.get("B29", (0, 0, 0, 0, 99))[4] < 10)
        soll("Hintergrundprozess nach normalem Ende beendet", lebt_noch(pidfile2) is False)

        code, _ = gesamt(list(erg.values()))
        soll("Gesamt ROT bei NICHT BELEGT (Exit 1)", code == 1)
        code, _ = gesamt([("B1", "exit 0", BELEGT, "", 0), ("B2", "exit 0", NICHT_GEMESSEN, "x", 0)])
        soll("Gesamt NICHT GEMESSEN ohne ROT (Exit 2)", code == 2)
        code, _ = gesamt([("B1", "exit 0", BELEGT, "", 0)])
        soll("Gesamt GRUEN nur bei allen belegt (Exit 0)", code == 0)
        code, _ = gesamt(pruefe("kein Block hier\n", wurzel, 1))
        soll("ohne Belege NICHT GEMESSEN (Exit 2)", code == 2)
        code, _ = gesamt(pruefe("```belege\nB1 [exit 0] true\n", wurzel, 1))
        soll("offener belege-Block ist NICHT GEMESSEN", code == 2)
        code, _ = gesamt(pruefe("```belege\nB1 [exit 0] true\n```\n```python\nx\n", wurzel, 1))
        soll("offener fremder Block danach ist NICHT GEMESSEN", code == 2)

        def datei(name, text):
            pfad = os.path.join(planung, "DIRIGENT-LAUF-%s.md" % name)
            with open(pfad, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            return pfad

        def lies(pfad):
            with open(pfad, encoding="utf-8", newline="") as f:
                return f.read()

        # Rueckschreiben: zweimal schreiben ergibt genau einen Block, Rest bleibt
        vorspann = "# Klein\r\nZeile mit CRLF\r\n\n```belege\nB1 [exit 0] true\n```\n"
        klein = datei("klein", vorspann)
        still(lauf, klein, wurzel, 5, True)
        still(lauf, klein, wurzel, 5, True)
        nach = lies(klein)
        soll("genau ein Stand-Block nach zwei Laeufen", nach.count(ANFANG) == 1 and nach.count(ENDE) == 1)
        soll("Text vor dem Block unveraendert (inkl. CRLF)", nach.startswith(vorspann.rstrip("\n")))
        soll("Stand-Block meldet GRUEN", "BELEG-STAND: GRUEN" in nach)
        soll("keine Hilfsdatei liegen geblieben", not [x for x in os.listdir(planung) if x.startswith(".beleg-")])

        # Fund 7: kaputte Markierung, kein GRUEN vor dem Scheitern, Exit 2
        p7 = datei("sieben", "```belege\nB1 [exit 0] true\n```\n" + ANFANG + "\n")
        rc, aus = still(lauf, p7, wurzel, 5, True)
        soll("Fund 7: Exit 2 bei kaputter Markierung (ist %r)" % rc, rc == 2)
        soll("Fund 7: kein GRUEN ausgegeben", "GRUEN" not in aus)
        soll("Fund 7: Datei unveraendert", lies(p7).count(ANFANG) == 1 and ENDE not in lies(p7))

        # Fund 8: Markierungen nur im Fliesstext, belege-Block bleibt; doppeltes Paar abgelehnt
        t8 = "Start: `%s`\n```belege\nB1 [exit 0] true\n```\nEnde: `%s`\n" % (ANFANG, ENDE)
        p8 = datei("acht", t8)
        rc, _ = still(lauf, p8, wurzel, 5, True)
        soll("Fund 8: belege-Block nach Schreiben noch da", "```belege\nB1 [exit 0] true\n```" in lies(p8))
        t8d = "Start: `%s`\nText dazwischen\nEnde: `%s`\n```belege\nB1 [exit 0] true\n```\n" % (ANFANG, ENDE)
        p8d = datei("achtd", t8d)
        rc, _ = still(lauf, p8d, wurzel, 5, True)
        soll("Fund 8: Fliesstext mit Markierungen bleibt stehen und Stand wird angehaengt",
             rc == 0 and lies(p8d).startswith(t8d) and "BELEG-STAND: GRUEN" in lies(p8d))
        t8b = "```belege\nB1 [exit 0] true\n```\n%s\nalt\n%s\n%s\nGRUEN\n%s\n" % (ANFANG, ENDE, ANFANG, ENDE)
        p8b = datei("achtb", t8b)
        rc, _ = still(lauf, p8b, wurzel, 5, True)
        soll("Fund 8: zwei Markierungspaare abgelehnt, Datei unveraendert", rc == 2 and lies(p8b) == t8b)
        t8c = "%s\n```belege\nB1 [exit 0] true\n```\n%s\n" % (ANFANG, ENDE)
        p8c = datei("achtc", t8c)
        rc, _ = still(lauf, p8c, wurzel, 5, True)
        soll("Fund 8: Codeblock zwischen Markierungen abgelehnt", rc == 2 and lies(p8c) == t8c)

        # Fund 9: Datei waehrend der Pruefung geaendert
        p9 = datei("neun", "```belege\nB1 [exit 0] true\n```\n")
        try:
            schreibe_stand(p9, "anderer Text", "x")
            geaendert = False
        except ValueError:
            geaendert = True
        soll("Fund 9: geaenderte Laufdatei wird nicht ueberschrieben", geaendert and
             lies(p9) == "```belege\nB1 [exit 0] true\n```\n")

        # Fund 10: vorhandener Symlink unter dem alten Hilfsnamen bleibt wirkungslos
        opfer = os.path.join(wurzel, "anderes.txt")
        with open(opfer, "w") as f:
            f.write("WICHTIG")
        p10 = datei("zehn", "```belege\nB1 [exit 0] true\n```\n")
        os.symlink(opfer, p10 + ".tmp-beleg")
        still(lauf, p10, wurzel, 5, True)
        soll("Fund 10: fremde Datei unveraendert", lies(opfer) == "WICHTIG")
        soll("Fund 10: Laufdatei kein Symlink", not os.path.islink(p10))

        # Pfadschutz
        def wirft(p, w):
            try:
                pruefe_pfad(p, w)
            except ValueError:
                return True
            return False
        link = os.path.join(planung, "DIRIGENT-LAUF-link.md")
        os.symlink(klein, link)
        soll("Symlink abgelehnt", wirft(link, wurzel))
        fremd = os.path.join(wurzel, "DIRIGENT-LAUF-fremd.md")
        open(fremd, "w").close()
        soll("Datei ausserhalb .planning abgelehnt", wirft(fremd, wurzel))
        falsch = os.path.join(planung, "HANDOFF-x.md")
        open(falsch, "w").close()
        soll("falscher Dateiname abgelehnt", wirft(falsch, wurzel))
        soll("echte Laufdatei angenommen", not wirft(klein, wurzel))

    print("SELBSTTEST: %d von %d Proben bestanden" % (n - len(fehler), n))
    return 0 if not fehler else 1


def main(argv):
    if "--selbsttest" in argv:
        return selbsttest()
    args = [a for a in argv if not a.startswith("--")]
    zeitlimit = ZEITLIMIT_STANDARD
    if "--timeout" in argv:
        i = argv.index("--timeout")
        try:
            zeitlimit = int(argv[i + 1])
            args.remove(argv[i + 1])
        except (IndexError, ValueError):
            print("--timeout braucht eine ganze Zahl (Sekunden)")
            return 2
    wurzel = os.getcwd()
    if "--wurzel" in argv:
        i = argv.index("--wurzel")
        try:
            wurzel = argv[i + 1]
            args.remove(wurzel)
        except (IndexError, ValueError):
            print("--wurzel braucht einen Ordner")
            return 2
    if len(args) != 1:
        print(__doc__)
        return 2
    try:
        return lauf(args[0], wurzel, zeitlimit, "--schreiben" in argv)
    except (ValueError, OSError) as e:
        print("BELEG-STAND: NICHT GEMESSEN (%s)" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
