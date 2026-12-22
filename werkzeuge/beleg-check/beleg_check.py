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
"""

import datetime
import decimal
import os
import re
import signal
import subprocess
import sys
import tempfile
from typing import NamedTuple

ZEITLIMIT_STANDARD = 600
ANFANG = "<!-- beleg-stand:anfang -->"
ENDE = "<!-- beleg-stand:ende -->"
ZEILE_RE = re.compile(r"^(B\d+)\s+\[([^\]]+)\]\s+(\S.*)$")
ZAHL_RE = re.compile(r"^-?\d+(\.\d+)?$")
ZAUN_RE = re.compile(r"^(`{3,}|~{3,})(.*)$")

BELEGT, NICHT_BELEGT, NICHT_GEMESSEN = "BELEGT", "NICHT BELEGT", "NICHT GEMESSEN"


class Ergebnis(NamedTuple):
    beleg: str
    erwartung: str
    status: str
    grund: str
    dauer: float


def pruefe_pfad(pfad: str, wurzel: str) -> str:
    """Gibt den aufgeloesten Pfad zurueck oder wirft ValueError."""
    if os.path.islink(pfad):
        raise ValueError(f"Laufdatei ist ein Symlink: {pfad}")
    echt = os.path.realpath(pfad)
    planung = os.path.join(os.path.realpath(wurzel), ".planning")
    if os.path.dirname(echt) != planung:
        raise ValueError(f"Laufdatei liegt nicht direkt in {planung}: {echt}")
    name = os.path.basename(echt)
    if not re.fullmatch(r"DIRIGENT-LAUF-[A-Za-z0-9._-]+\.md", name):
        raise ValueError(f"Dateiname passt nicht zu DIRIGENT-LAUF-*.md: {name}")
    if not os.path.isfile(echt):
        raise ValueError(f"Laufdatei fehlt: {echt}")
    return echt


def lies_belege(text: str) -> tuple[list[tuple[str, str, str]], list[tuple[str, str]]]:
    """Liefert (belege, fehler). belege: Liste (id, erwartung, befehl).
    fehler: Liste (name, grund) fuer unlesbare oder doppelte Zeilen.
    Andere Codebloecke werden mitverfolgt, damit ein belege-Block als Beispiel
    in einem aeusseren Block nicht ausgefuehrt wird. Nur '\\n' trennt Zeilen,
    damit U+2028 in einem Befehl ihn nicht zerteilt."""
    belege, fehler, gesehen = [], [], set()
    zustand: str | None = None
    fremd, start = ("", 0), 0  # Zeichen und Laenge des fremden Zauns, Zeile des offenen Blocks
    for nr, zeile in enumerate(text.split("\n"), 1):
        zeile = zeile.rstrip("\r")
        zaun = ZAUN_RE.match(zeile)
        if zustand == "belege":
            if zeile.rstrip() == "```":
                zustand = None
                continue
            if zaun:
                fehler.append((f"Zeile {nr}", f"Zaun im belege-Block, nur ``` allein schliesst: {zeile[:40]}"))
                continue
            inhalt = zeile.strip()
            if not inhalt or inhalt.startswith("#"):
                continue
            m = ZEILE_RE.match(inhalt)
            if not m:
                fehler.append((f"Zeile {nr}", f"unlesbar: {inhalt[:80]}"))
                continue
            bid, erw, befehl = m.group(1), m.group(2).strip(), m.group(3).strip()
            if bid in gesehen:
                fehler.append((f"{bid} (Zeile {nr})", "ID doppelt, Zeile nicht ausgefuehrt"))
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
        fehler.append(("Block", f"belege-Block ab Zeile {start} ohne schliessendes ```"))
    elif zustand == "fremd":
        fehler.append(("Block", f"Codeblock ab Zeile {start} nie geschlossen, Belege danach waeren unsichtbar"))
    return belege, fehler


def als_zahl(s: str) -> decimal.Decimal | None:
    s = s.strip()
    if not ZAHL_RE.match(s):
        return None
    return decimal.Decimal(s)


def bewerte(erwartung: str, rc: int, ausgabe: str) -> tuple[str, str]:
    """Gibt (status, grund) zurueck. rc ist hier immer ein sauberer Exit (< 126)."""
    aus = ausgabe.strip()
    m = re.fullmatch(r"exit\s+(-?\d+)", erwartung)
    if m:
        code = int(m.group(1))
        return (BELEGT, "") if rc == code else (NICHT_BELEGT, f"Exit {rc} statt {code}")
    # Ausgabe-Erwartungen: nur bei Exit 0, oder Exit 1 mit Ausgabe 0 (grep -c ohne Treffer)
    if rc != 0 and not (rc == 1 and als_zahl(aus) == 0):
        return NICHT_GEMESSEN, f"Exit {rc} bei Ausgabe-Erwartung, Ausgabe zaehlt nicht"
    m = re.fullmatch(r"(>=|<=)\s*(-?\d+(?:\.\d+)?)", erwartung)
    if m:
        ist = als_zahl(aus)
        if ist is None:
            return NICHT_GEMESSEN, f"Zahl erwartet, Ausgabe war {aus[:60]!r}"
        grenze = decimal.Decimal(m.group(2))
        ok = ist >= grenze if m.group(1) == ">=" else ist <= grenze
        return (BELEGT, "") if ok else (NICHT_BELEGT, f"{aus} {erwartung} nicht erfuellt")
    m = re.fullmatch(r"=\s*(.+)", erwartung)
    if m:
        soll = m.group(1).strip()
        if als_zahl(soll) is not None:
            ist = als_zahl(aus)
            if ist is None:
                return NICHT_GEMESSEN, f"Zahl erwartet, Ausgabe war {aus[:60]!r}"
            ok = ist == als_zahl(soll)
        else:
            ok = aus == soll
        return (BELEGT, "") if ok else (NICHT_BELEGT, f"Ausgabe {aus[:60]!r} statt {soll!r}")
    m = re.fullmatch(r"enthaelt\s+(.+)", erwartung)
    if m:
        soll = m.group(1).strip()
        return (BELEGT, "") if soll in ausgabe else (NICHT_BELEGT, f"{soll!r} fehlt in der Ausgabe")
    return NICHT_GEMESSEN, f"Erwartung unbekannt: {erwartung!r}"


def _gruppe_beenden(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def fuehre_aus(befehl: str, wurzel: str, zeitlimit: float) -> tuple[int | None, str, str]:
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


def pruefe(text: str, wurzel: str, zeitlimit: float) -> list[Ergebnis]:
    belege, fehler = lies_belege(text)
    ergebnisse = []
    for name, grund in fehler:
        ergebnisse.append(Ergebnis(name, "", NICHT_GEMESSEN, grund, 0.0))
    for bid, erw, befehl in belege:
        t0 = datetime.datetime.now()
        rc, aus, err = fuehre_aus(befehl, wurzel, zeitlimit)
        dauer = (datetime.datetime.now() - t0).total_seconds()
        if rc is None:
            status, grund = NICHT_GEMESSEN, f"Zeitlimit {zeitlimit} s ueberschritten"
        elif rc >= 126 or rc < 0:
            status = NICHT_GEMESSEN
            grund = f"Befehl nicht ausfuehrbar oder abgebrochen (Exit {rc}): {err.strip()[:80]}"
        elif err.strip():
            status, grund = NICHT_GEMESSEN, f"Fehlerausgabe: {err.strip()[:80]}"
        else:
            status, grund = bewerte(erw, rc, aus)
        ergebnisse.append(Ergebnis(bid, erw, status, grund, dauer))
    return ergebnisse


def gesamt(ergebnisse: list[Ergebnis]) -> tuple[int, str]:
    if not ergebnisse:
        return 2, "BELEG-STAND: NICHT GEMESSEN (kein belege-Block oder keine Belege gefunden)"
    stati = [e.status for e in ergebnisse]
    n_ok = stati.count(BELEGT)
    kopf = f"{n_ok} von {len(stati)} belegt"
    if NICHT_BELEGT in stati:
        return 1, f"BELEG-STAND: ROT ({kopf})"
    if NICHT_GEMESSEN in stati:
        return 2, f"BELEG-STAND: NICHT GEMESSEN ({kopf}, das ist kein Gruen)"
    return 0, f"BELEG-STAND: GRUEN ({kopf})"


def tabelle(ergebnisse: list[Ergebnis], schluss: str) -> str:
    zeit = datetime.datetime.now().strftime("%d.%m.%Y %H:%M")
    z = [f"Stand vom Skript `beleg_check.py`, {zeit}. Nicht von Hand aendern.", "",
         "| Beleg | Erwartung | Status | Grund | Dauer |", "|---|---|---|---|---|"]
    for bid, erw, status, grund, dauer in ergebnisse:
        grund = grund.replace("|", "/").replace("\n", " ")
        z.append(f"| {bid} | {erw.replace('|', '/')} | {status} | {grund} | {dauer:.0f} s |")
    z += ["", f"**{schluss}**"]
    return "\n".join(z)


def schreibe_stand(pfad: str, gelesen: str, block: str) -> None:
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
        raise ValueError(f"beleg-stand-Markierungen nicht genau ein Paar (Anfang {len(anf)}, Ende {len(end)}), "
                         "nichts geschrieben")
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(pfad), prefix=".beleg-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(neu)
        os.replace(tmp, pfad)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)  # eigene, gerade angelegte Hilfsdatei
        raise


def lauf(pfad: str, wurzel: str, zeitlimit: float, schreiben: bool) -> int:
    echt = pruefe_pfad(pfad, wurzel)
    with open(echt, encoding="utf-8", newline="") as f:
        text = f.read()
    ergebnisse = pruefe(text, os.path.realpath(wurzel), zeitlimit)
    code, schluss = gesamt(ergebnisse)
    for bid, erw, status, grund, _dauer in ergebnisse:
        print(f"  {status:<15} {bid:<4} [{erw}] {grund}")
    if schreiben:
        try:
            schreibe_stand(echt, text, tabelle(ergebnisse, schluss))
        except (ValueError, OSError) as e:
            print(f"BELEG-STAND: NICHT GEMESSEN (Zurueckschreiben gescheitert: {e})")
            return 2
        print(f"Geschrieben in {echt}")
    print(schluss)
    return code


def main(argv: list[str]) -> int:
    # Eine vertippte Option darf nicht still wegfallen: "--schreibe" haette sonst
    # gemessen und nichts eingetragen.
    unbekannt = [a for a in argv if a.startswith("--") and a not in ("--timeout", "--wurzel", "--schreiben")]
    if unbekannt:
        print(f"Unbekannte Option: {', '.join(unbekannt)}")
        return 2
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
        print(f"BELEG-STAND: NICHT GEMESSEN ({e})")
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
