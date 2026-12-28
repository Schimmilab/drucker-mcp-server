"""App-Dienst: Muss-rot-Faelle zuerst. Kein Test spricht mit einem Drucker."""
import json
from datetime import date, datetime

import pytest

from drucker_mcp import app_dienst as ad
from drucker_mcp import logik, makros, server

ENDLOS = logik.Medium(38, None, "roll_current_38x0mm")
FEST = logik.medium_aus_brother_ql("62x29")


@pytest.fixture(autouse=True)
def geraete(monkeypatch):
    """Alle Druckwege sind Attrappen; gedruckt zaehlt mit."""
    gedruckt = []
    monkeypatch.setattr(server, "_etikett_queue", lambda: "Q")
    monkeypatch.setattr(server.cups, "drucken", lambda *a, **k: gedruckt.append(a) or "Q-1")
    monkeypatch.setattr(server, "_http_post", lambda *a, **k: gedruckt.append(a) or {"gedruckt": 1})
    monkeypatch.setattr(server, "_medium_fuer", lambda d: ENDLOS)
    ad._medien.clear()
    return gedruckt


def frage(**a):
    return ad.bearbeite(json.dumps({"id": 7, **a}))


E1 = {"zeilen": ["Sauerkraut", "", "2 % Salz"], "hoehe_mm": 20}


def test_rolle_gewechselt_druckt_nichts(geraete):
    r = frage(op="drucken", drucker="haupt", etikett=E1, kopien=1, roh="andere")
    assert not r["ok"] and "Nichts gedruckt" in r["fehler"] and geraete == []


def test_drucker_aus_druckt_nichts(geraete, monkeypatch):
    def aus(d): raise RuntimeError("nicht erreichbar")
    monkeypatch.setattr(server, "_medium_fuer", aus)
    ad._medien["haupt"] = ENDLOS
    assert not frage(op="drucken", drucker="haupt", etikett=E1, kopien=1, roh=ENDLOS.roh)["ok"] and geraete == []
    assert not frage(op="rolle", drucker="haupt")["ok"]
    assert "haupt" not in ad._medien   # keine veraltete Rolle


def test_rot_auf_schwarzer_rolle_druckt_nichts(geraete):
    r = frage(op="drucken", drucker="haupt", etikett={**E1, "rote_zeilen": [1]}, kopien=1, roh=ENDLOS.roh)
    assert not r["ok"] and "Rot" in r["fehler"] and geraete == []


@pytest.mark.parametrize("n", [0, 21, -1])
def test_anzahl_ausserhalb_druckt_nichts(geraete, n):
    assert not frage(op="drucken", drucker="haupt", etikett=E1, kopien=n, roh=ENDLOS.roh)["ok"] and geraete == []


def test_drucken_genau_die_anzahl(geraete):
    assert frage(op="drucken", drucker="haupt", etikett=E1, kopien=3, roh=ENDLOS.roh)["ok"] and len(geraete) == 3


def test_vorschau_und_vorlagen_drucken_nie(geraete, tmp_path, monkeypatch):
    f = tmp_path / "v.json"
    f.write_text(json.dumps({"vorlagen": [
        {"name": "A", "fuer": ["endlos"], "zeilen": ["Text {datum}"]}, {"name": "B", "fuer": ["rund"], "zeilen": ["x"]}]}))
    monkeypatch.setattr(ad, "_vorlagen_datei", f)
    assert frage(op="rolle", drucker="haupt")["daten"]["text"] == "38 mm endlos"
    assert frage(op="vorschau", drucker="haupt", etikett=E1)["daten"]["masse"] == "38 × 20 mm"
    assert [v["name"] for v in frage(op="vorlagen", drucker="haupt")["daten"]["vorlagen"]] == ["A"]
    assert geraete == []


def test_vorschau_liest_die_rolle_nicht_neu(monkeypatch):
    ad._medien["zweit"] = FEST
    monkeypatch.setattr(server, "_medium_fuer", lambda d: pytest.fail("Rolle neu gelesen"))
    assert frage(op="vorschau", drucker="zweit", etikett=E1)["ok"]


def test_leere_zeile_verschiebt_rot_nicht():
    assert ad.etikett({"zeilen": ["a", "", "b"], "rote_zeilen": [3]})["rote_zeilen"] == [2]


def test_platzhalter():
    assert makros.fuelle_aus("{datum} bis {datum+90}", date(2026, 12, 23)) == "23.12.26 bis 23.03.27"


def test_chat_behaelt_emoji_und_filtert_rot():
    d = {"antwort": "ok", "zeilen": ["Chili 🌶️"], "rote_zeilen": [1], "rahmen": False, "rahmen_rot": True,
         "qr": "", "anzahl": 99, "hoehe_mm": 22}
    r = ad.chat_ergebnis(d, ENDLOS)
    assert r["etikett"]["zeilen"] == ["Chili 🌶️"] and r["etikett"]["rote_zeilen"] == [] and r["anzahl"] == 20
    assert not r["etikett"]["rahmen_rot"]


def test_chat_ohne_werkzeuge(monkeypatch):
    ad._medien["haupt"] = ENDLOS
    gesehen = {}

    def lauf(b, **k):
        gesehen["b"] = b
        return type("R", (), {"stdout": json.dumps({"is_error": True, "result": "Limit"}), "stderr": ""})()
    monkeypatch.setattr(ad, "_claude", lambda: "claude")
    monkeypatch.setattr(ad.subprocess, "run", lauf)
    r = frage(op="chat", drucker="haupt", text="drucke", etikett=E1)
    b = gesehen["b"]
    assert not r["ok"] and "Limit" in r["fehler"]
    assert b[b.index("--tools") + 1] == "" and "--strict-mcp-config" in b and "--allowedTools" not in b


def test_unbekanntes_und_kaputtes_json():
    assert not frage(op="loeschen")["ok"] and not ad.bearbeite("{kaputt")["ok"]


@pytest.mark.parametrize("roh, soll", [('""', ""), ("''", ""), ("null", ""), ("", ""), ("http://a.b", "http://a.b")])
def test_chat_leerer_qr_wird_nicht_gedruckt(roh, soll):
    d = {"antwort": "ok", "zeilen": ["Kimchi"], "rote_zeilen": [], "rahmen": False, "rahmen_rot": False,
         "qr": roh, "anzahl": 1, "hoehe_mm": 22}
    assert ad.chat_ergebnis(d, ENDLOS)["etikett"]["qr"] == soll


# ── Vorlagen, Serien, Schriftstufen ───────────────────────────────────────────

ADRESSE = ["Erika Musterfrau", "Musterstraße 25", "71234 Musterstadt"]


@pytest.fixture
def datei(tmp_path, monkeypatch):
    f = tmp_path / "v.json"
    f.write_text(json.dumps({"drucker": {"haupt": "A"}, "vorlagen": [
        {"name": "Glas", "fuer": ["endlos"], "zeilen": ["Mehl", "{datum}"], "rote_zeilen": [1], "hoehe_mm": 20}]}))
    monkeypatch.setattr(ad, "_vorlagen_datei", f)
    ad._medien["haupt"] = ENDLOS
    return f


def namen(f, k="vorlagen"):
    return [v["name"] for v in json.loads(f.read_text()).get(k, [])]


def test_vorlage_neu_ueberschreibt_nie_und_haelt_das_datum_offen(datei):
    vorher = datei.read_text()
    assert not frage(op="vorlage_speichern", name="glas", etikett=E1)["ok"] and datei.read_text() == vorher
    assert not frage(op="vorlage_speichern", name=" ", etikett=E1)["ok"]
    r = frage(op="vorlage_speichern", name="Kraut", etikett={**E1, "zeilen": ["Kraut", f"am {date.today():%d.%m.%y}"]})
    assert r["ok"] and r["daten"]["datum"]
    d = json.loads(datei.read_text())
    assert d["vorlagen"][0]["zeilen"] == ["Kraut", "am {datum}"] and d["drucker"] == {"haupt": "A"}


def test_vorlage_aendern_behaelt_formen_und_loeschen_ist_umkehrbar(datei):
    e = {"zeilen": ["Mehl", "{datum}"], "groessen": ["gross", "klein"], "rote_zeilen": [1]}
    assert frage(op="vorlage_speichern", name="Glas 2", alt="Glas", etikett=e)["ok"]
    v = json.loads(datei.read_text())["vorlagen"]
    assert len(v) == 1 and v[0]["fuer"] == ["endlos"] and v[0]["groessen"] == ["gross", "klein"] and v[0]["rote_zeilen"] == [1]
    assert not frage(op="vorlage_speichern", name="X", alt="fehlt", etikett=e)["ok"]
    assert frage(op="vorlage_loeschen", name="Glas 2")["ok"] and namen(datei) == [] and namen(datei, "geloescht") == ["Glas 2"]
    assert frage(op="vorlage_zurueck", name="Glas 2")["ok"] and namen(datei) == ["Glas 2"]


def test_import_ueberschreibt_nichts_und_kaputtes_aendert_nichts(datei):
    vorher = datei.read_text()
    for t in ("kein json", "[]", '{"vorlagen": [{"name": "Neu", "zeilen": ["ok"]}, {"name": "Leer", "zeilen": []}]}', '{"vorlagen": 5}'):
        assert not frage(op="vorlagen_import", text=t)["ok"], t
        assert datei.read_text() == vorher
    t = json.dumps({"vorlagen": [{"name": "Glas", "fuer": ["rund"], "zeilen": ["anders"]}, json.loads(vorher)["vorlagen"][0]]})
    assert frage(op="vorlagen_import", text=t)["daten"] == {"neu": ["Glas (2)"], "schon_da": 1} and namen(datei) == ["Glas", "Glas (2)"]


def test_export_laesst_sich_wieder_einlesen(datei, tmp_path, monkeypatch):
    ziel = tmp_path / "aus.json"
    monkeypatch.setattr(ad, "_sichern_dialog", lambda v: ziel)
    assert frage(op="vorlagen_export")["daten"] == {"pfad": str(ziel), "anzahl": 1}
    assert frage(op="vorlagen_import", text=ziel.read_text())["daten"] == {"neu": [], "schon_da": 1}
    monkeypatch.setattr(ad, "_sichern_dialog", lambda v: None)
    assert frage(op="vorlagen_export")["daten"]["pfad"] is None


def lies(text, name="a.csv", code="utf-8"):
    return ad.tabelle.lies(text.encode(code), name)


@pytest.mark.parametrize("text, code", [
    ("Name;PLZ;Ort\nJörg;01234;Köln\n", "utf-8-sig"), ("Name,PLZ,Ort\nJörg,01234,Köln", "cp1252"),
    ("Name\tPLZ\tOrt\r\n\r\nJörg\t01234\tKöln\r\n", "utf-16"), ('Name;PLZ;Ort\n"Jörg";"01234";Köln;\n', "utf-8")])
def test_tabelle_varianten(text, code):
    t = lies(text, code=code)
    assert t["datensaetze"] == [{"Name": "Jörg", "PLZ": "01234", "Ort": "Köln"}] and not t["hinweis"]


def test_tabelle_grenzen():
    for t in ("", "Name;Ort\n", "a\n" + "x\n" * 501):
        with pytest.raises(ValueError):
            lies(t)
    t = lies("Name;Name;;Datum;PLZ\na;b;c;1.1.26;1234")
    assert t["spalten"] == ["Name", "Name 2", "Spalte 3", "Tabelle Datum", "PLZ"] and "Null" in t["hinweis"]
    assert ad.tabelle.vorschlag(["Name", "Straße", "PLZ", "Ort"], 6) == {"zeilen": ["{Name}", "{Straße}", "{PLZ} {Ort}"], "links": True}


def test_numbers_datei(tmp_path):
    np = pytest.importorskip("numbers_parser")
    d = np.Document()
    for r, z in enumerate([["Name", "PLZ"], ["Erika", "01234"], ["Max", 70173]]):
        for c, w in enumerate(z):
            d.sheets[0].tables[0].write(r, c, w)
    d.save(str(tmp_path / "t.numbers"))
    t = ad.tabelle.lies((tmp_path / "t.numbers").read_bytes(), "t.numbers")
    assert t["datensaetze"] == [{"Name": "Erika", "PLZ": "01234"}, {"Name": "Max", "PLZ": "70173"}]


def test_serie_setzt_werte_ein_und_druckt_keine_klammern(geraete):
    ad._medien["haupt"] = ENDLOS
    e = {"zeilen": ["{Name}", "{PLZ} {Ort}"], "groessen": ["gross", "klein"]}
    w = {"Name": "", "PLZ": "1", "Ort": "{Name}"}
    assert ad.etikett(e, w)["zeilen"] == ["1 {Name}"] and ad.etikett(e, w)["groessen"] == ["klein"]   # nichts doppelt ersetzt
    for werte in (None, {"Name": "x"}):
        assert not frage(op="drucken", drucker="haupt", etikett=e, werte=werte, kopien=1, roh=ENDLOS.roh)["ok"]
    r = frage(op="serie_pruefen", drucker="haupt", etikett=e, datensaetze=[[1, w], [2, {"Name": "x"}], [3, dict.fromkeys(w, "")]])
    assert [f["nr"] for f in r["daten"]["fehler"]] == [2, 3] and geraete == []
    assert frage(op="drucken", drucker="haupt", etikett=e, werte=w, kopien=1, roh=ENDLOS.roh)["ok"] and len(geraete) == 1


def test_serienvorlage_macht_die_liste_nicht_kaputt(datei):
    assert frage(op="vorlage_speichern", name="Serie", etikett={"zeilen": ["{Name}", "{datum}"]})["ok"]
    v = frage(op="vorlagen", drucker="haupt")["daten"]["vorlagen"]
    assert [x["name"] for x in v] == ["Serie", "Glas"] and v[0]["etikett"]["zeilen"][0] == "{Name}"
    assert v[0]["roh"]["zeilen"] == ["{Name}", "{datum}"] and v[1]["roh"]["rote_zeilen"] == [1] and v[1]["etikett"]["rote_zeilen"] == []


@pytest.mark.parametrize("links", [False, True])
@pytest.mark.parametrize("stufen", [["mittel"] * 3, ["gross", "klein", "mittel"], ["gross"] * 3])
def test_schriftstufen_bleiben_im_kreis(tmp_path, stufen, links):
    kreis = 354
    lay = logik.rendern_stufen(ADRESSE, stufen, logik.Medium(21, 21, "r"), tmp_path / "a.png", 21, True, "", False, None, None, False,
                               kreis=kreis, links=links)
    from PIL import Image
    im = Image.open(tmp_path / "a.png").convert("L")
    px = im.load()
    r = kreis / 2
    assert im.size == (kreis, kreis)
    assert all(px[x, y] > 128 or (x - r) ** 2 + (y - r) ** 2 <= r * r for x in range(kreis) for y in range(kreis))
    if stufen[0] == "gross" and stufen[1] == "klein":
        assert lay.zeilen_px[0] > lay.zeilen_px[1]


def test_ungueltige_stufe_wird_mittel():
    assert ad.etikett({"zeilen": ["a", "", "b"], "groessen": ["riesig", "klein", "gross"]})["groessen"] == ["mittel", "gross"]


# ── Symbole und Bilder ────────────────────────────────────────────────────────

def png(foto=False):
    import io
    from PIL import Image, ImageDraw
    im = Image.radial_gradient("L").resize((300, 300)) if foto else Image.new("RGBA", (300, 150), (0, 0, 0, 0))
    if not foto:
        ImageDraw.Draw(im).rectangle((40, 40, 200, 100), fill=(0, 0, 0, 255))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def test_symbole_sind_gezeichnet_und_kein_ersatzkaestchen():
    from drucker_mcp import grafik
    f = logik._schrift(60)
    assert grafik.breite("Chili 🌶️", f) > grafik.breite("Chili ", f) + 40
    assert [(s, t) for _, s, t in grafik.teile("a 😊👍🏽!", f)] == [(False, "a "), (True, "😊👍"), (False, "!")]
    with pytest.raises(ValueError, match="keiner Druckschrift"):
        grafik.breite("\U0001FAFF", f)


@pytest.mark.parametrize("platz", ["auto", "links", "oben"])
@pytest.mark.parametrize("groesse", ["klein", "mittel", "gross"])
@pytest.mark.parametrize("zeilen", [["Logo", "zwei"], []])
def test_bild_auf_runder_rolle_bleibt_im_kreis(tmp_path, platz, groesse, zeilen):
    from drucker_mcp import grafik
    from PIL import Image
    kreis, r = 354, 177
    ohne = tmp_path / "o.png"
    logik.rendern_stufen(["Logo", "zwei"], ["mittel"] * 2, logik.Medium(21, 21, "r"), ohne, 21, True, kreis=kreis)
    logik.rendern_stufen(zeilen, ["mittel"] * len(zeilen), logik.Medium(21, 21, "r"), tmp_path / "a.png", 21, True, kreis=kreis,
                         bild=grafik.lade(png()), bild_platz=platz, bild_groesse=groesse)
    px = Image.open(tmp_path / "a.png").convert("L").load()
    schwarz = [(x, y) for x in range(kreis) for y in range(kreis) if px[x, y] < 128]
    assert schwarz and all((x - r) ** 2 + (y - r) ** 2 <= r * r for x, y in schwarz)
    assert (tmp_path / "a.png").read_bytes() != ohne.read_bytes()


def test_bild_foto_zeichnung_und_kaputt():
    import base64
    for foto in (False, True):
        r = frage(op="bild", b64=base64.b64encode(png(foto)).decode())
        assert r["ok"] and r["daten"]["foto"] is foto
        e = ad.etikett({"zeilen": [], "bild": r["daten"]["bild"], "bild_groesse": "riesig"})
        assert e["bild_groesse"] == "mittel" and ad._bild("haupt", e, ENDLOS)["png"]
        with pytest.raises(ValueError, match="QR"):
            ad._bild("haupt", {**e, "qr": "x"}, ENDLOS)
    assert not frage(op="bild", b64=base64.b64encode(b"kein bild").decode())["ok"]


def test_vorlage_mit_bild_und_chat_laesst_es_stehen(datei):
    import base64
    b = frage(op="bild", b64=base64.b64encode(png()).decode())["daten"]["bild"]
    e = {"zeilen": ["Logo"], "bild": b, "bild_platz": "oben"}
    assert frage(op="vorlage_speichern", name="Logo", etikett=e)["ok"]
    assert json.loads(datei.read_text())["vorlagen"][0]["bild"] == b
    assert not frage(op="vorlagen_import", text=json.dumps({"vorlagen": [{"name": "k", "zeilen": [], "bild": "%%"}]}))["ok"]
    d = {"antwort": "ok", "zeilen": ["Neu"], "rote_zeilen": [], "rahmen": False, "rahmen_rot": False, "qr": "", "anzahl": 1, "hoehe_mm": 22}
    assert ad.chat_ergebnis(d, ENDLOS, vorher=e)["etikett"]["bild"] == b
    assert ad.chat_ergebnis({**d, "qr": "http://x"}, ENDLOS, vorher=e)["etikett"]["bild"] == ""
    p = ad.chat_prompt({"text": "x", "etikett": e}, ENDLOS)
    assert b not in p and "hat_bild" in p


# ── Ein Symbol oder Bild allein fuellt das Etikett ───────────────────────────
KREIS = 354


def kreis_etikett(tmp_path, zeilen, stufe="mittel", **k):
    from PIL import Image
    logik.rendern_stufen(zeilen, [stufe] * len(zeilen), logik.Medium(21, 21, "r", zweifarbig=True), tmp_path / "a.png", 21, True, kreis=KREIS, **k)
    im = Image.open(tmp_path / "a.png").convert("L")
    px, r = im.load(), KREIS / 2
    weit = [((x + .5 - r) ** 2 + (y + .5 - r) ** 2) ** .5 for x in range(KREIS) for y in range(KREIS) if px[x, y] < 128]
    return max(weit) / r, im


@pytest.mark.parametrize("z", ["😊", "❤️", "⭐", "🌶️", "★", "🏠", "→"])
@pytest.mark.parametrize("stufe", ["mittel", "gross"])
def test_einzelnes_symbol_fuellt_den_kreis(tmp_path, z, stufe):
    assert 0.96 <= kreis_etikett(tmp_path, [z], stufe)[0] <= 1.0


def test_smiley_fuellt_breite_und_hoehe(tmp_path):
    _, im = kreis_etikett(tmp_path, ["😊"])
    x0, y0, x1, y1 = im.point(lambda p: 255 if p < 128 else 0).getbbox()
    assert min(x1 - x0, y1 - y0) >= 0.95 * KREIS


def test_klein_laesst_luft_und_rahmen_bleibt_frei(tmp_path):
    assert 0.5 < kreis_etikett(tmp_path, ["😊"], "klein")[0] < 0.65
    assert kreis_etikett(tmp_path, ["😊"], rahmen=True)[0] < 1 - 12 / (KREIS / 2)
    from PIL import Image
    kreis_etikett(tmp_path, ["😊"], rote_zeilen=[1])
    assert (255, 0, 0) in {c for _, c in Image.open(tmp_path / "a.png").convert("RGB").getcolors()}


@pytest.mark.parametrize("groesse", ["mittel", "gross"])
@pytest.mark.parametrize("foto", [False, True])
def test_bild_allein_fuellt_den_kreis(tmp_path, foto, groesse):
    from drucker_mcp import grafik
    # helle Fotoecken haben kaum Rasterpunkte, deshalb dort etwas weniger
    assert (0.9 if foto else 0.95) <= kreis_etikett(tmp_path, [], bild=grafik.lade(png(foto)), bild_groesse=groesse)[0] <= 1.0


def test_symbol_allein_auf_eckigem_etikett(tmp_path):
    from PIL import Image
    logik.rendern_stufen(["😊"], ["mittel"], FEST, tmp_path / "a.png", 29, True)
    im = Image.open(tmp_path / "a.png").convert("L")
    x0, y0, x1, y1 = im.point(lambda p: 255 if p < 128 else 0).getbbox()
    assert y1 - y0 >= 0.95 * (im.height - 2 * logik.RAND_PX) and y0 >= logik.RAND_PX - 2 and y1 <= im.height - logik.RAND_PX + 2


def test_unbekannte_rolle_fragt_nach_der_groesse(geraete, monkeypatch):
    from drucker_mcp import niimbot
    echt = server._niimbot_medium
    monkeypatch.setattr(server, "_medium_fuer", lambda d: echt(niimbot.Rolle("4711", "S", 10, 0, 1)))
    assert frage(op="rolle", drucker="niimbot")["daten"] == {"unbekannt": "4711"}
    assert not frage(op="drucken", drucker="niimbot", etikett=E1, kopien=1, roh="niimbot:4711")["ok"] and geraete == []
    assert not frage(op="rolle_anlegen", nr="4711", breite=80, laenge=30)["ok"]
    assert frage(op="rolle_anlegen", nr="4711", breite=40, laenge=0, rund=True, rot=True)["ok"]
    r = frage(op="rolle", drucker="niimbot")["daten"]
    assert r["art"] == "rund" and r["rot"] and r["text"] == "rund, 40 mm" and r["eigen"] == {"nr": "4711", "breite": 40, "laenge": 40}


@pytest.mark.parametrize("links", [False, True])
@pytest.mark.parametrize("zeilen,stufen", [(["😊", "Ich freue mich!"], ["gross", "mittel"]), (["Danke", "❤"], ["mittel", "gross"]),
                                           (["🏠", "Werkstatt", "Regal 3"], ["mittel"] * 3), (["★", "x", "🌶"], ["gross", "klein", "mittel"])])
def test_symbol_mit_text_bleibt_im_kreis_und_wird_gross(tmp_path, zeilen, stufen, links):
    from PIL import Image
    lay = logik.rendern_stufen(zeilen, stufen, logik.Medium(21, 21, "r"), tmp_path / "a.png", 21, True, kreis=KREIS, links=links)
    im = Image.open(tmp_path / "a.png").convert("L")
    px, r = im.load(), KREIS / 2
    assert all(px[x, y] > 128 or (x + .5 - r) ** 2 + (y + .5 - r) ** 2 <= r * r for x in range(KREIS) for y in range(KREIS))
    if not links and stufen[0] == "gross" and len(zeilen) == 2:
        assert lay.zeilen_px[0] > 0.45 * KREIS and lay.zeilen_px[1] >= 20   # DejaVu (Linux) läuft breiter als Arial: 21 statt 25 px


def test_makros_werte():
    t = datetime(2026, 12, 23, 16, 5)
    f = lambda z, **k: makros.fuelle_aus(z, t, **k)
    assert f("{datum lang} {tag} {kw}") == "23.12.2026 Mittwoch KW 52" and f("{monat} {jahr} {uhrzeit}") == "Dezember 2026 2026 16:05"
    assert f("{tag+1} {monat+30} {kw+14}") == "Donnerstag Januar 2027 KW 1" and f("{nr}/{nr+10}", nr=3) == "3/13"
    assert f("{Name} {nrx} {datum-1}") == "{Name} {nrx} {datum-1}"   # Spalten und Unbekanntes bleiben
    assert {m["code"] for m in makros.liste(7)} >= {"{datum+7}", "{datum lang+7}", "{nr}", "{uhrzeit}"}
    assert ad.spalten_in({"zeilen": [m["code"] for m in makros.liste(7)] + ["{Name}"]}) == ["Name"]


def test_nr_zaehlt_ueber_kopien(geraete, monkeypatch):
    texte = []
    echt = server._drucken
    monkeypatch.setattr(server, "_drucken", lambda **k: texte.append((k["zeilen"], k["kopien"])) or echt(**k))
    assert frage(op="drucken", drucker="haupt", etikett={"zeilen": ["Box {nr+4}"]}, kopien=3, roh=ENDLOS.roh)["ok"]
    assert texte == [(["Box 5"], 1), (["Box 6"], 1), (["Box 7"], 1)] and len(geraete) == 3
    texte.clear()
    assert frage(op="drucken", drucker="haupt", etikett={"zeilen": ["{nr} {Name}"]}, werte={"Name": "A"}, nr=8, kopien=2, roh=ENDLOS.roh)["ok"]
    assert texte == [(["8 A"], 2)]   # Serie: Nummer des Datensatzes, Kopien gleich


def test_nr_fehler_mittendrin_nennt_den_stand(geraete, monkeypatch):
    n = []

    def druck(**k):
        n.append(1)
        if len(n) == 2:
            raise RuntimeError("Rolle leer")
        return "ok"
    monkeypatch.setattr(server, "_drucken", druck)
    r = frage(op="drucken", drucker="haupt", etikett={"zeilen": ["{nr}"]}, kopien=3, roh=ENDLOS.roh)
    assert not r["ok"] and "1 von 3 gedruckt" in r["fehler"] and len(n) == 2


def test_chat_behaelt_makros_lehnt_unbekanntes_ab():
    d = {"antwort": "ok", "zeilen": ["Kraut", "{datum}"], "qr": "", "anzahl": 1}
    assert ad.chat_ergebnis(d, ENDLOS)["etikett"]["zeilen"] == ["Kraut", "{datum}"]
    with pytest.raises(ValueError):
        ad.chat_ergebnis({**d, "zeilen": ["{Quatsch}"]}, ENDLOS)


def test_tabellenspalte_heisst_nicht_wie_ein_makro():
    from drucker_mcp import tabelle
    assert tabelle.lies(b"nr;Monat;tag\n1;Mai;x\n", "a.csv")["spalten"] == ["Tabelle nr", "Monat", "Tabelle tag"]


@pytest.mark.parametrize("laenge", [22, 38, 70])
def test_querformat_dreht_den_text_auf_der_endlosrolle(geraete, monkeypatch, laenge):
    import base64
    import io
    from PIL import Image
    ad._medien["haupt"] = ENDLOS
    druck = []
    monkeypatch.setattr(server.cups, "drucken", lambda q, datei, opt, **k: druck.append((Image.open(datei).convert("L").tobytes(), opt)) or "Q-1")
    bilder = {}
    for form in ("", "hoch", "quer"):
        e = {"zeilen": ["Glas", "2"], "hoehe_mm": laenge, "format": form}
        r = frage(op="vorschau", drucker="haupt", etikett=e)["daten"]
        b = bilder[form] = Image.open(io.BytesIO(base64.b64decode(r["png"]))).convert("L")
        assert r["masse"] == f"38 × {laenge} mm" and b.size == (logik.mm_zu_px(38), logik.mm_zu_px(laenge))
        assert frage(op="drucken", drucker="haupt", etikett=e, kopien=1, roh=ENDLOS.roh)["ok"]
        assert druck[-1][0] == b.tobytes()   # die Vorschau zeigt genau das, was aus dem Drucker kommt
        assert f"PageSize=Custom.38x{laenge}mm" in druck[-1][1]
    assert bilder[""].tobytes() == bilder["hoch"].tobytes()
    # quer = der Satz fuer ein liegendes Etikett (Laenge x Rollenbreite), um 90 Grad gedreht
    liegend = ad.server.AUSGABE / "liegend.png"
    logik.rendern_stufen(["Glas", "2"], ["mittel"] * 2, ENDLOS, liegend, laenge, False, schrift=ad.os.environ.get("DRUCKER_SCHRIFT"))
    assert Image.open(liegend).convert("L").rotate(90, expand=True).tobytes() == bilder["quer"].tobytes()


def test_format_nur_endlos_und_in_vorlagen():
    assert ad._parameter(ad.etikett({"zeilen": ["x"], "format": "hoch"}), FEST)["laenge_mm"] is None
    assert ad._saeubern({"zeilen": ["x"], "format": "hoch"}, "n", ["endlos"])["format"] == "hoch"
    assert "format" not in ad._saeubern({"zeilen": ["x"], "format": "schraeg"}, "n", ["endlos"])


def _rand(datei, laengs):
    """Leerer Streifen am Anfang und Ende des Bandes in px."""
    from PIL import Image, ImageOps
    b = ImageOps.invert(Image.open(datei).convert("L"))
    x0, y0, x1, y1 = b.getbbox()
    return (y0, b.height - y1) if laengs else (x0, b.width - x1)


@pytest.mark.parametrize("form", ["hoch", "quer"])
@pytest.mark.parametrize("zusatz", [{}, {"groessen": ["gross", "klein"]}, {"groessen": ["klein", "klein"]}, {"links": True},
                                    {"qr": "https://example.org"}, {"zeilen": ["Salz"]}, {"zeilen": ["\U0001f60a"]}])
def test_laenge_richtet_sich_nach_dem_text(tmp_path, monkeypatch, form, zusatz):
    monkeypatch.setattr(server, "AUSGABE", tmp_path)
    e = {"zeilen": ["Gewürze", "Regal 2"], "format": form, "hoehe_mm": 22, "laenge_auto": True} | zusatz
    _, lay, ziel = server._vorschau(drucker="haupt", medium=ENDLOS, **ad._parameter(ad.etikett(e), ENDLOS))
    assert 12 <= lay.laenge_mm <= 100 and lay.laenge_mm == int(lay.laenge_mm)
    oben, unten = _rand(logik.druckdatei(ziel), True)
    assert 0 < oben and 0 < unten, "nichts abgeschnitten"
    if lay.laenge_mm > 12:
        assert oben + unten < logik.mm_zu_px(12), "kein langes leeres Band"
    # gleiche Schrift wie auf dem laengsten Etikett: die Laenge folgt dem Text, nicht umgekehrt
    _, lang, _ = server._vorschau(drucker="haupt", medium=ENDLOS, **ad._parameter(ad.etikett(e | {"laenge_auto": False, "hoehe_mm": 100}), ENDLOS))
    assert lay.zeilen_px == lang.zeilen_px


def test_automatische_laenge_waechst_mit_text_und_gilt_nur_endlos(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "AUSGABE", tmp_path)
    def laenge(z, medium=ENDLOS, d="haupt", **k):
        e = ad.etikett({"zeilen": z, "format": "quer", "laenge_auto": True} | k)
        return server._vorschau(drucker=d, medium=medium, **ad._parameter(e, medium))[1].laenge_mm
    assert laenge(["Salz", "1"]) < laenge(["Gewürze", "Regal 2"]) <= laenge(["Gewürzmischung", "Regal 2"])
    assert laenge(["Salz", "1"], groessen=["klein", "klein"]) < laenge(["Salz", "1"])
    assert 95 <= laenge(["Ein sehr langer Text, der auf kein Etikett in voller Größe passt"]) <= 100   # verkleinert auf ganze Schriftgrade, je nach Schrift knapp darunter
    assert laenge(["x"], FEST, "zweit") == FEST.laenge_mm
    assert ad._saeubern({"zeilen": ["x"], "laenge_auto": True}, "n", ["endlos"])["laenge_auto"] is True


ZWEI = logik.Medium(31.919, 11, "niimbot:052325254")


def test_rechtes_etikett_kommt_an_und_nur_auf_zweispaltiger_rolle():
    e = ad.etikett({"zeilen": ["Flur"], "rechts": ["Keller", " "]})
    assert e["rechts"] == ["Keller"]
    assert ad._parameter(e, ZWEI)["zeilen_rechts"] == ["Keller"]
    assert ad._parameter(e, ENDLOS)["zeilen_rechts"] is None and ad._parameter(e, FEST)["zeilen_rechts"] is None
    assert ad._parameter(ad.etikett({"zeilen": ["Flur"]}), ZWEI)["zeilen_rechts"] is None
    with pytest.raises(ValueError):
        ad.etikett({"zeilen": ["Flur"], "rechts": "Keller"})


def test_rechtes_etikett_fuellt_makros_und_spalten():
    assert ad.etikett({"zeilen": ["A"], "rechts": ["{nr}"]}, nr=4)["rechts"] == ["4"]
    assert ad.spalten_in({"zeilen": ["{Raum}"], "rechts": ["{Ort}"]}) == ["Raum", "Ort"]


def test_vorschau_zeigt_rechts_anderen_text(monkeypatch):
    monkeypatch.setattr(server, "_medium_fuer", lambda d: ZWEI)
    assert frage(op="rolle", drucker="niimbot")["daten"]["zwei"] == "rechts"
    bilder = [frage(op="vorschau", drucker="niimbot", etikett={"zeilen": ["Flur"], "rechts": r}) for r in ([], ["Flur"], ["Keller"])]
    assert all(b["ok"] for b in bilder), bilder
    assert bilder[0]["daten"]["masse"] == "2 × 35 × 13 mm" and bilder[0]["daten"]["png"] != bilder[2]["daten"]["png"]


def test_chat_laesst_rechts_auf_einspaltiger_rolle_stehen():
    d = {"antwort": "ok", "zeilen": ["A"], "groessen": [], "rote_zeilen": [], "rahmen": False, "qr": "", "anzahl": 1, "rechts": ["neu"]}
    assert ad.chat_ergebnis(d, FEST, vorher={"rechts": ["alt"]})["etikett"]["rechts"] == ["alt"]
    assert ad.chat_ergebnis(d, ZWEI, vorher={"rechts": ["alt"]})["etikett"]["rechts"] == ["neu"]
