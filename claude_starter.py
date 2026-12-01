"""Startet aus dem Pixel-Büro einen Claude-Lauf für ein beantwortetes Claude-ToDo.

Ablauf (läuft als eigener Prozess, übersteht also einen Neustart des Büros):
1. Passende Sitzung suchen: ein kurzer Claude-Aufruf vergleicht das ToDo mit den letzten Sitzungen.
   Passt eine eindeutig zum selben Thema, wird die Aufgabe dort angehängt (claude --resume).
   Sitzungen, die in den letzten 15 Minuten benutzt wurden, werden nie angefasst (dort arbeitet evtl. gerade jemand).
2. Sonst eine neue Sitzung im Projektordner starten.
3. Ergebnis und Sitzungs-Nummer in laeufe\\<nummer>.json schreiben (zeigt das Büro bei Clawdi an).

Aufruf: python claude_starter.py <laufdatei.json>
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

PROJEKTE = Path.home() / ".claude" / "projects"
OHNE_FENSTER = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def schreibe(datei: Path, lauf: dict) -> None:
    tmp = datei.with_suffix(".tmp")
    tmp.write_text(json.dumps(lauf, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(datei)


def text_aus(msg) -> str:
    inhalt = (msg or {}).get("content", "")
    if isinstance(inhalt, str):
        return inhalt
    return " ".join(t.get("text", "") for t in inhalt if isinstance(t, dict) and t.get("type") == "text")


def sitzungen(max_alter_tage: int = 14, ruhe_minuten: int = 15) -> list[dict]:
    """Letzte Sitzungen mit Ordner, Titel, erster und letzter Nachricht des Nutzers."""
    jetzt = time.time()
    dateien = [d for d in PROJEKTE.glob("*/*.jsonl")
               if ruhe_minuten * 60 < jetzt - d.stat().st_mtime < max_alter_tage * 86400]
    liste = []
    for d in sorted(dateien, key=lambda d: d.stat().st_mtime, reverse=True)[:15]:
        cwd, titel, erste, letzte = "", "", "", ""
        try:
            for z in d.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    o = json.loads(z)
                except ValueError:
                    continue
                cwd = cwd or o.get("cwd", "")
                if o.get("type") in ("custom-title", "summary"):
                    titel = o.get("customTitle") or o.get("summary") or titel
                if o.get("type") == "user" and not o.get("isMeta"):
                    t = text_aus(o.get("message")).strip()
                    if t and not t.startswith("<"):
                        erste = erste or t[:300]
                        letzte = t[:300]
        except OSError:
            continue
        if cwd:
            liste.append({"id": d.stem, "ordner": cwd, "titel": titel[:120], "erste": erste, "letzte": letzte,
                          "zuletzt": datetime.fromtimestamp(d.stat().st_mtime).strftime("%d.%m. %H:%M")})
    return liste


def claude(args: list[str], prompt: str, cwd: str, timeout: int) -> dict:
    exe = shutil.which("claude") or "claude"
    # Windows-Zertifikate benutzen (sonst scheitert es hinter Virenschutz-Prüfung mit "self-signed certificate");
    # Variablen einer umgebenden Claude-Sitzung nicht weitergeben, der Lauf soll eine eigene Sitzung sein.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_CODE_", "CLAUDECODE", "ANTHROPIC_BASE_URL"))}
    env["NODE_USE_SYSTEM_CA"] = "1"
    r = subprocess.run([exe, "-p", "--output-format", "json", *args], input=prompt, cwd=cwd, capture_output=True, env=env,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=OHNE_FENSTER)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"is_error": True, "result": (r.stdout or r.stderr or "no output")[-1500:]}


def finde_sitzung(lauf: dict) -> tuple[str, str]:
    kandidaten = sitzungen()
    if not kandidaten:
        return "", "no recent sessions"
    schema = {"type": "object", "properties": {"session_id": {"type": "string"}, "reason": {"type": "string"}},
              "required": ["session_id", "reason"]}
    prompt = (
        "You route a task to an existing Claude Code session or to a new one. Answer only via the JSON schema.\n"
        f"Project: {lauf['projekt']} (folder {lauf['ordner']})\nTask: {lauf['todo']}\nUser's reply: {lauf['antwort']}\n\n"
        "Recent sessions (id, folder, title, first and last user message):\n"
        + "\n".join(f"- {k['id']} | {k['ordner']} | {k['titel']} | first: {k['erste']} | last: {k['letzte']}" for k in kandidaten)
        + "\n\nPick a session_id only if that session is clearly about this very task or topic (same project folder "
          "and same subject). If unsure, return an empty session_id. reason: one short German sentence.")
    erg = claude(["--model", "haiku", "--tools", "", "--json-schema", json.dumps(schema)], prompt, lauf["ordner"], 240)
    daten = erg.get("structured_output") or {}
    if not daten and isinstance(erg.get("result"), str):
        try:
            daten = json.loads(erg["result"])
        except ValueError:
            daten = {}
    sid = (daten.get("session_id") or "").strip()
    if sid and not any(k["id"] == sid for k in kandidaten):
        sid = ""
    return sid, daten.get("reason", "")


def main() -> int:
    datei = Path(sys.argv[1])
    lauf = json.loads(datei.read_text(encoding="utf-8"))
    try:
        lauf["status"] = "suche"
        schreibe(datei, lauf)
        sid, grund = ("", "") if lauf.get("neu") else finde_sitzung(lauf)
        if sid:
            k = next(k for k in sitzungen() if k["id"] == sid)
            lauf.update(zusammengefuegt=True, sitzung=sid, ordner=k["ordner"], titel_alt=k["titel"] or k["erste"][:80])
        lauf.update(grund=grund, status="laeuft")
        schreibe(datei, lauf)

        prompt = (
            f"Auftrag aus dem Pixel-Büro (der Nutzer hat auf ein Claude-ToDo geantwortet und damit sein OK gegeben).\n\n"
            f"Projekt: {lauf['projekt']}\nClaude-ToDo: {lauf['todo']}\nAntwort des Nutzers: {lauf['antwort']}\n\n"
            "Bitte erledige das jetzt. Halte dich an die Regeln in CLAUDE.md (Deutsch, keine langen Gedankenstriche, "
            "zuerst STATUS.md des Projekts lesen, nichts veröffentlichen, pushen oder hochladen ohne ausdrückliche Rückfrage). "
            "Fehlt dir eine Entscheidung oder Info, trag sie als 'JJJJ-MM-TT | Projekt | Frage: ...' in "
            f"{Path(__file__).resolve().parent / 'aufgaben.txt'} ein und hör an der Stelle auf. "
            "Wenn erledigt: die Zeile dieses Claude-ToDos und die Antwortzeile ('Reply to ...') aus aufgaben.txt löschen "
            "und STATUS.md aktualisieren. Schließe mit 2 bis 4 Sätzen ohne Fachbegriffe: was gemacht wurde, was offen ist.")
        # --add-dir: der Lauf darf auch die Aufgabenliste im Cockpit-Ordner bearbeiten
        # acceptEdits: Dateien im Projektordner und in der Aufgabenliste darf der Lauf selbst ändern
        # (im Auto-Modus bleiben Änderungen ohne Zuschauer hängen). Erlaubte Befehle: nur Prüfen und Bauen.
        args = ["--permission-mode", "acceptEdits", "-n", ("Büro: " + lauf["todo"])[:60],
                "--add-dir", str(Path(__file__).resolve().parent),
                "--allowedTools", "Bash(npm run *)", "Bash(npx tsc *)", "Bash(npx eslint *)", "Bash(npm test*)", "Bash(git status*)", "Bash(git diff*)",
                *lauf.get("erlaubt", [])]
        if sid:
            args += ["--resume", sid]
        erg = claude(args, prompt, lauf["ordner"], 3600)
        lauf.update(status="fehler" if erg.get("is_error") else "fertig", ergebnis=str(erg.get("result", ""))[:3000],
                    sitzung=erg.get("session_id") or lauf.get("sitzung", ""), ende=datetime.now().isoformat(timespec="minutes"))
    except Exception as e:  # noqa: BLE001
        lauf.update(status="fehler", ergebnis=f"{e.__class__.__name__}: {e}", ende=datetime.now().isoformat(timespec="minutes"))
    schreibe(datei, lauf)
    return 0


if __name__ == "__main__":
    sys.exit(main())
