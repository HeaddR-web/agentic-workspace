# Beleg-Check

Ein Modell, das „alle 8 Punkte erledigt" meldet, kann sich irren. Hier steht zu jedem Schritt ein Prüfbefehl mit Erwartung in der Laufdatei, und das Skript entscheidet.

````markdown
```belege
B1 [= 0] cat dist/index.html | grep -c 'Lorem ipsum'
B2 [exit 0] python3 stand_check.py kunde-x
B3 [>= 17] ls dist/*.html | wc -l
```
````

| Status | Bedeutung |
|---|---|
| BELEGT | Erwartung erfüllt |
| NICHT BELEGT | Befehl lief sauber, Erwartung nicht erfüllt |
| NICHT GEMESSEN | Befehl lief nicht sauber, zählt nie als Grün |

Der dritte Status ist der wichtige. `cat fehlt.html | grep -c Fehler` gibt `0` aus, obwohl nichts geprüft wurde. Deshalb läuft bash mit `pipefail`, und jede Fehlerausgabe macht den Beleg ungültig.

## Benutzen

Die Laufdatei heißt `DIRIGENT-LAUF-<name>.md` und liegt in `.planning/` unter dem Wurzelordner.

```bash
python3 beleg_check.py --wurzel ORDNER ORDNER/.planning/DIRIGENT-LAUF-x.md
python3 beleg_check.py --selbsttest
```

Mit `--schreiben` trägt das Skript seinen Stand selbst in die Laufdatei ein.

**Achtung:** Es führt die Befehle aus der Datei aus. Nur mit eigenen Laufdateien benutzen.

**Grenze:** Ob jeder Schritt überhaupt einen Beleg hat, prüft es nicht.
