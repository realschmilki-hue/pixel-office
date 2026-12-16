"""Pixel Office (Projekt-Cockpit): projects, accounts, scheduled jobs and today's tasks as a pixel-art office.

Usage:
  python cockpit.py server     run the office at http://127.0.0.1:8765
  python cockpit.py stuendlich rebuild the desktop fallback page (and sync to the mini PC, if enabled)
  python cockpit.py text       print today's summary as text (e.g. for a scheduled Claude run)

Files in this folder:
  einstellungen.ini  settings (office name, language, port, optional mini PC)
  konten.txt         projects with mail, user, link, status (you edit this)
  aufgaben.txt       tasks: When | Project | Task [| Claude] [| links]
  erledigt.json      checkmarks (written by the program)
  sprachen/*.json    all texts, one file per language
"""

from __future__ import annotations

import configparser
import glob
import html
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER))
import kern  # noqa: E402
import statistik  # noqa: E402

KONTEN = HIER / "konten.txt"
AUFGABEN = HIER / "aufgaben.txt"
ERLEDIGT = HIER / "erledigt.json"
EINSTELLUNGEN = HIER / "einstellungen.ini"
SPRACHORDNER = HIER / "sprachen"


# Seite, auf der Nutzer der öffentlichen Version Ideen hinterlassen (z.B. die Issues-Seite auf GitHub). Leer = die Idee
# wird nur kopiert. Pias Spendenglas nimmt kein Geld an, abschalten mit donation_jar = off in einstellungen.ini.
FEEDBACK_LINK = "https://github.com/realschmilki-hue/pixel-office/issues/new"


def lies_einstellungen() -> dict[str, str]:
    """einstellungen.ini lesen. Fehlt sie, gelten neutrale Standardwerte (Mini-PC aus)."""
    e = {"name": "PIXEL OFFICE", "language": "en", "port": "8765", "desktop_file": "Pixel-Office.html",
         "windows_task_filter": "", "event_minutes": "15", "minipc_enabled": "no", "minipc_host": "", "minipc_folder": "",
         "phone_ntfy_topic": "", "phone_time": "09:00", "cleaner_main_folder": "",
         "stats_usd_eur": "0.92", "stats_claude_plan": "", "stats_elevenlabs_key_file": "", "stats_elevenlabs_folder": "", "donation_jar": "on", "feedback_link": FEEDBACK_LINK}
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read(EINSTELLUNGEN, encoding="utf-8-sig")
    except configparser.Error:
        return e
    for teil, praefix in (("office", ""), ("minipc", "minipc_"), ("phone", "phone_"), ("cleaner", "cleaner_"), ("stats", "stats_")):
        if cp.has_section(teil):
            for k, v in cp[teil].items():
                e[(praefix + k) if praefix and not k.startswith(praefix) else k] = v.strip()
    return e


def erstelle_aus_beispielen() -> None:
    """Erster Start einer frischen Kopie: aus den Beispieldateien die eigenen Dateien anlegen."""
    for ziel, beispiel in ((EINSTELLUNGEN, "einstellungen.example.ini"), (KONTEN, "konten.example.txt"),
                           (AUFGABEN, "aufgaben.example.txt")):
        quelle = HIER / beispiel
        if not ziel.exists() and quelle.exists():
            ziel.write_text(quelle.read_text(encoding="utf-8"), encoding="utf-8")


erstelle_aus_beispielen()
EIN = lies_einstellungen()
DESKTOP = Path.home() / "Desktop" / EIN["desktop_file"]
MINIPC_AN = EIN["minipc_enabled"].lower() in ("yes", "ja", "true", "1", "on")
MINIPC = EIN["minipc_host"]
MINIPC_ORDNER = EIN["minipc_folder"]
PORT = int(EIN["port"] or 8765)
ADRESSE = f"http://127.0.0.1:{PORT}/"
WINDOWS_FILTER = EIN["windows_task_filter"] or (str(Path.home()) + "\\")


def sprachen() -> list[tuple[str, str]]:
    """Alle Sprachdateien als (Kürzel, Name)."""
    liste = []
    for d in sorted(SPRACHORDNER.glob("*.json")):
        try:
            liste.append((d.stem, json.loads(d.read_text(encoding="utf-8")).get("_name", d.stem)))
        except (OSError, ValueError):
            continue
    return liste


def lade_sprache() -> dict:
    """Texte der eingestellten Sprache; fehlende Einträge kommen aus Englisch."""
    def lies(k):
        try:
            return json.loads((SPRACHORDNER / f"{k}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def misch(basis, extra):
        out = dict(basis)
        for k, v in extra.items():
            out[k] = misch(basis[k], v) if isinstance(v, dict) and isinstance(basis.get(k), dict) else v
        return out
    code = lies_einstellungen()["language"] or "en"
    return misch(lies("en"), lies(code)) if code != "en" else lies("en")


def tx(key: str, **werte) -> str:
    t = lade_sprache().get("server", {}).get(key, key)
    return t.format(**werte) if werte else t


kern.SPRACHE = EIN["language"] if EIN["language"] in kern.KT else "en"
CLAUDE_DATA = Path(os.environ.get("LOCALAPPDATA", "")) / "Claude-Data"
OHNE_FENSTER = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SCHREIBSPERRE = threading.Lock()


# ---------------------------------------------------------------- Daten lesen

def lies_konten(warnungen: list[str]) -> dict[str, dict[str, str]]:
    cp = configparser.ConfigParser(interpolation=None, comment_prefixes=("#",), inline_comment_prefixes=None)
    cp.optionxform = str.lower
    try:
        cp.read(KONTEN, encoding="utf-8-sig")
    except configparser.Error as e:
        warnungen.append(tx("accounts_unreadable", err=e))
        return {}
    alias = {"note": "notiz", "notes": "notiz"}
    return {name: {alias.get(k, k): v.strip() for k, v in cp[name].items()} for name in cp.sections()}


def lies_minipc(jetzt: datetime, warnungen: list[str]) -> tuple[list[dict], bool]:
    if not MINIPC_AN or not MINIPC:
        return [], True
    try:
        r = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", MINIPC, kern.JOB_BEFEHL],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40,
            creationflags=OHNE_FENSTER)
    except (OSError, subprocess.TimeoutExpired) as e:
        warnungen.append(f"Mini-PC nicht erreichbar ({e.__class__.__name__}).")
        return [], False
    jobs = kern.werte_jobs_aus(r.stdout, jetzt, warnungen)
    if not jobs and "@@LOGS" not in r.stdout:
        warnungen.append("Mini-PC nicht erreichbar (ist er an und im Netz?).")
        return [], False
    return jobs, True


def _iso_lokal(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)


def _ms_lokal(ms: int | None) -> datetime | None:
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone().replace(tzinfo=None)


def lies_claude_laeufe(jetzt: datetime, warnungen: list[str]) -> list[dict]:
    dateien = sorted(glob.glob(str(CLAUDE_DATA / "**" / "scheduled-tasks.json"), recursive=True),
                     key=os.path.getmtime)
    laeufe: dict[str, dict] = {}
    for d in dateien:  # neueste Datei zuletzt, gewinnt also
        try:
            for t in json.loads(Path(d).read_text(encoding="utf-8")).get("scheduledTasks", []):
                laeufe[t["id"]] = t
        except (OSError, ValueError, KeyError):
            continue
    if not dateien:
        warnungen.append(tx("no_claude_runs"))
    jobs = []
    for t in laeufe.values():
        if not t.get("enabled"):
            continue
        name = t.get("displayName") or t["id"]
        letzt_lauf = _iso_lokal(t.get("lastRunAt"))
        geplant_fuer = _iso_lokal(t.get("lastScheduledFor"))
        if t.get("cronExpression"):
            cron = kern.Cron(t["cronExpression"])
            soll, naechst, plan = cron.letzter(jetzt), cron.naechster(jetzt), cron.lesbar()
        else:
            soll, naechst, plan = None, _ms_lokal(t.get("fireAt")), tx("once")
        angelegt = _ms_lokal(t.get("createdAt"))
        if soll is not None and angelegt and soll < angelegt:
            soll = None  # letzter Termin lag vor dem Anlegen, also nichts verpasst
        if soll is None or (geplant_fuer and geplant_fuer >= soll - timedelta(minutes=1)):
            status, info = ("gruen", tx("ran_last")) if letzt_lauf else ("grau", tx("not_yet_due"))
        elif jetzt - soll < timedelta(hours=3):
            status, info = "gelb", tx("pending")
        else:
            status, info = "rot", tx("missed")
        jobs.append({
            "ort": tx("this_pc_claude"), "name": name, "suche": f"{t['id']} {name}".lower(), "plan": plan,
            "letzt": kern.zeit(letzt_lauf, jetzt) if letzt_lauf else tx("never"),
            "naechst": kern.zeit(naechst, jetzt), "status": status, "info": info,
        })
    return jobs


WINDOWS_BEFEHL = r"""
$ErrorActionPreference='SilentlyContinue'
Get-ScheduledTask -TaskPath '\' | ForEach-Object {
  $a = $_.Actions | Select-Object -First 1
  $cmd = "$($a.Execute) $($a.Arguments)"
  if ($cmd -like "*$env:COCKPIT_FILTER*" -and $cmd -notlike '*OneDrive*') {
    $i = $_ | Get-ScheduledTaskInfo
    [pscustomobject]@{ name=$_.TaskName; state="$($_.State)"; cmd=$cmd;
      last=$(if($i.LastRunTime.Year -gt 2000){$i.LastRunTime.ToString('s')}else{''});
      next=$(if($i.NextRunTime){$i.NextRunTime.ToString('s')}else{''}); result=$i.LastTaskResult }
  }
} | ConvertTo-Json -Compress
"""


def lies_windows_aufgaben(jetzt: datetime, warnungen: list[str]) -> list[dict]:
    if os.name != "nt":
        return []
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", WINDOWS_BEFEHL],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40,
                           env={**os.environ, "COCKPIT_FILTER": WINDOWS_FILTER}, creationflags=OHNE_FENSTER)
        daten = json.loads(r.stdout or "[]")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        warnungen.append(tx("no_windows_tasks"))
        return []
    if isinstance(daten, dict):
        daten = [daten]
    jobs = []
    for d in daten:
        letzt = datetime.fromisoformat(d["last"]) if d.get("last") else None
        naechst = datetime.fromisoformat(d["next"]) if d.get("next") else None
        ergebnis = d.get("result")
        if d.get("state") == "Disabled":
            status, info = "grau", tx("disabled")
        elif d.get("state") == "Running" or ergebnis == 267009:
            status, info = "gruen", tx("running")
        elif letzt is None:
            status, info = "grau", tx("never_ran")
        elif ergebnis == 0:
            status, info = "gruen", tx("last_ok")
        else:
            status, info = "rot", tx("last_error", code=ergebnis)
        jobs.append({
            "ort": tx("this_pc_windows"), "name": d["name"], "suche": f"{d['name']} {d.get('cmd', '')}".lower(),
            "plan": "", "letzt": kern.zeit(letzt, jetzt) if letzt else tx("never"),
            "naechst": kern.zeit(naechst, jetzt) if naechst else tx("at_logon"), "status": status, "info": info,
        })
    return jobs


_cache: dict = {"zeit": 0.0, "jobs": [], "ok": True, "warn": []}


def alle_jobs(jetzt: datetime, warnungen: list[str], frisch: bool = False) -> tuple[list[dict], bool]:
    """Jobs von Mini-PC und diesem PC. Im Server 3 Minuten zwischengespeichert (SSH dauert)."""
    if frisch or time.time() - _cache["zeit"] > 180:
        w: list[str] = []
        jobs, ok = lies_minipc(jetzt, w)
        jobs += lies_claude_laeufe(jetzt, w)
        jobs += lies_windows_aufgaben(jetzt, w)
        _cache.update(zeit=time.time(), jobs=jobs, ok=ok, warn=w)
    warnungen.extend(_cache["warn"])
    return [dict(j) for j in _cache["jobs"]], _cache["ok"]


# ---------------------------------------------------------------- Ändern (vom Server aus)

def setze_haken(key: str, an: bool) -> None:
    with SCHREIBSPERRE:
        erledigt = kern.lies_erledigt(ERLEDIGT)
        if an:
            erledigt[key] = datetime.now().isoformat(timespec="minutes")
        else:
            erledigt.pop(key, None)
        # alte Häkchen täglicher Aufgaben wegräumen
        grenze = str(date.today() - timedelta(days=14))
        erledigt = {k: v for k, v in erledigt.items() if k.startswith("einmal|") or k[:10] >= grenze}
        tmp = ERLEDIGT.with_suffix(".tmp")
        tmp.write_text(json.dumps(erledigt, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, ERLEDIGT)


REGELMAESSIG = ["daily", "weekdays", *kern.DAYS_EN]
AUTO_MUSTER = re.compile(r"hochlad|upload|einplan|schedul|statisti|stats|analytic|bericht|report|backup|sicher(n|ung)|export|"
                         r"herunterlad|download|zusammenfass|summar|übersetz|translat|verschieb|umbenenn|rename|sortier|"
                         r"überwach|monitor|nachsehen|check|prüfen|post(en|e|s)?\b|teilen|share|sammeln|collect", re.I)


def neue_aufgabe(wann: str, projekt: str, text: str, wer: str, link: str = "") -> str | None:
    """Hängt eine Zeile an aufgaben.txt an. Gibt eine Fehlermeldung zurück oder None."""
    sauber = lambda s: re.sub(r"[|\r\n]+", " ", s or "").strip()  # noqa: E731
    projekt, text, link = sauber(projekt), sauber(text), sauber(link)
    if not text:
        return tx("enter_text")
    if link and not (re.match(r"https?://", link) or re.match(r"[A-Za-z]:[\\/]", link)):
        link = "https://" + link if "." in link and " " not in link else ""
    heute = date.today()
    if wann in REGELMAESSIG:
        tag = wann
    elif wann == "heute":
        tag = heute
    elif wann == "morgen":
        tag = heute + timedelta(days=1)
    else:
        try:
            tag = datetime.strptime(wann, "%Y-%m-%d").date()
        except ValueError:
            return tx("bad_date")
    zeile = f"{tag} | {projekt or tx('general')} | {text}" + (" | Claude" if wer == "claude" else "") + (f" | {link}" if link else "")
    with SCHREIBSPERRE:
        inhalt = AUFGABEN.read_text(encoding="utf-8-sig") if AUFGABEN.exists() else ""
        marke = "# ---- Neu eingetragen (ToDos und Bugs) ----"
        if marke not in inhalt:
            marke = "# ---- New entries (todos and bugs) ----"
        if marke not in inhalt:
            inhalt = inhalt.rstrip("\n") + f"\n\n{marke}\n"
        AUFGABEN.write_text(inhalt.rstrip("\n") + f"\n{zeile}\n", encoding="utf-8")
    return None


JA = ("yes", "ja", "true", "1", "on")
ARCHIV_MARKE = "#archiv# "


def archiviert(k: dict) -> bool:
    return (k.get("archiv") or k.get("archived") or "").lower() in JA


def setze_konto(projekt: str, key: str, wert: str) -> bool:
    """Einen Wert im Block [projekt] von konten.txt setzen (Kommentare und Reihenfolge bleiben)."""
    with SCHREIBSPERRE:
        zeilen = KONTEN.read_text(encoding="utf-8-sig").splitlines()
        start = next((i for i, z in enumerate(zeilen) if z.strip() == f"[{projekt}]"), None)
        if start is None:
            return False
        ende = next((i for i in range(start + 1, len(zeilen)) if zeilen[i].strip().startswith("[")), len(zeilen))
        for i in range(start + 1, ende):
            if re.match(rf"\s*{re.escape(key)}\s*=", zeilen[i], re.I):
                zeilen[i] = f"{key} = {wert}"
                break
        else:
            letzte = max((i for i in range(start, ende) if zeilen[i].strip()), default=start)
            zeilen.insert(letzte + 1, f"{key} = {wert}")
        KONTEN.write_text("\n".join(zeilen) + "\n", encoding="utf-8")
    return True


PAUSE_MARKE = "#pause# "


def schalte_aufgaben(projekt: str, aus: bool, marke: str = ARCHIV_MARKE) -> None:
    """Aufgaben eines gefeuerten oder pausierten Projekts auskommentieren (auch für den Mini-PC), danach zurück."""
    if not AUFGABEN.exists():
        return
    with SCHREIBSPERRE:
        neu = []
        for z in AUFGABEN.read_text(encoding="utf-8-sig").splitlines():
            roh = z[len(marke):] if z.startswith(marke) else z
            teile = roh.split("|")
            passt = len(teile) >= 3 and teile[1].strip().lower() == projekt.lower() and not roh.lstrip().startswith("#")
            if aus and passt and not z.startswith(marke):
                z = marke + z
            elif not aus and passt and z.startswith(marke):
                z = roh
            neu.append(z)
        AUFGABEN.write_text("\n".join(neu) + "\n", encoding="utf-8")


def entferne_aufgabe(zeile: int, text: str) -> bool:
    """Regelmäßige Aufgabe auskommentieren (#entfernt#). Nur wenn Zeile und Text zusammenpassen."""
    with SCHREIBSPERRE:
        zeilen = AUFGABEN.read_text(encoding="utf-8-sig").splitlines()
        if not (1 <= zeile <= len(zeilen)):
            return False
        teile = [t.strip() for t in zeilen[zeile - 1].split("|")]
        if len(teile) < 3 or teile[2] != text.strip():
            return False
        zeilen[zeile - 1] = "#entfernt# " + zeilen[zeile - 1]
        AUFGABEN.write_text("\n".join(zeilen) + "\n", encoding="utf-8")
    return True


def pausiert(k: dict) -> bool:
    return (k.get("pause") or "").lower() in JA


def pausieren(projekt: str, an: bool = True) -> str | None:
    """Projekt schlafen legen (Pause = yes, Aufgaben ruhen mit #pause#) oder wieder aufwecken."""
    if projekt not in lies_konten([]):
        return "unknown project"
    setze_konto(projekt, "Pause", "yes" if an else "no")
    schalte_aufgaben(projekt, aus=an, marke=PAUSE_MARKE)
    return None


def feuern(projekt: str, an: bool = True) -> str | None:
    """an=True: Mitarbeiter feuern (Projekt ins Archiv). an=False: wieder einstellen."""
    w: list[str] = []
    konten = lies_konten(w)
    if projekt not in konten:
        return "unknown project"
    setze_konto(projekt, "Archiv", "yes" if an else "no")
    schalte_aufgaben(projekt, aus=an)
    if an:
        jobs, _ = alle_jobs(datetime.now(), w)
        ordne_jobs_zu(jobs, konten)
        eigene = [j["name"] for j in jobs if j["projekt"] == projekt]
        if eigene:
            neue_aufgabe("heute", tx("general"), tx("fired_jobs", project=projekt, jobs=", ".join(eigene)), "claude")
    return None


LAEUFE = HIER / "laeufe"


def projekt_ordner(projekt: str) -> str:
    """Ordner eines Projekts (konten.txt: Ordner = ... oder Folder = ...), sonst der Benutzerordner."""
    k = lies_konten([]).get(projekt, {})
    o = (k.get("ordner") or k.get("folder") or "").strip()
    return o if o and Path(o).exists() else str(Path.home())


def starte_claude(projekt: str, todo: str, antwort: str, ordner: str | None = None, neu: bool = False,
                  erlaubt: list[str] | None = None) -> str:
    """Startet claude_starter.py als eigenen Prozess. Gibt die Lauf-Nummer zurück."""
    LAEUFE.mkdir(exist_ok=True)
    for d in LAEUFE.glob("*.json"):   # derselbe Auftrag läuft schon
        try:
            l = json.loads(d.read_text(encoding="utf-8"))
            if l.get("todo") == todo and l.get("antwort") == antwort and l.get("status") in ("start", "suche", "laeuft"):
                return l["id"]
        except (OSError, ValueError):
            continue
    nr = datetime.now().strftime("%Y%m%d-%H%M%S")
    lauf = {"id": nr, "projekt": projekt, "ordner": ordner or projekt_ordner(projekt), "todo": todo, "antwort": antwort,
            "status": "start", "start": datetime.now().isoformat(timespec="minutes"), "neu": neu, "erlaubt": erlaubt or []}
    datei = LAEUFE / f"{nr}.json"
    datei.write_text(json.dumps(lauf, ensure_ascii=False, indent=1), encoding="utf-8")
    exe = sys.executable
    if exe.lower().endswith("python.exe") and Path(exe[:-10] + "pythonw.exe").exists():
        exe = exe[:-10] + "pythonw.exe"
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([exe, str(HIER / "claude_starter.py"), str(datei)], cwd=str(HIER), creationflags=flags,
                     close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return nr


def raeume_laeufe_auf(tage: int = 3) -> int:
    """Clawdi aufräumen: fertige oder fehlgeschlagene Läufe, älter als `tage`, nach laeufe\\archiv schieben."""
    if not LAEUFE.exists():
        return 0
    grenze = datetime.now() - timedelta(days=tage)
    archiv = LAEUFE / "archiv"
    n = 0
    for d in LAEUFE.glob("*.json"):
        try:
            l = json.loads(d.read_text(encoding="utf-8"))
            ende = datetime.fromisoformat(l.get("ende") or l.get("start") or "")
        except (OSError, ValueError):
            continue
        if l.get("status") in ("fertig", "fehler") and ende < grenze:
            archiv.mkdir(exist_ok=True)
            d.replace(archiv / d.name)
            n += 1
    return n


def lies_laeufe(n: int = 8, mit_archiv: bool = False) -> list[dict]:
    if not LAEUFE.exists():
        return []
    liste = []
    dateien = list(LAEUFE.glob("*.json")) + (list((LAEUFE / "archiv").glob("*.json")) if mit_archiv else [])
    for d in sorted(dateien, key=lambda x: x.name, reverse=True)[:n]:
        try:
            l = json.loads(d.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        liste.append({k: l.get(k, "") for k in ("id", "projekt", "todo", "status", "zusammengefuegt", "titel_alt",
                                                 "grund", "sitzung", "ordner", "start", "ende")}
                     | {"ergebnis": str(l.get("ergebnis", ""))[:800]})
    return liste


def oeffne_sitzung(nr: str) -> bool:
    """Öffnet die Sitzung eines Laufs in einem eigenen Fenster (claude --resume)."""
    d = LAEUFE / f"{re.sub(r'[^0-9-]', '', nr)}.json"
    try:
        l = json.loads(d.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not l.get("sitzung"):
        return False
    # wie beim Lauf selbst: Windows-Zertifikate benutzen (Virenschutz prüft die Verbindung), keine fremden Sitzungs-Variablen
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_CODE_", "CLAUDECODE", "ANTHROPIC_BASE_URL"))}
    env["NODE_USE_SYSTEM_CA"] = "1"
    subprocess.Popen(["cmd", "/k", "claude", "--resume", l["sitzung"], "--add-dir", str(HIER)],
                     cwd=l.get("ordner") or str(Path.home()), env=env,
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    return True


# ---------------------------------------------------------------- Putzkraft: erledigt-Ordner aufräumen

def haupt_erledigt() -> Path:
    o = lies_einstellungen().get("cleaner_main_folder", "").strip()
    return Path(o) if o else Path.home() / "Erledigt"


def erledigt_ordner() -> list[dict]:
    """erledigt-Ordner der Projekte (konten.txt: Erledigt = ... oder Done = ...), mit Anzahl und Größe."""
    liste = []
    for p, k in lies_konten([]).items():
        o = (k.get("erledigt") or k.get("done") or "").strip()
        if not o or archiviert(k):
            continue
        pfad = Path(o)
        dateien = [d for d in pfad.rglob("*") if d.is_file()] if pfad.exists() else []
        liste.append({"projekt": p, "pfad": str(pfad), "da": pfad.exists(), "dateien": len(dateien),
                      "mb": round(sum(d.stat().st_size for d in dateien) / 1e6, 1)})
    return liste


def _frei(ziel: Path) -> Path:
    """Gibt es den Namen schon, wird eine Nummer angehängt."""
    if not ziel.exists():
        return ziel
    for i in range(2, 1000):
        neu = ziel.with_name(f"{ziel.stem} ({i}){ziel.suffix}")
        if not neu.exists():
            return neu
    return ziel


def aufraeumen() -> dict:
    """Alles aus den erledigt-Ordnern in den Haupt-Ordner schieben (Erledigt/<Projekt>/<Monat>/)
    und im Verlauf jedes Projekts notieren, was erledigt wurde (damit Claude nichts doppelt macht)."""
    haupt, monat, heute = haupt_erledigt(), date.today().strftime("%Y-%m"), date.today()
    ergebnis = {}
    for o in erledigt_ordner():
        quelle = Path(o["pfad"])
        if not quelle.exists():
            continue
        eintraege = [d for d in quelle.iterdir() if not d.name.startswith(".")]
        if not eintraege:
            continue
        ziel = haupt / o["projekt"] / monat
        ziel.mkdir(parents=True, exist_ok=True)
        verlauf = haupt / o["projekt"] / "verlauf.md"
        neu_zeilen = []
        for d in eintraege:
            inhalt = [x.name for x in d.rglob("*") if x.is_file()][:20] if d.is_dir() else []
            shutil.move(str(d), str(_frei(ziel / d.name)))
            neu_zeilen.append(f"- {heute}: {d.name}" + (f" ({', '.join(inhalt)})" if inhalt else ""))
        kopf = "" if verlauf.exists() else tx("ledger_head", project=o["projekt"]) + "\n\n"
        with open(verlauf, "a", encoding="utf-8") as f:
            f.write(kopf + "\n".join(neu_zeilen) + "\n")
        ergebnis[o["projekt"]] = len(eintraege)
    return ergebnis


def monatsarchiv() -> list[str]:
    """Monats-Ordner im Haupt-Ordner, die vor diesem Monat liegen, in Erledigt/Archiv/erledigt-JJJJ-MM.zip packen."""
    import zipfile
    haupt, jetzt = haupt_erledigt(), date.today().strftime("%Y-%m")
    if not haupt.exists():
        return []
    gepackt = []
    for monat_ordner in sorted(haupt.glob("*/[0-9][0-9][0-9][0-9]-[0-9][0-9]")):
        monat = monat_ordner.name
        if monat >= jetzt or not monat_ordner.is_dir():
            continue
        archiv = haupt / "Archiv" / f"erledigt-{monat}.zip"
        archiv.parent.mkdir(exist_ok=True)
        projekt = monat_ordner.parent.name
        with zipfile.ZipFile(archiv, "a", zipfile.ZIP_DEFLATED) as z:
            for d in monat_ordner.rglob("*"):
                if d.is_file():
                    z.write(d, f"{projekt}/{d.relative_to(monat_ordner)}")
        with zipfile.ZipFile(archiv) as z:   # erst prüfen, dann löschen
            if z.testzip() is not None:
                continue
        shutil.rmtree(monat_ordner)
        gepackt.append(f"{projekt} {monat}")
    return gepackt


# ---------------------------------------------------------------- Statistik (Professor Uhu)

STAT_ORDNER = HIER / "statistik"


def ordner_zu_projekt_funktion():
    konten = lies_konten([])
    paare = sorted(((str(Path(k.get("ordner", ""))).lower().rstrip("\\"), p) for p, k in konten.items() if k.get("ordner")),
                   key=lambda x: -len(x[0]))

    heim = str(Path.home()).lower()
    # auch alte Orte und Unterordner erkennen: Ordnername eines Projekts irgendwo im Pfad
    namen: dict[str, str] = {}
    for o, p in paare:   # bei gleichem Ordner gewinnt das erste Projekt (z.B. Facebook vor Instagram)
        if o and o != heim:
            namen.setdefault(Path(o).name, p)
    for p in konten:
        namen.setdefault(p.lower(), p)

    def f(cwd: str) -> str:
        c = cwd.lower().rstrip("\\")
        for o, p in paare:
            if o and o != heim and (c == o or c.startswith(o + "\\")):
                return p
        for teil in reversed(Path(c).parts):
            if teil in namen:
                return namen[teil]
        if c == heim or c.startswith(heim + "\\.claude") or c.startswith(heim + "\\appdata"):
            return "General"
        return Path(cwd).name or cwd
    return f


def _eleven_pro_seite() -> dict:
    try:
        import eleven_wache
        return eleven_wache.verbrauch_pro_seite(int(time.time()) - 30 * 86400)
    except Exception:
        return {}


def stats_daten() -> dict:
    ein = lies_einstellungen()
    heute = date.today()
    try:
        kurs = float(ein.get("stats_usd_eur") or 0.92)
    except ValueError:
        kurs = 0.92
    konten = lies_konten([])
    heute_liste = kern.fuer_tag(kern.lies_aufgaben(AUFGABEN, []), kern.lies_erledigt(ERLEDIGT), heute, heute)
    dateien = lambda o: sorted((d.name for d in (STAT_ORDNER / o).glob("*.md")), reverse=True)[:8] if (STAT_ORDNER / o).exists() else []  # noqa: E731
    return {
        "geld": statistik.geld(heute, kurs), "kurs": kurs,
        "claude": statistik.claude_auswertung(heute, ordner_zu_projekt_funktion()),
        "plan": ein.get("stats_claude_plan", ""),
        "eleven": statistik.eleven(ein.get("stats_elevenlabs_key_file", ""), heute),
        "eleven_pro_seite_30_tage": _eleven_pro_seite(),
        "fakten": statistik.projekt_fakten(konten, heute_liste, kern.lies_erledigt(ERLEDIGT), haupt_erledigt(), lies_laeufe(200, mit_archiv=True), heute),
        "projekte": [p for p, k in konten.items() if not archiviert(k)],
        "berichte": dateien("berichte"), "bewertungen": dateien("bewertungen"),
        "steuer": lies_steuer_liste(),
    }


def lies_steuer_liste() -> dict | None:
    """Persönliche Liste, welche Belege für die Steuer gesammelt werden (statistik/steuer-sammeln.json, optional)."""
    d = STAT_ORDNER / "steuer-sammeln.json"
    if not d.exists():
        return None
    try:
        return json.loads(d.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def stats_schnappschuss() -> str:
    """Aktuelle Zahlen als Datei, damit ein Claude-Lauf sie lesen kann."""
    STAT_ORDNER.mkdir(exist_ok=True)
    datei = STAT_ORDNER / "daten-aktuell.json"
    datei.write_text(json.dumps(stats_daten(), ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return str(datei)


def stats_lauf(art: str, wert: str = "") -> str:
    daten = stats_schnappschuss()
    ein = lies_einstellungen()
    plan = ein.get("stats_claude_plan") or "?"
    heute = date.today()
    if art == "check":
        ziel = STAT_ORDNER / "berichte" / f"{heute}.md"
        ziel.parent.mkdir(exist_ok=True)
        return starte_claude("General", "Gesamt-Check aller Projekte (Professor Uhu)",
                             f"Lies {daten} (Einnahmen, Ausgaben, Claude-Verbrauch beim Abo '{plan}', ElevenLabs, Fakten pro Projekt), "
                             f"{KONTEN} und die STATUS.md der Projekte (Ordner = in konten.txt). Schreib nach {ziel} einen kurzen Bericht "
                             "in der Sprache der Nutzer-Regeln, ohne Fachbegriffe: Was bringt was (Geld, Reichweite), was kostet was (Geld, Zeit, "
                             "Claude-Verbrauch), wo lohnt sich mehr, was sollte pausieren, wie spart man Claude-Verbrauch (z.B. Modell, Häufigkeit). "
                             "Mit klaren Empfehlungen als Liste. Ändere nichts außer dieser Datei.", ordner=str(HIER), neu=True)
    if art == "idee":
        slug = re.sub(r"[^a-z0-9]+", "-", wert.lower())[:50].strip("-") or "idee"
        ziel = STAT_ORDNER / "bewertungen" / f"{heute}-{slug}.md"
        ziel.parent.mkdir(exist_ok=True)
        return starte_claude("General", f"Projektidee bewerten: {wert[:120]}",
                             f"Bewerte diese Projektidee: {wert}\nLies dazu {daten} (Geld, Claude-Verbrauch beim Abo '{plan}', "
                             f"ElevenLabs-Guthaben, wie viel bei den laufenden Projekten zu tun ist) und {KONTEN}. Schätze: Aufwand für den Nutzer "
                             "pro Woche, Claude-Verbrauch, ElevenLabs-Zeichen, Kosten, Chancen auf Einnahmen und wann, Risiken, passt es zu den laufenden "
                             f"Projekten oder bremst es sie. Schreib nach {ziel}: oben die Empfehlung (Ja, Später oder Nein) in einem Satz, dann 3 bis 6 "
                             "Gründe, dann was vorher erledigt sein sollte. Ohne Fachbegriffe. Ändere nichts außer dieser Datei.", ordner=str(HIER), neu=True)
    if art == "eleven":
        e = statistik.eleven(ein.get("stats_elevenlabs_key_file", ""), heute)
        rest = int((e.get("rest") or 0) * .9)
        ordner = ein.get("stats_elevenlabs_folder") or str(Path.home())
        return starte_claude("General", f"ElevenLabs-Restguthaben nutzen: {rest} Zeichen bis {e.get('reset', '?')}",
                             f"Das ElevenLabs-Guthaben erneuert sich am {e.get('reset', '?')}. Verwende höchstens {rest} Zeichen für Vorrat: "
                             f"Sprachaufnahmen für kommende Reels der Seiten im Ordner {ordner}, die ElevenLabs benutzen (steht in ihrer STATUS.md). "
                             "Seiten mit dem kleinsten Vorrat zuerst. Vorher die verlauf.md der Projekte lesen, nichts doppelt. Nichts veröffentlichen, "
                             "nur Vorrat bauen, wie es die Werkstatt der Seite sonst auch macht. Zum Schluss: wie viele Zeichen verbraucht, wofür.",
                             ordner=ordner, neu=True, erlaubt=["Bash(python *)", "Bash(py *)"])
    return ""


STEUER_MERK = STAT_ORDNER / "steuer-erinnert.json"
# Wo man die Rechnung zu einem Abo holt (Stichwort in der Notiz der Buchung -> Seite)
BELEG_SEITEN = {"claude": "https://claude.ai/settings/billing", "elevenlabs": "https://elevenlabs.io/app/subscription"}


def steuer_erinnerungen(heute: date | None = None) -> int:
    """Prof. Uhu: für jede Buchung (Abo am Abbuchungstag, einmalige Einnahme/Ausgabe) einmal die Aufgabe
    'Beleg speichern' für das Projekt Steuer eintragen. Nur wenn statistik/steuer-sammeln.json da ist."""
    liste = lies_steuer_liste()
    if not liste or not liste.get("ordner"):
        return 0
    heute = heute or date.today()
    try:
        merk = set(json.loads(STEUER_MERK.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        merk = set()
    neu = []
    for b in statistik.lies_finanzen()["buchungen"]:
        try:
            start = date.fromisoformat(b["datum"])
        except (KeyError, ValueError):
            continue
        ende = date.fromisoformat(b["bis"]) if b.get("bis") else None
        faellig = []   # (Schlüssel, Tag, Text für Monat/Datum)
        if b.get("monatlich"):
            j, mo = start.year, start.month
            while (j, mo) <= (heute.year, heute.month):
                import calendar
                tag = date(j, mo, min(start.day, calendar.monthrange(j, mo)[1]))
                if tag <= heute and (not ende or tag <= ende) and (heute - tag).days <= 62:
                    faellig.append((f"{b['id']}:{j}-{mo:02d}", tag, f"{j}-{mo:02d}"))
                j, mo = (j + 1, 1) if mo == 12 else (j, mo + 1)
        elif start <= heute and (heute - start).days <= 62:
            faellig.append((b["id"], start, str(start)))
        for key, tag, wann in faellig:
            if key in merk:
                continue
            merk.add(key)
            ein = b.get("art") == "einnahme"
            unter = "Einnahmen" if ein else "Ausgaben"
            ordner = Path(liste["ordner"]) / str(tag.year) / unter
            ordner.mkdir(parents=True, exist_ok=True)
            was = re.sub(r"[|\r\n]+", " ", b.get("notiz") or b.get("projekt") or "").strip()
            text = (f'Beleg speichern: Abrechnung für Einnahme "{was}" ({wann}, {b["betrag"]:g} {b["waehrung"]}) als PDF in den Ordner {unter}' if ein
                    else f'Beleg speichern: Rechnung "{was}" ({wann}, {b["betrag"]:g} {b["waehrung"]}) als PDF in den Ordner {unter}')
            web = next((u for k, u in BELEG_SEITEN.items() if k in was.lower()), "")
            neu.append(f"{heute} | Steuer | {text}" + (f" | {web}" if web else "") + f" | {ordner} | manuell")
    if neu:
        with SCHREIBSPERRE:
            inhalt = AUFGABEN.read_text(encoding="utf-8-sig") if AUFGABEN.exists() else ""
            marke = "# ---- Neu eingetragen (ToDos und Bugs) ----"
            if marke not in inhalt:
                marke = "# ---- New entries (todos and bugs) ----"
            if marke not in inhalt:
                inhalt = inhalt.rstrip("\n") + f"\n\n{marke}\n"
            AUFGABEN.write_text(inhalt.rstrip("\n") + "\n" + "\n".join(neu) + "\n", encoding="utf-8")
    STEUER_MERK.write_text(json.dumps(sorted(merk), indent=0), encoding="utf-8")
    return len(neu)


def oeffne_stats_datei(art: str, name: str) -> bool:
    if art == "steuer":   # Ordner des Jahres (mit Unterordnern) anlegen und öffnen
        liste = lies_steuer_liste()
        if not liste or not liste.get("ordner") or not name.isdigit():
            return False
        jahr = Path(liste["ordner"]) / name
        for u in liste.get("unterordner") or [""]:
            (jahr / u).mkdir(parents=True, exist_ok=True)
        os.startfile(str(jahr))  # noqa: S606 (eigener Ordner aus der eigenen Liste)
        return True
    if art not in ("berichte", "bewertungen") or "/" in name or "\\" in name:
        return False
    d = STAT_ORDNER / art / name
    if not d.exists():
        return False
    os.startfile(str(d))  # noqa: S606 (nur eigene Berichte)
    return True


def stats_schleife() -> None:
    """Claude-Verbrauch alle 15 Minuten neu einlesen (im Hintergrund, damit das Büro schnell bleibt)."""
    while True:
        try:
            statistik.claude_aktualisieren()
        except Exception:
            (HIER / "fehler.log").write_text(f"{datetime.now()}\n{traceback.format_exc()}", encoding="utf-8")
        time.sleep(900)


def putz_daten() -> dict:
    haupt = haupt_erledigt()
    archive = sorted(d.name for d in (haupt / "Archiv").glob("*.zip")) if (haupt / "Archiv").exists() else []
    heute = date.today()
    naechst = date(heute.year + (heute.month == 12), heute.month % 12 + 1, 1)
    return {"ordner": erledigt_ordner(), "haupt": str(haupt), "archive": archive[-6:], "naechstes_archiv": str(naechst)}


def oeffne_putz_ordner(wahl: str) -> bool:
    """Nur Ordner aus der Putz-Liste, den Haupt-Ordner oder das Archiv öffnen."""
    haupt = haupt_erledigt()
    if wahl == "haupt":
        ziel = haupt
    elif wahl == "archiv":
        ziel = haupt / "Archiv"
    else:
        liste = erledigt_ordner()
        try:
            ziel = Path(liste[int(wahl)]["pfad"])
        except (ValueError, IndexError):
            return False
    ziel.mkdir(parents=True, exist_ok=True)
    os.startfile(str(ziel))  # noqa: S606 (nur Ordner aus der eigenen Liste)
    return True


def sync_minipc() -> bool:
    """Schickt aufgaben.txt und erledigt.json an den Mini-PC (für die ntfy-Nachricht um 09:00)."""
    if not MINIPC_AN or not MINIPC:
        return True
    dateien = [str(p) for p in (AUFGABEN, ERLEDIGT) if p.exists()]
    try:
        r = subprocess.run(["scp", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", *dateien,
                            f"{MINIPC}:{MINIPC_ORDNER}/"],
                           capture_output=True, timeout=40, creationflags=OHNE_FENSTER)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def hole_vom_minipc() -> bool:
    """Holt Ergebnisse von Mini-PC-Jobs ab: jede Zeile "fetch_<name> = <Ordner dort> > <Ordner hier>"
    in [minipc] kopiert den Inhalt des Ordners dort in den Ordner hier (überschreibt gleichnamige Dateien)."""
    if not MINIPC_AN or not MINIPC:
        return True
    alles_ok = True
    for k, v in EIN.items():
        if not k.startswith("minipc_fetch_") or ">" not in v:
            continue
        dort, hier = (t.strip() for t in v.split(">", 1))
        Path(hier).mkdir(parents=True, exist_ok=True)
        try:
            r = subprocess.run(["scp", "-q", "-r", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                                f"{MINIPC}:{dort.rstrip('/')}/*", hier],
                               capture_output=True, timeout=120, creationflags=OHNE_FENSTER)
            alles_ok = alles_ok and r.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            alles_ok = False
        uebernimm_eingang(Path(hier) / "eingang.txt")
    return alles_ok


def uebernimm_eingang(eingang: Path) -> int:
    """Neue Zeilen aus einer abgeholten eingang.txt einmalig ans Ende von aufgaben.txt hängen.
    Was schon übernommen wurde, steht in eingang-uebernommen.txt (so kommt nichts Abgehaktes zurück)."""
    if not eingang.exists():
        return 0
    gemerkt = HIER / "eingang-uebernommen.txt"
    try:
        schon = set(gemerkt.read_text(encoding="utf-8").splitlines())
    except OSError:
        schon = set()
    neu = [z.strip() for z in eingang.read_text(encoding="utf-8-sig").splitlines()
           if z.strip() and not z.startswith("#") and z.strip() not in schon]
    if not neu:
        return 0
    text = AUFGABEN.read_text(encoding="utf-8-sig") if AUFGABEN.exists() else ""
    with AUFGABEN.open("a", encoding="utf-8") as f:
        f.write(("" if not text or text.endswith("\n") else "\n") + "\n".join(neu) + "\n")
    with gemerkt.open("a", encoding="utf-8") as f:
        f.write("\n".join(neu) + "\n")
    return len(neu)


def sync_im_hintergrund() -> None:
    threading.Thread(target=sync_minipc, daemon=True).start()


# ---------------------------------------------------------------- Büro-Daten

def ordne_jobs_zu(jobs: list[dict], konten: dict) -> None:
    for j in jobs:
        j["projekt"] = ""
        for p, k in konten.items():
            stichworte = [s.strip().lower() for s in k.get("jobs", "").split(",") if s.strip()]
            if any(s in j["suche"] for s in stichworte):
                j["projekt"] = p
                break


def link_info(link: str, i: int) -> dict:
    """Beschriftung für einen Link-Knopf: Webseite (Domain) oder Ordner/Datei (Name)."""
    if re.match(r"https?://", link):
        teile = link.split("://", 1)[1].split("/")
        name = teile[0].removeprefix("www.")
        if name.endswith("reddit.com") and len(teile) > 2 and teile[1] == "r":
            name = "r/" + teile[2]
        return {"art": "web", "url": link, "name": name, "i": i}
    return {"art": "ordner", "url": "", "name": Path(link).name or link, "i": i}


def oeffne_link(key: str, i: int) -> str | None:
    """Öffnet Ordner oder Datei einer Aufgabe im Explorer. Nur Pfade, die in aufgaben.txt stehen."""
    w: list[str] = []
    heute = date.today()
    for a in kern.lies_aufgaben(AUFGABEN, w):
        if kern.schluessel(a, heute) == key and 0 <= i < len(a["links"]):
            ziel = a["links"][i]
            if re.match(r"https?://", ziel):
                return ziel
            if not Path(ziel).exists():
                return None
            os.startfile(ziel)  # noqa: S606 (nur Pfade aus deiner eigenen Aufgabenliste)
            return ""
    return None


# DJ: Musik-Apps, die im Startmenü stehen (auch als App installierte Webseiten), Name genau wie dort
MUSIK_APPS = {
    "spotify": ("spotify",), "youtube": ("youtube",), "apple": ("apple music",), "ytmusic": ("youtube music",),
    "amazon": ("amazon music",), "deezer": ("deezer", "deezer music"), "soundcloud": ("soundcloud",),
    "bandcamp": ("bandcamp",), "tunein": ("tunein", "tunein radio"),
}
_musik_apps: dict = {"zeit": 0.0, "apps": {}}


def ordne_musik_apps(liste: list[dict]) -> dict[str, str]:
    """Startmenü-Einträge den Musikdiensten zuordnen: {Dienst: AppID}."""
    namen = {str(a.get("Name") or "").strip().lower(): str(a.get("AppID") or "") for a in liste}
    return {k: namen[n] for k, moeglich in MUSIK_APPS.items() for n in reversed(moeglich) if namen.get(n)}


def musik_apps() -> dict[str, str]:
    """Welche Musik-Apps sind auf diesem PC installiert? Höchstens einmal pro Minute nachsehen."""
    if sys.platform == "win32" and time.time() - _musik_apps["zeit"] > 60:
        _musik_apps["zeit"] = time.time()
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; ConvertTo-Json -Compress @(Get-StartApps | Select-Object Name, AppID)"],
                               capture_output=True, timeout=20, creationflags=OHNE_FENSTER)
            _musik_apps["apps"] = ordne_musik_apps(json.loads(r.stdout.decode("utf-8", "replace") or "[]"))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass   # dann gilt der letzte Stand
    return _musik_apps["apps"]


def auto_vielleicht(a: dict) -> bool:
    """Grobe Schätzung: klingt die Aufgabe automatisierbar? (Claude kann mit 'auto: ...' sicher markieren.)"""
    return a.get("auto") is None and not a.get("manuell") and a["wer"] == "ich" and bool(AUTO_MUSTER.search(a["text"]))


_frisch_zeit = [0.0]


def buero_daten(frisch: bool = False) -> dict:
    """Alles, was das Pixel-Büro braucht, als JSON. frisch: Jobs neu abfragen (höchstens alle 20 s)."""
    if frisch and time.time() - _frisch_zeit[0] > 20:
        _frisch_zeit[0] = time.time()
    else:
        frisch = False
    jetzt = datetime.now().replace(second=0, microsecond=0)
    heute = jetzt.date()
    warnungen: list[str] = []
    konten = lies_konten(warnungen)
    aufgaben = kern.lies_aufgaben(AUFGABEN, warnungen)
    erledigt = kern.lies_erledigt(ERLEDIGT)
    jobs, _ = alle_jobs(jetzt, warnungen, frisch=frisch)
    ordne_jobs_zu(jobs, konten)
    heute_liste = kern.fuer_tag(aufgaben, erledigt, heute, heute)

    projekt_link = {p.lower(): k.get("link", "") for p, k in konten.items()}

    def kurz(a):
        links = a.get("links") or ([projekt_link[a["projekt"].lower()]] if projekt_link.get(a["projekt"].lower()) else [])
        return {"key": a["key"], "text": a["text"], "projekt": a["projekt"], "fertig": a["fertig"], "spaet": a["spaet"],
                "auto": a.get("auto"), "vielleicht": auto_vielleicht(a), "wann": a["wann"],
                "frage": bool(re.match(r"frage|question", a["text"], re.I)),
                "links": [link_info(l, i) for i, l in enumerate(links)]}

    def regel(a):
        return {"zeile": a["zeile"], "text": a["text"], "wann": a["wann"], "auto": a.get("auto"),
                "vielleicht": auto_vielleicht(a), "claude": a["wer"] == "claude"}

    namen = {p.lower() for p in konten}
    projekte, archiv = [], []
    for p, k in konten.items():
        if archiviert(k):
            archiv.append({"name": p, "status": k.get("status", "")})
            continue
        jp = [j for j in jobs if j["projekt"] == p]
        st = k.get("status", "")
        if pausiert(k) or re.search(r"ruht|paused|pausiert|resting", st, re.I):
            zustand = "ruht"
        elif re.search(r"kommt erst|coming soon|planned", st, re.I):
            zustand = "bald"
        elif any(j["status"] == "rot" for j in jp):
            zustand = "problem"
        else:
            zustand = "laeuft"
        projekte.append({
            "name": p, "status": st, "notiz": k.get("notiz", ""), "zustand": zustand,
            "figur": {"name": k.get("member") or k.get("mitarbeiter") or "", "art": (k.get("species") or k.get("art") or "").lower()},
            "tisch": k.get("desk") or k.get("tisch") or "", "pause": pausiert(k),
            "aufgaben": [kurz(a) for a in heute_liste if a["wer"] == "ich" and a["projekt"].lower() == p.lower()],
            "jobs": [{"name": j["name"], "status": j["status"], "info": j["info"], "naechst": j["naechst"]} for j in jp],
            "regel": [regel(a) for a in aufgaben if "tage" in a and a["projekt"].lower() == p.lower()],
        })
    return {
        "datum": str(heute), "uhr": jetzt.strftime("%H:%M"), "projekte": projekte, "archiv": archiv, "laeufe": lies_laeufe(),
        "putz": putz_daten(),
        "stats": stats_daten(),
        "claude": [kurz(a) for a in heute_liste if a["wer"] == "claude"],
        "allgemein": [kurz(a) for a in heute_liste if a["wer"] == "ich" and a["projekt"].lower() not in namen],
        "probleme": [f"{j['name']}: {j['info']}" for j in jobs if j["status"] == "rot"],
        "warnungen": warnungen,
    }


# ---------------------------------------------------------------- Windows-Meldungen

GEMELDET = HIER / "gemeldet.json"
ICON = HIER / "buero-icon.png"
TOAST_BEFEHL = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($env:COCKPIT_TOAST)
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def _png(pixel: list[str], farben: dict[str, tuple], skala: int) -> bytes:
    """Winziger PNG-Schreiber (ohne Zusatzpakete) für das Pixel-Bild in der Meldung."""
    import struct
    import zlib
    h, w = len(pixel) * skala, len(pixel[0]) * skala
    roh = b""
    for zeile in pixel:
        z = b"".join(bytes(farben.get(c, (0, 0, 0, 0))) * skala for c in zeile)
        roh += (b"\x00" + z) * skala

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(roh, 9)) + chunk(b"IEND", b""))


def erzeuge_icon() -> None:
    if ICON.exists():
        return
    bild = [  # winkender Pixel-Arbeiter
        "................",
        "..........#.....",
        ".....hhhh.#.....",
        "....hhhhhh#.....",
        "....hssssh#.....",
        "....sesses#.....",
        "....ssssss#.....",
        ".....smms.#.....",
        "...bbbbbbbb.....",
        "..sbbbbbbbb.....",
        "..sbbbbbbbb.....",
        "...bbbbbbbb.....",
        "....pp..pp......",
        "....pp..pp......",
        "....kk..kk......",
        "................",
    ]
    farben = {"h": (90, 56, 30, 255), "s": (240, 196, 150, 255), "e": (30, 30, 40, 255),
              "m": (200, 80, 80, 255), "b": (60, 140, 220, 255), "p": (50, 60, 90, 255),
              "k": (40, 30, 30, 255), "#": (255, 210, 60, 255)}
    ICON.write_bytes(_png(bild, farben, 6))


def windows_meldung(titel: str, text: str, ziel: str = ADRESSE) -> None:
    if os.name != "nt":
        return
    erzeuge_icon()
    x = lambda s: html.escape(s, quote=True)  # noqa: E731
    knoepfe = f'<action content="{x(tx("toast_open_office"))}" activationType="protocol" arguments="{ADRESSE}"/>'
    if ziel != ADRESSE:
        knoepfe = f'<action content="{x(tx("toast_open_page"))}" activationType="protocol" arguments="{x(ziel)}"/>' + knoepfe
    toast = (f'<toast activationType="protocol" launch="{x(ziel)}" duration="long"><visual><binding template="ToastGeneric">'
             f'<text>{x(titel)}</text><text>{x(text)}</text>'
             f'<image placement="appLogoOverride" src="{ICON.as_uri()}"/></binding></visual>'
             f'<actions>{knoepfe}</actions>'
             f'<audio src="ms-winsoundevent:Notification.Reminder"/></toast>')
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", TOAST_BEFEHL],
                   env={**os.environ, "COCKPIT_TOAST": toast}, capture_output=True, timeout=30,
                   creationflags=OHNE_FENSTER)


def pruefe_meldungen(jetzt: datetime | None = None) -> int:
    """Ab 09:00: Windows-Meldung für heutige Aufgaben, die noch nicht gemeldet wurden."""
    jetzt = jetzt or datetime.now()
    if jetzt.hour < 9 or os.environ.get("PIXEL_OFFICE_NO_TOASTS"):
        return 0
    heute = jetzt.date()
    w: list[str] = []
    offen = [a for a in kern.fuer_tag(kern.lies_aufgaben(AUFGABEN, w), kern.lies_erledigt(ERLEDIGT), heute, heute)
             if a["wer"] == "ich" and not a["fertig"]]
    gemeldet = kern.lies_erledigt(GEMELDET)
    neu = [a for a in offen if a["key"] not in gemeldet]
    if not neu:
        return 0
    ziel = ADRESSE
    if len(neu) == 1:
        titel = tx("toast_new_task", project=neu[0]['projekt'])
        text = neu[0]["text"]
        web = [l for l in neu[0]["links"] if l.startswith("http")]
        if web:
            ziel = web[0]
    else:
        titel = tx("toast_n_tasks", n=len(neu))
        text = "\n".join(f"{a['projekt']}: {a['text']}" for a in neu[:3]) + (" ..." if len(neu) > 3 else "")
    windows_meldung(titel, text + "\n" + tx("toast_waves"), ziel)
    grenze = str(heute - timedelta(days=14))
    gemeldet = {k: v for k, v in gemeldet.items() if v[:10] >= grenze}
    gemeldet.update({a["key"]: jetzt.isoformat(timespec="minutes") for a in neu})
    GEMELDET.write_text(json.dumps(gemeldet, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(neu)


def handy_nachricht(jetzt: datetime | None = None, erzwingen: bool = False) -> bool:
    """Optional: tägliche Nachricht per ntfy direkt von diesem PC (einstellungen.ini, Abschnitt [phone])."""
    ein = lies_einstellungen()
    topic = ein.get("phone_ntfy_topic", "").strip()
    if not topic:
        return False
    jetzt = jetzt or datetime.now()
    try:
        h, m = (int(x) for x in (ein.get("phone_time") or "09:00").split(":"))
    except ValueError:
        h, m = 9, 0
    gemeldet = kern.lies_erledigt(GEMELDET)
    schluessel = f"ntfy|{jetzt.date()}"
    if not erzwingen and ((jetzt.hour, jetzt.minute) < (h, m) or schluessel in gemeldet):
        return False
    import urllib.request
    w: list[str] = []
    aufgaben, erledigt = kern.lies_aufgaben(AUFGABEN, w), kern.lies_erledigt(ERLEDIGT)
    jobs, _ = alle_jobs(jetzt, w)
    titel, text = kern.tagesnachricht(aufgaben, erledigt, jobs, jetzt.date())
    knoepfe, gesehen = [], set()
    for a in kern.fuer_tag(aufgaben, erledigt, jetzt.date(), jetzt.date()):
        web = [l for l in a.get("links", []) if l.startswith("http")]
        if a["fertig"] or a["wer"] != "ich" or not web or web[0] in gesehen:
            continue
        gesehen.add(web[0])
        knoepfe.append({"action": "view", "label": a["projekt"][:20], "url": web[0]})
        if len(knoepfe) == 3:
            break
    body = json.dumps({"topic": topic, "title": titel, "message": text, "tags": ["clipboard"], "actions": knoepfe}).encode()
    urllib.request.urlopen(urllib.request.Request("https://ntfy.sh", data=body,
                                                  headers={"Content-Type": "application/json"}), timeout=30)
    gemeldet[schluessel] = jetzt.isoformat(timespec="minutes")
    GEMELDET.write_text(json.dumps(gemeldet, ensure_ascii=False, indent=1), encoding="utf-8")
    return True


def meldungs_schleife() -> None:
    while True:
        try:
            handy_nachricht()
        except Exception:
            (HIER / "fehler.log").write_text(f"{datetime.now()}\n{traceback.format_exc()}", encoding="utf-8")
        try:
            pruefe_meldungen()
        except Exception:
            (HIER / "fehler.log").write_text(f"{datetime.now()}\n{traceback.format_exc()}", encoding="utf-8")
        time.sleep(60)


# ---------------------------------------------------------------- Seite bauen

def e(s: str) -> str:
    return html.escape(s or "")


def link(url: str) -> str:
    if not url:
        return ""
    if re.match(r"https?://", url):
        return f'<a href="{e(url)}" target="_blank" rel="noopener">{e(url.split("://", 1)[1].rstrip("/"))}</a>'
    return e(url)


def baue_seite(live: bool) -> str:
    jetzt = datetime.now().replace(second=0, microsecond=0)
    heute = jetzt.date()
    warnungen: list[str] = []
    konten = lies_konten(warnungen)
    aufgaben = kern.lies_aufgaben(AUFGABEN, warnungen)
    erledigt = kern.lies_erledigt(ERLEDIGT)
    jobs, minipc_ok = alle_jobs(jetzt, warnungen, frisch=not live)

    heute_liste = kern.fuer_tag(aufgaben, erledigt, heute, heute)
    morgen = heute + timedelta(days=1)
    morgen_liste = [a for a in kern.fuer_tag(aufgaben, erledigt, morgen, heute) if not kern.taeglich(a)]
    bald = kern.demnaechst(aufgaben, heute)

    ordne_jobs_zu(jobs, konten)

    def todo_liste(liste, leer):
        if not liste:
            return f'<p class="leer">{leer}</p>'
        items = []
        for a in liste:
            zusatz = f' <span class="spaet">{e(tx("since", date=a["datum"].strftime("%d.%m.")))}</span>' if a["spaet"] else ""
            pl = konten.get(a["projekt"], {}).get("link", "")
            for li in [link_info(l, i) for i, l in enumerate(a.get("links") or ([pl] if pl else []))]:
                if li["art"] == "web":
                    zusatz += f' <a class="lk" href="{e(li["url"])}" target="_blank" rel="noopener">↗ {e(li["name"])}</a>'
                elif live:
                    zusatz += f' <a class="lk" href="#" data-ok="{e(a["key"])}" data-i="{li["i"]}">📁 {e(li["name"])}</a>'
            items.append(
                f'<li class="{"ok" if a["fertig"] else ""}"><label>'
                f'<input type="checkbox" data-k="{e(a["key"])}"{" checked" if a["fertig"] else ""}'
                f'{"" if live else " disabled"}>'
                f'<span class="pt">{e(a["projekt"])}</span><span class="tx">{e(a["text"])}{zusatz}</span></label></li>')
        return f'<ul class="todo">{"".join(items)}</ul>'

    ich = [a for a in heute_liste if a["wer"] == "ich"]
    claude = [a for a in heute_liste if a["wer"] == "claude"]
    vorschau = []
    if morgen_liste:
        vorschau.append(f"<h3>{e(tx('tomorrow'))}</h3><ul class='klein'>" + "".join(
            f"<li><b>{e(a['projekt'])}</b> {e(a['text'])}{' <i>(Claude)</i>' if a['wer'] == 'claude' else ''}</li>"
            for a in morgen_liste) + "</ul>")
    if bald:
        vorschau.append(f"<h3>{e(tx('soon'))}</h3><ul class='klein'>" + "".join(
            f"<li><b>{a['datum'].strftime('%d.%m.')}</b> {e(a['projekt'])}: {e(a['text'])}</li>" for a in bald) + "</ul>")

    projekt_optionen = "".join(f"<option>{e(p)}</option>" for p, k in konten.items() if not archiviert(k)) + f"<option>{e(tx('general'))}</option>"
    formular = f"""
<form class="neu" method="post" action="/neu">
  <h3>{e(tx("new_todo"))}</h3>
  <div class="zeile">
    <select name="wann"><option value="morgen">{e(tx("tomorrow_opt"))}</option><option value="heute">{e(tx("today_opt"))}</option></select>
    <select name="projekt">{projekt_optionen}</select>
    <select name="wer"><option value="ich">{e(tx("for_me"))}</option><option value="claude">{e(tx("for_claude_opt"))}</option></select>
  </div>
  <div class="zeile"><input name="text" placeholder="{e(tx("todo_ph"))}" required>
  <button>{e(tx("add"))}</button></div>
</form>""" if live else ""

    teile = [f"""
<section class="karte haupt">
  <div class="kopf"><h2>{e(tx("today_for_you"))}</h2><span id="fortschritt" class="badge"></span></div>
  {todo_liste(ich, e(tx("nothing_today")))}
  {f"<h3 id='fuerClaude'>{e(tx('for_claude'))}</h3>" + todo_liste(claude, "") + f"<p class='hinweis'>{e(tx('claude_hint'))}</p>" if claude else ""}
  {''.join(vorschau)}
  {formular}
</section>"""]

    karten = []
    for p, k in konten.items():
        if archiviert(k):
            continue
        zeilen = []
        for feld, label in (("mail", tx("f_mail")), ("user", tx("f_user")), ("link", tx("f_link"))):
            wert = k.get(feld, "")
            if not wert and feld == "link":
                continue
            inhalt = link(wert) if feld == "link" else e(wert)
            zeilen.append(f"<dt>{e(label)}</dt><dd>{inhalt or '<span class=fehlt>' + e(tx('missing')) + '</span>'}</dd>")
        if k.get("notiz"):
            zeilen.append(f"<dt>{e(tx('f_note'))}</dt><dd>{e(k['notiz'])}</dd>")
        jobs_p = [j for j in jobs if j["projekt"] == p]
        if jobs_p:
            punkte = "".join(f'<li><span class="punkt {j["status"]}"></span>{e(j["name"])}</li>' for j in jobs_p)
            zeilen.append(f"<dt>{e(tx('f_runs'))}</dt><dd><ul class='mini'>{punkte}</ul></dd>")
        offen = sum(1 for a in heute_liste if a["projekt"].lower() == p.lower() and not a["fertig"])
        offen_html = f'<span class="badge">{e(tx("n_today", n=offen))}</span>' if offen else ""
        st = k.get("status", "")
        klasse = " ruht" if re.search(r"ruht|kommt erst|paused|coming soon", st, re.I) else ""
        status = f'<div class="status">{e(st)}</div>' if st else ""
        karten.append(f"""<article class="karte projekt{klasse}">
  <div class="kopf"><h3>{e(p)}</h3>{offen_html}</div>{status}
  <dl>{''.join(zeilen)}</dl></article>""")
    teile.append(f'<h2 class="abschnitt">{e(tx("projects"))}</h2><div class="raster">{"".join(karten)}</div>')
    alt = [p for p, k in konten.items() if archiviert(k)]
    if alt:
        teile.append(f'<p class="hinweis">{e(tx("archived_list", names=", ".join(alt)))}</p>')

    reihen = []
    for j in sorted(jobs, key=lambda j: (j["ort"], j["name"])):
        reihen.append(f"""<tr><td><span class="punkt {j['status']}"></span></td>
<td><b>{e(j['name'])}</b><div class="info">{e(j['info'])}</div></td>
<td>{e(j['ort'])}</td><td>{e(j['projekt']) or '<span class=fehlt>' + e(tx('unassigned')) + '</span>'}</td>
<td>{e(j['plan'])}</td><td>{e(j['letzt'])}</td><td>{e(j['naechst'])}</td></tr>""")
    if not minipc_ok:
        reihen.append('<tr><td><span class="punkt rot"></span></td><td colspan="6"><b>Mini-PC</b>'
                      f'<div class="info">{e(tx("minipc_down"))}</div></td></tr>')
    teile.append(f"""<h2 class="abschnitt">{e(tx("auto"))}</h2>
<section class="karte tabelle"><table>
<thead><tr><th></th><th>{e(tx("th_job"))}</th><th>{e(tx("th_where"))}</th><th>{e(tx("th_project"))}</th><th>{e(tx("th_when"))}</th><th>{e(tx("th_last"))}</th><th>{e(tx("th_next"))}</th></tr></thead>
<tbody>{''.join(reihen)}</tbody></table></section>""")

    if not live:
        warnungen.insert(0, tx("read_only"))
    warn_html = "".join(f'<div class="warnung">{e(w)}</div>' for w in warnungen)
    datum = f"{kern.kt('weekdays')[heute.weekday()].capitalize()}, {heute.strftime('%d.%m.%Y')}"
    return (VORLAGE.replace("{{TITEL}}", e(tx("title"))).replace("{{ZUM_BUERO}}", e(tx("to_office")))
            .replace("{{STAND}}", e(tx("as_of", time=jetzt.strftime("%H:%M"))))
            .replace("{{FUSS}}", e(tx("footer", folder=str(HIER)))).replace("{{FERTIG_VON}}", json.dumps(tx("done_of")))
            .replace("{{FEHLER_HAKEN}}", json.dumps(lade_sprache().get("msg", {}).get("tick_failed", "")))
            .replace("{{DATUM}}", datum)
            .replace("{{LIVE}}", "true" if live else "false").replace("{{ADRESSE}}", ADRESSE)
            .replace("{{WARNUNGEN}}", warn_html).replace("{{INHALT}}", "".join(teile))
            .replace("{{ORDNER}}", e(str(HIER))))


VORLAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{TITEL}}</title>
<style>
:root{--bg:#f4f2ee;--karte:#fff;--text:#1d1c1a;--leise:#6d6a64;--linie:#e4e0d8;--akzent:#2f5d8a;
--gruen:#2e8b57;--gelb:#d39b1a;--rot:#c8453a;--grau:#a8a49c;--erledigt:#9a968e}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--karte:#212120;--text:#ecebe7;--leise:#9d9a93;
--linie:#33322f;--akzent:#7fb0e0;--erledigt:#6d6a64}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.45 system-ui,"Segoe UI",sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 48px}
header{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:8px;margin-bottom:18px}
h1{font-size:26px;margin:0}h2{font-size:18px;margin:0}h3{font-size:15px;margin:0}
.stand{color:var(--leise);font-size:13px}
.abschnitt{margin:30px 0 12px}
.karte{background:var(--karte);border:1px solid var(--linie);border-radius:12px;padding:16px 18px}
.kopf{display:flex;justify-content:space-between;align-items:center;gap:8px}
.badge{font-size:12px;background:var(--akzent);color:var(--karte);border-radius:999px;padding:2px 10px;white-space:nowrap}
.badge:empty{display:none}
.haupt h3{margin:18px 0 4px;color:var(--leise);font-size:13px;text-transform:uppercase;letter-spacing:.04em}
.todo{list-style:none;padding:0;margin:10px 0 0}
.todo li{border-top:1px solid var(--linie)}
.todo label{display:flex;gap:12px;align-items:flex-start;padding:10px 2px;cursor:pointer}
.todo input{width:20px;height:20px;margin:1px 0 0;accent-color:var(--gruen);flex:none}
.pt{flex:none;min-width:130px;font-weight:600;color:var(--akzent)}
.todo li.ok .tx,.todo li.ok .pt{color:var(--erledigt);text-decoration:line-through}
.spaet{color:var(--rot);font-size:12px;margin-left:6px}
.lk{font-size:12px;margin-left:6px;white-space:nowrap;text-decoration:none;border:1px solid var(--linie);border-radius:6px;padding:1px 6px}
.klein{margin:0;padding-left:18px;color:var(--leise)}
.leer,.hinweis{color:var(--leise)}.hinweis{font-size:13px;margin:6px 0 0}
.neu{margin-top:18px;border-top:1px solid var(--linie);padding-top:4px}
.neu .zeile{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}
.neu select,.neu input,.neu button{font:inherit;padding:7px 10px;border-radius:8px;border:1px solid var(--linie);
background:var(--bg);color:var(--text)}
.neu input{flex:1;min-width:200px}
.neu button{background:var(--akzent);color:var(--karte);border:0;cursor:pointer}
.raster{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px}
.projekt.ruht{opacity:.7}
.status{color:var(--leise);font-size:13px;margin-top:2px}
dl{display:grid;grid-template-columns:62px 1fr;gap:4px 10px;margin:12px 0 0}
dt{color:var(--leise);font-size:13px}dd{margin:0;overflow-wrap:anywhere}
a{color:var(--akzent)}
.fehlt{color:var(--grau);font-style:italic}
.mini{list-style:none;padding:0;margin:0}
.punkt{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:7px;vertical-align:middle}
.gruen{background:var(--gruen)}.gelb{background:var(--gelb)}.rot{background:var(--rot)}.grau{background:var(--grau)}
.tabelle{padding:4px 6px;overflow-x:auto}
table{border-collapse:collapse;width:100%;min-width:720px}
th{text-align:left;font-size:12px;color:var(--leise);font-weight:500;padding:10px}
td{padding:10px;border-top:1px solid var(--linie);vertical-align:top}
td:first-child{width:24px;padding-right:0}
.info{color:var(--leise);font-size:13px;overflow-wrap:anywhere}
.warnung{background:color-mix(in srgb,var(--rot) 14%,var(--karte));border:1px solid var(--rot);
border-radius:10px;padding:10px 14px;margin-bottom:10px}
footer{margin-top:30px;color:var(--leise);font-size:13px}
@media (max-width:600px){.pt{min-width:0}.todo label{flex-wrap:wrap}}
</style></head><body><main>
<header><h1>{{TITEL}}</h1><span class="stand"><a href="{{ADRESSE}}">{{ZUM_BUERO}}</a> · {{DATUM}} · {{STAND}}</span></header>
{{WARNUNGEN}}
{{INHALT}}
<footer>{{FUSS}}</footer>
</main>
<script>
(function(){
  var LIVE={{LIVE}};
  if(!LIVE){
    // Desktop-Datei: wenn das Cockpit-Programm läuft, gleich dorthin wechseln
    fetch("{{ADRESSE}}ping",{mode:"no-cors"}).then(function(){location.replace("{{ADRESSE}}")}).catch(function(){});
    return;
  }
  var boxen=[].slice.call(document.querySelectorAll(".haupt .todo input"));
  function zeige(){
    var meine=boxen.filter(function(b){var v=b.closest("ul").previousElementSibling;return !v||v.id!=="fuerClaude"});
    var fertig=0;
    boxen.forEach(function(b){b.closest("li").classList.toggle("ok",b.checked)});
    meine.forEach(function(b){if(b.checked)fertig++});
    var f=document.getElementById("fortschritt");
    if(f)f.textContent=meine.length?{{FERTIG_VON}}.replace("{done}",fertig).replace("{all}",meine.length):"";
  }
  boxen.forEach(function(b){
    b.addEventListener("change",function(){
      zeige();
      fetch("/haken",{method:"POST",headers:{"Content-Type":"application/x-www-form-urlencoded"},
        body:"k="+encodeURIComponent(b.dataset.k)+"&v="+(b.checked?1:0)})
      .then(function(r){if(!r.ok)throw 0}).catch(function(){b.checked=!b.checked;zeige();
        alert({{FEHLER_HAKEN}})});
    });
  });
  zeige();
  [].forEach.call(document.querySelectorAll("a[data-ok]"),function(a){a.addEventListener("click",function(ev){
    ev.preventDefault();
    fetch("/oeffne",{method:"POST",headers:{"Content-Type":"application/x-www-form-urlencoded"},
      body:"k="+encodeURIComponent(a.dataset.ok)+"&i="+a.dataset.i}).then(function(r){if(!r.ok)alert("?")});
  })});
  setTimeout(function(){location.reload()},10*60*1000);
})();
</script></body></html>"""


# ---------------------------------------------------------------- Server

class Anfrage(BaseHTTPRequestHandler):
    def log_message(self, *args):  # keine Ausgabe pro Anfrage
        pass

    def _antwort(self, code: int, text: str = "", typ: str = "text/plain; charset=utf-8", ziel: str = ""):
        daten = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", typ)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        if ziel:
            self.send_header("Location", ziel)
        self.send_header("Content-Length", str(len(daten)))
        self.end_headers()
        self.wfile.write(daten)

    def _formular(self) -> dict[str, str]:
        laenge = int(self.headers.get("Content-Length") or 0)
        roh = self.rfile.read(min(laenge, 20000)).decode("utf-8", "replace")
        return {k: v[0] for k, v in parse_qs(roh).items()}

    def do_GET(self):
        pfad = self.path.split("?", 1)[0]
        try:
            if pfad == "/ping":
                return self._antwort(200, "ok")
            if pfad in ("/", "/buero", "/index.html"):
                ein = lies_einstellungen()
                seite = (HIER / "buero.html").read_text(encoding="utf-8")
                daten = {"name": ein["name"].upper(), "sprache": ein["language"] or "en", "sprachen": sprachen(),
                         "event_minutes": ein.get("event_minutes", "15"),
                         "glas": ein.get("donation_jar", "on").lower() not in ("off", "no", "aus"),
                         "feedback": ein.get("feedback_link", "") if ein.get("feedback_link", "").startswith("https://") else ""}
                seite = seite.replace("/*SPRACHE*/null", json.dumps(lade_sprache(), ensure_ascii=False).replace("</", "<\\/"), 1)
                seite = seite.replace('/*EINSTELLUNGEN*/{ name: "PIXEL OFFICE", sprache: "en", sprachen: [] }',
                                      json.dumps(daten, ensure_ascii=False).replace("</", "<\\/"), 1)
                return self._antwort(200, seite, "text/html; charset=utf-8")
            if pfad == "/uebersicht":
                return self._antwort(200, baue_seite(live=True), "text/html; charset=utf-8")
            if pfad == "/api/musik-apps":
                return self._antwort(200, json.dumps(sorted(musik_apps())), "application/json; charset=utf-8")
            if pfad == "/api/buero":
                return self._antwort(200, json.dumps(buero_daten(frisch="frisch=1" in self.path), ensure_ascii=False),
                                     "application/json; charset=utf-8")
        except Exception:
            return self._antwort(500, traceback.format_exc())
        self._antwort(404, "not found")

    def do_POST(self):
        daten = self._formular()
        if self.path == "/haken" and daten.get("k"):
            setze_haken(daten["k"], daten.get("v") == "1")
            sync_im_hintergrund()
            return self._antwort(200, "ok")
        if self.path == "/neu":
            fehler = neue_aufgabe(daten.get("wann", "morgen"), daten.get("projekt", ""),
                                  daten.get("text", ""), daten.get("wer", "ich"), daten.get("link", ""))
            if fehler:
                return self._antwort(400, fehler)
            sync_im_hintergrund()
            if daten.get("antwort") == "kurz":
                return self._antwort(200, "ok")
            return self._antwort(303, "", ziel="/uebersicht")
        if self.path == "/finanz-neu" and daten.get("betrag"):
            try:
                betrag = float(daten["betrag"].replace(",", "."))
                datum = daten.get("datum") or str(date.today())
                date.fromisoformat(datum)
            except ValueError:
                return self._antwort(400, "bad number or date")
            statistik.neue_buchung(datum, daten.get("projekt", "General"), daten.get("art", "ausgabe"), betrag,
                                   daten.get("waehrung", "EUR"), daten.get("monatlich") == "1", daten.get("notiz", ""))
            try:
                steuer_erinnerungen()
            except Exception:
                (HIER / "fehler.log").write_text(f"{datetime.now()}\n{traceback.format_exc()}", encoding="utf-8")
            return self._antwort(200, "ok")
        if self.path == "/finanz-weg" and daten.get("id"):
            return self._antwort(200 if statistik.beende_oder_loesche(daten["id"], daten.get("beenden") == "1") else 404, "ok")
        if self.path == "/kennzahl-neu" and daten.get("wert"):
            try:
                statistik.neue_kennzahl(daten.get("datum") or str(date.today()), daten.get("projekt", "General"),
                                        daten.get("name", "?"), float(daten["wert"].replace(",", ".")))
            except ValueError:
                return self._antwort(400, "bad number")
            return self._antwort(200, "ok")
        if self.path == "/stats-lauf" and daten.get("art"):
            nr = stats_lauf(daten["art"], daten.get("wert", ""))
            return self._antwort(200 if nr else 400, nr)
        if self.path == "/stats-datei" and daten.get("name"):
            return self._antwort(200 if oeffne_stats_datei(daten.get("art", ""), daten["name"]) else 404, "ok")
        if self.path == "/aufraeumen":
            try:
                erg = aufraeumen()
            except OSError as ex:
                return self._antwort(500, str(ex))
            return self._antwort(200, json.dumps(erg, ensure_ascii=False), "application/json; charset=utf-8")
        if self.path == "/putz-ordner" and daten.get("wahl"):
            return self._antwort(200 if oeffne_putz_ordner(daten["wahl"]) else 404, "ok")
        if self.path == "/umbenennen" and daten.get("projekt"):
            sauber = lambda s: re.sub(r"[\r\n=\[\]]+", " ", s or "").strip()[:30]  # noqa: E731
            p = daten["projekt"]
            if p not in lies_konten([]):
                return self._antwort(404, "unknown project")
            setze_konto(p, "Member", sauber(daten.get("member", "")))
            setze_konto(p, "Desk", sauber(daten.get("desk", "")))
            return self._antwort(200, "ok")
        if self.path == "/claude-start" and daten.get("todo"):
            nr = starte_claude(daten.get("projekt", ""), daten["todo"], daten.get("antwort", ""))
            return self._antwort(200, nr)
        if self.path == "/sitzung-oeffnen" and daten.get("lauf"):
            return self._antwort(200 if oeffne_sitzung(daten["lauf"]) else 404, "ok")
        if self.path == "/neustart":
            self._antwort(200, "ok")
            threading.Thread(target=neustart, daemon=True).start()
            return None
        if self.path == "/entfernen" and daten.get("zeile"):
            if not entferne_aufgabe(int(daten["zeile"]), daten.get("text", "")):
                return self._antwort(409, "changed")
            sync_im_hintergrund()
            return self._antwort(200, "ok")
        if self.path in ("/feuern", "/wiedereinstellen") and daten.get("projekt"):
            fehler = feuern(daten["projekt"], an=self.path == "/feuern")
            if fehler:
                return self._antwort(400, fehler)
            sync_im_hintergrund()
            return self._antwort(200, "ok")
        if self.path == "/einstellung" and "event_minutes" in daten:
            try:
                minuten = max(0, min(1440, int(daten["event_minutes"])))
            except ValueError:
                return self._antwort(400, "bad number")
            setze_einstellung("office", "event_minutes", str(minuten))
            if not daten.get("sprache"):
                return self._antwort(200, "ok")
        if self.path == "/einstellung" and daten.get("sprache"):
            code = daten["sprache"]
            if code not in [k for k, _ in sprachen()]:
                return self._antwort(400, "unknown language")
            setze_einstellung("office", "language", code)
            kern.SPRACHE = code if code in kern.KT else "en"
            return self._antwort(200, "ok")
        if self.path == "/musik-app":   # DJ: installierte Musik-App öffnen, Spotify mit geprüfter spotify:-Adresse
            app_id, uri = musik_apps().get(daten.get("app", "")), daten.get("uri", "")
            if not app_id:
                return self._antwort(404, "app not found")
            if not uri:
                uri = "shell:AppsFolder\\" + app_id
            elif daten["app"] != "spotify" or not re.fullmatch(r"spotify:(search:[\w%.+~-]{1,200}|(playlist|album|track|artist|show|episode):[A-Za-z0-9]{10,40})", uri):
                return self._antwort(400, "bad address")
            try:
                os.startfile(uri)  # noqa: S606
            except (OSError, AttributeError):
                return self._antwort(404, "app not found")
            return self._antwort(200, "ok")
        if self.path == "/oeffne" and daten.get("k"):
            ergebnis = oeffne_link(daten["k"], int(daten.get("i", "0") or 0))
            if ergebnis is None:
                return self._antwort(404, "not found")
            return self._antwort(200, ergebnis)
        self._antwort(404, "nicht gefunden")


def setze_einstellung(teil: str, key: str, wert: str) -> None:
    """Einen Wert in einstellungen.ini ändern, Kommentare bleiben stehen."""
    with SCHREIBSPERRE:
        zeilen = EINSTELLUNGEN.read_text(encoding="utf-8-sig").splitlines() if EINSTELLUNGEN.exists() else []
        aktuell, gesetzt, ende_teil = "", False, None
        for i, z in enumerate(zeilen):
            m = re.match(r"\s*\[(.+)\]", z)
            if m:
                if aktuell == teil and not gesetzt:
                    ende_teil = i
                aktuell = m.group(1).strip()
            elif aktuell == teil and re.match(rf"\s*{re.escape(key)}\s*=", z):
                zeilen[i] = f"{key} = {wert}"
                gesetzt = True
        if not gesetzt:
            if aktuell == teil or ende_teil is not None:
                zeilen.insert(ende_teil if ende_teil is not None else len(zeilen), f"{key} = {wert}")
            else:
                zeilen += ["", f"[{teil}]", f"{key} = {wert}"]
        EINSTELLUNGEN.write_text("\n".join(zeilen) + "\n", encoding="utf-8")


def neustart() -> None:
    """Startet das Programm neu (Knopf RESTART im Büro): neue Kopie starten, diese beenden."""
    time.sleep(.5)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([sys.executable, str(HIER / "cockpit.py"), "server", "--warte"], cwd=str(HIER),
                     creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os._exit(0)


def server() -> None:
    httpd = None
    for _ in range(30 if "--warte" in sys.argv else 1):   # nach einem Neustart kurz warten, bis der Port frei ist
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", PORT), Anfrage)
            break
        except OSError:
            time.sleep(.5)
    if httpd is None:
        print(f"Already running: {ADRESSE}")
        return
    print(f"Pixel Office running: {ADRESSE}")
    threading.Thread(target=meldungs_schleife, daemon=True).start()
    threading.Thread(target=stats_schleife, daemon=True).start()
    httpd.serve_forever()


# ---------------------------------------------------------------- Aufrufe

def schreibe_desktop() -> None:
    seite = baue_seite(live=False)
    tmp = DESKTOP.with_suffix(".tmp")
    tmp.write_text(seite, encoding="utf-8")
    os.replace(tmp, DESKTOP)


def text_ausgeben() -> None:
    jetzt = datetime.now()
    warnungen: list[str] = []
    aufgaben = kern.lies_aufgaben(AUFGABEN, warnungen)
    jobs, minipc_ok = alle_jobs(jetzt, warnungen, frisch=True)
    hinweise = [f"Hinweis: {w}" for w in warnungen]
    titel, text = kern.tagesnachricht(aufgaben, kern.lies_erledigt(ERLEDIGT), jobs, jetzt.date(), hinweise)
    sys.stdout.reconfigure(encoding="utf-8")
    print(titel)
    print()
    print(text)


def eleven_waechter() -> None:
    """ElevenLabs-Wächter (eleven_wache.py, nur auf diesem PC): Alarm bei fremder Nutzung und knappem Guthaben."""
    try:
        import eleven_wache
    except ImportError:
        return
    try:
        for m in eleven_wache.pruefe(lies_einstellungen().get("stats_elevenlabs_key_file", "")):
            try:
                eleven_wache.sende_handy(m)
            except Exception:
                pass
            windows_meldung(m["titel"], m["text"], eleven_wache.LINK_SCHLUESSEL if m.get("wichtig") else ADRESSE)
            if m.get("wichtig"):
                neue_aufgabe("heute", "Cockpit", f"{m['titel']}: {m['text']}", "ich", eleven_wache.LINK_SCHLUESSEL)
    except Exception:
        (HIER / "fehler.log").write_text(f"{datetime.now()}\n{traceback.format_exc()}", encoding="utf-8")


def main() -> int:
    modus = sys.argv[1] if len(sys.argv) > 1 else "stuendlich"
    if modus == "server":
        server()
    elif modus == "text":
        text_ausgeben()
    elif modus == "stuendlich":
        try:
            monatsarchiv()
        except Exception:
            (HIER / "fehler.log").write_text(f"{datetime.now()}\n{traceback.format_exc()}", encoding="utf-8")
        hole_vom_minipc()
        eleven_waechter()
        try:
            steuer_erinnerungen()
        except Exception:
            (HIER / "fehler.log").write_text(f"{datetime.now()}\n{traceback.format_exc()}", encoding="utf-8")
        try:
            raeume_laeufe_auf()
        except Exception:
            (HIER / "fehler.log").write_text(f"{datetime.now()}\n{traceback.format_exc()}", encoding="utf-8")
        schreibe_desktop()
        sync_minipc()
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        (HIER / "fehler.log").write_text(f"{datetime.now()}\n{traceback.format_exc()}", encoding="utf-8")
        raise
