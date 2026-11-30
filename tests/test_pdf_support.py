"""PDFs mit dem lokalen Modell, alle Seiten."""
from __future__ import annotations

from pathlib import Path

import pytest

import extraction
import hardware_check
from extraction import ExtractionError, _pdf_erste_seite_als_png, _pdf_seiten_als_png


def _erstelle_test_pdf(tmp_path: Path, anzahl_seiten: int = 1) -> Path:
    import pymupdf

    pdf_pfad = tmp_path / "test.pdf"
    doc = pymupdf.open()
    for i in range(anzahl_seiten):
        seite = doc.new_page()
        seite.insert_text((72, 72), f"Seite {i + 1}", fontsize=14)
    doc.save(pdf_pfad)
    doc.close()
    return pdf_pfad


PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


class TestPdfErsteSeiteAlsPng:
    def test_rendert_gueltiges_png(self, tmp_path):
        pdf_pfad = _erstelle_test_pdf(tmp_path)
        png_bytes = _pdf_erste_seite_als_png(pdf_pfad)
        assert png_bytes[:8] == PNG_MAGIC

    def test_mehrseitiges_pdf_wird_nicht_abgelehnt(self, tmp_path):
        pdf_pfad = _erstelle_test_pdf(tmp_path, anzahl_seiten=3)
        png_bytes = _pdf_erste_seite_als_png(pdf_pfad)
        assert png_bytes[:8] == PNG_MAGIC

    def test_hoehere_dpi_ergibt_groesseres_bild(self, tmp_path):
        pdf_pfad = _erstelle_test_pdf(tmp_path)
        klein = _pdf_erste_seite_als_png(pdf_pfad, dpi=72)
        gross = _pdf_erste_seite_als_png(pdf_pfad, dpi=300)
        assert len(gross) > len(klein)

    def test_leeres_pdf_wirft_extraction_error(self, tmp_path, monkeypatch):
        # PyMuPDF speichert keine leeren PDFs, deshalb gemockt.
        pdf_pfad = _erstelle_test_pdf(tmp_path)

        class FakeDocument:
            page_count = 0

            def close(self):
                pass

        import pymupdf
        monkeypatch.setattr(pymupdf, "open", lambda pfad: FakeDocument())

        with pytest.raises(ExtractionError):
            _pdf_erste_seite_als_png(pdf_pfad)

    def test_ungueltige_datei_wirft_extraction_error(self, tmp_path):
        kaputt = tmp_path / "kaputt.pdf"
        kaputt.write_bytes(b"das ist kein pdf")

        with pytest.raises(ExtractionError):
            _pdf_erste_seite_als_png(kaputt)


class TestPdfSeitenAlsPng:
    """Alle Seiten werden gerendert."""

    def test_einseitiges_pdf_gibt_eine_seite(self, tmp_path):
        pdf_pfad = _erstelle_test_pdf(tmp_path, anzahl_seiten=1)
        seiten = _pdf_seiten_als_png(pdf_pfad)
        assert len(seiten) == 1
        assert seiten[0][:8] == PNG_MAGIC

    def test_mehrseitiges_pdf_gibt_alle_seiten(self, tmp_path):
        pdf_pfad = _erstelle_test_pdf(tmp_path, anzahl_seiten=15)  # wie im real gemeldeten Fall
        seiten = _pdf_seiten_als_png(pdf_pfad)
        assert len(seiten) == 15
        assert all(s[:8] == PNG_MAGIC for s in seiten)

    def test_max_seiten_begrenzt_sehr_lange_pdfs(self, tmp_path):
        pdf_pfad = _erstelle_test_pdf(tmp_path, anzahl_seiten=10)
        seiten = _pdf_seiten_als_png(pdf_pfad, max_seiten=3)
        assert len(seiten) == 3

    def test_leeres_pdf_wirft_extraction_error(self, tmp_path, monkeypatch):
        pdf_pfad = _erstelle_test_pdf(tmp_path)

        class FakeDocument:
            page_count = 0

            def close(self):
                pass

        import pymupdf
        monkeypatch.setattr(pymupdf, "open", lambda pfad: FakeDocument())

        with pytest.raises(ExtractionError):
            _pdf_seiten_als_png(pdf_pfad)


class TestExtractViaOllamaPdfRouting:
    def test_einseitiges_pdf_schickt_ein_bild(self, tmp_path, monkeypatch):
        pdf_pfad = _erstelle_test_pdf(tmp_path, anzahl_seiten=1)
        gesendet: dict = {}

        class FakeClient:
            def __init__(self, host):
                pass

            def chat(self, model, messages, format, options):
                gesendet["images"] = messages[1]["images"]
                return {"message": {"content": '{"absender": "Test", "konfidenz": 0.9}'}}

        import ollama
        monkeypatch.setattr(ollama, "Client", FakeClient)

        ergebnis = extraction._extract_via_ollama(pdf_pfad)

        assert ergebnis["absender"] == "Test"
        assert len(gesendet["images"]) == 1
        assert gesendet["images"][0][:8] == PNG_MAGIC

    def test_mehrseitiges_pdf_schickt_alle_seiten_als_bilder(self, tmp_path, monkeypatch):
        """Alle Seiten gehen ans Modell, nicht nur die erste."""
        pdf_pfad = _erstelle_test_pdf(tmp_path, anzahl_seiten=5)
        gesendet: dict = {}

        class FakeClient:
            def __init__(self, host):
                pass

            def chat(self, model, messages, format, options):
                gesendet["images"] = messages[1]["images"]
                return {"message": {"content": '{"absender": "Test", "konfidenz": 0.9}'}}

        import ollama
        monkeypatch.setattr(ollama, "Client", FakeClient)

        extraction._extract_via_ollama(pdf_pfad)

        assert len(gesendet["images"]) == 5
        assert all(b[:8] == PNG_MAGIC for b in gesendet["images"])

    def test_bild_datei_laeuft_weiterhin_ueber_die_bisherige_vorverarbeitung(self, tmp_path, monkeypatch):
        """Fotos laufen nicht über den PDF-Weg."""
        bild_pfad = tmp_path / "brief.jpg"
        from PIL import Image
        Image.new("RGB", (100, 100), color="white").save(bild_pfad)

        aufgerufen = {"pdf_rendering": False}

        def fake_pdf_render(pfad, dpi=200, max_seiten=extraction.MAX_PDF_SEITEN_FUER_ANALYSE):
            aufgerufen["pdf_rendering"] = True
            return [b""]

        monkeypatch.setattr("extraction._pdf_seiten_als_png", fake_pdf_render)
        monkeypatch.setattr("extraction.should_preprocess_photos", lambda: False)

        gesendet: dict = {}

        class FakeClient:
            def __init__(self, host):
                pass

            def chat(self, model, messages, format, options):
                gesendet["images"] = messages[1]["images"]
                return {"message": {"content": '{"absender": "Test", "konfidenz": 0.9}'}}

        import ollama
        monkeypatch.setattr(ollama, "Client", FakeClient)

        extraction._extract_via_ollama(bild_pfad)

        assert aufgerufen["pdf_rendering"] is False
        assert gesendet["images"][0] == bild_pfad.read_bytes()


class TestAufloesung:
    """Kleine Grafikkarten bekommen kleinere PDF-Seiten (sonst Minuten je Seite)."""

    def _sende(self, monkeypatch, pfad, max_dpi):
        gesendet: dict = {}

        class FakeClient:
            def __init__(self, host):
                pass

            def chat(self, model, messages, format, options):
                gesendet.update(bilder=messages[1]["images"], ctx=options["num_ctx"])
                return {"message": {"content": '{"absender": "Test", "konfidenz": 0.9}'}}

        import ollama
        monkeypatch.setattr(ollama, "Client", FakeClient)
        monkeypatch.setattr(extraction, "_max_pdf_dpi", lambda: max_dpi)
        monkeypatch.delenv("BRIEFLY_OLLAMA_NUM_CTX", raising=False)
        extraction._extract_via_ollama(pfad)
        return gesendet

    @staticmethod
    def _kante(daten: bytes) -> int:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(daten)) as bild:
            return max(bild.size)

    @pytest.mark.parametrize("seiten", [1, 3])
    def test_pdf_kleiner_und_gleiches_kontextfenster(self, tmp_path, monkeypatch, seiten):
        pfad = _erstelle_test_pdf(tmp_path, anzahl_seiten=seiten)

        klein = self._sende(monkeypatch, pfad, hardware_check.PDF_DPI_SPARSAM)
        klein_kante = self._kante(klein["bilder"][0])
        voll = self._sende(monkeypatch, pfad, hardware_check.PDF_DPI_VOLL)

        assert klein_kante < self._kante(voll["bilder"][0])
        # bis drei Seiten gleiches Kontextfenster, sonst lädt Ollama das Modell neu
        assert klein["ctx"] == 8192 and len(klein["bilder"]) == seiten
