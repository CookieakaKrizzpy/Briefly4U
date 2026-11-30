"""HEIC wird immer zu JPEG. Die Testdateien erzeugt pillow-heif."""
from __future__ import annotations

import io
from pathlib import Path

import pillow_heif
import pytest
from PIL import Image

from extraction import ExtractionError, SUPPORTED_IMAGE_TYPES, _read_and_preprocess_image


def _schreibe_test_heic(pfad: Path, farbe=(120, 60, 200)) -> None:
    bild = Image.new("RGB", (64, 48), color=farbe)
    pillow_heif.from_pillow(bild).save(pfad, quality=90)


class TestHeicUnterstuetzung:
    def test_heic_und_heif_sind_unterstuetzte_typen(self):
        assert ".heic" in SUPPORTED_IMAGE_TYPES
        assert ".heif" in SUPPORTED_IMAGE_TYPES

    def test_heic_wird_zu_jpeg_konvertiert(self, tmp_path, monkeypatch):
        monkeypatch.setenv("BRIEFLY_PREPROCESS", "false")  # isoliert nur die HEIC-Konvertierung
        pfad = tmp_path / "iphone_brief.heic"
        _schreibe_test_heic(pfad)

        raw, media_type = _read_and_preprocess_image(pfad)

        assert media_type == "image/jpeg"
        assert raw[:2] == b"\xff\xd8"  # JPEG-Magic-Bytes
        assert Image.open(io.BytesIO(raw)).size == (64, 48)

    def test_heic_funktioniert_auch_mit_aktivierter_vorverarbeitung(self, tmp_path, monkeypatch):
        monkeypatch.setenv("BRIEFLY_PREPROCESS", "true")
        pfad = tmp_path / "iphone_brief.heic"
        _schreibe_test_heic(pfad)

        raw, media_type = _read_and_preprocess_image(pfad)

        assert media_type == "image/jpeg"
        assert raw[:2] == b"\xff\xd8"

    def test_grossschreibung_heic_wird_erkannt(self, tmp_path, monkeypatch):
        monkeypatch.setenv("BRIEFLY_PREPROCESS", "false")
        pfad = tmp_path / "IMG_1234.HEIC"
        _schreibe_test_heic(pfad)

        raw, media_type = _read_and_preprocess_image(pfad)
        assert media_type == "image/jpeg"

    def test_kaputte_heic_datei_wirft_extraction_error_statt_zu_crashen(self, tmp_path):
        pfad = tmp_path / "kaputt.heic"
        pfad.write_bytes(b"das ist kein echtes HEIC")

        with pytest.raises(ExtractionError):
            _read_and_preprocess_image(pfad)
