# Agentic Workspace

[![Tests](https://github.com/HeaddR-web/agentic-workspace/actions/workflows/tests.yml/badge.svg)](https://github.com/HeaddR-web/agentic-workspace/actions/workflows/tests.yml)

> **In short:** AI agents like to report "done" before it is true. These are the small tools I use to stop that: a checker that runs one proof command per claimed step, a hook that scans third-party repos before an agent fetches them, a guard against shipping the wrong build folder, and an offline SEO check. Plain Python and bash, only the repo hook needs an external scanner. Code comments and output are in German.

KI-Agenten melden gern „fertig“, bevor es stimmt. Das hier sind die Werkzeuge, mit denen ich sie daran hindere: kleine Prüfer, die messen statt zu glauben, und ein Skill, der Arbeit an mehrere Agenten verteilt und jedes Ergebnis nachprüft.

Ausgewählte, bereinigte Stücke aus meiner täglichen Arbeitsumgebung für [Claude Code](https://claude.com/claude-code). Kundennamen, Pfade und Zugangsdaten sind raus, deshalb ist das Repo eine Auswahl und kein vollständiges System.

![Der Agent meldet drei Schritte als erledigt. Die Messung bestätigt nur einen, einer ist falsch und einer ließ sich nicht messen.](bilder/beleg-check.gif)

Ein nachgestellter Fall, gemessen mit `beleg_check.py` aus diesem Repo: drei Meldungen, nur eine ist belegt. Die Rohausgabe zeigt der Lauf selbst. Zum Selberstarten liegt er [hier](.planning/DIRIGENT-LAUF-falsch-fertig.md).

## Was drin ist

| Werkzeug | Problem | Was es tut |
|---|---|---|
| [beleg-check](werkzeuge/beleg-check) | „Alles erledigt“ aus dem Gedächtnis eines Modells | Jeder Arbeitsschritt trägt einen Prüfbefehl. Das Skript führt alle aus und vergibt BELEGT, NICHT BELEGT oder NICHT GEMESSEN. Fehlt zu einem Schritt der Beleg, merkt es das nicht. |
| [repo-schranke](werkzeuge/repo-schranke) | Agenten holen fremden Code, ohne ihn zu prüfen | Hook vor `git clone`, `pip install git+…`, `npx skills add`: scannt zuerst, hält bei ernsten Befunden an. `curl … \| sh` hält er immer an. |
| [stand-check](werkzeuge/stand-check) | Der falsche Ordner geht an den Kunden | Jeder Ausgabeordner trägt einen von Hand gesetzten Status. Das Skript prüft, ob er zum Inhalt passt. |
| [seo-gate](werkzeuge/seo-gate) | SEO-Urteile nach Gefühl | Misst eine gebaute Website offline gegen 13 Blocker-Regeln, dazu eine Regel, die nur warnt. |
| [dirigent](skills/dirigent) | Eine Aufgabe, viele Agenten, kein Überblick | Skill: Plan mit Zuständigen, Modell und Beleg je Schritt, Start erst nach Freigabe. |

## Drei Grundsätze

1. **Ein Schritt ist fertig, wenn sein Beleg gesehen wurde.** „Der Agent meldet fertig“ ist eine Behauptung.
2. **Nicht gemessen ist kein Grün.** Bricht eine Prüfung ab, steht das da, statt still durchzugehen.
3. **Der Mensch entscheidet an festen Stellen:** Richtung, Geld, alles nach außen.

## Ausprobieren

Python 3.12 oder neuer und bash genügen, die Werkzeuge brauchen keine weiteren Pakete. Nur die Repo-Schranke braucht für echte Scans zusätzlich einen Scanner (siehe dort).

```bash
bash pruefe_alles.sh
```

Das startet alle Tests. Auf GitHub laufen sie bei jedem Push, dazu ein Linter (`ruff`), eine Typprüfung (`mypy`) und eine Messung der Testabdeckung. Diese drei stehen in `requirements-dev.txt` und sind nur zum Entwickeln nötig. Beim Stand-Check gehören Sabotage-Läufe dazu: Das Skript wird absichtlich kaputt gemacht, und die Tests müssen es merken.

```bash
python3 werkzeuge/seo-gate/seo_check.py werkzeuge/seo-gate/beispiel
python3 werkzeuge/beleg-check/beleg_check.py .planning/DIRIGENT-LAUF-beispiel.md
python3 werkzeuge/beleg-check/beleg_check.py .planning/DIRIGENT-LAUF-falsch-fertig.md
```

Der erste Befehl misst eine Beispielseite mit eingebauten Fehlern und endet deshalb rot. Der zweite prüft einen kleinen Beispiel-Lauf, der dritte den Fall aus dem Bild und endet ebenfalls rot.

## Wie es entstanden ist

Ich bin Business Analyst und baue mit KI-Agenten: Problem, Regeln und Abnahmekriterien kommen von mir, den Code schreibt überwiegend Claude Code, ein zweites Modell liest gegen. Viele Kommentare im Code halten fest, welcher echte Fehler zu einer Regel geführt hat.

## Grenzen

- Die Werkzeuge schützen vor Versehen, nicht vor Angreifern. Wer einen Shell-Befehl absichtlich tarnt, kommt an einer Textprüfung vorbei.
- Entwickelt und getestet auf macOS. Windows ist nicht vorgesehen.
- Kommentare und Ausgaben sind deutsch.

---

[MIT-Lizenz](LICENSE): benutzen, ändern und weitergeben ist erlaubt.
