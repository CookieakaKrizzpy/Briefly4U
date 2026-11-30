"""Modellempfehlung anhand der Hardware.

Grafikspeicher lässt sich nur bei NVIDIA verlässlich auslesen. Sonst gilt er
als unbekannt, weil WMI oft falsche Werte liefert.
"""
from __future__ import annotations

import ctypes
import logging
import subprocess
from dataclasses import dataclass

logger = logging.getLogger(__name__)


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


@dataclass
class SystemInfo:
    ram_gb: float | None
    gpu_name: str | None
    gpu_vram_gb: float | None
    gpu_ist_nvidia: bool


def erkenne_ram_gb() -> float | None:
    """Arbeitsspeicher in GB."""
    try:
        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):  # type: ignore[attr-defined]
            return None
        return stat.ullTotalPhys / (1024**3)
    except Exception as e:
        logger.debug("RAM-Erkennung fehlgeschlagen: %s", e)
        return None


def erkenne_nvidia_gpu() -> tuple[str, float] | None:
    """(Name, VRAM in GB) der ersten NVIDIA-GPU über nvidia-smi, oder None
    (kein NVIDIA-Treiber installiert bzw. keine NVIDIA-Karte vorhanden)."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.debug("nvidia-smi nicht verfügbar: %s", e)
        return None

    if result.returncode != 0 or not result.stdout.strip():
        return None

    try:
        erste_zeile = result.stdout.strip().splitlines()[0]
        name, vram_mb = (teil.strip() for teil in erste_zeile.split(",", 1))
        return name, float(vram_mb) / 1024
    except (ValueError, IndexError) as e:
        logger.debug("nvidia-smi-Ausgabe konnte nicht ausgewertet werden: %s", e)
        return None


def erkenne_generische_gpu_name() -> str | None:
    """Name der Grafikkarte, ohne Speicherangabe."""
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name"],
            capture_output=True, text=True, timeout=8, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.debug("Generische GPU-Erkennung fehlgeschlagen: %s", e)
        return None

    namen = [n.strip() for n in result.stdout.splitlines() if n.strip()]
    if not namen:
        return None
    # Bei mehreren Karten zählt die dedizierte.
    bevorzugt = [n for n in namen if "intel" not in n.lower()]
    return (bevorzugt or namen)[0]


def analysiere_system() -> SystemInfo:
    ram_gb = erkenne_ram_gb()
    nvidia = erkenne_nvidia_gpu()
    if nvidia is not None:
        name, vram_gb = nvidia
        return SystemInfo(ram_gb=ram_gb, gpu_name=name, gpu_vram_gb=vram_gb, gpu_ist_nvidia=True)

    generischer_name = erkenne_generische_gpu_name()
    return SystemInfo(ram_gb=ram_gb, gpu_name=generischer_name, gpu_vram_gb=None, gpu_ist_nvidia=False)


# Auswirkung der Modellwahl im Alltag.
AUSWIRKUNG: dict[str, str] = {
    "qwen2.5vl:3b": (
        "Analysen sind schnell und laufen zur Not auch ganz ohne Grafikkarte auf "
        "dem Prozessor - dafür werden Absender/Fristen etwas häufiger ungenau "
        "erkannt, genaues Prüfen lohnt sich hier besonders."
    ),
    "qwen2.5vl:7b": (
        "Guter Alltagskompromiss: Eine Seite dauert je nach Rechner wenige Sekunden "
        "bis etwa eine halbe Minute, die Erkennung ist in der Praxis meist zuverlässig."
    ),
}

# Höchste dpi für PDF-Seiten beim lokalen Modell.
#
# Gemessen mit qwen2.5vl:7b auf 8 GB: 200 dpi über zwei Minuten je Seite, 120 dpi
# rund 22 s bei gleichem Ergebnis, 100 dpi schlechtere Erkennung. Fotos bleiben
# unverändert, verkleinert wurden Absender falsch erkannt.
GROSSE_KARTE_AB_GB = 12
PDF_DPI_VOLL = 200
PDF_DPI_SPARSAM = 120


def empfohlene_pdf_dpi(info: SystemInfo) -> int:
    """Volle Auflösung nur bei sicher erkanntem großem Grafikspeicher."""
    if info.gpu_ist_nvidia and info.gpu_vram_gb and info.gpu_vram_gb >= GROSSE_KARTE_AB_GB:
        return PDF_DPI_VOLL
    return PDF_DPI_SPARSAM

NVIDIA_KOOPERATIONS_SPRUCH = (
    "NVIDIA-Grafikkarten sind bei sowas einfach kooperativer - sie verraten "
    "uns anstandslos ihren Grafikspeicher. Bei anderen Herstellern (oder ganz "
    "ohne dedizierte Grafikkarte) lassen sich unter Windows kaum verlässliche "
    "Werte auslesen, deshalb hier eine vorsichtige Empfehlung statt einer "
    "genauen Messung."
)


def empfehle_modell(info: SystemInfo) -> tuple[str, str, str | None]:
    """(Modell, Begründung, Hinweis oder None)."""
    ram_text = f"{info.ram_gb:.0f} GB RAM" if info.ram_gb else "RAM unbekannt"

    if info.gpu_ist_nvidia and info.gpu_vram_gb:
        vram = info.gpu_vram_gb
        # llama3.2-vision:11b lässt sich mit dem aktuellen Ollama nicht laden, deshalb
        # nur zwei Stufen.
        tag = "qwen2.5vl:7b" if vram >= 8 else "qwen2.5vl:3b"
        begruendung = (
            f"Erkannt: {info.gpu_name} mit {vram:.1f} GB Grafikspeicher, {ram_text}.\n"
            f"{AUSWIRKUNG[tag]}"
        )
        if empfohlene_pdf_dpi(info) < PDF_DPI_VOLL:
            begruendung += (
                f"\nUnter {GROSSE_KARTE_AB_GB} GB Grafikspeicher verkleinert Briefly PDF-Seiten "
                "automatisch - das ist um ein Vielfaches schneller."
            )
        return tag, begruendung, None

    # Ohne NVIDIA keine verlässliche Angabe, also das kleinste Modell.
    tag = "qwen2.5vl:3b"
    gpu_text = f"Grafikkarte erkannt: {info.gpu_name}" if info.gpu_name else "Keine Grafikkarte eindeutig erkannt"
    begruendung = (
        f"{gpu_text}, {ram_text}.\n"
        f"Grafikspeicher konnte nicht sicher bestimmt werden - daher vorsichtshalber "
        f"das genügsamste Modell empfohlen.\n{AUSWIRKUNG[tag]}"
    )
    return tag, begruendung, NVIDIA_KOOPERATIONS_SPRUCH
