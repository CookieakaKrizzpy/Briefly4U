"""Update-Hinweis und Update mit einem Klick (Logik: update_check.py)."""
from __future__ import annotations

import logging
import threading
from typing import Callable

import update_check
from update_check import UpdateFehler, UpdateInfo

logger = logging.getLogger(__name__)


class Aktualisierung:
    def __init__(
        self,
        pruefen: Callable = update_check.pruefe,
        herunterladen: Callable = update_check.installer_herunterladen,
        installieren: Callable = update_check.installer_starten,
        selbst_moeglich: Callable[[], bool] = update_check.kann_selbst_installieren,
    ) -> None:
        self._pruefen = pruefen
        self._herunterladen = herunterladen
        self._installieren = installieren
        self._selbst_moeglich = selbst_moeglich
        self.beenden: Callable[[], None] = lambda: None  # setzt das Fenster
        self._schloss = threading.Lock()
        self._info: UpdateInfo | None = None
        self._laeuft = False
        self._anteil = 0.0
        self._fehler = ""
        self.thread: threading.Thread | None = None

    def pruefen(self) -> dict:
        """Nach Updates suchen; meldet auch, wenn das nicht ging."""
        ergebnis = self._pruefen()
        if ergebnis.status == "update":
            self._info = ergebnis.info
            return {"status": "update", "version": ergebnis.info.version, "text": f"Neue Version verfügbar: {ergebnis.info.version}"}
        if ergebnis.status == "aktuell":
            self._info = None
            return {"status": "aktuell", "text": f"Du hast bereits die neueste Version ({update_check.aktuelle_version()})."}
        return {"status": "fehler",
                "text": f"{ergebnis.fehler} Ob es ein Update gibt, konnte deshalb nicht festgestellt werden."}

    def im_hintergrund_pruefen(self) -> None:
        """Stiller Check beim Start."""
        threading.Thread(target=self.pruefen, daemon=True).start()

    def stand(self) -> dict:
        info = self._info
        return {
            "version": info.version if info else "",
            "installierbar": bool(info and info.direkt_installierbar and self._selbst_moeglich()),
            "megabyte": round((info.installer_groesse or 0) / 1024 ** 2) if info else 0,
            "laeuft": self._laeuft, "anteil": self._anteil, "fehler": self._fehler,
        }

    def release_seite(self) -> str:
        """Feste Adresse, nicht aus der Server-Antwort."""
        return f"https://github.com/{update_check.GITHUB_REPO}/releases/latest"

    def installieren(self) -> None:
        """Installer laden (geprüft), still starten und die App beenden.
        Der Installer startet sie danach neu."""
        info = self._info
        if info is None or not (info.direkt_installierbar and self._selbst_moeglich()):
            raise UpdateFehler("Dieses Update lässt sich nicht automatisch installieren. Bitte über die Download-Seite.")
        with self._schloss:
            if self._laeuft:
                return
            self._laeuft, self._anteil, self._fehler = True, 0.0, ""

        def arbeit() -> None:
            try:
                pfad = self._herunterladen(info, lambda anteil: setattr(self, "_anteil", anteil))
                self._installieren(pfad)
            except UpdateFehler as e:
                self._fehler = str(e)
                self._laeuft = False
                return
            except Exception:  # noqa: BLE001
                logger.exception("Update fehlgeschlagen")
                self._fehler = "Das Update ist fehlgeschlagen - Briefly läuft unverändert weiter."
                self._laeuft = False
                return
            logger.info("Update-Installer gestartet - Briefly beendet sich")
            self.beenden()

        self.thread = threading.Thread(target=arbeit, daemon=True)
        self.thread.start()
