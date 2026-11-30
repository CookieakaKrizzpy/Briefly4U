"""Symbol neben der Uhr. Schließen versteckt nur das Fenster."""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

TITEL = "Briefly"
HINWEIS = "Briefly läuft im Hintergrund weiter. Über das Symbol neben der Uhr wieder öffnen oder beenden."


class Fensterhaltung:
    """Verbindet Fenster, Tray-Symbol und Verarbeitung (eingang.Betrieb)."""

    def __init__(self, betrieb, symbol: Path, icon_fabrik: Callable | None = None) -> None:
        self.betrieb = betrieb
        self.symbol = symbol
        self.fenster = None  # wird nach dem Erzeugen gesetzt
        self.endgueltig = False  # wirklich beenden statt nur verstecken
        self._icon_fabrik = icon_fabrik
        self._icon = None
        self._hinweis_gezeigt = False

    @property
    def verfuegbar(self) -> bool:
        return self._icon is not None

    # --- Tray-Symbol ------------------------------------------------------------

    def starten(self) -> bool:
        """Legt das Symbol an. False, wenn das nicht geht. Dann beendet
        Schließen die App wie gewohnt."""
        try:
            import pystray
            from PIL import Image

            menu = pystray.Menu(
                pystray.MenuItem("Öffnen", lambda *_: self.zeigen(), default=True),
                pystray.MenuItem(lambda _item: self.umschalt_text(), lambda *_: self.umschalten()),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Beenden", lambda *_: self.beenden()),
            )
            with Image.open(self.symbol) as roh:
                bild = roh.convert("RGBA")
            bild.thumbnail((64, 64))
            icon = (self._icon_fabrik or pystray.Icon)("BrieflyFenster", bild, TITEL, menu)
            icon.run_detached()
            self._icon = icon
        except Exception as e:  # noqa: BLE001
            logger.warning("Symbol neben der Uhr nicht verfügbar: %s", e)
        return self.verfuegbar

    def stoppen(self) -> None:
        icon, self._icon = self._icon, None
        if icon is not None:
            try:
                icon.stop()
            except Exception:  # noqa: BLE001
                logger.warning("Tray-Symbol ließ sich nicht entfernen", exc_info=True)

    def _verarbeitet(self) -> bool:
        return self.betrieb.stand()["art"] in ("aktiv", "vorbereitung", "fremd")

    def umschalt_text(self) -> str:
        return "Verarbeitung pausieren" if self._verarbeitet() else "Eingang hier verarbeiten"

    def umschalten(self) -> None:
        if self._verarbeitet():
            self.betrieb.pausieren()
        else:
            self.betrieb.fortsetzen()
        if self._icon is not None:
            self._icon.update_menu()

    # --- Fenster -------------------------------------------------------------

    def beim_schliessen(self) -> bool:
        """Antwort auf das Schließen des Fensters: False hält es offen (versteckt)."""
        if self.endgueltig or not self.verfuegbar:
            return True
        # Erst nach dem Ereignis verstecken, das Fenster verarbeitet es noch.
        threading.Thread(target=self._verstecken, daemon=True).start()
        return False

    def _im_fensterthread(self, tun: Callable) -> bool:
        """Führt tun(formular) im Fenster-Thread aus, ohne zu warten. Direkter Zugriff
        kann blockieren. False ohne echtes Fenster.
        """
        formular = getattr(self.fenster, "native", None)
        if formular is None:
            return False
        from System import Action

        def ausfuehren() -> None:
            try:
                tun(formular)
            except Exception:  # noqa: BLE001
                logger.warning("Fenster-Aktion fehlgeschlagen", exc_info=True)

        formular.BeginInvoke(Action(ausfuehren))
        return True

    def _verstecken(self) -> None:
        try:
            if not self._im_fensterthread(_wegstecken):
                self.fenster.hide()
            if not self._hinweis_gezeigt and self._icon is not None:
                self._hinweis_gezeigt = True
                self._icon.notify(HINWEIS, TITEL)
        except Exception:  # noqa: BLE001
            logger.warning("Fenster ließ sich nicht verstecken", exc_info=True)

    def zeigen(self) -> None:
        try:
            if not self._im_fensterthread(_hervorholen):
                self.fenster.show()
                self.fenster.restore()
        except Exception:  # noqa: BLE001 (z. B. Fenster noch nicht bzw. nicht mehr da)
            logger.warning("Fenster ließ sich nicht nach vorn holen", exc_info=True)

    def beenden(self) -> None:
        self.endgueltig = True
        try:
            if not self._im_fensterthread(lambda formular: formular.Close()):
                self.fenster.destroy()
        except Exception:  # noqa: BLE001
            logger.warning("Fenster ließ sich nicht schließen", exc_info=True)


def _wegstecken(formular) -> None:
    formular.Hide()
    _vergiss_schliessgrund(formular)


def _vergiss_schliessgrund(formular) -> None:
    """Windows Forms merkt sich den letzten Schließgrund. Ohne Zurücksetzen sieht ein
    Beenden von außen wie ein Klick aufs X aus.
    """
    try:
        import clr
        from System.Reflection import BindingFlags
        from System.Windows.Forms import CloseReason, Form

        feld = clr.GetClrType(Form).GetField("closeReason", BindingFlags.Instance | BindingFlags.NonPublic)
        feld.SetValue(formular, getattr(CloseReason, "None"))
    except Exception:  # noqa: BLE001 (dann gilt eben das bisherige Verhalten)
        logger.debug("Schließgrund nicht zurücksetzbar", exc_info=True)


def _hervorholen(formular) -> None:
    """Zeigt das Fenster und holt es vor die anderen (Maximiert bleibt maximiert)."""
    from System.Windows.Forms import FormWindowState

    formular.Show()
    if formular.WindowState == FormWindowState.Minimized:
        formular.WindowState = FormWindowState.Normal
    formular.Activate()
    formular.TopMost = True
    formular.TopMost = False


def sitzungsende_nicht_blockieren(fenster) -> None:
    """Beim Herunterfahren/Abmelden, beim Beenden über den Task-Manager und wenn
    ein Installer die App schließt, darf sich das Fenster nicht verstecken."""
    try:
        from System.Windows.Forms import CloseReason

        def pruefen(_sender, args) -> None:
            logger.info("Schließen angefragt (%s)", args.CloseReason)
            if args.CloseReason in (CloseReason.WindowsShutDown, CloseReason.TaskManagerClosing):
                args.Cancel = False  # läuft nach der Prüfung von pywebview

        fenster.native.FormClosing += pruefen
    except Exception:  # noqa: BLE001
        logger.warning("Behandlung des Sitzungsendes nicht eingerichtet", exc_info=True)


class Vollbild:
    """Vollbild ohne Titelleiste, die Taskleiste bleibt sichtbar."""

    AKTIONEN = ("vollbild", "minimieren", "verkleinern", "schliessen")

    def __init__(self, haltung: Fensterhaltung) -> None:
        self.haltung = haltung
        self.aktiv = False
        self._vorher = None  # Lage und Größe vor dem Vollbild
        self._stellt_um = False

    def einrichten(self, fenster) -> None:
        """Nach dem Laden: auf das Maximieren des Fensters achten."""
        try:
            from System import Action

            def bei_groesse(formular, _args) -> None:
                if not self._stellt_um and self._ist_maximiert(formular):
                    # Erst nach dem Ereignis umstellen, das Fenster verarbeitet es noch.
                    formular.BeginInvoke(Action(lambda: self._sicher(self._betreten, formular)))

            fenster.native.Resize += bei_groesse
        except Exception:  # noqa: BLE001
            logger.warning("Vollbild ohne Leiste nicht verfügbar", exc_info=True)

    def steuern(self, aktion: str) -> None:
        """Von der Seite aus: umschalten, minimieren, verkleinern oder wie das X schließen."""
        if aktion not in self.AKTIONEN:
            raise ValueError(aktion)
        self.haltung._im_fensterthread(lambda formular: self._sicher(self._ausfuehren, formular, aktion))

    def _ausfuehren(self, formular, aktion: str) -> None:
        if aktion == "schliessen":
            formular.Close()  # wie das X: das Symbol neben der Uhr hält die App offen
        elif aktion == "minimieren":
            from System.Windows.Forms import FormWindowState

            formular.WindowState = FormWindowState.Minimized
        elif aktion == "verkleinern" or self.aktiv:
            self._verlassen(formular)
        else:
            self._betreten(formular)

    @staticmethod
    def _ist_maximiert(formular) -> bool:
        from System.Windows.Forms import FormWindowState

        return formular.WindowState == FormWindowState.Maximized

    def _sicher(self, tun: Callable, *argumente) -> None:
        try:
            self._stellt_um = True
            tun(*argumente)
        except Exception:  # noqa: BLE001
            logger.warning("Fenster ließ sich nicht umstellen", exc_info=True)
        finally:
            self._stellt_um = False

    def _betreten(self, formular) -> None:
        from System.Windows.Forms import FormBorderStyle, FormWindowState, Screen

        bereich = Screen.FromControl(formular).WorkingArea
        if not self.aktiv:
            self._vorher = formular.RestoreBounds if self._ist_maximiert(formular) else formular.Bounds
        formular.WindowState = FormWindowState.Normal
        formular.FormBorderStyle = getattr(FormBorderStyle, "None")
        formular.Bounds = bereich
        self.aktiv = True

    def _verlassen(self, formular) -> None:
        from System.Windows.Forms import FormBorderStyle, FormWindowState

        if not self.aktiv:
            return
        formular.WindowState = FormWindowState.Normal
        formular.FormBorderStyle = FormBorderStyle.Sizable
        formular.Bounds = self._vorher
        self.aktiv = False
