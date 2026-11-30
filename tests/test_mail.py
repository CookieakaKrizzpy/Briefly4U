"""Tests für den E-Mail-Versand von Fristen (mail_versand.py und handy_sync.py).
Es wird nie eine echte Verbindung aufgebaut."""
from __future__ import annotations

import logging
import smtplib
from datetime import date, timedelta
from email import message_from_bytes, policy

import pytest

import handy_sync
import mail_versand
from database import Database
from mail_versand import MailAnmeldeFehler, MailFehler, MailKonto

PASSWORT = "testtesttesttest"  # erfundener Testwert
HEUTE = date.today()


def _konto(**kw) -> MailKonto:
    basis = dict(anbieter="gmail", benutzer="ich@example.com", passwort=PASSWORT, empfaenger="")
    basis.update(kw)
    return MailKonto(**basis)


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "mail.db")


def _frist(db, tage=20, art="Widerspruch", absender="Finanzamt") -> int:
    return db.add_frist(r"C:\geheim\brief.jpg", (HEUTE + timedelta(days=tage)).isoformat(), absender=absender, frist_art=art)


class FakeSMTP:
    instanzen: list["FakeSMTP"] = []
    fehler: Exception | None = None

    def __init__(self, server, port, timeout=None, context=None):
        self.ablauf = [("verbinden", server, port, context is not None)]
        FakeSMTP.instanzen.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.ablauf.append(("ende",))
        return False

    def starttls(self, context=None):
        self.ablauf.append(("starttls", context is not None))

    def login(self, benutzer, passwort):
        self.ablauf.append(("login", benutzer))
        if FakeSMTP.fehler:
            raise FakeSMTP.fehler

    def send_message(self, nachricht):
        self.ablauf.append(("senden", nachricht["To"]))


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.instanzen, FakeSMTP.fehler = [], None
    monkeypatch.setattr(mail_versand.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(mail_versand.smtplib, "SMTP_SSL", FakeSMTP)
    return FakeSMTP


class TestVerbindung:
    def test_gmail_nutzt_ssl_mit_zertifikatspruefung(self, smtp):
        mail_versand.sende(_konto(), mail_versand.testnachricht(_konto()))

        ablauf = smtp.instanzen[0].ablauf
        assert ablauf[0] == ("verbinden", "smtp.gmail.com", 465, True)
        assert ablauf[1] == ("login", "ich@example.com") and ablauf[2] == ("senden", "ich@example.com")

    def test_icloud_verschluesselt_vor_der_anmeldung(self, smtp):
        konto = _konto(anbieter="icloud")
        mail_versand.sende(konto, mail_versand.testnachricht(konto))

        schritte = [a[0] for a in smtp.instanzen[0].ablauf]
        assert smtp.instanzen[0].ablauf[0][1:3] == ("smtp.mail.me.com", 587)
        assert schritte.index("starttls") < schritte.index("login")
        assert ("starttls", True) in smtp.instanzen[0].ablauf

    def test_abgelehnte_anmeldung(self, smtp):
        smtp.fehler = smtplib.SMTPAuthenticationError(535, b"nope")
        with pytest.raises(MailAnmeldeFehler, match="App-Passwort"):
            mail_versand.sende(_konto(), mail_versand.testnachricht(_konto()))

    @pytest.mark.parametrize("fehler", [OSError("kein Netz"), smtplib.SMTPServerDisconnected("weg"), TimeoutError()])
    def test_netzfehler_werden_verstaendlich_gemeldet_ohne_passwort(self, smtp, fehler):
        smtp.fehler = fehler
        with pytest.raises(MailFehler) as info:
            mail_versand.sende(_konto(), mail_versand.testnachricht(_konto()))
        assert PASSWORT not in str(info.value)
        assert not isinstance(info.value, MailAnmeldeFehler)

    def test_unbekannter_anbieter(self):
        with pytest.raises(MailFehler, match="Anbieter"):
            mail_versand.sende(_konto(anbieter="x"), mail_versand.testnachricht(_konto()))


class TestNachricht:
    @pytest.mark.parametrize("gut", ["a@b.de", "vor.nach+x@example.com"])
    def test_gueltige_adressen(self, gut):
        assert mail_versand.adresse_gueltig(gut)

    @pytest.mark.parametrize("schlecht", ["", "a", "a@", "@b", "a@b@c", "a b@c.de", "a@b.de,c@d.de",
                                          "a@b.de\r\nBcc: x@y.de", "<a@b.de>"])
    def test_ungueltige_und_manipulierte_adressen(self, schlecht):
        assert not mail_versand.adresse_gueltig(schlecht)

    def test_header_injection_wird_abgelehnt(self):
        with pytest.raises(MailFehler):
            mail_versand.testnachricht(_konto(empfaenger="a@b.de\nBcc: boese@example.com"))

    def test_leerer_empfaenger_heisst_an_mich(self):
        assert mail_versand.testnachricht(_konto())["To"] == "ich@example.com"
        assert mail_versand.testnachricht(_konto(empfaenger="du@example.com"))["To"] == "du@example.com"

    def test_google_app_passwort_ohne_leerzeichen(self):
        assert mail_versand.passwort_bereinigen("gmail", " abcd efgh ijkl mnop ") == "abcdefghijklmnop"
        assert mail_versand.passwort_bereinigen("icloud", " abcd-efgh ") == "abcd-efgh"

    def _geparst(self, nachricht):
        return message_from_bytes(nachricht.as_bytes(), policy=policy.default)

    def test_fristenmail_mit_anhang_ohne_pfade_und_ohne_absender(self, db):
        _frist(db)
        konto = _konto()
        mail = self._geparst(mail_versand.fristen_nachricht(konto, db.alle_fristen(), "inst", False))

        gesamt = mail.as_string()
        anhang = next(mail.iter_attachments())
        ics = anhang.get_content()
        ics = ics.decode() if isinstance(ics, bytes) else ics
        assert anhang.get_filename() == "fristen.ics" and anhang.get_content_type() == "text/calendar"
        assert "BEGIN:VEVENT" in ics and "UID:briefly-inst-1" in ics and "METHOD:PUBLISH" in ics
        assert "Finanzamt" not in gesamt and "Finanzamt" not in ics
        assert "geheim" not in gesamt and "geheim" not in ics
        assert mail["Subject"].startswith("Briefly: Frist: Widerspruch am ")

    def test_mit_absender_und_mehrere_fristen_sortiert(self, db):
        _frist(db, 40, art="Zahlung", absender="Stadtwerke")
        _frist(db, 5, art="Widerspruch", absender="Finanzamt")
        mail = self._geparst(mail_versand.fristen_nachricht(_konto(), db.alle_fristen(), "inst", True))

        text = mail.get_body(preferencelist=("plain",)).get_content()
        assert mail["Subject"] == "Briefly: 2 Fristen"
        assert text.index("Finanzamt") < text.index("Stadtwerke")


class TestVersandLogik:
    def _sammler(self):
        gesendet = []
        return gesendet, lambda konto, nachricht: gesendet.append(nachricht)

    def test_nur_neue_in_einer_mail_und_nicht_doppelt(self, db):
        _frist(db, 5)
        _frist(db, 10)
        gesendet, sende = self._sammler()

        assert handy_sync.mail_senden(db, _konto(), False, sende=sende) == 2
        assert handy_sync.mail_senden(db, _konto(), False, sende=sende) == 0
        _frist(db, 15)
        assert handy_sync.mail_senden(db, _konto(), False, sende=sende) == 1
        assert len(gesendet) == 2

    def test_datumsaenderung_wird_erneut_geschickt_absenderumschalten_nicht(self, db):
        i = _frist(db)
        gesendet, sende = self._sammler()
        handy_sync.mail_senden(db, _konto(), False, sende=sende)
        assert handy_sync.mail_senden(db, _konto(), True, sende=sende) == 0

        db.update_frist(i, {"frist_datum": (HEUTE + timedelta(days=33)).isoformat()})
        assert handy_sync.mail_senden(db, _konto(), False, sende=sende) == 1

    def test_abgelaufene_erledigte_und_unlesbare_nie(self, db):
        _frist(db, -3)
        erledigt = _frist(db, 5)
        db.markiere_erledigt(erledigt)
        db.add_frist("x", "irgendwann")
        gesendet, sende = self._sammler()

        assert handy_sync.mail_senden(db, _konto(), False, alle=True, sende=sende) == 0 and gesendet == []

    def test_heute_faellige_zaehlt(self, db):
        _frist(db, 0)
        assert handy_sync.mail_senden(db, _konto(), False, sende=lambda k, n: None) == 1

    def test_basis_beim_einschalten_verschickt_nichts_vorhandenes(self, db):
        _frist(db)
        handy_sync.mail_basis_setzen(db)
        gesendet, sende = self._sammler()

        assert handy_sync.mail_senden(db, _konto(), False, sende=sende) == 0
        assert handy_sync.mail_senden(db, _konto(), False, alle=True, sende=sende) == 1

    def test_fehlgeschlagener_versand_bleibt_offen(self, db):
        _frist(db)

        def kaputt(konto, nachricht):
            raise MailFehler("kein Netz")

        with pytest.raises(MailFehler):
            handy_sync.mail_senden(db, _konto(), False, sende=kaputt)
        assert handy_sync.mail_senden(db, _konto(), False, sende=lambda k, n: None) == 1


@pytest.fixture
def aktiv(monkeypatch, isolierte_umgebung):
    monkeypatch.setenv("BRIEFLY_MAIL_AKTIV", "true")
    monkeypatch.setenv("BRIEFLY_MAIL_BENUTZER", "ich@example.com")
    monkeypatch.delenv("BRIEFLY_ICLOUD_SYNC", raising=False)
    monkeypatch.setattr(handy_sync.geheimnisse, "lesen", lambda name: PASSWORT)


class TestSynchronisiererMail:
    def _sync(self, fehler=None):
        gesendet, meldungen, zustand = [], [], {"fehler": fehler}

        def sende(konto, nachricht):
            if zustand["fehler"]:
                raise zustand["fehler"]
            gesendet.append(nachricht)

        return handy_sync.Synchronisierer(melde=meldungen.append, sende_mail=sende), gesendet, meldungen, zustand

    def test_standardmaessig_aus(self, db, isolierte_umgebung, monkeypatch):
        monkeypatch.delenv("BRIEFLY_MAIL_AKTIV", raising=False)
        _frist(db)
        sync, gesendet, _, _ = self._sync()
        sync.starten(db)
        sync.warte()
        assert sync.mail_einmal(db, alle=True) is None and gesendet == []

    def test_hintergrund_versand_ohne_icloud(self, db, aktiv):
        _frist(db)
        sync, gesendet, meldungen, _ = self._sync()

        sync.starten(db)
        sync.warte()

        assert len(gesendet) == 1 and "Zuletzt gesendet" in sync.mail_status
        assert any("per E-Mail" in m for m in meldungen)
        assert sync.status == "Noch nicht synchronisiert."  # iCloud blieb unberührt

    def test_fehlendes_passwort(self, db, aktiv, monkeypatch):
        monkeypatch.setattr(handy_sync.geheimnisse, "lesen", lambda name: None)
        sync, gesendet, _, _ = self._sync()
        assert sync.mail_einmal(db) is None and "fehlt" in sync.mail_status

    def test_abgelehnte_anmeldung_sperrt_bis_zum_zuruecksetzen(self, db, aktiv):
        _frist(db)
        sync, gesendet, meldungen, zustand = self._sync(MailAnmeldeFehler("abgelehnt"))
        assert sync.mail_einmal(db) is None
        zustand["fehler"] = None
        assert sync.mail_einmal(db) is None and gesendet == []  # gesperrt

        sync.zuruecksetzen()
        assert sync.mail_einmal(db) == 1

    def test_nach_netzfehler_pause_ausser_bei_ausdruecklichem_senden(self, db, aktiv):
        _frist(db)
        sync, gesendet, _, zustand = self._sync(MailFehler("kein Netz"))
        assert sync.mail_einmal(db) is None
        zustand["fehler"] = None

        assert sync.mail_einmal(db) is None  # kurze Pause
        assert sync.mail_einmal(db, alle=True) == 1  # Knopfdruck geht immer

    def test_nichts_zu_senden_beim_knopfdruck(self, db, aktiv):
        sync, *_ = self._sync()
        assert sync.mail_einmal(db, alle=True) == 0 and "Keine anstehenden" in sync.mail_status

    def test_passwort_nie_in_log_oder_status(self, db, aktiv, caplog):
        _frist(db)
        sync, *_ = self._sync(MailFehler("kein Netz"))
        with caplog.at_level(logging.DEBUG):
            sync.mail_einmal(db)
        assert PASSWORT not in caplog.text and PASSWORT not in sync.mail_status
