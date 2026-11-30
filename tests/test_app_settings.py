"""Tests für app_settings.py."""
from __future__ import annotations

from app_settings import AppSettings, load_settings, save_settings


class TestLoadSettings:
    def test_keine_datei_gibt_leere_standardwerte(self, isolierte_umgebung):
        settings = load_settings()
        assert settings.eingangsordner is None
        assert settings.zielordner is None

    def test_kaputtes_json_faellt_auf_standard_zurueck(self, isolierte_umgebung):
        (isolierte_umgebung / "settings.json").write_text("{kaputtes json", encoding="utf-8")
        settings = load_settings()
        assert settings.eingangsordner is None

    def test_unbekannte_felder_in_datei_werden_ignoriert(self, isolierte_umgebung):
        (isolierte_umgebung / "settings.json").write_text(
            '{"eingangsordner": "C:/in", "unbekanntes_feld": "x"}', encoding="utf-8"
        )
        settings = load_settings()
        assert settings.eingangsordner == "C:/in"


class TestSaveSettings:
    def test_speichern_und_wieder_laden(self, isolierte_umgebung):
        save_settings(AppSettings(eingangsordner="C:/in", zielordner="C:/out"))

        geladen = load_settings()
        assert geladen.eingangsordner == "C:/in"
        assert geladen.zielordner == "C:/out"

    def test_speichert_lesbares_json(self, isolierte_umgebung):
        save_settings(AppSettings(eingangsordner="C:/äöü", zielordner=None))
        inhalt = (isolierte_umgebung / "settings.json").read_text(encoding="utf-8")
        assert "äöü" in inhalt  # ensure_ascii=False
