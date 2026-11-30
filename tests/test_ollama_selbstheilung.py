"""Neustart von Ollama nach Verbindungsfehlern."""
from __future__ import annotations

import threading
import time
from pathlib import Path

import httpx
import ollama
import pytest

import extraction
import ollama_bootstrap
from extraction import ExtractionError

DATEN = {
    "absender": "A", "empfaenger": None, "datum": "2026-01-01", "betreff": "B", "kategorie": "Sonstiges",
    "kurzzusammenfassung": "x", "hat_frist": False, "frist_datum": None, "frist_art": None, "konfidenz": 0.9,
}


class TestVerbindungsfehlerErkennung:
    @pytest.mark.parametrize("fehler", [
        ConnectionError("Failed to connect"),
        TimeoutError("Zeit abgelaufen"),
        httpx.ReadError("Verbindung abgerissen"),
        httpx.RemoteProtocolError("Server hat die Verbindung geschlossen"),
        httpx.ConnectTimeout("Zeitueberschreitung"),
    ])
    def test_verbindungsprobleme_werden_erkannt(self, fehler):
        assert extraction._ist_verbindungsfehler(fehler) is True

    @pytest.mark.parametrize("fehler", [
        ollama.ResponseError("model not found", 404),
        ollama.ResponseError("interner Fehler", 500),
        ValueError("anderes"),
    ])
    def test_inhaltliche_fehler_sind_keine_verbindungsprobleme(self, fehler):
        assert extraction._ist_verbindungsfehler(fehler) is False


@pytest.fixture
def datei(tmp_path):
    p = tmp_path / "brief.jpg"
    p.write_bytes(b"x")
    return p


@pytest.fixture(autouse=True)
def _ollama_provider(monkeypatch):
    monkeypatch.setattr(extraction, "get_provider", lambda: "ollama")
    monkeypatch.setattr(extraction, "status_hook", None)


class TestZweiterVersuchNachNeustart:
    def test_verbindungsfehler_startet_neu_und_wiederholt_einmal(self, datei, monkeypatch):
        aufrufe = []

        def via_ollama(pfad):
            aufrufe.append(pfad)
            if len(aufrufe) == 1:
                raise ExtractionError("keine Verbindung", verbindung=True)
            return dict(DATEN)

        monkeypatch.setattr(extraction, "_extract_via_ollama", via_ollama)
        monkeypatch.setattr(extraction, "_ollama_erholen", lambda: True)

        ergebnis = extraction.extract_document(datei)

        assert len(aufrufe) == 2 and ergebnis.data["absender"] == "A"

    def test_neustart_gescheitert_gibt_den_urspruenglichen_fehler_weiter(self, datei, monkeypatch):
        versuche = []

        def via_ollama(pfad):
            versuche.append(1)
            raise ExtractionError("keine Verbindung", verbindung=True)

        monkeypatch.setattr(extraction, "_extract_via_ollama", via_ollama)
        monkeypatch.setattr(extraction, "_ollama_erholen", lambda: False)

        with pytest.raises(ExtractionError, match="keine Verbindung"):
            extraction.extract_document(datei)
        assert len(versuche) == 1  # kein zweiter Versuch ohne laufenden Server

    def test_zweiter_versuch_scheitert_ebenfalls_keine_endlosschleife(self, datei, monkeypatch):
        versuche = []

        def via_ollama(pfad):
            versuche.append(1)
            raise ExtractionError("keine Verbindung", verbindung=True)

        monkeypatch.setattr(extraction, "_extract_via_ollama", via_ollama)
        monkeypatch.setattr(extraction, "_ollama_erholen", lambda: True)

        with pytest.raises(ExtractionError):
            extraction.extract_document(datei)
        assert len(versuche) == 2

    def test_inhaltlicher_fehler_loest_keinen_neustart_aus(self, datei, monkeypatch):
        neustarts = []

        def via_ollama(pfad):
            raise ExtractionError("Modell nicht installiert", verbindung=False)

        def erholen():
            neustarts.append(1)
            return True

        monkeypatch.setattr(extraction, "_extract_via_ollama", via_ollama)
        monkeypatch.setattr(extraction, "_ollama_erholen", erholen)

        with pytest.raises(ExtractionError):
            extraction.extract_document(datei)
        assert neustarts == []

    def test_fehler_der_selbstheilung_selbst_wird_abgefangen(self, monkeypatch):
        def kaputt(host, status_cb=None):
            raise RuntimeError("kaputt")

        monkeypatch.setattr(ollama_bootstrap, "erholen", kaputt)
        assert extraction._ollama_erholen() is False

    def test_echter_verbindungsfehler_wird_beim_aufruf_markiert(self, datei, monkeypatch):
        class KaputterClient:
            def __init__(self, host=None):
                pass

            def chat(self, **kw):
                raise ConnectionError("Failed to connect to Ollama")

        monkeypatch.setattr(extraction, "_read_and_preprocess_image", lambda p: (b"x", "image/jpeg"))
        monkeypatch.setattr(ollama, "Client", KaputterClient)

        with pytest.raises(ExtractionError) as info:
            extraction._extract_via_ollama(datei)
        assert info.value.verbindung is True


class TestErholen:
    @pytest.fixture(autouse=True)
    def _zustand(self, monkeypatch):
        monkeypatch.setattr(ollama_bootstrap, "_letzte_erholung", float("-inf"))
        monkeypatch.setattr(ollama_bootstrap, "get_ollama_model_name", lambda: "qwen2.5vl:7b")

    def test_laeuft_schon_nichts_zu_tun(self, monkeypatch):
        gestartet = []
        monkeypatch.setattr(ollama_bootstrap, "is_ollama_running", lambda host: True)
        monkeypatch.setattr(ollama_bootstrap, "start_ollama_server", lambda *a, **k: gestartet.append(1))

        assert ollama_bootstrap.erholen("http://localhost:11434") is True
        assert gestartet == []

    def test_startet_ollama_und_meldet_status(self, monkeypatch):
        zustand = {"laeuft": False}
        meldungen = []

        def start(host, cb=None, *a):
            zustand["laeuft"] = True

        monkeypatch.setattr(ollama_bootstrap, "is_ollama_running", lambda host: zustand["laeuft"])
        monkeypatch.setattr(ollama_bootstrap, "find_ollama_executable", lambda: Path("ollama.exe"))
        monkeypatch.setattr(ollama_bootstrap, "start_ollama_server", start)
        monkeypatch.setattr(ollama_bootstrap, "is_model_available", lambda m, h: True)

        assert ollama_bootstrap.erholen("http://localhost:11434", meldungen.append) is True
        assert any("neu" in m.lower() for m in meldungen) and any("bereit" in m.lower() for m in meldungen)

    def test_ohne_ollama_exe_wird_nicht_heruntergeladen(self, monkeypatch):
        monkeypatch.setattr(ollama_bootstrap, "is_ollama_running", lambda host: False)
        monkeypatch.setattr(ollama_bootstrap, "find_ollama_executable", lambda: None)
        heruntergeladen = []
        monkeypatch.setattr(ollama_bootstrap, "ollama_herunterladen", lambda *a, **k: heruntergeladen.append(1))

        assert ollama_bootstrap.erholen("http://localhost:11434") is False
        assert heruntergeladen == []

    def test_fehlendes_modell_wird_nicht_still_heruntergeladen(self, monkeypatch):
        monkeypatch.setattr(ollama_bootstrap, "is_ollama_running", lambda host: False)
        monkeypatch.setattr(ollama_bootstrap, "find_ollama_executable", lambda: Path("ollama.exe"))
        monkeypatch.setattr(ollama_bootstrap, "start_ollama_server", lambda *a, **k: None)
        monkeypatch.setattr(ollama_bootstrap, "is_model_available", lambda m, h: False)
        gezogen = []
        monkeypatch.setattr(ollama_bootstrap, "pull_model", lambda *a, **k: gezogen.append(1))

        assert ollama_bootstrap.erholen("http://localhost:11434") is False
        assert gezogen == []

    def test_startfehler_gibt_false_und_wirft_nicht(self, monkeypatch):
        monkeypatch.setattr(ollama_bootstrap, "is_ollama_running", lambda host: False)
        monkeypatch.setattr(ollama_bootstrap, "find_ollama_executable", lambda: Path("ollama.exe"))

        def kaputt(*a, **k):
            raise ollama_bootstrap.OllamaBootstrapError("startet nicht")

        monkeypatch.setattr(ollama_bootstrap, "start_ollama_server", kaputt)

        assert ollama_bootstrap.erholen("http://localhost:11434") is False

    def test_nach_gescheitertem_versuch_gibt_es_eine_pause(self, monkeypatch):
        versuche = []
        monkeypatch.setattr(ollama_bootstrap, "is_ollama_running", lambda host: False)
        monkeypatch.setattr(ollama_bootstrap, "find_ollama_executable", lambda: Path("ollama.exe"))

        def kaputt(*a, **k):
            versuche.append(1)
            raise ollama_bootstrap.OllamaBootstrapError("startet nicht")

        monkeypatch.setattr(ollama_bootstrap, "start_ollama_server", kaputt)

        assert ollama_bootstrap.erholen("http://localhost:11434") is False
        assert ollama_bootstrap.erholen("http://localhost:11434") is False  # innerhalb der Pause
        assert len(versuche) == 1

    def test_parallele_aufrufe_starten_nur_einmal(self, monkeypatch):
        zustand = {"laeuft": False}
        starts = []

        def start(host, cb=None, *a):
            starts.append(1)
            time.sleep(0.2)
            zustand["laeuft"] = True

        monkeypatch.setattr(ollama_bootstrap, "is_ollama_running", lambda host: zustand["laeuft"])
        monkeypatch.setattr(ollama_bootstrap, "find_ollama_executable", lambda: Path("ollama.exe"))
        monkeypatch.setattr(ollama_bootstrap, "start_ollama_server", start)
        monkeypatch.setattr(ollama_bootstrap, "is_model_available", lambda m, h: True)
        ergebnisse = []

        threads = [threading.Thread(target=lambda: ergebnisse.append(ollama_bootstrap.erholen("h"))) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert starts == [1] and ergebnisse == [True] * 4
