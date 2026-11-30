"""Tests für ui_einstellungen.py. Passwortspeicher,
Netz und Mailversand sind ersetzt, Dateien und Datenbank echt."""
from __future__ import annotations

import json
import os
from datetime import date, timedelta
from pathlib import Path

import pytest

import config
import handy_sync
import ui_einstellungen
import ui_fenster
from database import Database
from eingang import Nachfrage
from mail_versand import MailFehler
from ui_einstellungen import Einstellungen, EinstellungsFehler


class Handy:
    def __init__(self) -> None:
        self.status, self.mail_status = "Noch nicht synchronisiert.", "Noch nichts gesendet."
        self.gestartet: list[bool] = []
        self.zurueckgesetzt = 0
        self.alle = 0

    def starten(self, _db, erzwingen: bool = False) -> None:
        self.gestartet.append(erzwingen)

    def zuruecksetzen(self) -> None:
        self.zurueckgesetzt += 1

    def warte(self) -> None:
        pass

    def mail_einmal(self, _db, alle: bool = False) -> None:
        self.alle += alle
        self.mail_status = "2 gesendet"


class Betrieb:
    class Eingang:
        aktiv = True

        def __init__(self) -> None:
            self.volltext = 0

        def volltext_starten(self) -> None:
            self.volltext += 1

    def __init__(self) -> None:
        self.eingang = self.Eingang()
        self.art = "aktiv"
        self.ablauf: list[str] = []

    def stand(self) -> dict:
        return {"art": self.art}

    def pausieren(self) -> None:
        self.ablauf.append("pause")

    def fortsetzen(self) -> None:
        self.ablauf.append("weiter")


class Umgebung:
    def __init__(self, ordner: Path, speicher: dict) -> None:
        self.ordner, self.speicher = ordner, speicher
        for name in ("Eingang", "Archiv", "Neu"):
            (ordner / name).mkdir()
        (ordner / "settings.json").write_text(
            json.dumps({"eingangsordner": str(ordner / "Eingang"), "zielordner": str(ordner / "Archiv")}), encoding="utf-8"
        )
        self.db = Database()
        self.handy, self.betrieb = Handy(), Betrieb()
        self.e = Einstellungen(self.db, self.handy, self.betrieb)

    def werte(self, **aenderungen) -> dict:
        s = self.e.stand()
        return {
            "provider": s["erkennung"]["provider"], "modell": s["erkennung"]["modell"], "apiKey": "",
            "volltext": s["erkennung"]["volltext"], "schwelle": s["erkennung"]["schwelle"],
            "empfaenger": s["erkennung"]["empfaenger"], "vorlauf": s["erinnerung"]["vorlauf"],
            "kalender": s["erinnerung"]["kalender"], **aenderungen,
        }

    def env(self) -> str:
        pfad = self.ordner / ".env"
        return pfad.read_text(encoding="utf-8") if pfad.is_file() else ""


@pytest.fixture
def u(isolierte_umgebung, monkeypatch):
    for schluessel in config.EINSTELLBARE_ENV_SCHLUESSEL:
        monkeypatch.delenv(schluessel, raising=False)
    speicher: dict[str, str] = {}
    monkeypatch.setattr(ui_einstellungen.geheimnisse, "lesen", speicher.get)
    monkeypatch.setattr(ui_einstellungen.geheimnisse, "speichern", speicher.__setitem__)
    monkeypatch.setattr(ui_einstellungen.geheimnisse, "loeschen", lambda n: speicher.pop(n, None))
    monkeypatch.setattr(ui_einstellungen.kalender_feed, "starten", lambda _db: None)
    monkeypatch.setattr(ui_einstellungen.kalender_feed, "stoppen", lambda: None)
    return Umgebung(isolierte_umgebung, speicher)


class TestAnzeige:
    def test_stand_ohne_geheimnisse(self, u):
        u.speicher.update({handy_sync.PASSWORT_MAIL: "GEHEIM-MAIL", handy_sync.PASSWORT_ICLOUD: "GEHEIM-APPLE"})
        os.environ["ANTHROPIC_API_KEY"] = "GEHEIM-KEY"

        stand = u.e.stand()

        assert stand["handy"]["mail"]["passwortGesetzt"] and stand["handy"]["icloud"]["passwortGesetzt"]
        assert stand["erkennung"]["apiKeyGesetzt"] and "GEHEIM" not in json.dumps(stand)
        assert stand["ordner"]["eingang"].endswith("Eingang") and stand["handy"]["mail"]["aktiv"] is False


class TestOrdner:
    def test_aendern_startet_die_verarbeitung_neu(self, u):
        u.e.setze_ordner("eingang", str(u.ordner / "Neu"))

        assert u.e.stand()["ordner"]["eingang"].endswith("Neu") and u.betrieb.ablauf == ["pause", "weiter"]

    def test_pausiert_bleibt_pausiert(self, u):
        u.betrieb.art = "pausiert"

        u.e.setze_ordner("eingang", str(u.ordner / "Neu"))

        assert u.betrieb.ablauf == []

    def test_zielordner_ohne_neustart(self, u):
        u.e.setze_ordner("ziel", str(u.ordner / "Neu"))

        assert u.e.ordner("ziel").endswith("Neu") and u.betrieb.ablauf == []

    @pytest.mark.parametrize("art, name", [("eingang", "Archiv"), ("ziel", "Eingang"), ("ziel", "gibtsnicht"), ("x", "Neu")])
    def test_ungueltig(self, u, art, name):
        with pytest.raises(EinstellungsFehler):
            u.e.setze_ordner(art, str(u.ordner / name))
        assert u.e.stand()["ordner"]["ziel"].endswith("Archiv")


class TestSpeichern:
    def test_einfache_werte_ohne_rueckfrage_und_ohne_neustart(self, u):
        u.e.speichern(u.werte(schwelle=85, empfaenger="Erika", vorlauf="3", kalender="thunderbird"))

        assert config.get_konfidenz_schwelle() == 0.85 and config.get_erinnerung_vorlauf_tage() == 3
        assert config.get_standard_empfaenger() == "Erika" and config.get_kalender_anbindung() == "thunderbird"
        assert u.betrieb.ablauf == [] and "BRIEFLY_STANDARD_EMPFAENGER=Erika" in u.env()

    @pytest.mark.parametrize("aenderung, text", [({"modell": "qwen2.5vl:3b"}, "heruntergeladen"), ({"provider": "anthropic"}, "Anthropic")])
    def test_folgenreiches_erst_nach_bestaetigung(self, u, aenderung, text):
        with pytest.raises(Nachfrage, match=text):
            u.e.speichern(u.werte(**aenderung))
        assert u.env() == "" and u.betrieb.ablauf == []

        u.e.speichern(u.werte(**aenderung), bestaetigt=True)

        assert u.betrieb.ablauf == ["pause", "weiter"]

    @pytest.mark.parametrize("aenderung", [
        {"schwelle": 101}, {"schwelle": "x"}, {"vorlauf": "-1"}, {"vorlauf": ""}, {"provider": "x"},
        {"modell": "mit leerzeichen"}, {"modell": ""}, {"kalender": "google"},
        {"empfaenger": "A\nBRIEFLY_PROVIDER=anthropic"}, {"apiKey": "a\r\nB=1"},
    ])
    def test_ungueltiges_aendert_nichts(self, u, aenderung):
        with pytest.raises(EinstellungsFehler):
            u.e.speichern(u.werte(**aenderung), bestaetigt=True)
        assert u.env() == ""

    def test_api_key_nur_wenn_angegeben(self, u):
        u.e.speichern(u.werte(apiKey="sk-test"))
        u.e.speichern(u.werte())

        assert u.env().count("ANTHROPIC_API_KEY=sk-test") == 1

    def test_volltext_wieder_ein(self, u):
        u.e.speichern(u.werte(volltext=False))
        assert u.betrieb.eingang.volltext == 0
        u.e.speichern(u.werte(volltext=True))
        assert u.betrieb.eingang.volltext == 1

    def test_outlook_traegt_nach(self, u, monkeypatch):
        gerufen = []
        monkeypatch.setattr(ui_einstellungen.kalender_sync, "alle_nachtragen", gerufen.append)
        monkeypatch.setattr(ui_einstellungen.threading, "Thread", _Sofort)

        u.e.speichern(u.werte(kalender="outlook"))

        assert gerufen == [u.db]


class _Sofort:
    def __init__(self, target, args=(), **_k) -> None:
        self._lauf = lambda: target(*args)

    def start(self) -> None:
        self._lauf()


class TestMail:
    FORM = {"aktiv": True, "anbieter": "gmail", "benutzer": "erika@example.org", "passwort": "abcd efgh", "empfaenger": ""}

    def test_speichern(self, u):
        u.e.mail_speichern({**self.FORM, "absender": True})

        assert u.speicher[handy_sync.PASSWORT_MAIL] == "abcdefgh" and "abcdefgh" not in u.env()
        assert config.ist_mail_aktiv() and config.should_sende_absender() and u.handy.gestartet == [False]

    @pytest.mark.parametrize("aenderung", [
        {"benutzer": "keine-adresse"}, {"passwort": ""}, {"empfaenger": "x y"}, {"anbieter": "yahoo"},
        {"benutzer": "a@b.de\nX=1"},
    ])
    def test_ungueltig(self, u, aenderung):
        with pytest.raises(EinstellungsFehler):
            u.e.mail_speichern({**self.FORM, **aenderung})
        assert u.speicher == {} and u.env() == ""

    def test_testmail_nutzt_gespeichertes_passwort_und_meldet_fehler(self, u, monkeypatch):
        gesendet = []
        monkeypatch.setattr(ui_einstellungen.mail_versand, "sende", lambda konto, _n: gesendet.append(konto.passwort))
        u.speicher[handy_sync.PASSWORT_MAIL] = "alt"

        assert "erika@example.org" in u.e.mail_testen({**self.FORM, "passwort": ""})
        assert gesendet == ["alt"]

        monkeypatch.setattr(ui_einstellungen.mail_versand, "sende", lambda *_: (_ for _ in ()).throw(MailFehler("abgelehnt")))
        with pytest.raises(EinstellungsFehler, match="abgelehnt"):
            u.e.mail_testen(self.FORM)

    def test_alle_senden_nur_wenn_aktiv(self, u):
        with pytest.raises(EinstellungsFehler):
            u.e.mail_alle_senden({**self.FORM, "aktiv": False})

        assert u.e.mail_alle_senden(self.FORM) == "2 gesendet" and u.handy.alle == 1

    def test_abmelden(self, u):
        u.e.mail_speichern(self.FORM)

        u.e.mail_abmelden()

        assert u.speicher == {} and not config.ist_mail_aktiv()


class Kalender:
    benutzt: list[tuple] = []

    def __init__(self, *zugang) -> None:
        Kalender.benutzt.append(zugang)

    def __enter__(self):
        return self

    def __exit__(self, *_a) -> None:
        pass

    def kalender_ordner(self) -> None:
        pass


class TestICloud:
    FORM = {"aktiv": True, "benutzer": "erika@example.org", "passwort": "xxxx-yyyy"}

    @pytest.fixture(autouse=True)
    def _kalender(self, monkeypatch):
        Kalender.benutzt = []
        monkeypatch.setattr(ui_einstellungen, "ICloudKalender", Kalender)

    def test_testen_speichern_abmelden(self, u, monkeypatch):
        u.e.icloud_testen(self.FORM)
        assert u.speicher == {}  # Testen speichert nichts

        u.e.icloud_speichern(self.FORM)
        assert u.speicher[handy_sync.PASSWORT_ICLOUD] == "xxxx-yyyy" and config.ist_icloud_sync_aktiv()
        assert u.handy.gestartet == [True] and u.handy.status == handy_sync.LAEUFT

        monkeypatch.setattr(ui_einstellungen.handy_sync, "icloud_alle_entfernen", lambda _db, _k: 3)
        assert "3 Termin" in u.e.icloud_abmelden(self.FORM, termine_entfernen=True)
        assert u.speicher == {} and not config.ist_icloud_sync_aktiv()

    def test_angaben_fehlen(self, u):
        for form in ({**self.FORM, "benutzer": "x"}, {**self.FORM, "passwort": ""}):
            with pytest.raises(EinstellungsFehler):
                u.e.icloud_speichern(form)
        assert u.env() == ""

    def test_ausschalten_ohne_zugang(self, u):
        assert "ausgeschaltet" in u.e.icloud_speichern({"aktiv": False, "benutzer": "", "passwort": ""})


class TestSicherungUndMehr:
    def test_sichern_und_wiederherstellen_mit_ruhender_verarbeitung(self, u):
        spaeter = (date.today() + timedelta(days=5)).isoformat()
        u.db.add_dokument(["a"], "a.pdf", {"absender": "Vorher", "hat_frist": True, "frist_datum": spaeter}, provider="ollama")
        sicherung = u.ordner / "sicherung.db"
        u.e.sichern(str(sicherung))
        u.db.add_dokument(["b"], "b.pdf", {"absender": "Nachher"}, provider="ollama")

        bisher = u.e.wiederherstellen(str(sicherung))

        assert [d.absender for d in u.db.alle_dokumente()] == ["Vorher"]
        assert bisher.startswith("vor-wiederherstellung-") and u.betrieb.ablauf == ["pause", "weiter"]

    def test_falsche_datei(self, u):
        falsch = u.ordner / "x.db"
        falsch.write_bytes(b"kein sqlite")

        for aktion in (u.e.pruefe_sicherung, u.e.wiederherstellen):
            with pytest.raises(EinstellungsFehler):
                aktion(str(falsch))
        assert u.betrieb.ablauf == ["pause", "weiter"]  # läuft danach wieder

    def test_volltext_loeschen(self, u):
        nummer = u.db.add_dokument(["a"], "a.pdf", {"absender": "x"}, provider="ollama")
        u.db.speichere_dokument_text(nummer, "text", "ocr")

        assert u.e.volltext_loeschen() == 1 and u.db.anzahl_dokumente_mit_text() == 0

    def test_konto_seiten_sind_fest(self, u):
        assert u.e.konto_seite("icloud").startswith("https://account.apple.com/")
        assert u.e.konto_seite("mail", "gmail").startswith("https://myaccount.google.com/")
        with pytest.raises(EinstellungsFehler):
            u.e.konto_seite("mail", "https://boese.example")


class TestEinrichtung:
    def test_noetig_ohne_ordner(self, u):
        assert u.e.einrichtung_noetig() is False
        (u.ordner / "settings.json").write_text("{}", encoding="utf-8")
        assert u.e.einrichtung_noetig() is True
        with pytest.raises(EinstellungsFehler, match="ordner"):
            u.e.einrichtung_abschliessen("qwen2.5vl:7b")
        assert u.betrieb.ablauf == []

    def test_abschliessen_speichert_modell_und_startet(self, u):
        u.betrieb.art = "pausiert"

        u.e.einrichtung_abschliessen("qwen2.5vl:3b")

        assert "BRIEFLY_OLLAMA_MODEL=qwen2.5vl:3b" in u.env().replace("'", "")
        assert u.betrieb.ablauf == ["pause", "weiter"] and u.betrieb.eingang.frage_modell_erlaubt is True

    def test_ungueltiges_modell(self, u):
        with pytest.raises(EinstellungsFehler, match="Modell"):
            u.e.einrichtung_abschliessen("x; rm -rf")
        assert u.betrieb.ablauf == [] and "rm" not in u.env()

    def test_hardware_empfehlung(self, u, monkeypatch):
        import hardware_check

        monkeypatch.setattr(hardware_check, "analysiere_system", lambda: None)
        monkeypatch.setattr(hardware_check, "empfehle_modell", lambda _s: ("qwen2.5vl:3b", "Wenig Speicher.", ""))

        antwort = u.e.hardware()

        assert antwort["tag"] == "qwen2.5vl:3b" and "Wenig Speicher." in antwort["text"]


class TestBruecke:
    class Fenster:
        def __init__(self, auswahl) -> None:
            self.auswahl = auswahl

        def create_file_dialog(self, *_a, **_k):
            return self.auswahl

    def test_dialoge_bestimmen_die_pfade(self, u):
        geoeffnet: list = []
        bruecke = ui_fenster.Bruecke(None, einstellungen=u.e, oeffne_adresse=geoeffnet.append)
        ziel = u.ordner / "export.db"

        bruecke._fenster = self.Fenster(None)
        assert bruecke.sicherung_speichern() == {"ok": True, "meldung": ""}
        assert bruecke.einstellung_ordner_waehlen("eingang")["ok"] and u.e.stand()["ordner"]["eingang"].endswith("Eingang")

        bruecke._fenster = self.Fenster((str(ziel),))
        assert bruecke.sicherung_speichern()["ok"] and ziel.is_file()
        assert bruecke.sicherung_waehlen() == {"ok": True, "name": "export.db"}
        assert bruecke.sicherung_wiederherstellen()["ok"]
        zweites = bruecke.sicherung_wiederherstellen()
        assert zweites == {"ok": False, "meldung": "Bitte zuerst eine Sicherung auswählen."}

        bruecke.update_seite_oeffnen()
        assert geoeffnet == []

    def test_nachfrage(self, u):
        bruecke = ui_fenster.Bruecke(None, einstellungen=u.e)

        antwort = bruecke.einstellungen_speichern(u.werte(modell="qwen2.5vl:3b"))

        assert antwort["ok"] is False and "heruntergeladen" in antwort["nachfrage"]
        assert bruecke.einstellungen()["daten"]["version"]
