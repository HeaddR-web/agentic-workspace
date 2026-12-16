---
name: dirigent
description: Zerlegt eine Aufgabe in Teilaufgaben, ordnet jede dem passenden Agenten oder Skill zu, zeigt den Plan als Tabelle und startet erst nach Freigabe. Prüft danach jedes Ergebnis selbst. Bei „kümmer dich um X", „verteil das", „mach das mit den Agenten". Nicht für Aufgaben, die ein einzelner Agent allein löst.
---

# Dirigent

Gekürzte Fassung des Skills, mit dem ich täglich arbeite. Der Dirigent ist immer die Haupt-Session, nie ein Unteragent: Agenten können unterwegs nicht zuverlässig nachfragen.

## Grundsätze

1. **Pflichtschritte führen, nicht die eigene Zerlegung.** Gibt es für die Aufgabenart einen festen Ablauf, kommen alle seine Schritte in den Plan. Trägt einer nicht, steht das als Satz da, nicht als fehlende Zeile.
2. **Fest geplant wird nur bis zur nächsten Entscheidung.** Was dahinter kommt, ist Ausblick ohne Zusage.
3. **Ein Schritt ist erst fertig, wenn sein Beleg gesehen wurde.**

## Ablauf

**1. Verstehen.** Offene Laufdatei suchen (`.planning/DIRIGENT-LAUF-*.md`) und dort weitermachen, statt neu zu planen. Fehlt etwas, ohne das der Plan nicht stimmt, jetzt fragen. Keine Platzhalter im Plan.

**2. Besetzen.** Je Schritt genau ein Zuständiger: fester Ablauf, sonst passender Agent, sonst ich selbst, sonst ausdrücklich „Lücke". Ein Agent braucht einen von drei Gründen, weil jeder Start Grundlast kostet:
- anderes Modell nötig
- unabhängiger Blick nötig
- die Arbeit liest so viel, dass der eigene Kontext leidet

**3. Modell je Schritt wählen.** Im Zweifel die kleinere Stufe. Ausnahme: Fehler, die erst spät auffallen.

| Art des Schritts | Stufe |
|---|---|
| mechanisch, Ergebnis nachzählbar | klein |
| Arbeit nach klarer Vorgabe | mittel |
| Urteil über viele Dateien, kniffliger Code | groß |

**4. Plan zeigen, dann auf das Ja warten.**

| # | Schritt | Wer | Modell | Wann | schreibt | Kosten grob | Beleg (Befehl) |
|---|---|---|---|---|---|---|---|

- Entscheidungen des Menschen sind eigene Zeilen.
- Nie zwei Schreiber auf dasselbe Ziel.
- Das Ja deckt genau die gezeigten Zeilen. Geld, Veröffentlichen und Löschen brauchen jeweils ein eigenes Ja.
- Nach dem Ja entsteht die Laufdatei mit Aufgabe, Tabelle und allen Prüfbefehlen. Sie ist das Gedächtnis des Laufs.

**5. Ausführen.** Unabhängige Schritte parallel, abhängige erst, wenn das Vorergebnis geprüft ist. Aufträge folgen der [Auftragsvorlage](auftrag-vorlage.md).

**6. Prüfen.** [beleg-check](../../werkzeuge/beleg-check) selbst laufen lassen, die mitgeschickte Ausgabe eines Agenten zählt nicht.
- Mangel: genau ein Nachbesserungsauftrag.
- Zweiter Fehlschlag: Schritt gilt als ausgefallen, der Mensch entscheidet. Nie still selbst nachbauen und als Ergebnis des Agenten ausgeben.
- Kippt ein Ergebnis den Plan: neuer Plan, neues Ja.

**7. Abschließen.** Die Schlusszeile des Beleg-Checks steht wörtlich in der Meldung. Ohne GRUEN kein „alles belegt".
