"""Reine Logik ohne Geraetezugriff: Medium aus IPP lesen, Etikett layouten und rendern.

Alles hier ist ohne Drucker testbar. Der Geraetezugriff liegt in ipp.py und cups.py.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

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
        breiten = [d.textlength(z, font=f) for z in zeilen]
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
    if not 10 <= laenge_mm <= 100:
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
        if block_h <= nutz_h and max(probe.textlength(z, font=f) for z in zeilen) <= nutz_b:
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
        d.text((mitte_x, y + lay.schriftgroesse / 2), z, font=f, fill=0, anchor="mm")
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
        d.text((mitte_x, y + g / 2), z, font=f, fill=ROT if i in rot else schwarz, anchor="mm")
        y += g * (1 + ZEILENABSTAND)
    if rahmen or rahmen_rot:
        d.rectangle((3, 3, lay.breite_px - 4, lay.laenge_px - 4), outline=ROT if rahmen_rot else schwarz, width=4)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    bild.save(ziel)
    bild.save(druckdatei(ziel))
    return lay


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
