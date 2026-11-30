from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import ollama_bootstrap


@pytest.fixture(autouse=True)
def _keine_echten_ollama_prozesse_anfassen(monkeypatch, tmp_path):
    """Auf einen leeren Ordner zeigen, damit kein echtes Ollama beendet wird."""
    monkeypatch.setattr(ollama_bootstrap, "_bundled_ollama_dir", lambda: tmp_path)


def test_kein_server_gestartet_ist_no_op(monkeypatch):
    monkeypatch.setattr(ollama_bootstrap, "_server_process", None)
    ollama_bootstrap.stop_ollama_server()  # darf nicht werfen
    assert ollama_bootstrap._server_process is None


def test_bereits_beendeter_prozess_wird_nur_bereinigt(monkeypatch):
    prozess = MagicMock()
    prozess.poll.return_value = 0  # bereits beendet
    monkeypatch.setattr(ollama_bootstrap, "_server_process", prozess)

    ollama_bootstrap.stop_ollama_server()

    prozess.terminate.assert_not_called()
    assert ollama_bootstrap._server_process is None


def test_laufender_prozess_wird_terminiert(monkeypatch):
    prozess = MagicMock()
    prozess.poll.return_value = None  # laeuft noch
    prozess.pid = 1234
    monkeypatch.setattr(ollama_bootstrap, "_server_process", prozess)

    ollama_bootstrap.stop_ollama_server()

    prozess.terminate.assert_called_once()
    prozess.wait.assert_called_once()
    assert ollama_bootstrap._server_process is None


def test_timeout_bei_terminate_fuehrt_zu_kill(monkeypatch):
    import subprocess

    prozess = MagicMock()
    prozess.poll.return_value = None
    prozess.wait.side_effect = subprocess.TimeoutExpired(cmd="ollama", timeout=5)
    monkeypatch.setattr(ollama_bootstrap, "_server_process", prozess)

    ollama_bootstrap.stop_ollama_server()

    prozess.terminate.assert_called_once()
    prozess.kill.assert_called_once()
    assert ollama_bootstrap._server_process is None


def test_unerwarteter_fehler_wird_abgefangen_und_referenz_trotzdem_geleert(monkeypatch):
    prozess = MagicMock()
    prozess.poll.return_value = None
    prozess.terminate.side_effect = OSError("kein Zugriff")
    monkeypatch.setattr(ollama_bootstrap, "_server_process", prozess)

    ollama_bootstrap.stop_ollama_server()  # darf nicht werfen

    assert ollama_bootstrap._server_process is None


class TestServerEnv:
    """Ob ein systemweites OLLAMA_MODELS übernommen wird."""

    def test_ohne_erzwingen_uebernimmt_bestehende_variable(self, monkeypatch, tmp_path):
        monkeypatch.setenv("OLLAMA_MODELS", "D:/fremdes/projekt/models")
        monkeypatch.setattr(ollama_bootstrap, "_models_dir", lambda: tmp_path / "eigene")

        env, _ = ollama_bootstrap._server_env(erzwinge_eigenen_modellordner=False)

        assert env["OLLAMA_MODELS"] == "D:/fremdes/projekt/models"

    def test_erzwungen_ueberschreibt_bestehende_variable(self, monkeypatch, tmp_path):
        monkeypatch.setenv("OLLAMA_MODELS", "D:/fremdes/projekt/models")
        monkeypatch.setattr(ollama_bootstrap, "_models_dir", lambda: tmp_path / "eigene")

        env, models_dir = ollama_bootstrap._server_env(erzwinge_eigenen_modellordner=True)

        assert env["OLLAMA_MODELS"] == str(tmp_path / "eigene")
        assert models_dir == tmp_path / "eigene"

    def test_ohne_bestehende_variable_gleiches_ergebnis_in_beiden_faellen(self, monkeypatch, tmp_path):
        monkeypatch.delenv("OLLAMA_MODELS", raising=False)
        monkeypatch.setattr(ollama_bootstrap, "_models_dir", lambda: tmp_path / "eigene")

        env_normal, _ = ollama_bootstrap._server_env(erzwinge_eigenen_modellordner=False)
        env_erzwungen, _ = ollama_bootstrap._server_env(erzwinge_eigenen_modellordner=True)

        assert env_normal["OLLAMA_MODELS"] == str(tmp_path / "eigene")
        assert env_erzwungen["OLLAMA_MODELS"] == str(tmp_path / "eigene")


class TestNeustartenMitEigenemModellordner:
    def test_ohne_von_briefly_gestarteten_server_wirft(self, monkeypatch):
        monkeypatch.setattr(ollama_bootstrap, "_server_process", None)
        with pytest.raises(ollama_bootstrap.OllamaBootstrapError):
            ollama_bootstrap.neustarten_mit_eigenem_modellordner("http://localhost:11434")

    def test_stoppt_alten_server_und_erzwingt_eigenen_ordner_beim_neustart(self, monkeypatch, tmp_path):
        monkeypatch.setattr(ollama_bootstrap, "_server_process", MagicMock())
        gestoppt = []
        monkeypatch.setattr(ollama_bootstrap, "stop_ollama_server", lambda: gestoppt.append(True))
        monkeypatch.setattr(ollama_bootstrap, "find_ollama_executable", lambda: Path("C:/fake/ollama.exe"))
        monkeypatch.setattr(ollama_bootstrap, "_models_dir", lambda: tmp_path / "eigene")
        monkeypatch.setenv("OLLAMA_MODELS", "D:/fremdes/projekt/models")

        aufruf: dict = {}

        def fake_starten(exe, host, env):
            aufruf["exe"] = exe
            aufruf["host"] = host
            aufruf["env"] = env

        monkeypatch.setattr(ollama_bootstrap, "_server_starten_und_warten", fake_starten)

        ollama_bootstrap.neustarten_mit_eigenem_modellordner("http://localhost:11434")

        assert gestoppt == [True]
        assert aufruf["exe"] == Path("C:/fake/ollama.exe")
        assert aufruf["host"] == "http://localhost:11434"
        assert aufruf["env"]["OLLAMA_MODELS"] == str(tmp_path / "eigene")  # nicht die fremde Variable

    def test_ohne_gefundene_ollama_datei_wirft(self, monkeypatch):
        monkeypatch.setattr(ollama_bootstrap, "_server_process", MagicMock())
        monkeypatch.setattr(ollama_bootstrap, "stop_ollama_server", lambda: None)
        monkeypatch.setattr(ollama_bootstrap, "find_ollama_executable", lambda: None)

        with pytest.raises(ollama_bootstrap.OllamaBootstrapError):
            ollama_bootstrap.neustarten_mit_eigenem_modellordner("http://localhost:11434")


class TestVerwaisteOllamaProzesseBeenden:
    """Reste früherer Sitzungen werden beendet, ein fremdes Ollama nicht."""

    def test_ohne_bundled_exe_wird_wmi_nicht_bemueht(self, monkeypatch, tmp_path):
        monkeypatch.setattr(ollama_bootstrap, "_bundled_ollama_dir", lambda: tmp_path)  # keine ollama.exe drin
        wmi_aufgerufen = []
        monkeypatch.setattr(
            "win32com.client.GetObject", lambda ns: wmi_aufgerufen.append(ns) or MagicMock()
        )

        ollama_bootstrap._verwaiste_eigene_ollama_prozesse_beenden()

        assert wmi_aufgerufen == []

    def test_prozess_mit_passendem_pfad_wird_beendet(self, monkeypatch, tmp_path):
        bundled_dir = tmp_path / "ollama_bin"
        bundled_dir.mkdir()
        exe = bundled_dir / "ollama.exe"
        exe.write_bytes(b"x")
        monkeypatch.setattr(ollama_bootstrap, "_bundled_ollama_dir", lambda: bundled_dir)

        treffer = MagicMock(ProcessId=4321, ExecutablePath=str(exe.resolve()))
        fremder = MagicMock(ProcessId=9999, ExecutablePath=r"C:\Program Files\Ollama\ollama.exe")
        wmi = MagicMock()
        wmi.ExecQuery.return_value = [treffer, fremder]
        monkeypatch.setattr("win32com.client.GetObject", lambda ns: wmi)

        beendet = []
        monkeypatch.setattr(ollama_bootstrap, "_prozess_hart_beenden", lambda pid: beendet.append(pid))

        ollama_bootstrap._verwaiste_eigene_ollama_prozesse_beenden()

        assert beendet == [4321]  # nur der mit passendem Pfad

    def test_keine_treffer_beendet_nichts(self, monkeypatch, tmp_path):
        bundled_dir = tmp_path / "ollama_bin"
        bundled_dir.mkdir()
        (bundled_dir / "ollama.exe").write_bytes(b"x")
        monkeypatch.setattr(ollama_bootstrap, "_bundled_ollama_dir", lambda: bundled_dir)

        wmi = MagicMock()
        wmi.ExecQuery.return_value = [MagicMock(ProcessId=1, ExecutablePath=r"C:\Anderswo\ollama.exe")]
        monkeypatch.setattr("win32com.client.GetObject", lambda ns: wmi)

        beendet = []
        monkeypatch.setattr(ollama_bootstrap, "_prozess_hart_beenden", lambda pid: beendet.append(pid))

        ollama_bootstrap._verwaiste_eigene_ollama_prozesse_beenden()

        assert beendet == []

    def test_wmi_fehler_wird_abgefangen(self, monkeypatch, tmp_path):
        bundled_dir = tmp_path / "ollama_bin"
        bundled_dir.mkdir()
        (bundled_dir / "ollama.exe").write_bytes(b"x")
        monkeypatch.setattr(ollama_bootstrap, "_bundled_ollama_dir", lambda: bundled_dir)
        monkeypatch.setattr(
            "win32com.client.GetObject", MagicMock(side_effect=OSError("kein Zugriff"))
        )

        ollama_bootstrap._verwaiste_eigene_ollama_prozesse_beenden()  # darf nicht werfen

    def test_stop_ollama_server_ruft_verwaiste_bereinigung_immer_auf(self, monkeypatch):
        """Auch ohne eigenen Serverstart wird nach Resten gesucht."""
        monkeypatch.setattr(ollama_bootstrap, "_server_process", None)
        aufgerufen = []
        monkeypatch.setattr(
            ollama_bootstrap, "_verwaiste_eigene_ollama_prozesse_beenden", lambda: aufgerufen.append(True)
        )

        ollama_bootstrap.stop_ollama_server()

        assert aufgerufen == [True]


class TestEnsureReadyBestaetigenCb:
    """Gefragt wird nur bei fremdem Modell auf eigenem Server."""

    def _basis_mocks(self, monkeypatch, *, lief_bereits_vorher: bool, modell_verfuegbar: bool):
        monkeypatch.setattr(ollama_bootstrap, "is_ollama_running", lambda host: lief_bereits_vorher)
        monkeypatch.setattr(
            ollama_bootstrap,
            "start_ollama_server",
            lambda host, status_cb=ollama_bootstrap._noop, progress_cb=ollama_bootstrap._noop: None,
        )
        monkeypatch.setattr(ollama_bootstrap, "check_min_version", lambda host, status_cb=ollama_bootstrap._noop: None)
        monkeypatch.setattr(ollama_bootstrap, "is_model_available", lambda model, host: modell_verfuegbar)
        self.pull_aufrufe = []
        monkeypatch.setattr(
            ollama_bootstrap, "pull_model",
            lambda model, host, status_cb=ollama_bootstrap._noop, progress_cb=ollama_bootstrap._noop: self.pull_aufrufe.append(model),
        )
        self.neustart_aufrufe = []
        monkeypatch.setattr(
            ollama_bootstrap, "neustarten_mit_eigenem_modellordner",
            lambda host, status_cb=ollama_bootstrap._noop: self.neustart_aufrufe.append(host),
        )

    def test_ohne_bestaetigen_cb_unveraendertes_verhalten(self, monkeypatch):
        self._basis_mocks(monkeypatch, lief_bereits_vorher=False, modell_verfuegbar=True)
        ollama_bootstrap.ensure_ready("qwen2.5vl:7b", "http://localhost:11434")
        assert self.pull_aufrufe == ["qwen2.5vl:7b"]
        assert self.neustart_aufrufe == []

    def test_modell_nicht_verfuegbar_fragt_nicht(self, monkeypatch):
        self._basis_mocks(monkeypatch, lief_bereits_vorher=False, modell_verfuegbar=False)
        gefragt = []
        ollama_bootstrap.ensure_ready(
            "qwen2.5vl:7b", "http://localhost:11434", bestaetigen_cb=lambda m: gefragt.append(m) or True
        )
        assert gefragt == []
        assert self.pull_aufrufe == ["qwen2.5vl:7b"]

    def test_gefundenes_modell_bei_ja_wird_ohne_neustart_verwendet(self, monkeypatch):
        self._basis_mocks(monkeypatch, lief_bereits_vorher=False, modell_verfuegbar=True)
        gefragt = []
        ollama_bootstrap.ensure_ready(
            "qwen2.5vl:7b", "http://localhost:11434", bestaetigen_cb=lambda m: gefragt.append(m) or True
        )
        assert gefragt == ["qwen2.5vl:7b"]
        assert self.neustart_aufrufe == []

    def test_gefundenes_modell_bei_nein_erzwingt_neustart_mit_eigenem_ordner(self, monkeypatch):
        self._basis_mocks(monkeypatch, lief_bereits_vorher=False, modell_verfuegbar=True)
        ollama_bootstrap.ensure_ready(
            "qwen2.5vl:7b", "http://localhost:11434", bestaetigen_cb=lambda m: False
        )
        assert self.neustart_aufrufe == ["http://localhost:11434"]

    def test_bereits_laufender_fremder_server_wird_nur_informiert_nicht_gefragt(self, monkeypatch):
        self._basis_mocks(monkeypatch, lief_bereits_vorher=True, modell_verfuegbar=True)
        gefragt = []
        status_meldungen = []
        ollama_bootstrap.ensure_ready(
            "qwen2.5vl:7b", "http://localhost:11434",
            status_cb=status_meldungen.append,
            bestaetigen_cb=lambda m: gefragt.append(m) or True,
        )
        assert gefragt == []
        assert self.neustart_aufrufe == []
        assert any("qwen2.5vl:7b" in s for s in status_meldungen)


class _FakeResponse:
    def __init__(self, daten: bytes, status: int = 200):
        self._daten = daten
        self._pos = 0
        self.status = status
        self.headers = {"Content-Length": str(len(daten))}

    def read(self, n: int = -1) -> bytes:
        block = self._daten[self._pos : self._pos + n] if n >= 0 else self._daten[self._pos :]
        self._pos += len(block)
        return block

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _fake_zip(inhalt: dict[str, bytes]) -> bytes:
    import io
    import zipfile

    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w") as zf:
        for name, daten in inhalt.items():
            zf.writestr(name, daten)
    return puffer.getvalue()


class TestOllamaHerunterladen:
    @pytest.fixture
    def umgebung(self, monkeypatch, tmp_path):
        ziel = tmp_path / "ollama_bin"
        monkeypatch.setattr(ollama_bootstrap, "_bundled_ollama_dir", lambda: ziel)
        monkeypatch.setattr(ollama_bootstrap, "OLLAMA_MIN_FREIER_SPEICHER", 0)
        return ziel

    def test_laedt_prueft_und_entpackt(self, monkeypatch, umgebung):
        import hashlib

        zip_bytes = _fake_zip({"ollama.exe": b"exe", "lib/ollama/x.dll": b"dll"})
        sha = hashlib.sha256(zip_bytes).hexdigest()
        monkeypatch.setattr(ollama_bootstrap, "_ollama_release_info", lambda: (len(zip_bytes), sha))
        monkeypatch.setattr(ollama_bootstrap, "_oeffne_url", lambda url, bereich_ab=0: _FakeResponse(zip_bytes))
        prozente: list = []

        exe = ollama_bootstrap.ollama_herunterladen(progress_cb=prozente.append)

        assert exe == umgebung / "ollama.exe"
        assert exe.read_bytes() == b"exe"
        assert (umgebung / "lib" / "ollama" / "x.dll").is_file()
        assert prozente[-1] == 100
        assert not (umgebung.parent / "ollama_download").exists()  # aufgeräumt

    def test_falsche_pruefsumme_bricht_ab_und_hinterlaesst_kein_ollama_bin(self, monkeypatch, umgebung):
        zip_bytes = _fake_zip({"ollama.exe": b"exe"})
        monkeypatch.setattr(ollama_bootstrap, "_ollama_release_info", lambda: (len(zip_bytes), "0" * 64))
        monkeypatch.setattr(ollama_bootstrap, "_oeffne_url", lambda url, bereich_ab=0: _FakeResponse(zip_bytes))

        with pytest.raises(ollama_bootstrap.OllamaBootstrapError, match="beschädigt"):
            ollama_bootstrap.ollama_herunterladen()

        assert not umgebung.exists()

    def test_zip_ohne_ollama_exe_wird_abgelehnt(self, monkeypatch, umgebung):
        zip_bytes = _fake_zip({"readme.txt": b"x"})
        monkeypatch.setattr(ollama_bootstrap, "_ollama_release_info", lambda: (None, None))
        monkeypatch.setattr(ollama_bootstrap, "_oeffne_url", lambda url, bereich_ab=0: _FakeResponse(zip_bytes))

        with pytest.raises(ollama_bootstrap.OllamaBootstrapError, match="keine ollama.exe"):
            ollama_bootstrap.ollama_herunterladen()

        assert not umgebung.exists()

    def test_zu_wenig_speicherplatz(self, monkeypatch, umgebung):
        monkeypatch.setattr(ollama_bootstrap, "OLLAMA_MIN_FREIER_SPEICHER", 10**18)
        with pytest.raises(ollama_bootstrap.OllamaBootstrapError, match="Speicherplatz"):
            ollama_bootstrap.ollama_herunterladen()

    def test_setzt_abgebrochenen_download_fort(self, monkeypatch, umgebung):
        zip_bytes = _fake_zip({"ollama.exe": b"exe"})
        haelfte = len(zip_bytes) // 2
        arbeitsordner = umgebung.parent / "ollama_download"
        arbeitsordner.mkdir()
        (arbeitsordner / (ollama_bootstrap.OLLAMA_ASSET_NAME + ".part")).write_bytes(zip_bytes[:haelfte])
        monkeypatch.setattr(ollama_bootstrap, "_ollama_release_info", lambda: (len(zip_bytes), None))
        angefragt: list = []

        def fake_open(url, bereich_ab=0):
            angefragt.append(bereich_ab)
            return _FakeResponse(zip_bytes[bereich_ab:], status=206)

        monkeypatch.setattr(ollama_bootstrap, "_oeffne_url", fake_open)

        ollama_bootstrap.ollama_herunterladen()

        assert angefragt == [haelfte]
        assert (umgebung / "ollama.exe").read_bytes() == b"exe"

    def test_netzwerkfehler_wird_zu_bootstrap_fehler(self, monkeypatch, umgebung):
        import urllib.error

        monkeypatch.setattr(ollama_bootstrap, "_ollama_release_info", lambda: (None, None))

        def kaputt(url, bereich_ab=0):
            raise urllib.error.URLError("kein Netz")

        monkeypatch.setattr(ollama_bootstrap, "_oeffne_url", kaputt)

        with pytest.raises(ollama_bootstrap.OllamaBootstrapError) as info:
            ollama_bootstrap.ollama_herunterladen()
        assert info.value.hilfe_url == ollama_bootstrap.OLLAMA_DOWNLOAD_SEITE


def test_start_ollama_server_laedt_herunter_wenn_nirgends_ollama(monkeypatch, tmp_path):
    exe = tmp_path / "ollama.exe"
    monkeypatch.setattr(ollama_bootstrap, "is_ollama_running", lambda host: False)
    monkeypatch.setattr(ollama_bootstrap, "find_ollama_executable", lambda: None)
    monkeypatch.setattr(ollama_bootstrap, "ollama_herunterladen", lambda status_cb, progress_cb: exe)
    monkeypatch.setattr(ollama_bootstrap, "_server_env", lambda erzwinge_eigenen_modellordner, host=None: ({}, tmp_path))
    gestartet: list = []
    monkeypatch.setattr(ollama_bootstrap, "_server_starten_und_warten", lambda e, h, env: gestartet.append(e))

    ollama_bootstrap.start_ollama_server("http://localhost:11434")

    assert gestartet == [exe]


class TestServerEnvHost:
    def test_server_lauscht_dort_wo_briefly_ihn_sucht_statt_der_systemweiten_variable(self, monkeypatch, tmp_path):
        monkeypatch.setenv("OLLAMA_HOST", "100.122.40.101:11434")  # z. B. Adresse eines anderen Rechners
        monkeypatch.setattr(ollama_bootstrap, "_models_dir", lambda: tmp_path / "m")

        env, _ = ollama_bootstrap._server_env(False, host="http://localhost:11434")

        assert env["OLLAMA_HOST"] == "localhost:11434"

    def test_ohne_host_bleibt_die_umgebung_wie_sie_ist(self, monkeypatch, tmp_path):
        monkeypatch.setenv("OLLAMA_HOST", "1.2.3.4:5")
        monkeypatch.setattr(ollama_bootstrap, "_models_dir", lambda: tmp_path / "m")

        env, _ = ollama_bootstrap._server_env(False)

        assert env["OLLAMA_HOST"] == "1.2.3.4:5"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-Job-Objekte")
def test_stop_beendet_auch_die_modell_prozesse(monkeypatch):
    """Echte Prozesse: ein "Server", der wie Ollama einen eigenen Kindprozess
    startet. Nach dem Stoppen darf keiner von beiden mehr laufen."""
    import win32api
    import win32con
    import win32event

    code = ("import subprocess, sys, time; sys.stdin.readline(); "
            "k = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            "print(k.pid, flush=True); time.sleep(60)")
    # _base_executable: der Starter der venv wäre selbst schon ein Zwischenprozess.
    server = subprocess.Popen([sys._base_executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    monkeypatch.setattr(ollama_bootstrap, "_verwaiste_eigene_ollama_prozesse_beenden", lambda: None)
    monkeypatch.setattr(ollama_bootstrap, "_server_process", server)
    monkeypatch.setattr(ollama_bootstrap, "_server_job", ollama_bootstrap._job_fuer(server))
    kind = None
    try:
        print(file=server.stdin)  # los: jetzt den Kindprozess starten
        server.stdin.flush()
        kind = win32api.OpenProcess(win32con.SYNCHRONIZE | win32con.PROCESS_TERMINATE, False, int(server.stdout.readline()))

        ollama_bootstrap.stop_ollama_server()

        assert server.poll() is not None
        assert win32event.WaitForSingleObject(kind, 5000) == win32event.WAIT_OBJECT_0
    finally:
        server.kill()
        if kind is not None:
            if win32event.WaitForSingleObject(kind, 0) != win32event.WAIT_OBJECT_0:
                win32api.TerminateProcess(kind, 1)
            win32api.CloseHandle(kind)


@pytest.mark.parametrize("eigener_ordner", [True, False])
def test_eigener_server_ohne_cloud(monkeypatch, tmp_path, eigener_ordner):
    """Auch eine anderslautende Systemvariable ändert daran nichts."""
    monkeypatch.setenv("OLLAMA_NO_CLOUD", "0")
    monkeypatch.setenv("BRIEFLY_OLLAMA_MODELS_DIR", str(tmp_path))

    env, _ = ollama_bootstrap._server_env(eigener_ordner, host="http://127.0.0.1:11434")

    assert env["OLLAMA_NO_CLOUD"] == "1"
