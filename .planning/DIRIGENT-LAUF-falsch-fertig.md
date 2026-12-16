# Beispiel-Lauf: Der Agent meldet „fertig"

Nachgestellter Fall mit der Beispielseite aus diesem Repo. Die Spalte „Meldung" ist die Behauptung, der Beleg-Block misst sie nach.

| # | Schritt | Meldung des Agenten | Beleg |
|---|---|---|---|
| 1 | SEO-Tests laufen durch | erledigt | B1 |
| 2 | Kein Platzhalter mehr auf der Seite | erledigt | B2 |
| 3 | Kontaktseite ohne Fehler | erledigt | B3 |

```belege
B1 [exit 0] python3 werkzeuge/seo-gate/test_seo_check.py
B2 [exit 0] python3 werkzeuge/seo-gate/seo_check.py werkzeuge/seo-gate/beispiel --only S13
B3 [= 0] cat werkzeuge/seo-gate/beispiel/kontakt.html | grep -c Fehler
```
