"""Termine als eigene Art, ausblendbare abgelaufene Fristen und der
Bildvergleich bei Duplikaten."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest
from PIL import Image

import config
import extraction
import handy_ics
import handy_sync
import mail_versand
import reminders
import ui_fenster
from database import Database, Frist
from eingang import EingangFehler, pruefe_felder
from ui_archiv import Archiv
from ui_daten import Uebersicht, UiFehler

HEUTE = date.today()
BALD = (HEUTE + timedelta(days=5)).isoformat()
VORBEI = (HEUTE - timedelta(days=5)).isoformat()


def _termin(**kw) -> Frist:
    basis = dict(id=7, dokument_id=None, dateipfad=r"C:\geheim\brief.pdf", absender="Musteramt", frist_datum="2027-03-04",
                 frist_art="Termin", erledigt=False, erinnerung_gesendet_am=None, erstellt_am="x",
                 uhrzeit="08:30", ort="Raum 3, Musterweg 1")
    return Frist(**{**basis, **kw})


class TestErkennung:
    @pytest.mark.parametrize("text, erwartet", [
        ("8 Uhr", "08:00"), ("um 08.00 Uhr", "08:00"), ("8:05", "08:05"), ("14 h", "14:00"),
        ("30.10.2026 um 14:30", "14:30"), ("12.10.2026", None), ("25:00", None), ("", None), (None, None),
    ])
    def test_uhrzeit(self, text, erwartet):
        assert extraction._normalize_uhrzeit(text) == erwartet

    def test_termin_behaelt_uhrzeit_und_ort(self):
        daten = extraction._normalize_termin({"hat_frist": False, "frist_art": "Termin", "frist_datum": BALD,
                                              "termin_uhrzeit": "8 Uhr", "termin_ort": "  Raum 3 "})

        assert daten["hat_frist"] is True and daten["termin_uhrzeit"] == "08:00" and daten["termin_ort"] == "Raum 3"

    def test_frist_hat_weder_uhrzeit_noch_ort(self):
        daten = extraction._normalize_termin({"frist_art": "Zahlungsfrist", "termin_uhrzeit": "8:00", "termin_ort": "x"})

        assert daten["termin_uhrzeit"] is None and daten["termin_ort"] is None

    def test_schemas_und_regeln(self):
        for schema in (extraction.OLLAMA_SCHEMA, extraction.EXTRACTION_SCHEMA):
            assert {"termin_uhrzeit", "termin_ort"} <= set(schema["required"]) <= set(schema["properties"])
            assert "Termin" in schema["properties"]["frist_art"]["enum"]
        assert "termin_uhrzeit" in extraction.SYSTEM_PROMPT


class TestPruefen:
    def _felder(self, **kw):
        return {"datum": "2026-03-04", "hat_frist": True, "frist_datum": BALD, "frist_art": "Termin", **kw}

    def test_gueltiger_termin(self):
        sauber = pruefe_felder(self._felder(termin_uhrzeit="08:30", termin_ort="Raum 3"))

        assert sauber["termin_uhrzeit"] == "08:30" and sauber["termin_ort"] == "Raum 3"

    @pytest.mark.parametrize("uhrzeit", ["8:30", "24:00", "morgens"])
    def test_ungueltige_uhrzeit(self, uhrzeit):
        with pytest.raises(EingangFehler, match="Uhrzeit"):
            pruefe_felder(self._felder(termin_uhrzeit=uhrzeit))

    @pytest.mark.parametrize("aenderung", [{"frist_art": "Zahlungsfrist"}, {"hat_frist": False}])
    def test_uhrzeit_nur_beim_termin(self, aenderung):
        sauber = pruefe_felder(self._felder(termin_uhrzeit="08:30", termin_ort="x", **aenderung))

        assert sauber["termin_uhrzeit"] is None and sauber["termin_ort"] is None


class TestDatenbank:
    def test_speichern_und_aendern(self, tmp_path):
        db = Database(tmp_path / "x.db")
        nummer = db.add_dokument(["a.pdf"], "a.pdf", {"absender": "Amt", "hat_frist": True, "frist_datum": BALD,
                                 "frist_art": "Termin", "termin_uhrzeit": "09:00", "termin_ort": "Rathaus"}, provider="ollama")
        termin = db.fristen_fuer_dokument(nummer)[0]
        assert (termin.ist_termin, termin.uhrzeit, termin.ort) == (True, "09:00", "Rathaus")

        frist = db.add_frist("b.pdf", BALD, frist_art="Zahlungsfrist", uhrzeit="09:00", ort="x")
        assert db.frist(frist).uhrzeit is None and db.frist(frist).ort is None

    def test_alte_datenbank_bekommt_die_spalten(self, tmp_path):
        pfad = tmp_path / "alt.db"
        with sqlite3.connect(pfad) as alt:
            alt.execute("CREATE TABLE fristen (id INTEGER PRIMARY KEY AUTOINCREMENT, dokument_id INTEGER, dateipfad TEXT NOT NULL,"
                        " absender TEXT, frist_datum TEXT NOT NULL, frist_art TEXT, erledigt INTEGER NOT NULL DEFAULT 0,"
                        " erinnerung_gesendet_am TEXT, erstellt_am TEXT NOT NULL)")
            alt.execute("INSERT INTO fristen (dateipfad, frist_datum, frist_art, erstellt_am) VALUES ('a', '2027-01-01', 'Sonstige', 'x')")
        alt.close()

        db = Database(pfad)

        assert [(f.frist_art, f.uhrzeit, f.ort) for f in db.alle_fristen()] == [("Sonstige", None, None)]


class TestKalender:
    def test_ics_mit_uhrzeit_und_ort(self):
        text = reminders.fristen_ics_inhalt([_termin()])

        assert "DTSTART:20270304T083000" in text and "DTEND:20270304T093000" in text
        assert "SUMMARY:Termin - Musteramt" in text and "LOCATION:Raum 3\\, Musterweg 1" in text and "-PT2H" in text

    def test_ics_ohne_uhrzeit_ganztaegig(self):
        text = reminders.fristen_ics_inhalt([_termin(uhrzeit=None, ort=None)])

        assert "DTSTART;VALUE=DATE:20270304" in text and "LOCATION" not in text and "-PT2H" not in text

    def test_erinnerung(self):
        titel, text = reminders._notification_text(_termin(frist_datum=BALD))

        assert titel == "Termin in 5 Tag(en) um 08:30 Uhr" and "Raum 3" in text

    def test_handy_ort_und_absender_nur_auf_wunsch(self):
        ohne = "\n".join(handy_ics.ereignis(_termin(), "u", mit_absender=False))
        mit = "\n".join(handy_ics.ereignis(_termin(), "u", mit_absender=True))

        assert "SUMMARY:Termin\n" in ohne + "\n" and "Raum" not in ohne and "Musteramt" not in ohne and "geheim" not in ohne
        assert "DTSTART:20270304T083000" in ohne and "TRANSP:OPAQUE" in ohne
        assert "LOCATION:Raum 3" in mit and "Musteramt" in mit and "geheim" not in mit

    def test_pruefsumme_alter_fristen_unveraendert(self):
        """Sonst würde nach dem Update jede Frist erneut verschickt."""
        import hashlib

        frist = _termin(frist_art="Zahlungsfrist", uhrzeit=None, ort=None)
        alt = hashlib.sha256("2027-03-04|Frist: Zahlungsfrist".encode()).hexdigest()

        assert handy_sync._pruefsumme(frist, False) == alt
        assert handy_sync._pruefsumme(_termin(), False) != handy_sync._pruefsumme(_termin(uhrzeit="09:00"), False)
        assert handy_sync._pruefsumme(_termin(), False) == handy_sync._pruefsumme(_termin(ort="anderswo"), False)

    def test_mail(self):
        konto = mail_versand.MailKonto(anbieter="gmail", benutzer="ich@example.com", passwort="x" * 16, empfaenger="")

        nachricht = mail_versand.fristen_nachricht(konto, [_termin()], "i", mit_absender=False)

        assert "am 04.03.2027 um 08:30 Uhr" in nachricht["Subject"]
        assert "Fristen und Termine" in nachricht.get_body(("plain",)).get_content()


@pytest.fixture
def ordner(isolierte_umgebung, monkeypatch) -> Path:
    monkeypatch.delenv("BRIEFLY_ABGELAUFENE_ANZEIGEN", raising=False)
    for name in ("Eingang", "Archiv"):
        (isolierte_umgebung / name).mkdir()
    (isolierte_umgebung / "settings.json").write_text(json.dumps({
        "eingangsordner": str(isolierte_umgebung / "Eingang"), "zielordner": str(isolierte_umgebung / "Archiv"),
    }), encoding="utf-8")
    return isolierte_umgebung


class TestAbgelaufene:
    def test_standard_ist_aus_und_umschaltbar(self, ordner):
        assert config.should_zeige_abgelaufene() is False
        db = Database()
        u = Uebersicht(db)
        assert u.daten({})["abgelaufeneAnzeigen"] is False and u.fristen()["abgelaufeneAnzeigen"] is False

        config.set_env_wert("BRIEFLY_ABGELAUFENE_ANZEIGEN", "true")

        assert u.daten({})["abgelaufeneAnzeigen"] is True

    @pytest.mark.parametrize("anzeigen, erwartet", [("false", 1), ("true", 2)])
    def test_archiv_zaehlt_abgelaufene_nur_auf_wunsch(self, ordner, monkeypatch, anzeigen, erwartet):
        monkeypatch.setenv("BRIEFLY_ABGELAUFENE_ANZEIGEN", anzeigen)
        db = Database()
        nummer = db.add_dokument(["a.pdf"], str(ordner / "a.pdf"), {"absender": "Amt"}, provider="ollama")
        for datum in (VORBEI, BALD):
            db.add_frist(str(ordner / "a.pdf"), datum, dokument_id=nummer)

        archiv = Archiv(db, sichern=lambda: None, zuruecklegen=lambda _i: None)

        assert archiv.liste()["dokumente"][0]["fristen"] == erwartet
        assert len(db.alle_fristen()) == 2  # gespeichert bleiben immer beide


class TestBearbeiten:
    def test_frist_wird_zum_termin(self, ordner):
        db = Database()
        nummer = db.add_frist("a.pdf", BALD, frist_art="Zahlungsfrist")
        bruecke = ui_fenster.Bruecke(Uebersicht(db))

        antwort = bruecke.frist_speichern(nummer, {"datum": BALD, "art": "Termin", "uhrzeit": "08:00", "ort": "Raum 1"})

        assert antwort["ok"] and (db.frist(nummer).uhrzeit, db.frist(nummer).ort) == ("08:00", "Raum 1")
        assert bruecke.fristen()["daten"]["fristen"][0]["uhrzeit"] == "08:00"
        bruecke.frist_speichern(nummer, {"datum": BALD, "art": "Sonstige", "uhrzeit": "08:00", "ort": "Raum 1"})
        assert db.frist(nummer).uhrzeit is None and db.frist(nummer).ort is None

    def test_ungueltige_uhrzeit(self, ordner):
        db = Database()
        nummer = db.add_frist("a.pdf", BALD)

        with pytest.raises(UiFehler, match="Uhrzeit"):
            Uebersicht(db).speichere_frist(nummer, "", BALD, "Termin", "8 Uhr")


class TestDuplikatBilder:
    """Der Hinweis nennt das Gegenstück, damit die Seite beide Bilder zeigt."""

    def test_wartend_und_archiv(self, u):
        for name in ("a.png", "b.png"):
            Image.new("RGB", (60, 80), "white").save(u.eingang / name)
        ids = u.starte()

        eintraege = {e["datei"]: e for e in u.e.eintraege()}
        zweite = next(e for e in eintraege.values() if e["duplikat"])
        erste = next(e for e in eintraege.values() if not e["duplikat"])
        assert zweite["duplikatZiel"]["art"] == "eingang" and zweite["duplikatZiel"]["id"] == erste["id"]
        assert erste["duplikatZiel"] is None and zweite["duplikatZiel"]["seiten"] == 1

        u.e.ablegen(erste["id"], u.e.detail(erste["id"])["felder"], [])
        ziel = u.e.detail(ids[zweite["datei"]])["duplikatZiel"]
        assert ziel == {"art": "archiv", "id": u.db.alle_dokumente()[0].id}
        bruecke = ui_fenster.Bruecke(None, betrieb=type("B", (), {"eingang": u.e})())
        antwort = bruecke.eintrag_ablegen(zweite["id"], u.e.detail(zweite["id"])["felder"], [], False)
        # gleiche Angaben wie die erste Datei, also Rückfrage mit Gegenstück
        assert antwort["ok"] or antwort["vergleich"] == ziel

    def test_rueckfrage_nennt_das_gegenstueck(self, u):
        u.datei("a.jpg")
        u.datei("b.jpg", b"anderer inhalt")
        gleich = {"absender": "Amt", "betreff": "Bescheid", "datum": "2026-03-04"}
        u.antworten.update({"a.jpg": gleich, "b.jpg": gleich})
        ids = u.starte()
        u.e.ablegen(ids["a.jpg"], u.e.detail(ids["a.jpg"])["felder"], [])
        bruecke = ui_fenster.Bruecke(None, betrieb=type("B", (), {"eingang": u.e})())

        antwort = bruecke.eintrag_ablegen(ids["b.jpg"], u.e.detail(ids["b.jpg"])["felder"], [], False)

        assert antwort["ok"] is False and antwort["vergleich"] == {"art": "archiv", "id": u.db.alle_dokumente()[0].id}


class TestAblegenAlsTermin:
    def test_vom_erkennen_bis_zum_kalendereintrag(self, u):
        gemeldet: list = []
        u.e._bei_frist = lambda titel, text: gemeldet.append((titel, text))
        u.datei("einladung.jpg")
        u.antworten["einladung.jpg"] = {"hat_frist": True, "frist_datum": BALD, "frist_art": "Termin",
                                        "termin_uhrzeit": "08:00", "termin_ort": "Raum 3"}
        kennung = u.starte()["einladung.jpg"]

        assert gemeldet[0][0] == "Neuer Termin erkannt" and "um 08:00 Uhr" in gemeldet[0][1]
        assert u.kurz("einladung.jpg")["fristUhrzeit"] == "08:00"
        assert u.e.ablegen_mehrere([kennung])["uebersprungen"] == ["einladung.jpg (Termin erkannt)"]
        felder = u.e.detail(kennung)["felder"]
        u.e.ablegen(kennung, {**felder, "termin_uhrzeit": "09:15"}, [])

        assert [(f.frist_art, f.uhrzeit, f.ort) for f in u.db.alle_fristen()] == [("Termin", "09:15", "Raum 3")]


# Eingang mit echten Dateien und Datenbank wie in test_eingang.py
from test_eingang import u  # noqa: E402,F401
