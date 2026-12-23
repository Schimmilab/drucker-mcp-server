"""App-Dienst: Muss-rot-Faelle zuerst. Kein Test spricht mit einem Drucker."""
import json
from datetime import date

import pytest

from drucker_mcp import app_dienst as ad
from drucker_mcp import logik, server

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
    assert ad.platzhalter("{datum} bis {datum+90}", date(2026, 12, 23)) == "23.12.26 bis 23.03.27"


def test_chat_filtert_emoji_und_rot():
    d = {"antwort": "ok", "zeilen": ["Chili 🌶️"], "rote_zeilen": [1], "rahmen": False, "rahmen_rot": True,
         "qr": "", "anzahl": 99, "hoehe_mm": 22}
    r = ad.chat_ergebnis(d, ENDLOS)
    assert r["etikett"]["zeilen"] == ["Chili"] and r["etikett"]["rote_zeilen"] == [] and r["anzahl"] == 20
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
