import pytest


@pytest.fixture(autouse=True)
def eigene_rollen_getrennt(monkeypatch, tmp_path):
    """Tests lesen und schreiben nie die echte Rollendatei."""
    monkeypatch.setenv("DRUCKER_NIIMBOT_ROLLEN_DATEI", str(tmp_path / "rollen" / "niimbot-rollen.json"))


@pytest.fixture(autouse=True)
def eigener_ausgabeordner(monkeypatch, tmp_path):
    """Vorschauen landen je Test im eigenen Ordner, nicht im echten Cache (parallele Laeufe ueberschrieben sich dort)."""
    from drucker_mcp import server
    monkeypatch.setattr(server, "AUSGABE", tmp_path)
