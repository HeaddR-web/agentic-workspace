# Repo-Schranke

Ein Hook für Claude Code, der läuft, bevor ein Agent fremden Code holt. Er erkennt die Quelle im Befehl, holt genau diesen Commit in einen Wegwerf-Ordner, scannt ihn mit [SkillSpector](https://github.com/NVIDIA/SkillSpector) und lässt Sauberes durch.

| Befehl | Reaktion |
|---|---|
| `git clone`, `gh repo clone`, `git submodule add`, `npx skills add`, `pip install git+…`, `claude plugin marketplace add` | scannen, bei ernsten Befunden nachfragen |
| `curl … \| sh` und Verwandte | immer anhalten |
| Quelle nicht erkennbar (`$URL`, Umschreibung) | anhalten, weil ungeprüft |
| alles andere | läuft ohne Verzögerung durch |

Ein Scanner meldet auch viel Harmloses, etwa Sicherheitstexte, die Angriffe nur beschreiben. Der Filter entschärft solche Treffer. Die Tests prüfen deshalb auch, dass ein Angriff nicht als Abwehrtext getarnt durchrutscht.

## Einbinden

In `.claude/settings.json`, der Scanner wird unter `~/.local/bin/skillspector` erwartet:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          { "type": "command", "command": "python3 /pfad/zu/repo_schranke.py", "timeout": 120 }
        ]
      }
    ]
  }
}
```

Mit `--codex` antwortet der Hook mit „deny" statt „ask". Fehlt der Scanner, hält er an, statt durchzuwinken.

```bash
python3 test_repo_schranke.py
```

Die Tests brauchen weder Netz noch Scanner. Sie decken Erkennung und Filter ab, nicht den Scan selbst.

**Grenze:** Pakete per Name (`npm install x`, `pip install x`) prüft der Hook nicht.
