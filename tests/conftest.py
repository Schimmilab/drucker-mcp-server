import pytest


@pytest.fixture(autouse=True)
def eigene_rollen_getrennt(monkeypatch, tmp_path):
    """Tests lesen und schreiben nie die echte Rollendatei."""
    monkeypatch.setenv("DRUCKER_NIIMBOT_ROLLEN_DATEI", str(tmp_path / "rollen" / "niimbot-rollen.json"))
