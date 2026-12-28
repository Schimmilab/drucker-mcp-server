"""Niimbot-Etikettendrucker (B2 Pro, B1 …) direkt über USB-Seriell, ohne App und ohne Konto.

Protokoll (aus niimprint und niimbluelib, am B2 Pro per USB geprüft 21.12.2026):
  Paket   55 55 | cmd | len | daten | xor(cmd, len, daten) | AA AA
  Antwort meist auf cmd + 1, bei Dichte (0x21) und Labeltyp (0x23) auf cmd + 0x10.

Die Rolle meldet sich über ihr RFID-Tag mit Artikelnummer (Barcode), Seriennummer, Zähler und
Etikettenart (1 = Lücke, 2 = Schwarzmarke …). Die Etikettengröße steht NICHT im Tag; sie kommt
aus ROLLEN (bekannte Artikelnummern) bzw. DRUCKER_NIIMBOT_ROLLEN.

Getrennt in reine Funktionen (testbar ohne Gerät) und die Klasse Verbindung (Gerätezugriff).
"""
from __future__ import annotations

import glob
import json
import os
import struct
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

USB_VID = 0x3513      # Niimbot
DPI = 300             # B2 Pro
KOPF_PX = 560         # Druckbreite quer zur Rolle bei 50 mm Rollenbreite (am B2 Pro geprüft)
RAND_OBEN_PX = 12    # 1 mm: oben sitzt der Rahmen am Gerät sauber (21.12.2026)
RAND_UNTEN_PX = 24   # 2 mm: unten druckt der B2 Pro die letzten ~1,4 mm nicht (gemessen 21.12.2026)
RAND_LAENGS_PX = RAND_OBEN_PX + RAND_UNTEN_PX   # zusammen, für die Nutzlänge

ETIKETTENART = {1: "Lücke", 2: "Schwarzmarke", 3: "endlos", 4: "perforiert", 5: "transparent"}

# Artikelnummer (Barcode im RFID-Tag) -> (Breite mm, Länge mm, zweifarbig).
# Am B2 Pro gelesen und gedruckt am 21.12.2026. Weitere über DRUCKER_NIIMBOT_ROLLEN,
# z. B. {"12345678": "50x30"} oder {"12345678": "50x30 rot"}.
ROLLEN: dict[str, tuple[float, float, bool]] = {
    "10262260": (50, 30, False),   # weiß, Etiketten mit Lücke, runde Ecken
    "121725091": (50, 30, True),   # Rot/Schwarz auf Weiß, Schwarzmarke, perforiert
    "6978642801061": (34, 34, True),   # rund Ø 34 mm, Rot/Schwarz, Lücke — am Gerät 21.12.2026: Rot ok, Kreis mittig
    "052325254": (13, 35, False),   # nachleuchtend, 2 × 35 × 13 mm nebeneinander, Träger 31,2 mm (28.12.2026 gemessen)
    "052325253": (15, 8, False),   # weiß, 6 × 15 × 8 mm je Block (2 × 3), Block 30 × 24 mm (28.12.2026)
    "052325255": (30, 15, False),   # transparent, 2 × 30 × 15 mm übereinander ohne Lücke, ein Vorschub je Paar (28.12.2026)
}
# Runde Rollen: bedruckt wird ein Kreis mit KREIS_RAND_MM Abstand zum Etikettrand, Text im Quadrat darin.
# Weitere über DRUCKER_NIIMBOT_ROLLEN mit " rund", z. B. {"12345678": "40x40 rot rund"}.
RUND: set[str] = {"6978642801061"}
# Zwei Etiketten nebeneinander: Artikelnummer -> Lücke zwischen den Spalten in mm. Breite und Länge in ROLLEN gelten
# je Etikett; der Text läuft entlang der langen Seite, also um 90 Grad gedreht.
ZWEISPALTIG: dict[str, float] = {"052325254": 2.0}
# Zwei Etiketten übereinander, die der Drucker als eines vorschiebt: Artikelnummer -> Lücke dazwischen in mm.
GESTAPELT: dict[str, float] = {"052325255": 0.0}
# Raster ohne Lücken, das der Drucker als Block vorschiebt: Artikelnummer -> (nebeneinander, übereinander).
RASTER: dict[str, tuple[int, int]] = {"052325253": (2, 3)}
RASTER_HOCH_PX = 3      # der B2 Pro setzt den Block etwas zu tief; 0 war unten zu knapp, 6 oben (28.12.2026)
RASTER_RAND_MM = 0.5   # ringsum je Etikett; der Satz hält zusätzlich 1,5 mm Abstand
GESTAPELT_RAND_MM = 2.0   # oben und unten je Etikett; die letzten ~1,4 mm druckt der B2 Pro nicht
KREIS_RAND_MM = 2.0
MIN_BREITE_MM = 20


# ── Pakete ────────────────────────────────────────────────────────────────────

def paket(cmd: int, daten: bytes = b"") -> bytes:
    if len(daten) > 255:
        raise ValueError("Niimbot-Paket zu lang")
    x = cmd ^ len(daten)
    for b in daten:
        x ^= b
    return b"\x55\x55" + bytes([cmd, len(daten)]) + daten + bytes([x]) + b"\xaa\xaa"


def pakete_lesen(puffer: bytearray) -> list[tuple[int, bytes]]:
    """Nimmt vollständige Pakete aus dem Puffer (verändert ihn) und prüft die Prüfsumme."""
    aus = []
    while True:
        start = puffer.find(b"\x55\x55")
        if start < 0:
            puffer.clear()
            return aus
        del puffer[:start]
        if len(puffer) < 4 or len(puffer) < puffer[3] + 7:
            return aus
        n = puffer[3]
        cmd, daten, pruef, ende = puffer[2], bytes(puffer[4:4 + n]), puffer[4 + n], puffer[5 + n:7 + n]
        x = cmd ^ n
        for b in daten:
            x ^= b
        if x == pruef and ende == b"\xaa\xaa":
            aus.append((cmd, daten))
            del puffer[:n + 7]
        else:
            del puffer[:2]   # kaputtes Paket: hinter dem Kopf weitersuchen


# ── Rolle ─────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Rolle:
    barcode: str
    serie: str
    gesamt: int
    verbraucht: int   # zählt Druckaufträge, nicht Etiketten (21.12.2026)
    art: int          # Etikettenart, geht 1:1 in den Labeltyp-Befehl

    def text(self) -> str:
        return (f"Artikel {self.barcode}, {ETIKETTENART.get(self.art, f'Art {self.art}')}, "
                f"Zähler {self.verbraucht}/{self.gesamt}")


def rolle_aus_rfid(daten: bytes) -> Rolle:
    """RFID-Antwort (cmd 0x1B) -> Rolle. Aufbau: 8 Byte UID, Barcode (Länge + Text),
    Serie (Länge + Text), gesamt (2), verbraucht (2), Etikettenart (1), Rest."""
    if not daten or daten[0] == 0:
        raise ValueError("Keine Rolle erkannt (RFID leer). Rolle einlegen und Deckel schließen.")
    try:
        i = 8
        bl = daten[i]
        barcode = daten[i + 1:i + 1 + bl].decode("ascii")
        i += 1 + bl
        sl = daten[i]
        serie = daten[i + 1:i + 1 + sl].decode("ascii")
        i += 1 + sl
        gesamt, verbraucht, art = struct.unpack(">HHB", daten[i:i + 5])
    except (IndexError, struct.error, UnicodeDecodeError) as e:
        raise ValueError(f"RFID der Rolle nicht lesbar: {daten.hex(' ')}") from e
    if not barcode.isdigit() or art == 0:
        raise ValueError(f"RFID der Rolle unplausibel: {daten.hex(' ')}")
    return Rolle(barcode, serie, gesamt, verbraucht, art)


class UnbekannteRolle(ValueError):
    def __init__(self, barcode: str):
        self.barcode = barcode
        super().__init__(f"Rolle {barcode} ist unbekannt: Größe steht nicht im RFID-Tag. In der Etiketten-App anlegen oder in "
                         f"DRUCKER_NIIMBOT_ROLLEN eintragen, z. B. {{\"{barcode}\": \"50x30\"}} "
                         "(mit \" rot\" für Rot/Schwarz-Rollen, \" rund\" für runde).")


def rollen_datei() -> Path:
    """Selbst angelegte Rollen. App und MCP-Server lesen dieselbe Datei."""
    return Path(os.environ.get("DRUCKER_NIIMBOT_ROLLEN_DATEI") or Path.home() / ".config/drucker-mcp/niimbot-rollen.json")


def rollen_aus_datei() -> dict[str, str]:
    p = rollen_datei()
    if not p.is_file():
        return {}
    try:
        return {str(k): str(v) for k, v in json.loads(p.read_text(encoding="utf-8")).items()}
    except (ValueError, AttributeError) as e:
        raise ValueError(f"Die Datei mit den eigenen Rollen ist beschädigt: {p}") from e


def rolle_anlegen(barcode: str, breite: float, laenge: float, rot: bool, rund: bool) -> str:
    """Neue Rolle dauerhaft merken (oder eine selbst angelegte ändern). Eingebaute Rollen bleiben, wie sie sind."""
    if not str(barcode).isdigit():
        raise ValueError("Die Artikelnummer der Rolle fehlt.")
    if barcode in ROLLEN:
        raise ValueError("Diese Rolle ist schon eingebaut.")
    laenge = breite if rund else laenge
    if not MIN_BREITE_MM <= breite <= 50:
        raise ValueError(f"Die Breite muss zwischen {MIN_BREITE_MM} und 50 mm liegen.")
    if not 10 <= laenge <= 100:
        raise ValueError("Die Höhe muss zwischen 10 und 100 mm liegen.")
    wert = f"{breite:g}x{laenge:g}" + (" rot" if rot else "") + (" rund" if rund else "")
    alle, p = rollen_aus_datei() | {barcode: wert}, rollen_datei()
    p.parent.mkdir(parents=True, exist_ok=True)
    neu = p.with_suffix(".neu")
    neu.write_text(json.dumps(alle, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(neu, p)
    return wert


def _eigene() -> dict[str, str]:
    """Rollen aus der Datei und aus DRUCKER_NIIMBOT_ROLLEN; die Umgebungsvariable gewinnt."""
    roh = os.environ.get("DRUCKER_NIIMBOT_ROLLEN", "").strip()
    return rollen_aus_datei() | ({str(k): str(v) for k, v in json.loads(roh).items()} if roh else {})


def nutz_px(breite_mm: float) -> int:
    """Bedruckbare Breite einer rechteckigen Rolle. 50 mm = ganzer Kopf (geprüft), schmalere mit demselben Seitenrand."""
    return KOPF_PX - round((50 - breite_mm) / 25.4 * DPI)


def rollen_tabelle() -> dict[str, tuple[float, float, bool]]:
    tab = dict(ROLLEN)
    for code, wert in _eigene().items():
        teile = wert.lower().split()
        b, _, l = teile[0].partition("x")
        tab[code] = (float(b), float(l), "rot" in teile[1:])
    return tab


def ist_rund(barcode: str) -> bool:
    wert = _eigene().get(barcode)
    if wert is not None:
        return "rund" in wert.lower().split()[1:]
    return barcode in RUND


def kreis_px(breite_mm: float) -> int:
    """Durchmesser des bedruckbaren Kreises einer runden Rolle in px."""
    return round((breite_mm - 2 * KREIS_RAND_MM) / 25.4 * DPI)


def format_der_rolle(rolle: Rolle) -> tuple[float, float, bool]:
    tab = rollen_tabelle()
    if rolle.barcode not in tab:
        raise UnbekannteRolle(rolle.barcode)
    return tab[rolle.barcode]


# ── Bild -> Zeilenpakete ──────────────────────────────────────────────────────

ROT, SCHWARZ = "R", "K"


def _farbe(p: tuple[int, int, int]) -> str | None:
    r, g, b = p[:3]
    if r > 160 and g < 100 and b < 100:
        return ROT
    if r + g + b < 300:
        return SCHWARZ
    return None


def zeilen_bits(bild: Image.Image) -> list[tuple[bytes, bytes]]:
    """Je Bildzeile (schwarz, rot) als Bitfelder, MSB = linkes Pixel."""
    rgb = bild.convert("RGB")
    w, h = rgb.size
    if w % 8:
        raise ValueError("Bildbreite muss durch 8 teilbar sein")
    px = rgb.load()
    aus = []
    for y in range(h):
        k, r = bytearray(w // 8), bytearray(w // 8)
        for x in range(w):
            f = _farbe(px[x, y])
            if f == SCHWARZ:
                k[x // 8] |= 0x80 >> (x % 8)
            elif f == ROT:
                r[x // 8] |= 0x80 >> (x % 8)
        aus.append((bytes(k), bytes(r)))
    return aus


def zeile_einfarbig(y: int, k: bytes) -> tuple[int, bytes]:
    """0x85: Zeile y + 3 Zählbytes (0) + Wiederholung 1 + Bits, auch für leere Zeilen
    (so am B2 Pro gedruckt 21.12.2026)."""
    return 0x85, struct.pack(">H", y) + b"\x00\x00\x00\x01" + k


def zeile_zweifarbig(y: int, k: bytes, r: bytes) -> bytes:
    """0x8A-Nutzdaten (niimbluelib PrintBitmapRowDoubleColor)."""
    pos = struct.pack(">H", y)
    if any(k) and any(r):
        maske = bytes(a | b for a, b in zip(k, r))
        farbe = bytes(b for a, b in zip(maske, r) if a)   # je gesetztem Maskenbyte: welche Bits rot
        return b"\x03" + pos + b"\x01" + maske + farbe
    if any(k) or any(r):
        return bytes([2 if any(k) else 1, 0x85]) + pos + b"\x01" + (k if any(k) else r)
    return b"\x00\x84" + pos + b"\x01"


def druckbild(etikett: Image.Image, laenge_mm: float, kreis: int | None = None,
              kreis_farbe: tuple[int, int, int] | None = None) -> Image.Image:
    """Etikett (Breite = Kopf) auf die volle Etikettlänge setzen: 1 mm Rand oben, 2 mm unten.

    Runde Rolle (kreis = Durchmesser in px): Inhalt mittig auf Kopf und Etikett, optional Kreisrahmen.
    Die schmale Rolle läuft mittig unter dem Kopf (Ø 34 mm am B2 Pro bestätigt, 21.12.2026)."""
    voll = round(laenge_mm / 25.4 * DPI)
    if kreis is not None:
        if etikett.width > KOPF_PX or etikett.height > voll or kreis > min(KOPF_PX, voll):
            raise ValueError(f"Etikett {etikett.size} / Kreis {kreis} passt nicht in {KOPF_PX} × {voll} px")
        bild = Image.new("RGB", (KOPF_PX, voll), (255, 255, 255))
        bild.paste(etikett.convert("RGB"), ((KOPF_PX - etikett.width) // 2, (voll - etikett.height) // 2))
        if kreis_farbe:
            x0, y0 = (KOPF_PX - kreis) // 2, (voll - kreis) // 2
            ImageDraw.Draw(bild).ellipse((x0, y0, x0 + kreis - 1, y0 + kreis - 1), outline=kreis_farbe, width=6)
        return bild
    if etikett.width > KOPF_PX or etikett.height > voll - RAND_LAENGS_PX:
        raise ValueError(f"Etikett {etikett.size} passt nicht in {KOPF_PX} × {voll - RAND_LAENGS_PX} px")
    bild = Image.new("RGB", (KOPF_PX, voll), (255, 255, 255))
    bild.paste(etikett.convert("RGB"), ((KOPF_PX - etikett.width) // 2, RAND_OBEN_PX))
    return bild


def druckbild_zweispaltig(links: Image.Image, rechts: Image.Image, breite_mm: float, laenge_mm: float,
                          luecke_mm: float) -> Image.Image:
    """Zwei quer gesetzte Etiketten drehen und nebeneinander legen, mittig unter dem Kopf. Rand wie bei druckbild."""
    voll = round(laenge_mm / 25.4 * DPI)
    versatz = (breite_mm + luecke_mm) / 2 / 25.4 * DPI
    bild = Image.new("RGB", (KOPF_PX, voll), (255, 255, 255))
    for etikett, mitte in ((links, KOPF_PX / 2 - versatz), (rechts, KOPF_PX / 2 + versatz)):
        e = etikett.convert("RGB").transpose(Image.Transpose.ROTATE_90)
        if e.width > round(breite_mm / 25.4 * DPI) or e.height > voll - RAND_LAENGS_PX:
            raise ValueError(f"Etikett {etikett.size} passt nicht auf {laenge_mm:g} × {breite_mm:g} mm")
        bild.paste(e, (round(mitte - e.width / 2), RAND_OBEN_PX))
    return bild


def druckbild_gestapelt(oben: Image.Image, unten: Image.Image, laenge_mm: float, luecke_mm: float) -> Image.Image:
    """Zwei Etiketten übereinander auf eine Vorschublänge setzen, jedes mittig auf seiner Hälfte."""
    px = DPI / 25.4
    bild = Image.new("RGB", (KOPF_PX, round((2 * laenge_mm + luecke_mm) * px)), (255, 255, 255))
    for etikett, mitte in ((oben, laenge_mm / 2), (unten, laenge_mm * 1.5 + luecke_mm)):
        if etikett.width > KOPF_PX or etikett.height > round((laenge_mm - 2 * GESTAPELT_RAND_MM) * px):
            raise ValueError(f"Etikett {etikett.size} ist zu hoch für {laenge_mm:g} mm")
        bild.paste(etikett.convert("RGB"), ((KOPF_PX - etikett.width) // 2, round(mitte * px - etikett.height / 2)))
    return bild


def versetzt(bild: Image.Image, px: int) -> Image.Image:
    """Bild senkrecht verschieben (positiv = nach unten), frei werdender Rand weiß."""
    neu = Image.new(bild.mode, bild.size, "white")
    neu.paste(bild, (0, px))
    return neu


def raster_ecken(barcode: str) -> list[tuple[int, int, int, int]]:
    """Pixelkästen der Etiketten eines Blocks im Druckbild, links nach rechts, dann nach unten."""
    breite, laenge, _ = ROLLEN[barcode]
    spalten, reihen = RASTER[barcode]
    px = DPI / 25.4
    x = [round(KOPF_PX / 2 + (s - spalten / 2) * breite * px) for s in range(spalten + 1)]
    y = [round(r * laenge * px) for r in range(reihen + 1)]
    return [(x[s], y[r], x[s + 1], y[r + 1]) for r in range(reihen) for s in range(spalten)]


def druckbild_raster(etikett: Image.Image, barcode: str) -> Image.Image:
    """Dasselbe Etikett mittig in jedes Feld des Blocks setzen."""
    ecken = raster_ecken(barcode)
    bild = Image.new("RGB", (KOPF_PX, ecken[-1][3]), (255, 255, 255))
    for x0, y0, x1, y1 in ecken:
        if etikett.width > x1 - x0 or etikett.height > y1 - y0:
            raise ValueError(f"Etikett {etikett.size} ist zu groß für das Feld")
        bild.paste(etikett.convert("RGB"), ((x0 + x1 - etikett.width) // 2, (y0 + y1 - etikett.height) // 2))
    return bild


def hat_rot(bild: Image.Image) -> bool:
    return any(any(r) for _, r in zeilen_bits(bild))


# ── Gerät ─────────────────────────────────────────────────────────────────────

def port_finden() -> str | None:
    if os.environ.get("DRUCKER_NIIMBOT_PORT"):
        return os.environ["DRUCKER_NIIMBOT_PORT"]
    try:
        from serial.tools import list_ports
        for p in list_ports.comports():
            if p.vid == USB_VID:
                return p.device
    except Exception:
        pass
    treffer = sorted(glob.glob("/dev/cu.usbmodem*"))
    return treffer[0] if len(treffer) == 1 else None


class Verbindung:
    def __init__(self, port: str | None = None):
        import serial
        self.port = port or port_finden()
        if not self.port:
            raise RuntimeError("Kein Niimbot per USB gefunden (VID 0x3513). Kabel und Drucker prüfen "
                               "oder DRUCKER_NIIMBOT_PORT setzen.")
        self._s = serial.Serial(self.port, 115200, timeout=0.2)
        self._puffer = bytearray()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._s.close()

    def _empfang(self, warte: float = 1.0) -> list[tuple[int, bytes]]:
        ende = time.time() + warte
        while time.time() < ende:
            self._puffer.extend(self._s.read(256))
            aus = pakete_lesen(self._puffer)
            if aus:
                return aus
        return []

    def frage(self, cmd: int, daten: bytes, erwartet: int, warte: float = 1.0) -> bytes:
        self._s.reset_input_buffer()
        self._puffer.clear()
        self._s.write(paket(cmd, daten))
        ende = time.time() + warte
        while time.time() < ende:
            for c, d in self._empfang(max(0.05, ende - time.time())):
                if c == erwartet:
                    return d
        raise RuntimeError(f"Niimbot antwortet nicht auf Befehl 0x{cmd:02X}")

    def rolle(self) -> Rolle:
        return rolle_aus_rfid(self.frage(0x1A, b"\x01", 0x1B))

    def drucken(self, bild: Image.Image, rolle: Rolle, zweifarbig: bool, dichte: int = 3, kopien: int = 1) -> None:
        """Ein Auftrag; Kopien zählt der Drucker selbst (PrintStart + SetPageSize).

        Nicht mehrere Aufträge hintereinander schicken: nach PrintEnd ist der B2 Pro noch
        beschäftigt und beantwortet den nächsten PageStart nicht (am Gerät 21.12.2026).
        """
        if not 1 <= dichte <= 5:
            raise ValueError("dichte 1–5")
        if not 1 <= kopien <= 99:
            raise ValueError("kopien 1–99")
        w, h = bild.size
        self.frage(0x21, bytes([dichte]), 0x31)
        self.frage(0x23, bytes([rolle.art]), 0x33)
        self.frage(0x01, struct.pack(">H", kopien) + b"\x00\x00\x00\x00" + (b"\x01" if zweifarbig else b"\x00"), 0x02)
        self.frage(0x03, b"\x01", 0x04)
        self.frage(0x13, struct.pack(">HHH", h, w, kopien), 0x14)
        for y, (k, r) in enumerate(zeilen_bits(bild)):
            if zweifarbig:
                self._s.write(paket(0x8A, zeile_zweifarbig(y, k, r)))
            else:
                cmd, daten = zeile_einfarbig(y, k)
                self._s.write(paket(cmd, daten))
            time.sleep(0.004)
        self.frage(0xE3, b"\x01", 0xE4, warte=5)   # vorher kommen Fortschrittsmeldungen 0xD3
        for _ in range(60 * kopien):
            st = self.frage(0xA3, b"\x01", 0xB3)
            if len(st) >= 2 and int.from_bytes(st[:2], "big") >= kopien:
                break
            time.sleep(0.3)
        else:
            raise RuntimeError("Niimbot meldet die Seite nicht als fertig")
        self.frage(0xF3, b"\x01", 0xF4)
