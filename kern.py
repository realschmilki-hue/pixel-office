"""Gemeinsamer Kern des Projekt-Cockpits.

Wird auf diesem PC (cockpit.py) und auf dem Mini-PC (tagesnachricht.py) benutzt,
deshalb nur Python-Standardbibliothek.

- aufgaben.txt lesen:   Wann | Projekt | Aufgabe [| Claude]
- erledigt.json:        welche Aufgaben abgehakt sind (Schlüssel -> Zeitpunkt)
- Cron-Zeiten verstehen und den Zustand der Mini-PC-Jobs auswerten
- den Text der Tagesnachricht bauen
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

WOCHENTAGE = ["montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"]
DAYS_EN = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WOCHENTAGE_KURZ = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

# Sprache der Texte aus diesem Modul. Der Mini-PC nutzt "de", das Cockpit setzt die eigene Sprache.
SPRACHE = "de"
KT = {
    "de": {"today": "heute {t}", "yesterday": "gestern {t}", "tomorrow": "morgen {t}", "days": WOCHENTAGE_KURZ,
           "daily": "täglich {z}", "often": "mehrmals", "on": "am {d}. {z}",
           "no_file": "aufgaben.txt fehlt.", "bad_line": "aufgaben.txt Zeile {nr} hat nicht die Form 'Wann | Projekt | Aufgabe': {z}",
           "bad_extra": "aufgaben.txt Zeile {nr}: '{x}' ist weder 'Claude' noch ein Link.",
           "bad_date": "aufgaben.txt Zeile {nr}: '{x}' ist kein gültiges Datum.", "bad_day": "aufgaben.txt Zeile {nr}: '{x}' ist kein Wochentag.",
           "cron_bad": "Cron-Zeile nicht verstanden: {z}", "no_log": "noch kein Lauf protokolliert (neu angelegt?)",
           "missing_run": "letzter Lauf fehlt (Protokoll zuletzt {t})", "error": "Fehler: {x}", "never": "noch nie",
           "always": "läuft dauerhaft", "service": "Dienst läuft",
           "for_you": "Für dich:", "free": "nichts, freier Tag!", "for_claude": "Für Claude (sag Bescheid, wenn ich loslegen soll):",
           "problems": "Probleme:", "tomorrow_h": "Morgen:", "soon_h": "Bald:", "since": " (seit {d})",
           "title": "Heute ({tag}): {n} Aufgabe{pl}", "pl": "n", "t_claude": ", {n} für Claude", "t_prob": ", {n} Problem{pl}", "pl_prob": "e",
           "weekdays": WOCHENTAGE},
    "en": {"today": "today {t}", "yesterday": "yesterday {t}", "tomorrow": "tomorrow {t}", "days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
           "daily": "daily {z}", "often": "several times", "on": "on day {d} {z}",
           "no_file": "aufgaben.txt (task list) is missing.", "bad_line": "Task list line {nr} is not 'When | Project | Task': {z}",
           "bad_extra": "Task list line {nr}: '{x}' is neither 'Claude' nor a link.",
           "bad_date": "Task list line {nr}: '{x}' is not a valid date.", "bad_day": "Task list line {nr}: '{x}' is not a weekday.",
           "cron_bad": "Cron line not understood: {z}", "no_log": "no run logged yet (new?)",
           "missing_run": "last run missing (log last written {t})", "error": "Error: {x}", "never": "never",
           "always": "runs permanently", "service": "service running",
           "for_you": "For you:", "free": "nothing, day off!", "for_claude": "For Claude (tell me when to start):",
           "problems": "Problems:", "tomorrow_h": "Tomorrow:", "soon_h": "Soon:", "since": " (since {d})",
           "title": "Today ({tag}): {n} task{pl}", "pl": "s", "t_claude": ", {n} for Claude", "t_prob": ", {n} problem{pl}", "pl_prob": "s",
           "weekdays": DAYS_EN},
}


def kt(key: str, **werte) -> str:
    t = KT.get(SPRACHE, KT["en"]).get(key, KT["en"][key])
    return t.format(**werte) if werte else t


# ---------------------------------------------------------------- Cron-Zeiten

def _feld(text: str, lo: int, hi: int) -> set[int]:
    werte: set[int] = set()
    for teil in text.split(","):
        schritt = 1
        if "/" in teil:
            teil, s = teil.split("/")
            schritt = int(s)
        if teil == "*":
            a, b = lo, hi
        elif "-" in teil:
            a, b = (int(x) for x in teil.split("-"))
        else:
            a = b = int(teil)
        werte.update(range(a, b + 1, schritt))
    return werte


class Cron:
    def __init__(self, ausdruck: str):
        m, h, dom, mon, dow = ausdruck.split()[:5]
        self.m = _feld(m, 0, 59)
        self.h = _feld(h, 0, 23)
        self.dom = _feld(dom, 1, 31)
        self.mon = _feld(mon, 1, 12)
        self.dow = {d % 7 for d in _feld(dow, 0, 7)}  # 0 = Sonntag
        self.dom_stern, self.dow_stern = dom == "*", dow == "*"

    def passt(self, t: datetime) -> bool:
        if t.minute not in self.m or t.hour not in self.h or t.month not in self.mon:
            return False
        tag_ok = t.day in self.dom
        wt_ok = (t.isoweekday() % 7) in self.dow
        if self.dom_stern or self.dow_stern:
            return tag_ok and wt_ok
        return tag_ok or wt_ok

    def _suche(self, ab: datetime, richtung: int) -> datetime | None:
        t = ab.replace(second=0, microsecond=0)
        for _ in range(60 * 24 * 32):
            t += timedelta(minutes=richtung)
            if self.passt(t):
                return t
        return None

    def letzter(self, jetzt: datetime) -> datetime | None:
        return self._suche(jetzt + timedelta(minutes=1), -1)

    def naechster(self, jetzt: datetime) -> datetime | None:
        return self._suche(jetzt, 1)

    def lesbar(self) -> str:
        zeiten = ", ".join(f"{h:02d}:{m:02d}" for h in sorted(self.h) for m in sorted(self.m))
        if len(self.h) * len(self.m) > 4:
            zeiten = kt("often")
        if self.dow_stern and self.dom_stern:
            return kt("daily", z=zeiten)
        if not self.dow_stern:
            tage = ", ".join(kt("days")[(d - 1) % 7] for d in sorted(self.dow, key=lambda x: (x - 1) % 7))
            return f"{tage} {zeiten}"
        return kt("on", d=", ".join(map(str, sorted(self.dom))), z=zeiten)


def zeit(t: datetime | None, jetzt: datetime) -> str:
    if t is None:
        return "?"
    tage = (t.date() - jetzt.date()).days
    uhr = t.strftime("%H:%M")
    if tage == 0:
        return kt("today", t=uhr)
    if tage == -1:
        return kt("yesterday", t=uhr)
    if tage == 1:
        return kt("tomorrow", t=uhr)
    return f"{kt('days')[t.weekday()]} {t.strftime('%d.%m.')} {uhr}"


# ---------------------------------------------------------------- Aufgaben

def lies_aufgaben(datei: Path, warnungen: list[str]) -> list[dict]:
    aufgaben: list[dict] = []
    if not datei.exists():
        warnungen.append(kt("no_file"))
        return aufgaben
    for nr, zeile in enumerate(datei.read_text(encoding="utf-8-sig").splitlines(), 1):
        zeile = zeile.strip()
        if not zeile or zeile.startswith("#"):
            continue
        teile = [t.strip() for t in zeile.split("|")]
        if len(teile) < 3:
            warnungen.append(kt("bad_line", nr=nr, z=zeile))
            continue
        wann, projekt, text = teile[:3]
        wer, links, auto, manuell = "ich", [], None, False
        for extra in teile[3:]:  # weitere Spalten: "Claude", Links, "auto: Hinweis", "manuell"
            if extra.lower() == "claude":
                wer = "claude"
            elif re.match(r"auto\b", extra, re.I):
                auto = extra.split(":", 1)[1].strip() if ":" in extra else ""
            elif extra.lower() in ("manuell", "manual"):
                manuell = True
            elif re.match(r"https?://", extra) or re.match(r"[A-Za-z]:[\\/]", extra):
                links.append(extra)
            elif extra:
                warnungen.append(kt("bad_extra", nr=nr, x=extra))
        w = wann.lower()
        a = {"wann": wann, "projekt": projekt, "text": text, "wer": wer, "zeile": nr, "links": links,
             "auto": auto, "manuell": manuell}
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", w):
            try:
                a["datum"] = datetime.strptime(w, "%Y-%m-%d").date()
            except ValueError:
                warnungen.append(kt("bad_date", nr=nr, x=wann))
                continue
        elif w in ("täglich", "taeglich", "daily", "every day"):
            a["tage"] = set(range(7))
        elif w in ("werktags", "weekdays"):
            a["tage"] = set(range(5))
        else:
            tage = set()
            for t in w.split(","):
                t = t.strip()
                if t in WOCHENTAGE:
                    tage.add(WOCHENTAGE.index(t))
                elif t in DAYS_EN or t in [d[:3] for d in DAYS_EN]:
                    tage.add([d[:3] for d in DAYS_EN].index(t[:3]))
                else:
                    warnungen.append(kt("bad_day", nr=nr, x=t))
            if not tage:
                continue
            a["tage"] = tage
        aufgaben.append(a)
    return aufgaben


def lies_erledigt(datei: Path) -> dict[str, str]:
    try:
        return json.loads(datei.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def schluessel(a: dict, tag: date) -> str:
    if "datum" in a:
        return f"einmal|{a['datum']}|{a['projekt']}|{a['text']}"
    return f"{tag}|{a['projekt']}|{a['text']}"


def fuer_tag(aufgaben: list[dict], erledigt: dict[str, str], tag: date, heute: date) -> list[dict]:
    """Aufgaben, die an `tag` anstehen. Jede bekommt 'key', 'fertig' und 'spaet'.

    Einmalige Aufgaben bleiben ab ihrem Datum stehen, bis sie abgehakt sind
    (am Tag des Abhakens werden sie noch durchgestrichen gezeigt)."""
    liste = []
    for a in aufgaben:
        k = schluessel(a, tag)
        fertig_am = erledigt.get(k, "")
        if "datum" in a:
            if tag == heute:
                if a["datum"] > heute or (fertig_am and fertig_am[:10] < str(heute)):
                    continue
            elif a["datum"] != tag:
                continue
        elif tag.weekday() not in a["tage"]:
            continue
        liste.append({**a, "key": k, "fertig": bool(fertig_am),
                      "spaet": "datum" in a and a["datum"] < tag})
    return liste


def demnaechst(aufgaben: list[dict], heute: date, tage: int = 21) -> list[dict]:
    return sorted((a for a in aufgaben if "datum" in a and heute + timedelta(days=1) < a["datum"] <= heute + timedelta(days=tage)),
                  key=lambda a: a["datum"])


# ---------------------------------------------------------------- Mini-PC-Jobs

# Gibt Crontab, Protokolle und laufende Dienste aus. Läuft per SSH oder direkt auf dem Mini-PC.
JOB_BEFEHL = r"""
crontab -l 2>/dev/null | grep -v '^\s*#' | grep -v '^\s*$'
echo '@@LOGS'
for f in ~/claude/logs/*.log; do [ -f "$f" ] && echo "$(basename "$f")|$(stat -c %Y "$f")|$(tail -n1 "$f" | tr '|' '/' | cut -c1-200)"; done
echo '@@SVC'
systemctl --user list-units --type=service --state=running --no-legend --plain 2>/dev/null | awk '{print $1}'
"""

FEHLER_MUSTER = re.compile(r"error|failed|traceback|fehlgeschlagen|exception|abbruch", re.I)


def werte_jobs_aus(ausgabe: str, jetzt: datetime, warnungen: list[str]) -> list[dict]:
    if "@@LOGS" not in ausgabe or "@@SVC" not in ausgabe:
        return []
    cron_teil, rest = ausgabe.split("@@LOGS", 1)
    log_teil, svc_teil = rest.split("@@SVC", 1)
    logs = {}
    for z in log_teil.strip().splitlines():
        name, mtime, letzte = (z.split("|", 2) + ["", ""])[:3]
        try:
            logs[name] = (datetime.fromtimestamp(int(mtime)), letzte.strip())
        except ValueError:
            pass

    jobs = []
    for z in cron_teil.strip().splitlines():
        teile = z.split(None, 5)
        if len(teile) < 6:
            continue
        ausdruck, befehl = " ".join(teile[:5]), teile[5]
        name = re.sub(r"\.(sh|py)$", "", Path(befehl.split()[0]).name)
        try:
            cron = Cron(ausdruck)
        except ValueError:
            warnungen.append(kt("cron_bad", z=z))
            continue
        letzt, naechst = cron.letzter(jetzt), cron.naechster(jetzt)
        log = logs.get(f"{name}.log")
        if log is None:
            status, info = "grau", kt("no_log")
        elif letzt and log[0] < letzt - timedelta(minutes=2):
            status, info = "rot", kt("missing_run", t=zeit(log[0], jetzt))
        elif FEHLER_MUSTER.search(log[1]):
            status, info = "rot", kt("error", x=log[1])
        else:
            status, info = "gruen", log[1] or "ok"
        jobs.append({
            "ort": "Mini-PC", "name": name, "suche": f"{name} {befehl}".lower(),
            "plan": cron.lesbar(), "letzt": zeit(log[0], jetzt) if log else kt("never"),
            "naechst": zeit(naechst, jetzt), "status": status, "info": info,
        })
    for svc in svc_teil.split():
        name = svc.removesuffix(".service")
        jobs.append({
            "ort": "Mini-PC", "name": name, "suche": name.lower(), "plan": kt("always"),
            "letzt": "", "naechst": "", "status": "gruen", "info": kt("service"),
        })
    return jobs


# ---------------------------------------------------------------- Tagesnachricht

def tagesnachricht(aufgaben: list[dict], erledigt: dict[str, str], jobs: list[dict],
                   heute: date, hinweise: list[str] | None = None) -> tuple[str, str]:
    """Titel und Text der täglichen Nachricht (ohne persönliche Daten)."""
    liste = [a for a in fuer_tag(aufgaben, erledigt, heute, heute) if not a["fertig"]]
    ich = [a for a in liste if a["wer"] == "ich"]
    claude = [a for a in liste if a["wer"] == "claude"]
    probleme = [j for j in jobs if j["status"] == "rot"]

    def zeile(a):
        spaet = kt("since", d=a['datum'].strftime('%d.%m.')) if a["spaet"] else ""
        return f"• {a['projekt']}: {a['text']}{spaet}"

    teile = []
    teile.append(kt("for_you") + "\n" + ("\n".join(map(zeile, ich)) if ich else kt("free")))
    if claude:
        teile.append(kt("for_claude") + "\n" + "\n".join(map(zeile, claude)))
    if probleme:
        teile.append(kt("problems") + "\n" + "\n".join(f"• {j['name']} ({j['ort']}): {j['info']}" for j in probleme))
    morgen = [a for a in fuer_tag(aufgaben, erledigt, heute + timedelta(days=1), heute) if not taeglich(a)]
    if morgen:
        teile.append(kt("tomorrow_h") + "\n" + "\n".join(
            f"• {a['projekt']}: {a['text']}{' (Claude)' if a['wer'] == 'claude' else ''}" for a in morgen))
    bald = demnaechst(aufgaben, heute, 7)
    if bald:
        teile.append(kt("soon_h") + "\n" + "\n".join(f"• {a['datum'].strftime('%d.%m.')} {a['projekt']}: {a['text']}" for a in bald))
    for h in hinweise or []:
        teile.append(h)

    tag = f"{kt('weekdays')[heute.weekday()].capitalize()} {heute.strftime('%d.%m.')}"
    titel = kt("title", tag=tag, n=len(ich), pl=kt("pl") if len(ich) != 1 else "")
    if claude:
        titel += kt("t_claude", n=len(claude))
    if probleme:
        titel += kt("t_prob", n=len(probleme), pl=kt("pl_prob") if len(probleme) != 1 else "")
    # ntfy ist ein öffentlicher Dienst: Mailadressen nie mitschicken
    text = re.sub(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", "[Mail]", "\n\n".join(teile))
    return titel, text


def taeglich(a: dict) -> bool:
    return len(a.get("tage", ())) == 7
