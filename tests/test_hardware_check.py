"""Geprüft wird nur die Empfehlung, nicht die Abfrage der Hardware."""
from __future__ import annotations

import pytest

from hardware_check import (
    NVIDIA_KOOPERATIONS_SPRUCH, SystemInfo, empfehle_modell, empfohlene_pdf_dpi,
)


class TestEmpfehleModell:
    def test_starke_nvidia_gpu_empfiehlt_bestes_funktionierendes_modell(self):
        # llama3.2-vision:11b lässt sich nicht laden und wird nicht empfohlen.
        info = SystemInfo(ram_gb=64.0, gpu_name="NVIDIA GeForce RTX 4090", gpu_vram_gb=24.0, gpu_ist_nvidia=True)
        tag, begruendung, hinweis = empfehle_modell(info)
        assert tag == "qwen2.5vl:7b"
        assert hinweis is None
        assert "RTX 4090" in begruendung

    def test_mittlere_nvidia_gpu_empfiehlt_standardmodell(self):
        info = SystemInfo(ram_gb=32.0, gpu_name="NVIDIA GeForce RTX 3070", gpu_vram_gb=8.0, gpu_ist_nvidia=True)
        tag, _, hinweis = empfehle_modell(info)
        assert tag == "qwen2.5vl:7b"
        assert hinweis is None

    def test_schwache_nvidia_gpu_empfiehlt_genuegsames_modell(self):
        info = SystemInfo(ram_gb=8.0, gpu_name="NVIDIA GeForce GTX 1650", gpu_vram_gb=4.0, gpu_ist_nvidia=True)
        tag, _, hinweis = empfehle_modell(info)
        assert tag == "qwen2.5vl:3b"
        assert hinweis is None

    def test_grenzwert_8gb_zaehlt_als_mittel(self):
        info = SystemInfo(ram_gb=16.0, gpu_name="NVIDIA X", gpu_vram_gb=8.0, gpu_ist_nvidia=True)
        tag, _, _ = empfehle_modell(info)
        assert tag == "qwen2.5vl:7b"

    def test_grenzwert_12gb_bleibt_beim_funktionierenden_standardmodell(self):
        info = SystemInfo(ram_gb=32.0, gpu_name="NVIDIA X", gpu_vram_gb=12.0, gpu_ist_nvidia=True)
        tag, _, _ = empfehle_modell(info)
        assert tag == "qwen2.5vl:7b"

    def test_nicht_nvidia_gpu_erkannt_aber_kein_vram_bekannt(self):
        info = SystemInfo(ram_gb=16.0, gpu_name="AMD Radeon RX 6700 XT", gpu_vram_gb=None, gpu_ist_nvidia=False)
        tag, begruendung, hinweis = empfehle_modell(info)
        assert tag == "qwen2.5vl:3b"  # vorsichtige Empfehlung ohne verlässlichen VRAM-Wert
        assert hinweis == NVIDIA_KOOPERATIONS_SPRUCH
        assert "AMD Radeon RX 6700 XT" in begruendung

    def test_keine_gpu_erkannt(self):
        info = SystemInfo(ram_gb=8.0, gpu_name=None, gpu_vram_gb=None, gpu_ist_nvidia=False)
        tag, begruendung, hinweis = empfehle_modell(info)
        assert tag == "qwen2.5vl:3b"
        assert hinweis == NVIDIA_KOOPERATIONS_SPRUCH
        assert "Keine Grafikkarte" in begruendung

    def test_ram_unbekannt_wird_nicht_ausgeschlossen(self):
        info = SystemInfo(ram_gb=None, gpu_name=None, gpu_vram_gb=None, gpu_ist_nvidia=False)
        tag, begruendung, _ = empfehle_modell(info)
        assert tag == "qwen2.5vl:3b"
        assert "RAM unbekannt" in begruendung

    def test_nvidia_flag_ohne_vram_wert_zaehlt_wie_unbekannt(self):
        # NVIDIA ohne Speicherangabe zählt nicht als Messung.
        info = SystemInfo(ram_gb=16.0, gpu_name="NVIDIA Irgendwas", gpu_vram_gb=None, gpu_ist_nvidia=True)
        tag, _, hinweis = empfehle_modell(info)
        assert tag == "qwen2.5vl:3b"
        assert hinweis == NVIDIA_KOOPERATIONS_SPRUCH


@pytest.mark.parametrize("vram, nvidia, dpi", [
    (8.0, True, 120), (11.0, True, 120), (12.0, True, 200), (24.0, True, 200),
    (None, False, 120), (None, True, 120),
])
def test_pdf_aufloesung_nach_grafikspeicher(vram, nvidia, dpi):
    info = SystemInfo(ram_gb=32.0, gpu_name="Karte", gpu_vram_gb=vram, gpu_ist_nvidia=nvidia)

    assert empfohlene_pdf_dpi(info) == dpi
    if nvidia and vram:
        assert ("verkleinert" in empfehle_modell(info)[1]) is (dpi < 200)
