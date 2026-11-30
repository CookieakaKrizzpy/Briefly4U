"""Tests für update_check.py."""
from __future__ import annotations

import hashlib
import io
import json
import urllib.error
from pathlib import Path

import pytest

import update_check
from update_check import UpdateFehler, UpdateInfo

URL = update_check.DOWNLOAD_PREFIX + "1.3.0/Briefly-Setup-1.3.0.exe"


class _Antwort(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _release(tag="1.3.0", assets=None):
    return {"tag_name": tag, "html_url": f"https://github.com/x/y/releases/tag/{tag}", "assets": assets or []}


def _asset(name="Briefly-Setup-1.3.0.exe", url=URL, size=100, sha="a" * 64):
    return {"name": name, "browser_download_url": url, "size": size, "digest": f"sha256:{sha}"}


def _api(monkeypatch, daten=None, fehler=None):
    def fake(request, timeout=None):
        if fehler is not None:
            raise fehler
        return _Antwort(json.dumps(daten).encode("utf-8"))

    monkeypatch.setattr(update_check.urllib.request, "urlopen", fake)


@pytest.fixture(autouse=True)
def _version(monkeypatch):
    monkeypatch.setattr(update_check, "aktuelle_version", lambda: "1.2.0")


class TestPruefe:
    def test_neuere_version_ist_update_mit_installer_daten(self, monkeypatch):
        _api(monkeypatch, _release(assets=[_asset()]))

        ergebnis = update_check.pruefe()

        assert ergebnis.status == "update"
        assert ergebnis.info.version == "1.3.0"
        assert ergebnis.info.direkt_installierbar
        assert ergebnis.info.installer_sha256 == "a" * 64 and ergebnis.info.installer_groesse == 100

    def test_gleiche_version_ist_aktuell(self, monkeypatch):
        _api(monkeypatch, _release("1.2.0"))
        assert update_check.pruefe().status == "aktuell"

    def test_aeltere_version_ist_aktuell(self, monkeypatch):
        _api(monkeypatch, _release("1.1.1"))
        assert update_check.pruefe().status == "aktuell"

    def test_privates_repo_404_ist_fehler_und_nicht_aktuell(self, monkeypatch):
        _api(monkeypatch, fehler=urllib.error.HTTPError(update_check.API_URL, 404, "Not Found", {}, None))

        ergebnis = update_check.pruefe()

        assert ergebnis.status == "fehler" and "nicht öffentlich" in ergebnis.fehler

    def test_rate_limit_403(self, monkeypatch):
        _api(monkeypatch, fehler=urllib.error.HTTPError(update_check.API_URL, 403, "Forbidden", {}, None))
        assert "begrenzt" in update_check.pruefe().fehler

    def test_kein_netz_ist_fehler(self, monkeypatch):
        _api(monkeypatch, fehler=urllib.error.URLError("kein Netz"))
        ergebnis = update_check.pruefe()
        assert ergebnis.status == "fehler" and "Verbindung" in ergebnis.fehler

    def test_timeout_und_kaputtes_json_werfen_nicht(self, monkeypatch):
        _api(monkeypatch, fehler=TimeoutError("zu langsam"))
        assert update_check.pruefe().status == "fehler"
        monkeypatch.setattr(update_check.urllib.request, "urlopen", lambda r, timeout=None: _Antwort(b"{kaputt"))
        assert update_check.pruefe().status == "fehler"

    def test_antwort_ohne_tag_ist_fehler(self, monkeypatch):
        _api(monkeypatch, {"assets": []})
        assert update_check.pruefe().status == "fehler"

    def test_pruefe_auf_update_gibt_info_nur_bei_update(self, monkeypatch):
        _api(monkeypatch, _release(assets=[_asset()]))
        assert update_check.pruefe_auf_update().version == "1.3.0"
        _api(monkeypatch, _release("1.2.0"))
        assert update_check.pruefe_auf_update() is None
        _api(monkeypatch, fehler=urllib.error.URLError("x"))
        assert update_check.pruefe_auf_update() is None


class TestInstallerAsset:
    def test_asset_von_fremder_adresse_wird_ignoriert(self, monkeypatch):
        _api(monkeypatch, _release(assets=[_asset(url="https://evil.example/Briefly-Setup-1.3.0.exe")]))
        info = update_check.pruefe().info
        assert not info.direkt_installierbar and info.installer_url is None

    def test_unpassender_dateiname_wird_ignoriert(self, monkeypatch):
        _api(monkeypatch, _release(assets=[_asset(name="Briefly-1.3.0-windows.zip")]))
        assert not update_check.pruefe().info.direkt_installierbar

    def test_ohne_pruefsumme_kein_direktes_update(self, monkeypatch):
        asset = _asset()
        asset["digest"] = None
        _api(monkeypatch, _release(assets=[asset]))
        info = update_check.pruefe().info
        assert info.installer_url and not info.direkt_installierbar

    def test_dateinamen_muster(self):
        ok = update_check.INSTALLER_NAME_RE
        assert ok.match("Briefly-Setup-1.2.0.exe") and ok.match("Briefly-Setup-10.20.30.exe")
        for schlecht in ("Briefly-Setup-1.2.0.exe.zip", "..\\Briefly-Setup-1.2.0.exe", "setup.exe", "Briefly-Setup-.exe"):
            assert not ok.match(schlecht)


class TestInstallerHerunterladen:
    def _info(self, daten: bytes, **kw):
        basis = dict(
            version="1.3.0", release_url="x", installer_url=URL, installer_name="Briefly-Setup-1.3.0.exe",
            installer_groesse=len(daten), installer_sha256=hashlib.sha256(daten).hexdigest(),
        )
        basis.update(kw)
        return UpdateInfo(**basis)

    def _download(self, monkeypatch, daten: bytes):
        monkeypatch.setattr(update_check.urllib.request, "urlopen", lambda r, timeout=None: _Antwort(daten))

    def test_geprueft_und_am_zielort(self, monkeypatch, tmp_path):
        daten = b"INSTALLER" * 1000
        self._download(monkeypatch, daten)
        stand = []

        ziel = update_check.installer_herunterladen(self._info(daten), stand.append, ziel_ordner=tmp_path)

        assert ziel == tmp_path / "Briefly-Setup-1.3.0.exe" and ziel.read_bytes() == daten
        assert stand[-1] == 1.0 and not (tmp_path / "Briefly-Setup-1.3.0.exe.part").exists()

    def test_falsche_pruefsumme_hinterlaesst_nichts(self, monkeypatch, tmp_path):
        daten = b"INSTALLER" * 1000
        self._download(monkeypatch, b"MANIPULIERT" * 900)

        with pytest.raises(UpdateFehler, match="beschädigt"):
            update_check.installer_herunterladen(self._info(daten), ziel_ordner=tmp_path)

        assert list(tmp_path.iterdir()) == []

    def test_falsche_groesse_wird_abgelehnt(self, monkeypatch, tmp_path):
        daten = b"INSTALLER" * 1000
        self._download(monkeypatch, daten[:-5])  # abgeschnitten
        with pytest.raises(UpdateFehler, match="beschädigt"):
            update_check.installer_herunterladen(self._info(daten), ziel_ordner=tmp_path)
        assert list(tmp_path.iterdir()) == []

    def test_netzwerkfehler(self, monkeypatch, tmp_path):
        def kaputt(r, timeout=None):
            raise urllib.error.URLError("weg")

        monkeypatch.setattr(update_check.urllib.request, "urlopen", kaputt)
        with pytest.raises(UpdateFehler, match="fehlgeschlagen"):
            update_check.installer_herunterladen(self._info(b"x" * 10), ziel_ordner=tmp_path)

    def test_fremde_adresse_wird_nie_geladen(self, monkeypatch, tmp_path):
        geladen = []
        monkeypatch.setattr(update_check.urllib.request, "urlopen", lambda r, timeout=None: geladen.append(1))
        info = self._info(b"x" * 10, installer_url="https://evil.example/Briefly-Setup-1.3.0.exe")

        with pytest.raises(UpdateFehler, match="erwarteten Adresse"):
            update_check.installer_herunterladen(info, ziel_ordner=tmp_path)
        assert geladen == []

    def test_ohne_pruefsumme_wird_nicht_geladen(self, tmp_path):
        info = self._info(b"x" * 10, installer_sha256=None)
        with pytest.raises(UpdateFehler, match="keinen prüfbaren"):
            update_check.installer_herunterladen(info, ziel_ordner=tmp_path)

    def test_zu_wenig_speicherplatz(self, monkeypatch, tmp_path):
        monkeypatch.setattr(update_check.shutil, "disk_usage", lambda p: type("U", (), {"free": 10})())
        with pytest.raises(UpdateFehler, match="Speicherplatz"):
            update_check.installer_herunterladen(self._info(b"x" * 1000), ziel_ordner=tmp_path)

    def test_vorhandene_alte_datei_wird_ersetzt(self, monkeypatch, tmp_path):
        (tmp_path / "Briefly-Setup-1.3.0.exe").write_bytes(b"ALT")
        daten = b"NEU" * 100
        self._download(monkeypatch, daten)

        ziel = update_check.installer_herunterladen(self._info(daten), ziel_ordner=tmp_path)

        assert ziel.read_bytes() == daten


class TestSelbstInstallieren:
    def test_nur_bei_gebauter_und_installierter_version(self, monkeypatch, tmp_path):
        monkeypatch.setattr(update_check, "app_base_dir", lambda: tmp_path)
        monkeypatch.setattr(update_check.sys, "frozen", False, raising=False)
        assert update_check.kann_selbst_installieren() is False  # Quellcode-Betrieb

        monkeypatch.setattr(update_check.sys, "frozen", True, raising=False)
        assert update_check.kann_selbst_installieren() is False  # entpackte Kopie ohne Uninstaller

        (tmp_path / "unins000.exe").write_bytes(b"x")
        assert update_check.kann_selbst_installieren() is True

    def test_installer_wird_still_und_losgeloest_gestartet(self, monkeypatch, tmp_path):
        aufrufe = []
        monkeypatch.setattr(update_check.subprocess, "Popen", lambda cmd, **kw: aufrufe.append((cmd, kw)))

        update_check.installer_starten(tmp_path / "Briefly-Setup-1.3.0.exe")

        cmd, kw = aufrufe[0]
        assert cmd[0].endswith("Briefly-Setup-1.3.0.exe") and "/SILENT" in cmd and "/CLOSEAPPLICATIONS" in cmd
        assert kw["creationflags"] & 0x00000008  # DETACHED_PROCESS: überlebt das Beenden von Briefly

    def test_startfehler_wird_zu_update_fehler(self, monkeypatch, tmp_path):
        def kaputt(*a, **k):
            raise OSError("gesperrt")

        monkeypatch.setattr(update_check.subprocess, "Popen", kaputt)
        with pytest.raises(UpdateFehler, match="gesperrt"):
            update_check.installer_starten(Path("x.exe"))
