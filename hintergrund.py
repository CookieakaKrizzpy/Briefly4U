"""Erinnerungen, Handy-Abgleich und Kalender-Feed. Läuft auch bei pausierter
Verarbeitung.
"""
from __future__ import annotations

import logging
import threading

import kalender_feed
from config import get_kalender_anbindung
from database import Database
from reminders import PRUEF_INTERVALL_SEKUNDEN, pruefe_und_benachrichtige

logger = logging.getLogger(__name__)


def benachrichtige_neue_frist(titel: str, text: str) -> None:
    """Windows-Benachrichtigung zu einer gerade erkannten Frist bzw. einem Termin."""
    try:
        from plyer import notification

        notification.notify(
            title=titel, message=f"{text}. Bitte in Briefly prüfen."[:250], app_name="Briefly", timeout=8
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("Frist-Benachrichtigung konnte nicht angezeigt werden: %s", e)


class Hintergrund:
    def __init__(self, db: Database, handy=None, intervall: float = PRUEF_INTERVALL_SEKUNDEN) -> None:
        self.db = db
        self.handy = handy
        self.intervall = intervall
        self._ende = threading.Event()
        self.thread: threading.Thread | None = None

    def starten(self) -> None:
        if get_kalender_anbindung() == "thunderbird":
            try:
                kalender_feed.starten(self.db)
            except Exception as e:  # noqa: BLE001
                logger.warning("Kalender-Feed konnte nicht gestartet werden: %s", e)
        self.thread = threading.Thread(target=self._schleife, daemon=True, name="Hintergrund")
        self.thread.start()

    def _schleife(self) -> None:
        while True:
            try:
                pruefe_und_benachrichtige(self.db)
                if self.handy is not None:
                    self.handy.starten(self.db)
            except Exception as e:  # noqa: BLE001
                logger.warning("Fehler bei der Fristenprüfung: %s", e)
            if self._ende.wait(self.intervall):
                return

    def beenden(self) -> None:
        self._ende.set()
        kalender_feed.stoppen()
