"""Symbol neben der Uhr, Einzelstart des Fensters und die Packlisten."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

import pytest

import logging_setup
import support
import ui_fenster
import ui_tray
from single_instance import SingleInstance, name_fuer_ordner
from ui_tray import Fensterhaltung

PROJEKT = Path(__file__).resolve().parent.parent


class Betrieb:
    def __init__(self, art: str = "aktiv") -> None:
        self.art = art

    def stand(self) -> dict:
        return {"art": self.art}

    def pausieren(self) -> None:
        self.art = "pausiert"

    def fortsetzen(self) -> None:
        self.art = "aktiv"


class Fenster:
    def __init__(self) -> None:
        self.ablauf: list[str] = []
        self.on_top = False

    def __getattr__(self, name: str):
        if name in ("show", "hide", "restore", "destroy"):
            return lambda: self.ablauf.append(name)
        raise AttributeError(name)


class Icon:
    def __init__(self, _name, bild, titel, menu) -> None:
        self.bild, self.titel, self.menu = bild, titel, menu
        self.laeuft, self.hinweise, self.menue_neu = False, [], 0

    def run_detached(self) -> None:
        self.laeuft = True

    def stop(self) -> None:
        self.laeuft = False

    def notify(self, text, titel) -> None:
        self.hinweise.append(text)

    def update_menu(self) -> None:
        self.menue_neu += 1


def _haltung(art: str = "aktiv", icon_fabrik=Icon) -> Fensterhaltung:
    haltung = Fensterhaltung(Betrieb(art), ui_fenster.SYMBOL, icon_fabrik=icon_fabrik)
    haltung.fenster = Fenster()
    return haltung


def _warte(bedingung) -> None:
    ende = time.time() + 5
    while not bedingung():
        assert time.time() < ende
        time.sleep(0.01)


class TestFensterhaltung:
    def test_schliessen_versteckt_und_weist_einmal_darauf_hin(self):
        h = _haltung()
        assert h.starten()

        assert h.beim_schliessen() is False
        _warte(lambda: h._icon.hinweise)
        assert h.beim_schliessen() is False
        _warte(lambda: h.fenster.ablauf.count("hide") == 2)

        assert len(h._icon.hinweise) == 1 and "destroy" not in h.fenster.ablauf

    def test_ohne_symbol_beendet_schliessen(self):
        def kaputt(*_a):
            raise OSError("kein Infobereich")

        h = _haltung(icon_fabrik=kaputt)

        assert h.starten() is False
        assert h.beim_schliessen() is True

    def test_beenden_laesst_das_fenster_wirklich_zu(self):
        h = _haltung()
        h.starten()

        h.beenden()

        assert h.beim_schliessen() is True and h.fenster.ablauf == ["destroy"]

    def test_menue(self):
        h = _haltung()
        h.starten()
        eintraege = [e for e in h._icon.menu.items if str(e.text) != "- - - -"]
        assert [e.text for e in eintraege] == ["Öffnen", "Verarbeitung pausieren", "Beenden"]
        assert eintraege[0].default

        h.umschalten()
        assert h.betrieb.art == "pausiert" and h.umschalt_text() == "Eingang hier verarbeiten"
        h.umschalten()
        assert h.betrieb.art == "aktiv" and h._icon.menue_neu == 2

    @pytest.mark.parametrize("art, text", [("fremd", "pausieren"), ("vorbereitung", "pausieren"), ("fehler", "verarbeiten")])
    def test_umschalttext(self, art, text):
        assert text in _haltung(art).umschalt_text()

    def test_zeigen_und_stoppen(self):
        h = _haltung()
        h.starten()
        icon = h._icon

        h.zeigen()
        h.stoppen()
        h.stoppen()

        assert h.fenster.ablauf == ["show", "restore"]
        assert not icon.laeuft and not h.verfuegbar

    def test_echtes_symbolbild(self):
        h = _haltung()
        h.starten()

        assert max(h._icon.bild.size) <= 64 and h._icon.titel == ui_tray.TITEL


class TestEinzelstart:
    def test_zweiter_start_holt_das_erste_fenster(self, isolierte_umgebung, monkeypatch):
        monkeypatch.setattr(ui_fenster, "setup_logging", lambda *a, **k: None)
        monkeypatch.setattr(ui_fenster, "_starte_fenster", lambda *a: pytest.fail("darf kein zweites Fenster öffnen"))
        erstes = SingleInstance(f"{name_fuer_ordner(isolierte_umgebung.resolve())}-fenster")
        try:
            assert ui_fenster.main(["--daten", str(isolierte_umgebung)]) == 0
            assert erstes.anfrage_pruefen()
        finally:
            erstes.close()

    def test_erster_start_gibt_die_sperre_wieder_frei(self, isolierte_umgebung, monkeypatch):
        aufrufe = []
        monkeypatch.setattr(ui_fenster, "setup_logging", lambda *a, **k: None)
        monkeypatch.setattr(ui_fenster, "_starte_fenster", lambda ordner, name, einzel, versteckt: aufrufe.append(versteckt) or 0)

        assert ui_fenster.main(["--daten", str(isolierte_umgebung), "--versteckt"]) == 0

        assert aufrufe == [True]
        danach = SingleInstance(f"{name_fuer_ordner(isolierte_umgebung.resolve())}-fenster")
        assert not danach.already_running
        danach.close()

    def test_ohne_webview2_nur_hinweis(self, isolierte_umgebung, monkeypatch):
        hinweise = []
        monkeypatch.setattr(ui_fenster, "setup_logging", lambda *a, **k: None)
        monkeypatch.setattr(ui_fenster, "webview2_vorhanden", lambda: False)
        monkeypatch.setattr(ui_fenster, "melde_fehlendes_webview2", lambda: hinweise.append(1))

        assert ui_fenster.main(["--daten", str(isolierte_umgebung)]) == 1
        assert hinweise == [1] and not (isolierte_umgebung / "briefly.db").exists()


class TestVollbild:
    class Haltung:
        def __init__(self) -> None:
            self.ausgefuehrt: list = []

        def _im_fensterthread(self, tun) -> bool:
            self.ausgefuehrt.append(tun)
            return True

    def test_bruecke(self):
        haltung = self.Haltung()
        vollbild = ui_tray.Vollbild(haltung)
        bruecke = ui_fenster.Bruecke(None, vollbild=vollbild)

        assert bruecke.fenster_stand() == {"ok": True, "vollbild": False}
        for aktion in ui_tray.Vollbild.AKTIONEN:
            assert bruecke.fenster_steuern(aktion) == {"ok": True}
        assert len(haltung.ausgefuehrt) == 4
        assert bruecke.fenster_steuern("loeschen")["ok"] is False and len(haltung.ausgefuehrt) == 4
        vollbild.aktiv = True
        assert bruecke.fenster_stand()["vollbild"] is True

    def test_ohne_vollbild(self):
        bruecke = ui_fenster.Bruecke(None)

        assert bruecke.fenster_stand()["vollbild"] is False and bruecke.fenster_steuern("vollbild")["ok"]

    def test_schliessen_wirkt_wie_das_x(self):
        gerufen: list = []
        formular = type("F", (), {"Close": lambda self: gerufen.append("close")})()

        ui_tray.Vollbild(self.Haltung())._ausfuehren(formular, "schliessen")

        assert gerufen == ["close"]


class TestOhneNetz:
    """Die Oberflächen-Komponente darf nicht von sich aus ins Netz."""

    def test_schalter(self, monkeypatch):
        monkeypatch.setenv(ui_fenster.WEBVIEW2_SCHALTER, "--eigener-schalter")

        ui_fenster.webview2_vom_netz_trennen()
        ui_fenster.webview2_vom_netz_trennen()  # nicht doppelt

        wert = os.environ[ui_fenster.WEBVIEW2_SCHALTER]
        assert wert.startswith("--eigener-schalter ") and wert.count("--host-resolver-rules") == 1
        assert 'MAP * ~NOTFOUND' in wert and "--disable-component-update" in wert
        # Ein zweites --disable-features würde den Schalter von pywebview überschreiben.
        assert "--disable-features" not in wert

    def test_vor_dem_fenster(self):
        quelle = (PROJEKT / "ui_fenster.py").read_text(encoding="utf-8")
        start = quelle[quelle.index("def _starte_fenster"):]

        assert start.index("webview2_vom_netz_trennen()") < start.index("webview.create_window(")


class TestPacken:
    def test_ein_programm_im_installer(self):
        spec = (PROJEKT / "Briefly.spec").read_text(encoding="utf-8")
        iss = (PROJEKT / "installer" / "Briefly.iss").read_text(encoding="utf-8")

        assert '"ui_fenster.py"' in spec and 'name="Briefly"' in spec and '("ui", "ui")' in spec
        assert spec.count("Analysis(") == 1 and "gui.py" not in spec
        assert '""{app}\\Briefly.exe"" --versteckt' in iss
        # BrieflyNeu.exe kommt nur noch zum Aufräumen vor
        assert [z for z in iss.splitlines() if "BrieflyNeu.exe" in z] == ['Type: files; Name: "{app}\\BrieflyNeu.exe"']
        # Aufgeräumt werden nur Programmdateien, nie der Programmordner mit den Daten
        loeschen = iss.split("[InstallDelete]")[1].split("[Files]")[0]
        assert 'Name: "{app}"' not in loeschen and "{app}\\*" not in loeschen
        # Nutzerdaten gehören nie in den Installer
        ausschluss = re.search(r'Excludes: "([^"]+)"', iss).group(1)
        assert all(x in ausschluss for x in ("briefly.db", ".env", "settings.json", "logs", "ollama_bin"))

    def test_eigene_protokolldatei_kommt_mit_in_den_export(self, tmp_path):
        for name in ("briefly.log", "briefly.log.1", "briefly-fenster.log", "anderes.txt"):
            (tmp_path / name).write_text("x")

        assert [p.name for p in support.log_dateien(tmp_path)] == ["briefly-fenster.log", "briefly.log", "briefly.log.1"]

    def test_setup_logging_dateiname(self, tmp_path, monkeypatch):
        ziele = []
        monkeypatch.setattr(logging_setup, "create_file_handler", lambda p, *a: ziele.append(p.name) or logging_setup.logging.NullHandler())
        monkeypatch.setattr(logging_setup.logging, "basicConfig", lambda **k: None)
        monkeypatch.setattr(logging_setup, "install_exception_hooks", lambda: None)

        logging_setup.setup_logging(tmp_path)
        logging_setup.setup_logging(tmp_path, dateiname="briefly-fenster.log")

        assert ziele == ["briefly.log", "briefly-fenster.log"]
