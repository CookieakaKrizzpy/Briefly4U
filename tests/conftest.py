"""Fixtures, die Tests von echten Daten trennen.

Die Pfade werden beim Import gebunden, deshalb werden die Modul-Attribute
selbst ersetzt.
"""
from __future__ import annotations

import os

import pytest


@pytest.fixture
def isolierte_umgebung(tmp_path, monkeypatch):
    """.env, settings.json und Datenbank in tmp_path."""
    import app_settings
    import config
    import database

    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(config, "_env_loaded", False)
    monkeypatch.setattr(app_settings, "SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(database, "DEFAULT_DB_PATH", tmp_path / "briefly.db")

    # set_env_wert() schreibt direkt in os.environ, deshalb sichern und zurücksetzen.
    urspruengliches_environ = dict(os.environ)
    try:
        yield tmp_path
    finally:
        os.environ.clear()
        os.environ.update(urspruengliches_environ)


@pytest.fixture(autouse=True)
def _feste_pdf_aufloesung(monkeypatch):
    """Die PDF-Auflösung fürs Modell hängt sonst von der Grafikkarte des Testrechners ab."""
    import extraction

    monkeypatch.setattr(extraction, "_max_pdf_dpi", lambda: 200)


@pytest.fixture
def db(tmp_path):
    """Leere Datenbank in tmp_path."""
    from database import Database

    return Database(db_path=tmp_path / "test.db")
