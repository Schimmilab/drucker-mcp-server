"""Tabelle fuer Serienetiketten lesen: CSV, kopierte Zellen (Tabulator-getrennt) oder Numbers-Datei. Erste Zeile = Spaltennamen."""
from __future__ import annotations

import csv
import io
import tempfile
from datetime import date, datetime
from pathlib import Path

from drucker_mcp import makros

MAX_DATENSAETZE = 500


def _text(wert) -> str:
    if wert is None:
        return ""
    if isinstance(wert, bool):
        return "ja" if wert else "nein"
    if isinstance(wert, float):
        return str(int(wert)) if wert.is_integer() else f"{wert:.10g}".replace(".", ",")
    if isinstance(wert, (date, datetime)):
        return wert.strftime("%d.%m.%Y")
    return " ".join(str(wert).split())


def _dekodiere(roh: bytes) -> str:
    if roh[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return roh.decode("utf-16")
    try:
        return roh.decode("utf-8-sig")
    except UnicodeDecodeError:
        return roh.decode("cp1252", errors="replace")   # Excel unter Windows


def zeilen_aus_text(text: str) -> list[list[str]]:
    kopf = next((z for z in text.splitlines() if z.strip()), "")
    trenner = max("\t;,", key=kopf.count)   # bei Gleichstand (eine Spalte) egal
    return list(csv.reader(io.StringIO(text), delimiter=trenner))


def zeilen_aus_numbers(roh: bytes) -> list[list]:
    try:
        from numbers_parser import Document
    except ImportError:
        raise RuntimeError("Numbers-Dateien kann dieser Dienst nicht lesen (Zusatz 'numbers' fehlt). "
                           "Bitte in Numbers als CSV exportieren oder die Zellen kopieren.") from None
    with tempfile.TemporaryDirectory(prefix="etiketten-app-") as d:
        datei = Path(d) / "tabelle.numbers"
        datei.write_bytes(roh)
        for blatt in Document(str(datei)).sheets:
            for t in blatt.tables:
                zeilen = [[z.value for z in reihe] for reihe in t.rows()]
                if sum(any(_text(w) for w in z) for z in zeilen) >= 2:
                    return zeilen
    return []


def lies(roh: bytes, dateiname: str = "") -> dict:
    """-> {"spalten": [...], "datensaetze": [{Spalte: Wert}], "hinweis": str}. Wirft ValueError, wenn nichts Brauchbares drin ist."""
    zeilen = zeilen_aus_numbers(roh) if dateiname.lower().endswith(".numbers") else zeilen_aus_text(_dekodiere(roh))
    zeilen = [[_text(w) for w in z] for z in zeilen]
    zeilen = [z for z in zeilen if any(z)]
    if len(zeilen) < 2:
        raise ValueError("In der Tabelle fehlen Daten: Erste Zeile sind die Spaltennamen, darunter die Etiketten.")
    breite = max(i + 1 for z in zeilen for i, w in enumerate(z) if w)
    spalten: list[str] = []
    for i in range(breite):
        name = (zeilen[0][i] if i < len(zeilen[0]) else "").replace("{", "").replace("}", "").strip() or f"Spalte {i + 1}"
        if name.lower().startswith("datum") or makros.ist_makro(name):   # {datum}, {nr} … sind schon Makros
            name = f"Tabelle {name}"
        n, basis = 2, name
        while name in spalten:
            name, n = f"{basis} {n}", n + 1
        spalten.append(name)
    daten = [dict(zip(spalten, z + [""] * (breite - len(z)))) for z in zeilen[1:]]
    if len(daten) > MAX_DATENSAETZE:
        raise ValueError(f"Die Tabelle hat {len(daten)} Zeilen, höchstens {MAX_DATENSAETZE} gehen auf einmal.")
    plz = next((s for s in spalten if s.lower() == "plz"), None)
    kurz = sum(1 for d in daten if plz and d[plz].isdigit() and len(d[plz]) == 4)
    hinweis = f"{kurz} × vierstellige PLZ: Bitte prüfen, ob vorn eine Null fehlt." if kurz else ""
    return {"spalten": spalten, "datensaetze": daten, "hinweis": hinweis}


_PAARE = [(("vorname",), ("name", "nachname")), (("straße", "strasse"), ("nr", "nr.", "hausnummer", "hausnr", "hausnr.")),
          (("plz",), ("ort", "stadt"))]


def vorschlag(spalten: list[str], max_zeilen: int) -> dict:
    """Entwurf aus den Spalten: je Spalte eine Zeile, Zusammengehoeriges (PLZ + Ort …) in eine Zeile."""
    klein = {s.lower(): s for s in spalten}
    dazu: dict[str, str] = {}
    for a, b in _PAARE:
        x, y = next((klein[k] for k in a if k in klein), None), next((klein[k] for k in b if k in klein), None)
        if x and y:
            dazu[x] = y
    zeilen = ["{%s}" % s + (" {%s}" % dazu[s] if s in dazu else "") for s in spalten if s not in dazu.values()]
    return {"zeilen": zeilen[:max_zeilen], "links": "plz" in klein}
