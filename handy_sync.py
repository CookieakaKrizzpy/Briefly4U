"""Fristen aufs Handy: iCloud-Kalender abgleichen und E-Mails verschicken.

Abgeglichen wird immer der ganze Stand, und nur Einträge, die diese
Installation selbst angelegt hat. Standardmäßig ist alles aus.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable

import geheimnisse
import handy_ics
import mail_versand
from config import (
    get_icloud_benutzer,
    get_mail_anbieter,
    get_mail_benutzer,
    get_mail_empfaenger,
    ist_icloud_sync_aktiv,
    ist_mail_aktiv,
    should_sende_absender,
)
from database import Database, Frist
from icloud_kalender import AnmeldeFehler, ICloudKalender, KalenderFehler

logger = logging.getLogger(__name__)

ZIEL_ICLOUD = "icloud"
PASSWORT_ICLOUD = "icloud"
ZIEL_MAIL = "mail"
PASSWORT_MAIL = "mail"
MAIL_PAUSE_NACH_FEHLER_SEKUNDEN = 5 * 60
NEU_PRUEFEN_NACH_SEKUNDEN = 6 * 60 * 60
LAEUFT = "Abgleich läuft ..."


@dataclass
class SyncErgebnis:
    neu: int = 0
    geaendert: int = 0
    entfernt: int = 0

    @property
    def etwas_geschehen(self) -> bool:
        return bool(self.neu or self.geaendert or self.entfernt)

    def text(self) -> str:
        if not self.etwas_geschehen:
            return "Kalender ist aktuell."
        return f"{self.neu} neu, {self.geaendert} geändert, {self.entfernt} entfernt."


def _datum(frist: Frist) -> date | None:
    try:
        return date.fromisoformat(frist.frist_datum)
    except ValueError:
        return None


def _pruefsumme(frist: Frist, mit_absender: bool) -> str:
    teile = [frist.frist_datum, handy_ics.titel(frist, mit_absender)]
    # Nur anhängen, wenn vorhanden: bisherige Prüfsummen bleiben gültig (nichts wird erneut gesendet).
    if frist.ist_termin and frist.uhrzeit:
        teile.append(frist.uhrzeit)
    if frist.ist_termin and mit_absender and frist.ort:
        teile.append(frist.ort)
    inhalt = "|".join(teile)
    return hashlib.sha256(inhalt.encode("utf-8")).hexdigest()


def _namensmuster(installation: str) -> re.Pattern:
    return re.compile(rf"^briefly-{re.escape(installation)}-(\d+)\.ics$")


def icloud_abgleichen(
    db: Database, kalender: ICloudKalender, mit_absender: bool, heute: date | None = None
) -> SyncErgebnis:
    """Kalender auf den Stand der offenen Fristen bringen. Abgelaufene werden nicht
    neu eingetragen, vorhandene bleiben bis "erledigt" stehen.
    """
    heute = heute or date.today()
    installation = db.installations_id()
    muster = _namensmuster(installation)
    vorhanden = {}
    for name in kalender.eintraege():
        treffer = muster.match(name)
        if treffer:
            vorhanden[int(treffer.group(1))] = name

    offene = {f.id: f for f in db.alle_fristen(nur_offene=True)}
    stand = db.sync_staende(ZIEL_ICLOUD)
    ergebnis = SyncErgebnis()

    for frist_id, frist in offene.items():
        tag = _datum(frist)
        if tag is None or (tag < heute and frist_id not in vorhanden):
            continue
        pruefsumme = _pruefsumme(frist, mit_absender)
        if frist_id in vorhanden and stand.get(frist_id) == pruefsumme:
            continue
        uid = f"briefly-{installation}-{frist_id}"
        kalender.speichern(f"{uid}.ics", handy_ics.kalender([handy_ics.ereignis(frist, uid, mit_absender)]))
        db.setze_sync_stand(ZIEL_ICLOUD, frist_id, pruefsumme)
        if frist_id in vorhanden:
            ergebnis.geaendert += 1
        else:
            ergebnis.neu += 1

    for frist_id, name in vorhanden.items():
        if frist_id not in offene:
            kalender.loeschen(name)
            db.loesche_sync_stand(ZIEL_ICLOUD, frist_id)
            ergebnis.entfernt += 1
    return ergebnis


def icloud_alle_entfernen(db: Database, kalender: ICloudKalender) -> int:
    """Entfernt alle von dieser Installation angelegten Termine (beim Abmelden)."""
    muster = _namensmuster(db.installations_id())
    namen = [n for n in kalender.eintraege() if muster.match(n)]
    for name in namen:
        kalender.loeschen(name)
    db.loesche_sync_stand(ZIEL_ICLOUD)
    return len(namen)


# --- E-Mail ------------------------------------------------------------------

def _anstehende(db: Database, heute: date) -> list[Frist]:
    return [f for f in db.alle_fristen(nur_offene=True) if (tag := _datum(f)) is not None and tag >= heute]


def mail_basis_setzen(db: Database) -> None:
    """Beim Einschalten: vorhandene Fristen gelten als bekannt, damit nicht alles auf
    einmal verschickt wird."""
    db.loesche_sync_stand(ZIEL_MAIL)
    for frist in db.alle_fristen(nur_offene=True):
        db.setze_sync_stand(ZIEL_MAIL, frist.id, _pruefsumme(frist, False))


def mail_senden(
    db: Database, konto: mail_versand.MailKonto, mit_absender: bool, alle: bool = False,
    heute: date | None = None, sende: Callable = mail_versand.sende,
) -> int:
    """Verschickt neue und geänderte Fristen in einer Mail und merkt sie sich erst
    nach Erfolg. Liefert die Anzahl.
    """
    heute = heute or date.today()
    stand = db.sync_staende(ZIEL_MAIL)
    fristen = [f for f in _anstehende(db, heute) if alle or stand.get(f.id) != _pruefsumme(f, False)]
    if not fristen:
        return 0
    sende(konto, mail_versand.fristen_nachricht(konto, fristen, db.installations_id(), mit_absender))
    for frist in fristen:
        db.setze_sync_stand(ZIEL_MAIL, frist.id, _pruefsumme(frist, False))
    return len(fristen)


def mail_konto() -> mail_versand.MailKonto | None:
    """Das eingerichtete Konto oder None, wenn Adresse oder App-Passwort fehlen."""
    benutzer = get_mail_benutzer()
    passwort = geheimnisse.lesen(PASSWORT_MAIL)
    if not benutzer or not passwort:
        return None
    return mail_versand.MailKonto(get_mail_anbieter(), benutzer, passwort, get_mail_empfaenger())


class Synchronisierer:
    """Abgleich im Hintergrund.

    Ins Netz geht es nur bei Änderungen oder alle paar Stunden. Nach einer
    abgelehnten Anmeldung wird pausiert, sonst sperrt Apple das Konto.
    """

    def __init__(self, melde: Callable[[str], None] | None = None,
                 verbinde: Callable[[str, str], ICloudKalender] = ICloudKalender,
                 sende_mail: Callable = mail_versand.sende) -> None:
        self._melde = melde or (lambda _t: None)
        self._verbinde = verbinde
        self._sende_mail = sende_mail
        self._schloss = threading.Lock()
        self._thread: threading.Thread | None = None
        self._auftrag: tuple[Database, bool] | None = None
        self._zuletzt: tuple[str, float] | None = None  # (Fingerabdruck, Zeitpunkt) des letzten Erfolgs
        self._anmeldung_gesperrt = False
        self.status = "Noch nicht synchronisiert."
        self._mail_schloss = threading.Lock()
        self._mail_gesperrt = False
        self._mail_fehler_um: float | None = None
        self.mail_status = "Noch nichts gesendet."

    def zuruecksetzen(self) -> None:
        """Nach geänderten Zugangsdaten/Einstellungen: Sperre und Merker aufheben."""
        self._anmeldung_gesperrt = False
        self._zuletzt = None
        self._mail_gesperrt = False
        self._mail_fehler_um = None

    def starten(self, db: Database, erzwingen: bool = False) -> None:
        if not (ist_icloud_sync_aktiv() or ist_mail_aktiv()):
            return
        with self._schloss:
            vorher_erzwungen = bool(self._auftrag and self._auftrag[1])
            self._auftrag = (db, erzwingen or vorher_erzwungen)
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._arbeiten, daemon=True, name="Handy-Sync")
            self._thread.start()

    def warte(self, sekunden: float = 10) -> None:
        if self._thread is not None:
            self._thread.join(sekunden)

    def _arbeiten(self) -> None:
        while True:
            with self._schloss:
                auftrag, self._auftrag = self._auftrag, None
                if auftrag is None:
                    self._thread = None
                    return
            try:
                self.einmal(*auftrag)
            except Exception:  # noqa: BLE001 (der Abgleich darf die App nie mitreißen)
                logger.exception("Unerwarteter Fehler beim Kalender-Abgleich")
                self.status = "Unerwarteter Fehler - Details stehen in der Log-Datei."
            try:
                self.mail_einmal(*auftrag)
            except Exception:  # noqa: BLE001
                logger.exception("Unerwarteter Fehler beim Mailversand")
                self.mail_status = "Unerwarteter Fehler - Details stehen in der Log-Datei."

    def mail_einmal(self, db: Database, erzwingen: bool = False, alle: bool = False) -> int | None:
        """Versendet anstehende Mails im aufrufenden Thread. None, wenn ausgeschaltet,
        gesperrt oder fehlgeschlagen, sonst die Zahl der verschickten Fristen."""
        with self._mail_schloss:  # nie zwei gleichzeitige Versände (doppelte Mails)
            ausdruecklich = erzwingen or alle
            if not ist_mail_aktiv():
                return None
            if not ausdruecklich:
                if self._mail_gesperrt:
                    return None
                if self._mail_fehler_um and time.monotonic() - self._mail_fehler_um < MAIL_PAUSE_NACH_FEHLER_SEKUNDEN:
                    return None
            try:
                konto = mail_konto()
                if konto is None:
                    self.mail_status = "E-Mail-Adresse oder App-Passwort fehlt."
                    return None
                anzahl = mail_senden(db, konto, should_sende_absender(), alle=alle, sende=self._sende_mail)
            except mail_versand.MailAnmeldeFehler as e:
                self._mail_gesperrt = True
                self.mail_status = str(e)
                self._melde(f"E-Mail: {e}")
                return None
            except (mail_versand.MailFehler, geheimnisse.GeheimnisFehler) as e:
                self._mail_fehler_um = time.monotonic()
                self.mail_status = f"Letzter Versuch fehlgeschlagen: {e}"
                logger.warning("Mailversand fehlgeschlagen: %s", e)
                self._melde(f"E-Mail nicht möglich: {e}")
                return None
            self._mail_gesperrt = False
            self._mail_fehler_um = None
            if anzahl:
                self.mail_status = f"Zuletzt gesendet {datetime.now():%d.%m.%Y %H:%M}: {anzahl} Frist(en)."
                self._melde(f"{anzahl} Frist(en) per E-Mail verschickt.")
            elif ausdruecklich:
                self.mail_status = "Keine anstehenden Fristen zu senden."
            return anzahl

    def einmal(self, db: Database, erzwingen: bool = False) -> SyncErgebnis | None:
        """Ein Abgleich im aufrufenden Thread. None, wenn nichts zu tun war oder er scheiterte."""
        if not ist_icloud_sync_aktiv() or (self._anmeldung_gesperrt and not erzwingen):
            return None
        benutzer = get_icloud_benutzer()
        try:
            passwort = geheimnisse.lesen(PASSWORT_ICLOUD)
        except geheimnisse.GeheimnisFehler as e:
            self.status = str(e)
            return None
        if not benutzer or not passwort:
            self.status = "Apple-ID oder app-spezifisches Passwort fehlt."
            return None

        mit_absender = should_sende_absender()
        fingerabdruck = hashlib.sha256(
            "".join(
                f"{f.id}:{_pruefsumme(f, mit_absender)};" for f in db.alle_fristen(nur_offene=True)
            ).encode() + f"{benutzer}|{date.today()}".encode()
        ).hexdigest()
        if not erzwingen and self._zuletzt and self._zuletzt[0] == fingerabdruck:
            if time.monotonic() - self._zuletzt[1] < NEU_PRUEFEN_NACH_SEKUNDEN:
                return None

        try:
            with self._verbinde(benutzer, passwort) as kalender:
                ergebnis = icloud_abgleichen(db, kalender, mit_absender)
        except AnmeldeFehler as e:
            self._anmeldung_gesperrt = True
            self.status = str(e)
            self._melde(f"iCloud-Sync: {e}")
            return None
        except KalenderFehler as e:
            self.status = f"Letzter Versuch fehlgeschlagen: {e}"
            logger.warning("iCloud-Abgleich fehlgeschlagen: %s", e)
            self._melde(f"iCloud-Sync nicht möglich: {e}")
            return None

        self._anmeldung_gesperrt = False
        self._zuletzt = (fingerabdruck, time.monotonic())
        self.status = f"Zuletzt synchronisiert {datetime.now():%d.%m.%Y %H:%M}: {ergebnis.text()}"
        if ergebnis.etwas_geschehen:
            self._melde(f"iCloud-Kalender abgeglichen: {ergebnis.text()}")
        return ergebnis
