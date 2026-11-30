"""Einstellungen (settings.json, .env, Passwortspeicher). Gespeicherte Passwörter
gehen nie zurück an die Seite.
"""
from __future__ import annotations

import logging
import os
import re
import threading
from pathlib import Path
from typing import Callable

import backup
import config
import geheimnisse
import handy_sync
import kalender_feed
import kalender_sync
import mail_versand
import support
from app_settings import load_settings, save_settings
from database import Database
from eingang import Nachfrage
from icloud_kalender import ICloudKalender, KalenderFehler
from update_check import aktuelle_version

logger = logging.getLogger(__name__)

KONTO_SEITEN = {"icloud": "https://account.apple.com/account/manage"}
MODELL_MUSTER = re.compile(r"^[\w.\-:/]{1,100}$")
VERBINDUNGSFEHLER = (KalenderFehler, mail_versand.MailFehler, geheimnisse.GeheimnisFehler)


# (Modell, Kurzname, Beschreibung). Feste Auswahl statt Freitext.
MODELL_OPTIONEN: list[tuple[str, str, str]] = [
    (
        "qwen2.5vl:3b", "Schnell & genügsam",
        "Für schwächere Hardware oder ganz ohne Grafikkarte (CPU) - kleinerer "
        "Download (~3 GB), dafür etwas ungenauer bei der Erkennung.",
    ),
    (
        "qwen2.5vl:7b", "Empfohlen",
        "Guter Kompromiss aus Geschwindigkeit und Genauigkeit - empfohlen ab "
        "8 GB Grafikspeicher (z. B. RTX 3060/3070). Download ca. 6 GB.",
    ),
]
# Nur Modelle, die sich mit dem aktuellen Ollama laden lassen.


class EinstellungsFehler(Exception):
    """Aktion nicht möglich."""


def _zeile(wert, laenge: int = 200) -> str:
    """Ein Wert für die .env: genau eine Zeile (sonst ließen sich weitere
    Einstellungen einschleusen)."""
    text = str(wert or "").strip()
    if any(z in text for z in "\r\n\0") or len(text) > laenge:
        raise EinstellungsFehler("Ein Feld enthält unzulässige Zeichen oder ist zu lang.")
    return text


def _ja(wert: bool) -> str:
    return "true" if wert else "false"


class Einstellungen:
    def __init__(self, db: Database, handy: handy_sync.Synchronisierer, betrieb) -> None:
        self.db = db
        self.handy = handy
        self.betrieb = betrieb  # eingang.Betrieb
        self._schloss = threading.Lock()

    # --- Anzeigen ----------------------------------------------------------------

    @staticmethod
    def _gespeichert(name: str) -> str | None:
        try:
            return geheimnisse.lesen(name)
        except geheimnisse.GeheimnisFehler:
            return None

    def stand(self) -> dict:
        settings = load_settings()
        modell = config.get_ollama_model()
        sicherung = backup.letzte_sicherung()
        return {
            "ordner": {"eingang": settings.eingangsordner or "", "ziel": settings.zielordner or ""},
            "erkennung": {
                "provider": config.get_provider(), "modell": modell,
                "modelle": [{"tag": t, "titel": titel, "text": text} for t, titel, text in MODELL_OPTIONEN],
                "apiKeyGesetzt": bool(os.environ.get("ANTHROPIC_API_KEY", "").strip()),
                "volltext": config.should_erfasse_volltext(), "textAnzahl": self.db.anzahl_dokumente_mit_text(),
                "schwelle": round(config.get_konfidenz_schwelle() * 100),
                "empfaenger": config.get_standard_empfaenger() or "",
            },
            "erinnerung": {
                "vorlauf": config.get_erinnerung_vorlauf_tage(), "kalender": config.get_kalender_anbindung(),
                "feed": kalender_feed.feed_url(),
                "abgelaufene": config.should_zeige_abgelaufene(),
            },
            "handy": {
                "absender": config.should_sende_absender(),
                "icloud": {
                    "aktiv": config.ist_icloud_sync_aktiv(), "benutzer": config.get_icloud_benutzer() or "",
                    "passwortGesetzt": bool(self._gespeichert(handy_sync.PASSWORT_ICLOUD)), "status": self.handy.status,
                },
                "mail": {
                    "aktiv": config.ist_mail_aktiv(), "anbieter": config.get_mail_anbieter(),
                    "anbieterListe": [{"id": k, "name": w[0]} for k, w in mail_versand.ANBIETER.items()],
                    "benutzer": config.get_mail_benutzer() or "", "empfaenger": config.get_mail_empfaenger(),
                    "passwortGesetzt": bool(self._gespeichert(handy_sync.PASSWORT_MAIL)), "status": self.handy.mail_status,
                },
            },
            "sicherung": f"{sicherung:%d.%m.%Y %H:%M}" if sicherung else "",
            "version": aktuelle_version(),
        }

    # --- Ordner ------------------------------------------------------------------

    def ordner(self, art: str) -> str:
        if art not in ("eingang", "ziel"):
            raise EinstellungsFehler("Unbekannter Ordner.")
        settings = load_settings()
        wert = settings.eingangsordner if art == "eingang" else settings.zielordner
        if not wert or not Path(wert).is_dir():
            raise EinstellungsFehler("Dieser Ordner ist nicht eingerichtet oder nicht erreichbar.")
        return wert

    def setze_ordner(self, art: str, pfad: str) -> None:
        if art not in ("eingang", "ziel"):
            raise EinstellungsFehler("Unbekannter Ordner.")
        neu = Path(pfad)
        if not neu.is_dir():
            raise EinstellungsFehler("Diesen Ordner gibt es nicht.")
        with self._schloss:
            settings = load_settings()
            anderer = settings.zielordner if art == "eingang" else settings.eingangsordner
            if anderer and Path(anderer).resolve() == neu.resolve():
                raise EinstellungsFehler("Eingangs- und Zielordner müssen verschieden sein.")
            if art == "eingang":
                settings.eingangsordner = str(neu)
            else:
                settings.zielordner = str(neu)
            save_settings(settings)
        # Auch nach einem Startfehler erneut versuchen (z. B. wurde gerade der fehlende Zielordner gewählt).
        if art == "eingang" or self.betrieb.stand()["art"] == "fehler":
            self._verarbeitung_neu_starten()

    def _verarbeitung_neu_starten(self) -> None:
        """Damit Watch-Folder bzw. Modell den neuen Stand nutzen."""
        if self.betrieb.stand()["art"] in ("aktiv", "vorbereitung", "fehler"):
            self.betrieb.pausieren()
            self.betrieb.fortsetzen()

    # --- Erkennung, Erinnerungen, Kalender --------------------------------------

    def speichern(self, werte: dict, bestaetigt: bool = False) -> None:
        """Alle Felder prüfen, dann erst speichern. Vor Folgen, die man nicht
        nebenbei auslösen will (Cloud, großer Download), wird nachgefragt."""
        provider = _zeile(werte.get("provider"))
        modell = _zeile(werte.get("modell"))
        kalender = _zeile(werte.get("kalender"))
        empfaenger = _zeile(werte.get("empfaenger"))
        api_key = _zeile(werte.get("apiKey"), 400)
        try:
            schwelle = int(werte.get("schwelle"))
            vorlauf = int(str(werte.get("vorlauf")).strip())
        except (TypeError, ValueError):
            raise EinstellungsFehler("Sicherheits-Schwelle und Vorlauf müssen ganze Zahlen sein.") from None
        if not 0 <= schwelle <= 100:
            raise EinstellungsFehler("Die Sicherheits-Schwelle liegt zwischen 0 und 100 %.")
        if not 0 <= vorlauf <= 365:
            raise EinstellungsFehler("Der Erinnerungsvorlauf liegt zwischen 0 und 365 Tagen.")
        if provider not in ("ollama", "anthropic"):
            raise EinstellungsFehler("Unbekannter Erkennungsdienst.")
        if not MODELL_MUSTER.match(modell):
            raise EinstellungsFehler("Bitte einen gültigen Modellnamen angeben, z. B. qwen2.5vl:7b.")
        if kalender not in config.KALENDER_ANBINDUNGEN:
            raise EinstellungsFehler("Unbekannte Kalender-Anbindung.")

        alter_provider, altes_modell = config.get_provider(), config.get_ollama_model()
        erkennung_neu = provider != alter_provider or (provider == "ollama" and modell != altes_modell)
        if not bestaetigt:
            if provider == "anthropic" and alter_provider != "anthropic":
                raise Nachfrage(
                    "Mit 'anthropic' werden deine Dokumente zur Erkennung an die Cloud-Dienste von Anthropic "
                    "übertragen. Mit 'ollama' bleibt alles auf diesem PC."
                )
            if provider == "ollama" and erkennung_neu:
                raise Nachfrage(f"Ist das Modell '{modell}' noch nicht vorhanden, wird es heruntergeladen (mehrere GB).")

        with self._schloss:
            volltext_war_aus = not config.should_erfasse_volltext()
            alte_anbindung = config.get_kalender_anbindung()
            config.set_env_wert("BRIEFLY_PROVIDER", provider)
            config.set_env_wert("BRIEFLY_OLLAMA_MODEL", modell)
            config.set_env_wert("BRIEFLY_KONFIDENZ_SCHWELLE", f"{schwelle / 100:.2f}")
            config.set_env_wert("BRIEFLY_ERINNERUNG_VORLAUF_TAGE", str(vorlauf))
            config.set_env_wert("BRIEFLY_STANDARD_EMPFAENGER", empfaenger)
            config.set_env_wert("BRIEFLY_VOLLTEXT", _ja(bool(werte.get("volltext"))))
            config.set_env_wert("BRIEFLY_KALENDER_ANBINDUNG", kalender)
            if "abgelaufene" in werte:
                config.set_env_wert("BRIEFLY_ABGELAUFENE_ANZEIGEN", _ja(bool(werte["abgelaufene"])))
            if api_key:
                config.set_env_wert("ANTHROPIC_API_KEY", api_key)

        eingang = self.betrieb.eingang
        if bool(werte.get("volltext")) and volltext_war_aus and eingang.aktiv:
            eingang.volltext_starten()
        if kalender != alte_anbindung:
            self._kalender_umstellen(kalender)
        if erkennung_neu:
            self._verarbeitung_neu_starten()

    def _kalender_umstellen(self, anbindung: str) -> None:
        if anbindung == "thunderbird":
            try:
                kalender_feed.starten(self.db)
            except Exception as e:  # noqa: BLE001
                logger.warning("Kalender-Feed konnte nicht gestartet werden: %s", e)
        else:
            kalender_feed.stoppen()
        if anbindung == "outlook":  # vorhandene offene Fristen nachtragen, nicht nur künftige
            threading.Thread(target=kalender_sync.alle_nachtragen, args=(self.db,), daemon=True).start()

    def volltext_loeschen(self) -> int:
        anzahl = self.db.anzahl_dokumente_mit_text()
        self.db.loesche_alle_dokument_texte()
        if config.should_erfasse_volltext() and self.betrieb.eingang.aktiv:
            self.betrieb.eingang.volltext_starten()
        return anzahl

    @staticmethod
    def hardware() -> dict:
        """Empfehlung zur Hardware: {"tag": Modell, "text": Begründung}."""
        from hardware_check import analysiere_system, empfehle_modell

        tag, begruendung, hinweis = empfehle_modell(analysiere_system())
        titel = next((t for kennung, t, _ in MODELL_OPTIONEN if kennung == tag), tag)
        text = "\n\n".join(t for t in (begruendung, hinweis, f"Empfehlung: {titel} ({tag})") if t)
        return {"tag": tag, "text": text}

    # --- Ersteinrichtung ---------------------------------------------------------

    @staticmethod
    def einrichtung_noetig() -> bool:
        settings = load_settings()
        return not settings.eingangsordner or not settings.zielordner

    def einrichtung_abschliessen(self, modell: str) -> None:
        """Ordner sind gewählt: Modell speichern und die Verarbeitung starten, die
        Ollama bzw. das Modell bei Bedarf herunterlädt."""
        if self.einrichtung_noetig():
            raise EinstellungsFehler("Bitte zuerst Eingangs- und Zielordner wählen.")
        modell = _zeile(modell)
        if config.get_provider() == "ollama":
            if not MODELL_MUSTER.match(modell):
                raise EinstellungsFehler("Bitte ein Modell wählen.")
            config.set_env_wert("BRIEFLY_OLLAMA_MODEL", modell)
        self.betrieb.pausieren()
        self.betrieb.eingang.frage_modell_erlaubt = True
        self.betrieb.fortsetzen()

    # --- Fristen aufs Handy: iCloud ----------------------------------------------

    def _icloud_zugang(self, formular: dict) -> tuple[str, str]:
        benutzer = _zeile(formular.get("benutzer"))
        passwort = _zeile(formular.get("passwort")) or self._gespeichert(handy_sync.PASSWORT_ICLOUD)
        if "@" not in benutzer or not passwort:
            raise EinstellungsFehler("Bitte Apple-ID (E-Mail-Adresse) und app-spezifisches Passwort eingeben.")
        return benutzer, passwort

    def icloud_testen(self, formular: dict) -> str:
        zugang = self._icloud_zugang(formular)
        try:
            with ICloudKalender(*zugang) as kalender:
                kalender.kalender_ordner()
        except VERBINDUNGSFEHLER as e:
            raise EinstellungsFehler(str(e)) from e
        return "Anmeldung erfolgreich. Mit „Speichern & abgleichen“ geht es los."

    def icloud_speichern(self, formular: dict) -> str:
        aktiv = bool(formular.get("aktiv"))
        if aktiv:
            self._icloud_zugang(formular)
        benutzer, passwort = _zeile(formular.get("benutzer")), _zeile(formular.get("passwort"))
        try:
            if passwort:
                geheimnisse.speichern(handy_sync.PASSWORT_ICLOUD, passwort)
        except geheimnisse.GeheimnisFehler as e:
            raise EinstellungsFehler(str(e)) from e
        config.set_env_wert("BRIEFLY_ICLOUD_BENUTZER", benutzer)
        config.set_env_wert("BRIEFLY_ICLOUD_SYNC", _ja(aktiv))
        config.set_env_wert("BRIEFLY_HANDY_ABSENDER", _ja(bool(formular.get("absender"))))
        self.handy.zuruecksetzen()
        if not aktiv:
            self.handy.status = "Abgleich ist ausgeschaltet. Vorhandene Termine bleiben im Kalender."
            return self.handy.status
        self.handy.status = handy_sync.LAEUFT
        self.handy.starten(self.db, erzwingen=True)
        return "Gespeichert – der Abgleich läuft."

    def icloud_abmelden(self, formular: dict, termine_entfernen: bool) -> str:
        zugang = self._icloud_zugang(formular) if termine_entfernen else None
        # Zuerst ausschalten, damit kein laufender Abgleich die Termine wieder anlegt.
        config.set_env_wert("BRIEFLY_ICLOUD_SYNC", "false")
        self.handy.warte()
        entfernt = ""
        try:
            if zugang:
                with ICloudKalender(*zugang) as kalender:
                    entfernt = f" {handy_sync.icloud_alle_entfernen(self.db, kalender)} Termin(e) entfernt."
            geheimnisse.loeschen(handy_sync.PASSWORT_ICLOUD)
        except VERBINDUNGSFEHLER as e:
            raise EinstellungsFehler(f"{e} Der Abgleich ist ausgeschaltet, das Passwort noch gespeichert.") from e
        self.db.loesche_sync_stand(handy_sync.ZIEL_ICLOUD)
        self.handy.zuruecksetzen()
        self.handy.status = "Abgemeldet." + entfernt
        return self.handy.status

    # --- Fristen aufs Handy: E-Mail ------------------------------------------------

    def _mail_konto(self, formular: dict) -> mail_versand.MailKonto:
        anbieter = _zeile(formular.get("anbieter"))
        if anbieter not in mail_versand.ANBIETER:
            raise EinstellungsFehler("Unbekannter Mail-Anbieter.")
        benutzer, empfaenger = _zeile(formular.get("benutzer")), _zeile(formular.get("empfaenger"))
        passwort = (mail_versand.passwort_bereinigen(anbieter, _zeile(formular.get("passwort")))
                    or self._gespeichert(handy_sync.PASSWORT_MAIL))
        if not mail_versand.adresse_gueltig(benutzer) or not passwort:
            raise EinstellungsFehler("Bitte eine gültige E-Mail-Adresse und das App-Passwort eingeben.")
        if empfaenger and not mail_versand.adresse_gueltig(empfaenger):
            raise EinstellungsFehler("Die Empfängeradresse ist keine gültige E-Mail-Adresse.")
        return mail_versand.MailKonto(anbieter, benutzer, passwort, empfaenger)

    def mail_testen(self, formular: dict) -> str:
        konto = self._mail_konto(formular)
        try:
            mail_versand.sende(konto, mail_versand.testnachricht(konto))
        except VERBINDUNGSFEHLER as e:
            raise EinstellungsFehler(str(e)) from e
        return f"Testmail an {konto.ziel} gesendet."

    def mail_speichern(self, formular: dict) -> str:
        aktiv = bool(formular.get("aktiv"))
        if aktiv:
            self._mail_konto(formular)
        anbieter = _zeile(formular.get("anbieter"))
        if anbieter not in mail_versand.ANBIETER:
            raise EinstellungsFehler("Unbekannter Mail-Anbieter.")
        benutzer, empfaenger = _zeile(formular.get("benutzer")), _zeile(formular.get("empfaenger"))
        neues = mail_versand.passwort_bereinigen(anbieter, _zeile(formular.get("passwort")))
        try:
            if neues:
                geheimnisse.speichern(handy_sync.PASSWORT_MAIL, neues)
        except geheimnisse.GeheimnisFehler as e:
            raise EinstellungsFehler(str(e)) from e
        if aktiv and not config.ist_mail_aktiv():
            handy_sync.mail_basis_setzen(self.db)  # nicht sofort alles Vorhandene verschicken
        config.set_env_wert("BRIEFLY_MAIL_ANBIETER", anbieter)
        config.set_env_wert("BRIEFLY_MAIL_BENUTZER", benutzer)
        config.set_env_wert("BRIEFLY_MAIL_AN", empfaenger)
        config.set_env_wert("BRIEFLY_HANDY_ABSENDER", _ja(bool(formular.get("absender"))))
        config.set_env_wert("BRIEFLY_MAIL_AKTIV", _ja(aktiv))
        self.handy.zuruecksetzen()
        if not aktiv:
            return "E-Mail-Versand ist ausgeschaltet."
        self.handy.starten(self.db)
        return "Gespeichert. Ab jetzt werden neue und geänderte Fristen verschickt."

    def mail_alle_senden(self, formular: dict) -> str:
        if not formular.get("aktiv"):
            raise EinstellungsFehler("Bitte zuerst „Neue Fristen per E-Mail schicken“ aktivieren.")
        self.mail_speichern(formular)
        self.handy.mail_einmal(self.db, alle=True)
        return self.handy.mail_status

    def mail_abmelden(self) -> str:
        config.set_env_wert("BRIEFLY_MAIL_AKTIV", "false")
        try:
            geheimnisse.loeschen(handy_sync.PASSWORT_MAIL)
        except geheimnisse.GeheimnisFehler as e:
            raise EinstellungsFehler(str(e)) from e
        self.db.loesche_sync_stand(handy_sync.ZIEL_MAIL)
        self.handy.zuruecksetzen()
        self.handy.mail_status = "Abgemeldet."
        return self.handy.mail_status

    @staticmethod
    def konto_seite(art: str, anbieter: str = "") -> str:
        """Feste Adresse der Seite für App-Passwörter."""
        if art == "icloud":
            return KONTO_SEITEN["icloud"]
        if anbieter not in mail_versand.ANBIETER:
            raise EinstellungsFehler("Unbekannter Mail-Anbieter.")
        return mail_versand.ANBIETER[anbieter][4]

    # --- Sicherung, Support, Updates -------------------------------------------

    @staticmethod
    def sicherungsordner() -> Path:
        ordner = backup.backup_ordner()
        ordner.mkdir(parents=True, exist_ok=True)
        return ordner

    @staticmethod
    def sichern(ziel: str) -> None:
        try:
            backup.sichern_nach(Path(ziel))
        except backup.SicherungsFehler as e:
            raise EinstellungsFehler(str(e)) from e

    @staticmethod
    def pruefe_sicherung(quelle: str) -> None:
        try:
            backup.pruefe_sicherung(Path(quelle))
        except backup.SicherungsFehler as e:
            raise EinstellungsFehler(str(e)) from e

    def wiederherstellen(self, quelle: str) -> str:
        """Gibt den Dateinamen der Sicherung des bisherigen Stands zurück.
        Die Verarbeitung ruht währenddessen."""
        lief = self.betrieb.stand()["art"] in ("aktiv", "vorbereitung")
        if lief:
            self.betrieb.pausieren()
        try:
            alter_stand = backup.wiederherstellen_aus(Path(quelle))
        except backup.SicherungsFehler as e:
            raise EinstellungsFehler(str(e)) from e
        finally:
            if lief:
                self.betrieb.fortsetzen()
        return alter_stand.name if alter_stand else ""

    @staticmethod
    def logs_exportieren(ziel: str) -> None:
        try:
            support.logs_exportieren(Path(ziel))
        except support.SupportFehler as e:
            raise EinstellungsFehler(str(e)) from e
