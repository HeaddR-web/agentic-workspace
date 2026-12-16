#!/bin/bash
# Startet alle Tests. Exit 0 nur, wenn jeder einzelne bestanden ist.
cd "$(dirname "$0")" || exit 2
rot=0
lauf() {
  local name="$1"; shift
  local aus
  if aus=$("$@" 2>&1); then
    echo "ok      $name"
  else
    echo "FEHLER  $name"
    echo "$aus" | tail -n 20
    rot=1
  fi
}
lauf "repo-schranke: Erkennung und Filter" python3 werkzeuge/repo-schranke/test_repo_schranke.py
lauf "beleg-check: Selbsttest"             python3 werkzeuge/beleg-check/beleg_check.py --selbsttest
lauf "stand-check: Fälle und Sabotage"     python3 werkzeuge/stand-check/test_stand_check.py --mutanten
lauf "seo-gate: Regressionstests"          python3 werkzeuge/seo-gate/test_seo_check.py
lauf "Beispiel-Lauf mit Belegen"           python3 werkzeuge/beleg-check/beleg_check.py .planning/DIRIGENT-LAUF-beispiel.md
lauf "Falsche Fertig-Meldung erkannt"     bash -c 'python3 werkzeuge/beleg-check/beleg_check.py .planning/DIRIGENT-LAUF-falsch-fertig.md | grep -F "ROT (1 von 3 belegt)"'
[ "$rot" = 0 ] && echo "Alle Tests bestanden." || echo "Mindestens ein Test ist rot."
exit "$rot"
