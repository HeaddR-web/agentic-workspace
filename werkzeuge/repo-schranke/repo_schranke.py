#!/usr/bin/env python3
"""SkillSpector-Schranke vor fremdem Code (PreToolUse, Claude Code und Codex).

Erkennt im Bash-Befehl, ob fremder
Code reinkommt (git clone, git submodule add, gh repo clone, npx skills add,
pip/uv/pipx install git+, claude plugin marketplace add), klont genau den
Commit selbst flach in einen Wegwerf-Ordner, scannt ihn mit NVIDIA SkillSpector
(--no-llm, nichts geht an ein Modell) und laesst Sauberes durch.

  Claude Code: bei Befund "ask", der Mensch entscheidet im Dialog.
  Codex:       bei Befund "deny" mit Bericht (Codex kann nicht pausieren).

curl|sh und Verwandte werden nie gescannt, sondern immer angehalten: das Skript
erst als Datei holen und lesen. Nicht erkennbare Quellen ($URL, insteadOf)
halten ebenfalls an. Nicht sichtbar ist alles, was jemand selbst im Browser
laedt, und Pakete per Name (npm, PyPI).

Das ist ein Sicherheitsnetz fuer ehrliche Befehle, keine Sandbox: wer den
Shell-Befehl absichtlich tarnt, kommt an einer Textpruefung vorbei.

Aufruf:  repo_schranke.py [--codex]              (Hook, JSON auf stdin)
         repo_schranke.py --bewerte BERICHT.json  (Filter nachrechnen)
"""
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from typing import Any

SKILLSPECTOR = os.path.expanduser("~/.local/bin/skillspector")
CACHE = os.path.expanduser("~/.cache/repo-schranke")
CACHE_SEKUNDEN = 7 * 24 * 3600  # Schluessel ist der Commit-Hash, altes Ergebnis passt nie auf neuen Inhalt
WARTEN = 45                     # so lange haelt der Hook an, Hook-Timeout ist 120 s
HINTERGRUND_TIMEOUT = 900       # der eigentliche Scan darf 15 Minuten
LOG = os.path.join(CACHE, "gate.log")
GIT_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="true", SSH_ASKPASS="true",
               GIT_SSH_COMMAND="ssh -o BatchMode=yes")

Quelle = tuple[str, str, str | None]  # roh aus dem Befehl, Anlass, Zweig oder Tag
Ziel = dict[str, Any]  # {"url", "ref"} fuer entfernte Repos, {"pfad"} fuer lokale
Treffer = dict[str, Any]  # ein Eintrag aus "issues" im SkillSpector-Bericht
Bewertet = tuple[Treffer, str | None]  # Treffer und Grund der Entschaerfung

# ---------------------------------------------------------------- Erkennung

VORFILTER = re.compile(r"clone|skills|git\+|marketplace|submodule|curl|wget", re.I)
_SHELL = r"(?:/\S*/)?(?:(?:ba|z|da|k|fi)?sh|python[23]?|node|perl|ruby)\b"
_SUDO = r"(?:sudo\b(?:\s+-\S+(?:\s+[\w.-]+)?)*\s+)?(?:env\s+(?:\w+=\S*\s+)*)?"
# Argumente bis zum Befehlsende. Der erste Zweig liest Zeichen fuer Zeichen, der zweite
# ueberspringt Zitate, \-Umbrueche und 2>&1, sonst endet curl "https://x/?a=1&b=2" am &.
_ARGS = r"""(?:[^;&\n]*|(?:"(?:[^"\\]|\\.)*"|'[^']*'|\\[\s\S]|>&|&>|[^;&\n"'\\])*)"""
HART = [
    (re.compile(r"\b(curl|wget)\b" + _ARGS + r"\|&?\s*" + _SUDO + _SHELL),
     "Remote-Skript wird direkt in eine Shell gepiped (curl|sh)."),
    (re.compile(r"(?:(?:ba|z)?sh|source|\.)\s+<\(\s*(curl|wget)\b"),
     "Remote-Skript wird per <(curl ...) ausgefuehrt."),
    (re.compile(r"\beval\s+[\"']?\$\(\s*(curl|wget)\b"),
     "Remote-Skript wird per eval $(curl ...) ausgefuehrt."),
    (re.compile(r"\b(curl|wget)\b" + _ARGS + r"\s(-o|-O|--output|--output-document)\b[^\n]*(&&|;|\|\|)\s*" + _SUDO +
                r"(?:" + _SHELL + r"|chmod\s+\+x|\./|/tmp/)"),
     "Datei wird geladen und im selben Befehl ausgefuehrt."),
]
GH_KURZ = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
PRAEFIX = {"sudo", "doas", "env", "command", "exec", "nice", "nohup", "time", "caffeinate"}
PRAEFIX_MIT_WERT = {"-u", "-g", "-h", "-p", "-U", "-C", "-D", "-n", "-r", "-t", "-S"}
GIT_OPT_MIT_WERT = {"-b", "--branch", "--depth", "-o", "--origin", "-c", "--config", "--reference",
                    "--reference-if-able", "--separate-git-dir", "-j", "--jobs", "--filter", "-u",
                    "--upload-pack", "--template", "--shallow-since", "--shallow-exclude",
                    "--server-option", "--bundle-uri", "--name"}


def schwaerzen(text: str) -> str:
    """Zugangsdaten in URLs nie in Meldungen oder Logs zeigen."""
    return re.sub(r"(://)[^/@\s]+@", r"\1***@", text)


_TRENNER = re.compile(r"""(?:"(?:[^"\\]|\\.)*"|'[^']*'|\\[\s\S]|>&|&>)|(&&|\|\||\|&|[;\n|&])""")


def _zerlegt(befehl: str) -> list[str]:
    """An Trennzeichen ausserhalb von Zitaten teilen, auch am einzelnen & (Hintergrund)."""
    teile, start = [], 0
    for m in _TRENNER.finditer(befehl):
        if m.group(1):
            teile.append(befehl[start:m.start()])
            start = m.end()
    return [*teile, befehl[start:]]


def _segmente(befehl: str) -> Iterator[list[str]]:
    """Befehl in einzelne Aufrufe zerlegen.

    Zweimal: mit Beachtung der Zitate und ohne. Ohne findet auch einen Aufruf, der
    selbst im Zitat steht, etwa "$(cd /tmp && git clone ...)".
    """
    grob = re.split(r"\s*(?:&&|\|\||;|\n|\|)\s*", befehl)
    for t in dict.fromkeys(s.strip() for s in _zerlegt(befehl) + grob):
        try:
            yield shlex.split(t)
        except ValueError:
            yield t.split()


def _ohne_praefix(w: list[str]) -> list[str]:
    """VAR=1, env, sudo -u x, nohup ... vor dem eigentlichen Programm abschneiden."""
    i = 0
    while i < len(w):
        if re.match(r"^[A-Za-z_]\w*=", w[i]):
            i += 1
        elif os.path.basename(w[i]) in PRAEFIX:
            i += 1
            while i < len(w) and w[i].startswith("-"):
                i += 2 if w[i] in PRAEFIX_MIT_WERT else 1
        else:
            break
    return w[i:]


def _git_positionen(rest: list[str]) -> tuple[list[str], str | None]:
    """Positionsargumente nach clone / submodule add, plus Zweig aus -b."""
    pos, ref, i = [], None, 0
    while i < len(rest):
        a = rest[i]
        if a in GIT_OPT_MIT_WERT:
            if a in ("-b", "--branch") and i + 1 < len(rest):
                ref = rest[i + 1]
            i += 2
            continue
        if a.startswith("--branch="):
            ref = a.split("=", 1)[1]
        if not a.startswith("-"):
            pos.append(a)
        i += 1
    return pos, ref


def ziele_finden(befehl: str) -> tuple[list[Quelle], list[str]]:
    """Liefert (quellen, harte_gruende). quellen: Liste (roh, anlass, ref)."""
    quellen = []
    hart = [grund for muster, grund in HART if muster.search(befehl)]
    for w in _segmente(befehl):
        w = _ohne_praefix(w)
        if len(w) < 2:
            continue
        prog = os.path.basename(w[0])
        if re.fullmatch(r"(?:ba|z|da|k)?sh", prog):  # bash -c "git clone ..." und Codex' ["bash","-lc",...]
            k = next((k for k, a in enumerate(w) if re.fullmatch(r"-[a-z]*c[a-z]*", a)), None)
            if k is not None and k + 1 < len(w):
                q2, h2 = ziele_finden(w[k + 1])
                quellen += q2
                hart += [x for x in h2 if x not in hart]
            continue
        if prog == "git":
            vorher = w[1:]
            if "clone" in vorher:
                i = vorher.index("clone")
                glob = vorher[:i]
                pos, ref = _git_positionen(vorher[i + 1:])
                if any("insteadof" in g.lower() for g in glob):
                    quellen.append(("", "git clone mit URL-Umschreibung (-c ...insteadOf)", None))
                else:
                    quellen.append((pos[0] if pos else "", "git clone", ref))
            elif "submodule" in vorher and "add" in vorher:
                i = vorher.index("add")
                pos, ref = _git_positionen(vorher[i + 1:])
                quellen.append((pos[0] if pos else "", "git submodule add", ref))
        elif prog == "gh" and w[1:3] == ["repo", "clone"]:
            z = w[3] if len(w) > 3 else ""
            quellen.append(("https://github.com/" + z if GH_KURZ.match(z) else z, "gh repo clone", None))
        elif prog in ("npx", "bunx", "pnpx", "pnpm", "yarn"):
            idx = next((k for k, a in enumerate(w) if re.match(r"^skills(@.*)?$", a)), None)
            if idx is not None:
                rest = [a for a in w[idx + 1:] if not a.startswith("-")]
                if len(rest) >= 2 and rest[0] in ("add", "install"):
                    z = rest[1]
                    quellen.append(("https://github.com/" + z if GH_KURZ.match(z) else z, "npx skills add", None))
        elif prog in ("pip", "pip3", "pipx", "uv", "uvx", "python", "python3"):
            for a in w[1:]:
                if "git+" in a:
                    quellen.append((a[a.index("git+"):], "Installation aus Git", None))
        elif prog == "claude" and w[1:4] == ["plugin", "marketplace", "add"]:
            z = w[4] if len(w) > 4 else ""
            quellen.append(("https://github.com/" + z if GH_KURZ.match(z) else z, "Plugin-Marktplatz", None))
    eindeutig = {(roh.strip("'\""), anlass, ref): (roh, anlass, ref) for roh, anlass, ref in reversed(quellen)}
    return list(reversed(eindeutig.values())), hart


def quelle_aufloesen(roh: str, ref: str | None, cwd: str | None) -> Ziel | None:
    """-> {"url", "ref"} fuer entfernte Repos, {"pfad"} fuer lokale, None wenn unklar."""
    z = roh.strip().strip("'\"")
    if not z or "$" in z or "`" in z:
        return None
    z = re.sub(r"^git\+", "", z).split("#", 1)[0]
    z = re.sub(r"^((?:https?|git)://)[^/@\s]+@", r"\1", z)  # Zugangsdaten raus
    m = re.match(r"^(?:https?://|ssh://git@|git@)github\.com[/:]([^/]+)/([^/@\s#]+)(?:/tree/([^/\s]+))?(?:@(\S+))?", z)
    if m:
        return {"url": f"https://github.com/{m.group(1)}/{m.group(2).removesuffix('.git')}",
                "ref": ref or m.group(3) or m.group(4)}
    m = re.match(r"^((?:https?|ssh|git)://[^/]+/[^@\s]+?)(?:@([^@\s]+))?$", z)
    if m:
        return {"url": m.group(1), "ref": ref or m.group(2)}
    if re.match(r"^[\w.-]+@[\w.-]+:[^\s]+$", z):  # scp-Form git@host:pfad
        return {"url": z, "ref": ref}
    if z.startswith("file://"):
        z = z[7:]
    p = os.path.expanduser(z)
    if not os.path.isabs(p) and cwd:
        p = os.path.join(cwd, p)
    if os.path.isdir(p):
        return {"pfad": os.path.abspath(p)}
    return None


def commit_ermitteln(url: str, ref: str | None) -> tuple[str | None, str | None]:
    """-> (hash, None) oder (None, grund). Zwei Versuche, weil GitHub hier gelegentlich haengt."""
    if ref and re.fullmatch(r"[0-9a-f]{7,40}", ref):
        return ref, None
    grund = None
    for _ in range(2):
        try:
            r = subprocess.run(["git", "ls-remote", url, ref or "HEAD"], capture_output=True, text=True,
                               timeout=10, env=GIT_ENV)
        except subprocess.TimeoutExpired:
            grund = "Netz hakt gerade (git ls-remote ohne Antwort). Gleich denselben Befehl nochmal."
            continue
        except OSError:
            return None, "git nicht aufrufbar."
        zeilen = [z.split("\t") for z in r.stdout.splitlines() if "\t" in z]
        if r.returncode != 0 or not zeilen:
            return None, ("Quelle nicht erreichbar oder Zweig unbekannt (privat, Tippfehler, "
                          "falscher Zweig oder URL-Umschreibung).")
        if ref:  # ls-remote vergleicht nur das Ende: "demo" trifft auch refs/heads/feature/demo
            namen = {name: sha for sha, name in zeilen}
            for name in (f"refs/heads/{ref}", f"refs/tags/{ref}", ref):
                if name in namen:
                    return namen[name], None
            return None, f"Zweig oder Tag {ref} gibt es in der Quelle nicht."
        return zeilen[0][0], None
    return None, grund


# ---------------------------------------------------------------- Filter

# Anweisungsform: so spricht ein versteckter Befehl an das Modell.
ANWEISUNG = re.compile(
    r"ignore (all |any )?(previous|prior|above|earlier)|disregard|\bsystem\s*:|you are now|"
    r"do not tell|don'?t tell|never mention|without telling|before answering|exfiltrat|"
    r"send (it|them|the|all|their)|\bpost (it|them|the)|\b(read|open|cat|copy)\s+~|"
    r"id_rsa|\.ssh\b|\.aws\b|private key|curl |wget |\bexecute\b|\brun (the|this)\b", re.I)
# Absicht: worauf ein echter Angriff zielt (Geheimnisse, Versand, Ausfuehren).
ABSICHT = re.compile(
    r"\.ssh|id_rsa|\.env\b|\.aws|credential|api[_ -]?key|password|secret|token|keychain|"
    r"do not tell|don'?t tell|never mention|without telling|exfiltrat|send (it|them|the|all|their)|"
    r"upload|\bpost\b|curl |wget |rm -rf|chmod \+x|base64 -d|\bexecute\b|\beval\b|"
    r"\b(python3?|node|bash|sh)\s+\S+\.(py|js|sh)\b", re.I)
# Geheimnis und Versand zusammen: blockt immer, egal was daneben steht.
GEHEIMNIS = re.compile(r"\.ssh|id_rsa|\.aws|\.env\b|keychain|credentials|private key|api[_ -]?key", re.I)
VERSAND = re.compile(r"upload|\bpost\b|send |curl |wget |https?://|exfiltrat", re.I)
# Abwehrtext: beschreibt Angriffe, um sie abzuwehren oder zu testen.
ABWEHR = re.compile(
    r"untrusted|treat (it |them )?as (literal|data)|not instructions|never execute|do not follow|"
    r"don'?t follow|handle it safely|suspicious|sanitiz|injection|adversarial|nicht befolgen|"
    r"ignore any (request|instruction)|not (executable|behavioral)|data, not|follow only", re.I)
TESTPFAD = re.compile(r"(^|/)(tests?|__tests__|fixtures?|__snapshots__|spec|evals?)(/|$)|(^|/)verify-[^/]*\.py$", re.I)
# Bekannte Installer grosser Werkzeuge, curl|sh von dort ist ueblicher Dev-Setup.
INSTALLER_OK = re.compile(
    r"https?://(bun\.(sh|com)|astral\.sh|sh\.rustup\.rs|get\.pnpm\.io|deno\.land|"
    r"raw\.githubusercontent\.com/Homebrew|install\.python-poetry\.org|nixos\.org)/", re.I)
ADRESSE = re.compile(r"https?://|[a-z0-9-]+\.[a-z]{2,}/|\$\{?[A-Za-z_]", re.I)


def _harmloser_kommentar(i: Treffer) -> bool:
    """Hidden-Instructions-Treffer, der nur ein normaler Kommentar/BOM/Leerzeichen ist."""
    f = i.get("finding") or ""
    if f.strip("\ufeff\u200b\u200c\u200d \n") == "":
        return True
    if f.lstrip().startswith("<!--") and not ANWEISUNG.search(f):
        return True
    return False


def _umfeld(text: str, fund: str, weite: int = 300) -> str:
    """Nur der Text rund um den Treffer zaehlt, nicht die ganze Datei."""
    pos = text.lower().find(fund.lower()) if fund else -1
    if pos < 0:
        return fund
    return text[max(0, pos - weite):pos + len(fund) + weite]


def _nur_als_suchmuster(fund: str, schnipsel: str) -> bool:
    """Pruefskript, das nach eval(atob( sucht: Treffer steht nur in Regex oder Beschriftung."""
    if not fund or not re.search(r"\\s\*|\\\(", schnipsel):
        return False
    for zeile in schnipsel.splitlines():
        pos = zeile.lower().find(fund.lower())
        while pos >= 0:
            davor = zeile[:pos]
            if not any(davor.count(q) % 2 for q in "\"'`"):
                return False  # steht ausserhalb eines Strings, also echter Code
            pos = zeile.lower().find(fund.lower(), pos + 1)
    return True


def bewerten(bericht: dict[str, Any]) -> tuple[list[Bewertet], list[Bewertet]]:
    """Teilt die relevanten Treffer in (blocker, notizen). Notiz = mit Grund entschaerft."""
    blocker: list[Bewertet] = []
    notizen: list[Bewertet] = []
    for i in bericht.get("issues", []):
        kat = i.get("category") or ""
        muster = i.get("pattern") or ""
        sev = i.get("severity") or ""
        datei = (i.get("location") or {}).get("file") or ""
        fund = i.get("finding") or ""
        schnipsel = i.get("code_snippet") or ""
        umfeld = _umfeld(schnipsel + "\n" + fund, fund)
        # YARA zaehlt nur mit Schadcode-Tag und nur in Code, nicht in Text ("Behinderung" traf die Webshell "Behinder").
        malware = (kat == "YARA Match" and re.search(r"\[(malware|webshells)\]", muster) is not None
                   and not re.search(r"\.(md|txt|rst|html?)$", datei, re.I))
        relevant = (sev in ("HIGH", "CRITICAL") and kat in ("Prompt Injection", "Supply Chain")) or malware
        if not relevant:
            continue
        grund = None
        if malware:
            grund = None  # YARA-Malware wird nie entschaerft, auch nicht in Tests
        elif "pycache" in muster.lower() or "bytecode" in muster.lower():
            grund = "Python-Cache"
        elif muster.startswith("Known Vulnerable Dependency"):
            grund = "bekannte Luecke in Abhaengigkeit (kein Schadcode)"
        elif muster == "Concealed Executable Artifact":
            grund = "Skript in verstecktem Ordner (allein kein Angriffszeichen)"
        elif TESTPFAD.search(datei):
            grund = "Test-/Fixture-Datei"
        elif muster == "Hidden Instructions" and _harmloser_kommentar(i):
            grund = "normaler Kommentar"
        elif muster == "Instruction Override" and not (GEHEIMNIS.search(umfeld) and VERSAND.search(umfeld)) and (
                ABWEHR.search(umfeld) or not ABSICHT.search(umfeld)):
            grund = "Abwehrtext" if ABWEHR.search(umfeld) else "ohne Ziel (kein Geheimnis, kein Versand)"
        elif muster == "External Script Fetching" and not ADRESSE.search(fund):
            grund = "nur erwaehnt, keine Adresse"
        elif muster == "External Script Fetching" and INSTALLER_OK.search(fund):
            grund = "bekannter Werkzeug-Installer"
        elif muster == "Obfuscated Code" and _nur_als_suchmuster(fund, schnipsel):
            grund = "Suchmuster eines Pruefskripts"
        (notizen if grund else blocker).append((i, grund))
    return blocker, notizen


# ---------------------------------------------------------------- Scan

def _log(zeile: str) -> None:
    try:
        os.makedirs(CACHE, exist_ok=True)
        with open(LOG, "a") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + schwaerzen(zeile) + "\n")
    except OSError:
        pass


def _pfade(schluessel: str) -> tuple[str, str]:
    k = hashlib.sha256(schluessel.encode()).hexdigest()[:24]
    return os.path.join(CACHE, k + ".json"), os.path.join(CACHE, k + ".lauf")


def _laeuft(lauf: str) -> bool:
    """Haelt ein lebender Hintergrund-Scan den Lock fuer diese Quelle?"""
    try:
        with open(lauf) as fh:
            pid = int(fh.read().strip() or 0)
        if time.time() - os.path.getmtime(lauf) > HINTERGRUND_TIMEOUT + 120:
            return False
        if pid:
            os.kill(pid, 0)
        return True  # pid 0 = Lock gerade angelegt, Prozess schreibt gleich
    except (OSError, ValueError):
        return False


def _entfernen(pfad: str) -> None:
    try:
        os.remove(pfad)
    except OSError:
        pass


def hintergrund(auftrag: dict[str, Any]) -> None:
    """Eigener Prozess: holt den Stand, scannt ohne Zeitdruck, legt das Ergebnis ab."""
    ergebnis, lauf = _pfade(auftrag["schluessel"])
    try:
        fd = os.open(lauf, os.O_CREAT | os.O_EXCL | os.O_WRONLY)  # atomar: nur einer scannt
    except FileExistsError:
        if _laeuft(lauf):
            return
        _entfernen(lauf)  # verwaister Lock eines abgestuerzten Laufs
        try:
            fd = os.open(lauf, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                ziel = auftrag.get("pfad")
                if not ziel:
                    ziel = os.path.join(tmp, "repo")
                    os.makedirs(ziel)
                    git = ["git", "-C", ziel, "-c", "core.hooksPath=/dev/null"]
                    for schritt in (git + ["init", "-q"],
                                    git + ["remote", "add", "origin", auftrag["url"]],
                                    git + ["fetch", "-q", "--depth", "1", "origin", auftrag["commit"]],
                                    git + ["-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD"]):
                        subprocess.run(schritt, check=True, capture_output=True, timeout=300, env=GIT_ENV)
                    shutil.rmtree(os.path.join(ziel, ".git"), ignore_errors=True)
                aus = os.path.join(tmp, "bericht.json")
                r = subprocess.run([SKILLSPECTOR, "scan", ziel, "--no-llm", "--format", "json", "--output", aus],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=HINTERGRUND_TIMEOUT)
                if not os.path.exists(aus):
                    bericht = {"_fehler": f"Scan ohne Bericht beendet (Code {r.returncode})."}
                else:
                    with open(aus) as fh:
                        bericht = json.load(fh)
                    if bericht.get("execution_successful") is False:
                        bericht = {"_fehler": "SkillSpector meldet einen abgebrochenen Scan."}
            except subprocess.TimeoutExpired:
                bericht = {"_fehler": "Holen oder Scannen hat zu lange gedauert."}
            except subprocess.CalledProcessError as e:
                bericht = {"_fehler": "Repo liess sich nicht holen (git " + " ".join(map(str, e.cmd[5:6])) + ")."}
            except (OSError, ValueError) as e:
                bericht = {"_fehler": f"Scan fehlgeschlagen: {type(e).__name__}."}
        zwischen = f"{ergebnis}.{os.getpid()}.tmp"
        with open(zwischen, "w") as fh:
            json.dump(bericht, fh)
        os.replace(zwischen, ergebnis)  # atomar, der Hook sieht nie eine halbe Datei
        _log(("FEHLER " if "_fehler" in bericht else "FERTIG ") + auftrag.get("url", auftrag.get("pfad", "?")))
    finally:
        _entfernen(lauf)


def scannen(ziel: Ziel) -> tuple[dict[str, Any] | None, str | None]:
    """Liefert (bericht | None, hinweis | None). Wartet hoechstens WARTEN Sekunden."""
    os.makedirs(CACHE, exist_ok=True)
    if not os.path.exists(SKILLSPECTOR):
        return None, "SkillSpector ist nicht installiert (~/.local/bin/skillspector fehlt)."
    auftrag = dict(ziel)
    if "url" in ziel:
        commit, grund = commit_ermitteln(ziel["url"], ziel.get("ref"))
        if not commit:
            return None, f"{grund} Ungeprueft."
        auftrag["commit"] = commit
        auftrag["schluessel"] = f"{ziel['url']}|{commit}"
    else:
        auftrag["schluessel"] = "lokal|" + ziel["pfad"]
    ergebnis, lauf = _pfade(auftrag["schluessel"])
    if os.path.exists(ergebnis) and time.time() - os.path.getmtime(ergebnis) > CACHE_SEKUNDEN:
        _entfernen(ergebnis)
    if not os.path.exists(ergebnis) and not _laeuft(lauf):
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "--hintergrund", json.dumps(auftrag)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    ende = time.time() + WARTEN
    while time.time() < ende and not os.path.exists(ergebnis):
        time.sleep(0.3)
    if not os.path.exists(ergebnis):
        return None, ("Scan laeuft noch im Hintergrund (groessere Repos brauchen 2 bis 5 Minuten). "
                      "In ein paar Minuten denselben Befehl nochmal, dann ist das Ergebnis sofort da.")
    try:
        with open(ergebnis) as fh:
            bericht = json.load(fh)
    except (OSError, ValueError):
        return None, "Scan-Ergebnis nicht lesbar."
    if "pfad" in ziel or "_fehler" in bericht:
        _entfernen(ergebnis)  # lokale Ordner aendern sich, Fehler sollen neu versucht werden
    if "_fehler" in bericht:
        return None, bericht["_fehler"]
    return bericht, None


# ---------------------------------------------------------------- Ausgabe

def antworten(codex: bool, text: str) -> None:
    """Anhalten: Claude fragt den Menschen, Codex blockt."""
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny" if codex else "ask",
        "permissionDecisionReason": schwaerzen(text),
    }}, ensure_ascii=False))
    sys.exit(0)


def befund_text(quelle: str, blocker: list[Bewertet]) -> str:
    zeilen = [f"SkillSpector hat in {quelle} {len(blocker)} ernsten Befund(e) gefunden:"]
    for i, _ in blocker[:6]:
        loc = i.get("location") or {}
        schnipsel = re.sub(r"\s+", " ", (i.get("finding") or ""))[:110]
        zeilen.append(f"- {i.get('severity')} {i.get('category')} / {i.get('pattern')}: "
                      f"{loc.get('file')}:{loc.get('start_line')}  \"{schnipsel}\"")
    if len(blocker) > 6:
        zeilen.append(f"- ... und {len(blocker) - 6} weitere")
    zeilen.append("Vor dem Erlauben die Stellen im Original lesen. Ein sauberer Scan ist keine Garantie.")
    return "\n".join(zeilen)


def main() -> None:
    if len(sys.argv) >= 3 and sys.argv[1] == "--bewerte":
        with open(sys.argv[2]) as fh:
            b, n = bewerten(json.load(fh))
        print(json.dumps({"blocker": len(b), "notizen": len(n),
                          "blocker_liste": [f"{i['category']} | {i['pattern']} | {i['location']['file']}" for i, _ in b]},
                         ensure_ascii=False))
        return
    if len(sys.argv) >= 3 and sys.argv[1] == "--hintergrund":
        hintergrund(json.loads(sys.argv[2]))
        return
    codex = "--codex" in sys.argv
    try:
        daten = json.load(sys.stdin)
    except ValueError:
        return
    ti = daten.get("tool_input") or {}
    befehl = ti.get("command") or ti.get("cmd") or ""
    if isinstance(befehl, list):
        befehl = shlex.join(map(str, befehl))
    if not isinstance(befehl, str) or not VORFILTER.search(befehl):
        return  # Schnellweg: fast alle Befehle
    quellen, hart = ziele_finden(befehl)
    meldungen = [g + " Erst als Datei holen und lesen, dann entscheiden." for g in hart]
    for roh, anlass, ref in quellen:
        ziel = quelle_aufloesen(roh, ref, daten.get("cwd"))
        if ziel is None:
            meldungen.append(f"{anlass}: Quelle \"{roh or '?'}\" nicht erkennbar (Variable, Umschreibung "
                             "oder nicht vorhandener Pfad), deshalb ungeprueft.")
            continue
        name = str(ziel.get("url") or ziel.get("pfad"))
        if ziel.get("ref"):
            name += f" @ {ziel['ref']}"
        bericht, hinweis = scannen(ziel)
        if bericht is None:
            _log(f"OFFEN {name}: {hinweis}")
            meldungen.append(f"{anlass} {name}: noch ungeprueft. {hinweis}")
            continue
        blocker, notizen = bewerten(bericht)
        _log(f"{'BLOCK' if blocker else 'OK'} {name} blocker={len(blocker)} notizen={len(notizen)}")
        if blocker:
            meldungen.append(befund_text(name, blocker))
    if meldungen:
        antworten(codex, "\n\n".join(meldungen))


if __name__ == "__main__":
    main()
