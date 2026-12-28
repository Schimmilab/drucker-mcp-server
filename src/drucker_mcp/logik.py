"""Reine Logik ohne Geraetezugriff: Medium aus IPP lesen, Etikett layouten und rendern.

Alles hier ist ohne Drucker testbar. Der Geraetezugriff liegt in ipp.py und cups.py.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from drucker_mcp import grafik

DPI = 300
RAND_PX = 18          # Innenabstand zum Rand des Etiketts
ZEILENABSTAND = 0.22  # Anteil der Schrifthoehe
MAX_ZEILEN = 6

# Obergrenze der Schrift (px bei 300 dpi). "gross" fuellt die Rollenbreite ganz aus;
# auf einer Endlosrolle wird das Etikett dann entsprechend lang (Schimmi 29.10.: „Riesenetikett").
GROESSEN = {"klein": 50, "mittel": 80, "gross": 10_000}  # ~4 mm / ~7 mm Versalhoehe / unbegrenzt

# Schriften in dieser Reihenfolge versuchen; DRUCKER_SCHRIFT (Umgebung) hat Vorrang.
SCHRIFTEN = [
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]


@dataclass(frozen=True)
class Medium:
    breite_mm: float
    laenge_mm: float | None  # None = Endlosrolle, Laenge frei
    roh: str
    zweifarbig: bool = False  # Rot/Schwarz-Rolle (Niimbot)
    beschreibung: str = ""    # eigener Klartext, z. B. fuer Niimbot-Rollen

    @property
    def endlos(self) -> bool:
        return self.laenge_mm is None

    def text(self) -> str:
        if self.beschreibung:
            return self.beschreibung
        if self.roh in BROTHER_QL_LABELS:  # brother_ql: Nennmass zeigen, gerechnet wird mit dem druckbaren Bereich
            _, _, nenn, art = BROTHER_QL_LABELS[self.roh]
            bed = f"{self.breite_mm:.1f} mm breit" if self.endlos else f"{self.breite_mm:.1f} × {self.laenge_mm:.1f} mm"
            hinweis = ", Ecken werden nicht bedruckt" if art == "rund" else ""
            return f"{nenn} mm {art} (bedruckbar {bed}{hinweis})"
        if self.endlos:
            return f"{self.breite_mm:g} mm endlos (Länge frei)"
        return f"{self.breite_mm:g} × {self.laenge_mm:g} mm vorgestanzt"


_MASS = re.compile(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)mm$")


def medium_aus_ipp(media_ready: str) -> Medium:
    """IPP-Keyword media-ready -> Medium.

    Beispiele (Brother QL-820NWB): 'roll_current_38x0mm' = 38 mm endlos,
    'om_brother-label-29x90mm_29x90mm' bzw. '..._38x90mm' = vorgestanzt.
    Laenge 0 bedeutet Endlosrolle.
    """
    m = _MASS.search(media_ready.strip())
    if not m:
        raise ValueError(f"Unbekanntes Medienformat vom Drucker: {media_ready!r}")
    breite, laenge = float(m[1]), float(m[2])
    if breite <= 0:
        raise ValueError(f"Medium ohne Breite: {media_ready!r}")
    return Medium(breite, None if laenge == 0 else laenge, media_ready)


# brother_ql-Label-IDs -> (Breite px quer zur Rolle, Laenge px oder None = endlos, Nennmass, Art).
# Vollstaendig aus brother_ql_next 0.12.0 (labels.ALL_LABELS, dots_printable/tape_size) ausgelesen am 06.12.2026,
# nicht aus dem Gedaechtnis (dabei fiel auf: das 38x90-Format heisst dort "39x90").
# 62x29 am QL-570 geprueft (Testdruck 696 x 271 passte exakt). 102/103 nur QL-1050/1060N/1100er.
BROTHER_QL_LABELS = {
    "12": (106, None, "12", "endlos"), "18": (234, None, "18", "endlos"), "29": (306, None, "29", "endlos"),
    "38": (413, None, "38", "endlos"), "50": (554, None, "50", "endlos"), "54": (590, None, "54", "endlos"),
    "62": (696, None, "62", "endlos"), "62red": (696, None, "62", "endlos Rot/Schwarz"),
    "102": (1164, None, "102", "endlos"), "103": (1200, None, "104", "endlos"),
    "17x54": (165, 566, "17 × 54", "vorgestanzt"), "17x87": (165, 956, "17 × 87", "vorgestanzt"),
    "23x23": (202, 202, "23 × 23", "vorgestanzt"), "29x42": (306, 425, "29 × 42", "vorgestanzt"),
    "29x90": (306, 991, "29 × 90", "vorgestanzt"), "39x90": (413, 991, "38 × 90", "vorgestanzt"),
    "39x48": (425, 495, "39 × 48", "vorgestanzt"), "52x29": (578, 271, "52 × 29", "vorgestanzt"),
    "54x29": (598, 271, "54 × 29", "vorgestanzt"), "60x86": (672, 954, "60 × 87", "vorgestanzt"),
    "62x29": (696, 271, "62 × 29", "vorgestanzt"), "62x100": (696, 1109, "62 × 100", "vorgestanzt"),
    "102x51": (1164, 526, "102 × 51", "vorgestanzt"), "102x152": (1164, 1660, "102 × 153", "vorgestanzt"),
    "103x164": (1200, 1822, "104 × 164", "vorgestanzt"),
    "d12": (94, 94, "Ø 12", "rund"), "d24": (236, 236, "Ø 24", "rund"), "d58": (618, 618, "Ø 58", "rund"),
}


def _px_zu_mm(px: int) -> float:
    return round(px * 25.4 / DPI, 3)


def medium_aus_brother_ql(label_id: str) -> Medium:
    """brother_ql-Label-ID (z. B. '62x29' oder '62') -> Medium in der Groesse des DRUCKBAREN Bereichs.

    So rendert die Logik genau die Punktzahl, die brother_ql fuer das Label erwartet (62x29 -> 696 x 271).
    """
    roh = (label_id or "").strip()
    if roh not in BROTHER_QL_LABELS:
        raise ValueError(f"Unbekanntes brother_ql-Label: {label_id!r} (bekannt: {', '.join(BROTHER_QL_LABELS)})")
    breite, laenge, _, _ = BROTHER_QL_LABELS[roh]
    return Medium(_px_zu_mm(breite), None if laenge is None else _px_zu_mm(laenge), roh)


def mm_zu_px(mm: float) -> int:
    return round(mm / 25.4 * DPI)


def ersetze_platzhalter(zeile: str, heute: date | None = None) -> str:
    """{datum} -> heutiges Datum TT.MM.JJJJ (praktisch fuer Einmach- und Vorratsetiketten)."""
    return zeile.replace("{datum}", (heute or date.today()).strftime("%d.%m.%Y"))


def _schrift(groesse: int, pfad: str | None = None) -> ImageFont.FreeTypeFont:
    for p in ([pfad] if pfad else []) + SCHRIFTEN:
        if p and Path(p).is_file():
            return ImageFont.truetype(p, groesse)
    return ImageFont.load_default(size=groesse)


@dataclass(frozen=True)
class Layout:
    breite_px: int      # quer zur Laufrichtung = Rollenbreite
    laenge_px: int      # in Laufrichtung
    schriftgroesse: int
    laenge_mm: float
    qr_px: int = 0      # Kantenlaenge des QR-Codes, 0 = keiner
    quer: bool = False  # Text laeuft quer zur Rolle (Etikett kurz, Rollenbreite = Textbreite)
    zeilen_px: tuple[int, ...] = ()   # Schrifthoehe je Zeile, nur beim Satz mit Stufen
    am_anschlag: tuple[int, ...] = ()  # Zeilen (ab 1) mit Stufe 'gross', die nicht mehr wachsen konnten


def layout(zeilen: list[str], medium: Medium, laenge_mm: float | None = None,
           qr: bool = False, schrift: str | None = None, groesse: str = "mittel") -> Layout:
    """Groesste Schrift, bei der alle Zeilen auf das Etikett passen.

    Gerendert wird quer (Text laeuft entlang der Rolle): die Rollenbreite ist die HOEHE des
    Textblocks, die Laenge ergibt sich bei Endlosrollen aus dem Text.
    """
    zeilen = [z for z in zeilen if z.strip()]
    if not zeilen:
        raise ValueError("Kein Text: mindestens eine nicht-leere Zeile angeben.")
    if len(zeilen) > MAX_ZEILEN:
        raise ValueError(f"Höchstens {MAX_ZEILEN} Zeilen, bekommen: {len(zeilen)}.")
    if groesse not in GROESSEN:
        raise ValueError(f"groesse muss eines von {', '.join(GROESSEN)} sein, nicht {groesse!r}.")
    if laenge_mm is not None and laenge_mm <= 0:
        raise ValueError("laenge_mm muss positiv sein.")
    if not medium.endlos:
        if laenge_mm is not None and abs(laenge_mm - medium.laenge_mm) > 0.5:
            raise ValueError(f"Eingelegt sind {medium.text()}; eine Länge von {laenge_mm:g} mm "
                             "ist damit nicht druckbar. laenge_mm weglassen.")
        laenge_mm = medium.laenge_mm

    hoehe = mm_zu_px(medium.breite_mm)
    nutz_h = hoehe - 2 * RAND_PX
    qr_min = min(mm_zu_px(15), nutz_h)  # unter 15 mm wird der Code mit dem Handy unzuverlaessig
    max_laenge = mm_zu_px(laenge_mm) if laenge_mm else None

    probe = Image.new("1", (1, 1))
    d = ImageDraw.Draw(probe)
    obergrenze = min(nutz_h, 220, GROESSEN[groesse])
    for groesse_px in range(obergrenze, 7, -1):
        f = _schrift(groesse_px, schrift)
        breiten = [grafik.breite(z, f) for z in zeilen]
        block_h = groesse_px * len(zeilen) + groesse_px * ZEILENABSTAND * (len(zeilen) - 1)
        if block_h > nutz_h:
            continue
        qr_px = min(nutz_h, max(int(block_h), qr_min)) if qr else 0
        text_l = max(breiten)
        gesamt = int(text_l + qr_px + (RAND_PX if qr else 0) + 2 * RAND_PX)
        if max_laenge is not None and gesamt > max_laenge:
            continue
        laenge_px = max_laenge if max_laenge is not None else max(gesamt, hoehe)
        return Layout(hoehe, laenge_px, groesse_px, round(laenge_px / DPI * 25.4, 1), qr_px)
    raise ValueError("Text passt nicht aufs Etikett, auch nicht in kleinster Schrift. "
                     "Weniger Text oder (bei Endlosrolle) größere laenge_mm.")



def layout_quer(zeilen: list[str], medium: Medium, laenge_mm: float, qr: bool = False,
                schrift: str | None = None, groesse: str = "mittel") -> Layout:
    """Text quer zur Rolle: die Rollenbreite ist die Textbreite, laenge_mm die Hoehe.

    Fuer kurze Etiketten, die quer aufgeklebt werden (Schimmi 29.10.: 25 x 38 mm auf die Steckdose,
    die Flaeche ist nur 25 mm hoch und es soll nichts von Hand abgeschnitten werden). QR sitzt links.
    """
    zeilen = [z for z in zeilen if z.strip()]
    if not zeilen:
        raise ValueError("Kein Text: mindestens eine nicht-leere Zeile angeben.")
    if groesse not in GROESSEN:
        raise ValueError(f"groesse muss eines von {', '.join(GROESSEN)} sein, nicht {groesse!r}.")
    if not medium.endlos and abs(laenge_mm - medium.laenge_mm) > 0.5:
        raise ValueError(f"quer geht frei nur auf Endlosrollen; eingelegt sind {medium.text()}, "
                         f"dort nur mit laenge_mm = {medium.laenge_mm:g}.")
    if not medium.endlos:
        laenge_mm = medium.laenge_mm
    if not (10 if medium.endlos else 4) <= laenge_mm <= 100:
        raise ValueError("Bei quer muss laenge_mm zwischen 10 und 100 mm liegen (das ist die Etikett-Höhe).")
    breite = mm_zu_px(medium.breite_mm)
    hoehe = mm_zu_px(laenge_mm)
    nutz_h = hoehe - 2 * RAND_PX
    qr_px = min(nutz_h, mm_zu_px(15)) if qr else 0
    nutz_b = breite - 2 * RAND_PX - (qr_px + RAND_PX if qr else 0)
    probe = ImageDraw.Draw(Image.new("1", (1, 1)))
    for g in range(min(nutz_h, 220, GROESSEN[groesse]), 7, -1):
        f = _schrift(g, schrift)
        block_h = g * len(zeilen) + g * ZEILENABSTAND * (len(zeilen) - 1)
        if block_h <= nutz_h and max(grafik.breite(z, f) for z in zeilen) <= nutz_b:
            return Layout(breite, hoehe, g, float(laenge_mm), qr_px, True)
    raise ValueError("Text passt quer nicht aufs Etikett. Weniger Text, ohne QR oder größere laenge_mm.")

ROT = (255, 0, 0)


def pruefe_rot(zeilen: list[str], medium: Medium, rote_zeilen: list[int] | None, rahmen_rot: bool) -> set[int]:
    """Rote Zeilen (1-basiert, Zaehlung ueber die nicht-leeren Zeilen) -> 0-basierte Menge; nur auf Rot/Schwarz-Rollen."""
    rote = list(rote_zeilen or [])
    if not rote and not rahmen_rot:
        return set()
    if not medium.zweifarbig:
        raise ValueError(f"Rot geht nur auf einer Rot/Schwarz-Rolle; eingelegt ist {medium.text()}.")
    n = len([z for z in zeilen if z.strip()])
    falsch = [z for z in rote if not 1 <= z <= n]
    if falsch:
        raise ValueError(f"rote_zeilen {falsch} gibt es nicht (Zeilen 1–{n}).")
    return {z - 1 for z in rote}


def rendern(zeilen: list[str], medium: Medium, ziel: Path, laenge_mm: float | None = None,
            qr_text: str | None = None, rahmen: bool = False,
            schrift: str | None = None, groesse: str = "mittel", quer: bool = False,
            rote_zeilen: list[int] | None = None, rahmen_rot: bool = False) -> Layout:
    """Etikett als 1-Bit-PNG (mit Rot: RGB): ziel quer zum Ansehen, druckdatei(ziel) hochkant (Breite = Rolle) fuer CUPS."""
    rot = pruefe_rot(zeilen, medium, rote_zeilen, rahmen_rot)
    zeilen = [ersetze_platzhalter(z) for z in zeilen if z.strip()]
    if quer:
        if laenge_mm is None:
            raise ValueError("quer braucht laenge_mm (Etikett-Höhe, z. B. 25).")
        return _rendern_quer(zeilen, medium, ziel, laenge_mm, qr_text, rahmen, schrift, groesse, rot, rahmen_rot)
    if rot or rahmen_rot:
        raise ValueError("Rot gibt es nur bei Etiketten mit Text quer (Niimbot).")
    lay = layout(zeilen, medium, laenge_mm, qr=bool(qr_text), schrift=schrift, groesse=groesse)
    f = _schrift(lay.schriftgroesse, schrift)
    quer = Image.new("1", (lay.laenge_px, lay.breite_px), 1)
    d = ImageDraw.Draw(quer)

    x0 = RAND_PX
    if qr_text:
        import qrcode
        seite = lay.qr_px
        q = qrcode.make(qr_text, border=1).convert("1").resize((seite, seite), Image.NEAREST)
        quer.paste(q, (RAND_PX, (lay.breite_px - seite) // 2))
        x0 = RAND_PX + seite + RAND_PX

    zeilen_h = lay.schriftgroesse * (1 + ZEILENABSTAND)
    block_h = lay.schriftgroesse * len(zeilen) + lay.schriftgroesse * ZEILENABSTAND * (len(zeilen) - 1)
    y = (lay.breite_px - block_h) / 2
    mitte_x = x0 + (lay.laenge_px - RAND_PX - x0) / 2
    for z in zeilen:
        grafik.zeichne(d, (mitte_x, y + lay.schriftgroesse / 2), z, f, 0)
        y += zeilen_h
    if rahmen:
        d.rectangle((3, 3, lay.laenge_px - 4, lay.breite_px - 4), outline=0, width=4)

    ziel.parent.mkdir(parents=True, exist_ok=True)
    quer.save(ziel)
    quer.rotate(90, expand=True).save(druckdatei(ziel))
    return lay


def _rendern_quer(zeilen, medium, ziel, laenge_mm, qr_text, rahmen, schrift, groesse,
                  rot: set[int] = frozenset(), rahmen_rot: bool = False) -> Layout:
    lay = layout_quer(zeilen, medium, laenge_mm, qr=bool(qr_text), schrift=schrift, groesse=groesse)
    f = _schrift(lay.schriftgroesse, schrift)
    farbig = bool(rot) or rahmen_rot
    if farbig:  # RGB ohne Kantenglaettung: jedes Pixel ist eindeutig weiss, schwarz oder rot
        bild = Image.new("RGB", (lay.breite_px, lay.laenge_px), (255, 255, 255))
    else:
        bild = Image.new("1", (lay.breite_px, lay.laenge_px), 1)  # Breite = Rolle, schon druckfertig
    d = ImageDraw.Draw(bild)
    d.fontmode = "1"
    schwarz = (0, 0, 0) if farbig else 0
    x0 = RAND_PX
    if qr_text:
        import qrcode
        q = qrcode.make(qr_text, border=1).convert("1").resize((lay.qr_px, lay.qr_px), Image.NEAREST)
        bild.paste(q.convert(bild.mode), (RAND_PX, (lay.laenge_px - lay.qr_px) // 2))
        x0 = RAND_PX + lay.qr_px + RAND_PX
    g = lay.schriftgroesse
    block_h = g * len(zeilen) + g * ZEILENABSTAND * (len(zeilen) - 1)
    y = (lay.laenge_px - block_h) / 2
    mitte_x = x0 + (lay.breite_px - RAND_PX - x0) / 2
    for i, z in enumerate(zeilen):
        grafik.zeichne(d, (mitte_x, y + g / 2), z, f, ROT if i in rot else schwarz)
        y += g * (1 + ZEILENABSTAND)
    if rahmen or rahmen_rot:
        d.rectangle((3, 3, lay.breite_px - 4, lay.laenge_px - 4), outline=ROT if rahmen_rot else schwarz, width=4)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    bild.save(ziel)
    bild.save(druckdatei(ziel))
    return lay


# ── Satz mit Schriftstufe je Zeile ───────────────────────────────────────────
# Anders als layout()/layout_quer() bekommt jede Zeile ihre eigene Groesse: Eine lange Zeile haelt die kurzen nicht klein.
STUFEN = {"klein": 0.6, "mittel": 1.0, "gross": 1.6}
STUFEN_ABSTAND = 0.1     # Anteil der Schrifthoehe zwischen zwei Zeilen
MAX_VORSPRUNG = 1.5      # eine 'mittel'-Zeile wird hoechstens so viel groesser als die kleinste andere
# Ein Bild ueber dem Text wird wie eine Zeile gesetzt, nur mit mehr Gewicht.
BILD_GEWICHT = {"bild-klein": 1.3, "bild-mittel": 2.2, "bild-gross": 4.0}
BILD_ANTEIL = {"klein": 0.25, "mittel": 0.38, "gross": 0.55}   # Bild links: Anteil an der Breite
SYMBOL_GEWICHT = 1.5     # ein Symbol als eigene Zeile darf mehr Platz nehmen als eine Textzeile
KLEIN_MIN_PX = 24        # 'klein' schrumpft nicht unter ~1,5 mm Versalhoehe


def _in_kreis(form, mitte: float, r: float) -> float:
    """Groesste Schrifthoehe, bei der ein Symbol mit Zeilenmitte 'mitte' ganz im Kreis bleibt."""
    c = mitte ** 2 - r ** 2
    if c >= 0:
        return 1.0
    return min((-mitte * y + ((mitte * y) ** 2 - (x * x + y * y) * c) ** 0.5) / (x * x + y * y) for x, y in form if x or y)


def _satz(zeilen: list[str], stufen: list[str], breite: int, hoehe: int, kreis: int | None,
          schrift: str | None, deckel: list[int], links: bool, bild: float = 0) -> list[int] | None:
    """Groesste Schrifthoehen, mit denen alles in das Rechteck (oder den Kreis) passt. None = passt nicht."""
    je_px = [bild if s in BILD_GEWICHT else grafik.breite(z, _schrift(200, schrift)) / 200 for z, s in zip(zeilen, stufen)]
    gewicht = [(STUFEN | BILD_GEWICHT)[s] for s in stufen]
    formen = [None] * len(zeilen)
    if kreis:   # ein Symbol allein in der Zeile: seine Form muss in den Kreis, nicht der Kasten der Schrift
        for i, z in enumerate(zeilen):
            if zeichen := grafik.einzelsymbol([z]):
                formen[i] = grafik.umriss(zeichen, _schrift(100, schrift))
                gewicht[i] *= SYMBOL_GEWICHT
    bestes, wert = None, None
    for basis in range(8, 221, 2):
        g = [min(basis * w, d) for w, d in zip(gewicht, deckel)]
        for _ in range(60):   # schmalere Zeilen verschieben die anderen im Kreis: wiederholen, bis nichts mehr schrumpft
            block = sum(g) + STUFEN_ABSTAND * sum(g[:-1])
            y, neu, faktor = -block / 2, [], 1.0
            blockbreite = max(gi * b for gi, b in zip(g, je_px))
            for gi, b, form in zip(g, je_px, formen):
                rand = max(abs(y), abs(y + gi))
                platz = 2 * max(0.0, (kreis / 2) ** 2 - rand ** 2) ** 0.5 if kreis else breite
                grenze = _in_kreis(form, y + gi / 2, kreis / 2) if form else platz / b if b else gi
                neu.append((gi + min(gi, grenze)) / 2 if form and grenze < gi else min(gi, grenze))
                if not form:
                    faktor = min(faktor, platz / blockbreite if blockbreite else 1.0)
                y += gi * (1 + STUFEN_ABSTAND)
            grenze = MAX_VORSPRUNG * min(n / w for n, w in zip(neu, gewicht))
            neu = [min(n, grenze * w) if s == "mittel" else n for n, w, s in zip(neu, gewicht, stufen)]
            if links:   # Adressblock: gleiche Stufe = gleiche Groesse, der ganze Block schrumpft gemeinsam
                neu = [gi * faktor for gi in g]
            fertig = all(a - n < 0.25 for a, n in zip(g, neu))
            g = neu
            if fertig:
                break
        else:
            continue
        ganz = [int(x) for x in g]
        if min(ganz) < 8 or sum(g) + STUFEN_ABSTAND * sum(g[:-1]) > (kreis or hoehe):
            continue
        w = sum(a * math.log(x) for a, x in zip(gewicht, ganz))
        if wert is None or w > wert:
            bestes, wert = ganz, w
    return bestes


def satz(zeilen: list[str], stufen: list[str], breite: int, hoehe: int, kreis: int | None = None,
         schrift: str | None = None, links: bool = False, bild: float = 0) -> tuple[list[int], list[int]]:
    """Schrifthoehe je Zeile nach Stufe; dazu die 'gross'-Zeilen (ab 1), die schon am Anschlag sind.
    bild: Breite/Hoehe des Bildes, das als Zeile mit Stufe 'bild-…' mitgesetzt wird."""
    frei = [10_000] * len(zeilen)
    auto = _satz(zeilen, [s if s in BILD_GEWICHT else "mittel" for s in stufen], breite, hoehe, kreis, schrift, frei, links, bild)
    if auto is None:
        raise ValueError("Das passt nicht aufs Etikett. Weniger Text, kleineres Bild oder ohne QR-Code.")
    if set(stufen) <= {"mittel", *BILD_GEWICHT}:
        return auto, []
    # 'klein' misst sich an der Automatik, sonst waere "alles klein" dasselbe wie "alles gross"
    deckel = [min(a, max(KLEIN_MIN_PX, int(a * STUFEN["klein"]))) if s == "klein" else f
              for a, s, f in zip(auto, stufen, frei)]
    g = _satz(zeilen, stufen, breite, hoehe, kreis, schrift, deckel, links, bild) or auto
    return g, [i + 1 for i, s in enumerate(stufen) if s == "gross" and g[i] < auto[i] * 1.05]


def _allein(symbol: str | None, grau: Image.Image | None, stufe: str, masse: tuple[int, int], kreis: int | None,
            rahmen: bool, rahmen_rot: bool, rot: bool, schrift: str | None, ziel: Path, quer: bool,
            rolle: int, lauf: int, laenge_mm: float) -> Layout:
    """Etikett aus einem einzigen Symbol oder Bild. 'mittel' und 'gross' fuellen es, 'klein' laesst Luft."""
    b, h = masse
    farbig = rot or rahmen_rot
    bild = Image.new("RGB", (b, h), (255, 255, 255)) if farbig else Image.new("1", (b, h), 1)
    d = ImageDraw.Draw(bild)
    d.fontmode = "1"
    schwarz = (0, 0, 0) if farbig else 0
    innen = kreis - 2 * RAND_PX if kreis and rahmen else kreis   # der Kreisrahmen (druckbild) bleibt frei
    platz, anteil = (b - 2 * RAND_PX, h - 2 * RAND_PX), STUFEN["klein"] if stufe == "klein" else 1.0
    g = 0
    if symbol:
        g = grafik.symbol_fuellend(d, (b / 2, h / 2), symbol, _schrift(40, schrift), platz, innen, anteil, ROT if rot else schwarz)
    else:
        sw, x, y = grafik.bild_fuellend(grau, platz, innen, stufe, anteil)
        bild.paste(sw.convert(bild.mode), (round(b / 2 - x), round(h / 2 - y)))
    if rahmen and not kreis:
        d.rectangle((3, 3, b - 4, h - 4), outline=ROT if rahmen_rot else schwarz, width=4)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    bild.save(ziel)
    (bild if quer else bild.rotate(90, expand=True)).save(druckdatei(ziel))
    return Layout(rolle, lauf, g, float(laenge_mm), 0, quer, (g,) if symbol else (), ())


LAENGE_MIN_MM, LAENGE_MAX_MM = 12, 100   # Endlosrolle


def _laenge_fuer(px: float) -> float:
    """Ganze mm, in die der Inhalt passt."""
    return float(min(LAENGE_MAX_MM, max(LAENGE_MIN_MM, math.ceil(px * 25.4 / DPI))))


def rendern_stufen(zeilen: list[str], stufen: list[str], medium: Medium, ziel: Path, laenge_mm: float | None, quer: bool,
                   qr_text: str | None = None, rahmen: bool = False, schrift: str | None = None,
                   rote_zeilen: list[int] | None = None, rahmen_rot: bool = False, kreis: int | None = None,
                   links: bool = False, bild: Image.Image | None = None, bild_platz: str = "auto",
                   bild_groesse: str = "mittel") -> Layout:
    """Wie rendern(), aber mit einer Stufe je Zeile (klein/mittel/gross). kreis = Durchmesser in px bei runden Rollen:
    laenge_mm None = so lang wie der Inhalt (Endlosrolle).
    links: linksbuendiger Block (Adresse), Zeilen gleicher Stufe gleich gross.
    Das Bild ist dann kreis x kreis gross, der Text nutzt den Kreis statt des Quadrats darin; den Rahmen zeichnet druckbild."""
    grau, platz = bild, bild_platz
    if grau and qr_text:
        raise ValueError("Bild und QR-Code zusammen passen nicht aufs Etikett. Bitte eins davon weglassen.")
    if platz not in ("auto", "links", "oben") or bild_groesse not in STUFEN:
        raise ValueError("Bild: Platz 'auto', 'links' oder 'oben', Größe 'klein', 'mittel' oder 'gross'.")
    if platz == "auto":
        platz = "oben" if kreis else "links"
    if not zeilen:
        platz = "oben"
    if (not zeilen and not grau) or any(not z.strip() for z in zeilen) or len(zeilen) != len(stufen):
        raise ValueError("Je nicht-leerer Zeile genau eine Schriftstufe angeben.")
    if len(zeilen) > MAX_ZEILEN:
        raise ValueError(f"Höchstens {MAX_ZEILEN} Zeilen.")
    if any(s not in STUFEN for s in stufen):
        raise ValueError(f"Schriftstufe muss eine von {', '.join(STUFEN)} sein.")
    rot = pruefe_rot(zeilen, medium, rote_zeilen, rahmen_rot)
    if (rot or rahmen_rot) and not quer:
        raise ValueError("Rot gibt es nur bei Etiketten mit Text quer (Niimbot).")
    zeilen = [ersetze_platzhalter(z) for z in zeilen]
    passend = laenge_mm is None   # erst mit der groessten Laenge setzen, dann auf den Inhalt kuerzen
    rolle, lauf = mm_zu_px(medium.breite_mm), mm_zu_px(LAENGE_MAX_MM if passend else laenge_mm)
    b, h = (kreis, kreis) if kreis else (rolle, lauf) if quer else (lauf, rolle)
    x0, x1, qr_px, innen = RAND_PX, b - RAND_PX, 0, kreis - 2 * RAND_PX if kreis else None
    if qr_text:
        if kreis:   # Code und Text bleiben im Quadrat, das in den Kreis passt
            x0, x1, innen = (kreis - rolle) // 2 + RAND_PX, (kreis + rolle) // 2 - RAND_PX, None
        qr_px = int((x1 - x0) * 0.5) if kreis else min(h - 2 * RAND_PX, mm_zu_px(15))
        qr_x, x0 = x0, x0 + qr_px + RAND_PX
    symbol = grafik.einzelsymbol(zeilen)
    if not qr_text and (symbol and not grau or grau and not zeilen):   # nur ein Symbol oder Bild: formatfuellend
        if passend:
            seite = 1.0 if symbol else grau.height / grau.width if quer else grau.width / grau.height
            laenge_mm = _laenge_fuer((rolle - 2 * RAND_PX) * seite + 2 * RAND_PX)
            lauf = mm_zu_px(laenge_mm)
            b, h = (rolle, lauf) if quer else (lauf, rolle)
        return _allein(symbol, grau, stufen[0] if symbol else bild_groesse, (b, h), kreis, rahmen or rahmen_rot,
                       rahmen_rot, bool(rot), schrift, ziel, quer, rolle, lauf, laenge_mm)
    links_b = links_h = links_x = 0
    if grau and platz == "links":
        if kreis:
            x0, x1, innen = (kreis - rolle) // 2 + RAND_PX, (kreis + rolle) // 2 - RAND_PX, None
        hoch = (rolle if kreis else h) - 2 * RAND_PX
        faktor = min((x1 - x0) * BILD_ANTEIL[bild_groesse] / grau.width, hoch / grau.height)
        links_b, links_h = max(1, int(grau.width * faktor)), max(1, int(grau.height * faktor))
        links_x, x0 = x0, x0 + links_b + RAND_PX
    oben = bool(grau) and platz == "oben"
    if oben:   # Bild als erste "Zeile"
        zeilen, stufen, rot = ["", *zeilen], [f"bild-{bild_groesse}", *stufen], {i + 1 for i in rot}
    groessen, voll = satz(zeilen, stufen, x1 - x0, (rolle if kreis else h) - 2 * RAND_PX, innen, schrift, links,
                          grau.width / grau.height if grau else 0)

    if passend:
        if quer:
            text = sum(groessen) + STUFEN_ABSTAND * sum(groessen[:-1])
            laenge_mm = _laenge_fuer(max(text, qr_px, links_h) + 2 * RAND_PX)
            h = lauf = mm_zu_px(laenge_mm)
        else:
            text = max(g * grau.width / grau.height if oben and i == 0 else grafik.breite(z, _schrift(g, schrift))
                       for i, (z, g) in enumerate(zip(zeilen, groessen)))
            laenge_mm = _laenge_fuer(x0 + text + RAND_PX)
            b = lauf = mm_zu_px(laenge_mm)
            x1 = b - RAND_PX

    farbig = bool(rot) or rahmen_rot
    bild = Image.new("RGB", (b, h), (255, 255, 255)) if farbig else Image.new("1", (b, h), 1)
    d = ImageDraw.Draw(bild)
    d.fontmode = "1"
    schwarz = (0, 0, 0) if farbig else 0
    if qr_text:
        import qrcode
        q = qrcode.make(qr_text, border=1).convert("1").resize((qr_px, qr_px), Image.NEAREST)
        bild.paste(q.convert(bild.mode), (qr_x, (h - qr_px) // 2))
    if links_b:
        bild.paste(grafik.schwarzweiss(grau, links_b, links_h).convert(bild.mode), (links_x, (h - links_h) // 2))
    y = (h - sum(groessen) - STUFEN_ABSTAND * sum(groessen[:-1])) / 2
    mitte = (x0 + x1) / 2
    bildmitte = mitte
    if links:
        mitte -= max(grafik.breite(z, _schrift(g, schrift)) for z, g in zip(zeilen, groessen)) / 2
    for i, (z, g) in enumerate(zip(zeilen, groessen)):
        if oben and i == 0:
            bb = max(1, int(g * grau.width / grau.height))
            bild.paste(grafik.schwarzweiss(grau, bb, g).convert(bild.mode), (int(bildmitte - bb / 2), int(y)))
        else:
            grafik.zeichne(d, (mitte, y + g / 2), z, _schrift(g, schrift), ROT if i in rot else schwarz, "lm" if links else "mm")
        y += g * (1 + STUFEN_ABSTAND)
    if (rahmen or rahmen_rot) and not kreis:
        d.rectangle((3, 3, b - 4, h - 4), outline=ROT if rahmen_rot else schwarz, width=4)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    bild.save(ziel)
    (bild if quer else bild.rotate(90, expand=True)).save(druckdatei(ziel))
    if oben:
        groessen, voll = groessen[1:], [i - 1 for i in voll]
    return Layout(rolle, lauf, min(groessen, default=0), float(laenge_mm), qr_px, quer, tuple(groessen), tuple(voll))


def druckdatei(vorschau: Path) -> Path:
    return vorschau.with_name(vorschau.stem + "-druck.png")


def cups_optionen_etikett(medium: Medium, lay: Layout) -> list[str]:
    """lp-Optionen fuer den Etikettendruck: Seitengroesse = Rolle, Schnitt nach dem Auftrag."""
    laenge = lay.laenge_mm if medium.endlos else medium.laenge_mm
    return ["-o", f"PageSize=Custom.{medium.breite_mm:g}x{laenge:g}mm",
            "-o", "fit-to-page", "-o", "CutMedia=EndOfJob"]


def cups_optionen_dokument(farbe: bool, duplex: bool, seiten: str | None, kopien: int) -> list[str]:
    if kopien < 1 or kopien > 50:
        raise ValueError("kopien muss zwischen 1 und 50 liegen.")
    opt = ["-n", str(kopien),
           "-o", "print-color-mode=" + ("color" if farbe else "monochrome"),
           "-o", "sides=" + ("two-sided-long-edge" if duplex else "one-sided")]
    if seiten:
        if not re.fullmatch(r"\d+(-\d+)?(,\d+(-\d+)?)*", seiten.replace(" ", "")):
            raise ValueError(f"Seitenbereich nicht lesbar: {seiten!r} (Beispiel: '1-3,5').")
        opt += ["-o", "page-ranges=" + seiten.replace(" ", "")]
    return opt


# ── Umfangsgrenze für Dokumentdruck ─────────────────────────────────────────
# Ohne Grenze könnte ein einzelner (z. B. per Prompt-Injection ausgelöster) Aufruf
# ein langes PDF × 50 drucken. Über der Grenze braucht es eine ausdrückliche Bestätigung.
MAX_SEITEN_OHNE_BESTAETIGUNG = 20


def seiten_im_bereich(seiten: str | None, gesamt: int) -> int:
    """Anzahl der Seiten, die ein Bereich wie '1-3,5' aus einem Dokument mit `gesamt` Seiten druckt."""
    if gesamt < 0:
        raise ValueError("Seitenzahl negativ.")
    if not seiten:
        return gesamt
    gewaehlt: set[int] = set()
    for teil in seiten.replace(" ", "").split(","):
        a, _, b = teil.partition("-")
        von, bis = int(a), int(b) if b else int(a)
        if von > bis:
            von, bis = bis, von
        gewaehlt.update(n for n in range(von, bis + 1) if 1 <= n <= gesamt)
    return len(gewaehlt)


def pruefe_umfang(seiten_gesamt: int, seiten: str | None, kopien: int, bestaetigt: bool,
                  grenze: int = MAX_SEITEN_OHNE_BESTAETIGUNG) -> int:
    """Gibt die Zahl der Druckseiten zurück; wirft ValueError, wenn sie die Grenze ohne Bestätigung übersteigt."""
    umfang = seiten_im_bereich(seiten, seiten_gesamt) * kopien
    if umfang > grenze and not bestaetigt:
        raise ValueError(
            f"Großer Druckauftrag: {umfang} Seiten ({seiten_im_bereich(seiten, seiten_gesamt)} Seiten × {kopien} "
            f"Kopien), Grenze ohne Bestätigung {grenze}. Erst den Nutzer fragen, dann mit bestaetigt=True erneut aufrufen.")
    return umfang
