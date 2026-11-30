"""Eingangs- und Zielordner und weitere Einstellungen in einer JSON-Datei,
getrennt von der .env."""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass

from app_paths import app_base_dir

logger = logging.getLogger(__name__)

SETTINGS_PATH = app_base_dir() / "settings.json"


@dataclass
class AppSettings:
    eingangsordner: str | None = None
    zielordner: str | None = None
    zuletzt_genutzte_version: str | None = None  # für die "vor dem Update"-Sicherung (backup.py)


def load_settings() -> AppSettings:
    if not SETTINGS_PATH.is_file():
        return AppSettings()
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        return AppSettings(**{k: data.get(k) for k in AppSettings.__dataclass_fields__})
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Einstellungen konnten nicht geladen werden, verwende Standard: %s", e)
        return AppSettings()


def save_settings(settings: AppSettings) -> None:
    try:
        SETTINGS_PATH.write_text(json.dumps(asdict(settings), indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        logger.error("Einstellungen konnten nicht gespeichert werden: %s", e)
