"""Niimbot per USB: Pakete, RFID der Rolle, Zeilenkodierung, Layout. Ohne Gerät.

Die Bytefolgen stammen aus dem echten B2 Pro (21.12.2026), nicht aus selbst erdachten Beispielen.
"""
import io
from pathlib import Path

import pytest
from PIL import Image

from drucker_mcp import logik, niimbot, server

# RFID-Antwort der Rot/Schwarz-Rolle, am B2 Pro gelesen
RFID_ROT = bytes.fromhex("881d3853291f1080" "09" + b"121725091".hex() + "10" + b"PZ1I824702000616".hex()
                         + "014a0001020113")


def test_paket_wie_am_geraet():
    # RFID-Abfrage, so an den B2 Pro geschickt und beantwortet
    assert niimbot.paket(0x1A, b"\x01") == bytes.fromhex("5555 1a 01 01 1a aaaa")


def test_pakete_lesen_rundweg_und_kaputte_pruefsumme():
    gut = niimbot.paket(0x1B, RFID_ROT)
    kaputt = bytearray(niimbot.paket(0x31, b"\x01"))
    kaputt[-3] ^= 0xFF
    puffer = bytearray(b"\x00\x13" + bytes(kaputt) + gut)
    assert niimbot.pakete_lesen(puffer) == [(0x1B, RFID_ROT)]   # das kaputte fällt raus, das gute kommt an


def test_pakete_lesen_wartet_auf_rest():
    p = niimbot.paket(0x14, b"\x01\x00")
    puffer = bytearray(p[:5])
    assert niimbot.pakete_lesen(puffer) == []
    puffer.extend(p[5:])
    assert niimbot.pakete_lesen(puffer) == [(0x14, b"\x01\x00")]


def test_rfid_der_rot_rolle():
    r = niimbot.rolle_aus_rfid(RFID_ROT)
    assert (r.barcode, r.serie, r.gesamt, r.verbraucht, r.art) == ("121725091", "PZ1I824702000616", 330, 1, 2)


@pytest.mark.parametrize("daten", [b"", b"\x00" * 20, RFID_ROT[:12], RFID_ROT[:-4]])
def test_rfid_ohne_rolle_oder_abgeschnitten_wird_rot(daten):
    with pytest.raises(ValueError):
        niimbot.rolle_aus_rfid(daten)


def test_unbekannte_rolle_bricht_ab(monkeypatch):
    monkeypatch.delenv("DRUCKER_NIIMBOT_ROLLEN", raising=False)
    fremd = niimbot.Rolle("99999999", "X", 100, 0, 1)
    with pytest.raises(ValueError, match="99999999"):
        niimbot.format_der_rolle(fremd)
    monkeypatch.setenv("DRUCKER_NIIMBOT_ROLLEN", '{"99999999": "40x30 rot"}')
    assert niimbot.format_der_rolle(fremd) == (40, 30, True)


def _bild(pixel: dict[int, tuple[int, int, int]], breite=16) -> Image.Image:
    img = Image.new("RGB", (breite, 1), (255, 255, 255))
    for x, f in pixel.items():
        img.putpixel((x, 0), f)
    return img


def test_zeile_gemischt_maske_und_farbbytes():
    # Pixel 0 schwarz, Pixel 9 rot -> Maske 80 40, rot nur im zweiten Maskenbyte
    (k, r), = niimbot.zeilen_bits(_bild({0: (0, 0, 0), 9: (255, 0, 0)}))
    assert (k, r) == (b"\x80\x00", b"\x00\x40")
    assert niimbot.zeile_zweifarbig(7, k, r) == bytes.fromhex("03 0007 01 8040 00 40")


def test_zeile_nur_rot_nur_schwarz_leer():
    (k, r), = niimbot.zeilen_bits(_bild({3: (230, 10, 10)}))
    assert niimbot.zeile_zweifarbig(1, k, r) == bytes.fromhex("01 85 0001 01 1000")
    (k, r), = niimbot.zeilen_bits(_bild({3: (0, 0, 0)}))
    assert niimbot.zeile_zweifarbig(1, k, r) == bytes.fromhex("02 85 0001 01 1000")
    (k, r), = niimbot.zeilen_bits(_bild({}))
    assert niimbot.zeile_zweifarbig(1, k, r) == bytes.fromhex("00 84 0001 01")


def test_einfarbig_wie_am_geraet():
    assert niimbot.zeile_einfarbig(2, b"\xff\x00") == (0x85, bytes.fromhex("0002 000000 01 ff00"))


def test_grau_wird_nicht_gedruckt():
    # helles Grau ist weder schwarz noch rot: sonst druckt Kantenglättung als Schmutz
    (k, r), = niimbot.zeilen_bits(_bild({0: (200, 200, 200), 1: (230, 160, 160)}))
    assert not any(k) and not any(r)


WEISS = server._niimbot_medium(niimbot.Rolle("10262260", "S", 230, 0, 1))
ROTROLLE = server._niimbot_medium(niimbot.Rolle("121725091", "S", 330, 0, 2))


def test_medium_50x30_mit_rand():
    assert logik.mm_zu_px(WEISS.breite_mm) == 560
    assert logik.mm_zu_px(WEISS.laenge_mm) == 354 - 36
    assert not WEISS.zweifarbig and ROTROLLE.zweifarbig


def test_druckbild_rahmen_liegt_im_rand(tmp_path: Path):
    ziel = tmp_path / "e.png"
    logik.rendern(["Gewindeeinsätze", "M3"], WEISS, ziel, laenge_mm=WEISS.laenge_mm, quer=True, rahmen=True)
    with Image.open(ziel) as e:
        bild = niimbot.druckbild(e, 30)
    assert bild.size == (560, 354)
    zeilen = niimbot.zeilen_bits(bild)
    belegt = [y for y, (k, r) in enumerate(zeilen) if any(k) or any(r)]
    # 1 mm (12 px) oben und 2 mm (24 px) unten bleiben frei: der B2 Pro druckt die
    # letzten ~1,4 mm nicht (am Gerät gemessen 21.12.2026). Der Rahmen beginnt direkt danach.
    assert belegt[0] >= 12 and belegt[-1] <= 354 - 24
    assert belegt[0] <= 16 and belegt[-1] >= 354 - 29


def test_rot_auf_rot_rolle(tmp_path: Path):
    ziel = tmp_path / "r.png"
    logik.rendern(["Ferment", "{datum}"], ROTROLLE, ziel, laenge_mm=ROTROLLE.laenge_mm, quer=True,
                  rote_zeilen=[2], rahmen_rot=True)
    with Image.open(ziel) as e:
        zeilen = niimbot.zeilen_bits(e)
    assert any(any(k) for k, _ in zeilen) and any(any(r) for _, r in zeilen)


def test_rot_auf_weisser_rolle_wird_abgelehnt(tmp_path: Path):
    with pytest.raises(ValueError, match="Rot/Schwarz"):
        logik.rendern(["X"], WEISS, tmp_path / "x.png", laenge_mm=WEISS.laenge_mm, quer=True, rote_zeilen=[1])


def test_rote_zeile_ausserhalb_wird_abgelehnt(tmp_path: Path):
    with pytest.raises(ValueError, match="gibt es nicht"):
        logik.rendern(["X"], ROTROLLE, tmp_path / "x.png", laenge_mm=ROTROLLE.laenge_mm, quer=True, rote_zeilen=[2])


def test_ohne_rot_bleibt_alles_schwarz(tmp_path: Path):
    ziel = tmp_path / "s.png"
    logik.rendern(["Nur schwarz"], ROTROLLE, ziel, laenge_mm=ROTROLLE.laenge_mm, quer=True, rahmen=True)
    with Image.open(ziel) as e:
        assert not niimbot.hat_rot(e)


def test_gemischt_farbbytes_nur_fuer_belegte_maskenbytes():
    # leeres Maskenbyte in der Mitte bekommt KEIN Farbbyte (niimbluelib), sonst verrutscht die Farbe
    (k, r), = niimbot.zeilen_bits(_bild({0: (0, 0, 0), 17: (255, 0, 0)}, breite=24))
    assert niimbot.zeile_zweifarbig(0, k, r) == bytes.fromhex("03 0000 01 800040 00 40")


# ── Niimbot über den HTTP-Dienst (DRUCKER_NIIMBOT_URL) ─────────────────────────

def test_netz_rolle_kommt_vom_dienst_nicht_vom_usb(monkeypatch):
    monkeypatch.setenv("DRUCKER_NIIMBOT_URL", "https://niimbot.example/")
    monkeypatch.setattr(server, "_http_json", lambda req, wer="": {
        "barcode": "121725091", "serie": "S", "gesamt": 330, "verbraucht": 4, "art": 2, "text": "x"})
    monkeypatch.setattr(niimbot, "Verbindung", lambda *a, **k: (_ for _ in ()).throw(AssertionError("USB benutzt")))
    medium = server._medium_fuer("niimbot")
    assert medium.zweifarbig and medium.roh == "niimbot:121725091"


def test_netz_druck_schickt_barcode_farbe_kopien_token_und_druckbild(monkeypatch, tmp_path: Path):
    gesendet = {}

    def fake_post(url, daten, token, wer=""):
        gesendet.update(url=url, token=token, bild=Image.open(io.BytesIO(daten)).size)
        return {"gedruckt": 2}

    monkeypatch.setenv("DRUCKER_NIIMBOT_URL", "https://niimbot.example")
    monkeypatch.setenv("DRUCKER_NIIMBOT_TOKEN", "geheim")
    monkeypatch.setattr(server, "_niimbot_rolle", lambda: niimbot.Rolle("121725091", "S", 330, 4, 2))
    monkeypatch.setattr(server, "_http_post", fake_post)
    monkeypatch.setattr(niimbot, "Verbindung", lambda *a, **k: (_ for _ in ()).throw(AssertionError("USB benutzt")))
    monkeypatch.setattr(server, "AUSGABE", tmp_path)
    antwort = server.etikett_drucken(["Test", "{datum}"], drucker="niimbot", rote_zeilen=[2], kopien=2)
    assert "Netz" in antwort and "2×" in antwort
    assert gesendet["url"] == "https://niimbot.example/print?barcode=121725091&zweifarbig=1&kopien=2"
    assert gesendet["token"] == "geheim"
    assert gesendet["bild"] == (560, 354)   # volles Druckbild inkl. Rand, nicht das Nutzfeld


# ── Runde Rolle (Ø 34 mm) ──────────────────────────────────────────────────────

RUND = niimbot.Rolle("6978642801061", "S", 246, 0, 1)


def test_runde_rolle_text_im_quadrat_im_kreis():
    m = server._niimbot_medium(RUND)
    assert m.zweifarbig and "rund" in m.text()
    assert 20 < m.breite_mm < 21.3 and m.breite_mm == m.laenge_mm   # (34 − 4) / √2 ≈ 21,2 mm


def test_runde_rolle_kreis_mittig_mit_2mm_rand(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(server, "_niimbot_rolle", lambda: RUND)
    monkeypatch.setattr(server, "AUSGABE", tmp_path)
    _, _, ziel = server._vorschau(["Test", "{datum}"], None, None, False, "mittel", drucker="niimbot",
                                  rote_zeilen=[2], rahmen_rot=True)
    bild = Image.open(logik.druckdatei(ziel)).convert("RGB")
    assert bild.size == (560, 402)                       # Kopfbreite × 34 mm
    rot = [(x, y) for y in range(bild.height) for x in range(bild.width) if bild.getpixel((x, y)) == (255, 0, 0)]
    xs, ys = [p[0] for p in rot], [p[1] for p in rot]
    assert abs((min(xs) + max(xs)) / 2 - 280) <= 1       # Kreis mittig unter dem Kopf
    assert 22 <= min(ys) <= 26 and 22 <= 401 - max(ys) <= 26   # 2 mm Rand oben und unten (≈ 24 px)
    assert max(xs) - min(xs) == max(ys) - min(ys)        # wirklich ein Kreis


def test_runde_rolle_ohne_rahmen_kein_kreis(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(server, "_niimbot_rolle", lambda: RUND)
    monkeypatch.setattr(server, "AUSGABE", tmp_path)
    _, _, ziel = server._vorschau(["Test"], None, None, False, "mittel", drucker="niimbot")
    bild = Image.open(logik.druckdatei(ziel)).convert("RGB")
    assert bild.getpixel((280, 24)) == (255, 255, 255) and bild.getpixel((280, 26)) == (255, 255, 255)


def test_schmale_eckige_rolle_mittig_unter_dem_kopf(monkeypatch, tmp_path):
    monkeypatch.setenv("DRUCKER_NIIMBOT_ROLLEN", '{"999": "40x30", "998": "15x30"}')
    monkeypatch.setattr(server, "_niimbot_rolle", lambda: niimbot.Rolle("999", "S", 1, 0, 1))
    monkeypatch.setattr(server, "AUSGABE", tmp_path)
    _, _, ziel = server._vorschau(["Test"], None, None, True, "gross", drucker="niimbot")
    bild = Image.open(logik.druckdatei(ziel)).convert("L")
    assert bild.size == (560, 354)                 # Kopfbreite × 30 mm
    x0, y0, x1, y1 = bild.point(lambda p: 255 if p < 128 else 0).getbbox()
    assert abs((x0 + x1) / 2 - 280) <= 1 and x1 - x0 < 40 / 25.4 * 300 - 12 and y0 >= 12 and y1 <= 354 - 24
    assert Image.open(ziel).width < 480            # Vorschau zeigt nur das Etikett
    with pytest.raises(ValueError, match="15 mm"):
        server._niimbot_medium(niimbot.Rolle("998", "S", 1, 0, 1))


def test_neue_rolle_anlegen_und_wiederfinden(tmp_path):
    neu = niimbot.Rolle("777", "S", 1, 0, 1)
    with pytest.raises(niimbot.UnbekannteRolle, match="777"):
        server._niimbot_medium(neu)
    niimbot.rolle_anlegen("777", 40, 99, True, True)
    assert niimbot.format_der_rolle(neu) == (40, 40, True) and niimbot.ist_rund("777")
    niimbot.rolle_anlegen("776", 50, 80, False, False)
    niimbot.rolle_anlegen("777", 30, 20, False, False)   # korrigieren
    assert niimbot.format_der_rolle(neu) == (30, 20, False) and not niimbot.ist_rund("777")
    assert set(niimbot.rollen_aus_datei()) == {"776", "777"}


@pytest.mark.parametrize("werte", [("", 50, 30), ("abc", 50, 30), ("5", 60, 30), ("5", 10, 30), ("5", 50, 5), ("5", 50, 200), ("10262260", 40, 30)])
def test_unsinnige_rolle_wird_nicht_gespeichert(werte):
    with pytest.raises(ValueError):
        niimbot.rolle_anlegen(*werte, False, False)
    assert not niimbot.rollen_datei().exists()


def test_beschaedigte_rollendatei_wird_gemeldet_und_nicht_ueberschrieben():
    p = niimbot.rollen_datei()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{kaputt")
    with pytest.raises(ValueError, match="beschädigt"):
        niimbot.rolle_anlegen("5", 50, 30, False, False)
    assert p.read_text() == "{kaputt"


# ── Kopien: EIN Auftrag, der Drucker zählt (Anlass 21.12.2026: 2. Auftrag → 0x03 ohne Antwort) ──

def test_kopien_ein_auftrag_mit_anzahl_im_printstart_und_pagesize(monkeypatch):
    fragen, status = [], iter([b"\x00\x01", b"\x00\x02", b"\x00\x03"])

    class S:
        def write(self, b): pass

    def fake_frage(self, cmd, daten, erwartet, warte=1.0):
        fragen.append((cmd, daten))
        return next(status) + b"\x00\x00" if cmd == 0xA3 else b"\x01"

    monkeypatch.setattr(niimbot.Verbindung, "frage", fake_frage)
    monkeypatch.setattr(niimbot.time, "sleep", lambda s: None)
    v = niimbot.Verbindung.__new__(niimbot.Verbindung)
    v._s = S()
    v.drucken(Image.new("1", (560, 354), 1), niimbot.Rolle("x", "S", 1, 0, 1), zweifarbig=False, kopien=3)
    cmds = [c for c, _ in fragen]
    assert cmds.count(0x01) == 1 and cmds.count(0xF3) == 1      # ein Auftrag, nicht drei
    assert dict(fragen)[0x01][:2] == b"\x00\x03"               # PrintStart: 3 Seiten
    assert dict(fragen)[0x13][-2:] == b"\x00\x03"              # SetPageSize: 3 Kopien
    assert cmds.count(0xA3) == 3                                 # wartet, bis 3 gedruckt sind


LEUCHTEND = niimbot.Rolle("052325254", "S", 200, 0, 1)


def _kasten(bild, x0, x1):
    b = bild.convert("L").crop((x0, 0, x1, bild.height)).point(lambda p: 255 if p < 128 else 0).getbbox()
    return b and (b[0] + x0, b[1], b[2] + x0, b[3])


def test_zweispaltig_beide_rahmen_liegen_auf_ihrem_etikett(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "_niimbot_rolle", lambda: LEUCHTEND)
    monkeypatch.setattr(server, "AUSGABE", tmp_path)
    _, _, ziel = server._vorschau(["Flur"], None, None, True, "gross", drucker="niimbot")
    bild = Image.open(logik.druckdatei(ziel))
    assert bild.size == (560, 413)                       # Kopfbreite × 35 mm
    px = 300 / 25.4
    for (x0, y0, x1, y1), a, e in ((_kasten(bild, 0, 280), 280 - 14 * px, 280 - px),
                                   (_kasten(bild, 280, 560), 280 + px, 280 + 14 * px)):
        assert a + 6 <= x0 and x1 <= e - 6 and x1 - x0 > 9 * px     # im 13-mm-Etikett, nicht in der Luecke
        assert y0 >= 12 and y1 <= 413 - 24 and y1 - y0 > 28 * px    # lange Seite entlang der Rolle
    v = Image.open(ziel)
    assert v.width == 413 and v.height < v.width         # Vorschau lesbar im Querformat


def test_zweispaltig_rechts_eigener_text(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "_niimbot_rolle", lambda: LEUCHTEND)
    monkeypatch.setattr(server, "AUSGABE", tmp_path)

    def haelften(*a, **k):
        *_, z = server._vorschau(*a, drucker="niimbot", **k)
        b = Image.open(logik.druckdatei(z)).convert("L")
        return b.crop((0, 0, 280, 413)).tobytes(), b.crop((280, 0, 560, 413)).tobytes()
    flur, bad = haelften(["Flur"], None, None, False, "gross"), haelften(["Bad"], None, None, False, "gross")
    beide = haelften(["Flur"], None, None, False, "gross", zeilen_rechts=["Bad"])
    assert beide == (flur[0], bad[1]) and flur[1] != bad[1]


def test_zeilen_rechts_auf_einspaltiger_rolle_wird_abgelehnt(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "_niimbot_rolle", lambda: RUND)
    monkeypatch.setattr(server, "AUSGABE", tmp_path)
    with pytest.raises(ValueError, match="je Vorschub"):
        server._vorschau(["A"], None, None, False, "mittel", drucker="niimbot", zeilen_rechts=["B"])


KLAR = niimbot.Rolle("052325255", "S", 552, 0, 5)


def test_gestapelt_jeder_rahmen_mittig_auf_seiner_haelfte(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "_niimbot_rolle", lambda: KLAR)
    monkeypatch.setattr(server, "AUSGABE", tmp_path)
    _, _, ziel = server._vorschau(["Flur"], None, None, True, "gross", drucker="niimbot")
    bild = Image.open(logik.druckdatei(ziel)).convert("L")
    assert bild.size == (560, 354)                       # ein Vorschub = 2 × 15 mm
    for oben in (0, 177):
        x0, y0, x1, y1 = bild.crop((0, oben, 560, oben + 177)).point(lambda p: 255 if p < 128 else 0).getbbox()
        assert y0 >= 23 and 177 - y1 >= 23 and abs(y0 - (177 - y1)) <= 2 and abs((x0 + x1) / 2 - 280) <= 1


def test_gestapelt_unten_eigener_text(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "_niimbot_rolle", lambda: KLAR)
    monkeypatch.setattr(server, "AUSGABE", tmp_path)

    def haelften(*a, **k):
        *_, z = server._vorschau(*a, drucker="niimbot", **k)
        b = Image.open(logik.druckdatei(z)).convert("L")
        return b.crop((0, 0, 560, 177)).tobytes(), b.crop((0, 177, 560, 354)).tobytes()
    flur, bad = haelften(["Flur"], None, None, False, "gross"), haelften(["Bad"], None, None, False, "gross")
    assert haelften(["Flur"], None, None, False, "gross", zeilen_rechts=["Bad"]) == (flur[0], bad[1]) and flur[1] != bad[1]


BLOCK = niimbot.Rolle("052325253", "S", 1980, 0, 1)


def _block(monkeypatch, tmp_path, *a, **k):
    monkeypatch.setattr(server, "_niimbot_rolle", lambda: BLOCK)
    monkeypatch.setattr(server, "AUSGABE", tmp_path)
    *_, z = server._vorschau(*a, drucker="niimbot", **k)
    return Image.open(logik.druckdatei(z)).convert("L")


def test_raster_rahmen_mittig_in_jedem_der_sechs_felder(monkeypatch, tmp_path):
    bild = _block(monkeypatch, tmp_path, ["K1"], None, None, True, "gross")
    schwarz = bild.point(lambda p: 255 if p < 128 else 0).getbbox()
    assert schwarz[1] == 5 and schwarz[3] - schwarz[1] == 266            # Druckbild 3 px hoch gesetzt, nichts abgeschnitten
    bild = niimbot.versetzt(bild, niimbot.RASTER_HOCH_PX)
    ecken = niimbot.raster_ecken("052325253")
    assert len(ecken) == 6 and bild.size == (560, 283)          # Block 30 × 24 mm
    assert (ecken[0][0], ecken[-1][2]) == (103, 457)
    for e in ecken:
        x0, y0, x1, y1 = bild.crop(e).point(lambda p: 255 if p < 128 else 0).getbbox()
        b, h = e[2] - e[0], e[3] - e[1]
        assert min(x0, b - x1, y0, h - y1) >= 8                 # Rahmen gut 0,7 mm vom Rand
        assert abs(x0 - (b - x1)) <= 2 and abs(y0 - (h - y1)) <= 2


def test_raster_texte_landen_im_richtigen_feld(monkeypatch, tmp_path):
    def felder(*a, **k):
        b = _block(monkeypatch, tmp_path, *a, None, None, False, "gross", **k)
        b = niimbot.versetzt(b, niimbot.RASTER_HOCH_PX)
        return [b.crop(e).tobytes() for e in niimbot.raster_ecken("052325253")]
    a, b, c = felder(["A"]), felder(["B"]), felder(["C"])
    assert felder(["A"], zeilen_rechts=["B", "C"]) == [a[0], b[1], c[2], *a[3:]]
    assert a[1] != b[1]
    with pytest.raises(ValueError, match="Zu viele Texte"):
        felder(["A"], zeilen_rechts=list("BCDEFG"))
