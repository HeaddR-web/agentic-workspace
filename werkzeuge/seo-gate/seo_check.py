#!/usr/bin/env python3
"""
SEO-Gate: Messgeraet fuer Websites kleiner Betriebe.

Misst ein ausgeliefertes Website-Verzeichnis gegen die 13 Blocker-Regeln (S14 warnt nur).
Die Regeln stehen in RULE_TITLES und in der README daneben.

Bewusst nur Standard-Bibliothek: kein pip, keine externen Dienste, kein Netz.
Gemessen wird am ausgelieferten HTML (Astro dist/ oder statischer Projektordner),
nicht am Quellcode und nicht an der Absicht.

Nutzung:
    python3 seo_check.py beispiel
    python3 seo_check.py <pfad> --json
    python3 seo_check.py <pfad> --only S6,S8
    python3 seo_check.py <pfad> --ohne-ignore   # .seo-gate-ignore missachten
"""

import argparse
import fnmatch
import json
import os
import re
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from xml.etree import ElementTree

# Ein Schema-Knoten ist fremdes JSON: Schluessel sind Text, die Werte koennen alles sein.
Knoten = dict[str, Any]
Regelzeile = tuple[str, str]                          # ("allow" | "disallow", Pfad)
RobotsGruppe = tuple[list[str], list[Regelzeile]]     # (User-Agents, Regeln)
Ausschluss = tuple[str, str]                          # (Datei, Muster)

# ---------------------------------------------------------------- Konstanten

SKIP_DIRS = {
    "node_modules", ".git", ".astro", "_deploy", ".vercel", ".netlify",
    "coverage", ".cache", "__pycache__", "src", "venv",
}
# "src" steht drin, weil dort im ganzen Stack (Astro, Vite) Quellcode liegt,
# nie ausgelieferte Seiten. Bei einem Lauf kamen 2 der 49
# falschen Blocker aus dem toten src/-Strang. Versteckte und Unterstrich-Ordner
# (.venv, _ablage, _intern) filtert _iter_html zusaetzlich am Prefix.

LEGAL_SLUGS = ("impressum", "datenschutz", "agb", "widerruf", "cookie")
UTILITY_SLUGS = ("404", "danke", "thanks", "thank-you", "print")

VAGUE_ANCHORS = {
    "hier", "hier klicken", "klick hier", "mehr", "mehr erfahren", "weiterlesen",
    "weiter", "link", "klick", "klicken", "read more", "more", "click here",
    "mehr dazu", "hier entlang",
}

# KI-Bots nach Zweck, an den Betreiber-Quellen geprueft am 25.09.2026. Wer zitiert werden will, braucht die Such-Bots,
# nicht die Trainings-Bots. Das war bis 25.09. im Wissen und hier verwechselt.
AI_SEARCH_BOTS = ("oai-searchbot", "claude-searchbot", "perplexitybot")
AI_USER_BOTS = ("chatgpt-user", "claude-user", "perplexity-user")
AI_TRAINING_BOTS = ("gptbot", "claudebot", "google-extended", "ccbot")
AI_BOT_NOTES = {
    "perplexity-user": "haelt sich laut Perplexity meist nicht an robots.txt, die Sperre wirkt also kaum",
    "google-extended": "sperrt Gemini-Training und Gemini-Grounding, Google-Suche samt KI-Uebersichten bleibt",
    "ccbot": "Common Crawl, offenes Web-Archiv, aus dem viele Trainingsdatensaetze stammen",
}

FONT_CDN_PATTERNS = ("fonts.googleapis.com", "fonts.gstatic.com")

# Zahl + Einheit / Preis / Zeit = zitierfaehiger Fakt
FACT_RE = re.compile(
    r"(?<![\w.])\d{1,3}(?:[.\s]\d{3})*(?:[,.]\d+)?\s?"
    r"(?:mm|cm|m²|qm|m2|km|kg|g\b|t\b|€|EUR|%|W\b|kW|°C|"
    r"Std\.?|Stunden|Min\.?|Minuten|Tage?|Wochen|Monate?|Jahre?|"
    r"Stück|Stk\.?|x\b)",
    re.IGNORECASE,
)
PRICE_RE = re.compile(r"(?:ab\s+)?\d+[.,]?\d*\s?(?:€|EUR|Euro)", re.IGNORECASE)
PHONE_RE = re.compile(r"(?:\+49|00\s?49|0)[\d\s/().-]{6,}\d")
# 01.02.2024 und 12.05.26 sehen fuer die Telefon-Regex wie Nummern aus
DATE_RE = re.compile(r"^\d{1,2}\s?\.\s?\d{1,2}\s?\.\s?\d{2,4}$")
SENTENCE_RE = re.compile(r"[.!?]+(?:\s|$)")

IMG_WARN_BYTES = 300 * 1024
IMG_BLOCK_BYTES = 500 * 1024

RULE_TITLES = {
    "S1": "Title-Tag",
    "S2": "Meta-Description",
    "S3": "Heading-Geruest",
    "S4": "Canonical",
    "S5": "Schema (JSON-LD)",
    "S6": "NAP-Konsistenz",
    "S7": "Bilder",
    "S8": "robots.txt + Sitemap",
    "S9": "Echter HTML-Text",
    "S10": "Antwort-zuerst + Fakten",
    "S11": "Fremde Font-/Script-Hosts",
    "S12": "Interne Verlinkung",
    "S13": "Platzhalter statt Inhalt",
    "S14": "Ort und Leistungsseiten",
}

# S13: Attribute, in denen der echte Wert steckt, waehrend im Text nur ein
# Platzhalter steht, den erst JavaScript ersetzt. Gemessen an einer echten Seite:
# <h3 data-target="30">0</h3> liest sich fuer jeden Crawler als "0 Jahre".
VALUE_ATTRS = ("data-target", "data-count", "data-counter", "data-to",
               "data-value", "data-number", "data-num", "data-end")
# Was als Platzhalter gilt. Bewusst eng: nur Zeichen, die als Inhalt nie gemeint
# sind. "0" steht drin, weil kein Zaehler bei null startet und dort stehen bleibt.
PLACEHOLDER_TEXTS = {"0", "00", "0,0", "0.0", "0+", "-", "--", "–", "—",
                     "...", "…", "n/a", "na", "tbd", "xx", "xxx", "?"}


# ---------------------------------------------------------------- HTML-Parser

class PageParser(HTMLParser):
    """Zieht alle SEO-relevanten Elemente aus einem HTML-Dokument."""

    VOID = {"img", "br", "hr", "meta", "link", "input", "source", "area"}
    SILENT = {"script", "style", "noscript", "template", "svg"}
    # Seitenrahmen: zaehlt fuer NAP (S6), aber nicht als Seiteninhalt (S9/S10)
    CHROME = {"nav", "header", "footer", "aside"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: str | None = None
        self.metas: dict[str, str] = {}
        self.links: list[dict[str, str]] = []            # <link rel=... href=...>
        self.headings: list[tuple[int, str]] = []         # (level, text)
        self.images: list[dict[str, str | None]] = []           # dict mit src/alt/width/height/loading
        self.anchors: list[tuple[str, str]] = []          # (href, text)
        self.jsonld_raw: list[str] = []
        self.text_parts: list[str] = []
        self.content_parts: list[str] = []
        self.first_block_after_h1: str | None = None
        self.has_canvas = False
        self.has_svg = False
        self.faq_answers: list[int] = []      # Wortzahlen von Antworten nach Frage-Headings
        self.value_slots: list[dict[str, Any]] = []      # S13: Elemente, deren Wert nur im Attribut steht

        # pro Tag-Name zaehlen, damit ein verirrtes </style> nicht die
        # von <script> geoeffnete Tiefe schliesst (Codex-Review 31.07.)
        self._silent_tags: defaultdict[str, int] = defaultdict(int)
        self._chrome_tags: defaultdict[str, int] = defaultdict(int)
        self._in_title = False
        self._in_jsonld = False
        self._jsonld_buf: list[str] = []
        self._heading_stack: list[int] = []   # aktives Heading-Level
        self._heading_buf: list[str] = []
        self._collect_after_h1 = False
        self._after_h1_buf: list[str] = []
        self._in_p = False
        self._p_buf: list[str] = []
        self._in_summary = False
        self._summary_buf: list[str] = []
        self._last_heading_was_question = False
        self._anchor_stack: list[tuple[str, list[str]]] = []    # verschachtelte <a> duerfen sich nicht ueberschreiben
        self._value_slot: dict[str, Any] | None = None    # aktuell offenes Element mit Wert-Attribut (S13)

    @property
    def _silent_depth(self) -> int:
        return sum(self._silent_tags.values())

    @property
    def _chrome_depth(self) -> int:
        return sum(self._chrome_tags.values())

    # -- Hilfen ---------------------------------------------------------

    @staticmethod
    def _attrs(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
        return {k.lower(): (v if v is not None else "") for k, v in attrs}

    # -- Tags -----------------------------------------------------------

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        a = self._attrs(attrs)

        if tag == "svg":
            self.has_svg = True
        if tag == "canvas":
            self.has_canvas = True

        if tag in self.SILENT:
            if tag == "script" and a.get("type", "").lower() == "application/ld+json":
                self._in_jsonld = True
                self._jsonld_buf = []
            self._silent_tags[tag] += 1
            return

        if tag in self.CHROME:
            self._chrome_tags[tag] += 1
            return

        # S13: Element merken, dessen echter Wert in einem Attribut steckt. Nur
        # eines gleichzeitig, geschlossen wird beim ersten passenden End-Tag.
        # Zaehler sind Blatt-Elemente, tiefere Verschachtelung kommt hier nicht vor.
        if self._value_slot is None and not self._silent_depth and tag not in self.VOID:
            for key in VALUE_ATTRS:
                if a.get(key, "").strip():
                    self._value_slot = {"tag": tag, "attr": key,
                                        "value": a[key].strip(), "buf": []}
                    self.value_slots.append(self._value_slot)
                    break

        if tag == "title":
            self._in_title = True
            return

        if tag == "meta":
            key = a.get("name") or a.get("property") or a.get("http-equiv") or ""
            if key:
                self.metas[key.lower()] = a.get("content", "")
            return

        if tag == "link":
            self.links.append(a)
            return

        if tag == "img":
            self.images.append({
                "src": a.get("src", ""),
                "alt": a.get("alt"),          # None = Attribut fehlt ganz
                "width": a.get("width"),
                "height": a.get("height"),
                "loading": a.get("loading"),
                "srcset": a.get("srcset", ""),
            })
            return

        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            if not self._heading_stack:          # verschachtelte Headings: Puffer nicht kippen
                self._heading_buf = []
            self._heading_stack.append(int(tag[1]))
            return

        if tag == "a":
            self._anchor_stack.append((a.get("href", ""), []))
            return

        # summary wird wie eine Frage-Ueberschrift behandelt. Ergaenzt 03.08.2026:
        # aufklappbare FAQ (details/summary/p) ist das barrierefreie Standardmuster
        # und steht oft auf jeder Leistungsseite. Vorher zaehlte das
        # Skript dort NULL Antworten und meldete stattdessen die naechstbeste
        # Ueberschrift mit Fragezeichen, also etwa die CTA-Zeile
        # "Persoenliches Angebot?" mit 10 Woertern. Der Messwert war damit frei
        # erfunden, obwohl echte Antworten mit 45 bis 60 Woertern danebenstanden.
        if tag == "summary":
            self._in_summary = True
            self._summary_buf = []
            return

        if tag == "p":
            self._in_p = True
            self._p_buf = []
            return

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()

        if self._value_slot is not None and tag == self._value_slot["tag"]:
            self._value_slot = None

        if tag in self.SILENT:
            if tag == "script" and self._in_jsonld:
                self.jsonld_raw.append("".join(self._jsonld_buf))
                self._in_jsonld = False
            if self._silent_tags[tag] > 0:        # fremdes End-Tag ignorieren
                self._silent_tags[tag] -= 1
            return

        if tag in self.CHROME:
            if self._chrome_tags[tag] > 0:
                self._chrome_tags[tag] -= 1
            return

        if tag == "title":
            self._in_title = False
            return

        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            # nur schliessen, wenn die Ebene wirklich offen ist (<h1>...</h2> ignorieren)
            if not self._heading_stack or self._heading_stack[-1] != int(tag[1]):
                return
            level = self._heading_stack.pop()
            if self._heading_stack:              # aeussere Ueberschrift laeuft weiter
                return
            text = " ".join("".join(self._heading_buf).split())
            self.headings.append((level, text))
            self._last_heading_was_question = text.strip().endswith("?")
            if level == 1 and self.first_block_after_h1 is None:
                self._collect_after_h1 = True
                self._after_h1_buf = []
            self._heading_buf = []
            return

        if tag == "a":
            if not self._anchor_stack:
                return
            href, buf = self._anchor_stack.pop()
            self.anchors.append((href, " ".join("".join(buf).split())))
            return

        if tag == "summary":
            text = " ".join("".join(self._summary_buf).split())
            self._last_heading_was_question = text.strip().endswith("?")
            self._in_summary = False
            self._summary_buf = []
            return

        if tag == "p":
            text = " ".join("".join(self._p_buf).split())
            if text:
                if self._collect_after_h1 and self.first_block_after_h1 is None:
                    self.first_block_after_h1 = text
                    self._collect_after_h1 = False
                if self._last_heading_was_question:
                    self.faq_answers.append(len(text.split()))
                    self._last_heading_was_question = False
            self._in_p = False
            self._p_buf = []
            return

    def handle_data(self, data: str) -> None:
        if self._in_jsonld:
            self._jsonld_buf.append(data)
            return
        if self._silent_depth:
            return
        if self._in_title:
            self.title = ((self.title or "") + data)
            return

        if self._value_slot is not None:
            self._value_slot["buf"].append(data)

        self.text_parts.append(data)
        if not self._chrome_depth:
            self.content_parts.append(data)
        if self._heading_stack:
            self._heading_buf.append(data)
        if self._anchor_stack:
            self._anchor_stack[-1][1].append(data)
        if self._in_p:
            self._p_buf.append(data)
        if self._in_summary:
            self._summary_buf.append(data)

    # -- Ergebnis -------------------------------------------------------

    @property
    def visible_text(self) -> str:
        """Alles Sichtbare inklusive Navigation und Footer (fuer NAP-Abgleich)."""
        return " ".join(" ".join(self.text_parts).split())

    @property
    def content_text(self) -> str:
        """Nur der Seiteninhalt ohne nav/header/footer/aside (fuer Textmenge und Fakten)."""
        return " ".join(" ".join(self.content_parts).split())


# ---------------------------------------------------------------- Seiten-Modell

class Page:
    def __init__(self, path: Path, root: Path) -> None:
        self.path = path
        self.rel = path.relative_to(root).as_posix()
        self.url_path = self._to_url(self.rel)
        self.slug = self.url_path.strip("/").lower()
        self.error: str | None = None
        try:
            html = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            html = ""
            self.error = str(exc)
        self.raw = html
        self.parser = PageParser()
        try:
            self.parser.feed(html)
            self.parser.close()
        except Exception as exc:  # noqa: BLE001  (kaputtes HTML ist nie fatal, der Fehler steht am Befund)
            self.error = f"Parser-Fehler: {exc}"

        self.title = (self.parser.title or "").strip()
        self.description = (self.parser.metas.get("description") or "").strip()
        self.robots_meta = (self.parser.metas.get("robots") or "").lower()
        self.text = self.parser.visible_text
        self.content = self.parser.content_text
        self.word_count = len(self.content.split())
        self.full_word_count = len(self.text.split())
        self.jsonld = self._parse_jsonld()

    @staticmethod
    def _to_url(rel: str) -> str:
        if rel == "index.html":
            return "/"
        if rel.endswith("/index.html"):
            return "/" + rel[: -len("index.html")]
        return "/" + rel

    def _parse_jsonld(self) -> list[Knoten]:
        out: list[Knoten] = []
        for raw in self.parser.jsonld_raw:
            raw = raw.strip()
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                out.append({"__broken__": f"{exc.msg} (Zeile {exc.lineno})"})
                continue
            for node in self._flatten(data):
                out.append(node)
        return out

    @staticmethod
    def _flatten(data: Any) -> list[Knoten]:
        stack: list[Any] = [data]
        seen: list[Knoten] = []
        while stack:
            cur = stack.pop()
            if isinstance(cur, list):
                stack.extend(cur)
            elif isinstance(cur, dict):
                seen.append(cur)
                if "@graph" in cur and isinstance(cur["@graph"], list):
                    stack.extend(cur["@graph"])
        return seen

    @property
    def is_noindex(self) -> bool:
        return "noindex" in self.robots_meta

    @property
    def kind(self) -> str:
        s = self.slug
        base = s.rstrip("/").split("/")[-1] if s else ""
        if any(k in s for k in UTILITY_SLUGS):
            return "utility"
        if any(k in s for k in LEGAL_SLUGS):
            return "legal"
        if base.startswith("_"):
            return "utility"
        return "content"

    @property
    def canonical(self) -> str | None:
        for link in self.parser.links:
            if link.get("rel", "").lower() == "canonical":
                return link.get("href", "").strip()
        return None


# ---------------------------------------------------------------- Befund

class Finding:
    def __init__(self, rule: str, level: str, where: str, message: str) -> None:
        self.rule = rule
        self.level = level          # "blocker" | "warn"
        self.where = where
        self.message = message

    def as_dict(self) -> dict[str, str]:
        return {"regel": self.rule, "stufe": self.level,
                "fundstelle": self.where, "befund": self.message}


class Report:
    def __init__(self) -> None:
        self.findings: list[Finding] = []
        self.unchecked: dict[str, str] = {}
        self.messfehler: set[str] = set()

    def block(self, rule: str, where: str, msg: str) -> None:
        self.findings.append(Finding(rule, "blocker", where, msg))

    def warn(self, rule: str, where: str, msg: str) -> None:
        self.findings.append(Finding(rule, "warn", where, msg))

    def skip(self, rule: str, reason: str) -> None:
        self.unchecked[rule] = reason

    def absturz(self, rule: str, exc: Exception) -> None:
        """Die Regel ist abgebrochen. Anders als bei skip() ist das nie ein gruenes Ergebnis."""
        self.skip(rule, f"Messfehler: {type(exc).__name__}: {exc}")
        self.messfehler.add(rule)

    def by_rule(self, rule: str) -> list[Finding]:
        return [f for f in self.findings if f.rule == rule]

    @property
    def has_blocker(self) -> bool:
        return any(f.level == "blocker" for f in self.findings)

    @property
    def status(self) -> str:
        if self.has_blocker:
            return "ROT"
        return "UNGEPRUEFT" if self.messfehler else "GRUEN"

    @property
    def exit_code(self) -> int:
        return {"GRUEN": 0, "ROT": 1, "UNGEPRUEFT": 2}[self.status]


# ---------------------------------------------------------------- Discovery

def find_root(project: Path, muster: Sequence[str] = ()) -> tuple[Path | None, str | None, list[str]]:
    """Der Auslieferordner gewinnt, sonst der Projektordner selbst.

    Kandidaten in fester Reihenfolge: dist/ und build/ (Astro/Vite-Builds),
    out/ (Next-Export), upload/ (handgepflegte statische Seiten, so heisst
    das Auslieferpaket in manchen Projekten). Ohne den upload/-
    Eintrag mass das Skript dort den GANZEN Projektordner samt .venv-Python-
    Paketen und totem src/-Strang: 49 Blocker gemeldet, 0 echte. Die Ausgabe nennt immer, welcher Ordner gemessen wurde.

    Der Kandidatentest laeuft ueber _iter_html mit denselben Filtern wie die
    Messung selbst. Ein rohes rglob zaehlte auch Treffer in node_modules oder
    ausgeschlossenen Ordnern: ein dist/, dessen einziges HTML dort liegt,
    wurde gewaehlt und lieferte dann 0 messbare Seiten, obwohl der
    Projektordner echtes HTML hatte (Kimi-Review 21.08.2026).

    Zurueck kommen Wurzel, Modus und die Namen der uebersprungenen Kandidaten,
    die ebenfalls messbares HTML enthalten. Das faengt den stillen Wechsel:
    hat ein Projekt dist/ UND upload/, gewinnt dist ab dem ersten Build, und
    ohne diese Meldung merkt das niemand.
    """
    treffer = []
    for name in ("dist", "build", "out", "upload"):
        cand = project / name
        if cand.is_dir() and any(_iter_html(cand, muster)):
            treffer.append((cand, name))
    if treffer:
        (root, mode) = treffer[0]
        return root, mode, [n for _, n in treffer[1:]]
    if any(_iter_html(project, muster)):
        return project, "statisch", []
    return None, None, []


def load_ignore(project: Path) -> list[str]:
    """Projekteigene Ausschlussliste aus .seo-gate-ignore im Projektordner.

    Warum eine Datei statt fester Namen im Skript: die Ordner, die eine Messung
    verrauschen, heissen in jedem Projekt anders. Zum Beispiel _intern
    (interne Werkzeuge), linkedin (1200x1200-Grafikvorlagen) und _upload-hoster
    (eine vollstaendige Kopie der Seite, die jeden Title doppelt meldet).
    Gemessen am 21.08.2026: 73 Blocker, davon 0 echte.

    Ein Muster pro Zeile, relativ zur gemessenen Wurzel, # ist ein Kommentar.
    Ohne * trifft es den Ordner oder die Datei auf jeder Ebene, mit * gilt
    fnmatch. Ausgeschlossene Dateien werden gezaehlt und in der Ausgabe genannt,
    damit hier nichts still verschwindet.
    """
    f = project / ".seo-gate-ignore"
    if not f.is_file():
        return []
    muster = []
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip().strip("/")
        if line:
            muster.append(line)
    return muster


def _ignored(rel: str, muster: Sequence[str]) -> str | None:
    parts = rel.split("/")
    for pat in muster:
        if "*" in pat or "?" in pat:
            if fnmatch.fnmatch(rel, pat) or any(fnmatch.fnmatch(x, pat) for x in parts):
                return pat
        elif rel == pat or rel.startswith(pat + "/") or pat in parts:
            return pat
    return None


def _iter_html(root: Path, muster: Sequence[str] = (),
               ausgeschlossen: list[Ausschluss] | None = None) -> Iterator[Path]:
    return _iter_files(root, "*.html", muster, ausgeschlossen)


def _iter_files(root: Path, glob: str, muster: Sequence[str] = (),
                ausgeschlossen: list[Ausschluss] | None = None) -> Iterator[Path]:
    # Eine Filterkette fuer HTML und CSS. Bis 08.10.2026 hatte der CSS-Scan
    # in S11 eine eigene, die nur SKIP_DIRS kannte: so meldete er
    # _prozess/.../google.css als Blocker, obwohl _prozess in der
    # .seo-gate-ignore steht und der Ordner nie online geht.
    for path in sorted(root.rglob(glob)):
        # Nur der Pfad UNTERHALB der Wurzel darf gefiltert werden, nicht der
        # absolute. Bis 12.08.2026 lief der Vergleich ueber path.parts, also
        # ueber den ganzen Pfad ab dem Dateisystem-Anfang. Wer ein fertiges
        # Upload-Paket messen wollte, gab einen Ordner unterhalb von _deploy an,
        # und _deploy steht in SKIP_DIRS: das Werkzeug sperrte damit genau das
        # aus, worauf man es angesetzt hatte, und meldete "kein HTML gefunden"
        # statt eines Fehlers. Gemessen: 14 Dateien vorhanden,
        # 0 gelesen, Urteil UNGEPRUEFT. Wer das zurueckdreht, bekommt ein Gate,
        # das schweigend durchwinkt.
        rel = path.relative_to(root).as_posix()
        # Die projekteigene Ignore-Liste kommt VOR den Auto-Filtern dran. Sie
        # verspricht einen "Ausgelassen"-Ausweis fuer alles, was sie nennt, und
        # der Auto-Filter darunter wuerde ihr die Dateien sonst wegschnappen,
        # bevor sie gezaehlt sind (so verschwand die Zeile schon einmal
        # still, entgegen dem Kommentar in der .seo-gate-ignore).
        treffer = _ignored(rel, muster)
        if treffer:
            if ausgeschlossen is not None:
                ausgeschlossen.append((rel, treffer))
            continue
        # Versteckte Ordner (.venv, .cache) und Unterstrich-Ordner (_ablage,
        # _intern, _upload-hoster) sind nie Auslieferung, sondern Werkzeug,
        # Backup oder Kopie. Sie bleiben wie node_modules IMMER draussen, auch
        # mit --ohne-ignore. Nur ORDNER-Teile filtern, nicht den Dateinamen:
        # eine _test.html im Auslieferordner soll gemessen werden.
        ordner_teile = path.relative_to(root).parts[:-1]
        if any(part in SKIP_DIRS or part.startswith((".", "_"))
               for part in ordner_teile):
            continue
        # bei statischem Projekt kein dist doppelt einlesen
        if root.name != "dist" and "dist" in path.relative_to(root).parts:
            continue
        yield path


def load_pages(root: Path, muster: Sequence[str] = (),
               ausgeschlossen: list[Ausschluss] | None = None) -> list[Page]:
    return [Page(p, root) for p in _iter_html(root, muster, ausgeschlossen)]


# ---------------------------------------------------------------- Regeln

def rule_s1_title(pages: list[Page], rep: Report) -> None:
    seen = defaultdict(list)
    for p in pages:
        if p.kind == "utility":
            continue
        if not p.title:
            rep.block("S1", p.url_path, "kein Title-Tag")
            continue
        # noindex-Seiten (Rechtsseiten auf Entwurfs-Stand) brauchen einen
        # Title, aber keinen suchoptimierten: Laenge und Dublette misst nur,
        # was indexiert werden soll. Vorher meldete das Skript "AGB | Firma"
        # (32 Zeichen, noindex) als Blocker.
        if p.is_noindex:
            continue
        n = len(p.title)
        seen[p.title].append(p.url_path)
        if n < 30 or n > 65:
            rep.block("S1", p.url_path, f"Title {n} Zeichen (Soll 50 bis 60): \"{p.title}\"")
        elif n < 50 or n > 60:
            rep.warn("S1", p.url_path, f"Title {n} Zeichen (Soll 50 bis 60)")
    for title, urls in seen.items():
        if len(urls) > 1:
            rep.block("S1", ", ".join(urls), f"identischer Title auf {len(urls)} Seiten: \"{title}\"")


def rule_s2_description(pages: list[Page], rep: Report) -> None:
    seen = defaultdict(list)
    for p in pages:
        # noindex-Seiten tauchen in keinem Suchergebnis auf, dort gibt es
        # nichts zu beschreiben (gleiche Begruendung wie bei S1)
        if p.kind == "utility" or p.is_noindex:
            continue
        if not p.description:
            rep.block("S2", p.url_path, "keine Meta-Description")
            continue
        n = len(p.description)
        seen[p.description].append(p.url_path)
        if n < 80 or n > 170:
            rep.block("S2", p.url_path, f"Description {n} Zeichen (Soll 120 bis 160)")
        elif n < 120 or n > 160:
            rep.warn("S2", p.url_path, f"Description {n} Zeichen (Soll 120 bis 160)")
    for _desc, urls in seen.items():
        if len(urls) > 1:
            rep.block("S2", ", ".join(urls), f"identische Description auf {len(urls)} Seiten")


def rule_s3_headings(pages: list[Page], rep: Report) -> None:
    for p in pages:
        if p.kind == "utility":
            continue
        h = p.parser.headings
        h1s = [t for lvl, t in h if lvl == 1]
        if len(h1s) == 0:
            rep.block("S3", p.url_path, "kein H1")
        elif len(h1s) > 1:
            rep.block("S3", p.url_path, f"{len(h1s)} H1 statt genau einem: {h1s[:3]}")
        elif not h1s[0].strip():
            rep.block("S3", p.url_path, "H1 ist leer")

        prev = None
        for lvl, text in h:
            if prev is not None and lvl > prev + 1:
                rep.block("S3", p.url_path,
                          f"Ebenen-Sprung H{prev} auf H{lvl} bei \"{text[:40]}\"")
                break
            prev = lvl


def _als_ordner(pfad: str) -> str:
    """/kontakt und /kontakt/ sind dieselbe Seite, /datei.html bleibt eine Datei."""
    pfad = pfad or "/"
    if not pfad.endswith("/") and "." not in pfad.rsplit("/", 1)[-1]:
        pfad += "/"
    return pfad


def rule_s4_canonical(pages: list[Page], rep: Report, url_index: dict[str, Page]) -> None:
    for p in pages:
        if p.kind == "utility" or p.is_noindex:
            continue
        can = p.canonical
        if not can:
            rep.block("S4", p.url_path, "kein rel=canonical")
            continue
        parsed = urlparse(can)
        if not parsed.scheme or not parsed.netloc:
            rep.block("S4", p.url_path, f"Canonical ist nicht absolut: \"{can}\"")
            continue
        target = _als_ordner(parsed.path)
        if target not in url_index:
            rep.warn("S4", p.url_path,
                     f"Canonical zeigt auf \"{target}\", diese Seite liegt nicht im Build")
            continue
        if url_index[target].is_noindex:
            rep.block("S4", p.url_path, f"Canonical zeigt auf noindex-Seite \"{target}\"")
        elif target != p.url_path:
            rep.block("S4", p.url_path,
                      f"Canonical zeigt auf \"{target}\" statt auf sich selbst")


# Schema.org-Subtypen von LocalBusiness. Die Liste war bis 03.08.2026 zu kurz und
# hat einen falschen Blocker erzeugt: die Seite nutzt korrekt
# "AutoWash", das Skript kannte den Typ nicht und meldete "weder LocalBusiness
# noch Organization gefunden". Regel S15 erlaubt ausdruecklich Subtypen, also lag
# der Fehler im Messgeraet. Beim Ergaenzen NICHT raten: nur echte Subtypen aus
# https://schema.org/LocalBusiness aufnehmen, sonst wird aus dem Blocker ein
# stilles Durchwinken.
LOCALBUSINESS_TYPES = (
    "localbusiness",
    # Automotive
    "automotivebusiness", "autobodyshop", "autodealer", "autopartsstore", "autorental",
    "autorepair", "autowash", "gasstation", "motorcycledealer", "motorcyclerepair",
    # Bau und Handwerk
    "homeandconstructionbusiness", "electrician", "generalcontractor", "hvacbusiness",
    "housepainter", "locksmith", "movingcompany", "plumber", "roofingcontractor",
    # Gesundheit, Koerperpflege
    "healthandbeautybusiness", "beautysalon", "dayspa", "hairsalon", "healthclub",
    "nailsalon", "tattooparlor", "dentist", "medicalbusiness", "physician",
    # Gastronomie und Beherbergung
    "foodestablishment", "bakery", "barorpub", "brewery", "cafeorcoffeeshop",
    "fastfoodrestaurant", "icecreamshop", "restaurant", "winery",
    "lodgingbusiness", "bedandbreakfast", "campground", "hostel", "hotel", "motel", "resort",
    # Handel
    "store", "bookstore", "clothingstore", "computerstore", "florist", "furniturestore",
    "grocerystore", "hardwarestore", "jewelrystore", "mobilephonestore", "petstore",
    "shoestore", "sportinggoodsstore", "toystore", "shoppingcenter",
    # Dienstleistung, Buero
    "professionalservice", "legalservice", "attorney", "notary", "accountingservice",
    "financialservice", "insuranceagency", "realestateagent", "travelagency",
    "employmentagency", "drycleaningorlaundry", "selfstorage", "childcare",
    "emergencyservice", "recyclingcenter",
    # Sport und Freizeit
    "sportsactivitylocation", "exercisegym", "golfcourse", "sportsclub", "bowlingalley",
    "entertainmentbusiness",
)


def _where(urls: Iterable[str], limit: int = 3) -> str:
    """Fundstellen kompakt: erste paar Seiten, danach Zaehler."""
    urls = sorted(set(urls))
    if len(urls) <= limit:
        return ", ".join(urls)
    return ", ".join(urls[:limit]) + f" (+{len(urls) - limit} weitere)"


def _types(node: Knoten) -> list[str]:
    t = node.get("@type", "")
    if isinstance(t, list):
        return [str(x).lower() for x in t]
    return [str(t).lower()]


def _is_localbusiness(node: Knoten) -> bool:
    return any(t in LOCALBUSINESS_TYPES for t in _types(node))


def rule_s5_schema(pages: list[Page], rep: Report, project_kind: str) -> None:
    """Schema liegt meist im gemeinsamen Layout. Befunde werden deshalb projektweit
    gebuendelt statt 22x dieselbe Zeile zu melden."""
    found_lb = False
    missing_required = defaultdict(list)     # feld -> seiten
    missing_optional = defaultdict(list)

    for p in pages:
        for node in p.jsonld:
            if "__broken__" in node:
                rep.block("S5", p.url_path, f"JSON-LD ist kein gueltiges JSON: {node['__broken__']}")
        lbs = [n for n in p.jsonld if "__broken__" not in n and _is_localbusiness(n)]
        if len(lbs) > 1:
            rep.block("S5", p.url_path,
                      f"{len(lbs)} LocalBusiness-Bloecke auf einer Seite (Soll: genau einer pro Standort)")
        for node in lbs:
            found_lb = True
            for req in ("name", "address"):
                if not node.get(req):
                    missing_required[req].append(p.url_path)
            for opt in ("geo", "telephone", "openingHoursSpecification", "url", "sameAs"):
                if not node.get(opt):
                    missing_optional[opt].append(p.url_path)

    for field, urls in sorted(missing_required.items()):
        rep.block("S5", _where(urls),
                  f"LocalBusiness ohne Pflichtfeld \"{field}\" auf {len(urls)} Seiten")
    for field, urls in sorted(missing_optional.items()):
        rep.warn("S5", _where(urls),
                 f"LocalBusiness ohne empfohlenes Feld \"{field}\" auf {len(urls)} Seiten")

    has_org = any(
        "organization" in _types(n)
        for p in pages for n in p.jsonld if "__broken__" not in n
    )
    if not found_lb and not has_org:
        if project_kind == "local":
            rep.block("S5", "projektweit",
                      "weder LocalBusiness noch Organization im gesamten Build gefunden")
        else:
            rep.warn("S5", "projektweit", "keine Organization im Build gefunden")


def _norm_phone(s: str) -> str:
    """+49 30 x, 0049 30 x, +49 (0)30 x und 030 x muessen dasselbe ergeben."""
    digits = re.sub(r"\D", "", s or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("49"):
        rest = digits[2:]
        digits = rest if rest.startswith("0") else "0" + rest
    return digits


def _phone_candidates(text: str) -> list[str]:
    """Telefon-Treffer ohne Datums-Fehlalarme, mindestens 9 Ziffern (DE mit Vorwahl)."""
    out = []
    for raw in PHONE_RE.findall(text):
        cleaned = " ".join(raw.strip().rstrip(".,;:").split())
        if DATE_RE.match(cleaned):
            continue
        if len(_norm_phone(cleaned)) < 9:
            continue
        out.append(cleaned)
    return out


def rule_s6_nap(pages: list[Page], rep: Report) -> None:
    schema_phones: dict[str, str] = {}
    schema_addr: dict[str, tuple[str, str]] = {}
    for p in pages:
        for node in p.jsonld:
            if "__broken__" in node or not _is_localbusiness(node):
                continue
            tel = node.get("telephone")
            if isinstance(tel, str) and tel.strip():
                schema_phones[tel.strip()] = p.url_path
            addr = node.get("address")
            if isinstance(addr, dict):
                for key in ("streetAddress", "postalCode", "addressLocality"):
                    val = addr.get(key)
                    if isinstance(val, str) and val.strip():
                        schema_addr.setdefault(key, (val.strip(), p.url_path))

    if not schema_phones and not schema_addr:
        rep.skip("S6", "kein LocalBusiness-Schema mit NAP vorhanden, nichts zu vergleichen")
        return

    all_text = " ".join(p.text for p in pages)

    text_phones = _phone_candidates(all_text)
    for tel, where in schema_phones.items():
        norm = _norm_phone(tel)
        found = any(_norm_phone(m) == norm for m in text_phones)
        if not found:
            rep.block("S6", where,
                      f"Schema-Telefon \"{tel}\" kommt im sichtbaren Text nirgends vor")

    for key, (val, where) in schema_addr.items():
        if val.lower() not in all_text.lower():
            rep.block("S6", where,
                      f"Schema-{key} \"{val}\" kommt im sichtbaren Text nirgends vor")

    # Schreibweisen-Drift derselben Nummer projektweit
    variants: defaultdict[str, set[str]] = defaultdict(set)
    for p in pages:
        for cleaned in _phone_candidates(p.text):
            variants[_norm_phone(cleaned)].add(cleaned)
    for forms in variants.values():
        if len(forms) > 1:
            rep.block("S6", "projektweit",
                      f"dieselbe Nummer in {len(forms)} Schreibweisen: {sorted(forms)}")


def rule_s7_images(pages: list[Page], rep: Report, root: Path) -> None:
    total, modern, checked_files = 0, 0, set()
    for p in pages:
        for img in p.parser.images:
            src = img["src"]
            if not src or src.startswith("data:"):
                continue
            total += 1
            if re.search(r"\.(webp|avif)(\?|$)", src, re.IGNORECASE):
                modern += 1

            if img["alt"] is None:
                rep.block("S7", f"{p.url_path} -> {src}", "img ohne alt-Attribut")
            elif not img["alt"].strip():
                rep.warn("S7", f"{p.url_path} -> {src}",
                         "leeres alt=\"\" (nur fuer reine Deko korrekt)")

            if not img["width"] or not img["height"]:
                rep.block("S7", f"{p.url_path} -> {src}",
                          "ohne width/height im HTML (CLS-Risiko)")

            local = _resolve_asset(src, p, root)
            if local and local not in checked_files and local.is_file():
                checked_files.add(local)
                size = local.stat().st_size
                if size > IMG_BLOCK_BYTES:
                    rep.block("S7", src, f"{size // 1024} KB (Grenze 500 KB)")
                elif size > IMG_WARN_BYTES:
                    rep.warn("S7", src, f"{size // 1024} KB (Warnung ab 300 KB)")

    if total and modern / total < 0.5:
        rep.warn("S7", "projektweit",
                 f"nur {modern} von {total} Bild-Referenzen in WebP/AVIF")
    if total == 0:
        rep.skip("S7", "keine img-Elemente im Build gefunden")


def _resolve_asset(src: str, page: Page, root: Path) -> Path | None:
    if src.startswith(("http://", "https://", "//")):
        return None
    src = src.split("?")[0].split("#")[0]
    if src.startswith("/"):
        return root / src.lstrip("/")
    return (page.path.parent / src).resolve()


def _robots_groups(content: str) -> list[RobotsGruppe]:
    """robots.txt in Gruppen zerlegen: [([agents], [(allow|disallow, pfad)])].
    Aufeinanderfolgende User-agent-Zeilen bilden EINE Gruppe (RFC 9309),
    Kommentare fallen weg. Die alte Fassung hat bei jeder User-agent-Zeile
    neu angefangen und damit gestapelte Gruppen uebersehen."""
    groups: list[RobotsGruppe] = []
    agents: list[str] = []
    rules: list[Regelzeile] = []
    in_rules = False
    for raw in content.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, val = (part.strip() for part in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if in_rules:
                groups.append((agents, rules))
                agents, rules, in_rules = [], [], False
            agents.append(val.lower())
        elif key in ("allow", "disallow") and agents:
            rules.append((key, val))
            in_rules = True
    if agents:
        groups.append((agents, rules))
    return groups


def _fully_blocked(rules: list[Regelzeile]) -> bool:
    """Ganze Seite gesperrt: Disallow auf die Wurzel und kein gueltiges Allow.
    Gueltig ist ein Pfad nur mit "/" oder "*" vorne, "Allow: nonsense" hebt
    nichts auf. Jedes gueltige Allow gilt als Ausnahme, also keine Komplettsperre
    mehr (bewusst grob, Teilsperren meldet S8 nicht)."""
    root_block = any(k == "disallow" and v in ("/", "/*", "/*$") for k, v in rules)
    any_allow = any(k == "allow" and v[:1] in ("/", "*") for k, v in rules)
    return root_block and not any_allow


def _blocked_ai_bots(groups: list[RobotsGruppe]) -> dict[str, Any]:
    """Welche KI-Bots komplett gesperrt sind, getrennt nach Zweck. Mehrere Gruppen
    fuer denselben Bot werden zusammengelegt. Ein Bot ohne eigene Gruppe folgt der
    *-Gruppe: deren Komplettsperre steht nur einmal unter "alle" und wird NICHT je
    Bot in "suche"/"abruf"/"training" wiederholt. Dort stehen nur Bots mit eigener
    Komplettsperre."""
    star = [r for agents, rules in groups if "*" in agents for r in rules]
    star_blocks = _fully_blocked(star)
    out: dict[str, Any] = {"alle": star_blocks, "suche": [], "abruf": [], "training": []}
    for key, bots in (("suche", AI_SEARCH_BOTS), ("abruf", AI_USER_BOTS),
                      ("training", AI_TRAINING_BOTS)):
        for bot in bots:
            own = [r for agents, rules in groups if bot in agents for r in rules]
            if own and _fully_blocked(own):
                out[key].append(bot)
    return out


def rule_s8_robots_sitemap(_pages: list[Page], rep: Report, root: Path, url_index: dict[str, Page]) -> None:
    _pruefe_robots(rep, root)
    _pruefe_sitemap(rep, root, url_index)


def _pruefe_robots(rep: Report, root: Path) -> None:
    robots = root / "robots.txt"
    if not robots.is_file():
        rep.block("S8", "robots.txt", "robots.txt fehlt im Build")
    else:
        try:
            content = robots.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            rep.block("S8", "robots.txt", f"robots.txt nicht lesbar: {exc}")
            content = ""
        groups = _robots_groups(content)
        disallows = [val for _, rules in groups for key, val in rules
                     if key == "disallow" and val]
        for rule in disallows:
            if re.search(r"\.(css|js)|/(assets|_astro|static|js|css)/?$", rule, re.IGNORECASE):
                rep.block("S8", "robots.txt",
                          f"Disallow \"{rule}\" blockt vermutlich CSS/JS (Google muss rendern koennen)")
        if not any(line.split("#", 1)[0].strip().lower().startswith("sitemap:")
                   for line in content.splitlines()):
            rep.block("S8", "robots.txt", "kein Sitemap-Verweis in robots.txt")
        bots = _blocked_ai_bots(groups)
        if bots["alle"]:
            rep.warn("S8", "robots.txt",
                     "\"User-agent: *\" sperrt die ganze Seite. Nur auf Vorschau-Staenden richtig, "
                     "live waere sie fuer Google und jeden Bot ohne eigene Gruppe weg")
        for agent in bots["suche"]:
            rep.warn("S8", "robots.txt",
                     f"Such-Bot \"{agent}\" gesperrt: kostet Sichtbarkeit in dieser KI-Suche")
        for agent in bots["abruf"]:
            note = AI_BOT_NOTES.get(agent)
            rep.warn("S8", "robots.txt",
                     f"Abruf-Bot \"{agent}\" gesperrt: Abrufe auf Nutzerwunsch koennen scheitern"
                     + (f" ({note})" if note else ""))
        for agent in bots["training"]:
            note = AI_BOT_NOTES.get(agent, "kostet keine Sichtbarkeit in der KI-Suche")
            rep.warn("S8", "robots.txt",
                     f"Trainings-Bot \"{agent}\" gesperrt ({note}). Kundenentscheidung, "
                     "im Projekt dokumentieren")


def _pruefe_sitemap(rep: Report, root: Path, url_index: dict[str, Page]) -> None:
    sitemap_urls = _collect_sitemap_urls(root, rep)
    if sitemap_urls is None:
        rep.block("S8", "sitemap", "keine sitemap.xml / sitemap-index.xml im Build")
        return
    if not sitemap_urls:
        rep.block("S8", "sitemap", "Sitemap vorhanden, enthaelt aber null URLs")
        return

    for url in sorted(sitemap_urls):
        path = _als_ordner(urlparse(url).path)
        page = url_index.get(path)
        if page is None:
            rep.block("S8", "sitemap", f"URL \"{path}\" hat keine ausgelieferte Datei")
        elif page.is_noindex:
            rep.block("S8", "sitemap", f"noindex-Seite \"{path}\" steht in der Sitemap")
        elif page.kind == "utility":
            rep.block("S8", "sitemap",
                      f"Hilfsseite \"{path}\" steht in der Sitemap (Danke/404 gehoeren nicht rein)")

    indexable = {u for u, p in url_index.items()
                 if p.kind == "content" and not p.is_noindex}
    listed = {_als_ordner(urlparse(url).path) for url in sitemap_urls}
    for missing in sorted(indexable - listed):
        rep.warn("S8", "sitemap", f"Inhaltsseite \"{missing}\" fehlt in der Sitemap")


def _collect_sitemap_urls(root: Path, rep: Report | None = None) -> set[str] | None:
    files = sorted(root.glob("sitemap*.xml"))
    if not files:
        return None
    urls = set()
    for f in files:
        try:
            tree = ElementTree.fromstring(f.read_text(encoding="utf-8", errors="replace"))
        except (ElementTree.ParseError, OSError) as exc:
            if rep is not None:
                rep.block("S8", f.name, f"Sitemap nicht lesbar oder kein gueltiges XML: {exc}")
            continue
        for loc in tree.iter():
            if loc.tag.split("}")[-1] == "loc" and loc.text:
                text = loc.text.strip()
                if text.endswith(".xml"):
                    continue                        # Index-Verweis, Datei kommt separat
                urls.add(text)
    return urls


def rule_s9_real_text(pages: list[Page], rep: Report) -> None:
    for p in pages:
        if p.kind != "content":
            continue
        if p.word_count < 150:
            rep.block("S9", p.url_path,
                      f"nur {p.word_count} Woerter Seiteninhalt ohne Navigation und Footer "
                      f"(Minimum 150, mit Rahmen waeren es {p.full_word_count})")
        h1 = next((t for lvl, t in p.parser.headings if lvl == 1), None)
        if h1 is not None and not h1.strip():
            rep.block("S9", p.url_path, "H1 enthaelt keinen Text (nur Bild, SVG oder Canvas)")
        # nur canvas, nicht svg: Icon-SVGs sind keine Deko-Flaeche und wuerden jede Seite treffen
        if p.parser.has_canvas and p.word_count < 300:
            rep.warn("S9", p.url_path,
                     f"WebGL/Canvas-Flaeche vorhanden, aber nur {p.word_count} Woerter Inhalt")


def _count_facts(text: str) -> set[str]:
    """Zitierfaehige Fakten zaehlen. Enthaltene Treffer werden verworfen, damit
    "ab 10 EUR" nicht zusaetzlich als "10 EUR" mitzaehlt (Codex-Review 31.07.)."""
    spans = [(m.start(), m.end(), m.group(0).strip().lower())
             for m in list(FACT_RE.finditer(text)) + list(PRICE_RE.finditer(text))]
    kept: list[tuple[int, int, str]] = []
    for start, end, text_ in sorted(spans, key=lambda x: (x[0], -(x[1] - x[0]))):
        if any(start >= ks and end <= ke for ks, ke, _ in kept):
            continue
        kept.append((start, end, text_))
    return {t for _, _, t in kept}


def rule_s10_geo(pages: list[Page], rep: Report) -> None:
    for p in pages:
        if p.kind != "content":
            continue
        n_facts = len(_count_facts(p.content))
        if n_facts == 0:
            rep.block("S10", p.url_path,
                      "null zitierfaehige Fakten (Zahl mit Einheit, Preis oder Zeitangabe) im Text")
        elif n_facts < 3:
            rep.warn("S10", p.url_path, f"nur {n_facts} zitierfaehige Fakten im Text")

        first = p.parser.first_block_after_h1
        if first:
            sentences = len([s for s in SENTENCE_RE.split(first) if s.strip()])
            if sentences > 3:
                rep.warn("S10", p.url_path,
                         f"erster Textblock nach H1 hat {sentences} Saetze (Antwort-zuerst: 2 bis 3)")

    faq_pages = [p for p in pages if p.parser.faq_answers or
                 any("faqpage" in _types(n) for n in p.jsonld if "__broken__" not in n)]
    if not faq_pages:
        rep.warn("S10", "projektweit",
                 "keine FAQ gefunden, einer der starken Zitier-Hebel")
    else:
        for p in faq_pages:
            good = [w for w in p.parser.faq_answers if 40 <= w <= 60]
            if p.parser.faq_answers and not good:
                rep.warn("S10", p.url_path,
                         f"FAQ-Antworten liegen bei {p.parser.faq_answers} Woertern (Ziel 40 bis 60)")


CSS_SCAN_LIMIT = 200


def rule_s11_external_hosts(pages: list[Page], rep: Report, root: Path, muster: Sequence[str] = (),
                            ausgeschlossen: list[Ausschluss] | None = None) -> None:
    hits: defaultdict[str, list[str]] = defaultdict(list)
    for p in pages:
        for pattern in FONT_CDN_PATTERNS:
            if pattern in p.raw:
                hits[pattern].append(p.url_path)
    # Dieselbe Filterkette wie fuer HTML, am Pfad UNTER der Wurzel. Vorher lief
    # der Vergleich ueber css.parts, also den absoluten Pfad: wer ein Paket
    # unter _deploy/ mass, bekam jede CSS weggefiltert und S11 winkte still
    # durch. Gekappt wird erst NACH dem Filtern und nie still.
    css_files = list(_iter_files(root, "*.css", muster, ausgeschlossen))
    if len(css_files) > CSS_SCAN_LIMIT:
        rep.warn("S11", "projektweit",
                 f"nur {CSS_SCAN_LIMIT} von {len(css_files)} CSS-Dateien auf Fremd-Font-Hosts "
                 f"geprueft, der Rest ist ungeprueft")
    for css in css_files[:CSS_SCAN_LIMIT]:
        try:
            content = css.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            rep.warn("S11", css.relative_to(root).as_posix(),
                     f"CSS nicht lesbar, Fremd-Font-Hosts hier ungeprueft: {exc.strerror}")
            continue
        for pattern in FONT_CDN_PATTERNS:
            if pattern in content:
                hits[pattern].append(css.relative_to(root).as_posix())
    for pattern, fundorte in hits.items():
        rep.block("S11", ", ".join(sorted(set(fundorte))[:4]),
                  f"Fremd-Font-Host \"{pattern}\" im Build (Schriften lokal hosten)")

    external: defaultdict[str, set[str]] = defaultdict(set)
    for p in pages:
        for m in re.finditer(r'<script[^>]+src=["\']https?://([^/"\']+)', p.raw, re.IGNORECASE):
            external[m.group(1)].add(p.url_path)
    for host, where in external.items():
        if any(f in host for f in FONT_CDN_PATTERNS):
            continue
        rep.warn("S11", ", ".join(sorted(where)[:3]),
                 f"externes Script von \"{host}\", Consent-Pflicht pruefen")


def rule_s12_internal_links(pages: list[Page], rep: Report, url_index: dict[str, Page]) -> None:
    graph: defaultdict[str, set[str]] = defaultdict(set)
    for p in pages:
        for href, text in p.parser.anchors:
            if not href or href.startswith(("http://", "https://", "mailto:", "tel:", "#", "javascript:")):
                continue
            target = href.split("?")[0].split("#")[0]
            if not target:
                continue
            if target.startswith("/"):
                path = target
            else:
                base = p.url_path if p.url_path.endswith("/") else p.url_path.rsplit("/", 1)[0] + "/"
                path = os.path.normpath(base + target)
                if not path.startswith("/"):
                    path = "/" + path
            path = _als_ordner(path)
            if path in url_index:
                graph[p.url_path].add(path)

            label = text.strip().lower().rstrip(".!:")
            if label in VAGUE_ANCHORS:
                rep.block("S12", f"{p.url_path} -> {path}",
                          f"nichtssagender Ankertext \"{text.strip()}\"")

    start = "/" if "/" in url_index else None
    if start is None:
        rep.skip("S12", "keine Startseite (index.html) im Build gefunden")
        return

    depth, frontier, seen = {start: 0}, [start], {start}
    while frontier:
        nxt = []
        for node in frontier:
            for target in graph.get(node, ()):
                if target not in seen:
                    seen.add(target)
                    depth[target] = depth[node] + 1
                    nxt.append(target)
        frontier = nxt

    for url, page in sorted(url_index.items()):
        if page.kind != "content" or page.is_noindex:
            continue
        if url not in seen:
            rep.block("S12", url, "verwaiste Seite, kein interner Link fuehrt dorthin")
        elif depth[url] > 3:
            rep.block("S12", url, f"{depth[url]} Klicks von der Startseite entfernt (Maximum 3)")


def _as_number(text: str) -> float | None:
    """Reine Zahl aus einem Text ziehen, Tausenderpunkt und Komma egal.
    None, wenn es keine Zahl ist. Genau das ist der Schutz vor Fehlalarm:
    data-value="filter-lack" faellt hier raus."""
    t = text.strip().replace("\u00a0", " ").rstrip("+")
    t = re.sub(r"[.\s]", "", t).replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def rule_s13_platzhalter(pages: list[Page], rep: Report) -> None:
    """Der Wert steht nur im Attribut oder im JavaScript, im HTML steht eine Luege.

    Gefunden an einer echten Seite: drei Zaehler lieferten an jeden Crawler
    "0 Jahre Berufserfahrung", "0 Kunden", "0 Vertraege". S9 hat das nicht
    gesehen, weil S9 nur Textmenge misst, und S10 hat es sogar belohnt, weil
    "0 Jahre" als zitierfaehiger Fakt durchgeht. Deshalb eine eigene Regel.
    """
    for p in pages:
        if p.kind == "utility":
            continue
        gemeldet = set()
        for slot in p.parser.value_slots:
            text = " ".join("".join(slot["buf"]).split())
            wert = _as_number(slot["value"])
            if wert is None or wert == 0:
                continue                      # Attribut ohne echte Zahl, kein Fall
            # Einheit oder Zeichen hinter der Zahl darf nicht schuetzen: "0 km"
            # und "0+" sind derselbe Fehler wie "0". Gemessen an einer echten Seite,
            # wo genau der vierte Zaehler ein " km" trug und sonst durchgerutscht
            # waere. Steht eine echte Zahl im Text, ist alles in Ordnung.
            im_text = re.search(r"\d[\d.,\s]*", text)
            if im_text:
                ist_platzhalter = _as_number(im_text.group(0)) == 0
            else:
                ist_platzhalter = text.lower() in PLACEHOLDER_TEXTS

            if text and ist_platzhalter:
                gemeldet.add(text.lower())
                rep.block("S13", p.url_path,
                          f"<{slot['tag']}> zeigt im HTML \"{text}\", die echte Zahl "
                          f"{slot['value']} steht nur in {slot['attr']} und erscheint "
                          f"erst, wenn JavaScript laeuft")
            elif not text:
                rep.warn("S13", p.url_path,
                         f"<{slot['tag']}> ist im HTML leer, {slot['attr']}=\"{slot['value']}\" "
                         f"wird erst per JavaScript sichtbar")
        for lvl, h in p.parser.headings:
            t = h.strip()
            if t and t.lower() in PLACEHOLDER_TEXTS and t.lower() not in gemeldet:
                rep.block("S13", p.url_path,
                          f"H{lvl} besteht nur aus dem Platzhalter \"{t}\"")

def _namen(wert: Any) -> list[str]:
    """Namen aus einem Schema-Feld, das Text, Objekt mit name oder Liste davon sein kann."""
    if isinstance(wert, str):
        return [wert]
    if isinstance(wert, dict):
        return _namen(wert.get("name"))
    if isinstance(wert, list):
        return [n for w in wert for n in _namen(w)]
    return []


def _angebote(wert: Any, tiefe: int = 0) -> list[str]:
    """Namen der angebotenen Leistungen: itemOffered.name unter makesOffer oder
    hasOfferCatalog, auch in verschachtelten Katalogen. Katalog-Namen selbst sind
    Rubriken und zaehlen nicht."""
    if tiefe > 6:
        return []
    if isinstance(wert, list):
        return [n for w in wert for n in _angebote(w, tiefe + 1)]
    if not isinstance(wert, dict):
        return []
    out = _namen(wert.get("itemOffered")) if isinstance(wert.get("itemOffered"), dict) else []
    out += _angebote(wert.get("itemListElement"), tiefe + 1)
    return out


def _sauber(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def rule_s14_ort_und_leistungen(pages: list[Page], rep: Report) -> None:
    """Nur Warnungen (seit 08.12.2026). Zwei Messungen fuer lokale Seiten:
    steht der Ort im Title, und hat jede Leistung aus dem Schema eine eigene Seite."""
    orte, leistungen = [], []
    for p in pages:
        for node in p.jsonld:
            if "__broken__" in node or not _is_localbusiness(node):
                continue
            addr = node.get("address")
            if isinstance(addr, dict):
                orte += _namen(addr.get("addressLocality"))
            orte += _namen(node.get("areaServed"))
            leistungen += _angebote(node.get("makesOffer")) + _angebote(node.get("hasOfferCatalog"))
    orte = list(dict.fromkeys(o.strip() for o in orte if isinstance(o, str) and len(o.strip()) >= 3))
    leistungen = list(dict.fromkeys(n.strip() for n in leistungen if isinstance(n, str) and n.strip()))
    if not orte:
        rep.skip("S14", "kein LocalBusiness-Schema mit Ort, nichts zu messen")
        return

    seiten = [p for p in pages if p.kind == "content" and not p.is_noindex and p.title]
    ohne = [p.url_path for p in seiten
            if not any(_sauber(o) in _sauber(p.title) for o in orte)]
    if ohne:
        rep.warn("S14", _where(ohne),
                 f"{len(ohne)} von {len(seiten)} Seiten ohne Ort im Title "
                 f"(Muster \"Leistung in Ort\", Orte aus dem Schema: {', '.join(orte[:4])})")

    unterseiten = [p for p in seiten if p.url_path != "/"]
    if not leistungen:
        if not unterseiten:
            rep.warn("S14", "/", "One-Pager: keine eigene Seite je Leistung")
        else:
            rep.warn("S14", "Schema", "keine Leistungen im Schema (makesOffer oder hasOfferCatalog), "
                                      "Leistungsseiten deshalb nicht messbar")
        return
    for name in leistungen:
        worte = [w for w in re.split(r"[^\wäöüß]+", _sauber(name)) if len(w) >= 4] or [_sauber(name)]
        treffer = False
        for p in unterseiten:
            kopf = _sauber(p.title + " " + " ".join(t for lvl, t in p.parser.headings if lvl == 1))
            if all(w in kopf for w in worte):
                treffer = True
                break
        if not treffer:
            rep.warn("S14", "Schema", f"Leistung \"{name}\" hat keine eigene Seite "
                                      "(kein Title und kein H1 einer Unterseite nennt sie)")


def guess_project_kind(pages: list[Page]) -> str:
    """local = lokale Kundenseite (Impressum + Adresse), sonst content."""
    has_legal = any(p.kind == "legal" for p in pages)
    has_plz = bool(re.search(r"\b\d{5}\s+[A-ZÄÖÜ][a-zäöüß]+", " ".join(p.text for p in pages)))
    return "local" if (has_legal and has_plz) else "content"


# ---------------------------------------------------------------- Ausgabe

def render_text(project: Path, root: Path, mode: str | None, pages: list[Page], rep: Report,
                ausgeschlossen: Sequence[Ausschluss] = (), konkurrenten: Sequence[str] = ()) -> str:
    out = []
    out.append(f"SEO-MESSUNG: {rep.status}")
    out.append("")
    out.append(f"Projekt   {project.name}")
    out.append(f"Gemessen  {root} ({mode}, {len(pages)} HTML-Seiten)")
    if konkurrenten:
        out.append(f"ACHTUNG   auch {'/, '.join(konkurrenten)}/ enthaelt messbares HTML, "
                   f"gemessen wurde nur {mode}/. Ist das der falsche Ordner, "
                   f"den richtigen direkt als Pfad angeben.")
    if ausgeschlossen:
        gruende = sorted({pat for _, pat in ausgeschlossen})
        n_css = sum(1 for f, _ in ausgeschlossen if f.endswith(".css"))
        aufteilung = f" ({len(ausgeschlossen) - n_css} HTML, {n_css} CSS)" if n_css else ""
        out.append(f"Ausgelassen  {len(ausgeschlossen)} Dateien{aufteilung} laut .seo-gate-ignore "
                   f"({', '.join(gruende)}); messen: den Ordner direkt als Pfad angeben")
    out.append("")
    out.append(f"{'Regel':<6}{'Thema':<28}{'Ergebnis':<14}Messwert")
    out.append("-" * 92)

    for rule, name in RULE_TITLES.items():
        if rule in rep.unchecked:
            out.append(f"{rule:<6}{name:<28}{'UNGEPRUEFT':<14}{rep.unchecked[rule]}")
            continue
        items = rep.by_rule(rule)
        blockers = [f for f in items if f.level == "blocker"]
        warns = [f for f in items if f.level == "warn"]
        if blockers:
            mark, detail = "BLOCKER", f"{len(blockers)} Verstoesse"
            if warns:
                detail += f", {len(warns)} Warnungen"
        elif warns:
            mark, detail = "warn", f"{len(warns)} Warnungen"
        else:
            mark, detail = "ok", ""
        out.append(f"{rule:<6}{name:<28}{mark:<14}{detail}")

    blockers = [f for f in rep.findings if f.level == "blocker"]
    warns = [f for f in rep.findings if f.level == "warn"]

    if blockers:
        out.append("")
        out.append(f"BLOCKER ({len(blockers)})")
        out.append("-" * 92)
        for f in blockers:
            out.append(f"  [{f.rule}] {f.where}")
            out.append(f"        {f.message}")

    if warns:
        out.append("")
        out.append(f"WARNUNGEN ({len(warns)})")
        out.append("-" * 92)
        for f in warns[:40]:
            out.append(f"  [{f.rule}] {f.where}")
            out.append(f"        {f.message}")
        if len(warns) > 40:
            out.append(f"  ... und {len(warns) - 40} weitere Warnungen (--json fuer alle)")

    out.append("")
    out.append(f"Ergebnis: {len(blockers)} Blocker, {len(warns)} Warnungen, "
               f"{len(rep.unchecked)} ungeprueft.")
    if rep.messfehler:
        out.append(f"Messung unvollstaendig, abgebrochen: {', '.join(sorted(rep.messfehler))}.")
    elif not blockers:
        out.append("Kein Blocker. Off-page (GBP, Bewertungen, Verzeichnisse) bleibt Handarbeit, "
                   "das misst kein Skript.")
    return "\n".join(out)


# ---------------------------------------------------------------- Main

def main() -> int:
    ap = argparse.ArgumentParser(description="SEO-Gate: misst eine gebaute Website gegen feste Regeln")
    ap.add_argument("project", help="Projektordner oder gebaute Seite, z.B. beispiel")
    ap.add_argument("--json", action="store_true", help="maschinenlesbare Ausgabe")
    ap.add_argument("--only", help="nur bestimmte Regeln, z.B. S6,S8")
    ap.add_argument("--ohne-ignore", action="store_true",
                    help=".seo-gate-ignore ignorieren. Versteckte und Unterstrich-"
                         "Ordner bleiben trotzdem draussen; die misst man, indem "
                         "man den Ordner selbst als Pfad angibt.")
    args = ap.parse_args()

    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        print(f"Fehler: {project} ist kein Verzeichnis", file=sys.stderr)
        return 2

    muster = [] if args.ohne_ignore else load_ignore(project)
    root, mode, konkurrenten = find_root(project, muster)
    if root is None:
        print(f"SEO-MESSUNG: UNGEPRUEFT\n\nKein HTML gefunden in {project}. "
              f"Bei Astro-Projekten zuerst 'npm run build' laufen lassen.", file=sys.stderr)
        return 2

    ausgeschlossen: list[Ausschluss] = []
    pages = load_pages(root, muster, ausgeschlossen)
    if not pages:
        print(f"SEO-MESSUNG: UNGEPRUEFT\n\nKeine HTML-Seiten unter {root}.", file=sys.stderr)
        return 2

    url_index = {p.url_path: p for p in pages}
    project_kind = guess_project_kind(pages)
    rep = Report()

    only = {r.strip().upper() for r in args.only.split(",")} if args.only else None
    if only and only - RULE_TITLES.keys():
        print(f"Fehler: unbekannte Regel {', '.join(sorted(only - RULE_TITLES.keys()))}", file=sys.stderr)
        return 2

    def run(rule: str, fn: Callable[..., None], *fargs: Any) -> None:
        if only and rule not in only:
            rep.skip(rule, "per --only uebersprungen")
            return
        try:
            fn(*fargs)
        except Exception as exc:  # noqa: BLE001  (eine Regel darf nie alle killen, sie gilt dann als ungeprueft)
            rep.absturz(rule, exc)

    run("S1", rule_s1_title, pages, rep)
    run("S2", rule_s2_description, pages, rep)
    run("S3", rule_s3_headings, pages, rep)
    run("S4", rule_s4_canonical, pages, rep, url_index)
    run("S5", rule_s5_schema, pages, rep, project_kind)
    run("S6", rule_s6_nap, pages, rep)
    run("S7", rule_s7_images, pages, rep, root)
    run("S8", rule_s8_robots_sitemap, pages, rep, root, url_index)
    run("S9", rule_s9_real_text, pages, rep)
    run("S10", rule_s10_geo, pages, rep)
    run("S11", rule_s11_external_hosts, pages, rep, root, muster, ausgeschlossen)
    run("S12", rule_s12_internal_links, pages, rep, url_index)
    run("S13", rule_s13_platzhalter, pages, rep)
    run("S14", rule_s14_ort_und_leistungen, pages, rep)

    if args.json:
        print(json.dumps({
            "status": rep.status,
            "projekt": project.name,
            "gemessen": str(root),
            "modus": mode,
            "seiten": len(pages),
            "projekt_typ": project_kind,
            "ausgelassen": [{"datei": f, "muster": m} for f, m in ausgeschlossen],
            "weitere_ordner_mit_html": konkurrenten,
            "ungeprueft": rep.unchecked,
            "befunde": [f.as_dict() for f in rep.findings],
        }, ensure_ascii=False, indent=2))
    else:
        print(render_text(project, root, mode, pages, rep, ausgeschlossen, konkurrenten))

    return rep.exit_code


if __name__ == "__main__":
    sys.exit(main())
