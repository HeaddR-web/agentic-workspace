# SEO-Gate

Misst eine gebaute Website offline, nur mit der Python-Standardbibliothek. Geprüft wird das ausgelieferte HTML, nicht der Quellcode.

| Regel | Thema | Regel | Thema |
|---|---|---|---|
| S1 | Title | S8 | robots.txt, Sitemap, KI-Bots |
| S2 | Meta-Description | S9 | genug echter Text im HTML |
| S3 | Überschriften | S10 | Antworten und Fakten |
| S4 | Canonical | S11 | fremde Font- und Script-Hosts |
| S5 | Schema (JSON-LD) | S12 | interne Links |
| S6 | Name, Adresse, Telefon stimmig | S13 | Platzhalter statt Inhalt |
| S7 | Bilder | S14 | Ort und Leistungsseiten (warnt nur) |

S13 stammt aus einem echten Fund: Zähler, die erst per JavaScript hochlaufen, stehen im HTML als „0 Jahre Erfahrung“. Genau das lesen Suchmaschinen, die kein JavaScript ausführen.

```bash
python3 seo_check.py beispiel        # Seite mit eingebauten Fehlern, endet rot
python3 seo_check.py <ordner> --json
python3 test_seo_check.py
```

Exit 0 heißt kein Blocker, Exit 1 mindestens einer. Exit 2 heißt, dass nicht vollständig gemessen wurde, etwa weil eine Regel abgebrochen ist. Das gilt nie als grün. Ordner, die nicht zur Seite gehören, stehen in einer `.seo-gate-ignore`. Ausgelassene Dateien nennt die Ausgabe.

**Grenze:** Das Gate ersetzt keine Inhalte und keine Arbeit außerhalb der Seite. Die Schwellen sind eigene Arbeitswerte, keine Vorgaben von Google.
