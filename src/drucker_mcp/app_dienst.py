"""Lokaler Dienst fuer die Etiketten-App: eine JSON-Zeile rein (stdin), eine JSON-Zeile raus (stdout).

Anfrage: {"id": 1, "op": "rolle", "drucker": "haupt"}   Antwort: {"id": 1, "ok": true, "daten": {...}}
Aktionen: siehe OPS. Kein Netzwerk-Port, endet mit dem Fenster (stdin zu).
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
from datetime import date
from pathlib import Path

from drucker_mcp import grafik, logik, makros, niimbot, server, tabelle

STANDARD_HOEHE = 22      # mm, Endlosrolle quer
MAX_CHAT_ZEICHEN = 2000
CHAT_MODELL = "haiku"
_medien: dict[str, logik.Medium] = {}
_geraet = {d: threading.Lock() for d in server.DRUCKER}   # ein Zugriff je Drucker, der Brother antwortet sonst mit 503
_render = threading.Lock()
_ausgabe = threading.Lock()
_datei = threading.Lock()    # Vorlagen lesen, aendern, schreiben als ein Schritt
_vorlagen_datei: Path | None = None


def env_aus_claude(datei: Path) -> None:
    """DRUCKER_*-Einstellungen aus der Claude-Code-Konfiguration uebernehmen, damit es nur eine Quelle gibt."""
    if any(k.startswith("DRUCKER_") and k != "DRUCKER_NIIMBOT_ROLLEN_DATEI" for k in os.environ) or not datei.is_file():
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


def paar(medium: logik.Medium) -> str:
    """Mehrere Etiketten je Vorschub: 'rechts', 'unten' (je zwei) oder 'raster' (Block), sonst ''.
    Text des zweiten im Feld "rechts", beim Block dort eine Zeile je weiterem Etikett."""
    nr = medium.roh.removeprefix("niimbot:")
    return "rechts" if nr in niimbot.ZWEISPALTIG else "unten" if nr in niimbot.GESTAPELT else "raster" if nr in niimbot.RASTER else ""


def kurztext(medium: logik.Medium) -> str:
    if medium.roh.startswith("niimbot:"):
        rolle = niimbot.Rolle(medium.roh.removeprefix("niimbot:"), "", 0, 0, 1)
        breite, laenge, _ = niimbot.format_der_rolle(rolle)
        if rolle.barcode in niimbot.ZWEISPALTIG:
            return f"2 × {laenge:g} × {breite:g} mm"
        if rolle.barcode in niimbot.RASTER:
            return f"{len(niimbot.raster_ecken(rolle.barcode))} × {breite:g} × {laenge:g} mm"
        if rolle.barcode in niimbot.GESTAPELT:
            return f"2 × {breite:g} × {laenge:g} mm"
        return f"rund, {breite:g} mm" if art(medium) == "rund" else f"{breite:g} × {laenge:g} mm"
    if medium.roh in logik.BROTHER_QL_LABELS:
        _, _, nenn, wie = logik.BROTHER_QL_LABELS[medium.roh]
        return f"{nenn} mm" if wie == "vorgestanzt" else f"{nenn} mm {wie}"
    return f"{medium.breite_mm:g} mm endlos" if medium.endlos else f"{medium.breite_mm:g} × {medium.laenge_mm:g} mm"


def fuelle(zeile: str, werte: dict) -> str:
    """{Spalte} durch den Wert aus der Tabelle ersetzen. Unbekannte Spalte -> Fehler statt Klammern auf dem Etikett."""
    def wert(m: re.Match) -> str:
        if m[1] not in werte:
            raise ValueError(f"Die Tabelle hat keine Spalte „{m[1]}“.")
        return str(werte[m[1]])
    return re.sub(r"\{([^{}]+)\}", wert, zeile)


def spalten_in(roh: dict) -> list[str]:
    """Tabellenspalten, die ein Etikett verwendet (Makros wie {datum} zaehlen nicht)."""
    text = "\n".join([*(roh.get("zeilen") or []), *(roh.get("rechts") or []), str(roh.get("qr") or "")])
    return list(dict.fromkeys(re.findall(r"\{([^{}\n]+)\}", makros.fuelle_aus(text))))


def etikett(roh: dict, werte: dict | None = None, vorlage: bool = False, nr: int = 1) -> dict:
    """Eingaben pruefen und auf die bekannten Felder begrenzen. Wirft ValueError bei Unsinn.
    werte: Datensatz einer Serie. vorlage: Platzhalter stehen lassen (zum Speichern). nr: Wert von {nr}."""
    zeilen = roh.get("zeilen") or []
    rechts = roh.get("rechts") or []
    if not all(isinstance(l, list) and all(isinstance(z, str) for z in l) for l in (zeilen, rechts)):
        raise ValueError("zeilen muss eine Liste von Texten sein.")
    def fertig(z: str) -> str:
        if vorlage:
            return z
        z = makros.fuelle_aus(z, nr=nr)
        return z if werte is None else fuelle(z, werte)
    alle = [fertig(z.strip()).strip()[:200] for z in zeilen]
    rot_an = {int(n) for n in (roh.get("rote_zeilen") or [])}
    # Leere Zeilen fallen weg; Rot und Schriftstufe wandern mit ihrer Zeile mit.
    groessen = list(roh.get("groessen") or [])
    groessen = [g if g in logik.STUFEN else "mittel" for g in groessen] + ["mittel"] * len(alle)
    paare = [(z, i + 1 in rot_an, groessen[i]) for i, z in enumerate(alle) if z]
    bild = str(roh.get("bild") or "")
    if len(bild) > 1_000_000:
        raise ValueError("Das Bild ist zu groß.")
    if not paare and not bild:
        raise ValueError("Noch kein Text.")
    if werte is None and not vorlage and (offen := spalten_in(roh)):
        raise ValueError(f"{{{offen[0]}}} steht für eine Tabellenspalte. Dafür erst eine Tabelle laden.")
    hoehe = min(100.0, max(12.0, float(roh.get("hoehe_mm") or STANDARD_HOEHE)))
    return {"zeilen": [z for z, _, _ in paare], "rechts": [z for z in (fertig(z.strip()).strip()[:200] for z in rechts) if z],
            "rote_zeilen": [i + 1 for i, (_, r, _) in enumerate(paare) if r],
            "groessen": [g for _, _, g in paare], "links": bool(roh.get("links")),
            "rahmen": bool(roh.get("rahmen")), "rahmen_rot": bool(roh.get("rahmen_rot")),
            "qr": fertig(str(roh.get("qr") or "").strip())[:500], "hoehe_mm": hoehe, "laenge_auto": bool(roh.get("laenge_auto")),
            "format": roh.get("format") if roh.get("format") in ("hoch", "quer") else "",
            "bild": bild, "bild_platz": roh.get("bild_platz") if roh.get("bild_platz") in ("links", "oben") else "auto",
            "bild_groesse": roh.get("bild_groesse") if roh.get("bild_groesse") in logik.STUFEN else "mittel"}


def format_von(e: dict) -> str:
    """Endlosrolle: 'hoch' = Text ueber die Rollenbreite (Standard), 'quer' = um 90 Grad gedreht, entlang des Bandes."""
    return e.get("format") or "hoch"


def _parameter(e: dict, medium: logik.Medium) -> dict:
    quer = medium.endlos and format_von(e) == "hoch"   # quer im Sinne von logik: Text quer zur Rolle
    return {"zeilen": e["zeilen"], "laenge_mm": e["hoehe_mm"] if medium.endlos and not e["laenge_auto"] else None, "qr": e["qr"], "rahmen": e["rahmen"],
            "groesse": "gross", "quer": quer, "rote_zeilen": e["rote_zeilen"] or None, "rahmen_rot": e["rahmen_rot"],
            "stufen": e["groessen"], "links": e["links"], "bild": grafik.aus_text(e["bild"]) if e["bild"] else None,
            "bild_platz": e["bild_platz"], "bild_groesse": e["bild_groesse"],
            "zeilen_rechts": (e["rechts"] or None) if paar(medium) else None}


def op_bild(a: dict) -> dict:
    """Bilddatei aus der App pruefen und so verkleinern, dass sie in Etikett und Vorlage passt."""
    grau = grafik.lade(base64.b64decode(str(a.get("b64") or "")))
    return {"bild": grafik.als_text(grau), "foto": grafik.ist_foto(grau)}


def _bild(drucker: str, e: dict, medium: logik.Medium) -> dict:
    with _render, tempfile.TemporaryDirectory(prefix="etiketten-app-") as d:
        alt, server.AUSGABE = server.AUSGABE, Path(d)
        try:
            _, lay, ziel = server._vorschau(drucker=drucker, medium=medium, **_parameter(e, medium))
            png = (logik.druckdatei(ziel) if medium.endlos else ziel).read_bytes()   # endlos: so, wie es aus dem Drucker kommt
        finally:
            server.AUSGABE = alt
    masse = f"{medium.breite_mm:g} × {lay.laenge_mm:g} mm" if medium.endlos else kurztext(medium)
    return {"png": base64.b64encode(png).decode(), "masse": masse, "laenge_mm": lay.laenge_mm,
            "schrift_mm": round(lay.schriftgroesse * 25.4 / logik.DPI, 1), "am_anschlag": list(lay.am_anschlag)}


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
        except niimbot.UnbekannteRolle as f:   # kein Fehler: die App fragt nach der Groesse
            _medien.pop(d, None)
            return {"unbekannt": f.barcode}
        except Exception:
            _medien.pop(d, None)   # nie mit einer veralteten Rolle weiterarbeiten
            raise
    aus = {"roh": m.roh, "text": kurztext(m), "art": art(m), "rot": m.zweifarbig, "zwei": paar(m)}
    nr = m.roh.removeprefix("niimbot:")
    if nr != m.roh and nr in niimbot.rollen_aus_datei():   # selbst angelegt, also aenderbar
        breite, laenge, _ = niimbot.rollen_tabelle()[nr]
        aus["eigen"] = {"nr": nr, "breite": breite, "laenge": laenge}
    return aus


def op_rolle_anlegen(a: dict) -> dict:
    with _datei:
        return {"rolle": niimbot.rolle_anlegen(str(a.get("nr") or ""), float(a.get("breite") or 0), float(a.get("laenge") or 0),
                                               bool(a.get("rot")), bool(a.get("rund")))}


def _vorlagen() -> dict:
    return json.loads(_vorlagen_datei.read_text(encoding="utf-8")) if _vorlagen_datei else {}


def op_vorlagen(a: dict) -> dict:
    d, m = a["drucker"], _medium(a["drucker"])
    aus = []
    for v in _vorlagen().get("vorlagen", []):
        if art(m) not in v.get("fuer", []):
            continue
        roh = dict(v)
        if not m.zweifarbig:
            roh |= {"rote_zeilen": [], "rahmen_rot": False}
        try:
            spalten = spalten_in(v)   # Serienvorlage: Bild zeigt die Spaltennamen, die Felder behalten {Spalte}
            aus.append({"name": v["name"], "etikett": etikett(roh, {n: f"{{{n}}}" for n in spalten}),
                        "roh": etikett(v, vorlage=True), "png": _bild(d, etikett(roh, {n: n for n in spalten}), m)["png"]})
        except ValueError as f:   # passt nicht auf diese Rolle: nicht anbieten, aber im Protokoll sichtbar
            print(f"Vorlage {v['name']}: {f}", file=sys.stderr)
    return {"vorlagen": aus}


FORMEN = ("endlos", "rund", "fest")


def _schreibe(d: dict) -> None:
    """Eine Zeile je Vorlage, damit die Datei von Hand lesbar bleibt. Erst fertig schreiben, dann austauschen."""
    zeile = lambda v: "    " + json.dumps(v, ensure_ascii=False)
    teile = []
    for k, w in d.items():
        liste = isinstance(w, list) and w and all(isinstance(x, dict) for x in w)
        teile.append(f"  {json.dumps(k)}: " + ("[\n" + ",\n".join(map(zeile, w)) + "\n  ]" if liste else json.dumps(w, ensure_ascii=False)))
    neu = _vorlagen_datei.with_suffix(".neu")
    neu.write_text("{\n" + ",\n".join(teile) + "\n}\n", encoding="utf-8")
    json.loads(neu.read_text(encoding="utf-8"))
    os.replace(neu, _vorlagen_datei)


def _name(roh) -> str:
    n = " ".join(str(roh or "").split())[:60]
    if not n:
        raise ValueError("Die Vorlage braucht einen Namen.")
    return n


def _saeubern(v: dict, name: str, fuer: list | None) -> dict:
    e = {k: w for k, w in etikett(v, vorlage=True).items() if w or k in ("zeilen", "hoehe_mm")}
    if set(e.get("groessen", ["mittel"])) == {"mittel"}:
        e.pop("groessen", None)
    if e.get("bild"):
        grafik.aus_text(e["bild"])   # beschaedigtes Bild gar nicht erst aufnehmen
    else:
        for k in ("bild_platz", "bild_groesse"):
            e.pop(k, None)
    fuer = [f for f in fuer or [] if f in FORMEN] or [f for f in FORMEN if f != "rund" or not e.get("qr")]
    return {"name": name, "fuer": fuer, **e}


def op_vorlage_speichern(a: dict) -> dict:
    """alt = bisheriger Name beim Bearbeiten, sonst leer. Ein vergebener Name wird nie still ueberschrieben."""
    if not _vorlagen_datei:
        raise RuntimeError("Keine Vorlagendatei eingestellt.")
    name, alt, heute = _name(a.get("name")), a.get("alt") or None, f"{date.today():%d.%m.%y}"
    roh = dict(a["etikett"])
    datum = any(heute in z for z in roh.get("zeilen", []))
    roh["zeilen"] = [z.replace(heute, "{datum}") for z in roh.get("zeilen", [])]
    with _datei:
        d = _vorlagen()
        liste = d.setdefault("vorlagen", [])
        i = next((i for i, v in enumerate(liste) if v["name"] == alt), None) if alt else None
        if alt and i is None:
            raise ValueError(f"Die Vorlage „{alt}“ gibt es nicht mehr.")
        if any(v["name"].lower() == name.lower() for j, v in enumerate(liste) if j != i):
            raise ValueError(f"„{name}“ gibt es schon. Bitte einen anderen Namen nehmen.")
        neu = _saeubern(roh, name, liste[i].get("fuer") if i is not None else None)
        if i is None:
            liste.insert(0, neu)
        else:
            liste[i] = neu
        _schreibe(d)
    return {"name": name, "datum": datum}


def op_vorlage_loeschen(a: dict) -> dict:
    """Nimmt die Vorlage aus der Liste; sie bleibt unter "geloescht" in der Datei und laesst sich zurueckholen."""
    return _verschiebe(a.get("name"), "vorlagen", "geloescht")


def op_vorlage_zurueck(a: dict) -> dict:
    return _verschiebe(a.get("name"), "geloescht", "vorlagen")


def _verschiebe(name, von: str, nach: str) -> dict:
    with _datei:
        d = _vorlagen()
        v = next((v for v in d.get(von, []) if v["name"] == name), None)
        if not v:
            raise ValueError(f"Die Vorlage „{name}“ gibt es nicht.")
        if nach == "vorlagen" and any(x["name"].lower() == name.lower() for x in d[nach]):
            raise ValueError(f"„{name}“ gibt es schon wieder.")
        d[von].remove(v)
        d.setdefault(nach, []).insert(0, v)
        _schreibe(d)
    return {"name": name}


def _sichern_dialog(vorschlag: str) -> Path | None:
    r = subprocess.run(["osascript", "-e", "on run argv", "-e",
                        'return POSIX path of (choose file name with prompt "Vorlagen sichern" default name (item 1 of argv))',
                        "-e", "end run", vorschlag], capture_output=True, text=True)
    if "-128" in r.stderr:   # Abbrechen
        return None
    if r.returncode or not r.stdout.startswith("/"):
        raise RuntimeError(r.stderr.strip() or "Der Sichern-Dialog lieferte keinen Ort.")
    p = Path(r.stdout.rstrip("\n"))
    return p if p.suffix == ".json" else p.with_name(p.name + ".json")


def op_vorlagen_export(_: dict) -> dict:
    liste = _vorlagen().get("vorlagen", [])
    ziel = _sichern_dialog(f"etiketten-vorlagen-{date.today():%Y-%m-%d}.json")
    if ziel:
        ziel.write_text(json.dumps({"art": "etiketten-vorlagen", "vorlagen": liste}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"pfad": str(ziel) if ziel else None, "anzahl": len(liste)}


def op_vorlagen_import(a: dict) -> dict:
    """Fuegt hinzu, ueberschreibt nie. Gleicher Name mit anderem Inhalt bekommt eine Nummer. Eine kaputte Vorlage -> nichts importiert."""
    try:
        liste = json.loads(a["text"])["vorlagen"]
        neu = [_saeubern(v, _name(v["name"]), v.get("fuer")) for v in liste]
    except (ValueError, KeyError, TypeError, AttributeError) as f:
        raise ValueError("Das ist keine Vorlagendatei dieser App. Es wurde nichts importiert.") from f
    dazu, da = [], 0
    with _datei:
        d = _vorlagen()
        alle = d.setdefault("vorlagen", [])
        for v in neu:
            inhalt = {k: w for k, w in v.items() if k != "name"}
            if any(x["name"].lower() == v["name"].lower() and
                   {k: w for k, w in _saeubern(x, x["name"], x.get("fuer")).items() if k != "name"} == inhalt for x in alle):
                da += 1
                continue
            n, basis = 2, v["name"]
            while any(x["name"].lower() == v["name"].lower() for x in alle):
                v["name"], n = f"{basis} ({n})", n + 1
            alle.append(v)
            dazu.append(v["name"])
        if dazu:
            _schreibe(d)
    return {"neu": dazu, "schon_da": da}


def op_tabelle(a: dict) -> dict:
    t = tabelle.lies(base64.b64decode(a["b64"]), str(a.get("name", "")))
    return {**t, "vorschlag": tabelle.vorschlag(t["spalten"], logik.MAX_ZEILEN)}


def op_serie_pruefen(a: dict) -> dict:
    """Setzt jedes Etikett der Serie einmal, ohne zu drucken. Liefert die Datensaetze, die nicht gehen."""
    m, fehler = _medium(a["drucker"]), []
    for nr, werte in a["datensaetze"]:
        try:
            _bild(a["drucker"], etikett(a["etikett"], werte, nr=nr), m)
        except ValueError as f:
            fehler.append({"nr": nr, "text": str(f)})
    return {"fehler": fehler}


def op_makros(a: dict) -> dict:
    return {"makros": makros.liste(min(9999, max(0, int(a.get("plus") or 0))))}


def op_vorschau(a: dict) -> dict:
    return _bild(a["drucker"], etikett(a["etikett"], a.get("werte"), nr=int(a.get("nr") or 1)), _medium(a["drucker"]))


def op_drucken(a: dict) -> dict:
    """Liest die Rolle direkt vor dem Druck neu. Weicht sie von der Vorschau ab, wird nichts gedruckt."""
    d, kopien = server._pruefe_drucker(a.get("drucker", "")), int(a.get("kopien", 0))
    if not 1 <= kopien <= 20:
        raise ValueError("Anzahl muss zwischen 1 und 20 liegen.")
    start, werte = int(a.get("nr") or 1), a.get("werte")
    e = etikett(a["etikett"], werte, nr=start)
    # {nr} zaehlt ueber die Kopien; in einer Serie ist es die Nummer des Datensatzes, Kopien bleiben dann gleich.
    einzeln = kopien > 1 and werte is None and makros.zaehlt("\n".join([*a["etikett"]["zeilen"], *(a["etikett"].get("rechts") or []), str(a["etikett"].get("qr") or "")]))
    alle = [etikett(a["etikett"], nr=start + i) for i in range(kopien)] if einzeln else [e]
    with _geraet[d]:
        m = server._medium_fuer(d)
        if m.roh != a.get("roh"):
            _medien[d] = m
            raise RuntimeError(f"Rolle gewechselt: Jetzt liegt {kurztext(m)} ein. Nichts gedruckt, bitte Vorschau prüfen.")
        if einzeln:
            _bild(d, alle[-1], m)   # laengste Nummer passt nicht -> gar nicht erst anfangen
        for i, x in enumerate(alle):
            try:
                with _render:
                    text = server._drucken(kopien=1 if einzeln else kopien, drucker=d, medium=m, **_parameter(x, m))
            except Exception as f:
                if i:
                    raise RuntimeError(f"{i} von {kopien} gedruckt, dann: {f}") from f
                raise
    return {"text": text.splitlines()[0]}


SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["antwort", "zeilen", "groessen", "rote_zeilen", "links", "rahmen", "rahmen_rot", "qr", "anzahl", "hoehe_mm", "laenge_auto", "format"],
    "properties": {
        "antwort": {"type": "string", "description": "ein kurzer deutscher Satz: was geändert wurde oder eine Rückfrage"},
        "zeilen": {"type": "array", "items": {"type": "string"}, "maxItems": logik.MAX_ZEILEN},
        "groessen": {"type": "array", "items": {"type": "string", "enum": list(logik.STUFEN)}, "maxItems": logik.MAX_ZEILEN},
        "rote_zeilen": {"type": "array", "items": {"type": "integer"}},
        "links": {"type": "boolean"}, "rahmen": {"type": "boolean"}, "rahmen_rot": {"type": "boolean"}, "qr": {"type": "string"},
        "anzahl": {"type": "integer", "minimum": 1, "maximum": 20}, "hoehe_mm": {"type": "number"}, "laenge_auto": {"type": "boolean"},
        "format": {"type": "string", "enum": ["hoch", "quer"]},
        "rechts": {"type": "array", "items": {"type": "string"}, "maxItems": logik.MAX_ZEILEN}},
}

ANWEISUNG = """Du gestaltest kleine Etiketten in einer Etiketten-App. Du bekommst den aktuellen Entwurf und einen Wunsch
und gibst immer den vollständigen neuen Entwurf zurück.
Regeln:
- Genau ein Entwurf. 1 bis 4 kurze Zeilen, keine Romane. Erste Zeile = worum es geht.
- Geschweifte Klammern nur für serienspalten und Makros. Makros füllt die App beim Drucken aus: {datum} = Druckdatum, {datum+30} =
  30 Tage später, {datum lang}, {tag} = Wochentag, {monat}, {kw}, {jahr}, {uhrzeit}, {nr} = laufende Nummer 1, 2, 3 …
  Nur verwenden, wenn der Wunsch das verlangt ("immer das aktuelle Datum", "Druckdatum", "durchnummerieren").
  Vorhandene unverändert behalten. Umlaute richtig schreiben.
- Smileys, Symbole und Piktogramme gehen: als Emoji direkt in den Text schreiben, sie werden einfarbig gedruckt. Nur einsetzen,
  wenn der Wunsch eins verlangt ("Smiley", "Herz", "mit Chili drauf"), sonst nie ungefragt. Soll es groß sein, als eigene Zeile
  mit "gross". Ein Symbol ganz allein (genau eine Zeile, sonst nichts) füllt das ganze Etikett: so machen bei
  "formatfüllend", "nur ein Smiley" oder "so groß wie möglich". Vorhandene behalten.
- "hat_bild": Auf dem Etikett liegt ein eigenes Bild, es bleibt von selbst erhalten. Eigene Bilder oder Logos kannst du nicht
  erzeugen; dafür in "antwort" auf den Knopf "Bild" hinweisen.
- Datum sonst ausgerechnet als TT.MM.JJ. Nur hinschreiben, wenn der Wunsch ein Datum nennt oder nahelegt.
- Nichts dazuerfinden (Mengen, Haltbarkeit, Orte). Fehlt etwas Wichtiges, Entwurf ohne es machen und in "antwort" nachfragen.
- Bei Änderungswünschen nur das Gewünschte ändern, alles andere unverändert lassen.
- groessen: je Zeile "klein", "mittel" oder "gross", gleiche Anzahl wie zeilen. Standard ist "mittel"; die App macht jede
  Zeile schon so groß wie möglich. "gross" für das Wichtigste, "klein" für Nebensachen. Vorhandene Stufen beibehalten.
- links: true nur für Adressen und ähnliche Blöcke (linksbündig, gleiche Schriftgröße), dann bis zu 6 Zeilen. Sonst unverändert.
- Sind "serienspalten" angegeben, wird das Etikett je Tabellenzeile gedruckt: {Spaltenname} genau so geschrieben setzt den
  Wert ein. Nur diese Spalten verwenden, vorhandene {…} behalten.
- Rot (rote_zeilen ab 1 gezählt, rahmen_rot) nur, wenn die Rolle Rot kann. Kann sie es nicht, in "antwort" sagen.
- "Name", "Titel" oder "Überschrift" in Rot meint Zeile 1, also rote_zeilen [1]. Direkt umsetzen, nicht nachfragen.
- qr bleibt leer, außer der Wunsch verlangt einen QR-Code und nennt den Inhalt.
- hoehe_mm gilt nur bei Endlosrolle und ist die Länge, die von der Rolle abgeschnitten wird: 20 bis 25, größer nur auf
  ausdrücklichen Wunsch (höchstens 100). Die andere Seite ist immer die Rollenbreite.
- format gilt nur bei Endlosrolle: "hoch" = Text läuft über die Rollenbreite, "quer" = Text um 90 Grad gedreht, entlang des
  Bandes. Ohne Wunsch unverändert lassen. Bei Wechsel auf "quer" ohne genannte Länge laenge_auto auf true setzen.
- laenge_auto true = die Länge richtet sich nach dem Text, hoehe_mm zählt dann nicht. Nennt der Nutzer eine Länge: false.
- rechts gilt nur bei "zwei_etiketten_je_reihe": zeilen ist dann das erste (linke oder obere), rechts das zweite Etikett. Nennt der Wunsch zwei
  verschiedene Texte ("Flur und Keller"), kommt der erste in zeilen und der zweite in rechts. Leer = beide gleich. anzahl zählt
  dort Reihen, also je zwei Etiketten.
- Bei "etiketten_je_block" ist zeilen das erste Etikett (nur 15 × 8 mm, höchstens ein bis zwei kurze Zeilen), rechts enthält
  eine Zeile je weiterem Etikett, höchstens fünf. Fehlende bekommen den Text des ersten. anzahl zählt dort Blöcke.
- Du kannst nicht drucken. Wird Drucken verlangt: in "antwort" auf den Druckknopf hinweisen, nie behaupten, es sei gedruckt."""


def _claude() -> str:
    for p in (os.environ.get("CLAUDE_CLI"), shutil.which("claude"), str(Path.home() / ".local/bin/claude")):
        if p and Path(p).is_file():
            return p
    raise RuntimeError("Claude Code wurde nicht gefunden.")


def chat_prompt(a: dict, medium: logik.Medium, heute: date | None = None) -> str:
    heute, entwurf = heute or date.today(), a.get("etikett") or {}
    tage = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
    return json.dumps({
        "heute": f"{tage[heute.weekday()]}, {heute:%d.%m.%Y}",
        "rolle": kurztext(medium), "endlosrolle": medium.endlos, "rolle_kann_rot": medium.zweifarbig,
        **({"etiketten_je_block": 6} if paar(medium) == "raster" else {"zwei_etiketten_je_reihe": True} if paar(medium) else {}),
        "aktueller_entwurf": {**{k: w for k, w in entwurf.items() if not k.startswith("bild")}, "anzahl": a.get("anzahl", 1),
                             "format": format_von(entwurf)},
        **({"hat_bild": True} if entwurf.get("bild") else {}),
        **({"serienspalten": list(a["werte"])} if a.get("werte") else {}),
        "bisheriger_chat": (a.get("verlauf") or [])[-8:],
        "wunsch": str(a.get("text", ""))[:MAX_CHAT_ZEICHEN]}, ensure_ascii=False, indent=1)


def chat_ergebnis(d: dict, medium: logik.Medium, serie: bool = False, vorher: dict | None = None) -> dict:
    """KI-Antwort pruefen, bevor sie in die Felder kommt. Rot ohne Rot-Rolle faellt hier sicher weg."""
    qr = str(d.get("qr") or "").strip().strip("\"'`").strip()   # Haiku schreibt fuer "leer" gern zwei Anfuehrungszeichen
    if qr.lower() in ("none", "null", "leer", "aus", "kein", "keiner", "-"):
        qr = ""
    bild = {k: w for k, w in (vorher or {}).items() if k.startswith("bild")}   # das Bild fasst die KI nicht an
    if qr and bild.get("bild"):
        bild = {}   # QR-Code gewuenscht: beides zusammen passt nicht
    e = etikett({**d, "qr": qr, **bild}, vorlage=True)   # Makros bleiben stehen, gefuellt wird beim Drucken
    if not serie and (offen := spalten_in(e)):
        raise ValueError(f"{{{offen[0]}}} kennt die App nicht.")
    if not medium.zweifarbig:
        e |= {"rote_zeilen": [], "rahmen_rot": False}
    if not paar(medium):   # Text rechts gehoert zu einer anderen Rolle: unveraendert stehen lassen
        e["rechts"] = list((vorher or {}).get("rechts") or [])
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
    aus = chat_ergebnis(d, m, serie=bool(a.get("werte")), vorher=a.get("etikett"))
    _bild(a["drucker"], etikett(aus["etikett"], a.get("werte")), m)   # passt nicht aufs Etikett -> Fehler, Felder bleiben unveraendert
    return aus


OPS = {"liste": op_liste, "rolle": op_rolle, "rolle_anlegen": op_rolle_anlegen, "vorlagen": op_vorlagen, "vorschau": op_vorschau, "makros": op_makros, "bild": op_bild,
       "drucken": op_drucken, "chat": op_chat, "vorlage_speichern": op_vorlage_speichern,
       "vorlage_loeschen": op_vorlage_loeschen, "vorlage_zurueck": op_vorlage_zurueck,
       "vorlagen_export": op_vorlagen_export, "vorlagen_import": op_vorlagen_import,
       "tabelle": op_tabelle, "serie_pruefen": op_serie_pruefen}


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
