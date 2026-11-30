from __future__ import annotations

from pathlib import Path

from extraction import ExtractionError, ExtractionResult
from fristen_scan import FristKandidat, frist_uebernehmen, kandidaten_suchen


def _schreibe_bild(pfad: Path) -> None:
    from PIL import Image
    pfad.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (50, 50), color="white").save(pfad)


class TestKandidatenSuchen:
    def test_findet_datei_mit_neu_erkannter_frist(self, db, tmp_path, monkeypatch):
        datei = tmp_path / "2026" / "Finanzamt" / "brief.jpg"
        _schreibe_bild(datei)

        ergebnis = ExtractionResult(
            data={"absender": "Finanzamt", "hat_frist": True, "frist_datum": "2026-06-01"}, quelle_datei=datei
        )
        monkeypatch.setattr("fristen_scan.extract_document", lambda p: ergebnis)

        kandidaten = kandidaten_suchen(db, tmp_path)
        assert len(kandidaten) == 1
        assert kandidaten[0].dateipfad == datei
        assert kandidaten[0].daten["frist_datum"] == "2026-06-01"

    def test_datei_ohne_frist_wird_nicht_zurueckgegeben(self, db, tmp_path, monkeypatch):
        datei = tmp_path / "2026" / "Finanzamt" / "brief.jpg"
        _schreibe_bild(datei)

        ergebnis = ExtractionResult(data={"absender": "Finanzamt", "hat_frist": False}, quelle_datei=datei)
        monkeypatch.setattr("fristen_scan.extract_document", lambda p: ergebnis)

        assert kandidaten_suchen(db, tmp_path) == []

    def test_datei_mit_bereits_vorhandener_frist_wird_uebersprungen(self, db, tmp_path, monkeypatch):
        datei = tmp_path / "2026" / "Finanzamt" / "brief.jpg"
        _schreibe_bild(datei)
        db.add_frist(dateipfad=str(datei), frist_datum="2026-01-01")

        aufgerufen = []
        monkeypatch.setattr(
            "fristen_scan.extract_document",
            lambda p: aufgerufen.append(p) or ExtractionResult(data={}, quelle_datei=p),
        )

        kandidaten = kandidaten_suchen(db, tmp_path)
        assert kandidaten == []
        assert aufgerufen == []  # gar nicht erst neu analysiert

    def test_kaputte_datei_bricht_scan_nicht_ab(self, db, tmp_path, monkeypatch):
        datei_kaputt = tmp_path / "2026" / "A" / "kaputt.jpg"
        _schreibe_bild(datei_kaputt)
        datei_gut = tmp_path / "2026" / "B" / "gut.jpg"
        _schreibe_bild(datei_gut)

        def fake_extract(pfad):
            if pfad == datei_kaputt:
                raise ExtractionError("kaputt")
            return ExtractionResult(data={"absender": "B", "hat_frist": True, "frist_datum": "2026-05-01"}, quelle_datei=pfad)

        monkeypatch.setattr("fristen_scan.extract_document", fake_extract)

        kandidaten = kandidaten_suchen(db, tmp_path)
        assert len(kandidaten) == 1
        assert kandidaten[0].dateipfad == datei_gut

    def test_leerer_ordner_gibt_leere_liste(self, db, tmp_path):
        assert kandidaten_suchen(db, tmp_path) == []

    def test_status_callback_wird_pro_datei_aufgerufen(self, db, tmp_path, monkeypatch):
        datei = tmp_path / "2026" / "A" / "brief.jpg"
        _schreibe_bild(datei)
        monkeypatch.setattr(
            "fristen_scan.extract_document",
            lambda p: ExtractionResult(data={"hat_frist": False}, quelle_datei=p),
        )

        aufrufe = []
        kandidaten_suchen(db, tmp_path, status_cb=lambda i, gesamt, name: aufrufe.append((i, gesamt, name)))
        assert aufrufe == [(1, 1, "brief.jpg")]

    def test_abbrechen_stoppt_vorzeitig(self, db, tmp_path, monkeypatch):
        for name in ["a.jpg", "b.jpg", "c.jpg"]:
            _schreibe_bild(tmp_path / "2026" / "A" / name)

        aufgerufen = []

        def fake_extract(pfad):
            aufgerufen.append(pfad)
            return ExtractionResult(data={"hat_frist": False}, quelle_datei=pfad)

        monkeypatch.setattr("fristen_scan.extract_document", fake_extract)

        kandidaten_suchen(db, tmp_path, abbrechen=lambda: len(aufgerufen) >= 1)
        assert len(aufgerufen) == 1  # nach der ersten Datei abgebrochen


class TestFristUebernehmen:
    def test_verknuepft_mit_bestehendem_dokument(self, db, tmp_path):
        datei = tmp_path / "brief.jpg"
        dok_id = db.add_dokument(["q.jpg"], str(datei), {"absender": "Finanzamt"}, "ollama")
        kandidat = FristKandidat(dateipfad=datei, daten={"absender": "Finanzamt", "frist_datum": "2026-06-01"})

        frist_id = frist_uebernehmen(db, kandidat, absender="Finanzamt", frist_datum="2026-06-01", frist_art="Zahlungsfrist")

        frist = db.frist(frist_id)
        assert frist.dokument_id == dok_id
        assert frist.dateipfad == str(datei)
        assert frist.frist_art == "Zahlungsfrist"

    def test_ohne_bestehendes_dokument_eigenstaendige_frist(self, db, tmp_path):
        datei = tmp_path / "manuell_hinzugefuegt.jpg"
        kandidat = FristKandidat(dateipfad=datei, daten={"absender": "X", "frist_datum": "2026-06-01"})

        frist_id = frist_uebernehmen(db, kandidat, absender="X", frist_datum="2026-06-01", frist_art=None)

        frist = db.frist(frist_id)
        assert frist.dokument_id is None
        assert frist.dateipfad == str(datei)
