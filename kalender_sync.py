"""Outlook bei Änderungen nachziehen. Thunderbird liest den Feed selbst.

COM-Aufrufe können blockieren, also im Hintergrund aufrufen.
"""
from __future__ import annotations

import logging

from config import get_kalender_anbindung
from database import Database, Frist

logger = logging.getLogger(__name__)


def frist_synchronisieren(db: Database, frist: Frist) -> None:
    """Legt/aktualisiert den Outlook-Termin zur Frist, falls Outlook als
    Kalender-Anbindung konfiguriert ist. Ohne Wirkung bei 'aus'/'thunderbird'."""
    if get_kalender_anbindung() != "outlook":
        return

    import outlook_kalender

    try:
        entry_id = outlook_kalender.eintrag_synchronisieren(frist)
        db.setze_outlook_item_id(frist.id, entry_id)
    except outlook_kalender.OutlookError as e:
        logger.warning("Outlook-Synchronisation für Frist #%s fehlgeschlagen: %s", frist.id, e)


def alle_nachtragen(db: Database) -> int:
    """Trägt offene Fristen ohne Outlook-Termin nach und liefert die Anzahl."""
    if get_kalender_anbindung() != "outlook":
        return 0
    offene = [f for f in db.alle_fristen(nur_offene=True) if not f.outlook_item_id]
    for frist in offene:
        frist_synchronisieren(db, frist)
    return len(offene)


def frist_entfernen(db: Database, frist: Frist) -> None:
    """Entfernt den Outlook-Termin zur Frist, falls es einen gibt."""
    if get_kalender_anbindung() != "outlook" or not frist.outlook_item_id:
        return

    import outlook_kalender

    try:
        outlook_kalender.eintrag_entfernen(frist.outlook_item_id)
        db.setze_outlook_item_id(frist.id, None)
    except outlook_kalender.OutlookError as e:
        logger.warning("Outlook-Termin zu Frist #%s konnte nicht entfernt werden: %s", frist.id, e)
