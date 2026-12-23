"""Lokaler Dienst fuer die Etiketten-App: eine JSON-Zeile rein (stdin), eine JSON-Zeile raus (stdout).

Anfrage: {"id": 1, "op": "rolle", "drucker": "haupt"}   Antwort: {"id": 1, "ok": true, "daten": {...}}
Aktionen: liste, rolle, vorlagen, vorschau, drucken, chat. Kein Netzwerk-Port, endet mit dem Fenster (stdin zu).
Gedruckt wird ausschliesslich bei op="drucken". Der Chat hat keine Werkzeuge und liefert nur Feldwerte.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path

from drucker_mcp import logik, niimbot, server

STANDARD_HOEHE = 22      # mm, Endlosrolle quer
MAX_CHAT_ZEICHEN = 2000
CHAT_MODELL = "haiku"
_medien: dict[str, logik.Medium] = {}
_geraet = {d: threading.Lock() for d in server.DRUCKER}   # ein Zugriff je Drucker, der Brother antwortet sonst mit 503
_render = threading.Lock()
_ausgabe = threading.Lock()
_vorlagen_datei: Path | None = None


def env_aus_claude(datei: Path) -> None:
    """DRUCKER_*-Einstellungen aus der Claude-Code-Konfiguration uebernehmen, damit es nur eine Quelle gibt."""
    if any(k.startswith("DRUCKER_") for k in os.environ) or not datei.is_file():
        return
    env = json.loads(datei.read_text(encoding="utf-8")).get("mcpServers", {}).get("drucker", {}).get("env", {})
    os.environ.update({k: str(v) for k, v in env.items() if k.startswith("DRUCKER_")})


def art(medium: logik.Medium) -> str:
    """'endlos', 'rund' oder 'fest' – danach werden Vorlagen ausgewaehlt."""
    if medium.endlos:
        return "endlos"
    if medium.roh.startswith("niimbot:"):
        return "rund" if niimbot.ist_rund(medium.roh.removeprefix("niimbot:")) else "fest"
    return "rund" if logik.BROTHER_QL_LABELS.get(medium.roh, ("", "", "", ""))[3] == "rund" else "fest"


def kurztext(medium: logik.Medium) -> str:
    if medium.roh.startswith("niimbot:"):
        rolle = niimbot.Rolle(medium.roh.removeprefix("niimbot:"), "", 0, 0, 1)
        breite, laenge, _ = niimbot.format_der_rolle(rolle)
        return f"rund, {breite:g} mm" if art(medium) == "rund" else f"{breite:g} × {laenge:g} mm"
    if medium.roh in logik.BROTHER_QL_LABELS:
        _, _, nenn, wie = logik.BROTHER_QL_LABELS[medium.roh]
        return f"{nenn} mm" if wie == "vorgestanzt" else f"{nenn} mm {wie}"
    return f"{medium.breite_mm:g} mm endlos" if medium.endlos else f"{medium.breite_mm:g} × {medium.laenge_mm:g} mm"


def platzhalter(zeile: str, heute: date | None = None) -> str:
    """{datum} -> 23.12.26, {datum+90} -> heute + 90 Tage. Kurz, damit es auf kleine Etiketten passt."""
    heute = heute or date.today()
    return re.sub(r"\{datum(?:\+(\d{1,4}))?\}",
                  lambda m: (heute + timedelta(days=int(m[1] or 0))).strftime("%d.%m.%y"), zeile)


def etikett(roh: dict) -> dict:
    """Eingaben pruefen und auf die bekannten Felder begrenzen. Wirft ValueError bei Unsinn."""
    zeilen = roh.get("zeilen") or []
    if not isinstance(zeilen, list) or not all(isinstance(z, str) for z in zeilen):
        raise ValueError("zeilen muss eine Liste von Texten sein.")
    alle = [platzhalter(z.strip())[:200] for z in zeilen]
    rot_an = {int(n) for n in (roh.get("rote_zeilen") or [])}
    # Leere Zeilen fallen weg; die roten Nummern wandern mit ihrer Zeile mit.
    paare = [(z, i + 1 in rot_an) for i, z in enumerate(alle) if z]
    if not paare:
        raise ValueError("Noch kein Text.")
    hoehe = float(roh.get("hoehe_mm") or STANDARD_HOEHE)
    return {"zeilen": [z for z, _ in paare], "rote_zeilen": [i + 1 for i, (_, r) in enumerate(paare) if r],
            "rahmen": bool(roh.get("rahmen")), "rahmen_rot": bool(roh.get("rahmen_rot")),
            "qr": str(roh.get("qr") or "").strip()[:500], "hoehe_mm": hoehe}


def _parameter(e: dict, medium: logik.Medium) -> dict:
    quer = medium.endlos
    return {"zeilen": e["zeilen"], "laenge_mm": e["hoehe_mm"] if quer else None, "qr": e["qr"], "rahmen": e["rahmen"],
            "groesse": "gross", "quer": quer, "rote_zeilen": e["rote_zeilen"] or None, "rahmen_rot": e["rahmen_rot"]}


def _bild(drucker: str, e: dict, medium: logik.Medium) -> dict:
    with _render, tempfile.TemporaryDirectory(prefix="etiketten-app-") as d:
        alt, server.AUSGABE = server.AUSGABE, Path(d)
        try:
            _, lay, ziel = server._vorschau(drucker=drucker, medium=medium, **_parameter(e, medium))
            png = ziel.read_bytes()
        finally:
            server.AUSGABE = alt
    masse = f"{medium.breite_mm:g} × {lay.laenge_mm:g} mm" if medium.endlos else kurztext(medium)
    return {"png": base64.b64encode(png).decode(), "masse": masse,
            "schrift_mm": round(lay.schriftgroesse * 25.4 / logik.DPI, 1)}


def _medium(drucker: str) -> logik.Medium:
    server._pruefe_drucker(drucker)
    if drucker not in _medien:
        raise RuntimeError("Rolle noch nicht gelesen.")
    return _medien[drucker]


def op_liste(_: dict) -> dict:
    da = {"haupt": os.environ.get("DRUCKER_ETIKETT"), "zweit": os.environ.get("DRUCKER_ETIKETT2_URL"),
          "niimbot": os.environ.get("DRUCKER_NIIMBOT_URL") or niimbot.port_finden()}
    namen = _vorlagen().get("drucker", {})
    return {"drucker": [{"id": d, "name": namen.get(d, d)} for d in server.DRUCKER if da[d]]}


def op_rolle(a: dict) -> dict:
    d = server._pruefe_drucker(a.get("drucker", ""))
    with _geraet[d]:
        try:
            m = _medien[d] = server._medium_fuer(d)
        except Exception:
            _medien.pop(d, None)   # nie mit einer veralteten Rolle weiterarbeiten
            raise
    return {"roh": m.roh, "text": kurztext(m), "art": art(m), "rot": m.zweifarbig}


def _vorlagen() -> dict:
    return json.loads(_vorlagen_datei.read_text(encoding="utf-8")) if _vorlagen_datei else {}


def op_vorlagen(a: dict) -> dict:
    d, m = a["drucker"], _medium(a["drucker"])
    aus = []
    for v in _vorlagen().get("vorlagen", []):
        if art(m) not in v.get("fuer", []):
            continue
        roh = {**v, "zeilen": [platzhalter(z) for z in v["zeilen"]]}
        if not m.zweifarbig:
            roh |= {"rote_zeilen": [], "rahmen_rot": False}
        try:
            aus.append({"name": v["name"], "etikett": {**etikett(roh), "zeilen": roh["zeilen"]},
                        "png": _bild(d, etikett(roh), m)["png"]})
        except ValueError as f:   # passt nicht auf diese Rolle: nicht anbieten, aber im Protokoll sichtbar
            print(f"Vorlage {v['name']}: {f}", file=sys.stderr)
    return {"vorlagen": aus}


def op_vorschau(a: dict) -> dict:
    return _bild(a["drucker"], etikett(a["etikett"]), _medium(a["drucker"]))


def op_drucken(a: dict) -> dict:
    """Liest die Rolle direkt vor dem Druck neu. Weicht sie von der Vorschau ab, wird nichts gedruckt."""
    d, kopien = server._pruefe_drucker(a.get("drucker", "")), int(a.get("kopien", 0))
    if not 1 <= kopien <= 20:
        raise ValueError("Anzahl muss zwischen 1 und 20 liegen.")
    e = etikett(a["etikett"])
    with _geraet[d]:
        m = server._medium_fuer(d)
        if m.roh != a.get("roh"):
            _medien[d] = m
            raise RuntimeError(f"Rolle gewechselt: Jetzt liegt {kurztext(m)} ein. Nichts gedruckt, bitte Vorschau prüfen.")
        with _render:
            text = server._drucken(kopien=kopien, drucker=d, medium=m, **_parameter(e, m))
    return {"text": text.splitlines()[0]}


SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["antwort", "zeilen", "rote_zeilen", "rahmen", "rahmen_rot", "qr", "anzahl", "hoehe_mm"],
    "properties": {
        "antwort": {"type": "string", "description": "ein kurzer deutscher Satz: was geändert wurde oder eine Rückfrage"},
        "zeilen": {"type": "array", "items": {"type": "string"}, "maxItems": logik.MAX_ZEILEN},
        "rote_zeilen": {"type": "array", "items": {"type": "integer"}},
        "rahmen": {"type": "boolean"}, "rahmen_rot": {"type": "boolean"}, "qr": {"type": "string"},
        "anzahl": {"type": "integer", "minimum": 1, "maximum": 20}, "hoehe_mm": {"type": "number"}},
}

ANWEISUNG = """Du gestaltest kleine Etiketten in einer Etiketten-App. Du bekommst den aktuellen Entwurf und einen Wunsch
und gibst immer den vollständigen neuen Entwurf zurück.
Regeln:
- Genau ein Entwurf. 1 bis 4 kurze Zeilen, keine Romane. Erste Zeile = worum es geht.
- Keine Emojis, keine Symbole, keine Platzhalter in geschweiften Klammern. Umlaute richtig schreiben.
- Datum immer ausgerechnet als TT.MM.JJ. Nur hinschreiben, wenn der Wunsch ein Datum nennt oder nahelegt.
- Nichts dazuerfinden (Mengen, Haltbarkeit, Orte). Fehlt etwas Wichtiges, Entwurf ohne es machen und in "antwort" nachfragen.
- Bei Änderungswünschen nur das Gewünschte ändern, alles andere unverändert lassen.
- Rot (rote_zeilen ab 1 gezählt, rahmen_rot) nur, wenn die Rolle Rot kann. Kann sie es nicht, in "antwort" sagen.
- "Name", "Titel" oder "Überschrift" in Rot meint Zeile 1, also rote_zeilen [1]. Direkt umsetzen, nicht nachfragen.
- qr bleibt leer, außer der Wunsch verlangt einen QR-Code und nennt den Inhalt.
- hoehe_mm gilt nur bei Endlosrolle: 20 bis 25, größer nur auf ausdrücklichen Wunsch.
- Du kannst nicht drucken. Wird Drucken verlangt: in "antwort" auf den Druckknopf hinweisen, nie behaupten, es sei gedruckt."""


def _claude() -> str:
    for p in (os.environ.get("CLAUDE_CLI"), shutil.which("claude"), str(Path.home() / ".local/bin/claude")):
        if p and Path(p).is_file():
            return p
    raise RuntimeError("Claude Code wurde nicht gefunden.")


def chat_prompt(a: dict, medium: logik.Medium, heute: date | None = None) -> str:
    heute = heute or date.today()
    tage = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
    return json.dumps({
        "heute": f"{tage[heute.weekday()]}, {heute:%d.%m.%Y}",
        "rolle": kurztext(medium), "endlosrolle": medium.endlos, "rolle_kann_rot": medium.zweifarbig,
        "aktueller_entwurf": {**(a.get("etikett") or {}), "anzahl": a.get("anzahl", 1)},
        "bisheriger_chat": (a.get("verlauf") or [])[-8:],
        "wunsch": str(a.get("text", ""))[:MAX_CHAT_ZEICHEN]}, ensure_ascii=False, indent=1)


def chat_ergebnis(d: dict, medium: logik.Medium) -> dict:
    """KI-Antwort pruefen, bevor sie in die Felder kommt. Emojis und Rot ohne Rot-Rolle fallen hier sicher weg."""
    ohne = lambda z: re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]", "", z).strip()
    qr = str(d.get("qr") or "").strip().strip("\"'`").strip()   # Haiku schreibt fuer "leer" gern zwei Anfuehrungszeichen
    if qr.lower() in ("none", "null", "leer", "aus", "kein", "keiner", "-"):
        qr = ""
    e = etikett({**d, "zeilen": [ohne(z) for z in d["zeilen"]], "qr": qr})
    if not medium.zweifarbig:
        e |= {"rote_zeilen": [], "rahmen_rot": False}
    return {"antwort": str(d["antwort"]).strip()[:600], "etikett": e, "anzahl": min(20, max(1, int(d["anzahl"])))}


def op_chat(a: dict) -> dict:
    if not str(a.get("text", "")).strip():
        raise ValueError("Kein Text.")
    m = _medium(a["drucker"])
    befehl = [_claude(), "-p", "--model", CHAT_MODELL, "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
              "--system-prompt", ANWEISUNG, "--tools", "", "--strict-mcp-config", "--setting-sources", "",
              "--disable-slash-commands", "--no-session-persistence"]
    try:
        r = subprocess.run(befehl, input=chat_prompt(a, m), capture_output=True, text=True, timeout=90,
                           cwd=tempfile.gettempdir())
    except subprocess.TimeoutExpired:
        raise RuntimeError("Claude hat nach 90 Sekunden nicht geantwortet.") from None
    try:
        antwort = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise RuntimeError("Claude antwortet nicht: " + (r.stderr or r.stdout).strip()[-200:]) from None
    d = antwort.get("structured_output")
    if antwort.get("is_error") or not isinstance(d, dict):
        raise RuntimeError("Claude: " + str(antwort.get("result") or "keine verwertbare Antwort")[:200])
    aus = chat_ergebnis(d, m)
    _bild(a["drucker"], aus["etikett"], m)   # passt nicht aufs Etikett -> Fehler, Felder bleiben unveraendert
    return aus


OPS = {"liste": op_liste, "rolle": op_rolle, "vorlagen": op_vorlagen, "vorschau": op_vorschau,
       "drucken": op_drucken, "chat": op_chat}


def bearbeite(zeile: str) -> dict:
    nr = None
    try:
        a = json.loads(zeile)
        nr = a.get("id")
        if a.get("op") not in OPS:
            raise ValueError(f"Unbekannte Aktion: {a.get('op')!r}")
        return {"id": nr, "ok": True, "daten": OPS[a["op"]](a)}
    except Exception as e:
        return {"id": nr, "ok": False, "fehler": str(e) or type(e).__name__}


def main() -> None:
    global _vorlagen_datei
    p = argparse.ArgumentParser(description="JSON-Zeilen-Dienst für die Etiketten-App")
    p.add_argument("--vorlagen", type=Path)
    p.add_argument("--claude-config", type=Path, default=Path.home() / ".claude.json")
    arg = p.parse_args()
    _vorlagen_datei = arg.vorlagen
    env_aus_claude(arg.claude_config)

    def antworte(zeile: str) -> None:
        aus = json.dumps(bearbeite(zeile), ensure_ascii=False)
        with _ausgabe:
            print(aus, flush=True)

    laufend = []
    for zeile in sys.stdin:
        if zeile.strip():
            t = threading.Thread(target=antworte, args=(zeile,))
            t.start()
            laufend = [x for x in laufend if x.is_alive()] + [t]
    for t in laufend:   # Fenster zu: laufenden Druck noch sauber beenden
        t.join()


if __name__ == "__main__":
    main()
