#!/usr/bin/env python3
"""
Regressionstests fuer seo_check.py. Reine Standard-Bibliothek, kein pytest noetig.

    python3 test_seo_check.py

Jeder Test hier stammt aus einem echten Befund. Die Bloecke "Codex 31.07." sind
die sieben Bugs aus dem Review vom 31.07.2026, sie duerfen nie zurueckkommen.
"""

import contextlib
import io
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))

import seo_check
from seo_check import (
    Page,
    PageParser,
    Report,
    _blocked_ai_bots,
    _count_facts,
    _norm_phone,
    _phone_candidates,
    _robots_groups,
    _where,
    render_text,
    rule_s8_robots_sitemap,
    rule_s11_external_hosts,
    rule_s14_ort_und_leistungen,
)

FAILED = []


def check(name, got, want):
    if got == want:
        print(f"  ok    {name}")
    else:
        print(f"  FEHL  {name}\n        erwartet {want!r}\n        bekommen {got!r}")
        FAILED.append(name)


def parse(html):
    p = PageParser()
    p.feed(html)
    p.close()
    return p


print("Parser-Grundlagen")
p = parse("<title>T</title><h1>Haupt</h1><h2>Unter</h2><p>Ein Satz.</p>")
check("title", p.title, "T")
check("headings", p.headings, [(1, "Haupt"), (2, "Unter")])
check("erster Block nach H1", p.first_block_after_h1, "Ein Satz.")

p = parse('<img src="a.webp" alt="Alt" width="10" height="10"><img src="b.png">')
check("img ohne alt liefert None", p.images[1]["alt"], None)
check("img mit alt", p.images[0]["alt"], "Alt")

p = parse('<script type="application/ld+json">{"@type":"LocalBusiness"}</script>')
check("json-ld erkannt", p.jsonld_raw, ['{"@type":"LocalBusiness"}'])

p = parse("<nav>Menue</nav><main><p>Inhalt</p></main><footer>Fuss</footer>")
check("content ohne Rahmen", p.content_text, "Inhalt")
check("voller Text mit Rahmen", p.visible_text, "Menue Inhalt Fuss")

print("\nCodex 31.07. Bug 1: Heading-End-Tags muessen zur Ebene passen")
p = parse("<h1>Echt</h1><h1>Kaputt</h2><p>x</p>")
check("kein Phantom-H1", p.headings, [(1, "Echt")])
p = parse("<h2>Aussen <h3>Innen</h3> weiter</h2>")
check("verschachtelt gibt ein Heading", [lvl for lvl, _ in p.headings], [2])

print("\nCodex 31.07. Bug 2: Tiefenzaehler pro Tag-Name")
p = parse("<script>var x='GEHEIM';</style><p>Y</p></script><p>Danach</p>")
check("script bleibt zu", "GEHEIM" in p.visible_text, False)
check("nach script wieder sichtbar", p.visible_text, "Danach")
p = parse("<nav>NavLink</footer>NochNav</nav><main><p>Inhalt</p></main>")
check("nav bleibt Rahmen", p.content_text, "Inhalt")

print("\nCodex 31.07. Bug 3: verschachtelte Anker")
p = parse('<a href="/aussen">Aussen <a href="/innen">Innen</a></a>')
check("beide Links erhalten", sorted(h for h, _ in p.anchors), ["/aussen", "/innen"])
p = parse('<a href="/x">Text</a>')
check("einfacher Anker", p.anchors, [("/x", "Text")])

print("\nCodex 31.07. Bug 5: Fakten nicht doppelt zaehlen")
check("ab 10 EUR ist ein Fakt", _count_facts("Preise ab 10 € pro Stück."), {"ab 10 €"})
check("zwei echte Fakten", len(_count_facts("0,01 mm Toleranz, 48 Stunden Lieferzeit.")), 2)
check("kein Fakt ohne Zahl", _count_facts("Wir arbeiten sehr präzise und schnell."), set())

print("\nCodex 31.07. Bug 6: Datum ist keine Telefonnummer")
check("Datum raus, Nummer bleibt",
      _phone_candidates("Stand 01.02.2024, Telefon 030 23 12 50 12"), ["030 23 12 50 12"])
check("zu kurze Zahl ignoriert", _phone_candidates("Zimmer 0123 4"), [])

print("\nCodex 31.07. Bug 7: Telefon-Normalisierung")
for variant in ["+49 30 23125012", "0049 30 23125012", "+49 (0)30 23125012",
                "030 23 12 50 12", "030/23125012", "030-23125012"]:
    check(f"norm {variant}", _norm_phone(variant), "03023125012")

print("\nAusgabe-Helfer")
check("wenige Fundstellen", _where(["/a", "/b"]), "/a, /b")
check("viele Fundstellen gekuerzt",
      _where(["/a", "/b", "/c", "/d", "/e"]), "/a, /b, /c (+2 weitere)")

print("\nKI-Bots 25.09.2026: Suche, Abruf und Training getrennt")


def bots(txt):
    return _blocked_ai_bots(_robots_groups(txt))


b = bots("User-agent: OAI-SearchBot\nDisallow: /\n")
check("Such-Bot-Sperre erkannt", (b["suche"], b["training"]), (["oai-searchbot"], []))
b = bots("User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n")
check("GPTBot ist Training, nicht Suche", (b["training"], b["suche"]), (["gptbot"], []))
b = bots("User-agent: GPTBot\nUser-agent: Claude-SearchBot\nDisallow: /\n")
check("gestapelte User-agent-Zeilen", (b["suche"], b["training"]),
      (["claude-searchbot"], ["gptbot"]))
b = bots("User-agent: *\nDisallow: /\n")
check("Stern sperrt alles, ein Befund", (b["alle"], b["suche"], b["training"]), (True, [], []))
b = bots("User-agent: *\nDisallow: /\n\nUser-agent: OAI-SearchBot\nAllow: /\n")
check("eigene Gruppe schlaegt Stern", (b["alle"], b["suche"]), (True, []))
b = bots("User-agent: PerplexityBot\nDisallow: /intern/\n")
check("Teilsperre ist keine Komplettsperre", b["suche"], [])
b = bots("User-agent: ClaudeBot # Training\nDisallow: / # alles\n")
check("Kommentare stoeren nicht", b["training"], ["claudebot"])
b = bots("User-agent: ChatGPT-User\nDisallow: /\n")
check("Abruf-Bot eigene Klasse", (b["abruf"], b["suche"]), (["chatgpt-user"], []))
# Nachtrag 26.09.2026 nach dem Codex-Gegenlesen
b = bots("User-agent: PerplexityBot\nDisallow: /intern/\n\nUser-agent: *\nAllow: /\n\n"
         "User-agent: PerplexityBot\nDisallow: /\n")
check("zweite Gruppe desselben Bots zaehlt mit", b["suche"], ["perplexitybot"])
b = bots("User-agent: PerplexityBot\nDisallow: /\nAllow: nonsense\n")
check("ungueltiges Allow hebt die Sperre nicht auf", b["suche"], ["perplexitybot"])
b = bots("User-agent: GPTBot\nDisallow: /*$\n")
check("Disallow /*$ ist Komplettsperre", b["training"], ["gptbot"])
b = bots("User-agent: GPTBot\nDisallow: /\nAllow: /\n")
check("Allow / schlaegt Disallow /", b["training"], [])


def s8_findings(robots_txt):
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "robots.txt").write_text(robots_txt, encoding="utf-8")
        rep = Report()
        rule_s8_robots_sitemap([], rep, Path(tmp), {})
        return [(f.level, f.message) for f in rep.by_rule("S8")]


def s8_warnings(robots_txt):
    return [m for level, m in s8_findings(robots_txt) if level == "warn"]


w = s8_warnings("User-agent: OAI-SearchBot\nDisallow: /\nSitemap: https://x.de/sitemap.xml\n")
check("S8 warnt bei gesperrtem Such-Bot", any("Such-Bot" in m and "oai-searchbot" in m for m in w), True)
w = s8_warnings("User-agent: GPTBot\nDisallow: /\nSitemap: https://x.de/sitemap.xml\n")
check("S8 nennt GPTBot Kundenentscheidung, nicht Sichtbarkeit",
      any("Trainings-Bot" in m and "gptbot" in m and "Kundenentscheidung" in m for m in w)
      and not any("Such-Bot" in m for m in w), True)
w = s8_warnings("User-agent: *\nAllow: /\nSitemap: https://x.de/sitemap.xml\n")
check("S8 still bei offener robots.txt", w, [])
w = s8_warnings("User-agent: *\nDisallow: /\nSitemap: https://x.de/sitemap.xml\n")
check("S8 Stern-Sperre genau eine Warnung", len(w), 1)
w = s8_warnings("User-agent: *\nDisallow: /\n\nUser-agent: GPTBot\nDisallow: /\n"
                "Sitemap: https://x.de/sitemap.xml\n")
check("S8 Stern plus eigene Sperre: Sammelbefund plus Bot", len(w), 2)
w = s8_warnings("User-agent: Google-Extended\nDisallow: /\nSitemap: https://x.de/sitemap.xml\n")
check("S8 Google-Extended nennt Grounding", any("Grounding" in m for m in w), True)
w = s8_warnings("User-agent: CCBot\nDisallow: /\nSitemap: https://x.de/sitemap.xml\n")
check("S8 CCBot nennt Common Crawl", any("Common Crawl" in m for m in w), True)
w = s8_warnings("User-agent: Perplexity-User\nDisallow: /\nSitemap: https://x.de/sitemap.xml\n")
check("S8 Perplexity-User: Sperre wirkt kaum", any("robots.txt" in m for m in w), True)
f = s8_findings("# Sitemap: https://x.de/sitemap.xml\nUser-agent: *\nAllow: /\n")
check("S8 auskommentierte Sitemap zaehlt nicht",
      any(level == "blocker" and "kein Sitemap-Verweis" in m for level, m in f), True)

print("\nS11 08.10.2026: CSS-Scan haengt an derselben Ausschlusslogik wie HTML")


def s11_css(dateien, muster=()):
    """Legt CSS-Dateien an (Pfad -> mit/ohne Google-Font) und liefert
    (Blocker-Fundstellen, ausgelassene Dateien)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp, "projekt")
        for rel, google in dateien.items():
            f = root / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            inhalt = "@font-face{src:url(https://fonts.gstatic.com/x.woff2)}" if google else "a{}"
            f.write_text(inhalt, encoding="utf-8")
        rep, aus = Report(), []
        rule_s11_external_hosts([], rep, root, muster, aus)
        wo = sorted(f.where for f in rep.by_rule("S11") if f.level == "blocker")
        return wo, sorted(d for d, _ in aus)


wo, aus = s11_css({"css/site.css": True})
check("Google-Font in normalem Ordner ist Blocker", wo, ["css/site.css"])
wo, aus = s11_css({"entwurf/g.css": True}, ["entwurf"])
check("dieselbe Datei im ignorierten Ordner ist kein Blocker", wo, [])
check("ignorierte CSS wird als ausgelassen gezaehlt", aus, ["entwurf/g.css"])
wo, aus = s11_css({"entwurf/g.css": True}, [])
check("ohne Ignore-Liste taucht sie wieder auf", wo, ["entwurf/g.css"])
wo, aus = s11_css({"_prozess/f/google.css": True, ".cache/g.css": True}, [])
check("Unterstrich- und versteckte Ordner bleiben draussen", wo, [])
wo, aus = s11_css({"_prozess/f/google.css": True}, ["_prozess"])
check("Ignore zaehlt auch Unterstrich-Ordner, statt still zu filtern",
      (wo, aus), ([], ["_prozess/f/google.css"]))
with tempfile.TemporaryDirectory() as tmp:
    # Wurzel liegt selbst unter _deploy/: der absolute Pfad darf nicht filtern
    root = Path(tmp, "_deploy", "kunde-2026-10-08")
    (root / "css").mkdir(parents=True)
    (root / "css" / "a.css").write_text("@import url(https://fonts.googleapis.com/css2)", encoding="utf-8")
    rep = Report()
    rule_s11_external_hosts([], rep, root, [], [])
    check("Paket unter _deploy/ wird trotzdem gescannt",
          [f.where for f in rep.by_rule("S11") if f.level == "blocker"], ["css/a.css"])

with tempfile.TemporaryDirectory() as tmp:
    # Ein Link ins Leere wird gefunden, laesst sich aber nicht lesen.
    root = Path(tmp)
    (root / "weg.css").symlink_to(root / "gibt-es-nicht.css")
    rep = Report()
    rule_s11_external_hosts([], rep, root, [], [])
    check("nicht lesbare CSS wird gemeldet statt still uebersprungen",
          [(f.level, f.where, "ungeprueft" in f.message) for f in rep.by_rule("S11")],
          [("warn", "weg.css", True)])

print("\nAusgabe: jede Regel steht in der Tabelle, auch ungepruefte")
rep = Report()
for i in range(1, 15):
    rep.skip(f"S{i}", f"Grund {i}")
tabelle = render_text(Path("projekt"), Path("projekt"), "dist", [], rep)
check("14 Zeilen UNGEPRUEFT", tabelle.count("UNGEPRUEFT"), 14)
check("S14 mit Grund", "Grund 14" in tabelle, True)

print("\nS14 (08.12.2026): Ort im Title und Leistungsseiten, nur Warnungen")
LB = ('<script type="application/ld+json">{"@type":"AutoRepair","name":"Firma",'
      '"address":{"@type":"PostalAddress","addressLocality":"Musterstadt"},'
      '"areaServed":[{"@type":"City","name":"Nebenort"}]%s}</script>')
ANGEBOT = (',"hasOfferCatalog":{"@type":"OfferCatalog","name":"Rubrik Pflege","itemListElement":['
           '{"@type":"Offer","itemOffered":{"@type":"Service","name":"Keramikversiegelung"}},'
           '{"@type":"OfferCatalog","name":"Innen","itemListElement":[{"@type":"Offer",'
           '"itemOffered":{"@type":"Service","name":"Lasergravur Metall"}}]}]}')


def s14(seiten):
    """seiten: {relativer Pfad: html}. Gibt (Warnungen, Blocker, uebersprungen) zurueck."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        pages = []
        for rel, html in seiten.items():
            ziel = root / rel
            ziel.parent.mkdir(parents=True, exist_ok=True)
            ziel.write_text(html, encoding="utf-8")
            pages.append(Page(ziel, root))
        rep = Report()
        rule_s14_ort_und_leistungen(pages, rep)
        fs = rep.by_rule("S14")
        return ([(f.where, f.message) for f in fs if f.level == "warn"],
                [f for f in fs if f.level == "blocker"], rep.unchecked.get("S14"))


w, b, skip = s14({"index.html": "<title>Autopflege ohne Schema</title><h1>Start</h1>"})
check("ohne LocalBusiness: uebersprungen, keine Befunde", (w, b, bool(skip)), ([], [], True))

w, b, skip = s14({
    "index.html": LB % "" + "<title>Autoaufbereitung in Musterstadt | Firma</title><h1>Start</h1>",
    "politur/index.html": "<title>Politur in Nebenort | Firma</title><h1>Politur</h1>",
    "preise/index.html": "<title>Preise und Pakete | Firma</title><h1>Preise</h1>",
    "intern/index.html": '<meta name="robots" content="noindex"><title>Intern</title><h1>x</h1>',
    "impressum/index.html": "<title>Impressum | Firma</title><h1>Impressum</h1>",
})
ort = [x for x in w if "ohne Ort im Title" in x[1]]
check("genau eine Ort-Warnung", len(ort), 1)
check("nur die Seite ohne Ort steht drin (noindex und Impressum nicht)", ort[0][0] if ort else None, "/preise/")
check("Zaehlung 1 von 3", "1 von 3 Seiten" in (ort[0][1] if ort else ""), True)
check("areaServed zaehlt als Ort (Nebenort)", any("/politur/" in x[0] for x in ort), False)
check("nie ein Blocker aus S14", b, [])
check("Leistungen fehlen im Schema: als nicht messbar gewarnt",
      any("nicht messbar" in x[1] for x in w), True)

w, b, skip = s14({"index.html": LB % "" + "<title>Autoaufbereitung Musterstadt | Firma</title><h1>Start</h1>"})
check("One-Pager ohne Angebote im Schema: One-Pager-Warnung",
      [x[1] for x in w], ["One-Pager: keine eigene Seite je Leistung"])

w, b, skip = s14({
    "index.html": LB % ANGEBOT + "<title>Keramikversiegelung Musterstadt | Firma</title>"
                                 "<h1>Keramikversiegelung und Lasergravur Metall</h1>",
    "lasergravur/index.html": "<title>Gravur Musterstadt | Firma</title><h1>Lasergravur auf Metall</h1>",
})
fehl = [x[1] for x in w if "keine eigene Seite" in x[1]]
check("Leistung nur auf der Startseite genannt gilt als fehlend", len(fehl), 1)
check("es ist die Keramikversiegelung", "Keramikversiegelung" in (fehl[0] if fehl else ""), True)
check("Lasergravur Metall hat eine Seite (Worte im H1, andere Reihenfolge)",
      any("Lasergravur" in m for m in fehl), False)
check("Rubrik-Name des Katalogs ist keine Leistung", any("Rubrik" in m or "Innen" in m for m in fehl), False)

print("\nMessfehler: eine abgebrochene Regel ist nie gruen")


def programm(html, *optionen, kaputt=False):
    """Startet das ganze Programm auf einer Seite, auf Wunsch mit abstuerzender Regel S1."""
    regel = mock.Mock(side_effect=ValueError("kaputt")) if kaputt else seo_check.rule_s1_title
    aus = io.StringIO()
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "index.html").write_text(html, encoding="utf-8")
        with (mock.patch.object(seo_check, "rule_s1_title", regel),
              mock.patch.object(sys, "argv", ["seo_check.py", tmp, *optionen]),
              contextlib.redirect_stdout(aus), contextlib.redirect_stderr(aus)):
            code = seo_check.main()
    return code, aus.getvalue()


OK_TITEL = "<title>Heizung und Sanitaer in Musterstadt | Beispielfirma</title><h1>Heizung</h1>"
code, aus = programm(OK_TITEL, "--only", "S1")
check("Kontrolle: ohne Absturz gruen, Exit 0", (code, "SEO-MESSUNG: GRUEN" in aus), (0, True))
code, aus = programm(OK_TITEL, "--only", "S1", kaputt=True)
check("Absturz ohne Blocker: Exit 2", code, 2)
check("Absturz ohne Blocker: UNGEPRUEFT, nicht gruen",
      ("SEO-MESSUNG: UNGEPRUEFT" in aus, "GRUEN" in aus, "Kein Blocker" in aus), (True, False, False))
code, aus = programm(OK_TITEL, "--only", "S1", "--json", kaputt=True)
check("Absturz steht auch im JSON", (code, '"status": "UNGEPRUEFT"' in aus), (2, True))
code, aus = programm(OK_TITEL, "--only", "S1,S8", kaputt=True)
check("Blocker schlaegt Messfehler", (code, "SEO-MESSUNG: ROT" in aus), (1, True))
code, aus = programm(OK_TITEL, "--only", "S99")
check("unbekannte Regel misst nichts und ist nicht gruen", (code, "GRUEN" in aus), (2, False))

print("\nRobustheit: kaputtes HTML darf nie crashen")
for bad in ["<h1>offen", "<a href=", "<p><div></p></div>", "", "<<<>>>",
            "<script>{kaputt", "<img src=x alt=", "<h3>a</h1>"]:
    try:
        parse(bad)
        print(f"  ok    ueberlebt {bad[:24]!r}")
    except Exception as exc:  # noqa: BLE001  (jeder Absturz soll als Testfehler zaehlen)
        print(f"  FEHL  Crash bei {bad[:24]!r}: {exc}")
        FAILED.append(f"crash {bad[:24]}")

print()
if FAILED:
    print(f"{len(FAILED)} Test(s) fehlgeschlagen: {FAILED}")
    sys.exit(1)
print("Alle Tests gruen.")
