"""Tests für config.py."""
from __future__ import annotations

import pytest

import config


class TestGetterStandardwerte:
    def test_standardwerte_ohne_env_datei(self, isolierte_umgebung):
        assert config.get_provider() == "ollama"
        assert config.get_ollama_model() == "qwen2.5vl:7b"
        assert config.get_ollama_host() == "http://127.0.0.1:11434"
        assert config.get_ollama_num_ctx() == 8192
        assert config.should_preprocess_photos() is True
        assert config.should_debug_image_prep() is False
        assert config.get_konfidenz_schwelle() == 0.7
        assert config.get_erinnerung_vorlauf_tage() == 7
        assert config.get_standard_empfaenger() is None

    def test_ignoriert_allgemeine_ollama_host_variable(self, isolierte_umgebung, monkeypatch):
        """Ein systemweites OLLAMA_HOST darf nicht übernommen werden."""
        monkeypatch.setenv("OLLAMA_HOST", "http://100.122.40.101:11434")
        assert config.get_ollama_host() == "http://127.0.0.1:11434"

    def test_env_datei_wird_gelesen(self, isolierte_umgebung):
        (isolierte_umgebung / ".env").write_text(
            "BRIEFLY_PROVIDER=anthropic\nBRIEFLY_OLLAMA_MODEL=qwen2.5vl:3b\n", encoding="utf-8"
        )
        assert config.get_provider() == "anthropic"
        assert config.get_ollama_model() == "qwen2.5vl:3b"

    def test_konfidenz_schwelle_wird_auf_0_1_begrenzt(self, isolierte_umgebung, monkeypatch):
        monkeypatch.setenv("BRIEFLY_KONFIDENZ_SCHWELLE", "1.5")
        assert config.get_konfidenz_schwelle() == 1.0

        monkeypatch.setenv("BRIEFLY_KONFIDENZ_SCHWELLE", "-0.5")
        assert config.get_konfidenz_schwelle() == 0.0

    def test_ungueltiger_wert_faellt_auf_standard_zurueck(self, isolierte_umgebung, monkeypatch):
        monkeypatch.setenv("BRIEFLY_KONFIDENZ_SCHWELLE", "kein-float")
        assert config.get_konfidenz_schwelle() == 0.7

    def test_erinnerung_vorlauf_negativ_wird_auf_0_begrenzt(self, isolierte_umgebung, monkeypatch):
        monkeypatch.setenv("BRIEFLY_ERINNERUNG_VORLAUF_TAGE", "-3")
        assert config.get_erinnerung_vorlauf_tage() == 0


class TestGetStandardEmpfaenger:
    def test_gesetzter_wert_wird_zurueckgegeben(self, isolierte_umgebung, monkeypatch):
        monkeypatch.setenv("BRIEFLY_STANDARD_EMPFAENGER", "Max Mustermann")
        assert config.get_standard_empfaenger() == "Max Mustermann"

    def test_nur_whitespace_gilt_als_nicht_gesetzt(self, isolierte_umgebung, monkeypatch):
        monkeypatch.setenv("BRIEFLY_STANDARD_EMPFAENGER", "   ")
        assert config.get_standard_empfaenger() is None

    def test_umgebende_leerzeichen_werden_entfernt(self, isolierte_umgebung, monkeypatch):
        monkeypatch.setenv("BRIEFLY_STANDARD_EMPFAENGER", "  Max Mustermann  ")
        assert config.get_standard_empfaenger() == "Max Mustermann"


class TestSetEnvWert:
    def test_erlaubter_schluessel_wird_geschrieben(self, isolierte_umgebung):
        config.set_env_wert("BRIEFLY_OLLAMA_MODEL", "llama3.2-vision:11b")
        assert config.get_ollama_model() == "llama3.2-vision:11b"
        assert "BRIEFLY_OLLAMA_MODEL=llama3.2-vision:11b" in (isolierte_umgebung / ".env").read_text()

    def test_nicht_erlaubter_schluessel_wirft_value_error(self, isolierte_umgebung):
        with pytest.raises(ValueError):
            config.set_env_wert("IRGENDEIN_ANDERER_SCHLUESSEL", "x")

    def test_standard_empfaenger_ist_erlaubt(self, isolierte_umgebung):
        config.set_env_wert("BRIEFLY_STANDARD_EMPFAENGER", "Max Mustermann")
        assert config.get_standard_empfaenger() == "Max Mustermann"

    def test_bestehender_wert_wird_ersetzt_nicht_verdoppelt(self, isolierte_umgebung):
        config.set_env_wert("BRIEFLY_OLLAMA_MODEL", "qwen2.5vl:3b")
        config.set_env_wert("BRIEFLY_OLLAMA_MODEL", "qwen2.5vl:7b")

        inhalt = (isolierte_umgebung / ".env").read_text()
        assert inhalt.count("BRIEFLY_OLLAMA_MODEL=") == 1
        assert config.get_ollama_model() == "qwen2.5vl:7b"

    def test_auskommentierter_wert_wird_ueberschrieben(self, isolierte_umgebung):
        (isolierte_umgebung / ".env").write_text("# BRIEFLY_OLLAMA_MODEL=qwen2.5vl:7b\n", encoding="utf-8")
        config._env_loaded = False

        config.set_env_wert("BRIEFLY_OLLAMA_MODEL", "qwen2.5vl:3b")

        inhalt = (isolierte_umgebung / ".env").read_text()
        assert "# BRIEFLY_OLLAMA_MODEL=" not in inhalt
        assert "BRIEFLY_OLLAMA_MODEL=qwen2.5vl:3b" in inhalt

    def test_wirkt_sofort_im_laufenden_prozess(self, isolierte_umgebung):
        config.set_env_wert("BRIEFLY_PROVIDER", "anthropic")
        assert config.get_provider() == "anthropic"  # kein Neu-Laden von .env noetig
