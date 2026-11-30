"""Tests für reminders.py."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from database import Frist
from reminders import ReminderError, frist_als_ics, fristen_als_ics, fristen_ics_inhalt, pruefe_und_benachrichtige


def _frist(**overrides) -> Frist:
    basis = dict(
        id=1, dokument_id=None, dateipfad="/z/brief.jpg", absender="Finanzamt",
        frist_datum="2026-09-15", frist_art="Widerspruch", erledigt=False,
        erinnerung_gesendet_am=None, erstellt_am="2026-09-01T10:00:00",
    )
    basis.update(overrides)
    return Frist(**basis)


class TestPruefeUndBenachrichtige:
    def test_sendet_erinnerung_fuer_faellige_frist(self, db, monkeypatch):
        heute = date.today()
        in_drei_tagen = (heute + timedelta(days=3)).isoformat()
        db.add_frist(dateipfad="/z/a.jpg", frist_datum=in_drei_tagen)
        monkeypatch.setattr("reminders._sende_notification", lambda titel, text: None)

        benachrichtigt = pruefe_und_benachrichtige(db, vorlauf_tage=7)

        assert len(benachrichtigt) == 1
        aktualisiert = db.frist(benachrichtigt[0].id)
        assert aktualisiert.erinnerung_gesendet_am == heute.isoformat()

    def test_keine_doppelte_erinnerung_am_selben_tag(self, db, monkeypatch):
        heute = date.today()
        in_drei_tagen = (heute + timedelta(days=3)).isoformat()
        frist_id = db.add_frist(dateipfad="/z/a.jpg", frist_datum=in_drei_tagen)
        db.markiere_erinnerung_gesendet(frist_id, wann=heute)
        monkeypatch.setattr("reminders._sende_notification", lambda titel, text: None)

        benachrichtigt = pruefe_und_benachrichtige(db, vorlauf_tage=7)
        assert benachrichtigt == []

    def test_abgelaufene_fristen_loesen_keine_erinnerung_aus(self, db, monkeypatch):
        gesendet = []
        monkeypatch.setattr("reminders._sende_notification", lambda titel, text: gesendet.append(titel))
        gestern = (date.today() - timedelta(days=1)).isoformat()
        vor_jahren = (date.today() - timedelta(days=900)).isoformat()
        id1 = db.add_frist(dateipfad="/z/gestern.jpg", frist_datum=gestern)
        id2 = db.add_frist(dateipfad="/z/alt.jpg", frist_datum=vor_jahren)

        benachrichtigt = pruefe_und_benachrichtige(db, vorlauf_tage=7)

        assert benachrichtigt == [] and gesendet == []
        assert db.frist(id1).erinnerung_gesendet_am is None
        assert db.frist(id2).erinnerung_gesendet_am is None

    def test_heute_faellige_frist_wird_noch_gemeldet_abgelaufene_daneben_nicht(self, db, monkeypatch):
        gesendet = []
        monkeypatch.setattr("reminders._sende_notification", lambda titel, text: gesendet.append(text))
        db.add_frist(dateipfad="/z/heute.jpg", frist_datum=date.today().isoformat())
        db.add_frist(dateipfad="/z/alt.jpg", frist_datum="2022-11-01")

        benachrichtigt = pruefe_und_benachrichtige(db, vorlauf_tage=7)

        assert len(benachrichtigt) == 1 and "heute.jpg" in gesendet[0]

    def test_erledigte_fristen_werden_ignoriert(self, db, monkeypatch):
        frist_id = db.add_frist(dateipfad="/z/a.jpg", frist_datum=date.today().isoformat())
        db.markiere_erledigt(frist_id)
        monkeypatch.setattr("reminders._sende_notification", lambda titel, text: None)

        assert pruefe_und_benachrichtige(db, vorlauf_tage=7) == []

    def test_notification_fehler_bricht_pruefung_nicht_ab(self, db, monkeypatch):
        db.add_frist(dateipfad="/z/a.jpg", frist_datum=date.today().isoformat())

        def kaputt(titel, text):
            raise RuntimeError("Notification-System nicht verfügbar")

        monkeypatch.setattr("reminders._sende_notification", kaputt)

        # nur ein Logeintrag, gilt als benachrichtigt
        benachrichtigt = pruefe_und_benachrichtige(db, vorlauf_tage=7)
        assert len(benachrichtigt) == 1


class TestFristAlsIcs:
    def test_exportiert_gueltige_frist(self, tmp_path):
        ziel = tmp_path / "frist.ics"
        ergebnis = frist_als_ics(_frist(), ziel)

        assert ergebnis == ziel
        inhalt = ziel.read_text(encoding="utf-8")
        assert "BEGIN:VCALENDAR" in inhalt
        assert "BEGIN:VEVENT" in inhalt
        assert "DTSTART;VALUE=DATE:20260915" in inhalt
        assert "SUMMARY:Frist: Widerspruch - Finanzamt" in inhalt
        assert "END:VCALENDAR" in inhalt

    def test_ungueltiges_datum_wirft_reminder_error(self, tmp_path):
        with pytest.raises(ReminderError):
            frist_als_ics(_frist(frist_datum="kein-datum"), tmp_path / "frist.ics")

    def test_sonderzeichen_werden_ics_escaped(self, tmp_path):
        ziel = tmp_path / "frist.ics"
        frist_als_ics(_frist(absender="Firma; Mit, Komma\nUmbruch"), ziel)
        inhalt = ziel.read_text(encoding="utf-8")
        assert "Firma\\; Mit\\, Komma\\nUmbruch" in inhalt


class TestFristenAlsIcs:
    def test_mehrere_fristen_in_einer_datei(self, tmp_path):
        ziel = tmp_path / "alle.ics"
        fristen = [_frist(id=1, dateipfad="/z/a.jpg"), _frist(id=2, dateipfad="/z/b.jpg", frist_datum="2026-10-01")]

        fristen_als_ics(fristen, ziel)

        inhalt = ziel.read_text(encoding="utf-8")
        assert inhalt.count("BEGIN:VEVENT") == 2

    def test_ungueltige_frist_wird_uebersprungen_nicht_abgebrochen(self, tmp_path):
        ziel = tmp_path / "alle.ics"
        fristen = [
            _frist(id=1, dateipfad="/z/gut.jpg", frist_datum="2026-09-01"),
            _frist(id=2, dateipfad="/z/kaputt.jpg", frist_datum="ungueltig"),
        ]

        fristen_als_ics(fristen, ziel)

        inhalt = ziel.read_text(encoding="utf-8")
        assert inhalt.count("BEGIN:VEVENT") == 1

    def test_keine_gueltigen_fristen_wirft_reminder_error(self, tmp_path):
        with pytest.raises(ReminderError):
            fristen_als_ics([_frist(frist_datum="ungueltig")], tmp_path / "leer.ics")


class TestFristenIcsInhalt:
    """Der Feed muss auch ohne gültige Fristen antworten."""

    def test_baut_gueltigen_kalender_fuer_leere_liste(self):
        inhalt = fristen_ics_inhalt([])
        assert "BEGIN:VCALENDAR" in inhalt
        assert "END:VCALENDAR" in inhalt
        assert "BEGIN:VEVENT" not in inhalt

    def test_ungueltige_frist_wird_stillschweigend_uebersprungen(self):
        inhalt = fristen_ics_inhalt([_frist(frist_datum="ungueltig")])
        assert "BEGIN:VEVENT" not in inhalt
        assert "END:VCALENDAR" in inhalt

    def test_mehrere_gueltige_fristen(self):
        fristen = [_frist(id=1), _frist(id=2, frist_datum="2026-10-01")]
        inhalt = fristen_ics_inhalt(fristen)
        assert inhalt.count("BEGIN:VEVENT") == 2
