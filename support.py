"""Support-ZIP mit Logs und Systeminfos, ohne .env, Datenbank und Dokumente.
Logs können Dateinamen und Absender enthalten.
"""
from __future__ import annotations

import platform
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from app_paths import app_base_dir
from config import get_ollama_host, get_ollama_model, get_provider
from update_check import aktuelle_version


class SupportFehler(Exception):
    """Export nicht möglich."""


def log_dateien(log_dir: Path | None = None) -> list[Path]:
    ordner = Path(log_dir) if log_dir else app_base_dir() / "logs"
    if not ordner.is_dir():
        return []
    namen = ("briefly.log", "briefly-fenster.log")  # briefly-fenster.log: Versionen 1.x
    return sorted(p for p in ordner.iterdir() if p.is_file() and p.name.startswith(namen))


def _ocr_info() -> str:
    try:
        import volltext

        sprache = volltext.ocr_sprache()
        return f"verfügbar ({sprache})" if sprache else "nicht verfügbar"
    except Exception as e:  # noqa: BLE001
        return f"Fehler: {e}"


def systeminfo() -> str:
    zeilen = [
        f"Briefly: {aktuelle_version()}",
        f"Erstellt: {datetime.now().isoformat(timespec='seconds')}",
        f"Windows: {platform.platform()}",
        f"Python: {sys.version.split()[0]} ({'gebaute .exe' if getattr(sys, 'frozen', False) else 'Quellcode'})",
        f"Prozessor: {platform.processor() or 'unbekannt'}",
        f"Provider: {get_provider()}",
        f"Ollama-Modell: {get_ollama_model()}",
        f"Ollama-Host: {get_ollama_host()}",
        f"Texterkennung (OCR): {_ocr_info()}",
    ]
    return "\n".join(zeilen) + "\n"


def logs_exportieren(ziel_zip: Path, log_dir: Path | None = None) -> Path:
    ziel_zip = Path(ziel_zip)
    try:
        ziel_zip.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(ziel_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("systeminfo.txt", systeminfo())
            for datei in log_dateien(log_dir):
                zf.write(datei, f"logs/{datei.name}")
    except OSError as e:
        raise SupportFehler(f"Die ZIP-Datei konnte nicht geschrieben werden: {e}") from e
    return ziel_zip
