"""Drucker-MCP-Server: Etiketten und Dokumente ueber CUPS drucken.

Etiketten (Brother QL & Co.): vor jedem Druck wird per IPP gelesen, welche Rolle eingelegt ist,
und das Layout danach gebaut. Endlosrolle -> Laenge ergibt sich aus dem Text; vorgestanzt ->
feste Groesse; passt der Auftrag nicht zur Rolle, wird nicht gedruckt.
Dokumente: PDF direkt, Markdown/HTML ueber Chrome headless nach PDF.

Konfiguration ueber Umgebungsvariablen, nichts ist fest verdrahtet:
  DRUCKER_ETIKETT       CUPS-Queue des Etikettendruckers (Pflicht fuer Etiketten)
  DRUCKER_ETIKETT_URI   ipp://host:631/ipp/print, falls die Queue keine dnssd/ipp-Adresse hat
  DRUCKER_DOKUMENT      CUPS-Queue fuer Dokumente (sonst CUPS-Standarddrucker)
  DRUCKER_AUSGABE       Ordner fuer Vorschauen/PDFs (Standard: ~/.cache/drucker-mcp)
  DRUCKER_SCHRIFT       TTF-Datei fuer Etiketten
  DRUCKER_CHROME        Pfad zu Chrome/Chromium fuer Markdown -> PDF
  DRUCKER_ETIKETT2_URL  zweiter Etikettendrucker als HTTP-Dienst (brother_ql), z. B. https://ql570.leitstand…
  DRUCKER_ETIKETT2_TOKEN  Token fuer dessen POST /print (alternativ DRUCKER_ETIKETT2_KEYCHAIN = Keychain-Dienst)
  DRUCKER_NIIMBOT_PORT  serieller Port eines Niimbot per USB (sonst automatisch ueber USB-VID 0x3513)
  DRUCKER_NIIMBOT_URL   Niimbot als HTTP-Dienst im Netz (beispiele/niimbot-dienst) statt USB am eigenen Rechner
  DRUCKER_NIIMBOT_TOKEN  Token fuer dessen POST /print (alternativ DRUCKER_NIIMBOT_KEYCHAIN = Keychain-Dienst)
  DRUCKER_NIIMBOT_ROLLEN  weitere Niimbot-Rollen als JSON {"Artikelnummer": "50x30"} bzw. "50x30 rot"
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from fastmcp import FastMCP
from PIL import Image

from drucker_mcp import cups, grafik, ipp, logik, niimbot

AUSGABE = Path(os.environ.get("DRUCKER_AUSGABE") or Path.home() / ".cache" / "drucker-mcp")

mcp = FastMCP(
    "drucker",
    instructions=(
        "Druckt über CUPS: Etiketten auf einem Etikettendrucker (z. B. Brother QL) und Dokumente "
        "(PDF, Markdown) auf einem normalen Drucker. "
        "⛔ Drucken verbraucht Material und ist nicht rückgängig zu machen: drucke nur auf ausdrücklichen "
        "Auftrag. Bei Etiketten zuerst etikett_vorschau aufrufen, die PNG-Datei zeigen bzw. beschreiben, "
        "und erst nach Bestätigung etikett_drucken. "
        "Die eingelegte Etikettenrolle wird vor jedem Druck vom Drucker gelesen; passt der Auftrag nicht "
        "zur Rolle, bricht der Server ab. In Zeilen wird {datum} durch das heutige Datum ersetzt. "
        "drucker='haupt' (Standard, CUPS) oder 'zweit' (zweiter Etikettendrucker über HTTP, z. B. QL-570 "
        "mit eigener Rolle; das Layout richtet sich nach der dort gelesenen Rolle) oder 'niimbot' "
        "(Niimbot per USB; die Rolle wird über ihr RFID-Tag erkannt, auf Rot/Schwarz-Rollen gehen "
        "rote_zeilen und rahmen_rot)."
    ),
)


def _etikett_queue() -> str:
    q = os.environ.get("DRUCKER_ETIKETT")
    if not q:
        raise RuntimeError("DRUCKER_ETIKETT ist nicht gesetzt (CUPS-Queue des Etikettendruckers, "
                           "siehe drucker_liste).")
    return q


def _etikett_uri() -> str:
    if os.environ.get("DRUCKER_ETIKETT_URI"):
        return os.environ["DRUCKER_ETIKETT_URI"]
    dev = cups.device_uri(_etikett_queue())
    if dev.startswith(("ipp://", "ipps://")):
        return dev
    dienst = ipp.dnssd_dienstname(dev)
    if dienst:
        return ipp.dnssd_aufloesen(dienst)
    raise RuntimeError(f"Queue-Adresse {dev!r} ist weder ipp noch dnssd; DRUCKER_ETIKETT_URI setzen.")


def _medium() -> logik.Medium:
    attrs = ipp.drucker_attribute(_etikett_uri(), ["media-ready", "printer-state-reasons"])
    bereit = attrs.get("media-ready") or []
    if not bereit:
        gruende = ", ".join(map(str, attrs.get("printer-state-reasons", []))) or "keine Angabe"
        raise RuntimeError(f"Drucker meldet keine eingelegte Rolle (Status: {gruende}).")
    return logik.medium_aus_ipp(str(bereit[0]))


DRUCKER = ("haupt", "zweit", "niimbot")


def _pruefe_drucker(drucker: str) -> str:
    if drucker not in DRUCKER:
        raise ValueError(f"drucker muss 'haupt', 'zweit' oder 'niimbot' sein, nicht {drucker!r}.")
    return drucker


def _niimbot_medium(rolle: niimbot.Rolle) -> logik.Medium:
    breite, laenge, zweifarbig = niimbot.format_der_rolle(rolle)
    farbe = "Rot/Schwarz" if zweifarbig else "Schwarz"
    if niimbot.ist_rund(rolle.barcode):
        # Text im Quadrat, das in den bedruckbaren Kreis passt (Kreis = Ø − 2 × 2 mm)
        seite = logik._px_zu_mm(int(niimbot.kreis_px(breite) / 2 ** 0.5))
        return logik.Medium(seite, seite, f"niimbot:{rolle.barcode}", zweifarbig=zweifarbig,
                            beschreibung=f"Niimbot rund Ø {breite:g} mm, {farbe} (bedruckt Ø "
                                         f"{breite - 2 * niimbot.KREIS_RAND_MM:g} mm; {rolle.text()})")
    if rolle.barcode in niimbot.ZWEISPALTIG:   # quer gesetzt: lange Seite = Textbreite, 1 mm Rand an den langen Kanten
        return logik.Medium(logik._px_zu_mm(logik.mm_zu_px(laenge) - niimbot.RAND_LAENGS_PX), breite - 2,
                            f"niimbot:{rolle.barcode}", zweifarbig=zweifarbig,
                            beschreibung=f"Niimbot 2 × {laenge:g} × {breite:g} mm nebeneinander, {farbe} ({rolle.text()})")
    if rolle.barcode in niimbot.RASTER:
        rand, anzahl = 2 * niimbot.RASTER_RAND_MM, len(niimbot.raster_ecken(rolle.barcode))
        return logik.Medium(breite - rand, laenge - rand, f"niimbot:{rolle.barcode}", zweifarbig=zweifarbig,
                            beschreibung=f"Niimbot {anzahl} × {breite:g} × {laenge:g} mm je Block, {farbe} ({rolle.text()})")
    if rolle.barcode in niimbot.GESTAPELT:
        return logik.Medium(logik._px_zu_mm(niimbot.nutz_px(breite)), laenge - 2 * niimbot.GESTAPELT_RAND_MM,
                            f"niimbot:{rolle.barcode}", zweifarbig=zweifarbig,
                            beschreibung=f"Niimbot 2 × {breite:g} × {laenge:g} mm übereinander, {farbe} ({rolle.text()})")
    if not niimbot.MIN_BREITE_MM <= breite <= 50:
        raise ValueError(f"Niimbot-Rolle {breite:g} mm breit: möglich sind {niimbot.MIN_BREITE_MM} bis 50 mm.")
    nutz_laenge = logik._px_zu_mm(logik.mm_zu_px(laenge) - niimbot.RAND_LAENGS_PX)
    return logik.Medium(logik._px_zu_mm(niimbot.nutz_px(breite)), nutz_laenge, f"niimbot:{rolle.barcode}",
                        zweifarbig=zweifarbig,
                        beschreibung=f"Niimbot {breite:g} × {laenge:g} mm, {farbe} ({rolle.text()})")


def _zweit_url() -> str:
    u = os.environ.get("DRUCKER_ETIKETT2_URL", "").rstrip("/")
    if not u:
        raise RuntimeError("DRUCKER_ETIKETT2_URL ist nicht gesetzt (HTTP-Dienst des zweiten Etikettendruckers).")
    return u


def _token(praefix: str, wofuer: str) -> str:
    if os.environ.get(praefix + "_TOKEN"):
        return os.environ[praefix + "_TOKEN"]
    dienst = os.environ.get(praefix + "_KEYCHAIN")
    if dienst:
        r = subprocess.run(["security", "find-generic-password", "-s", dienst, "-w"],
                           capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    raise RuntimeError(f"Kein Token für {wofuer} ({praefix}_TOKEN oder _KEYCHAIN).")


def _zweit_token() -> str:
    return _token("DRUCKER_ETIKETT2", "den zweiten Etikettendrucker")


def _niimbot_url() -> str:
    return os.environ.get("DRUCKER_NIIMBOT_URL", "").rstrip("/")


def _niimbot_rolle() -> niimbot.Rolle:
    """Rolle lesen: über den HTTP-Dienst, wenn DRUCKER_NIIMBOT_URL gesetzt ist, sonst per USB."""
    if _niimbot_url():
        d = _http_json(urllib.request.Request(_niimbot_url() + "/status"), "Niimbot-Dienst")
        return niimbot.Rolle(str(d["barcode"]), str(d["serie"]), int(d["gesamt"]), int(d["verbraucht"]), int(d["art"]))
    with niimbot.Verbindung() as v:
        return v.rolle()


def _http_json(req: urllib.request.Request, wer: str = "Zweiter Etikettendrucker") -> dict:
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            fehler = json.loads(e.read().decode()).get("fehler", "")
        except Exception:
            fehler = ""
        raise RuntimeError(f"{wer}: HTTP {e.code} {fehler}".strip()) from None


def _zweit_status() -> dict:
    return _http_json(urllib.request.Request(_zweit_url() + "/status"))


def _http_post(url: str, daten: bytes, token: str, wer: str = "Zweiter Etikettendrucker") -> dict:
    return _http_json(urllib.request.Request(url, data=daten, method="POST",
                                             headers={"X-Token": token, "Content-Type": "image/png"}), wer)


def _medium_fuer(drucker: str) -> logik.Medium:
    if _pruefe_drucker(drucker) == "zweit":
        return logik.medium_aus_brother_ql(str(_zweit_status().get("medium", "")))
    if drucker == "niimbot":
        return _niimbot_medium(_niimbot_rolle())
    return _medium()


_zaehler = 0


def _vorschau(zeilen, laenge_mm, qr, rahmen, groesse, quer=False,
              drucker: str = "haupt", rote_zeilen: list[int] | None = None,
              rahmen_rot: bool = False,
              medium: logik.Medium | None = None,
              stufen: list[str] | None = None, links: bool = False, bild: Image.Image | None = None,
              bild_platz: str = "auto", bild_groesse: str = "mittel",
              zeilen_rechts: list[str] | None = None) -> tuple[logik.Medium, logik.Layout, Path]:
    """medium: bereits gelesene Rolle (Live-Vorschau der App). Ohne Angabe wird sie vom Drucker gelesen.
    stufen: Schriftstufe je Zeile (klein/mittel/gross); ersetzt dann groesse. links: nur mit stufen, linksbuendiger Block."""
    medium = medium or _medium_fuer(drucker)
    zweispaltig = drucker == "niimbot" and medium.roh.removeprefix("niimbot:") in niimbot.ZWEISPALTIG
    gestapelt = drucker == "niimbot" and medium.roh.removeprefix("niimbot:") in niimbot.GESTAPELT
    raster = drucker == "niimbot" and medium.roh.removeprefix("niimbot:") in niimbot.RASTER
    if zeilen_rechts and not (zweispaltig or gestapelt or raster):
        raise ValueError("zeilen_rechts gibt es nur auf Rollen mit mehreren Etiketten je Vorschub.")
    rechts, felder = None, []
    if zeilen_rechts and raster:   # eine Zeile je weiterem Etikett
        ecken = niimbot.raster_ecken(medium.roh.removeprefix("niimbot:"))
        if len(zeilen_rechts) >= len(ecken):
            raise ValueError(f"Zu viele Texte: Ein Block hat {len(ecken)} Etiketten.")
        for text, ecke in zip(zeilen_rechts, ecken[1:]):
            *_, pfad = _vorschau([text], laenge_mm, qr, rahmen, groesse, quer, drucker, medium=medium,
                                 bild=bild, bild_platz=bild_platz, bild_groesse=bild_groesse)
            with Image.open(logik.druckdatei(pfad)) as b:
                felder.append((niimbot.versetzt(b, niimbot.RASTER_HOCH_PX).crop(ecke), ecke[:2]))
    elif zeilen_rechts:
        *_, pfad = _vorschau(zeilen_rechts, laenge_mm, qr, rahmen, groesse, quer, drucker,
                             medium=medium, bild=bild, bild_platz=bild_platz, bild_groesse=bild_groesse)
        with Image.open(logik.druckdatei(pfad)) as b:
            ecke = (niimbot.KOPF_PX // 2, 0) if zweispaltig else (0, b.height // 2)
            rechts = b.crop((*ecke, *b.size))
    bildwerte = {"bild": bild, "bild_platz": bild_platz, "bild_groesse": bild_groesse}
    if not stufen and not qr and grafik.einzelsymbol(zeilen) and not (medium.endlos and laenge_mm is None):
        zeilen, stufen = [zeilen[0].strip()], ["klein" if groesse == "klein" else "gross"]   # einzelnes Symbol fuellt das Etikett
    if bild and not stufen:   # Bilder kann nur der Satz mit Stufen
        zeilen = [z for z in zeilen if z.strip()]
        stufen = ["mittel"] * len(zeilen)
        if medium.endlos and laenge_mm is None:
            raise ValueError("Mit Bild braucht die Endlosrolle laenge_mm (z. B. 25 mit quer=true).")
    if drucker == "niimbot":
        quer, laenge_mm = True, medium.laenge_mm   # Text über die Rollenbreite, wie die Etiketten aufgeklebt werden
    elif drucker == "zweit" and not medium.endlos:
        laenge_mm = medium.laenge_mm
        # Querformat-Etiketten (62 x 29, 52 x 29 …): Text laeuft ueber die Rollenbreite (Bild 696 x 271).
        # Hochformat (29 x 90, 38 x 90 …): Text laeuft laengs wie auf der Rolle.
        quer = medium.breite_mm >= medium.laenge_mm
    # Millisekunden + Prozess-Zaehler: mehrere Vorschauen in derselben Sekunde ueberschrieben sich (29.10.)
    global _zaehler
    _zaehler += 1
    ziel = AUSGABE / f"etikett-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}-{_zaehler}.png"
    barcode = medium.roh.removeprefix("niimbot:") if drucker == "niimbot" else ""
    if barcode and niimbot.ist_rund(barcode):
        # Runde Rolle: Rahmen = Kreis, gezeichnet in druckbild; das Layout selbst bleibt rahmenlos.
        logik.pruefe_rot(zeilen, medium, rote_zeilen, rahmen_rot)
        breite = niimbot.format_der_rolle(niimbot.Rolle(barcode, "", 0, 0, 1))[0]
        if stufen or bild:
            lay = logik.rendern_stufen(zeilen, stufen, medium, ziel, laenge_mm, quer, qr or None,
                                       schrift=os.environ.get("DRUCKER_SCHRIFT"), rote_zeilen=rote_zeilen,
                                       rahmen=rahmen, rahmen_rot=rahmen_rot, kreis=niimbot.kreis_px(breite), links=links, **bildwerte)
        else:
            lay = logik.rendern(zeilen, medium, ziel, laenge_mm=laenge_mm, qr_text=qr or None, groesse=groesse,
                                quer=quer, schrift=os.environ.get("DRUCKER_SCHRIFT"), rote_zeilen=rote_zeilen)
        farbe = logik.ROT if rahmen_rot else ((0, 0, 0) if rahmen else None)
        with Image.open(ziel) as etikett:
            bild = niimbot.druckbild(etikett, breite, niimbot.kreis_px(breite), farbe)
        bild.save(ziel)
        bild.save(logik.druckdatei(ziel))
        return medium, lay, ziel
    if stufen or bild:
        lay = logik.rendern_stufen(zeilen, stufen, medium, ziel, laenge_mm or medium.laenge_mm, quer, qr or None, rahmen,
                                   os.environ.get("DRUCKER_SCHRIFT"), rote_zeilen, rahmen_rot, links=links, **bildwerte)
    else:
        lay = logik.rendern(zeilen, medium, ziel, laenge_mm=laenge_mm, qr_text=qr or None, groesse=groesse, quer=quer,
                            rahmen=rahmen, schrift=os.environ.get("DRUCKER_SCHRIFT"),
                            rote_zeilen=rote_zeilen, rahmen_rot=rahmen_rot)
    if zweispaltig:
        breite, laenge, _ = niimbot.format_der_rolle(niimbot.Rolle(barcode, "", 0, 0, 1))
        with Image.open(ziel) as etikett:
            bild = niimbot.druckbild_zweispaltig(etikett, etikett, breite, laenge, niimbot.ZWEISPALTIG[barcode])
        if rechts:
            bild.paste(rechts, (niimbot.KOPF_PX // 2, 0))
        bild.save(logik.druckdatei(ziel))
        # Vorschau lesbar gedreht: oben das linke, unten das rechte Etikett
        rand = (niimbot.KOPF_PX - logik.mm_zu_px(2 * breite + niimbot.ZWEISPALTIG[barcode])) // 2
        zeigen = bild.crop((rand, 0, bild.width - rand, bild.height))
        zeigen.paste((205, 205, 205), (logik.mm_zu_px(breite), 0, zeigen.width - logik.mm_zu_px(breite), zeigen.height))   # Luecke grau
        zeigen.transpose(Image.Transpose.ROTATE_270).save(ziel)
        return medium, lay, ziel
    if raster:
        ecken = niimbot.raster_ecken(barcode)
        with Image.open(ziel) as etikett:
            bild = niimbot.druckbild_raster(etikett, barcode)
        for feld, ecke in felder:
            bild.paste(feld, ecke)
        niimbot.versetzt(bild, -niimbot.RASTER_HOCH_PX).save(logik.druckdatei(ziel))   # die Vorschau zeigt den Sollstand
        zeigen = bild.copy()   # Trennlinien, nur Vorschau
        for x0, y0, x1, y1 in ecken:
            if x0 > ecken[0][0]:
                zeigen.paste((205, 205, 205), (x0 - 1, 0, x0 + 2, zeigen.height))
            if y0:
                zeigen.paste((205, 205, 205), (0, y0 - 1, zeigen.width, y0 + 2))
        zeigen.crop((ecken[0][0], 0, ecken[-1][2], zeigen.height)).save(ziel)
        return medium, lay, ziel
    if gestapelt:
        breite, laenge, _ = niimbot.format_der_rolle(niimbot.Rolle(barcode, "", 0, 0, 1))
        with Image.open(ziel) as etikett:
            bild = niimbot.druckbild_gestapelt(etikett, etikett, laenge, niimbot.GESTAPELT[barcode])
        if rechts:
            bild.paste(rechts, (0, bild.height // 2))
        bild.save(logik.druckdatei(ziel))
        rand = (niimbot.KOPF_PX - logik.mm_zu_px(breite)) // 2
        zeigen = bild.crop((rand, 0, bild.width - rand, bild.height))
        luecke = max(4, logik.mm_zu_px(niimbot.GESTAPELT[barcode]))
        zeigen.paste((205, 205, 205), (0, (bild.height - luecke) // 2, zeigen.width, (bild.height + luecke) // 2))   # Trennlinie, nur Vorschau
        zeigen.save(ziel)
        return medium, lay, ziel
    if drucker == "niimbot":   # Vorschau zeigt das ganze Etikett inkl. Rand (1 mm oben, 2 mm unten) = genau das Druckbild
        voll = logik._px_zu_mm(logik.mm_zu_px(medium.laenge_mm) + niimbot.RAND_LAENGS_PX)
        with Image.open(ziel) as etikett:
            rand = max(0, (niimbot.KOPF_PX - round(etikett.width + 2 * logik.DPI / 25.4)) // 2) if etikett.width < niimbot.KOPF_PX else 0
            bild = niimbot.druckbild(etikett, voll)
        bild.crop((rand, 0, bild.width - rand, bild.height)).save(ziel)   # schmale Rolle: nur das Etikett zeigen
        bild.save(logik.druckdatei(ziel))
    return medium, lay, ziel


def _bild_datei(pfad: str) -> Image.Image | None:
    if not pfad.strip():
        return None
    p = Path(pfad).expanduser()
    if not p.is_file():
        raise ValueError(f"Bilddatei nicht gefunden: {pfad}")
    if p.stat().st_size > grafik.MAX_BILD_BYTES:
        raise ValueError("Das Bild ist größer als 25 MB.")
    return grafik.lade(p.read_bytes())


def _beschreibung(medium: logik.Medium, lay: logik.Layout, ziel: Path) -> str:
    return (f"Rolle: {medium.text()}\nEtikett: {medium.breite_mm:g} × {lay.laenge_mm:g} mm{', Text quer' if lay.quer else ''}, "
            f"Schrift {lay.schriftgroesse} px\nVorschau: file://{ziel}")


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def drucker_liste() -> str:
    """Alle CUPS-Drucker mit Status; beim Etikettendrucker zusätzlich die eingelegte Rolle."""
    zeilen = ["| Drucker | Status | Rolle |", "|---|---|---|"]
    etikett = os.environ.get("DRUCKER_ETIKETT")
    for d in cups.drucker():
        rolle = ""
        if d["name"] == etikett:
            try:
                rolle = _medium().text()
            except Exception as e:  # Drucker aus: Liste trotzdem zeigen
                rolle = f"nicht lesbar: {e}"
        name = d["name"] + (" (Standard)" if d["standard"] else "")
        zeilen.append(f"| {name} | {d['status']} | {rolle} |")
    if _niimbot_url() or niimbot.port_finden():
        weg = "HTTP" if _niimbot_url() else "USB"
        try:
            zeilen.append(f"| Niimbot per {weg} (drucker='niimbot') | bereit | {_medium_fuer('niimbot').text()} |")
        except Exception as e:
            zeilen.append(f"| Niimbot per {weg} (drucker='niimbot') | Rolle nicht lesbar | {e} |")
    if os.environ.get("DRUCKER_ETIKETT2_URL"):
        try:
            st = _zweit_status()
            zeilen.append(f"| {st.get('modell', 'zweit')} (drucker='zweit', HTTP) | bereit | "
                          f"{logik.medium_aus_brother_ql(str(st.get('medium'))).text()} |")
        except Exception as e:
            zeilen.append(f"| zweiter Etikettendrucker (HTTP) | nicht erreichbar | {e} |")
    return "\n".join(zeilen)


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def etikett_rolle(drucker: str = "haupt") -> str:
    """Liest vom Etikettendrucker, welche Rolle gerade eingelegt ist (Breite, endlos oder vorgestanzt).

    drucker: 'haupt' (CUPS), 'zweit' (HTTP-Dienst, z. B. QL-570) oder 'niimbot' (USB, Rolle per RFID).
    Beim zweiten sind die Maße der druckbare Bereich (62 × 29 mm Etikett → 58,9 × 22,9 mm bedruckbar)."""
    m = _medium_fuer(drucker)
    return f"{m.text()} (Drucker meldet: {m.roh})"


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def etikett_vorschau(zeilen: list[str], groesse: str = "mittel", laenge_mm: float | None = None,
                     quer: bool = False, qr: str = "",
                     rahmen: bool = False, drucker: str = "haupt",
                     rote_zeilen: list[int] | None = None, rahmen_rot: bool = False,
                     bild: str = "", bild_platz: str = "auto", bild_groesse: str = "mittel",
                     zeilen_rechts: list[str] | None = None) -> str:
    """Rendert ein Etikett passend zur eingelegten Rolle als PNG, OHNE zu drucken.

    zeilen: 1–6 Textzeilen. {datum} = heute. Emojis und Symbole (😊 ❤ 🌶 ⚠ ★) gehen direkt im Text und werden
      einfarbig gedruckt; mit bild darf die Liste leer sein.
    bild: Pfad zu einer Grafik oder einem Foto (PNG, JPG, auf dem Mac auch HEIC), wird schwarz-weiß umgesetzt.
      bild_platz: 'links', 'oben' oder 'auto' (rund = oben, sonst links); bild_groesse: 'klein', 'mittel', 'gross'.
      Nicht zusammen mit qr; auf Endlosrollen laenge_mm angeben.
    groesse: Schrift-Obergrenze 'klein' (~4 mm), 'mittel' (~7 mm, Standard) oder 'gross' (füllt die
      Rollenbreite). Auf Endlosrollen bestimmt sie damit auch die Länge des Etiketts.
    laenge_mm: feste Länge, nur bei Endlosrolle; die Schrift wird dann so groß wie hineinpasst.
    quer: Text quer zur Rolle, für kurze Etiketten, die quer aufgeklebt werden. laenge_mm ist dann
      die Etikett-Höhe (z. B. 25 → 25 × 38 mm auf der 38-mm-Rolle), kein Abschneiden nötig.
    qr: optionaler Inhalt für einen QR-Code links (z. B. eine URL).
    drucker: 'haupt' (Standard), 'zweit' (zweiter Drucker über HTTP; Querformat-Etiketten quer, Hochformat längs)
      oder 'niimbot' (USB; Text immer quer über die Rollenbreite, 1 mm Rand oben, 2 mm unten).
    rote_zeilen: Zeilennummern ab 1, die rot gedruckt werden; rahmen_rot: Rahmen in Rot.
      Beides nur auf einer Rot/Schwarz-Rolle im Niimbot, sonst Abbruch.
    zeilen_rechts: nur bei Niimbot-Rollen mit zwei Etiketten je Vorschub: Text des rechten bzw. unteren Etiketts.
        Auf Rollen mit Block (z. B. 2 × 3) eine Zeile je weiterem Etikett, links nach rechts, dann nach unten; fehlende
        bekommen den Text aus zeilen.
      Ohne Angabe bekommen beide denselben Text. kopien zählt dort Paare.
    """
    return _beschreibung(*_vorschau(zeilen, laenge_mm, qr, rahmen, groesse, quer, drucker, rote_zeilen, rahmen_rot,
                                    bild=_bild_datei(bild), bild_platz=bild_platz, bild_groesse=bild_groesse,
                    zeilen_rechts=zeilen_rechts))


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False})
def etikett_drucken(zeilen: list[str], kopien: int = 1, groesse: str = "mittel",
                    laenge_mm: float | None = None, quer: bool = False, qr: str = "",
                    rahmen: bool = False, drucker: str = "haupt",
                    rote_zeilen: list[int] | None = None, rahmen_rot: bool = False,
                    bild: str = "", bild_platz: str = "auto", bild_groesse: str = "mittel",
                    zeilen_rechts: list[str] | None = None) -> str:
    """Druckt ein Etikett auf dem Etikettendrucker – nur auf ausdrücklichen Auftrag, vorher etikett_vorschau.

    Gleiche Parameter wie etikett_vorschau, dazu kopien (1–20). Die Rolle wird vor dem Druck gelesen.
    """
    if not 1 <= kopien <= 20:
        raise ValueError("kopien muss zwischen 1 und 20 liegen.")
    return _drucken(zeilen, kopien, groesse, laenge_mm, quer, qr, rahmen, drucker, rote_zeilen, rahmen_rot,
                    bild=_bild_datei(bild), bild_platz=bild_platz, bild_groesse=bild_groesse,
                    zeilen_rechts=zeilen_rechts)


def _drucken(zeilen, kopien, groesse, laenge_mm, quer, qr, rahmen, drucker, rote_zeilen, rahmen_rot,
             medium: logik.Medium | None = None, stufen: list[str] | None = None,
             links: bool = False, bild: Image.Image | None = None, bild_platz: str = "auto",
             bild_groesse: str = "mittel", zeilen_rechts: list[str] | None = None) -> str:
    """medium: gerade eben gelesene Rolle; ohne Angabe wird sie hier gelesen."""
    medium, lay, ziel = _vorschau(zeilen, laenge_mm, qr, rahmen, groesse, quer, drucker, rote_zeilen, rahmen_rot,
                                  medium=medium, stufen=stufen, links=links, bild=bild, bild_platz=bild_platz,
                                  bild_groesse=bild_groesse, zeilen_rechts=zeilen_rechts)
    if drucker == "niimbot" and _niimbot_url():
        # Der Dienst liest die Rolle vor dem Druck selbst noch einmal und lehnt bei anderer Artikelnummer ab (409).
        barcode = medium.roh.removeprefix("niimbot:")
        url = f"{_niimbot_url()}/print?" + urllib.parse.urlencode(
            {"barcode": barcode, "zweifarbig": int(medium.zweifarbig), "kopien": kopien})
        antwort = _http_post(url, logik.druckdatei(ziel).read_bytes(),
                             _token("DRUCKER_NIIMBOT", "den Niimbot-Dienst"), "Niimbot-Dienst")
        return f"Gedruckt auf dem Niimbot (Netz): {antwort.get('gedruckt', '?')}×\n" + _beschreibung(medium, lay, ziel)
    if drucker == "niimbot":
        with niimbot.Verbindung() as v:
            rolle = v.rolle()   # vor dem Druck erneut lesen: Rolle seit der Vorschau gewechselt?
            if f"niimbot:{rolle.barcode}" != medium.roh:
                raise RuntimeError(f"Rolle gewechselt ({rolle.text()}), Etikett war für {medium.text()} gebaut.")
            with Image.open(logik.druckdatei(ziel)) as bild:
                v.drucken(bild, rolle, zweifarbig=medium.zweifarbig, kopien=kopien)
        return f"Gedruckt auf dem Niimbot: {kopien}×\n" + _beschreibung(medium, lay, ziel)
    if drucker == "zweit":
        # Der Dienst liest die Rolle vor dem Druck selbst noch einmal und lehnt bei Abweichung ab (409).
        url = f"{_zweit_url()}/print?{urllib.parse.urlencode({'label': medium.roh, 'kopien': kopien})}"
        antwort = _http_post(url, logik.druckdatei(ziel).read_bytes(), _zweit_token())
        return (f"Gedruckt auf dem zweiten Etikettendrucker: {antwort.get('gedruckt', '?')}× "
                f"(Rolle {antwort.get('medium', '?')})\n" + _beschreibung(medium, lay, ziel))
    # Je Kopie ein eigener Auftrag: "-n N" mit CutMedia=EndOfJob schneidet nur einmal am Ende,
    # dann kommen N Etiketten am Stueck (18.11.2026, 3 x Aquasure-Etikett).
    opt = logik.cups_optionen_etikett(medium, lay)
    queue, datei = _etikett_queue(), str(logik.druckdatei(ziel))
    auftraege = [cups.drucken(queue, datei, opt, titel="Etikett: " + (zeilen[0] if zeilen else "Bild")[:40]) for _ in range(kopien)]
    return f"Gedruckt: {kopien}× einzeln geschnitten, Aufträge {', '.join(auftraege)}\n" + _beschreibung(medium, lay, ziel)


def _chrome() -> str:
    for p in [os.environ.get("DRUCKER_CHROME"),
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              "/Applications/Chromium.app/Contents/MacOS/Chromium",
              shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("chromium-browser")]:
        if p and Path(p).exists():
            return p
    raise RuntimeError("Kein Chrome/Chromium gefunden – DRUCKER_CHROME setzen.")


_CSS = """@page { size: A4; margin: 18mm 16mm; }
body { font-family: -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; font-size: 11pt; line-height: 1.45; }
h1 { font-size: 18pt; } h2 { font-size: 14pt; margin-top: 1.2em; } table { border-collapse: collapse; }
td, th { border: 1px solid #999; padding: 3px 6px; } code, pre { font-size: 9.5pt; } img { max-width: 100%; }"""


def markdown_zu_pdf(quelle: Path, ziel: Path) -> Path:
    import markdown

    html = markdown.markdown(quelle.read_text(encoding="utf-8"), extensions=["tables", "fenced_code"])
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, dir=quelle.parent,
                                     encoding="utf-8") as f:
        f.write(f"<!doctype html><meta charset='utf-8'><style>{_CSS}</style><body>{html}</body>")
        html_pfad = Path(f.name)
    try:
        return html_zu_pdf(html_pfad, ziel)
    finally:
        html_pfad.unlink(missing_ok=True)


def html_zu_pdf(quelle: Path, ziel: Path) -> Path:
    ziel.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([_chrome(), "--headless", "--disable-gpu", "--no-pdf-header-footer",
                    f"--print-to-pdf={ziel}", quelle.resolve().as_uri()],
                   capture_output=True, timeout=60, check=True)
    if not ziel.exists() or ziel.stat().st_size == 0:
        raise RuntimeError("Chrome hat kein PDF erzeugt.")
    return ziel


def _pdf_seiten(pdf: Path) -> int:
    """Seitenzahl eines PDFs (für die Umfangsgrenze)."""
    from pypdf import PdfReader
    return len(PdfReader(str(pdf)).pages)


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False})
def datei_drucken(pfad: str, farbe: bool = False, duplex: bool = False, seiten: str = "",
                  kopien: int = 1, drucker: str = "", bestaetigt: bool = False) -> str:
    """Druckt PDF, Markdown (.md) oder HTML – nur auf ausdrücklichen Auftrag.

    Markdown/HTML wird vorher per Chrome headless zu einem A4-PDF. farbe=False druckt schwarz-weiß.
    seiten z. B. '1-3,5'. drucker leer = DRUCKER_DOKUMENT bzw. CUPS-Standard.
    Mehr als 20 Druckseiten (Seiten × Kopien) nur mit bestaetigt=True – vorher den Nutzer fragen.
    """
    quelle = Path(pfad).expanduser()
    if not quelle.is_file():
        raise ValueError(f"Datei nicht gefunden: {quelle}")
    opt = logik.cups_optionen_dokument(farbe, duplex, seiten or None, kopien)
    endung = quelle.suffix.lower()
    if endung == ".pdf":
        druck = quelle
    elif endung in (".md", ".markdown"):
        druck = markdown_zu_pdf(quelle, AUSGABE / (quelle.stem + ".pdf"))
    elif endung in (".html", ".htm"):
        druck = html_zu_pdf(quelle, AUSGABE / (quelle.stem + ".pdf"))
    else:
        raise ValueError(f"Nicht unterstützt: {endung} (PDF, Markdown oder HTML).")
    umfang = logik.pruefe_umfang(_pdf_seiten(druck), seiten or None, kopien, bestaetigt)
    queue = drucker or os.environ.get("DRUCKER_DOKUMENT") or None
    auftrag = cups.drucken(queue, str(druck), opt, titel=quelle.name)
    return (f"Gedruckt: Auftrag {auftrag} auf {queue or 'Standarddrucker'} "
            f"({'Farbe' if farbe else 'SW'}, {'duplex' if duplex else 'einseitig'}, {kopien}×, {umfang} Seiten)\n"
            f"Datei: file://{druck}")


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def druckauftraege() -> str:
    """Offene Druckaufträge aller Drucker (hängende Aufträge z. B. bei ausgeschaltetem Drucker)."""
    a = cups.auftraege()
    return "\n".join(a) if a else "Keine offenen Aufträge."


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False})
def druckauftrag_abbrechen(auftrag: str) -> str:
    """Bricht einen offenen Druckauftrag ab (ID aus druckauftraege, z. B. 'Brother_QL_820NWB-109')."""
    cups.abbrechen(auftrag)
    return f"Abgebrochen: {auftrag}"


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
