"""Symbole (Emojis) in Textzeilen und eigene Bilder, beides als reines Schwarz/Weiss fuer Etikettendrucker.

Emojis kommen aus Noto Emoji (einfarbig, SIL Open Font License, liegt bei). Die Farb-Emojis des Systems taugen nicht:
Etikettendrucker kennen keine Graustufen.
"""
from __future__ import annotations

import base64
import binascii
import io
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

EMOJI_SCHRIFT = Path(__file__).parent / "schrift" / "NotoEmoji.ttf"
ERSATZ = ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/System/Library/Fonts/Apple Symbols.ttf",
          "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")   # ★ ✓ und aehnliche, die Noto Emoji nicht hat
MAX_BILD_BYTES = 25_000_000
BILD_KANTE = 600         # px, reicht bei 300 dpi fuer 50 mm
UNSICHTBAR = re.compile("[\ufe0e\ufe0f\u200d\U0001F3FB-\U0001F3FF]")   # Varianten, Verbinder, Hauttoene
SYMBOL = re.compile("[\u2190-\u21ff\u2300-\u23ff\u2460-\u2bff\u3030\u303d\u3297\u3299\U0001F000-\U0001FAFF]")


@lru_cache(maxsize=64)
def _emoji(groesse: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(EMOJI_SCHRIFT), groesse)
    f.set_variation_by_axes([700])   # kraeftige Linien, duenne brechen beim Drucken weg
    return f


@lru_cache(maxsize=1024)
def _hat(pfad: str, zeichen: str) -> bool:
    """Hat die Schrift dieses Zeichen? (Sonst zeichnet sie ihr Ersatzkaestchen.)"""
    f = ImageFont.truetype(pfad, 40)
    return bytes(f.getmask(zeichen)) != bytes(f.getmask("\U0010FFFE"))


def _quelle(zeichen: str, schrift: ImageFont.FreeTypeFont) -> str | None:
    """Schriftdatei fuer ein Zeichen; None = die normale Textschrift."""
    if not SYMBOL.match(zeichen):
        return None
    if _hat(str(EMOJI_SCHRIFT), zeichen):
        return str(EMOJI_SCHRIFT)
    text = getattr(schrift, "path", None)
    if not isinstance(text, str) or _hat(text, zeichen):
        return None
    for p in ERSATZ:
        if Path(p).is_file() and _hat(p, zeichen):
            return p
    raise ValueError(f"Das Zeichen „{zeichen}“ gibt es in keiner Druckschrift. Bitte ein anderes nehmen.")


def teile(zeile: str, schrift: ImageFont.FreeTypeFont) -> list[tuple[ImageFont.FreeTypeFont, bool, str]]:
    """Zeile in Stuecke zerlegen: (schrift, ist_symbol, text). Zeichen, die niemand drucken kann -> ValueError."""
    aus: list[tuple[str | None, str]] = []
    for z in UNSICHTBAR.sub("", zeile):
        q = _quelle(z, schrift)
        if aus and aus[-1][0] == q:
            aus[-1] = (q, aus[-1][1] + z)
        else:
            aus.append((q, z))
    g = int(schrift.size)
    wahl = lambda q: schrift if q is None else _emoji(g) if q == str(EMOJI_SCHRIFT) else ImageFont.truetype(q, g)
    return [(wahl(q), q is not None, t) for q, t in aus]


def breite(zeile: str, schrift: ImageFont.FreeTypeFont) -> float:
    return sum(f.getlength(t) for f, _, t in teile(zeile, schrift))


def zeichne(d: ImageDraw.ImageDraw, xy: tuple[float, float], zeile: str, schrift: ImageFont.FreeTypeFont, fill,
            anchor: str = "mm") -> None:
    """Wie d.text() mit anchor 'mm' oder 'lm', Symbole werden senkrecht auf die Zeilenmitte gesetzt."""
    stuecke = teile(zeile, schrift)
    if not any(symbol for _, symbol, _ in stuecke):
        d.text(xy, "".join(t for _, _, t in stuecke), font=schrift, fill=fill, anchor=anchor)
        return
    x, y = xy
    if anchor == "mm":
        x -= sum(f.getlength(t) for f, _, t in stuecke) / 2
    for f, symbol, t in stuecke:
        if symbol:
            _, oben, _, unten = f.getbbox(t, anchor="ls")
            d.text((x, y - (oben + unten) / 2), t, font=f, fill=fill, anchor="ls")
        else:
            d.text((x, y), t, font=f, fill=fill, anchor="lm")
        x += f.getlength(t)


# ── Einzelnes Symbol oder Bild, formatfuellend ────────────────────────────────
def einzelsymbol(zeilen: list[str]) -> str | None:
    """Das Zeichen, wenn das Etikett aus genau einem Symbol besteht."""
    if len(zeilen) != 1:
        return None
    z = UNSICHTBAR.sub("", zeilen[0].strip())
    return z if len(z) == 1 and SYMBOL.match(z) else None


@lru_cache(maxsize=256)
def umriss(zeichen: str, schrift: ImageFont.FreeTypeFont) -> tuple[tuple[float, float], ...]:
    """Aeussere Punkte eines Symbols, bezogen auf Schriftgroesse 1 und die Stelle, an der zeichne() es mittig setzt."""
    n = 100
    pfad = _quelle(zeichen, schrift)
    f = _emoji(n) if pfad == str(EMOJI_SCHRIFT) else ImageFont.truetype(pfad or schrift.path, n)
    maske = Image.new("L", (3 * n, 3 * n), 0)
    d = ImageDraw.Draw(maske)
    d.fontmode = "1"
    zeichne(d, (1.5 * n, 1.5 * n), zeichen, schrift.font_variant(size=n), 255)
    px, punkte = maske.load(), []
    for y in range(3 * n):
        zeile = [x for x in range(3 * n) if px[x, y]]
        if zeile:
            punkte += [(x / n - 1.5, yy / n - 1.5) for x in (zeile[0] - 1, zeile[-1] + 2) for yy in (y - 1, y + 2)]
    return tuple(punkte)


def umkreis(maske: Image.Image) -> tuple[float, float, float]:
    """(x, y, radius) des kleinsten Kreises um alle gesetzten Pixel einer L-Maske (Badoiu-Clarkson)."""
    px, punkte = maske.load(), []
    for y in range(maske.height):
        zeile = [x for x in range(maske.width) if px[x, y]]
        if zeile:   # nur die aeusseren Pixel zaehlen, mit ihren Ecken
            punkte += [(zeile[0], y), (zeile[0], y + 1), (zeile[-1] + 1, y), (zeile[-1] + 1, y + 1)]
    if not punkte:
        raise ValueError("Auf dem Bild ist nichts zu sehen.")
    x, y = sum(p[0] for p in punkte) / len(punkte), sum(p[1] for p in punkte) / len(punkte)
    weit = lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2
    for i in range(1, 400):
        fx, fy = max(punkte, key=weit)
        x, y = x + (fx - x) / (i + 1), y + (fy - y) / (i + 1)
    return x, y, max(map(weit, punkte)) ** 0.5


def _einpassen(maske: Image.Image, platz: tuple[int, int], kreis: int | None) -> tuple[float, float, float]:
    """(faktor, x, y): Vergroesserung und der Punkt der Maske, der in die Etikettmitte gehoert."""
    if kreis:
        x, y, r = umkreis(maske)
        return (kreis / 2 - 1.5) / r, x, y
    return min(platz[0] / maske.width, platz[1] / maske.height), maske.width / 2, maske.height / 2


def symbol_fuellend(d: ImageDraw.ImageDraw, mitte: tuple[float, float], zeichen: str, schrift: ImageFont.FreeTypeFont,
                    platz: tuple[int, int], kreis: int | None, anteil: float, fill) -> int:
    """Ein Symbol so gross, dass seine sichtbare Form den Platz fuellt (nicht der Kasten der Schrift). -> Schriftgroesse"""
    pfad = _quelle(zeichen, schrift) or schrift.path
    lade_schrift = lambda g: _emoji(g) if pfad == str(EMOJI_SCHRIFT) else ImageFont.truetype(pfad, g)
    probe = 200
    f = lade_schrift(probe)
    l, o, r, u = f.getbbox(zeichen, anchor="ls")
    maske = Image.new("L", (r - l, u - o), 0)
    ImageDraw.Draw(maske).text((-l, -o), zeichen, font=f, fill=255, anchor="ls")
    kasten = maske.getbbox()
    maske = maske.crop(kasten)
    faktor, mx, my = _einpassen(maske, platz, kreis)
    faktor *= anteil
    g = int(probe * faktor)
    d.text((round(mitte[0] - (l + kasten[0] + mx) * faktor), round(mitte[1] - (o + kasten[1] + my) * faktor)), zeichen,
           font=lade_schrift(g), fill=fill, anchor="ls")
    return g


def bild_fuellend(grau: Image.Image, platz: tuple[int, int], kreis: int | None, groesse: str, anteil: float
                  ) -> tuple[Image.Image, float, float]:
    """Bild allein auf dem Etikett -> (schwarzweiss, x, y); x/y = Punkt, der in die Etikettmitte gehoert.
    Foto mit 'gross' auf rundem Etikett: fuellt den Kreis, die Ecken fallen weg. Zeichnungen bleiben immer ganz."""
    if kreis and groesse == "gross" and ist_foto(grau):
        rund = Image.new("L", (kreis * 4, kreis * 4), 0)
        ImageDraw.Draw(rund).ellipse((4, 4, kreis * 4 - 5, kreis * 4 - 5), fill=255)
        rund = rund.resize((kreis, kreis), Image.LANCZOS).point(lambda p: 255 if p > 250 else 0)
        sw = schwarzweiss(ImageOps.fit(grau, (kreis, kreis), Image.LANCZOS), kreis, kreis)
        return Image.composite(sw.convert("L"), Image.new("L", sw.size, 255), rund).convert("1"), kreis / 2, kreis / 2
    klein = grau.copy()
    klein.thumbnail((200, 200))
    faktor, x, y = _einpassen(klein.point(lambda p: 255 if p < 245 else 0), platz, kreis)
    faktor *= anteil * klein.width / grau.width
    b, h = max(1, int(grau.width * faktor)), max(1, int(grau.height * faktor))
    return schwarzweiss(grau, b, h), x * b / klein.width, y * h / klein.height


# ── Bilder ───────────────────────────────────────────────────────────────────
def _oeffne(roh: bytes) -> Image.Image:
    try:
        bild = Image.open(io.BytesIO(roh))
        bild.load()
        return bild
    except Exception:
        pass
    if shutil.which("sips"):   # macOS: HEIC vom iPhone, PDF, SVG
        with tempfile.TemporaryDirectory(prefix="etikett-bild-") as d:
            quelle, ziel = Path(d) / "a", Path(d) / "b.png"
            quelle.write_bytes(roh)
            subprocess.run(["sips", "-s", "format", "png", str(quelle), "--out", str(ziel)], capture_output=True, timeout=30)
            if ziel.is_file():
                bild = Image.open(ziel)
                bild.load()
                return bild
    raise ValueError("Das Bild lässt sich nicht lesen. Am besten PNG oder JPG nehmen.")


def lade(roh: bytes) -> Image.Image:
    """Beliebiges Bild -> Graustufen auf Weiss, aufrecht, leerer Rand weg, hoechstens BILD_KANTE px."""
    if not roh or len(roh) > MAX_BILD_BYTES:
        raise ValueError("Das Bild ist leer oder größer als 25 MB.")
    bild = ImageOps.exif_transpose(_oeffne(roh)).convert("RGBA")
    bild.thumbnail((BILD_KANTE * 2, BILD_KANTE * 2))
    grau = Image.alpha_composite(Image.new("RGBA", bild.size, "white"), bild).convert("L")
    kasten = grau.point(lambda p: 255 if p < 245 else 0).getbbox()
    if not kasten:
        raise ValueError("Auf dem Bild ist nichts zu sehen, es ist ganz weiß.")
    grau = grau.crop(kasten)
    grau.thumbnail((BILD_KANTE, BILD_KANTE))
    return grau


def als_text(bild: Image.Image) -> str:
    """Bild fuer App und Vorlagen: 16 Graustufen, PNG, base64."""
    puffer = io.BytesIO()
    ImageOps.posterize(bild, 4).point(lambda p: p * 255 // 240).save(puffer, "PNG", optimize=True)
    return base64.b64encode(puffer.getvalue()).decode()


def aus_text(b64: str) -> Image.Image:
    try:
        return lade(base64.b64decode(b64, validate=True))
    except binascii.Error:
        raise ValueError("Das Bild in dieser Vorlage ist beschädigt.") from None


def ist_foto(grau: Image.Image) -> bool:
    """Viele Mitteltoene = Foto (wird gerastert), sonst Zeichnung (harte Kanten)."""
    h = grau.histogram()
    return sum(h[50:206]) > 0.2 * sum(h)


def schwarzweiss(grau: Image.Image, b: int, h: int) -> Image.Image:
    foto = ist_foto(grau)
    klein = grau.resize((max(1, b), max(1, h)), Image.LANCZOS)
    if foto:
        return ImageOps.autocontrast(klein, cutoff=1).convert("1")
    return klein.point(lambda p: 255 if p > 150 else 0).convert("1", dither=Image.Dither.NONE)
