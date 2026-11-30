"""Outlook ist gemockt."""
from __future__ import annotations

import outlook_kalender
from database import Frist
from kalender_sync import frist_entfernen, frist_synchronisieren


def _frist(**overrides) -> Frist:
    basis = dict(
        id=1, dokument_id=None, dateipfad="/z/brief.jpg", absender="Finanzamt",
        frist_datum="2026-09-15", frist_art="Widerspruch", erledigt=False,
        erinnerung_gesendet_am=None, erstellt_am="2026-09-01T10:00:00", outlook_item_id=None,
    )
    basis.update(overrides)
    return Frist(**basis)


class TestFristSynchronisieren:
    def test_ohne_outlook_anbindung_passiert_nichts(self, db, monkeypatch):
        monkeypatch.setattr("kalender_sync.get_kalender_anbindung", lambda: "aus")
        aufgerufen = []
        monkeypatch.setattr(outlook_kalender, "eintrag_synchronisieren", lambda f: aufgerufen.append(f) or "x")

        frist_synchronisieren(db, _frist())
        assert aufgerufen == []

    def test_mit_thunderbird_anbindung_passiert_nichts(self, db, monkeypatch):
        monkeypatch.setattr("kalender_sync.get_kalender_anbindung", lambda: "thunderbird")
        aufgerufen = []
        monkeypatch.setattr(outlook_kalender, "eintrag_synchronisieren", lambda f: aufgerufen.append(f) or "x")

        frist_synchronisieren(db, _frist())
        assert aufgerufen == []

    def test_mit_outlook_anbindung_legt_termin_an_und_speichert_entry_id(self, db, monkeypatch):
        monkeypatch.setattr("kalender_sync.get_kalender_anbindung", lambda: "outlook")
        monkeypatch.setattr(outlook_kalender, "eintrag_synchronisieren", lambda f: "outlook-entry-42")

        frist_id = db.add_frist(dateipfad="/z/a.jpg", frist_datum="2026-09-15")
        frist_synchronisieren(db, db.frist(frist_id))

        assert db.frist(frist_id).outlook_item_id == "outlook-entry-42"

    def test_outlook_fehler_wird_geschluckt_nicht_geworfen(self, db, monkeypatch):
        monkeypatch.setattr("kalender_sync.get_kalender_anbindung", lambda: "outlook")

        def kaputt(frist):
            raise outlook_kalender.OutlookError("kein Mail-Profil eingerichtet")

        monkeypatch.setattr(outlook_kalender, "eintrag_synchronisieren", kaputt)

        frist_synchronisieren(db, _frist())  # wirft nicht


class TestFristEntfernen:
    def test_ohne_outlook_anbindung_passiert_nichts(self, db, monkeypatch):
        monkeypatch.setattr("kalender_sync.get_kalender_anbindung", lambda: "aus")
        aufgerufen = []
        monkeypatch.setattr(outlook_kalender, "eintrag_entfernen", lambda eid: aufgerufen.append(eid))

        frist_entfernen(db, _frist(outlook_item_id="x"))
        assert aufgerufen == []

    def test_ohne_gespeicherte_entry_id_passiert_nichts(self, db, monkeypatch):
        monkeypatch.setattr("kalender_sync.get_kalender_anbindung", lambda: "outlook")
        aufgerufen = []
        monkeypatch.setattr(outlook_kalender, "eintrag_entfernen", lambda eid: aufgerufen.append(eid))

        frist_entfernen(db, _frist(outlook_item_id=None))
        assert aufgerufen == []

    def test_entfernt_termin_und_loescht_gespeicherte_entry_id(self, db, monkeypatch):
        monkeypatch.setattr("kalender_sync.get_kalender_anbindung", lambda: "outlook")
        entfernt = []
        monkeypatch.setattr(outlook_kalender, "eintrag_entfernen", lambda eid: entfernt.append(eid))

        frist_id = db.add_frist(dateipfad="/z/a.jpg", frist_datum="2026-09-15")
        db.setze_outlook_item_id(frist_id, "outlook-entry-7")

        frist_entfernen(db, db.frist(frist_id))

        assert entfernt == ["outlook-entry-7"]
        assert db.frist(frist_id).outlook_item_id is None

    def test_outlook_fehler_wird_geschluckt_nicht_geworfen(self, db, monkeypatch):
        monkeypatch.setattr("kalender_sync.get_kalender_anbindung", lambda: "outlook")

        def kaputt(entry_id):
            raise outlook_kalender.OutlookError("Termin konnte nicht gelöscht werden")

        monkeypatch.setattr(outlook_kalender, "eintrag_entfernen", kaputt)

        frist_entfernen(db, _frist(outlook_item_id="x"))  # wirft nicht
