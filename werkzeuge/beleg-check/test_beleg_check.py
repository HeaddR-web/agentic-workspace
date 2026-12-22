#!/usr/bin/env python3
"""Tests fuer beleg_check.py. Aufruf: python3 test_beleg_check.py

Die Belege im grossen Block sind nummeriert, damit eine rote Zeile sofort zeigt,
welcher Fall gemeint ist. "Fund N" verweist auf den Fehler, aus dem der Test entstand.
"""

import contextlib
import io
import os
import signal
import tempfile
import unittest
from collections.abc import Callable

from beleg_check import (
    ANFANG,
    BELEGT,
    ENDE,
    NICHT_BELEGT,
    NICHT_GEMESSEN,
    Ergebnis,
    gesamt,
    lauf,
    main,
    pruefe,
    pruefe_pfad,
    schreibe_stand,
)


def still(fn: Callable[..., int], *args: object) -> tuple[int, str]:
    """Ruft fn auf und gibt Rueckgabewert und Ausgabe zurueck."""
    puffer = io.StringIO()
    with contextlib.redirect_stdout(puffer):
        rc = fn(*args)
    return rc, puffer.getvalue()


def lies(pfad: str) -> str:
    with open(pfad, encoding="utf-8", newline="") as f:
        return f.read()


def lebt_noch(datei_mit_pid: str) -> bool | None:
    """None: PID nicht lesbar. Ein noch lebender Prozess wird danach beendet."""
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


def abgelehnt(p: str, w: str) -> bool:
    try:
        pruefe_pfad(p, w)
    except ValueError:
        return True
    return False


class BelegCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        ordner = tempfile.TemporaryDirectory()
        self.addCleanup(ordner.cleanup)
        self.wurzel = ordner.name
        self.planung = os.path.join(self.wurzel, ".planning")
        os.mkdir(self.planung)

    def soll(self, name: str, bedingung: bool) -> None:
        with self.subTest(name):
            self.assertTrue(bedingung)

    def datei(self, name: str, text: str) -> str:
        pfad = os.path.join(self.planung, f"DIRIGENT-LAUF-{name}.md")
        with open(pfad, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return pfad

    def test_jede_erwartung_und_jeder_blocktyp(self) -> None:
        pidfile = os.path.join(self.wurzel, "pid")
        pidfile2 = os.path.join(self.wurzel, "pid2")
        trenner = "\u2028"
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
            f"B12 [enthaelt a{trenner}b] printf 'a{trenner}b'",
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
            f"B29 [exit 0] sleep 30 & echo $! > {pidfile}; wait",
            "B30 [= 0.000000000000000000000000000000000000001] echo 0",
            # Mutanten-Runde: je Schutzschicht ein Fall, den nur sie faengt
            "B32 [exit 0] false | true",
            "B33 [enthaelt sauber] echo sauber; exit 1",
            "B34 [exit 0] exit 130",
            f"B35 [exit 0] sleep 30 >/dev/null 2>&1 & echo $! > {pidfile2}",
            "```oops",
            "B31 [exit 0] false",
            "```",
            "> ```belege", "> B90 [exit 0] true", "> ```",
            "   ```belege", "B92 [exit 0] true", "   ```",
            "````markdown", "```belege", "B93 [exit 0] true", "```", "````",
            "```python", "B91 [exit 0] true", "```",
        ]) + "\n"
        erg = {e.beleg: e for e in pruefe(inhalt, self.wurzel, 2)}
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
            ist = erg[bid].status if bid in erg else "fehlt"
            self.soll(f"{bid} erwartet {st}, ist {ist}", ist == st)
        self.soll("unlesbare Zeile gemeldet", any(k.startswith("Zeile") for k in erg))
        self.soll("doppelte ID gemeldet", any("(Zeile" in k for k in erg if k.startswith("B1 ")))
        self.soll("Zaun ```oops im Block gemeldet und Block laeuft weiter", "B31" in erg and
                  sum(1 for k in erg if k.startswith("Zeile")) >= 2)
        self.soll("Zitat, eingerueckt, aeusserer Beispielblock und python-Block nicht gelesen",
                  not any(b in erg for b in ("B90", "B91", "B92", "B93")))
        self.soll("Kindprozess nach Zeitlimit beendet", lebt_noch(pidfile) is False)
        self.soll("Zeitlimit wartet nicht auf Kinder (B29 unter 10 s)", erg["B29"].dauer < 10)
        self.soll("Hintergrundprozess nach normalem Ende beendet", lebt_noch(pidfile2) is False)
        code, _ = gesamt(list(erg.values()))
        self.soll("Gesamt ROT bei NICHT BELEGT (Exit 1)", code == 1)

    def test_gesamturteil(self) -> None:
        code, _ = gesamt([Ergebnis("B1", "exit 0", BELEGT, "", 0), Ergebnis("B2", "exit 0", NICHT_GEMESSEN, "x", 0)])
        self.soll("Gesamt NICHT GEMESSEN ohne ROT (Exit 2)", code == 2)
        code, _ = gesamt([Ergebnis("B1", "exit 0", BELEGT, "", 0)])
        self.soll("Gesamt GRUEN nur bei allen belegt (Exit 0)", code == 0)
        code, _ = gesamt(pruefe("kein Block hier\n", self.wurzel, 1))
        self.soll("ohne Belege NICHT GEMESSEN (Exit 2)", code == 2)
        code, _ = gesamt(pruefe("```belege\nB1 [exit 0] true\n", self.wurzel, 1))
        self.soll("offener belege-Block ist NICHT GEMESSEN", code == 2)
        code, _ = gesamt(pruefe("```belege\nB1 [exit 0] true\n```\n```python\nx\n", self.wurzel, 1))
        self.soll("offener fremder Block danach ist NICHT GEMESSEN", code == 2)

    def test_zweimal_schreiben_ergibt_einen_block(self) -> None:
        # Rueckschreiben: zweimal schreiben ergibt genau einen Block, Rest bleibt
        vorspann = "# Klein\r\nZeile mit CRLF\r\n\n```belege\nB1 [exit 0] true\n```\n"
        klein = self.datei("klein", vorspann)
        still(lauf, klein, self.wurzel, 5, True)
        still(lauf, klein, self.wurzel, 5, True)
        nach = lies(klein)
        self.soll("genau ein Stand-Block nach zwei Laeufen", nach.count(ANFANG) == 1 and nach.count(ENDE) == 1)
        self.soll("Text vor dem Block unveraendert (inkl. CRLF)", nach.startswith(vorspann.rstrip("\n")))
        self.soll("Stand-Block meldet GRUEN", "BELEG-STAND: GRUEN" in nach)
        self.soll("keine Hilfsdatei liegen geblieben", not [x for x in os.listdir(self.planung) if x.startswith(".beleg-")])

    def test_kaputte_markierung_meldet_kein_gruen(self) -> None:
        # Fund 7: kaputte Markierung, kein GRUEN vor dem Scheitern, Exit 2
        p7 = self.datei("sieben", "```belege\nB1 [exit 0] true\n```\n" + ANFANG + "\n")
        rc, aus = still(lauf, p7, self.wurzel, 5, True)
        self.soll(f"Fund 7: Exit 2 bei kaputter Markierung (ist {rc!r})", rc == 2)
        self.soll("Fund 7: kein GRUEN ausgegeben", "GRUEN" not in aus)
        self.soll("Fund 7: Datei unveraendert", lies(p7).count(ANFANG) == 1 and ENDE not in lies(p7))

    def test_markierungen_im_fliesstext_und_doppelt(self) -> None:
        # Fund 8: Markierungen nur im Fliesstext, belege-Block bleibt; doppeltes Paar abgelehnt
        t8 = f"Start: `{ANFANG}`\n```belege\nB1 [exit 0] true\n```\nEnde: `{ENDE}`\n"
        p8 = self.datei("acht", t8)
        rc, _ = still(lauf, p8, self.wurzel, 5, True)
        self.soll("Fund 8: belege-Block nach Schreiben noch da", "```belege\nB1 [exit 0] true\n```" in lies(p8))
        t8d = f"Start: `{ANFANG}`\nText dazwischen\nEnde: `{ENDE}`\n```belege\nB1 [exit 0] true\n```\n"
        p8d = self.datei("achtd", t8d)
        rc, _ = still(lauf, p8d, self.wurzel, 5, True)
        self.soll("Fund 8: Fliesstext mit Markierungen bleibt stehen und Stand wird angehaengt",
                  rc == 0 and lies(p8d).startswith(t8d) and "BELEG-STAND: GRUEN" in lies(p8d))
        t8b = f"```belege\nB1 [exit 0] true\n```\n{ANFANG}\nalt\n{ENDE}\n{ANFANG}\nGRUEN\n{ENDE}\n"
        p8b = self.datei("achtb", t8b)
        rc, _ = still(lauf, p8b, self.wurzel, 5, True)
        self.soll("Fund 8: zwei Markierungspaare abgelehnt, Datei unveraendert", rc == 2 and lies(p8b) == t8b)
        t8c = f"{ANFANG}\n```belege\nB1 [exit 0] true\n```\n{ENDE}\n"
        p8c = self.datei("achtc", t8c)
        rc, _ = still(lauf, p8c, self.wurzel, 5, True)
        self.soll("Fund 8: Codeblock zwischen Markierungen abgelehnt", rc == 2 and lies(p8c) == t8c)

    def test_waehrenddessen_geaenderte_datei_bleibt(self) -> None:
        # Fund 9: Datei waehrend der Pruefung geaendert
        p9 = self.datei("neun", "```belege\nB1 [exit 0] true\n```\n")
        try:
            schreibe_stand(p9, "anderer Text", "x")
            geaendert = False
        except ValueError:
            geaendert = True
        self.soll("Fund 9: geaenderte Laufdatei wird nicht ueberschrieben", geaendert and
                  lies(p9) == "```belege\nB1 [exit 0] true\n```\n")

    def test_symlink_unter_hilfsnamen_wirkungslos(self) -> None:
        # Fund 10: vorhandener Symlink unter dem alten Hilfsnamen bleibt wirkungslos
        opfer = os.path.join(self.wurzel, "anderes.txt")
        with open(opfer, "w") as f:
            f.write("WICHTIG")
        p10 = self.datei("zehn", "```belege\nB1 [exit 0] true\n```\n")
        os.symlink(opfer, p10 + ".tmp-beleg")
        still(lauf, p10, self.wurzel, 5, True)
        self.soll("Fund 10: fremde Datei unveraendert", lies(opfer) == "WICHTIG")
        self.soll("Fund 10: Laufdatei kein Symlink", not os.path.islink(p10))

    def test_unbekannte_option_wird_abgelehnt(self) -> None:
        p = self.datei("option", "```belege\nB1 [= 1] echo 1\n```\n")
        rc, aus = still(main, [p, "--wurzel", self.wurzel, "--schreibe"])
        self.soll("vertippte Option endet mit Exit 2", rc == 2 and "Unbekannte Option: --schreibe" in aus)
        rc, _ = still(main, [p, "--wurzel", self.wurzel, "--timeout", "5", "--schreiben"])
        self.soll("bekannte Optionen laufen", rc == 0 and ANFANG in lies(p))

    def test_pfadschutz(self) -> None:
        klein = self.datei("klein", "")
        link = os.path.join(self.planung, "DIRIGENT-LAUF-link.md")
        os.symlink(klein, link)
        self.soll("Symlink abgelehnt", abgelehnt(link, self.wurzel))
        fremd = os.path.join(self.wurzel, "DIRIGENT-LAUF-fremd.md")
        open(fremd, "w").close()
        self.soll("Datei ausserhalb .planning abgelehnt", abgelehnt(fremd, self.wurzel))
        falsch = os.path.join(self.planung, "HANDOFF-x.md")
        open(falsch, "w").close()
        self.soll("falscher Dateiname abgelehnt", abgelehnt(falsch, self.wurzel))
        self.soll("echte Laufdatei angenommen", not abgelehnt(klein, self.wurzel))


if __name__ == "__main__":
    unittest.main()
