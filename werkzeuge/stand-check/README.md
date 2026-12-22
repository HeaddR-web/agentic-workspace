# Stand-Check

In einem Projekt liegen oft mehrere Fassungen einer Website: Build, Vorschau, alte Pakete. Ein Zeitstempel sagt nicht, welche gilt. Das schreibt ein Mensch einmal in den Ordner:

```text
STATUS: GILT
GRUND: abgenommen, daraus wird gepackt
```

| Status | Bedeutung |
|---|---|
| GILT | der eine Stand, aus dem gepackt wird |
| VORSCHAU | nur für die Testumgebung, für Google gesperrt |
| VERWAIST | geht nirgendwo hin |
| ARCHIV | eingefroren |
| INTERN | nie auf einen Server |

Das Skript misst dann nach. Der teuerste Fall, den es fängt: Ein Ordner steht auf GILT, trägt aber noch `noindex` oder `Disallow: /`. Live wäre die Seite für Google unsichtbar. Eine Sperre nur für einzelne KI-Bots zählt nicht als Fehler.

```bash
python3 stand_check.py <projektordner>
python3 stand_check.py <projektordner> --setzen dist GILT "abgenommen"
python3 test_stand_check.py --mutanten
```

`--mutanten` baut acht absichtlich kaputte Fassungen des Skripts. Jede muss von mindestens einem Test erkannt werden, ein bloßer Absturz zählt nicht.
