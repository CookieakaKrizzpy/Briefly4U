"""Tests für backup.py."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import pytest

import backup
from app_settings import AppSettings
from database import Database


def _db_mit_dokument(pfad, betreff="Rechnung"):
    db = Database(pfad)
    db.add_dokument(["a.jpg"], "Z/a.jpg", {"absender": "Stadtwerke", "betreff": betreff}, "ollama")
    return db


def _betreffe(pfad) -> list[str]:
    conn = sqlite3.connect(pfad)
    try:
        return [r[0] for r in conn.execute("SELECT betreff FROM dokumente ORDER BY id")]
    finally:
        conn.close()


class TestSichernUndPruefen:
    def test_sicherung_enthaelt_die_daten(self, tmp_path):
        quelle = tmp_path / "briefly.db"
        _db_mit_dokument(quelle)

        backup.sichern_nach(tmp_path / "kopie.db", quelle)

        assert _betreffe(tmp_path / "kopie.db") == ["Rechnung"]

    def test_ueberschreibt_vorhandene_zieldatei(self, tmp_path):
        quelle = tmp_path / "briefly.db"
        _db_mit_dokument(quelle)
        ziel = tmp_path / "kopie.db"
        ziel.write_text("muell")

        backup.sichern_nach(ziel, quelle)

        assert _betreffe(ziel) == ["Rechnung"]

    def test_ohne_datenbank_klare_fehlermeldung(self, tmp_path):
        with pytest.raises(backup.SicherungsFehler, match="noch keine Datenbank"):
            backup.sichern_nach(tmp_path / "x.db", tmp_path / "gibt-es-nicht.db")

    def test_pfad_mit_raute_funktioniert(self, tmp_path):
        ordner = tmp_path / "#Ablage" / "Briefly"
        ordner.mkdir(parents=True)
        quelle = ordner / "briefly.db"
        _db_mit_dokument(quelle)
        backup.sichern_nach(ordner / "kopie.db", quelle)

        backup.pruefe_sicherung(ordner / "kopie.db")  # darf nicht werfen

    def test_gueltige_sicherung_wird_akzeptiert(self, tmp_path):
        _db_mit_dokument(tmp_path / "briefly.db")
        backup.pruefe_sicherung(tmp_path / "briefly.db")

    def test_fehlende_datei(self, tmp_path):
        with pytest.raises(backup.SicherungsFehler, match="existiert nicht"):
            backup.pruefe_sicherung(tmp_path / "nix.db")

    def test_keine_datenbank(self, tmp_path):
        datei = tmp_path / "foto.db"
        datei.write_bytes(b"das ist keine sqlite-datei" * 100)
        with pytest.raises(backup.SicherungsFehler):
            backup.pruefe_sicherung(datei)

    def test_fremde_datenbank_ohne_briefly_tabellen(self, tmp_path):
        fremd = tmp_path / "fremd.db"
        conn = sqlite3.connect(fremd)
        conn.execute("CREATE TABLE kontakte (name TEXT)")
        conn.commit()
        conn.close()
        with pytest.raises(backup.SicherungsFehler, match="keine Briefly-Sicherung"):
            backup.pruefe_sicherung(fremd)


class TestWiederherstellen:
    def test_ersetzt_daten_und_legt_sicherheitskopie_an(self, tmp_path):
        aktuell = tmp_path / "briefly.db"
        _db_mit_dokument(aktuell, betreff="NEU")
        alt = tmp_path / "alt.db"
        _db_mit_dokument(alt, betreff="ALT")

        kopie = backup.wiederherstellen_aus(alt, aktuell)

        assert _betreffe(aktuell) == ["ALT"]
        assert kopie is not None and kopie.parent.name == backup.BACKUP_ORDNER_NAME
        assert _betreffe(kopie) == ["NEU"]  # bisheriger Stand bleibt zurückholbar

    def test_ohne_vorhandene_datenbank_keine_sicherheitskopie(self, tmp_path):
        alt = tmp_path / "alt.db"
        _db_mit_dokument(alt, betreff="ALT")

        (tmp_path / "neu").mkdir()

        kopie = backup.wiederherstellen_aus(alt, tmp_path / "neu" / "briefly.db")

        assert kopie is None
        assert _betreffe(tmp_path / "neu" / "briefly.db") == ["ALT"]

    def test_ungueltige_sicherung_laesst_aktuelle_daten_unangetastet(self, tmp_path):
        aktuell = tmp_path / "briefly.db"
        _db_mit_dokument(aktuell, betreff="NEU")
        muell = tmp_path / "muell.db"
        muell.write_bytes(b"x" * 500)

        with pytest.raises(backup.SicherungsFehler):
            backup.wiederherstellen_aus(muell, aktuell)

        assert _betreffe(aktuell) == ["NEU"]

    def test_alte_sicherung_wird_aufs_aktuelle_schema_migriert(self, tmp_path):
        alt = tmp_path / "alt.db"
        conn = sqlite3.connect(alt)
        conn.executescript(
            """
            CREATE TABLE dokumente (id INTEGER PRIMARY KEY AUTOINCREMENT, quelldateien TEXT NOT NULL,
                zielpfad TEXT NOT NULL, absender TEXT, empfaenger TEXT, datum TEXT, betreff TEXT,
                kategorie TEXT, kurzzusammenfassung TEXT, konfidenz REAL, provider TEXT, erstellt_am TEXT NOT NULL);
            CREATE TABLE fristen (id INTEGER PRIMARY KEY AUTOINCREMENT, dokument_id INTEGER,
                dateipfad TEXT NOT NULL, absender TEXT, frist_datum TEXT NOT NULL, frist_art TEXT,
                erledigt INTEGER NOT NULL DEFAULT 0, erinnerung_gesendet_am TEXT, erstellt_am TEXT NOT NULL);
            """
        )
        conn.commit()
        conn.close()
        ziel = tmp_path / "briefly.db"

        backup.wiederherstellen_aus(alt, ziel)

        conn = sqlite3.connect(ziel)
        try:
            dok = {r[1] for r in conn.execute("PRAGMA table_info(dokumente)")}
            fr = {r[1] for r in conn.execute("PRAGMA table_info(fristen)")}
        finally:
            conn.close()
        assert "datei_hash" in dok
        assert "outlook_item_id" in fr


class TestBeimStartSichern:
    @pytest.fixture
    def db(self, tmp_path):
        pfad = tmp_path / "briefly.db"
        _db_mit_dokument(pfad, betreff="V1-Stand")
        return pfad

    def test_erster_start_legt_tagessicherung_an_und_merkt_version(self, db):
        settings = AppSettings()

        angelegt = backup.beim_start_sichern(settings, "1.1.1", date(2026, 1, 5), db)

        assert [p.name for p in angelegt] == ["auto-2026-01-05.db"]
        assert settings.zuletzt_genutzte_version == "1.1.1"

    def test_nur_einmal_pro_tag(self, db):
        settings = AppSettings()
        backup.beim_start_sichern(settings, "1.1.1", date(2026, 1, 5), db)

        zweites_mal = backup.beim_start_sichern(settings, "1.1.1", date(2026, 1, 5), db)

        assert zweites_mal == []

    def test_versionswechsel_sichert_den_alten_stand(self, db):
        settings = AppSettings(zuletzt_genutzte_version="1.1.0")

        angelegt = backup.beim_start_sichern(settings, "1.2.0", date(2026, 1, 5), db)

        namen = {p.name for p in angelegt}
        assert "vor-update-1.1.0.db" in namen
        assert _betreffe(db.parent / "backups" / "vor-update-1.1.0.db") == ["V1-Stand"]
        assert settings.zuletzt_genutzte_version == "1.2.0"

    def test_ohne_versionswechsel_keine_update_sicherung(self, db):
        settings = AppSettings(zuletzt_genutzte_version="1.1.1")
        angelegt = backup.beim_start_sichern(settings, "1.1.1", date(2026, 1, 5), db)
        assert not any(p.name.startswith("vor-update") for p in angelegt)

    def test_nur_die_letzten_7_tagessicherungen_bleiben(self, db):
        settings = AppSettings()
        start = date(2026, 1, 1)
        for tag in range(10):
            backup.beim_start_sichern(settings, "1.1.1", start + timedelta(days=tag), db)

        namen = sorted(p.name for p in (db.parent / "backups").glob("auto-*.db"))

        assert len(namen) == backup.TAEGLICH_BEHALTEN
        assert namen[0] == "auto-2026-01-04.db" and namen[-1] == "auto-2026-01-10.db"

    def test_ohne_datenbank_wird_nichts_gesichert_aber_version_gemerkt(self, tmp_path):
        settings = AppSettings()
        angelegt = backup.beim_start_sichern(settings, "1.1.1", date(2026, 1, 5), tmp_path / "gibt-es-nicht.db")
        assert angelegt == []
        assert settings.zuletzt_genutzte_version == "1.1.1"

    def test_fehler_beim_sichern_verhindern_den_start_nicht(self, db, monkeypatch):
        def kaputt(*_a, **_k):
            raise RuntimeError("Platte voll")

        monkeypatch.setattr(backup, "_aelteste_entfernen", kaputt)
        settings = AppSettings()

        backup.beim_start_sichern(settings, "1.1.1", date(2026, 1, 5), db)  # darf nicht werfen

        assert settings.zuletzt_genutzte_version == "1.1.1"


def test_letzte_sicherung(isolierte_umgebung):
    assert backup.letzte_sicherung() is None
    _db_mit_dokument(isolierte_umgebung / "briefly.db")
    backup.sichern_nach(backup.backup_ordner() / "x.db")
    assert backup.letzte_sicherung() is not None
