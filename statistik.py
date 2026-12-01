"""Statistik für das Pixel-Büro (Professor Uhu): Geld, Projektfakten, Claude-Verbrauch, ElevenLabs-Guthaben.

Nur Python-Standardbibliothek. Wird von cockpit.py benutzt.
- finanzen.json: Buchungen (Einnahmen, Ausgaben, monatliche Abos) und Kennzahlen (z.B. Follower, Aufrufe)
- Claude-Verbrauch: liest die Sitzungsprotokolle in ~/.claude/projects (Zahlen werden zwischengespeichert)
- ElevenLabs: liest das Abo über die Schnittstelle, wenn eine Schlüssel-Datei da ist
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

HIER = Path(__file__).resolve().parent
FINANZEN = HIER / "finanzen.json"
ORDNER = HIER / "statistik"
CLAUDE_CACHE = ORDNER / "claude-cache.json"
PROJEKTE = Path.home() / ".claude" / "projects"
SPERRE = threading.Lock()


# ---------------------------------------------------------------- Finanzen

def lies_finanzen() -> dict:
    try:
        d = json.loads(FINANZEN.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d.setdefault("buchungen", [])
    d.setdefault("kennzahlen", [])
    return d


def speichere_finanzen(d: dict) -> None:
    tmp = FINANZEN.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FINANZEN)


def neue_buchung(datum: str, projekt: str, art: str, betrag: float, waehrung: str, monatlich: bool, notiz: str) -> str:
    with SPERRE:
        d = lies_finanzen()
        nr = datetime.now().strftime("%Y%m%d%H%M%S%f")
        d["buchungen"].append({"id": nr, "datum": datum, "projekt": projekt, "art": "einnahme" if art == "einnahme" else "ausgabe",
                               "betrag": round(abs(float(betrag)), 2), "waehrung": (waehrung or "EUR").upper()[:3],
                               "monatlich": bool(monatlich), "notiz": notiz[:120], "bis": ""})
        speichere_finanzen(d)
    return nr


def beende_oder_loesche(nr: str, beenden: bool) -> bool:
    """Monatliches Abo ab heute beenden (bleibt in der Rückschau) oder Buchung ganz löschen."""
    with SPERRE:
        d = lies_finanzen()
        for b in d["buchungen"]:
            if b["id"] == nr:
                if beenden and b.get("monatlich"):
                    b["bis"] = str(date.today())
                else:
                    d["buchungen"].remove(b)
                speichere_finanzen(d)
                return True
    return False


def neue_kennzahl(datum: str, projekt: str, name: str, wert: float) -> None:
    with SPERRE:
        d = lies_finanzen()
        d["kennzahlen"].append({"datum": datum, "projekt": projekt, "name": name[:40], "wert": float(wert)})
        speichere_finanzen(d)


def _monate(von: date, bis: date):
    j, m = von.year, von.month
    while (j, m) <= (bis.year, bis.month):
        yield j, m
        j, m = (j + 1, 1) if m == 12 else (j, m + 1)


def ausgefaltet(buchungen: list[dict], bis: date) -> list[dict]:
    """Monatliche Abos in einzelne Monatsbuchungen auffalten (am selben Tag jedes Monats)."""
    liste = []
    for b in buchungen:
        try:
            start = date.fromisoformat(b["datum"])
        except ValueError:
            continue
        if not b.get("monatlich"):
            liste.append({**b, "tag": start})
            continue
        ende = date.fromisoformat(b["bis"]) if b.get("bis") else bis
        for j, m in _monate(start, min(ende, bis)):
            tag = min(start.day, 28)
            t = date(j, m, tag)
            if start <= t <= min(ende, bis):
                liste.append({**b, "tag": t})
    return liste


def geld(heute: date, kurs_usd: float) -> dict:
    f = lies_finanzen()
    eur = lambda b: b["betrag"] * (kurs_usd if b["waehrung"] == "USD" else 1.0) * (1 if b["art"] == "einnahme" else -1)  # noqa: E731
    alle = ausgefaltet(f["buchungen"], heute)
    monat = [b for b in alle if b["tag"].year == heute.year and b["tag"].month == heute.month]
    tage30 = [b for b in alle if b["tag"] > heute - timedelta(days=30)]
    pro_projekt: dict[str, dict] = {}
    for b in alle:
        p = pro_projekt.setdefault(b["projekt"] or "General", {"ein": 0.0, "aus": 0.0, "ein30": 0.0, "aus30": 0.0})
        w = eur(b)
        p["ein" if w > 0 else "aus"] += abs(w)
        if b["tag"] > heute - timedelta(days=30):
            p["ein30" if w > 0 else "aus30"] += abs(w)
    abos = [b for b in f["buchungen"] if b.get("monatlich") and (not b.get("bis") or b["bis"] >= str(heute))]
    fix = sum(-eur(b) for b in abos if b["art"] == "ausgabe")
    letzte3 = []
    for k in range(3):
        j, m = heute.year, heute.month - k
        while m < 1:
            j, m = j - 1, m + 12
        letzte3.append(sum(eur(b) for b in alle if b["tag"].year == j and b["tag"].month == m))
    return {
        "monat_ein": round(sum(eur(b) for b in monat if b["art"] == "einnahme"), 2),
        "monat_aus": round(-sum(eur(b) for b in monat if b["art"] == "ausgabe"), 2),
        "tage30_netto": round(sum(eur(b) for b in tage30), 2),
        "fixkosten": round(fix, 2), "schnitt3": round(sum(letzte3) / 3, 2),
        "pro_projekt": {p: {k: round(v, 2) for k, v in w.items()} for p, w in sorted(pro_projekt.items())},
        "abos": [{k: b[k] for k in ("id", "projekt", "art", "betrag", "waehrung", "notiz", "datum")} for b in abos],
        "letzte": [{k: b[k] for k in ("id", "datum", "projekt", "art", "betrag", "waehrung", "notiz", "monatlich")}
                   for b in sorted(f["buchungen"], key=lambda b: b["datum"], reverse=True)[:12]],
        "kennzahlen": kennzahlen_letzte(f["kennzahlen"]),
    }


def kennzahlen_letzte(liste: list[dict]) -> list[dict]:
    """Pro Projekt und Kennzahl: letzter Wert und Veränderung zum vorigen."""
    gruppen: dict[tuple, list] = {}
    for k in sorted(liste, key=lambda k: k["datum"]):
        gruppen.setdefault((k["projekt"], k["name"]), []).append(k)
    aus = []
    for (p, n), werte in sorted(gruppen.items()):
        letzt = werte[-1]
        vorher = werte[-2]["wert"] if len(werte) > 1 else None
        aus.append({"projekt": p, "name": n, "wert": letzt["wert"], "datum": letzt["datum"],
                    "diff": None if vorher is None else round(letzt["wert"] - vorher, 2)})
    return aus


# ---------------------------------------------------------------- Projektfakten

def projekt_fakten(konten: dict, aufgaben_heute: list[dict], erledigt: dict, haupt: Path, laeufe: list[dict], heute: date) -> list[dict]:
    aus = []
    for p, k in konten.items():
        if (k.get("archiv") or "").lower() in ("yes", "ja"):
            continue
        fertig7 = fertig30 = 0
        for key, wann in erledigt.items():
            teile = key.split("|")
            proj = teile[2] if teile[0] == "einmal" and len(teile) > 2 else (teile[1] if len(teile) > 1 else "")
            if proj.lower() != p.lower():
                continue
            try:
                t = datetime.fromisoformat(wann).date()
            except ValueError:
                continue
            fertig30 += t > heute - timedelta(days=30)
            fertig7 += t > heute - timedelta(days=7)
        verlauf = haupt / p / "verlauf.md"
        inhalte, zuletzt = 0, ""
        if verlauf.exists():
            zeilen = [z for z in verlauf.read_text(encoding="utf-8", errors="replace").splitlines() if z.startswith("- ")]
            inhalte = len(zeilen)
            m = re.match(r"- (\d{4}-\d{2}-\d{2})", zeilen[-1]) if zeilen else None
            zuletzt = m.group(1) if m else ""
        aus.append({"projekt": p, "fertig7": fertig7, "fertig30": fertig30,
                    "offen": sum(1 for a in aufgaben_heute if a["projekt"].lower() == p.lower() and not a["fertig"] and a["wer"] == "ich"),
                    "claude_offen": sum(1 for a in aufgaben_heute if a["projekt"].lower() == p.lower() and not a["fertig"] and a["wer"] == "claude"),
                    "inhalte": inhalte, "inhalt_zuletzt": zuletzt,
                    "laeufe": sum(1 for l in laeufe if l.get("projekt") == p),
                    "pause": (k.get("pause") or "").lower() in ("yes", "ja")})
    return aus


# ---------------------------------------------------------------- Claude-Verbrauch

def _lese_datei(d: Path) -> dict:
    """Tageswerte einer Sitzungsdatei: Nachrichten, Tokens, Modelle, Ordner, Limit-Meldungen."""
    tage: dict[str, dict] = {}
    gesehen = set()
    for z in d.read_text(encoding="utf-8", errors="replace").splitlines():
        if '"assistant"' not in z:
            continue
        try:
            o = json.loads(z)
        except ValueError:
            continue
        if o.get("type") != "assistant":
            continue
        msg = o.get("message") or {}
        ts = (o.get("timestamp") or "")[:10]
        if not ts:
            continue
        t = tage.setdefault(ts, {"msgs": 0, "ein": 0, "aus": 0, "cache_lesen": 0, "cache_schreiben": 0, "modelle": {}, "ordner": {}, "limits": 0})
        if o.get("isApiErrorMessage") and re.search(r"limit", json.dumps(msg)[:2000], re.I):
            t["limits"] += 1
            continue
        mid = msg.get("id")
        if not mid or mid in gesehen:
            continue
        gesehen.add(mid)
        u = msg.get("usage") or {}
        aus_t = int(u.get("output_tokens") or 0)
        t["msgs"] += 1
        t["ein"] += int(u.get("input_tokens") or 0)
        t["aus"] += aus_t
        t["cache_lesen"] += int(u.get("cache_read_input_tokens") or 0)
        t["cache_schreiben"] += int(u.get("cache_creation_input_tokens") or 0)
        modell = msg.get("model") or "?"
        t["modelle"][modell] = t["modelle"].get(modell, 0) + aus_t
        cwd = o.get("cwd") or "?"
        t["ordner"][cwd] = t["ordner"].get(cwd, 0) + aus_t
    return tage


def claude_aktualisieren(tage_zurueck: int = 35) -> None:
    """Liest neue oder geänderte Sitzungsdateien ein und speichert die Tageswerte (dauert beim ersten Mal etwas)."""
    ORDNER.mkdir(exist_ok=True)
    try:
        cache = json.loads(CLAUDE_CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {"dateien": {}}
    grenze = time.time() - tage_zurueck * 86400
    neu = {}
    for d in PROJEKTE.glob("**/*.jsonl"):
        try:
            st = d.stat()
        except OSError:
            continue
        if st.st_mtime < grenze:
            continue
        schluessel = str(d)
        alt = cache["dateien"].get(schluessel)
        if alt and alt["groesse"] == st.st_size and alt["zeit"] == st.st_mtime:
            neu[schluessel] = alt
            continue
        try:
            neu[schluessel] = {"groesse": st.st_size, "zeit": st.st_mtime, "tage": _lese_datei(d)}
        except OSError:
            continue
    cache = {"dateien": neu, "stand": datetime.now().isoformat(timespec="minutes")}
    tmp = CLAUDE_CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache), encoding="utf-8")
    tmp.replace(CLAUDE_CACHE)


def claude_auswertung(heute: date, ordner_zu_projekt) -> dict:
    try:
        cache = json.loads(CLAUDE_CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"bereit": False}
    tage: dict[str, dict] = {}
    for info in cache["dateien"].values():
        for tag, w in info["tage"].items():
            t = tage.setdefault(tag, {"msgs": 0, "ein": 0, "aus": 0, "cache_lesen": 0, "cache_schreiben": 0, "modelle": {}, "projekte": {}, "limits": 0})
            for k in ("msgs", "ein", "aus", "cache_lesen", "cache_schreiben", "limits"):
                t[k] += w[k]
            for m, v in w["modelle"].items():
                t["modelle"][m] = t["modelle"].get(m, 0) + v
            for o, v in w["ordner"].items():
                p = ordner_zu_projekt(o)
                t["projekte"][p] = t["projekte"].get(p, 0) + v

    def summe(von: date, bis: date) -> dict:
        s = {"msgs": 0, "aus": 0, "ein": 0, "cache_schreiben": 0, "limits": 0, "modelle": {}, "projekte": {}}
        for tag, w in tage.items():
            if str(von) <= tag <= str(bis):
                for k in ("msgs", "aus", "ein", "cache_schreiben", "limits"):
                    s[k] += w[k]
                for g in ("modelle", "projekte"):
                    for m, v in w[g].items():
                        s[g][m] = s[g].get(m, 0) + v
        return s
    woche = summe(heute - timedelta(days=6), heute)
    vorher = summe(heute - timedelta(days=13), heute - timedelta(days=7))
    verlauf = [{"tag": str(heute - timedelta(days=i)), "aus": tage.get(str(heute - timedelta(days=i)), {}).get("aus", 0)} for i in range(13, -1, -1)]
    gesamt = sum(woche["modelle"].values()) or 1
    top = sorted(woche["projekte"].items(), key=lambda x: -x[1])[:6]
    opus = sum(v for m, v in woche["modelle"].items() if "opus" in m) / gesamt
    tipps = []
    if opus > .4:
        tipps.append("opus")
    if woche["limits"]:
        tipps.append("limits")
    if top and top[0][1] / gesamt > .4:
        tipps.append("ein_projekt")
    if woche["cache_schreiben"] > 20 * max(1, woche["aus"]):
        tipps.append("lange_sitzungen")
    return {"bereit": True, "stand": cache.get("stand", ""), "woche": woche, "vorwoche": vorher, "verlauf": verlauf,
            "top": [{"projekt": p, "anteil": round(v / gesamt * 100)} for p, v in top],
            "opus_anteil": round(opus * 100), "tipps": tipps}


# ---------------------------------------------------------------- ElevenLabs

_eleven: dict = {"zeit": 0.0, "daten": None}


def eleven(schluessel_datei: str, heute: date) -> dict:
    p = Path(schluessel_datei) if schluessel_datei else None
    if not p or not p.exists():
        return {"da": False}
    if time.time() - _eleven["zeit"] < 1800 and _eleven["daten"]:
        return _eleven["daten"]
    try:
        schluessel = p.read_text(encoding="utf-8").strip()
        r = urllib.request.urlopen(urllib.request.Request("https://api.elevenlabs.io/v1/user/subscription",
                                                          headers={"xi-api-key": schluessel}), timeout=20)
        s = json.loads(r.read().decode("utf-8"))
    except Exception as ex:  # noqa: BLE001
        return {"da": True, "fehler": ex.__class__.__name__}
    benutzt, limit = int(s.get("character_count") or 0), int(s.get("character_limit") or 0)
    reset = datetime.fromtimestamp(int(s.get("next_character_count_reset_unix") or 0)).date() if s.get("next_character_count_reset_unix") else None
    tage_rest = (reset - heute).days if reset else None
    start = reset - timedelta(days=30) if reset else heute
    tage_seit = max(1, (heute - start).days)
    prognose = round(benutzt / tage_seit * 30) if reset else None
    rest = max(0, limit - benutzt)
    daten = {"da": True, "abo": s.get("tier", ""), "benutzt": benutzt, "limit": limit, "rest": rest,
             "reset": str(reset) if reset else "", "tage_rest": tage_rest, "prognose": prognose,
             "vorschlag": bool(tage_rest is not None and tage_rest <= 4 and limit and rest > .05 * limit)}
    _eleven.update(zeit=time.time(), daten=daten)
    return daten
