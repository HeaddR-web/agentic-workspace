# Beispiel-Lauf

Aufgabe: Werkzeuge im Repo prüfen.

| # | Schritt | Wer | Beleg |
|---|---|---|---|
| 1 | SEO-Tests laufen | Session | B1 |
| 2 | Stand-Check-Tests laufen | Session | B2 |
| 3 | Beispielseite zeigt den Platzhalter-Fehler | Session | B3 |
| 4 | Jedes Werkzeug hat eine README | Session | B4 |

```belege
B1 [exit 0] python3 werkzeuge/seo-gate/test_seo_check.py
B2 [enthaelt 12 von 12] python3 werkzeuge/stand-check/test_stand_check.py
B3 [exit 1] python3 werkzeuge/seo-gate/seo_check.py werkzeuge/seo-gate/beispiel --only S13
B4 [= 4] ls werkzeuge/*/README.md | wc -l
```
