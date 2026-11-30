"""Tests für den iCloud-Kalender-Abgleich: CalDAV-Client, Termin-Erzeugung,
Abgleich-Logik, Hintergrund-Synchronisierer und Passwortspeicher."""
from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest

import geheimnisse
import handy_ics
import handy_sync
import kalender_sync
from database import Database, Frist
from fake_icloud import BENUTZER, HOME, PASSWORT, FakeICloud
from icloud_kalender import AnmeldeFehler, ICloudKalender, KalenderFehler

HEUTE = date(2026, 6, 1)


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "sync.db")


def _client(server: FakeICloud, passwort: str = PASSWORT) -> ICloudKalender:
    return ICloudKalender(BENUTZER, passwort, transport=server.transport())


def _frist_anlegen(db, tage: int = 20, absender="Finanzamt", art="Widerspruch", basis: date = HEUTE) -> int:
    return db.add_frist(
        dateipfad=r"C:\geheim\Ordner\brief.jpg", frist_datum=(basis + timedelta(days=tage)).isoformat(),
        absender=absender, frist_art=art,
    )


# --- CalDAV-Client -------------------------------------------------------------

class TestClient:
    def test_legt_briefly_kalender_an_wenn_er_fehlt(self):
        server = FakeICloud()

        url = _client(server).briefly_kalender()

        assert url.endswith("/123/calendars/briefly-fristen/")
        assert len(server.methoden("MKCALENDAR")) == 1

    def test_nutzt_vorhandenen_kalender(self):
        server = FakeICloud(mit_briefly_kalender=True)

        _client(server).briefly_kalender()

        assert server.methoden("MKCALENDAR") == []

    def test_ohne_anlegen_wird_nichts_veraendert(self):
        server = FakeICloud()

        assert _client(server).briefly_kalender(anlegen=False) is None
        assert server.methoden("MKCALENDAR") == []

    def test_speichern_auflisten_loeschen(self):
        server = FakeICloud(mit_briefly_kalender=True)
        client = _client(server)

        client.speichern("a.ics", "INHALT")
        assert client.eintraege() == {"a.ics"}
        client.loeschen("a.ics")
        client.loeschen("a.ics")  # schon weg, kein Fehler

        assert client.eintraege() == set()

    def test_falsches_passwort(self):
        with pytest.raises(AnmeldeFehler, match="app-spezifische"):
            _client(FakeICloud(), "falsch").kalender_ordner()

    def test_serverfehler(self):
        server = FakeICloud()
        server.fehler = 503
        with pytest.raises(KalenderFehler, match="503"):
            _client(server).kalender_ordner()

    def test_netzwerkfehler(self):
        def kaputt(anfrage):
            raise httpx.ConnectError("kein Netz")

        client = ICloudKalender(BENUTZER, PASSWORT, transport=httpx.MockTransport(kaputt))
        with pytest.raises(KalenderFehler, match="nicht erreichbar"):
            client.kalender_ordner()

    def test_unlesbare_antwort(self):
        client = ICloudKalender(
            BENUTZER, PASSWORT, transport=httpx.MockTransport(lambda a: httpx.Response(207, content=b"<kaputt"))
        )
        with pytest.raises(KalenderFehler, match="unlesbare"):
            client.kalender_ordner()

    @pytest.mark.parametrize("ziel", [
        "https://evil.example/", "http://caldav.icloud.com/", "https://icloud.com.evil.example/",
        "https://evilicloud.com/",
    ])
    def test_zugangsdaten_gehen_nie_an_fremde_oder_unverschluesselte_adressen(self, ziel):
        besucht = []

        def umleiten(anfrage):
            besucht.append(str(anfrage.url))
            return httpx.Response(302, headers={"location": ziel})

        client = ICloudKalender(BENUTZER, PASSWORT, transport=httpx.MockTransport(umleiten))

        with pytest.raises(KalenderFehler, match="Unerwartete Serveradresse"):
            client.kalender_ordner()
        assert besucht == ["https://caldav.icloud.com/"]  # das Ziel wurde nie angefragt

    def test_verweis_auf_fremden_server_in_der_antwort_wird_nicht_befolgt(self):
        server = FakeICloud()

        def manipuliert(anfrage):
            if anfrage.url.path == "/":
                body = ('<multistatus xmlns="DAV:"><response><href>/</href><propstat><prop><current-user-principal>'
                        "<href>https://evil.example/p/</href></current-user-principal></prop>"
                        "<status>HTTP/1.1 200 OK</status></propstat></response></multistatus>")
                return httpx.Response(207, content=body.encode())
            return server._antworte(anfrage)

        client = ICloudKalender(BENUTZER, PASSWORT, transport=httpx.MockTransport(manipuliert))
        with pytest.raises(KalenderFehler, match="Unerwartete Serveradresse"):
            client.kalender_ordner()

    def test_weiterleitung_innerhalb_von_icloud_behaelt_die_methode(self):
        server = FakeICloud()
        methoden = []

        def mit_umleitung(anfrage):
            methoden.append((anfrage.method, anfrage.url.host))
            if anfrage.url.host == "caldav.icloud.com" and anfrage.url.path == "/":
                return httpx.Response(301, headers={"location": "https://p01-caldav.icloud.com/"})
            return server._antworte(anfrage)

        client = ICloudKalender(BENUTZER, PASSWORT, transport=httpx.MockTransport(mit_umleitung))

        assert client.kalender_ordner() == HOME
        assert methoden[1] == ("PROPFIND", "p01-caldav.icloud.com")


# --- Termine -------------------------------------------------------------------

def _frist(**kw) -> Frist:
    basis = dict(id=7, dokument_id=None, dateipfad=r"C:\geheim\brief.jpg", absender="Amt Musterstadt",
                 frist_datum="2026-12-31", frist_art="Widerspruch", erledigt=False,
                 erinnerung_gesendet_am=None, erstellt_am="x")
    basis.update(kw)
    return Frist(**basis)


class TestTermin:
    def test_ganztaegig_mit_zwei_erinnerungen(self):
        text = handy_ics.kalender([handy_ics.ereignis(_frist(), "uid-1", False)])

        assert "DTSTART;VALUE=DATE:20261231" in text and "DTEND;VALUE=DATE:20270101" in text
        assert text.count("BEGIN:VALARM") == 2 and "TRIGGER:-P6DT15H" in text and "TRIGGER:-PT15H" in text
        assert text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n")

    def test_ohne_absender_und_nie_mit_dateipfad(self):
        text = handy_ics.kalender([handy_ics.ereignis(_frist(), "uid-1", False)])
        assert "Musterstadt" not in text and "geheim" not in text and "brief.jpg" not in text

    def test_mit_absender(self):
        text = handy_ics.kalender([handy_ics.ereignis(_frist(), "uid-1", True)])
        assert "SUMMARY:Frist: Widerspruch - Amt Musterstadt" in text and "geheim" not in text

    def test_sonderzeichen_werden_maskiert(self):
        text = handy_ics.kalender([handy_ics.ereignis(_frist(frist_art="A;B,C\nD"), "u", False)])
        assert "SUMMARY:Frist: A\\;B\\,C\\nD" in text

    def test_lange_zeilen_werden_gefaltet_ohne_umlaute_zu_zerteilen(self):
        text = handy_ics.kalender([handy_ics.ereignis(_frist(absender="Ü" * 120), "u", True)])

        zeilen = text.split("\r\n")
        assert all(len(z.encode("utf-8")) <= 75 for z in zeilen)
        entfaltet = text.replace("\r\n ", "")
        assert "Ü" * 120 in entfaltet

    def test_ungueltiges_datum(self):
        with pytest.raises(ValueError):
            handy_ics.ereignis(_frist(frist_datum="irgendwann"), "u", False)


# --- Abgleich ------------------------------------------------------------------

class TestAbgleich:
    def _abgleich(self, db, server, mit_absender=False, heute=HEUTE):
        return handy_sync.icloud_abgleichen(db, _client(server), mit_absender, heute=heute)

    def test_neue_offene_fristen_werden_eingetragen_auch_nachtraeglich(self, db):
        a, b = _frist_anlegen(db, 5), _frist_anlegen(db, 40)
        server = FakeICloud()

        ergebnis = self._abgleich(db, server)

        assert (ergebnis.neu, ergebnis.geaendert, ergebnis.entfernt) == (2, 0, 0)
        inst = db.installations_id()
        assert set(server.eintraege) == {f"briefly-{inst}-{a}.ics", f"briefly-{inst}-{b}.ics"}

    def test_unveraendert_wird_nicht_erneut_gesendet(self, db):
        _frist_anlegen(db)
        server = FakeICloud()
        self._abgleich(db, server)

        ergebnis = self._abgleich(db, server)

        assert not ergebnis.etwas_geschehen and len(server.methoden("PUT")) == 1

    def test_geaendertes_datum_aktualisiert_den_termin(self, db):
        i = _frist_anlegen(db)
        server = FakeICloud()
        self._abgleich(db, server)
        db.update_frist(i, {"frist_datum": "2026-08-15"})

        ergebnis = self._abgleich(db, server)

        assert ergebnis.geaendert == 1 and "20260815" in next(iter(server.eintraege.values()))
        assert len(server.eintraege) == 1

    def test_erledigte_und_geloeschte_verschwinden(self, db):
        a = _frist_anlegen(db)
        dok = db.add_dokument(["x"], "Z/x.jpg", {}, "ollama")
        db.add_frist("Z/x.jpg", "2026-07-01", dokument_id=dok)
        server = FakeICloud()
        self._abgleich(db, server)

        db.markiere_erledigt(a)
        db.delete_dokument(dok)  # Frist verschwindet per Kaskade
        ergebnis = self._abgleich(db, server)

        assert ergebnis.entfernt == 2 and server.eintraege == {}

    def test_abgelaufene_werden_nicht_neu_eingetragen_vorhandene_bleiben(self, db):
        alt = _frist_anlegen(db, -30)
        bald = _frist_anlegen(db, 2)
        server = FakeICloud()
        self._abgleich(db, server)
        assert len(server.eintraege) == 1

        ergebnis = self._abgleich(db, server, heute=HEUTE + timedelta(days=10))  # "bald" ist jetzt abgelaufen

        assert ergebnis.entfernt == 0 and len(server.eintraege) == 1
        db.markiere_erledigt(bald)
        assert self._abgleich(db, server, heute=HEUTE + timedelta(days=10)).entfernt == 1
        assert not db.frist(alt).erledigt

    def test_fremde_eintraege_bleiben_unangetastet(self, db):
        _frist_anlegen(db)
        server = FakeICloud(mit_briefly_kalender=True)
        server.eintraege = {"mein-termin.ics": "x", "briefly-andereinstallation-1.ics": "y"}

        self._abgleich(db, server)
        db.markiere_erledigt(1)
        self._abgleich(db, server)

        assert set(server.eintraege) == {"mein-termin.ics", "briefly-andereinstallation-1.ics"}

    def test_am_handy_geloeschter_termin_kommt_wieder(self, db):
        _frist_anlegen(db)
        server = FakeICloud()
        self._abgleich(db, server)
        server.eintraege.clear()

        assert self._abgleich(db, server).neu == 1

    def test_absender_nur_wenn_gewuenscht_und_umschalten_aktualisiert(self, db):
        _frist_anlegen(db, absender="Finanzamt")
        server = FakeICloud()
        self._abgleich(db, server)
        inhalt = next(iter(server.eintraege.values()))
        assert "Finanzamt" not in inhalt and "geheim" not in inhalt

        assert self._abgleich(db, server, mit_absender=True).geaendert == 1
        assert "Finanzamt" in next(iter(server.eintraege.values()))

    def test_unlesbares_datum_wird_uebersprungen(self, db):
        db.add_frist("x", "irgendwann")
        _frist_anlegen(db)
        server = FakeICloud()

        assert self._abgleich(db, server).neu == 1

    def test_alle_entfernen_nur_eigene(self, db):
        _frist_anlegen(db)
        _frist_anlegen(db, 30)
        server = FakeICloud(mit_briefly_kalender=True)
        server.eintraege = {"mein-termin.ics": "x"}
        self._abgleich(db, server)

        assert handy_sync.icloud_alle_entfernen(db, _client(server)) == 2
        assert set(server.eintraege) == {"mein-termin.ics"} and db.sync_staende("icloud") == {}


class TestDatenbank:
    def test_installationskennung_ist_stabil_und_je_datenbank_verschieden(self, tmp_path):
        a, b = Database(tmp_path / "a.db"), Database(tmp_path / "b.db")
        assert a.installations_id() == Database(tmp_path / "a.db").installations_id()
        assert a.installations_id() != b.installations_id()

    def test_sync_stand_setzen_ersetzen_loeschen(self, db):
        db.setze_sync_stand("icloud", 1, "x")
        db.setze_sync_stand("icloud", 1, "y")
        db.setze_sync_stand("icloud", 2, "z")
        db.setze_sync_stand("mail", 1, "m")
        assert db.sync_staende("icloud") == {1: "y", 2: "z"}
        db.loesche_sync_stand("icloud", 1)
        assert db.sync_staende("icloud") == {2: "z"}
        db.loesche_sync_stand("icloud")
        assert db.sync_staende("icloud") == {} and db.sync_staende("mail") == {1: "m"}


# --- Hintergrund-Synchronisierer -----------------------------------------------

@pytest.fixture
def aktiv(monkeypatch, isolierte_umgebung):
    monkeypatch.setenv("BRIEFLY_ICLOUD_SYNC", "true")
    monkeypatch.setenv("BRIEFLY_ICLOUD_BENUTZER", BENUTZER)
    monkeypatch.setattr(handy_sync.geheimnisse, "lesen", lambda name: PASSWORT)


def _sync(server, meldungen=None):
    return handy_sync.Synchronisierer(
        melde=(meldungen.append if meldungen is not None else None),
        verbinde=lambda b, p: ICloudKalender(b, p, transport=server.transport()),
    )


class TestSynchronisierer:
    def _zukunft(self, db, tage=20):
        return _frist_anlegen(db, tage, basis=date.today())

    def test_standardmaessig_aus(self, db, isolierte_umgebung, monkeypatch):
        monkeypatch.delenv("BRIEFLY_ICLOUD_SYNC", raising=False)
        self._zukunft(db)
        server = FakeICloud()
        sync = _sync(server)

        sync.starten(db)
        sync.warte()

        assert sync.einmal(db) is None and server.anfragen == []

    def test_erfolg_meldet_und_setzt_status(self, db, aktiv):
        self._zukunft(db)
        server, meldungen = FakeICloud(), []
        sync = _sync(server, meldungen)

        ergebnis = sync.einmal(db)

        assert ergebnis.neu == 1 and "1 neu" in sync.status and any("1 neu" in m for m in meldungen)

    def test_ohne_aenderung_kein_netzzugriff(self, db, aktiv):
        self._zukunft(db)
        server = FakeICloud()
        sync = _sync(server)
        sync.einmal(db)
        vorher = len(server.anfragen)

        assert sync.einmal(db) is None
        assert len(server.anfragen) == vorher

    def test_aenderung_oder_erzwingen_gleicht_erneut_ab(self, db, aktiv):
        i = self._zukunft(db)
        server = FakeICloud()
        sync = _sync(server)
        sync.einmal(db)

        db.markiere_erledigt(i)
        assert sync.einmal(db).entfernt == 1
        assert sync.einmal(db, erzwingen=True) is not None

    def test_abgelehnte_anmeldung_pausiert_bis_zum_zuruecksetzen(self, db, aktiv, monkeypatch):
        self._zukunft(db)
        server, meldungen = FakeICloud(), []
        sync = _sync(server, meldungen)
        monkeypatch.setattr(handy_sync.geheimnisse, "lesen", lambda name: "falsch")

        assert sync.einmal(db) is None
        versuche = len(server.anfragen)
        assert sync.einmal(db) is None
        assert len(server.anfragen) == versuche  # kein zweiter Anmeldeversuch
        assert any("Anmeldung abgelehnt" in m for m in meldungen)

        monkeypatch.setattr(handy_sync.geheimnisse, "lesen", lambda name: PASSWORT)
        sync.zuruecksetzen()
        assert sync.einmal(db).neu == 1

    def test_netzfehler_pausiert_nicht(self, db, aktiv):
        self._zukunft(db)
        server = FakeICloud()
        server.fehler = 500
        sync = _sync(server)
        assert sync.einmal(db) is None and "fehlgeschlagen" in sync.status

        server.fehler = None
        assert sync.einmal(db).neu == 1

    def test_fehlendes_passwort(self, db, aktiv, monkeypatch):
        monkeypatch.setattr(handy_sync.geheimnisse, "lesen", lambda name: None)
        sync = _sync(FakeICloud())

        assert sync.einmal(db) is None and "fehlt" in sync.status

    def test_hintergrund_lauf(self, db, aktiv):
        self._zukunft(db)
        server = FakeICloud()
        sync = _sync(server)

        sync.starten(db)
        sync.starten(db)  # während des Laufs: nur vormerken
        sync.warte()

        assert len(server.eintraege) == 1 and len(server.methoden("PUT")) == 1

    def test_passwort_taucht_nie_in_status_oder_log_auf(self, db, aktiv, caplog):
        import logging

        self._zukunft(db)
        server = FakeICloud()
        server.fehler = 500
        sync = _sync(server)
        with caplog.at_level(logging.DEBUG):
            sync.einmal(db)

        assert PASSWORT not in caplog.text and PASSWORT not in sync.status


# --- Passwortspeicher ----------------------------------------------------------

class FakeCred:
    CRED_TYPE_GENERIC = 1
    CRED_PERSIST_LOCAL_MACHINE = 2

    class Fehler(Exception):
        def __init__(self, winerror, strerror="x"):
            self.winerror, self.strerror = winerror, strerror

    def __init__(self):
        self.speicher: dict[str, bytes] = {}

    def CredWrite(self, eintrag, flags):
        self.speicher[eintrag["TargetName"]] = eintrag["CredentialBlob"].encode("utf-16-le")

    def CredRead(self, ziel, typ):
        if ziel not in self.speicher:
            raise self.Fehler(1168)
        return {"CredentialBlob": self.speicher[ziel]}

    def CredDelete(self, ziel, typ, flags):
        if ziel not in self.speicher:
            raise self.Fehler(1168)
        del self.speicher[ziel]


@pytest.fixture
def cred(monkeypatch):
    fake = FakeCred()
    monkeypatch.setattr(geheimnisse, "_win32cred", lambda: (fake, type("P", (), {"error": FakeCred.Fehler})))
    return fake


class TestGeheimnisse:
    def test_speichern_lesen_loeschen(self, cred):
        geheimnisse.speichern("icloud", "pässwort-1")
        assert geheimnisse.lesen("icloud") == "pässwort-1"
        assert list(cred.speicher) == ["Briefly:icloud"]
        geheimnisse.loeschen("icloud")
        assert geheimnisse.lesen("icloud") is None

    def test_loeschen_ohne_eintrag_ist_kein_fehler(self, cred):
        geheimnisse.loeschen("gibt-es-nicht")

    def test_anderer_fehler_wird_gemeldet(self, cred, monkeypatch):
        def kaputt(*a):
            raise FakeCred.Fehler(5, "Zugriff verweigert")

        monkeypatch.setattr(cred, "CredRead", kaputt)
        with pytest.raises(geheimnisse.GeheimnisFehler, match="Zugriff verweigert"):
            geheimnisse.lesen("icloud")


# --- Outlook nachtragen --------------------------------------------------------

class TestOutlookNachtragen:
    def test_nur_offene_ohne_termin(self, db, monkeypatch):
        a = db.add_frist("a", "2026-09-01")
        b = db.add_frist("b", "2026-09-02")
        c = db.add_frist("c", "2026-09-03")
        db.setze_outlook_item_id(b, "schon-da")
        db.markiere_erledigt(c)
        monkeypatch.setattr(kalender_sync, "get_kalender_anbindung", lambda: "outlook")
        synchronisiert = []
        monkeypatch.setattr(kalender_sync, "frist_synchronisieren", lambda d, f: synchronisiert.append(f.id))

        assert kalender_sync.alle_nachtragen(db) == 1 and synchronisiert == [a]

    def test_ohne_outlook_nichts(self, db, monkeypatch):
        db.add_frist("a", "2026-09-01")
        monkeypatch.setattr(kalender_sync, "get_kalender_anbindung", lambda: "aus")
        assert kalender_sync.alle_nachtragen(db) == 0
