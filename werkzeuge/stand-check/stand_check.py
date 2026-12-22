#!/usr/bin/env python3
"""
Stand-Check fuer Website-Projekte.

Warum es das gibt: in einem Projekt ging einmal der falsche Ordner raus. Ein
Zeitstempel-Vergleich hatte als TEXT sortiert,
'31.07.' galt damit als groesser als '23.08.', der aeltere Zweig also als der neuere.

Die Lehre steckt in der Bauart dieses Skripts: ein Zeitstempel sagt NICHT, welcher
Stand gilt. Das muss ein Mensch einmal hinschreiben, und zwar in den Ordner selbst.
Dieses Skript fordert diese Kennzeichnung ein und misst danach nach, ob sie zur
Wirklichkeit im Ordner passt.

Aufruf:
    python3 stand_check.py <projektordner>
    python3 stand_check.py <projektordner> --setzen <ordner> <STATUS> "<begruendung>"

Status-Werte:
    GILT      der eine Stand, aus dem gepackt und hochgeladen wird
    VORSCHAU  darf nur auf Staging, traegt absichtlich Google-Sperren
    VERWAIST  aelterer oder abgezweigter Stand, geht nirgendwo hin
    ARCHIV    eingefroren, nur zum Nachschlagen. Jedes gebaute _deploy-Paket
              ist ARCHIV oder VORSCHAU, nie GILT: GILT ist der Bau-Stand,
              aus dem gepackt wird, nicht das fertige Paket.
    INTERN    geht nie auf einen Server. Anleitungen, Entscheidungsvorlagen,
              verworfene Design-Runden.

Rueckgabe: 0 wenn sauber, 1 wenn etwas ungekennzeichnet oder widerspruechlich ist.
"""
import itertools
import os
import re
import sys
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

STATUS_WERTE = ('GILT', 'VORSCHAU', 'VERWAIST', 'ARCHIV', 'INTERN')
MARKER = '_STAND.md'
UEBERSPRINGEN = {'node_modules', '.git', '.astro', '.venv', '__pycache__', '.vscode'}
# Ordner mit Quellen, Rohmaterial und Doku. Da liegen zwar HTML-Schnipsel drin,
# aber nichts, was jemals auf einen Server geht.
QUELLORDNER = {'src', 'public', 'docs', 'tests', 'scripts', 'linkedin', 'logo',
               'prototyp', '_ablage', '_wissen', '_reviews', 'assets',
               'Kunden_media', 'promo', 'design', 'plan'}


class Messung(NamedTuple):
    seiten: set[str]
    neueste: float  # Zeitstempel der juengsten Datei, 0 bei leerem Ordner
    gesperrt: list[str]  # was die ganze Seite fuer Google unsichtbar macht
    einzeln: list[str]  # einzelne Seiten auf noindex, normal
    formular: list[str]


class Stand(NamedTuple):
    status: str | None  # None: keine _STAND.md
    grund: str | None
    messung: Messung


def haelt_seiten(ordner: Path, tiefe: int = 3) -> bool:
    """Liegt hier eine fertige Seite drin? Gemessen, nicht am Namen geraten."""
    for p in ordner.rglob('*.html'):
        if any(teil in UEBERSPRINGEN for teil in p.parts):
            continue
        if len(p.relative_to(ordner).parts) <= tiefe:
            return True
    return False


def ausgabe_ordner(projekt: Path) -> list[Path]:
    """Alles finden, aus dem etwas rausgehen koennte.

    Bewusst NICHT ueber eine Namensliste. In einem Projekt hiess der live ausgelieferte
    Ordner `_upload-hoster`, in keiner Liste haette der gestanden. Erkannt wird
    deshalb an dem, was drinliegt: fertige HTML-Seiten.
    """
    gefunden = []
    # Der Projektordner selbst ist bei statischen Seiten der
    # Stand, aus dem gepackt wird. Bis 02.12.2026 wurde nur in Unterordnern
    # gesucht: die _STAND.md im Projektordner wurde nie gelesen, und ein Projekt
    # mit VERWAIST im Hauptordner galt als sauber.
    # Er zaehlt nur, wenn er selbst eine _STAND.md traegt: eine lose HTML-Datei im
    # Projektordner eines Astro-Projekts macht ihn noch nicht zum Stand .
    if (projekt / MARKER).exists():
        gefunden.append(projekt)
    for p in sorted(projekt.iterdir()):
        if not p.is_dir() or p.name in UEBERSPRINGEN or p.name == '_deploy':
            continue
        if p.name in QUELLORDNER:
            continue
        if haelt_seiten(p):
            gefunden.append(p)
    deploy = projekt / '_deploy'
    if deploy.is_dir():
        for p in sorted(deploy.iterdir()):
            if p.is_dir() and not p.name.startswith('.'):
                gefunden.append(p)
    return gefunden


def status_lesen(ordner: Path) -> tuple[str | None, str | None]:
    """Status und Begruendung aus der _STAND.md holen."""
    datei = ordner / MARKER
    if not datei.exists():
        return None, None
    if not datei.is_file():
        return 'KEINEDATEI', None  # FIFO oder Geraet: Lesen haengt, als Kennzeichnung ungueltig
    text = datei.read_text(encoding='utf-8', errors='replace')
    treffer = re.search(r'^STATUS:[ \t]*([A-Z]+)[ \t]*$', text, re.MULTILINE)  # GILT-unsinnig ist kein GILT
    if not treffer:
        return 'UNLESBAR', None
    grund = re.search(r'^GRUND:[ \t]*(\S.*)$', text, re.MULTILINE)  # leere Zeile greift nicht auf die naechste
    return treffer.group(1), (grund.group(1).strip() if grund else None)


def seite_gesperrt(html: str) -> bool:
    """Robots-Meta mit noindex oder none, egal in welcher Reihenfolge die Attribute stehen.

    Bis 06.10.2026 stand hier ein Muster, das name=robots VOR noindex verlangte
    und nur die ersten 4000 Zeichen las. <meta content="noindex" name="robots">
    oder ein langer Kopf mit vielen Fonts rutschten damit durch (Fund Codex).
    """
    ende = html.lower().find('</head>')
    kopf = html[:ende] if ende >= 0 else html[:200000]
    for tag in re.findall(r'<meta\b[^>]*>', kopf, re.I):
        if (re.search(r'name\s*=\s*["\']?(robots|googlebot)\b', tag, re.I)
                and re.search(r'content\s*=\s*["\']?[^"\'>]*\b(noindex|none)\b', tag, re.I)):
            return True
    return False


def robots_sperrt_alles(text: str) -> bool:
    """Gilt "Disallow: /" fuer alle oder fuer Googlebot?

    Eine Sperre nur fuer einzelne KI-Bots ist eine Entscheidung und macht die Seite
    bei Google nicht unsichtbar. Regeln ohne User-agent davor zaehlen vorsichtshalber fuer alle.
    """
    gruppen: dict[str, set[tuple[str, str]]] = {}
    bots, sammelt = ['*'], False
    for zeile in text.lstrip('\ufeff').splitlines():
        feld, _, wert = (t.strip().lower() for t in zeile.split('#', 1)[0].partition(':'))
        if feld == 'user-agent':
            bots = [*bots, wert] if sammelt else [wert]
            sammelt = True
        elif feld in ('allow', 'disallow'):
            sammelt = False
            for bot in bots:
                gruppen.setdefault(bot, set()).add((feld, wert.rstrip('*') if wert != '*' else '/'))
    return any(('disallow', '/') in regeln and ('allow', '/') not in regeln
               for bot, regeln in gruppen.items() if bot in ('*', 'googlebot'))


def dateien(ordner: Path, ausser: Iterable[Path] = ()) -> Iterator[Path]:
    """Alle Dateien unter ordner. Uebersprungene und ausgenommene Ordner werden
    gar nicht erst betreten (node_modules kostet sonst Sekunden)."""
    ausgenommen = {str(a) for a in ausser}
    for wurzel, unter, namen in os.walk(ordner):
        unter[:] = sorted(u for u in unter if u not in UEBERSPRINGEN
                          and os.path.join(wurzel, u) not in ausgenommen)
        for n in sorted(namen):
            yield Path(wurzel) / n


def messen(ordner: Path, ausser: Iterable[Path] = ()) -> Messung:
    """Nachsehen, was wirklich drinliegt, statt der Kennzeichnung zu glauben.

    ausser: Unterordner, die nicht mitzaehlen. Gebraucht fuer den Projektordner
    selbst, dessen eigene Pakete und Arbeitsordner einzeln gemessen werden.

    Beim Indexier-Schutz wird bewusst zwischen zwei Dingen getrennt. Einzelne
    Seiten auf noindex sind normale Praxis: 404, Danke-Seite, Druckansicht,
    Rechtstexte. Das ist KEIN Befund, und der Versuch, solche Seiten ueber eine
    Namensliste auszunehmen, ist am 28.08.2026 zweimal danebengegangen
    (Druckansicht, 404-Seite). Ein Befund ist nur,
    was die GANZE Seite unsichtbar macht: gesperrte Startseite, robots.txt auf
    Disallow, globale Kopfzeile, Passwortschutz.
    """
    seiten: set[str] = set()
    neueste = 0.0
    global_gesperrt: list[str] = []
    seiten_noindex: list[str] = []
    formular: list[str] = []
    for p in dateien(ordner, ausser):
        if not p.is_file():
            continue
        neueste = max(neueste, p.stat().st_mtime)
        rel = p.relative_to(ordner)
        if p.suffix in ('.html', '.htm'):
            weg = str(rel.parent) if p.stem == 'index' else str(rel.with_suffix(''))
            weg = weg.lstrip('./') or '/'
            seiten.add(weg)
            if seite_gesperrt(p.read_text(encoding='utf-8', errors='replace')):
                if weg == '/':
                    global_gesperrt.append('Startseite steht auf noindex')
                else:
                    seiten_noindex.append(weg)
        elif p.suffix == '.php':
            formular.append(str(rel))
        elif p.name == 'robots.txt':
            if robots_sperrt_alles(p.read_text(encoding='utf-8', errors='replace')):
                global_gesperrt.append('robots.txt sperrt alles')
        elif p.name == '.htaccess':
            inhalt = p.read_text(errors='replace')
            if 'X-Robots-Tag' in inhalt and 'noindex' in inhalt:
                global_gesperrt.append('.htaccess sendet noindex ueber alle Dateien')
            if 'AuthUserFile' in inhalt:
                global_gesperrt.append('.htaccess verlangt Passwort')
    # Wenn die Mehrheit der Seiten gesperrt ist, ist es keine Einzelentscheidung
    # mehr, sondern eine flaechige Sperre.
    if seiten and len(seiten_noindex) > len(seiten) / 2:
        global_gesperrt.append(f'{len(seiten_noindex)} von {len(seiten)} Seiten stehen auf noindex')
    return Messung(seiten, neueste, global_gesperrt, seiten_noindex, formular)


def setzen(projekt: Path, ordnername: str, status: str, grund: str) -> None:
    ordner = projekt / ordnername
    if not ordner.is_dir():
        sys.exit(f'Ordner {ordnername} gibt es nicht in {projekt}')
    if status not in STATUS_WERTE:
        sys.exit(f'Status muss einer von {", ".join(STATUS_WERTE)} sein')
    (ordner / MARKER).write_text(
        f'STATUS: {status}\n'
        f'GRUND: {grund}\n\n'
        f'Diese Datei sagt, ob aus `{ordnername}/` etwas rausgehen darf.\n'
        f'Sie wird von Hand gesetzt und NIE aus einem Zeitstempel abgeleitet.\n'
        f'Geprueft wird sie mit `python3 stand_check.py <projekt>`.\n',
        encoding='utf-8')
    print(f'{ordnername}/{MARKER} auf {status} gesetzt.')


def teil_der_wurzel(o: Path, projekt: Path, wurzel_status: str | None) -> bool:
    """Ein GILT-Unterordner in einem GILT-Projektordner ist ein Stueck desselben
    Stands (Beispiel: ratgeber/ geht als ratgeber/ mit ins Paket), kein zweiter."""
    return (wurzel_status == 'GILT' and o != projekt and o.parent == projekt
            and status_lesen(o)[0] == 'GILT')


def projektordner_messen(projekt: Path, ordner: list[Path], wurzel_status: str | None) -> Messung:
    """Was einzeln gemessen wird oder eine eigene Kennzeichnung traegt, zaehlt
    nicht zum Hauptordner. _deploy nie."""
    ausser = [projekt / '_deploy'] + [x for x in ordner if x != projekt]
    ausser += [u for u in projekt.iterdir() if u.is_dir()
               and ((u / MARKER).exists() or u.name in QUELLORDNER)]
    ausser = [a for a in ausser if not teil_der_wurzel(a, projekt, wurzel_status)]
    return messen(projekt, ausser)


def kennzeichnung_pruefen(rel: Path, stand: Stand) -> tuple[str, list[str]]:
    """Gibt die Ueberschrift fuer die Ausgabe und die Maengel dieses Ordners zurueck."""
    status, grund, messung = stand
    maengel = []
    if status is None:
        maengel.append(f'{rel} hat keine {MARKER}, es ist nicht erkennbar ob der Stand gilt')
        kopf = 'OHNE KENNZEICHNUNG'
    elif status == 'UNLESBAR':
        maengel.append(f'{rel}/{MARKER} hat keine STATUS-Zeile')
        kopf = 'KENNZEICHNUNG UNLESBAR'
    elif status not in STATUS_WERTE:
        maengel.append(f'{rel}/{MARKER} hat den unbekannten Status {status}, '
                       f'erlaubt sind {", ".join(STATUS_WERTE)}')
        kopf = f'UNBEKANNT {status}'
    else:
        kopf = status
    if status in STATUS_WERTE and not grund:
        maengel.append(f'{rel}/{MARKER} hat keine GRUND-Zeile')
    if status == 'GILT' and rel.parts[:1] == ('_deploy',):
        maengel.append(f'{rel} liegt unter _deploy und ist als GILT gekennzeichnet. '
                       f'Gebaute Pakete sind ARCHIV oder VORSCHAU, GILT ist der Bau-Stand.')
    if status == 'GILT' and messung.gesperrt:
        maengel.append(f'{rel} ist als GILT gekennzeichnet, traegt aber Google-Sperren. '
                       f'Auf einer Kundendomain waere die Seite unsichtbar.')
    if status == 'VORSCHAU' and not messung.gesperrt:
        maengel.append(f'{rel} ist als VORSCHAU gekennzeichnet, hat aber keine Google-Sperre. '
                       f'Eine offene Staging-Fassung tritt gegen die echte Domain an.')
    return kopf, maengel


def ordner_ausgeben(name: str, kopf: str, stand: Stand) -> None:
    m = stand.messung
    bewegt = datetime.fromtimestamp(m.neueste).strftime('%d.%m.%Y %H:%M') if m.neueste else 'leer'
    print(f'  [{kopf}] {name}')
    print(f'      {len(m.seiten)} Seiten, zuletzt bewegt {bewegt}')
    if stand.grund:
        print(f'      Grund: {stand.grund}')
    if m.formular:
        print(f'      Serverskripte: {", ".join(m.formular[:4])}')
    if m.gesperrt:
        print(f'      GANZE SEITE gesperrt durch: {"; ".join(sorted(set(m.gesperrt))[:4])}')
    if m.einzeln:
        print(f'      einzelne Seiten auf noindex (normal): {", ".join(sorted(m.einzeln)[:5])}')
    print()


def widersprueche(projekt: Path, staende: dict[Path, Stand], gilt: list[Path],
                  wurzel_status: str | None) -> list[str]:
    """Maengel, die erst im Vergleich mehrerer Ordner sichtbar werden."""
    maengel = []
    if wurzel_status in STATUS_WERTE and wurzel_status != 'GILT':
        for o, stand in staende.items():
            if stand.status == 'GILT' and o.parent == projekt:
                maengel.append(f'{o.relative_to(projekt)} ist als GILT gekennzeichnet, der Projektordner '
                               f'selbst aber als {wurzel_status}. Das widerspricht sich.')
    if len(gilt) > 1:
        maengel.append('Mehr als ein Ordner ist als GILT gekennzeichnet: '
                       + ', '.join(str(o.relative_to(projekt)) for o in gilt))
    # Ein Projekt, in dem nur noch eingefrorene Pakete und interne Ordner liegen,
    # braucht keinen GILT-Stand. Das trifft auf ausgelieferte und archivierte
    # Projekte zu und ist kein Mangel.
    aktiv = [o for o, stand in staende.items() if stand.status not in ('ARCHIV', 'INTERN')]
    if not gilt and aktiv:
        maengel.append('Kein einziger Ordner ist als GILT gekennzeichnet. '
                       'Vor dem Packen muss feststehen, welcher Stand der richtige ist.')
    return maengel


def drift_ausgeben(projekt: Path, seiten: dict[Path, set[str]]) -> None:
    """Zeigt je Ordnerpaar, welche Seiten nur auf einer Seite liegen."""
    for a, b in itertools.combinations(seiten, 2):
        nur_a, nur_b = seiten[a] - seiten[b], seiten[b] - seiten[a]
        if not nur_a and not nur_b:
            continue
        ra, rb = a.relative_to(projekt), b.relative_to(projekt)
        print(f'  Drift zwischen {ra} und {rb}:')
        if nur_a:
            print(f'      nur in {ra}: {", ".join(sorted(nur_a))}')
        if nur_b:
            print(f'      nur in {rb}: {", ".join(sorted(nur_b))}')
        print()


def pruefen(projekt: Path) -> int:
    """Prueft alle Ausgabe-Ordner, druckt den Befund und gibt den Exit-Code zurueck."""
    ordner = ausgabe_ordner(projekt)
    if not ordner:
        print(f'Keine Ausgabe-Ordner in {projekt.name} gefunden.')
        return 0

    print(f'Stand-Check: {projekt.name}\n')
    wurzel_status = status_lesen(projekt)[0] if projekt in ordner else None
    staende: dict[Path, Stand] = {}
    maengel: list[str] = []
    for o in ordner:
        messung = projektordner_messen(projekt, ordner, wurzel_status) if o == projekt else messen(o)
        staende[o] = Stand(*status_lesen(o), messung)
        rel = o.relative_to(projekt)
        kopf, eigene = kennzeichnung_pruefen(rel, staende[o])
        maengel += eigene
        ordner_ausgeben('. (Projektordner selbst)' if o == projekt else str(rel), kopf, staende[o])

    eigenstaendig = {o: stand for o, stand in staende.items() if not teil_der_wurzel(o, projekt, wurzel_status)}
    gilt = [o for o, stand in eigenstaendig.items() if stand.status == 'GILT']
    maengel += widersprueche(projekt, staende, gilt, wurzel_status)
    drift_ausgeben(projekt, {o: stand.messung.seiten for o, stand in eigenstaendig.items()
                             if stand.status in ('GILT', 'VORSCHAU')})

    if maengel:
        print('BEFUND: nicht sauber')
        for m in maengel:
            print(f'  ! {m}')
        return 1
    if gilt:
        print('BEFUND: sauber. Genau ein Stand gilt, die Kennzeichnungen passen zum Inhalt.')
    else:
        print('BEFUND: sauber. Kein Stand gilt, hier liegen nur eingefrorene und interne Ordner. '
              'Aus diesem Projekt wird nichts gepackt.')
    return 0


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    projekt = Path(sys.argv[1]).expanduser().resolve()
    if not projekt.is_dir():
        sys.exit(f'{projekt} ist kein Ordner')
    if '--setzen' in sys.argv:
        i = sys.argv.index('--setzen')
        try:
            setzen(projekt, sys.argv[i + 1], sys.argv[i + 2], sys.argv[i + 3])
        except IndexError:
            sys.exit('--setzen braucht: <ordner> <STATUS> "<begruendung>"')
        return
    sys.exit(pruefen(projekt))


if __name__ == '__main__':
    main()
