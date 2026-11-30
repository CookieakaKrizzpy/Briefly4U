"""Echte Server auf freien Ports."""
from __future__ import annotations

import urllib.error
import urllib.request

import pytest

import kalender_feed


@pytest.fixture(autouse=True)
def _stoppe_feed_nach_test():
    yield
    kalender_feed.stoppen()


class TestFeedServer:
    def test_liefert_leeren_kalender_ohne_fristen(self, db):
        url = kalender_feed.starten(db, port=0)
        assert kalender_feed.laeuft()

        with urllib.request.urlopen(url, timeout=5) as resp:
            assert resp.status == 200
            assert "text/calendar" in resp.headers["Content-Type"]
            inhalt = resp.read().decode("utf-8")

        assert "BEGIN:VCALENDAR" in inhalt
        assert "BEGIN:VEVENT" not in inhalt

    def test_liefert_offene_fristen_live_aus_der_datenbank(self, db):
        url = kalender_feed.starten(db, port=0)
        db.add_frist(dateipfad="/z/a.jpg", frist_datum="2026-09-15", frist_art="Widerspruch")

        with urllib.request.urlopen(url, timeout=5) as resp:
            inhalt = resp.read().decode("utf-8")

        assert inhalt.count("BEGIN:VEVENT") == 1
        assert "DTSTART;VALUE=DATE:20260915" in inhalt

    def test_erledigte_fristen_werden_nicht_ausgeliefert(self, db):
        url = kalender_feed.starten(db, port=0)
        frist_id = db.add_frist(dateipfad="/z/a.jpg", frist_datum="2026-09-15")
        db.markiere_erledigt(frist_id)

        with urllib.request.urlopen(url, timeout=5) as resp:
            inhalt = resp.read().decode("utf-8")

        assert "BEGIN:VEVENT" not in inhalt

    def test_unbekannter_pfad_liefert_404(self, db):
        url = kalender_feed.starten(db, port=0)
        basis_url = url.rsplit("/", 1)[0]

        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"{basis_url}/unbekannt", timeout=5)
        assert exc_info.value.code == 404

    def test_erneutes_starten_ohne_stoppen_gibt_gleiche_url_zurueck(self, db):
        url1 = kalender_feed.starten(db, port=0)
        url2 = kalender_feed.starten(db, port=0)
        assert url1 == url2

    def test_stoppen_beendet_den_server(self, db):
        url = kalender_feed.starten(db, port=0)
        kalender_feed.stoppen()
        assert not kalender_feed.laeuft()

        with pytest.raises(urllib.error.URLError):
            urllib.request.urlopen(url, timeout=2)

    def test_stoppen_ohne_laufenden_server_ist_ungefaehrlich(self):
        kalender_feed.stoppen()
        assert not kalender_feed.laeuft()

    def test_feed_url_enthaelt_port_und_pfad(self):
        assert kalender_feed.feed_url(1234) == "http://127.0.0.1:1234/fristen.ics"
