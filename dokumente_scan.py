"""Liest Dateien im Zielordner ein, die nicht (mehr) in der Datenbank stehen.

Nichts wird verschoben, und jeder Fund muss bestätigt werden.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from config import get_provider
from database import Database
from extraction import SUPPORTED_IMAGE_TYPES, SUPPORTED_PDF_TYPES, ExtractionError, extract_document

StatusCallback = Callable[[int, int, str], None]
AbbrechenCallback = Callable[[], bool]

_UNTERSTUETZTE_ENDUNGEN = set(SUPPORTED_IMAGE_TYPES) | set(SUPPORTED_PDF_TYPES)


@dataclass
class DokumentKandidat:
    dateipfad: Path
    daten: dict


def _relevante_dateien(ordner: Path) -> list[Path]:
    return sorted(p for p in ordner.rglob("*") if p.is_file() and p.suffix.lower() in _UNTERSTUETZTE_ENDUNGEN)


def kandidaten_suchen(
    db: Database,
    ordner: str | Path,
    status_cb: StatusCallback | None = None,
    abbrechen: AbbrechenCallback | None = None,
) -> list[DokumentKandidat]:
    """Analysiert alle Bilder und PDFs ohne Datenbankeintrag unterhalb von `ordner`.

    status_cb(aktuell, gesamt, dateiname) meldet den Fortschritt, abbrechen() wird
    zwischen zwei Dateien geprüft.
    """
    ordner = Path(ordner)
    dateien = _relevante_dateien(ordner)

    kandidaten: list[DokumentKandidat] = []
    for i, datei in enumerate(dateien, start=1):
        if abbrechen is not None and abbrechen():
            break
        if status_cb is not None:
            status_cb(i, len(dateien), datei.name)
        if db.finde_dokument_nach_zielpfad(str(datei)) is not None:
            continue  # schon erfasst

        try:
            result = extract_document(datei)
        except ExtractionError:
            continue  # einzelne kaputte/unlesbare Datei darf den Scan nicht abbrechen

        kandidaten.append(DokumentKandidat(dateipfad=datei, daten=result.data))

    return kandidaten


def kandidat_uebernehmen(db: Database, kandidat: DokumentKandidat, daten: dict) -> int:
    """Legt den Eintrag samt bestätigter Frist an, die Datei bleibt, wo sie ist."""
    return db.add_dokument([kandidat.dateipfad.name], str(kandidat.dateipfad), daten, provider=get_provider())
