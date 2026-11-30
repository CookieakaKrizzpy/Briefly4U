"""Fehlermeldungen richten sich nach Typ und Statuscode."""
from __future__ import annotations

import ollama

from extraction import ExtractionError, _friendly_ollama_error


class TestFriendlyOllamaError:
    def test_verbindungsfehler_zeigt_verbindungshinweis(self):
        e = ConnectionError("Failed to connect to Ollama. Please check ...")
        meldung, hilfe_url = _friendly_ollama_error(e)
        assert "Verbindung" in meldung
        assert hilfe_url == "https://ollama.com/download/windows"

    def test_modell_wirklich_nicht_gepullt_404(self):
        e = ollama.ResponseError('model "x" not found, try pulling it first', 404)
        meldung, hilfe_url = _friendly_ollama_error(e)
        assert "nicht installiert" in meldung
        assert "ollama pull" in meldung
        assert hilfe_url is not None
        assert hilfe_url.startswith("https://ollama.com/library/")

    def test_interner_ollama_fehler_wird_nicht_als_modell_fehlt_fehlklassifiziert(self):
        # "not found" meint hier die fehlende Programmdatei, nicht das Modell.
        e = ollama.ResponseError("error starting llama-server: llama-server binary not found", 500)
        meldung, hilfe_url = _friendly_ollama_error(e)
        assert "nicht installiert" not in meldung
        assert "binary not found" in meldung
        assert hilfe_url == "https://ollama.com/download/windows"

    def test_unbekannter_fehlertyp_faellt_generisch_zurueck(self):
        e = ValueError("irgendwas komplett anderes")
        meldung, hilfe_url = _friendly_ollama_error(e)
        assert "irgendwas komplett anderes" in meldung
        assert hilfe_url is None

    def test_modell_url_verwendet_aktuell_konfiguriertes_modell(self, monkeypatch):
        monkeypatch.setattr("extraction.get_ollama_model", lambda: "llama3.2-vision:11b")
        e = ollama.ResponseError("not found", 404)
        meldung, hilfe_url = _friendly_ollama_error(e)
        assert "llama3.2-vision:11b" in meldung
        assert hilfe_url == "https://ollama.com/library/llama3.2-vision:11b"


class TestExtractionErrorHilfeUrl:
    def test_traegt_hilfe_url(self):
        e = ExtractionError("Text", hilfe_url="https://example.com")
        assert e.hilfe_url == "https://example.com"
        assert str(e) == "Text"

    def test_hilfe_url_optional(self):
        e = ExtractionError("Text")
        assert e.hilfe_url is None
