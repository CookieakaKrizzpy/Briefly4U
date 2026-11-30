from __future__ import annotations

from pathlib import Path

from extraction import ExtractionError, ExtractionResult
from dokumente_scan import DokumentKandidat, kandidat_uebernehmen, kandidaten_suchen


def _schreibe_bild(pfad: Path) -> None:
    from PIL import Image
    pfad.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (50, 50), color="white").save(pfad)


class TestKandidatenSuchen:
    def test_findet_unerfasste_datei(self, db, tmp_path, monkeypatch):
        datei = tmp_path / "Finanzamt" / "2026" / "brief.jpg"
        _schreibe_bild(datei)

        ergebnis = ExtractionResult(
            data={"absender": "Finanzamt", "datum": "2026-01-01", "betreff": "Bescheid"}, quelle_datei=datei
        )
        monkeypatch.setattr("dokumente_scan.extract_document", lambda p: ergebnis)

        kandidaten = kandidaten_suchen(db, tmp_path)
        assert len(kandidaten) == 1
        assert kandidaten[0].dateipfad == datei
        assert kandidaten[0].daten["absender"] == "Finanzamt"

    def test_bereits_erfasste_datei_wird_uebersprungen(self, db, tmp_path, monkeypatch):
        datei = tmp_path / "Finanzamt" / "2026" / "brief.jpg"
        _schreibe_bild(datei)
        db.add_dokument(["q.jpg"], str(datei), {"absender": "Finanzamt"}, "ollama")

        aufgerufen = []
        monkeypatch.setattr(
            "dokumente_scan.extract_document",
            lambda p: aufgerufen.append(p) or ExtractionResult(data={}, quelle_datei=p),
        )

        kandidaten = kandidaten_suchen(db, tmp_path)
        assert kandidaten == []
        assert aufgerufen == []  # gar nicht erst neu analysiert

    def test_kaputte_datei_bricht_scan_nicht_ab(self, db, tmp_path, monkeypatch):
        datei_kaputt = tmp_path / "A" / "2026" / "kaputt.jpg"
        _schreibe_bild(datei_kaputt)
        datei_gut = tmp_path / "B" / "2026" / "gut.jpg"
        _schreibe_bild(datei_gut)

        def fake_extract(pfad):
            if pfad == datei_kaputt:
                raise ExtractionError("kaputt")
            return ExtractionResult(data={"absender": "B"}, quelle_datei=pfad)

        monkeypatch.setattr("dokumente_scan.extract_document", fake_extract)

        kandidaten = kandidaten_suchen(db, tmp_path)
        assert len(kandidaten) == 1
        assert kandidaten[0].dateipfad == datei_gut

    def test_leerer_ordner_gibt_leere_liste(self, db, tmp_path):
        assert kandidaten_suchen(db, tmp_path) == []

    def test_status_callback_wird_pro_datei_aufgerufen(self, db, tmp_path, monkeypatch):
        datei = tmp_path / "A" / "2026" / "brief.jpg"
        _schreibe_bild(datei)
        monkeypatch.setattr(
            "dokumente_scan.extract_document",
            lambda p: ExtractionResult(data={"absender": "A"}, quelle_datei=p),
        )

        aufrufe = []
        kandidaten_suchen(db, tmp_path, status_cb=lambda i, gesamt, name: aufrufe.append((i, gesamt, name)))
        assert aufrufe == [(1, 1, "brief.jpg")]

    def test_abbrechen_stoppt_vorzeitig(self, db, tmp_path, monkeypatch):
        for name in ["a.jpg", "b.jpg", "c.jpg"]:
            _schreibe_bild(tmp_path / "A" / "2026" / name)

        aufgerufen = []

        def fake_extract(pfad):
            aufgerufen.append(pfad)
            return ExtractionResult(data={"absender": "A"}, quelle_datei=pfad)

        monkeypatch.setattr("dokumente_scan.extract_document", fake_extract)

        kandidaten_suchen(db, tmp_path, abbrechen=lambda: len(aufgerufen) >= 1)
        assert len(aufgerufen) == 1  # nach der ersten Datei abgebrochen


class TestKandidatUebernehmen:
    def test_legt_dokument_am_bestehenden_pfad_an_ohne_zu_verschieben(self, db, tmp_path, monkeypatch):
        datei = tmp_path / "Finanzamt" / "2026" / "brief.jpg"
        _schreibe_bild(datei)
        monkeypatch.setattr("dokumente_scan.get_provider", lambda: "ollama")

        kandidat = DokumentKandidat(
            dateipfad=datei,
            daten={"absender": "Finanzamt", "datum": "2026-01-01", "betreff": "Bescheid", "kategorie": "Finanzamt"},
        )

        dok_id = kandidat_uebernehmen(db, kandidat, kandidat.daten)

        dok = db.get_dokument(dok_id)
        assert dok.zielpfad == str(datei)
        assert dok.absender == "Finanzamt"
        assert datei.is_file()  # nicht verschoben

    def test_legt_frist_an_wenn_hat_frist_gesetzt(self, db, tmp_path, monkeypatch):
        datei = tmp_path / "Finanzamt" / "2026" / "brief.jpg"
        _schreibe_bild(datei)
        monkeypatch.setattr("dokumente_scan.get_provider", lambda: "ollama")

        kandidat = DokumentKandidat(dateipfad=datei, daten={"absender": "Finanzamt"})
        daten = {
            "absender": "Finanzamt", "hat_frist": True, "frist_datum": "2026-06-01", "frist_art": "Zahlungsfrist",
        }

        dok_id = kandidat_uebernehmen(db, kandidat, daten)

        fristen = db.alle_fristen()
        assert len(fristen) == 1
        assert fristen[0].dokument_id == dok_id
        assert fristen[0].frist_datum == "2026-06-01"
