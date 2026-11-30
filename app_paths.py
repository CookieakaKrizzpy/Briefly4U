"""Basisverzeichnis der App.

In der gebauten .exe ist __file__ unzuverlässig, deshalb zählt dort der Ordner
der .exe. Daneben liegen .env, briefly.db, logs/ und ollama_bin/.
"""
from __future__ import annotations

import sys
from pathlib import Path


def app_base_dir() -> Path:
    """Verzeichnis neben der .exe selbst. Hier liegen beschreibbare/nutzer-
    eigene Daten: .env, briefly.db, settings.json, logs/, ollama_bin/."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_base_dir() -> Path:
    """Ordner der mitgelieferten Dateien (assets/, ui/). PyInstaller legt sie in
    _internal ab, nicht direkt neben die .exe.
    """
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", str(app_base_dir())))
    return Path(__file__).resolve().parent
