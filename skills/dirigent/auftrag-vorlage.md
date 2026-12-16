# Auftragsvorlagen für Agenten

Aus Läufen, die schiefgingen: Der Fehler lag fast nie am Modell, sondern am Auftrag. Ein Agent meldete „keine weiteren Stellen", ohne gesucht zu haben. Ein Prüfer gab nach zehn Sekunden frei, weil mein Urteil schon im Auftrag stand.

## Arbeiter: ändert etwas

```text
Projekt: <Pfad>
Aufgabe: <Wortlaut>
Schreiben darfst du nur: <Dateien>
Nicht: <was ausgeschlossen ist>

Fertig ist es erst, wenn dieser Befehl das Erwartete liefert.
Führ ihn am Ende selbst aus und schick die Ausgabe wörtlich mit:
  <Prüfbefehl>   (erwartet: <Erwartung>)

Regeln:
- Keine Zahl fest eintippen, die sich aus Daten ergibt.
- „Keine weiteren Stellen" nur mit Suchbefehl und Ausgabe.
- Was du nicht geprüft hast, heißt „ungeprüft", nicht „ok".

Antwort: höchstens 15 Zeilen. Was geändert, Ausgabe, was offen ist,
wo du unsicher bist.
```

## Prüfer: urteilt, ändert nichts

```text
Prüfe: <Dateien, Bilder, URL>
Kriterien: <Regelwerk>

Kontrollfrage, zuerst beantworten:
  <nur beantwortbar, wenn das Material angesehen wurde>

Antwort: Kontrollfrage, dann Verdikt und Mängel mit konkretem Fix.
```

Eigene Messwerte als Urteil und Sätze wie „passt es jetzt?" gehören nicht hinein. Der Prüfer bekommt Material und Kriterien, keine Schlussfolgerung.

**Abnahme:** Ist die Kontrollfrage falsch beantwortet oder fehlt sie, gilt das Ergebnis als „nicht geprüft".
