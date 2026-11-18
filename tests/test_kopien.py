"""Etikett-Kopien kommen einzeln geschnitten raus (18.11.2026: 3 Etiketten am Stück)."""
from pathlib import Path

from drucker_mcp import logik, server


def _attrappe(monkeypatch, tmp_path):
    auftraege = []
    medium = None
    monkeypatch.setattr(server, "_etikett_queue", lambda: "Brother_QL")
    monkeypatch.setattr(server, "_vorschau",
                        lambda *a, **k: (medium, logik.Layout.__new__(logik.Layout), tmp_path / "x.png"))
    monkeypatch.setattr(server, "_beschreibung", lambda *a: "")
    monkeypatch.setattr(logik, "druckdatei", lambda p: Path(p))
    monkeypatch.setattr(server.cups, "drucken",
                        lambda q, d, opt, titel: auftraege.append(opt) or f"A-{len(auftraege)}")
    return auftraege


def test_drei_kopien_drei_auftraege_ohne_n(monkeypatch, tmp_path):
    monkeypatch.setattr(logik, "cups_optionen_etikett", lambda m, l: ["-o", "CutMedia=EndOfJob"])
    auftraege = _attrappe(monkeypatch, tmp_path)
    antwort = server.etikett_drucken(["Test"], kopien=3)
    assert len(auftraege) == 3
    assert all("-n" not in opt for opt in auftraege)   # Muss-rot: alte Fassung schickte einen Auftrag mit -n 3
    assert "A-1, A-2, A-3" in antwort


def test_eine_kopie_ein_auftrag(monkeypatch, tmp_path):
    monkeypatch.setattr(logik, "cups_optionen_etikett", lambda m, l: [])
    auftraege = _attrappe(monkeypatch, tmp_path)
    server.etikett_drucken(["Test"], kopien=1)
    assert len(auftraege) == 1
