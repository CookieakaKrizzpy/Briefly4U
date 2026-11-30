"""Eingangsordner überwachen.

Gemeldet wird eine Datei erst, wenn ihre Größe stabil ist. Kurz nacheinander
eintreffende Dateien werden als zusammengehörig vorgeschlagen.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from pdf_aufteilen import ist_aufgeteilter_brief

logger = logging.getLogger(__name__)

# So lange (Sekunden) muss eine Datei unverändert sein.
STABILITY_CHECK_INTERVAL = 1.0
STABILITY_CHECKS_REQUIRED = 2

# Zeitfenster für den Gruppierungsvorschlag (siehe Modul-Docstring).
GRUPPIERUNGS_FENSTER_SEKUNDEN = 60

SUPPORTED_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif", ".pdf"}


@dataclass
class NeueDatei:
    pfad: Path
    erkannt_am: float = field(default_factory=time.time)


NewFileCallback = Callable[[list[NeueDatei]], None]


def _ist_relevante_datei(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED_SUFFIXES and not path.name.startswith(".")


def _warte_bis_stabil(path: Path, timeout: float = 30.0) -> bool:
    """Wartet, bis die Dateigröße sich nicht mehr ändert (Datei fertig geschrieben)."""
    start = time.time()
    letzte_groesse = -1
    stabile_checks = 0

    while time.time() - start < timeout:
        try:
            groesse = path.stat().st_size
        except OSError:
            return False  # Datei wurde zwischenzeitlich gelöscht/verschoben

        if groesse == letzte_groesse and groesse > 0:
            stabile_checks += 1
            if stabile_checks >= STABILITY_CHECKS_REQUIRED:
                return True
        else:
            stabile_checks = 0

        letzte_groesse = groesse
        time.sleep(STABILITY_CHECK_INTERVAL)

    logger.warning("Datei wurde nicht innerhalb von %ss stabil: %s", timeout, path)
    return path.exists()


class _Handler(FileSystemEventHandler):
    def __init__(self, on_stable_file: Callable[[Path], None]):
        self._on_stable_file = on_stable_file

    def _handle(self, path_str: str) -> None:
        path = Path(path_str)
        if not _ist_relevante_datei(path):
            return

        def worker() -> None:
            if _warte_bis_stabil(path) and path.is_file():
                self._on_stable_file(path)

        threading.Thread(target=worker, daemon=True).start()

    def on_created(self, event) -> None:
        if not event.is_directory:
            self._handle(event.src_path)

    def on_moved(self, event) -> None:
        if not event.is_directory:
            self._handle(event.dest_path)


class EingangsordnerWatcher:
    """Meldet neue, fertig geschriebene Dateien."""

    def __init__(self, eingangsordner: str | Path, on_new_file: Callable[[Path], None]):
        self.eingangsordner = Path(eingangsordner)
        self._on_new_file = on_new_file
        self._observer: Observer | None = None
        self._kuerzlich_erkannt: list[NeueDatei] = []
        self._lock = threading.Lock()

    def _on_stable_file(self, path: Path) -> None:
        with self._lock:
            jetzt = time.time()
            self._kuerzlich_erkannt = [
                d for d in self._kuerzlich_erkannt
                if jetzt - d.erkannt_am < GRUPPIERUNGS_FENSTER_SEKUNDEN
            ]
            self._kuerzlich_erkannt.append(NeueDatei(pfad=path))
        logger.info("Neue Datei erkannt: %s", path)
        self._on_new_file(path)

    def gruppierungsvorschlag(self, path: Path) -> list[Path]:
        """Dateien, die etwa gleichzeitig mit `path` ankamen. Briefe aus einem geteilten
        PDF zählen nicht.
        """
        if ist_aufgeteilter_brief(path):
            return [path]
        with self._lock:
            ziel = next((d for d in self._kuerzlich_erkannt if d.pfad == path), None)
            if ziel is None:
                return [path]
            return sorted(
                (
                    d.pfad for d in self._kuerzlich_erkannt
                    if abs(d.erkannt_am - ziel.erkannt_am) <= GRUPPIERUNGS_FENSTER_SEKUNDEN
                    and not ist_aufgeteilter_brief(d.pfad)
                ),
                key=lambda p: p.name,
            )

    def start(self) -> None:
        if not self.eingangsordner.is_dir():
            raise NotADirectoryError(f"Eingangsordner existiert nicht: {self.eingangsordner}")

        self._observer = Observer()
        self._observer.schedule(_Handler(self._on_stable_file), str(self.eingangsordner), recursive=False)
        self._observer.start()
        logger.info("Watch-Folder gestartet: %s", self.eingangsordner)

        # Vorhandene Dateien wie neue melden, damit auch sie gruppiert werden können.
        for pfad in self.bestehende_dateien():
            self._on_stable_file(pfad)

    def stop(self) -> None:
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=5)
            logger.info("Watch-Folder gestoppt: %s", self.eingangsordner)

    def bestehende_dateien(self) -> list[Path]:
        """Dateien, die schon vor dem Start im Ordner lagen (für den initialen Scan)."""
        if not self.eingangsordner.is_dir():
            return []
        return sorted(p for p in self.eingangsordner.iterdir() if _ist_relevante_datei(p))
