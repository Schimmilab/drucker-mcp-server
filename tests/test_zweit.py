"""Zweiter Etikettendrucker (Brother QL-570 per USB an leitstand, HTTP-Dienst ql570). 06.12.2026."""
from pathlib import Path

import pytest
from PIL import Image

from drucker_mcp import logik, server

ADRESSE = logik.medium_aus_brother_ql("62x29")   # am QL-570 per USB gelesen: "62mm x 29mm die-cut (id: 62x29)"


def test_brother_ql_gestanzt_auf_druckbaren_bereich():
    assert not ADRESSE.endlos and ADRESSE.roh == "62x29"
    # brother_ql erwartet fuer 62x29 genau 696 x 271 Punkte
    assert logik.mm_zu_px(ADRESSE.breite_mm) == 696 and logik.mm_zu_px(ADRESSE.laenge_mm) == 271


def test_brother_ql_endlos():
    m = logik.medium_aus_brother_ql("62")
    assert m.endlos and logik.mm_zu_px(m.breite_mm) == 696


@pytest.mark.parametrize("roh", ["", "99x99", "abc", "62x", "38x90"])
def test_brother_ql_unbekannt_abgelehnt(roh):
    with pytest.raises(ValueError):
        logik.medium_aus_brother_ql(roh)


def test_gestanzt_quer_passt_genau(tmp_path: Path):
    ziel = tmp_path / "a.png"
    lay = logik.rendern(["Weihnachtsdeko", "Keller, Regal 3"], ADRESSE, ziel,
                        laenge_mm=ADRESSE.laenge_mm, quer=True, rahmen=True)
    assert lay.quer
    with Image.open(logik.druckdatei(ziel)) as img:
        assert img.size == (696, 271)   # Breite = Rolle, exakt wie brother_ql es will


def test_gestanzt_quer_mit_falscher_laenge_abgelehnt():
    with pytest.raises(ValueError, match="Endlos"):
        logik.layout_quer(["X"], ADRESSE, 25)


def test_zweit_ohne_konfiguration_klarer_fehler(monkeypatch):
    monkeypatch.delenv("DRUCKER_ETIKETT2_URL", raising=False)
    with pytest.raises(RuntimeError, match="DRUCKER_ETIKETT2_URL"):
        server._zweit_url()


def test_unbekannter_drucker_abgelehnt():
    with pytest.raises(ValueError, match="haupt"):
        server._pruefe_drucker("dritt")


def test_zweit_druck_schickt_label_und_token(monkeypatch, tmp_path: Path):
    """Der Druck geht mit Label-ID, Kopienzahl und Token an den Dienst; die Antwort wird durchgereicht."""
    gesendet = {}

    def fake_post(url, daten, token):
        gesendet.update(url=url, laenge=len(daten), token=token)
        return {"gedruckt": 2, "medium": "62x29"}

    monkeypatch.setenv("DRUCKER_ETIKETT2_URL", "https://ql570.example")
    monkeypatch.setenv("DRUCKER_ETIKETT2_TOKEN", "geheim")
    monkeypatch.setattr(server, "_zweit_status", lambda: {"modell": "QL-570", "medium": "62x29"})
    monkeypatch.setattr(server, "_http_post", fake_post)
    monkeypatch.setattr(server, "AUSGABE", tmp_path)
    out = server.etikett_drucken(["Test"], kopien=2, drucker="zweit")
    assert gesendet["url"] == "https://ql570.example/print?label=62x29&kopien=2"
    assert gesendet["token"] == "geheim" and gesendet["laenge"] > 0
    assert "2×" in out


@pytest.mark.parametrize("label_id", sorted(logik.BROTHER_QL_LABELS))
def test_jedes_brother_ql_format_trifft_die_punktzahl(label_id):
    """Rundweg px -> mm -> px darf fuer KEIN Format einen Punkt verlieren, sonst passt das Bild nicht."""
    breite, laenge, _, _ = logik.BROTHER_QL_LABELS[label_id]
    m = logik.medium_aus_brother_ql(label_id)
    assert logik.mm_zu_px(m.breite_mm) == breite
    assert (m.laenge_mm is None) == (laenge is None)
    if laenge is not None:
        assert logik.mm_zu_px(m.laenge_mm) == laenge
    assert m.text()


def test_38x90_heisst_bei_brother_ql_39x90():
    with pytest.raises(ValueError):
        logik.medium_aus_brother_ql("38x90")
    assert "38 × 90" in logik.medium_aus_brother_ql("39x90").text()


@pytest.mark.parametrize("label_id,erwartet", [("62x29", (696, 271)), ("29x90", (306, 991)), ("d24", (236, 236))])
def test_zweit_druckbild_hat_genau_die_brother_ql_groesse(monkeypatch, tmp_path: Path, label_id, erwartet):
    monkeypatch.setattr(server, "_zweit_status", lambda: {"modell": "QL-570", "medium": label_id})
    monkeypatch.setattr(server, "AUSGABE", tmp_path)
    _, lay, ziel = server._vorschau(["Box 7"], None, "", False, "mittel", drucker="zweit")
    with Image.open(logik.druckdatei(ziel)) as img:
        assert img.size == erwartet
    assert lay.quer == (erwartet[0] >= erwartet[1])
