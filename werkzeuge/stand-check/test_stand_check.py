#!/usr/bin/env python3
"""Pruefstand fuer stand_check.py, Schwerpunkt Projektordner selbst (seit 02.12.2026).

Anlass: ein Projekt stand im Hauptordner auf VERWAIST, das Paket auf ARCHIV, und stand_check meldete "sauber, genau ein Stand gilt". Der
Projektordner selbst wurde nie gelesen.

Aufruf:  python3 test_stand_check.py            Faelle gegen das echte Skript
         python3 test_stand_check.py --mutanten zusaetzlich Sabotage: jeder Mutant
                                                 muss eine FEHLER-Zeile ausloesen
"""
import subprocess
import sys
import tempfile
from pathlib import Path

HIER = Path(__file__).resolve().parent
SKRIPT = HIER / 'stand_check.py'
HTML = '<html><head><title>x</title></head><body>x</body></html>'
GESPERRT = '<html><head><meta name="robots" content="noindex"></head><body>x</body></html>'


def lege(wurzel: Path, dateien: dict):
    for rel, inhalt in dateien.items():
        p = wurzel / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(inhalt, encoding='utf-8')


def stand(status, grund='Testgrund'):
    return f'STATUS: {status}\nGRUND: {grund}\n'


PAKET = {'_deploy/p-2026-01-01/index.html': HTML}
# (Name, Dateien, erwarteter Exit, Text der drin sein muss, Text der NICHT drin sein darf)
FAELLE = [
    ('A Hauptordner VERWAIST, Paket ARCHIV (der Anlass-Fall)',
     {'index.html': HTML, '_STAND.md': stand('VERWAIST'), **PAKET,
      '_deploy/p-2026-01-01/_STAND.md': stand('ARCHIV')},
     1, 'Kein einziger Ordner ist als GILT', 'Genau ein Stand gilt'),
    ('B Hauptordner GILT, Paket ARCHIV',
     {'index.html': HTML, '_STAND.md': stand('GILT'), **PAKET,
      '_deploy/p-2026-01-01/_STAND.md': stand('ARCHIV')},
     0, 'Genau ein Stand gilt', 'nicht sauber'),
    ('C1 Lose Seite im Hauptordner ohne Kennzeichnung macht ihn nicht zum Stand',
     {'index.html': HTML, 'dist/index.html': HTML, 'dist/_STAND.md': stand('GILT')},
     0, 'Genau ein Stand gilt', 'Projektordner selbst'),
    ('C2 Hauptordner mit unlesbarer Kennzeichnung',
     {'index.html': HTML, '_STAND.md': 'irgendwas\n'},
     1, './_STAND.md hat keine STATUS-Zeile', 'BEFUND: sauber'),
    ('D Hauptordner GILT mit robots-Sperre',
     {'index.html': HTML, 'robots.txt': 'User-agent: *\nDisallow: /\n', '_STAND.md': stand('GILT')},
     1, '. ist als GILT gekennzeichnet, traegt aber Google-Sperren', 'BEFUND: sauber'),
    ('E1 Hauptordner GILT, Unterordner GILT ist Teil davon',
     {'index.html': HTML, '_STAND.md': stand('GILT'),
      'ratgeber/index.html': HTML, 'ratgeber/_STAND.md': stand('GILT')},
     0, 'Genau ein Stand gilt', 'Mehr als ein Ordner'),
    ('E2 Hauptordner VERWAIST, Unterordner GILT widerspricht',
     {'index.html': HTML, '_STAND.md': stand('VERWAIST'),
      'ratgeber/index.html': HTML, 'ratgeber/_STAND.md': stand('GILT')},
     1, 'Das widerspricht sich', 'BEFUND: sauber'),
    ('E3 Hauptordner GILT, gesperrter GILT-Unterordner zaehlt zum Hauptordner',
     {'index.html': HTML, '_STAND.md': stand('GILT'),
      'ratgeber/index.html': HTML, 'ratgeber/robots.txt': 'Disallow: /\n',
      'ratgeber/_STAND.md': stand('GILT')},
     1, 'traegt aber Google-Sperren', 'BEFUND: sauber'),
    ('F Nur ein ARCHIV-Paket, kein Hauptordner-Stand',
     {'src/x.txt': 'x', **PAKET, '_deploy/p-2026-01-01/_STAND.md': stand('ARCHIV')},
     0, 'Kein Stand gilt', 'Genau ein Stand gilt'),
    ('G Sperre im VORSCHAU-Paket faerbt nicht auf den Hauptordner ab',
     {'index.html': HTML, '_STAND.md': stand('GILT'),
      '_deploy/v-2026-01-01/index.html': GESPERRT,
      '_deploy/v-2026-01-01/robots.txt': 'Disallow: /\n',
      '_deploy/v-2026-01-01/_STAND.md': stand('VORSCHAU')},
     0, 'Genau ein Stand gilt', 'nicht sauber'),
    ('H Quellordner und INTERN-Ordner zaehlen nicht zum Hauptordner',
     {'index.html': HTML, '_STAND.md': stand('GILT'),
      'linkedin/a/bild.html': GESPERRT, 'linkedin/b/bild.html': GESPERRT,
      'linkedin/robots.txt': 'Disallow: /\n',
      '_prozess/index.html': GESPERRT, '_prozess/robots.txt': 'Disallow: /\n',
      '_prozess/_STAND.md': stand('INTERN')},
     0, 'Genau ein Stand gilt', 'nicht sauber'),
    ('I Astro-Projekt: kein HTML im Hauptordner, dist GILT, unveraendert sauber',
     {'package.json': '{}', 'src/pages/index.astro': 'x',
      'dist/index.html': HTML, 'dist/_STAND.md': stand('GILT')},
     0, 'Genau ein Stand gilt', 'Projektordner selbst'),
    ('J1 robots.txt sperrt nur einen KI-Bot',
     {'index.html': HTML, 'robots.txt': 'User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n',
      '_STAND.md': stand('GILT')},
     0, 'Genau ein Stand gilt', 'nicht sauber'),
    ('J2 robots.txt sperrt nur Googlebot',
     {'index.html': HTML, 'robots.txt': 'User-agent: Googlebot\nDisallow: /\n',
      '_STAND.md': stand('GILT')},
     1, 'robots.txt sperrt alles', 'BEFUND: sauber'),
    ('J3 Sperre fuer gestapelte Bots gilt auch fuer alle',
     {'index.html': HTML, 'robots.txt': 'User-agent: *\nUser-agent: GPTBot\nDisallow: / # noch Vorschau\n',
      '_STAND.md': stand('GILT')},
     1, 'robots.txt sperrt alles', 'BEFUND: sauber'),
]


def lauf(skript: Path):
    fehler = 0
    for name, dateien, exit_soll, muss, darf_nicht in FAELLE:
        with tempfile.TemporaryDirectory() as t:
            projekt = Path(t) / 'projekt'
            projekt.mkdir()
            lege(projekt, dateien)
            r = subprocess.run([sys.executable, str(skript), str(projekt)],
                               capture_output=True, text=True, timeout=60)
            aus = r.stdout + r.stderr
            if 'Traceback' in aus:
                print(f'ABSTURZ {name}: {aus.strip().splitlines()[-1]}')
                fehler += 1
                continue
            gruende = []
            if r.returncode != exit_soll:
                gruende.append(f'Exit {r.returncode} statt {exit_soll}')
            if muss not in aus:
                gruende.append(f'fehlt: "{muss}"')
            if darf_nicht in aus:
                gruende.append(f'steht drin: "{darf_nicht}"')
            if gruende:
                print(f'FEHLER {name}: {"; ".join(gruende)}')
                fehler += 1
            else:
                print(f'ok     {name}')
    return fehler


MUTANTEN = [
    ('Hauptordner wird nicht mehr gelesen',
     "        gefunden.append(projekt)\n", "        pass\n"),
    ('Hauptordner misst seine Pakete mit',
     "    return messen(projekt, ausser)\n", "    return messen(projekt)\n"),
    ('GILT-Unterordner gilt als zweiter Stand',
     "    return (wurzel_status == 'GILT' and o != projekt", "    return (False and o != projekt"),
    ('Widerspruch Hauptordner gegen Unterordner faellt weg',
     "if wurzel_status in STATUS_WERTE and wurzel_status != 'GILT':", "if False:"),
    ('Schlusssatz behauptet immer genau einen Stand',
     "    if gilt:\n        print('BEFUND: sauber. Genau", "    if True:\n        print('BEFUND: sauber. Genau"),
    ('Quellordner zaehlen zum Hauptordner',
     " or u.name in QUELLORDNER)]", " or False)]"),
    ('Sperre fuer irgendeinen Bot gilt als Sperre fuer alle',
     " if bot in ('*', 'googlebot'))", ")"),
    ('Nur der letzte von mehreren gestapelten Bots zaehlt',
     "[*bots, wert] if sammelt else [wert]", "[wert]"),
]


def mutanten():
    quelle = SKRIPT.read_text(encoding='utf-8')
    offen = 0
    for name, alt, neu in MUTANTEN:
        if quelle.count(alt) != 1:
            print(f'MUTANT NICHT BAUBAR {name}: Stelle {quelle.count(alt)}x gefunden')
            offen += 1
            continue
        with tempfile.TemporaryDirectory() as t:
            kopie = Path(t) / 'stand_check.py'
            kopie.write_text(quelle.replace(alt, neu), encoding='utf-8')
            r = subprocess.run([sys.executable, __file__, '--gegen', str(kopie)],
                               capture_output=True, text=True, timeout=300)
            rot = [z for z in r.stdout.splitlines() if z.startswith('FEHLER ')]
            absturz = [z for z in r.stdout.splitlines() if z.startswith('ABSTURZ ')]
            if rot:
                print(f'gefangen   {name} ({len(rot)} FEHLER-Zeilen, z.B. {rot[0][:70]})')
            else:
                print(f'UEBERLEBT  {name}' + (' (nur Absturz, zaehlt nicht)' if absturz else ''))
                offen += 1
    return offen


if __name__ == '__main__':
    if '--gegen' in sys.argv:
        sys.exit(1 if lauf(Path(sys.argv[sys.argv.index('--gegen') + 1])) else 0)
    f = lauf(SKRIPT)
    print(f'\n{len(FAELLE) - f} von {len(FAELLE)} Faellen wie erwartet')
    o = 0
    if '--mutanten' in sys.argv:
        print()
        o = mutanten()
        print(f'\n{len(MUTANTEN) - o} von {len(MUTANTEN)} Mutanten gefangen')
    sys.exit(1 if f or o else 0)
