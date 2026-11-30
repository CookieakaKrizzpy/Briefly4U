"""Tests für database.py."""
from __future__ import annotations

from datetime import date, timedelta

import database as database_modul


def test_database_ohne_pfad_liest_default_zur_aufrufzeit(tmp_path, monkeypatch):
    """DEFAULT_DB_PATH muss zur Laufzeit gelesen werden, sonst schreiben Tests in die
    echte Datenbank.
    """
    fake_pfad = tmp_path / "custom_default.db"
    monkeypatch.setattr(database_modul, "DEFAULT_DB_PATH", fake_pfad)

    db = database_modul.Database()

    assert db.db_path == fake_pfad
    assert fake_pfad.is_file()


def _extraktion(**overrides) -> dict:
    basis = {
        "absender": "Finanzamt Musterstadt",
        "empfaenger": None,
        "datum": "2026-08-01",
        "betreff": "Steuerbescheid",
        "kategorie": "Behörde",
        "kurzzusammenfassung": "Test",
        "konfidenz": 0.9,
        "hat_frist": False,
        "frist_datum": None,
        "frist_art": None,
    }
    basis.update(overrides)
    return basis


class TestDokumente:
    def test_add_und_get_dokument(self, db):
        dok_id = db.add_dokument(
            quelldateien=["a.jpg", "b.jpg"],
            zielpfad="/ziel/a.jpg",
            extraktion=_extraktion(),
            provider="ollama",
            datei_hash="abc123",
        )
        dok = db.get_dokument(dok_id)
        assert dok is not None
        assert dok.quelldateien == ["a.jpg", "b.jpg"]
        assert dok.absender == "Finanzamt Musterstadt"
        assert dok.datei_hash == "abc123"
        assert dok.provider == "ollama"

    def test_get_dokument_nicht_vorhanden(self, db):
        assert db.get_dokument(999) is None

    def test_alle_dokumente_neueste_zuerst(self, db):
        # erstellt_am ist nur sekundengenau, deshalb hier fest gesetzt.
        id1 = db.add_dokument(["a.jpg"], "/z/a.jpg", _extraktion(betreff="Erstes"), "ollama")
        id2 = db.add_dokument(["b.jpg"], "/z/b.jpg", _extraktion(betreff="Zweites"), "ollama")
        with db._cursor() as cur:
            cur.execute("UPDATE dokumente SET erstellt_am = ? WHERE id = ?", ("2026-01-01T10:00:00", id1))
            cur.execute("UPDATE dokumente SET erstellt_am = ? WHERE id = ?", ("2026-01-02T10:00:00", id2))

        alle = db.alle_dokumente()
        assert [d.id for d in alle] == [id2, id1]

    def test_finde_dokument_nach_hash(self, db):
        db.add_dokument(["a.jpg"], "/z/a.jpg", _extraktion(), "ollama", datei_hash="hash1")
        gefunden = db.finde_dokument_nach_hash("hash1")
        assert gefunden is not None
        assert gefunden.zielpfad == "/z/a.jpg"
        assert db.finde_dokument_nach_hash("unbekannt") is None

    def test_finde_dokument_nach_zielpfad(self, db):
        dok_id = db.add_dokument(["a.jpg"], "/z/a.jpg", _extraktion(), "ollama")
        gefunden = db.finde_dokument_nach_zielpfad("/z/a.jpg")
        assert gefunden is not None
        assert gefunden.id == dok_id
        assert db.finde_dokument_nach_zielpfad("/z/nicht_vorhanden.jpg") is None

    def test_finde_dokument_nach_inhalt_findet_gleichen_absender_datum_betreff(self, db):
        db.add_dokument(
            ["a.jpg"], "/z/a.jpg",
            _extraktion(absender="Finanzamt Musterstadt", datum="2026-08-01", betreff="Steuerbescheid"),
            "ollama",
        )
        gefunden = db.finde_dokument_nach_inhalt("Finanzamt Musterstadt", "2026-08-01", "Steuerbescheid")
        assert gefunden is not None
        assert gefunden.zielpfad == "/z/a.jpg"

    def test_finde_dokument_nach_inhalt_ignoriert_gross_kleinschreibung(self, db):
        db.add_dokument(
            ["a.jpg"], "/z/a.jpg",
            _extraktion(absender="Finanzamt Musterstadt", datum="2026-08-01", betreff="Steuerbescheid"),
            "ollama",
        )
        gefunden = db.finde_dokument_nach_inhalt("FINANZAMT musterstadt", "2026-08-01", "steuerbescheid")
        assert gefunden is not None

    def test_finde_dokument_nach_inhalt_erkennt_bewusst_KEINE_bytegleichheit(self, db):
        """Zweites Foto desselben Briefs: anderer Hash, gleicher Inhalt."""
        db.add_dokument(
            ["foto_montag.jpg"], "/z/foto_montag.jpg",
            _extraktion(absender="Finanzamt Musterstadt", datum="2026-08-01", betreff="Steuerbescheid"),
            "ollama", datei_hash="hash_montag",
        )
        gefunden = db.finde_dokument_nach_inhalt("Finanzamt Musterstadt", "2026-08-01", "Steuerbescheid")
        assert gefunden is not None  # trotz komplett anderem Hash gefunden
        assert db.finde_dokument_nach_hash("hash_dienstag") is None  # die Hash-Suche findet es nicht

    def test_finde_dokument_nach_inhalt_unterschiedlicher_betreff_kein_treffer(self, db):
        db.add_dokument(
            ["a.jpg"], "/z/a.jpg",
            _extraktion(absender="Finanzamt Musterstadt", datum="2026-08-01", betreff="Steuerbescheid"),
            "ollama",
        )
        gefunden = db.finde_dokument_nach_inhalt("Finanzamt Musterstadt", "2026-08-01", "Mahnung")
        assert gefunden is None

    def test_finde_dokument_nach_inhalt_ohne_ausreichende_angaben_gibt_none(self, db):
        db.add_dokument(
            ["a.jpg"], "/z/a.jpg",
            _extraktion(absender="Finanzamt Musterstadt", datum="2026-08-01", betreff="Steuerbescheid"),
            "ollama",
        )
        assert db.finde_dokument_nach_inhalt(None, "2026-08-01", "Steuerbescheid") is None
        assert db.finde_dokument_nach_inhalt("Finanzamt Musterstadt", None, "Steuerbescheid") is None
        assert db.finde_dokument_nach_inhalt("Finanzamt Musterstadt", "2026-08-01", None) is None

    def test_delete_dokument_kaskadiert_auf_fristen(self, db):
        dok_id = db.add_dokument(
            ["a.jpg"], "/z/a.jpg",
            _extraktion(hat_frist=True, frist_datum="2026-09-01", frist_art="Widerspruch"),
            "ollama",
        )
        fristen_vorher = db.fristen_fuer_dokument(dok_id)
        assert len(fristen_vorher) == 1

        db.delete_dokument(dok_id)

        assert db.get_dokument(dok_id) is None
        assert db.frist(fristen_vorher[0].id) is None  # ON DELETE CASCADE

    def test_update_dokument_nur_whitelist_felder(self, db):
        dok_id = db.add_dokument(["a.jpg"], "/z/a.jpg", _extraktion(), "ollama")

        db.update_dokument(dok_id, {"absender": "Neuer Absender", "id": 999, "provider": "gehackt"})

        dok = db.get_dokument(dok_id)
        assert dok.absender == "Neuer Absender"
        assert dok.id == dok_id  # "id" bleibt unverändert
        assert dok.provider == "ollama"  # "provider" steht nicht auf der Whitelist

    def test_update_dokument_leere_felder_aendert_nichts(self, db):
        dok_id = db.add_dokument(["a.jpg"], "/z/a.jpg", _extraktion(), "ollama")
        db.update_dokument(dok_id, {"unbekanntes_feld": "x"})
        dok = db.get_dokument(dok_id)
        assert dok.absender == "Finanzamt Musterstadt"  # unverändert

    def test_add_dokument_mit_frist_legt_frist_automatisch_an(self, db):
        dok_id = db.add_dokument(
            ["a.jpg"], "/z/a.jpg",
            _extraktion(hat_frist=True, frist_datum="2026-09-15", frist_art="Zahlung"),
            "ollama",
        )
        fristen = db.fristen_fuer_dokument(dok_id)
        assert len(fristen) == 1
        assert fristen[0].frist_datum == "2026-09-15"
        assert fristen[0].frist_art == "Zahlung"
        assert fristen[0].erledigt is False

    def test_add_dokument_ohne_frist_datum_legt_keine_frist_an(self, db):
        dok_id = db.add_dokument(["a.jpg"], "/z/a.jpg", _extraktion(hat_frist=True), "ollama")
        assert db.fristen_fuer_dokument(dok_id) == []


class TestFristen:
    def test_add_und_get_frist(self, db):
        frist_id = db.add_frist(dateipfad="/z/a.jpg", frist_datum="2026-10-01", frist_art="Widerspruch")
        frist = db.frist(frist_id)
        assert frist is not None
        assert frist.frist_datum == "2026-10-01"
        assert frist.erledigt is False

    def test_frist_nicht_vorhanden(self, db):
        assert db.frist(999) is None

    def test_alle_fristen_sortiert_nach_datum(self, db):
        db.add_frist(dateipfad="/z/spaet.jpg", frist_datum="2026-12-01")
        db.add_frist(dateipfad="/z/frueh.jpg", frist_datum="2026-09-01")
        fristen = db.alle_fristen()
        assert [f.dateipfad for f in fristen] == ["/z/frueh.jpg", "/z/spaet.jpg"]

    def test_alle_fristen_nur_offene(self, db):
        offen_id = db.add_frist(dateipfad="/z/offen.jpg", frist_datum="2026-09-01")
        erledigt_id = db.add_frist(dateipfad="/z/erledigt.jpg", frist_datum="2026-09-02")
        db.markiere_erledigt(erledigt_id)

        alle = db.alle_fristen()
        nur_offene = db.alle_fristen(nur_offene=True)
        assert len(alle) == 2
        assert [f.id for f in nur_offene] == [offen_id]

    def test_faellige_fristen_innerhalb_tage_und_ueberfaellig(self, db):
        heute = date(2026, 9, 1)
        db.add_frist(dateipfad="/z/ueberfaellig.jpg", frist_datum="2026-08-01")
        db.add_frist(dateipfad="/z/bald.jpg", frist_datum="2026-09-05")
        db.add_frist(dateipfad="/z/spaeter.jpg", frist_datum="2026-12-01")

        faellig = db.faellige_fristen(innerhalb_tage=7, ab=heute)
        pfade = {f.dateipfad for f in faellig}
        assert pfade == {"/z/ueberfaellig.jpg", "/z/bald.jpg"}

    def test_faellige_fristen_ohne_abgelaufene(self, db):
        heute = date(2026, 9, 1)
        db.add_frist(dateipfad="/z/abgelaufen.jpg", frist_datum="2026-08-31")
        db.add_frist(dateipfad="/z/heute.jpg", frist_datum="2026-09-01")
        db.add_frist(dateipfad="/z/bald.jpg", frist_datum="2026-09-05")
        db.add_frist(dateipfad="/z/spaeter.jpg", frist_datum="2026-12-01")

        pfade = {f.dateipfad for f in db.faellige_fristen(7, ab=heute, inkl_abgelaufene=False)}

        assert pfade == {"/z/heute.jpg", "/z/bald.jpg"}

    def test_abgelaufene_fristen_nur_offene_vor_heute(self, db):
        heute = date(2026, 9, 1)
        db.add_frist(dateipfad="/z/alt.jpg", frist_datum="2022-11-01")
        erledigt = db.add_frist(dateipfad="/z/alt_erledigt.jpg", frist_datum="2023-01-01")
        db.markiere_erledigt(erledigt)
        db.add_frist(dateipfad="/z/heute.jpg", frist_datum="2026-09-01")
        db.add_frist(dateipfad="/z/spaeter.jpg", frist_datum="2026-12-01")

        assert [f.dateipfad for f in db.abgelaufene_fristen(heute)] == ["/z/alt.jpg"]

    def test_faellige_fristen_ignoriert_erledigte(self, db):
        frist_id = db.add_frist(dateipfad="/z/a.jpg", frist_datum=date.today().isoformat())
        db.markiere_erledigt(frist_id)
        assert db.faellige_fristen(innerhalb_tage=7) == []

    def test_markiere_erledigt_und_zurueck(self, db):
        frist_id = db.add_frist(dateipfad="/z/a.jpg", frist_datum="2026-09-01")
        db.markiere_erledigt(frist_id)
        assert db.frist(frist_id).erledigt is True
        db.markiere_erledigt(frist_id, erledigt=False)
        assert db.frist(frist_id).erledigt is False

    def test_markiere_erinnerung_gesendet(self, db):
        frist_id = db.add_frist(dateipfad="/z/a.jpg", frist_datum="2026-09-01")
        db.markiere_erinnerung_gesendet(frist_id, wann=date(2026, 8, 25))
        assert db.frist(frist_id).erinnerung_gesendet_am == "2026-08-25"

    def test_update_frist_nur_whitelist_felder(self, db):
        frist_id = db.add_frist(dateipfad="/z/a.jpg", frist_datum="2026-09-01", frist_art="Alt")

        db.update_frist(frist_id, {"frist_art": "Neu", "id": 999, "erledigt": 1})

        frist = db.frist(frist_id)
        assert frist.frist_art == "Neu"
        assert frist.id == frist_id  # "id" wurde nicht übernommen
        assert frist.erledigt is False  # "erledigt" steht nicht auf FRIST_EDITIERBARE_FELDER

    def test_update_frist_ohne_gueltige_felder_aendert_nichts(self, db):
        frist_id = db.add_frist(dateipfad="/z/a.jpg", frist_datum="2026-09-01")
        db.update_frist(frist_id, {"nichts_bekanntes": "x"})
        assert db.frist(frist_id).frist_datum == "2026-09-01"


class TestAktualisierePfadUndAbsender:
    """Dokumente und Fristen ziehen beim Umbenennen gemeinsam mit."""

    def test_aktualisiert_dokument_zielpfad_und_absender(self, db):
        dok_id = db.add_dokument(
            ["a.jpg"], "/z/Alte Schreibweise/brief.jpg", _extraktion(absender="Alte Schreibweise"), "ollama"
        )
        db.aktualisiere_pfad_und_absender(
            "/z/Alte Schreibweise/brief.jpg", "/z/Neue Schreibweise/brief.jpg", "Neue Schreibweise"
        )
        dok = db.get_dokument(dok_id)
        assert dok.zielpfad == "/z/Neue Schreibweise/brief.jpg"
        assert dok.absender == "Neue Schreibweise"

    def test_aktualisiert_zugehoerige_frist_mit(self, db):
        db.add_dokument(
            ["a.jpg"], "/z/Alte Schreibweise/brief.jpg",
            _extraktion(absender="Alte Schreibweise", hat_frist=True, frist_datum="2026-09-01"),
            "ollama",
        )
        db.aktualisiere_pfad_und_absender(
            "/z/Alte Schreibweise/brief.jpg", "/z/Neue Schreibweise/brief.jpg", "Neue Schreibweise"
        )
        frist = db.alle_fristen()[0]
        assert frist.dateipfad == "/z/Neue Schreibweise/brief.jpg"
        assert frist.absender == "Neue Schreibweise"

    def test_trifft_nur_exakten_pfad_nicht_andere_dokumente(self, db):
        anderer_id = db.add_dokument(["b.jpg"], "/z/Anderer Ordner/brief.jpg", _extraktion(), "ollama")
        db.aktualisiere_pfad_und_absender("/z/Alte Schreibweise/brief.jpg", "/z/Neue Schreibweise/brief.jpg", "Neu")
        unveraendert = db.get_dokument(anderer_id)
        assert unveraendert.zielpfad == "/z/Anderer Ordner/brief.jpg"

    def test_unbekannter_alter_pfad_aendert_nichts_wirft_nicht(self, db):
        db.aktualisiere_pfad_und_absender("/z/nicht/vorhanden.jpg", "/z/neu.jpg", "Neu")  # wirft nicht


class TestNebenlaeufigkeit:
    """Mehrere Threads schreiben und lesen gleichzeitig (parallele Analyse,
    Erinnerungen, Kalender), ohne 'database is locked'."""

    def test_wal_modus_ist_aktiv(self, tmp_path):
        import sqlite3

        db = database_modul.Database(tmp_path / "wal.db")
        conn = sqlite3.connect(db.db_path)
        try:
            assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        finally:
            conn.close()

    def test_parallele_schreiber_und_leser_ohne_fehler(self, tmp_path):
        import threading

        db = database_modul.Database(tmp_path / "parallel.db")
        fehler: list[Exception] = []

        def schreiber(n: int) -> None:
            try:
                for i in range(25):
                    dok_id = db.add_dokument([f"{n}_{i}.jpg"], f"Z/{n}_{i}.jpg", {"absender": f"A{n}", "betreff": f"B{i}"}, "ollama")
                    db.add_frist(f"Z/{n}_{i}.jpg", "2026-12-01", dokument_id=dok_id, absender=f"A{n}")
            except Exception as e:  # noqa: BLE001
                fehler.append(e)

        def leser() -> None:
            try:
                for _ in range(60):
                    db.alle_dokumente()
                    db.alle_fristen()
            except Exception as e:  # noqa: BLE001
                fehler.append(e)

        threads = [threading.Thread(target=schreiber, args=(n,)) for n in range(6)]
        threads += [threading.Thread(target=leser) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)

        assert fehler == []
        assert len(db.alle_dokumente()) == 6 * 25
        assert len(db.alle_fristen()) == 6 * 25

    def test_sicherung_einer_wal_datenbank_enthaelt_alle_daten(self, tmp_path):
        import backup

        db = database_modul.Database(tmp_path / "wal2.db")
        db.add_dokument(["a.jpg"], "Z/a.jpg", {"absender": "A", "betreff": "NUR-IM-WAL"}, "ollama")
        # kein Checkpoint erzwungen: der Eintrag steht ggf. nur in der -wal-Datei
        backup.sichern_nach(tmp_path / "kopie.db", db.db_path)

        backup.pruefe_sicherung(tmp_path / "kopie.db")
        assert [d.betreff for d in database_modul.Database(tmp_path / "kopie.db").alle_dokumente()] == ["NUR-IM-WAL"]
