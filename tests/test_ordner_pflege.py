"""Tests für ordner_pflege.py."""
from __future__ import annotations

from database import Database
from ordner_pflege import absender_ordner_auflisten, auf_aenderungen_pruefen, zusammenfuehren


def _extraktion(**overrides) -> dict:
    basis = {
        "absender": "Alte Schreibweise", "empfaenger": None, "datum": "2024-01-01",
        "betreff": "Betreff", "kategorie": "Behörde", "kurzzusammenfassung": "Test",
        "konfidenz": 0.9, "hat_frist": False, "frist_datum": None, "frist_art": None,
    }
    basis.update(overrides)
    return basis


class TestAbsenderOrdnerAuflisten:
    def test_leerer_zielordner_gibt_leeres_dict(self, tmp_path):
        assert absender_ordner_auflisten(tmp_path) == {}

    def test_nicht_existierender_zielordner_gibt_leeres_dict(self, tmp_path):
        assert absender_ordner_auflisten(tmp_path / "fehlt") == {}

    def test_findet_jahr_und_absender_ordner(self, tmp_path):
        (tmp_path / "Finanzamt" / "2024").mkdir(parents=True)
        (tmp_path / "Bank" / "2024").mkdir(parents=True)
        (tmp_path / "Versicherung" / "2025").mkdir(parents=True)

        ergebnis = absender_ordner_auflisten(tmp_path)

        assert ergebnis == {"Bank": ["2024"], "Finanzamt": ["2024"], "Versicherung": ["2025"]}

    def test_leeres_absender_ordner_ohne_jahr_wird_nicht_gelistet(self, tmp_path):
        (tmp_path / "Finanzamt").mkdir(parents=True)
        assert absender_ordner_auflisten(tmp_path) == {}


class TestZusammenfuehren:
    def test_verschiebt_dateien_und_aktualisiert_datenbank(self, db, tmp_path):
        pfad_a = tmp_path / "Quelle A" / "2024" / "brief_a.jpg"
        pfad_a.parent.mkdir(parents=True)
        pfad_a.write_text("a")
        pfad_b = tmp_path / "Quelle B" / "2024" / "brief_b.jpg"
        pfad_b.parent.mkdir(parents=True)
        pfad_b.write_text("b")

        dok_a = db.add_dokument(["a.jpg"], str(pfad_a), _extraktion(absender="Quelle A"), "ollama")
        dok_b = db.add_dokument(["b.jpg"], str(pfad_b), _extraktion(absender="Quelle B"), "ollama")

        anzahl = zusammenfuehren(db, tmp_path, ["Quelle A", "Quelle B"], "Gemeinsam")

        assert anzahl == 2
        assert db.get_dokument(dok_a).absender == "Gemeinsam"
        assert db.get_dokument(dok_b).absender == "Gemeinsam"
        assert "Gemeinsam" in db.get_dokument(dok_a).zielpfad
        assert not (tmp_path / "Quelle A").exists()
        assert not (tmp_path / "Quelle B").exists()


class TestAufAenderungenPruefen:
    def test_unveraenderte_pfade_werden_ignoriert(self, db, tmp_path):
        pfad = tmp_path / "Firma" / "2024" / "brief.jpg"
        pfad.parent.mkdir(parents=True)
        pfad.write_text("x")
        db.add_dokument(["a.jpg"], str(pfad), _extraktion(), "ollama")

        ergebnis = auf_aenderungen_pruefen(db, tmp_path)

        assert ergebnis.aktualisiert == 0
        assert ergebnis.mehrdeutig == []
        assert ergebnis.nicht_gefunden == []

    def test_findet_umbenannten_ordner_anhand_dateiname(self, db, tmp_path):
        alter_ordner = tmp_path / "Alte Schreibweise"
        (alter_ordner / "2024").mkdir(parents=True)
        datei = alter_ordner / "2024" / "brief.jpg"
        datei.write_text("x")
        dok_id = db.add_dokument(["a.jpg"], str(datei), _extraktion(), "ollama")

        # Manuelles Umbenennen im Explorer simulieren
        neuer_ordner = tmp_path / "Neue Schreibweise"
        alter_ordner.rename(neuer_ordner)

        ergebnis = auf_aenderungen_pruefen(db, tmp_path)

        assert ergebnis.aktualisiert == 1
        dok = db.get_dokument(dok_id)
        assert dok.zielpfad == str(neuer_ordner / "2024" / "brief.jpg")
        assert dok.absender == "Neue Schreibweise"

    def test_mehrdeutiger_treffer_wird_nicht_geraten(self, db, tmp_path):
        alter_ordner = tmp_path / "Alte Schreibweise"
        (alter_ordner / "2024").mkdir(parents=True)
        datei = alter_ordner / "2024" / "brief.jpg"
        datei.write_text("x")
        dok_id = db.add_dokument(["a.jpg"], str(datei), _extraktion(), "ollama")

        # Zwei gleichnamige Dateien, also nicht eindeutig
        alter_ordner.rename(tmp_path / "Irgendwo")
        (tmp_path / "Anderswo" / "2024").mkdir(parents=True)
        (tmp_path / "Anderswo" / "2024" / "brief.jpg").write_text("y")

        ergebnis = auf_aenderungen_pruefen(db, tmp_path)

        assert ergebnis.aktualisiert == 0
        assert ergebnis.mehrdeutig == [str(datei)]
        assert db.get_dokument(dok_id).zielpfad == str(datei)  # unverändert gelassen

    def test_geloeschte_datei_wird_als_nicht_gefunden_gemeldet(self, db, tmp_path):
        pfad = tmp_path / "Firma" / "2024" / "brief.jpg"
        db.add_dokument(["a.jpg"], str(pfad), _extraktion(), "ollama")  # Datei existiert nie auf Platte

        ergebnis = auf_aenderungen_pruefen(db, tmp_path)

        assert ergebnis.nicht_gefunden == [str(pfad)]
        assert ergebnis.aktualisiert == 0

    def test_leerer_zielordner_meldet_alles_als_nicht_gefunden(self, db):
        db.add_dokument(["a.jpg"], "/nirgendwo/brief.jpg", _extraktion(), "ollama")
        ergebnis = auf_aenderungen_pruefen(db, "/nirgendwo/existiert/nicht")
        assert ergebnis.nicht_gefunden == ["/nirgendwo/brief.jpg"]


class TestUmbenanntBeimZusammenfuehren:
    """Bis 1.5.0 behielt die Datenbank nach dem Zusammenführen die alten Pfade,
    obwohl die Dateien verschoben und umbenannt waren."""

    def _kaputt(self, db, tmp_path, alt="Alt GmbH", neu="Neu", betreff="Vertrag"):
        gespeichert = tmp_path / alt / "2024" / f"2024-01-01_{alt}_{betreff}.jpg"
        nummer = db.add_dokument([str(gespeichert)], str(gespeichert), _extraktion(absender=alt), provider="ollama")
        datei = tmp_path / neu / "2024" / f"2024-01-01_{neu}_{betreff}.jpg"
        datei.parent.mkdir(parents=True, exist_ok=True)
        datei.write_text("x")
        return nummer, datei

    def test_wird_wiedergefunden(self, db, tmp_path):
        nummer, datei = self._kaputt(db, tmp_path)

        ergebnis = auf_aenderungen_pruefen(db, tmp_path)

        assert ergebnis.aktualisiert == 1 and ergebnis.nicht_gefunden == []
        assert db.get_dokument(nummer).zielpfad == str(datei) and db.get_dokument(nummer).absender == "Neu"

    def test_nicht_solange_der_alte_ordner_noch_da_ist(self, db, tmp_path):
        nummer, _ = self._kaputt(db, tmp_path)
        (tmp_path / "Alt GmbH").mkdir()  # dann wurde nur diese eine Datei entfernt

        assert len(auf_aenderungen_pruefen(db, tmp_path).nicht_gefunden) == 1
        assert db.get_dokument(nummer).absender == "Alt GmbH"

    def test_nie_die_datei_eines_anderen_dokuments(self, db, tmp_path):
        _, datei = self._kaputt(db, tmp_path)
        db.add_dokument([str(datei)], str(datei), _extraktion(absender="Neu"), provider="ollama")

        assert len(auf_aenderungen_pruefen(db, tmp_path).nicht_gefunden) == 1

    def test_zwei_moegliche_dateien_werden_nicht_geraten(self, db, tmp_path):
        self._kaputt(db, tmp_path)
        zweite = tmp_path / "Auch" / "2024" / "2024-01-01_Auch_Vertrag.jpg"
        zweite.parent.mkdir(parents=True)
        zweite.write_text("y")

        ergebnis = auf_aenderungen_pruefen(db, tmp_path)

        assert ergebnis.aktualisiert == 0 and len(ergebnis.mehrdeutig) == 1

    def test_zwei_dokumente_bekommen_nicht_dieselbe_datei(self, db, tmp_path):
        erste, _ = self._kaputt(db, tmp_path, alt="Alt GmbH")
        gespeichert = tmp_path / "Anders AG" / "2024" / "2024-01-01_Anders AG_Vertrag.jpg"
        db.add_dokument([str(gespeichert)], str(gespeichert), _extraktion(absender="Anders AG"), provider="ollama")

        ergebnis = auf_aenderungen_pruefen(db, tmp_path)

        assert ergebnis.aktualisiert == 1 and len(ergebnis.nicht_gefunden) == 1
