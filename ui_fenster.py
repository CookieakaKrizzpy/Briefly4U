r"""Programmfenster von Briefly.

    .venv\Scripts\pythonw.exe ui_fenster.py [--daten ORDNER] [--versteckt]

Die Daten liegen neben der .exe. Aus dem Quellcode werden die der installierten
App genutzt, falls es sie gibt.
"""
from __future__ import annotations

import argparse
import functools
import logging
import os
import sys
import threading
import time
import webbrowser
from datetime import date
from pathlib import Path

import app_settings
import config
import database
from app_paths import app_base_dir, resource_base_dir
from logging_setup import setup_logging

logger = logging.getLogger(__name__)

KENNUNG = "BrieflyFenster"  # User-Agent: daran erkennt die Seite, dass sie in der App läuft
SEITE = resource_base_dir() / "ui" / "index.html"
SYMBOL = resource_base_dir() / "assets" / "icon.ico"
WEBVIEW2_SEITE = "https://developer.microsoft.com/de-de/microsoft-edge/webview2/"
ZWEITSTART_PRUEF_SEKUNDEN = 0.5
# WebView2 fragt sonst von sich aus bei Microsoft an. Deshalb sind die
# Hintergrunddienste aus und kein Servername wird aufgelöst.
WEBVIEW2_OHNE_NETZ = (
    "--disable-background-networking --disable-component-update --disable-domain-reliability "
    "--disable-sync --disable-breakpad --no-pings --no-proxy-server "
    '--host-resolver-rules="MAP * ~NOTFOUND"'
)
WEBVIEW2_SCHALTER = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"  # liest WebView2 beim Start


def datenordner_bestimmen(gewuenscht: str | None) -> Path:
    if gewuenscht:
        return Path(gewuenscht)
    lokal = os.environ.get("LOCALAPPDATA")
    if lokal and not getattr(sys, "frozen", False):
        installiert = Path(lokal) / "Programs" / "Briefly"
        if (installiert / "briefly.db").is_file():
            return installiert
    return app_base_dir()


def nutze_datenordner(ordner: Path) -> None:
    """Datenbank, Einstellungen, .env und Sicherungen aus `ordner` verwenden."""
    config.PROJECT_ROOT = ordner
    config._env_loaded = False
    app_settings.SETTINGS_PATH = ordner / "settings.json"
    database.DEFAULT_DB_PATH = ordner / "briefly.db"


def vor_dem_start_sichern() -> None:
    """Vor dem ersten Database() aufrufen, sonst landet das neue Schema in der Sicherung."""
    from backup import beim_start_sichern
    from update_check import aktuelle_version

    beim_start_sichern(app_settings.load_settings(), aktuelle_version())


def erkennung_pruefen() -> dict:
    """Kurzer Status der Erkennung für die Seitenleiste (startet nichts)."""
    if config.get_provider() != "ollama":
        return {"ok": True, "titel": "Cloud-Erkennung", "detail": "über Anthropic"}
    from ollama_bootstrap import is_ollama_running

    if is_ollama_running(config.get_ollama_host()):
        return {"ok": True, "titel": "Erkennung bereit", "detail": "läuft lokal auf diesem PC"}
    return {"ok": False, "titel": "Erkennung ruht", "detail": "startet bei Bedarf"}


class ErkennungsStatus:
    """Prüft im Hintergrund: bei ruhendem Ollama dauert das mehrere Sekunden und
    darf die Anzeige nicht aufhalten. aktuell() liefert sofort den letzten Stand."""

    GUELTIG_SEKUNDEN = 30.0

    def __init__(self, pruefen=erkennung_pruefen) -> None:
        self._pruefen = pruefen
        self._stand = {"ok": False, "titel": "Erkennung", "detail": "wird geprüft ...", "offen": True}
        self._geprueft_um = float("-inf")
        self._schloss = threading.Lock()
        self.thread: threading.Thread | None = None

    def aktuell(self) -> dict:
        with self._schloss:
            laeuft = self.thread is not None and self.thread.is_alive()
            if not laeuft and time.monotonic() - self._geprueft_um > self.GUELTIG_SEKUNDEN:
                self.thread = threading.Thread(target=self._neu_pruefen, daemon=True)
                self.thread.start()
            return self._stand

    def _neu_pruefen(self) -> None:
        try:
            stand = self._pruefen()
        except Exception:
            logger.exception("Status der Erkennung nicht prüfbar")
            stand = {"ok": False, "titel": "Erkennung unklar", "detail": "Details im Protokoll"}
        with self._schloss:
            self._stand = stand
            self._geprueft_um = time.monotonic()


def _antwort(methode):
    """Jede Aktion antwortet der Seite mit {ok, meldung, ...}."""

    @functools.wraps(methode)
    def aufruf(self, *argumente):
        from bildbearbeitung import BildFehler
        from eingang import EingangFehler, Nachfrage
        from ui_archiv import UmbenennenFragen
        from ui_daten import UiFehler
        from ui_einstellungen import EinstellungsFehler
        from update_check import UpdateFehler

        try:
            return {"ok": True, **(methode(self, *argumente) or {})}
        except Nachfrage as e:
            return {"ok": False, "nachfrage": str(e), **({"vergleich": e.vergleich} if e.vergleich else {})}
        except UmbenennenFragen as e:
            return {"ok": False, "umbenennen": {"name": e.name, "ordner": e.ordner}}
        except (UiFehler, EingangFehler, EinstellungsFehler, BildFehler, UpdateFehler) as e:
            return {"ok": False, "meldung": str(e)}
        except Exception:
            logger.exception("Fehler in der Oberfläche (%s)", methode.__name__)
            return {"ok": False, "meldung": "Das hat nicht geklappt - Details stehen im Protokoll."}

    return aufruf


class Bruecke:
    """Alles ohne Unterstrich ist aus der Seite aufrufbar (pywebview.api.*)."""

    def __init__(self, uebersicht, oeffnen=None, erkennung: ErkennungsStatus | None = None,
                 betrieb=None, oeffne_adresse=None, archiv=None, einstellungen=None, werkzeuge=None,
                 aktualisierung=None, vollbild=None) -> None:
        self._uebersicht = uebersicht
        self._oeffnen = oeffnen or os.startfile
        self._oeffne_adresse = oeffne_adresse or webbrowser.open
        self._erkennung = erkennung or ErkennungsStatus()
        self._betrieb = betrieb  # eingang.Betrieb: Verarbeitung des Eingangs
        self._archiv = archiv  # ui_archiv.Archiv
        self._einstellungen = einstellungen  # ui_einstellungen.Einstellungen
        self._sicherung_zur_wiederherstellung: str | None = None
        self._werkzeuge = werkzeuge  # ui_werkzeuge.Werkzeuge
        self._aktualisierung = aktualisierung  # ui_update.Aktualisierung
        self._vollbild = vollbild  # ui_tray.Vollbild
        self._fenster = None

    @property
    def _eingang(self):
        return self._betrieb.eingang

    @_antwort
    def uebersicht(self):
        daten = self._uebersicht.daten(self._erkennung.aktuell())
        daten["betrieb"] = self._betrieb.stand()
        verarbeitet = {e["datei"]: e for e in self._eingang.eintraege()}
        for wartend in daten["wartend"]:
            wartend["eintrag"] = verarbeitet.get(wartend["datei"])
        daten["einrichtungNoetig"] = bool(self._einstellungen and self._einstellungen.einrichtung_noetig())
        daten["update"] = self._aktualisierung.stand() if self._aktualisierung else None
        return {"daten": daten}

    # --- Fenster --------------------------------------------------------------

    @_antwort
    def fenster_stand(self):
        return {"vollbild": bool(self._vollbild and self._vollbild.aktiv)}

    @_antwort
    def fenster_steuern(self, aktion):
        if self._vollbild:
            self._vollbild.steuern(str(aktion))

    # --- Neue Dokumente -----------------------------------------------------

    @_antwort
    def eingang_stand(self):
        return {"betrieb": self._betrieb.stand(), "eintraege": self._eingang.eintraege()}

    @_antwort
    def eingang_pausieren(self):
        self._betrieb.pausieren()

    @_antwort
    def eingang_fortsetzen(self):
        self._betrieb.fortsetzen()

    @_antwort
    def eingang_hilfe(self, kennung=None):
        url = self._betrieb.hilfe_adresse() if kennung is None else self._eingang.hilfe_adresse(str(kennung))
        self._oeffne_adresse(url)

    @_antwort
    def eintrag_detail(self, kennung):
        return {"daten": self._eingang.detail(str(kennung))}

    @_antwort
    def eintrag_bild(self, kennung, seite, breite):
        return {"bild": self._eingang.bild(str(kennung), int(seite), int(breite))}

    @_antwort
    def aehnlicher_ordner(self, absender):
        return {"ordner": self._eingang.aehnlicher_ordner(str(absender or ""))}

    @_antwort
    def eintrag_ablegen(self, kennung, felder, gruppe, trotz_duplikat=False):
        return self._eingang.ablegen(str(kennung), dict(felder), [str(g) for g in gruppe], bool(trotz_duplikat))

    @_antwort
    def eintraege_ablegen(self, kennungen):
        return self._eingang.ablegen_mehrere([str(k) for k in kennungen])

    @_antwort
    def ablage_zurueck(self, dokument_ids):
        for dokument_id in dokument_ids:
            self._eingang.zuruecknehmen(int(dokument_id))

    @_antwort
    def eintrag_verwerfen(self, kennung, gruppe):
        anzahl = self._eingang.verwerfen(str(kennung), [str(g) for g in gruppe])
        return {"meldung": f"{anzahl} Datei(en) in den Papierkorb gelegt."}

    @_antwort
    def eintrag_erneut(self, kennung):
        self._eingang.erneut(str(kennung))

    @_antwort
    def eintrag_ein_brief(self, kennung):
        self._eingang.als_einen_brief(str(kennung))

    @_antwort
    def eintrag_aufteil_vorschlag(self, kennung):
        return {"daten": self._eingang.aufteil_vorschlag(str(kennung))}

    @_antwort
    def eintrag_aufteilen(self, kennung, briefe):
        return self._eingang.aufteilen(str(kennung), [[int(s) for s in brief] for brief in briefe])

    # --- Archiv ---------------------------------------------------------------

    @_antwort
    def archiv(self):
        return {"daten": self._archiv.liste()}

    @_antwort
    def archiv_suche(self, text):
        return {"treffer": self._archiv.suche(str(text or ""))}

    @_antwort
    def archiv_detail(self, dokument_id):
        return {"daten": self._archiv.detail(int(dokument_id))}

    @_antwort
    def archiv_bild(self, dokument_id, seite, breite):
        return {"bild": self._archiv.bild(int(dokument_id), int(seite), int(breite))}

    @_antwort
    def archiv_ordner_oeffnen(self, dokument_id):
        self._oeffnen(self._archiv.ordner_pfad(int(dokument_id)))

    @_antwort
    def archiv_speichern(self, dokument_id, felder, umbenennen=None):
        wahl = None if umbenennen is None else bool(umbenennen)
        return self._archiv.speichern(int(dokument_id), dict(felder), wahl)

    @_antwort
    def archiv_zurueck(self, dokument_id):
        self._archiv.zurueck_in_den_eingang(int(dokument_id))

    @_antwort
    def archiv_entfernen(self, dokument_id, mit_dateien=False):
        return self._archiv.entfernen(int(dokument_id), bool(mit_dateien))

    @_antwort
    def ordner_liste(self):
        return {"ordner": self._archiv.ordner()}

    @_antwort
    def ordner_zusammenfuehren(self, namen, neuer_name):
        return {"anzahl": self._archiv.zusammenfuehren([str(n) for n in namen], str(neuer_name or ""))}

    @_antwort
    def aenderungen_pruefen(self):
        return self._archiv.aenderungen_pruefen()

    # --- Einstellungen ---------------------------------------------------------
    # Pfade für Sicherung und Export wählt nur der Windows-Dialog.

    def _waehle(self, art, **angaben) -> str | None:
        auswahl = self._fenster.create_file_dialog(art, **angaben)
        if not auswahl:
            return None
        return auswahl if isinstance(auswahl, str) else auswahl[0]

    @_antwort
    def einstellungen(self):
        return {"daten": self._einstellungen.stand()}

    @_antwort
    def einstellung_ordner_waehlen(self, art):
        import webview

        pfad = self._waehle(webview.FileDialog.FOLDER)
        if pfad is None:
            return {"meldung": ""}
        self._einstellungen.setze_ordner(str(art), pfad)
        return {"meldung": "Ordner geändert."}

    @_antwort
    def einstellung_ordner_oeffnen(self, art):
        self._oeffnen(self._einstellungen.ordner(str(art)))

    @_antwort
    def einstellungen_speichern(self, werte, bestaetigt=False):
        self._einstellungen.speichern(dict(werte), bool(bestaetigt))

    @_antwort
    def volltext_loeschen(self):
        anzahl = self._einstellungen.volltext_loeschen()
        return {"meldung": f"Gespeicherten Text von {anzahl} Dokument(en) gelöscht."}

    @_antwort
    def hardware_analysieren(self):
        return self._einstellungen.hardware()

    @_antwort
    def einrichtung_abschliessen(self, modell):
        self._einstellungen.einrichtung_abschliessen(str(modell or ""))

    @_antwort
    def modell_frage_beantworten(self, nutzen):
        self._eingang.frage_beantworten(bool(nutzen))

    @_antwort
    def icloud_testen(self, formular):
        return {"text": self._einstellungen.icloud_testen(dict(formular))}

    @_antwort
    def icloud_speichern(self, formular):
        return {"text": self._einstellungen.icloud_speichern(dict(formular))}

    @_antwort
    def icloud_abmelden(self, formular, termine_entfernen=False):
        return {"text": self._einstellungen.icloud_abmelden(dict(formular), bool(termine_entfernen))}

    @_antwort
    def mail_testen(self, formular):
        return {"text": self._einstellungen.mail_testen(dict(formular))}

    @_antwort
    def mail_speichern(self, formular):
        return {"text": self._einstellungen.mail_speichern(dict(formular))}

    @_antwort
    def mail_alle_senden(self, formular):
        return {"text": self._einstellungen.mail_alle_senden(dict(formular))}

    @_antwort
    def mail_abmelden(self):
        return {"text": self._einstellungen.mail_abmelden()}

    @_antwort
    def konto_seite_oeffnen(self, art, anbieter=""):
        self._oeffne_adresse(self._einstellungen.konto_seite(str(art), str(anbieter)))

    @_antwort
    def sicherung_speichern(self):
        import webview

        ziel = self._waehle(
            webview.FileDialog.SAVE, save_filename=f"briefly-sicherung-{date.today().isoformat()}.db",
            file_types=("Briefly-Sicherung (*.db)",),
        )
        if ziel is None:
            return {"meldung": ""}
        self._einstellungen.sichern(ziel)
        return {"meldung": f"Sicherung gespeichert: {Path(ziel).name}"}

    @_antwort
    def sicherung_waehlen(self):
        import webview

        ordner = str(self._einstellungen.sicherungsordner())
        quelle = self._waehle(webview.FileDialog.OPEN, directory=ordner, file_types=("Briefly-Sicherung (*.db)",))
        self._sicherung_zur_wiederherstellung = None
        if quelle is None:
            return {"name": ""}
        self._einstellungen.pruefe_sicherung(quelle)
        self._sicherung_zur_wiederherstellung = quelle
        return {"name": Path(quelle).name}

    @_antwort
    def sicherung_wiederherstellen(self):
        from ui_einstellungen import EinstellungsFehler

        quelle, self._sicherung_zur_wiederherstellung = self._sicherung_zur_wiederherstellung, None
        if quelle is None:
            raise EinstellungsFehler("Bitte zuerst eine Sicherung auswählen.")
        return {"bisher": self._einstellungen.wiederherstellen(quelle)}

    @_antwort
    def sicherungsordner_oeffnen(self):
        self._oeffnen(self._einstellungen.sicherungsordner())

    @_antwort
    def logs_exportieren(self):
        import webview

        ziel = self._waehle(
            webview.FileDialog.SAVE, save_filename=f"briefly-support-{date.today().isoformat()}.zip",
            file_types=("ZIP-Datei (*.zip)",),
        )
        if ziel is None:
            return {"meldung": ""}
        self._einstellungen.logs_exportieren(ziel)
        return {"meldung": f"Gespeichert: {Path(ziel).name}"}

    # --- Updates ----------------------------------------------------------------

    @_antwort
    def update_pruefen(self):
        return self._aktualisierung.pruefen()

    @_antwort
    def update_stand(self):
        return {"update": self._aktualisierung.stand()}

    @_antwort
    def update_installieren(self):
        self._aktualisierung.installieren()

    @_antwort
    def update_seite_oeffnen(self):
        if self._aktualisierung.stand()["version"]:
            self._oeffne_adresse(self._aktualisierung.release_seite())

    # --- Fotos bearbeiten, Dateien hineinziehen --------------------------------

    def _foto(self, ziel) -> Path:
        if ziel.get("art") == "eingang":
            return self._eingang.datei_pfad(str(ziel.get("id")))
        return self._archiv.foto_pfad(int(ziel.get("id")), int(ziel.get("seite") or 1))

    @_antwort
    def bild_laden(self, ziel):
        import bildbearbeitung

        return {"bild": bildbearbeitung.vorschau(self._foto(dict(ziel)))}

    @_antwort
    def bild_speichern(self, ziel, drehung, auswahl=None):
        import bildbearbeitung

        ziel, grad = dict(ziel), int(drehung)
        wahl = dict(auswahl) if auswahl else None

        def aendern(pfad: Path) -> None:
            bildbearbeitung.bearbeite_datei(pfad, grad, wahl)

        if ziel.get("art") == "eingang":
            self._eingang.tausche_datei(str(ziel.get("id")), aendern)
        else:
            aendern(self._foto(ziel))
        return {"meldung": "Foto gespeichert. Das bisherige liegt im Papierkorb."}

    @_antwort
    def datei_ablegen(self, name, inhalt):
        import base64
        import binascii

        from ui_daten import UiFehler

        try:
            roh = base64.b64decode(str(inhalt), validate=True)
        except (binascii.Error, ValueError):
            raise UiFehler("Die Datei konnte nicht übertragen werden.") from None
        return {"datei": self._uebersicht.datei_aus_inhalt(str(name), roh)}

    # --- Werkzeuge: einlesen, Fristen-Scan, Duplikate --------------------------

    @_antwort
    def werkzeug_starten(self, art, absender=""):
        starter = {
            "einlesen": self._werkzeuge.einlesen_starten,
            "fristen": lambda: self._werkzeuge.fristen_starten(str(absender or "")),
            "duplikate": self._werkzeuge.duplikate_starten,
            "termine": self._werkzeuge.termine_starten,
        }
        starter[str(art)]()

    @_antwort
    def werkzeug_stand(self):
        return {"daten": self._werkzeuge.stand()}

    @_antwort
    def werkzeug_abbrechen(self):
        self._werkzeuge.abbrechen()

    @_antwort
    def fund_bild(self, kennung, breite, eintrag="", seite=1):
        return {"bild": self._werkzeuge.bild(str(kennung), int(breite), str(eintrag or ""), int(seite))}

    @_antwort
    def fund_oeffnen(self, kennung, eintrag=""):
        self._oeffnen(self._werkzeuge.pfad(str(kennung), str(eintrag or "")))

    @_antwort
    def fund_uebernehmen(self, kennung, felder):
        self._werkzeuge.uebernehmen(str(kennung), dict(felder))

    @_antwort
    def fund_ueberspringen(self, kennung):
        self._werkzeuge.ueberspringen(str(kennung))

    @_antwort
    def duplikate_aufraeumen(self, kennung, behalten):
        return self._werkzeuge.duplikate_aufraeumen(str(kennung), str(behalten))

    @_antwort
    def kein_duplikat(self, kennung):
        self._werkzeuge.kein_duplikat(str(kennung))

    @_antwort
    def ausnahmen_zuruecksetzen(self):
        self._werkzeuge.ausnahmen_zuruecksetzen()

    # --- Übersicht und Fristen ----------------------------------------------

    @_antwort
    def fristen(self):
        return {"daten": self._uebersicht.fristen()}

    @_antwort
    def fristen_erledigt(self, frist_ids, erledigt=True):
        self._uebersicht.setze_erledigt([int(i) for i in frist_ids], bool(erledigt))

    @_antwort
    def frist_speichern(self, frist_id, felder):
        self._uebersicht.speichere_frist(
            int(frist_id), *(str(felder.get(n) or "") for n in ("absender", "datum", "art", "uhrzeit", "ort"))
        )

    @_antwort
    def frist_oeffnen(self, frist_id):
        self._oeffnen(self._uebersicht.pfad_zur_frist(int(frist_id)))

    @_antwort
    def dokument_oeffnen(self, dokument_id):
        self._oeffnen(self._uebersicht.pfad_zum_dokument(int(dokument_id)))

    @_antwort
    def eingang_oeffnen(self, name):
        self._oeffnen(self._uebersicht.pfad_im_eingang(str(name)))

    @_antwort
    def fristen_kalender(self, frist_ids=None):
        """Gewählte (ohne Auswahl: alle offenen) Fristen als Kalenderdatei speichern."""
        import webview

        from reminders import ReminderError, fristen_als_ics
        from ui_daten import UiFehler

        auswahl = None if frist_ids is None else [int(i) for i in frist_ids]
        fristen, uebersprungen = self._uebersicht.fristen_fuer_kalender(auswahl)
        vorschlag = f"frist_{fristen[0].id}.ics" if len(fristen) == 1 else "briefly_fristen.ics"
        ziel = self._fenster.create_file_dialog(
            webview.FileDialog.SAVE, save_filename=vorschlag, file_types=("Kalender-Datei (*.ics)",),
        )
        if not ziel:
            return {"meldung": ""}
        ziel = ziel if isinstance(ziel, str) else ziel[0]
        try:
            fristen_als_ics(fristen, ziel)
        except (ReminderError, OSError) as e:
            raise UiFehler(str(e)) from e
        meldung = f"{'Termin' if len(fristen) == 1 else f'{len(fristen)} Termine'} gespeichert: {Path(ziel).name}"
        if uebersprungen:
            meldung += f" ({uebersprungen} ohne lesbares Datum ausgelassen)"
        return {"meldung": meldung}

    @_antwort
    def dateien_hinzufuegen(self):
        import webview

        auswahl = self._fenster.create_file_dialog(
            webview.FileDialog.OPEN, allow_multiple=True,
            file_types=("Briefe (*.pdf;*.png;*.jpg;*.jpeg;*.webp;*.gif;*.heic;*.heif)",),
        )
        if not auswahl:
            return {"meldung": ""}
        kopiert, uebersprungen = self._uebersicht.dateien_in_den_eingang(list(auswahl))
        meldung = f"{kopiert} Datei(en) in den Eingangsordner gelegt."
        if uebersprungen:
            meldung += " Übersprungen: " + ", ".join(uebersprungen)
        return {"meldung": meldung}


def webview2_vorhanden() -> bool:
    """Die Oberfläche braucht die WebView2-Laufzeit (bei Windows 11 dabei)."""
    try:
        from webview.platforms.winforms import _is_chromium

        return bool(_is_chromium())
    except Exception:  # noqa: BLE001 (im Zweifel starten lassen)
        logger.warning("WebView2 nicht prüfbar", exc_info=True)
        return True


def melde_fehlendes_webview2() -> None:
    import ctypes

    antwort = ctypes.windll.user32.MessageBoxW(
        None,
        "Briefly braucht die Microsoft-Edge-WebView2-Laufzeit, sie fehlt auf diesem PC.\n\n"
        "Download-Seite von Microsoft jetzt öffnen?\nDanach Briefly einfach erneut starten.",
        "Briefly", 0x04 | 0x30,  # Ja/Nein, Warnsymbol
    )
    if antwort == 6:  # Ja
        webbrowser.open(WEBVIEW2_SEITE)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Briefly")
    parser.add_argument("--daten", help="Ordner mit briefly.db und settings.json")
    parser.add_argument("--versteckt", action="store_true", help="nur mit Symbol neben der Uhr starten (Autostart)")
    args = parser.parse_args(argv)

    setup_logging(app_base_dir() / "logs")
    ordner = datenordner_bestimmen(args.daten)
    nutze_datenordner(ordner)
    logger.info("Briefly startet, Daten aus %s", ordner)

    from single_instance import SingleInstance, name_fuer_ordner

    sperrname = name_fuer_ordner(ordner.resolve())  # dieselbe Sperre wie die App dieses Datenordners
    # Von diesem Fenster selbst gibt es je Datenordner nur eines: ein weiterer Start holt es hervor.
    einzel = SingleInstance(f"{sperrname}-fenster")
    if einzel.already_running:
        logger.info("Das Fenster läuft bereits - es wird angezeigt, dieser Start beendet sich")
        einzel.signal_existing()
        einzel.close()
        return 0
    try:
        return _starte_fenster(ordner, sperrname, einzel, args.versteckt)
    finally:
        einzel.close()


def webview2_vom_netz_trennen() -> None:
    """Vor dem Erzeugen des Fensters aufrufen. Betrifft nur die Oberfläche: Update-
    Suche und Handy-Abgleich laufen in Briefly selbst."""
    vorhanden = os.environ.get(WEBVIEW2_SCHALTER, "")
    if WEBVIEW2_OHNE_NETZ not in vorhanden:
        # Zuletzt angehängt, damit sie gegenüber vorhandenen Schaltern gelten.
        os.environ[WEBVIEW2_SCHALTER] = f"{vorhanden} {WEBVIEW2_OHNE_NETZ}".strip()


def _starte_fenster(ordner: Path, sperrname: str, einzel, versteckt: bool) -> int:
    if not webview2_vorhanden():
        melde_fehlendes_webview2()
        return 1
    webview2_vom_netz_trennen()

    import webview

    import handy_sync
    from eingang import Betrieb, Eingang
    from hintergrund import Hintergrund, benachrichtige_neue_frist
    from single_instance import SingleInstance
    from ui_archiv import Archiv
    from ui_daten import Uebersicht
    from ui_einstellungen import Einstellungen
    from ui_tray import Fensterhaltung, Vollbild, sitzungsende_nicht_blockieren
    from ui_update import Aktualisierung
    from ui_werkzeuge import Werkzeuge

    vor_dem_start_sichern()
    db = database.Database()
    handy = handy_sync.Synchronisierer()
    eingang = Eingang(db, handy=handy, bei_frist=benachrichtige_neue_frist)
    betrieb = Betrieb(eingang, sperre_fabrik=lambda: SingleInstance(sperrname))
    uebersicht = Uebersicht(db, handy=handy)
    sichern = uebersicht.sichere_vor_aenderung
    archiv = Archiv(db, sichern=sichern, zuruecklegen=eingang.zuruecknehmen, handy=handy)
    einstellungen = Einstellungen(db, handy, betrieb)
    aktualisierung = Aktualisierung()
    bruecke = Bruecke(
        uebersicht, betrieb=betrieb, archiv=archiv, einstellungen=einstellungen,
        werkzeuge=Werkzeuge(db, sichern=sichern, eingang=eingang, handy=handy), aktualisierung=aktualisierung,
    )
    haltung = Fensterhaltung(betrieb, SYMBOL)
    vollbild = bruecke._vollbild = Vollbild(haltung)
    aktualisierung.beenden = haltung.beenden
    tray = haltung.starten()
    fenster = bruecke._fenster = haltung.fenster = webview.create_window(
        # Als file-URI: lädt ohne lokalen Webserver und verträgt Zeichen wie "#" im Ordnerpfad.
        "Briefly", url=SEITE.as_uri(), js_api=bruecke,
        width=1280, height=860, min_size=(900, 620), background_color="#0f0c19",
        hidden=versteckt and tray,  # ohne Symbol wäre ein verstecktes Fenster unauffindbar
    )
    fenster.events.closing += haltung.beim_schliessen
    fenster.events.loaded += lambda: sitzungsende_nicht_blockieren(fenster)
    fenster.events.loaded += lambda: vollbild.einrichten(fenster)
    betrieb.rufe_nach_vorn = haltung.zeigen  # eine weitere Instanz wurde gestartet
    beendet = threading.Event()

    def auf_zweitstart_achten() -> None:
        while not beendet.wait(ZWEITSTART_PRUEF_SEKUNDEN):
            if einzel.anfrage_pruefen():
                haltung.zeigen()

    threading.Thread(target=auf_zweitstart_achten, daemon=True).start()
    if einstellungen.einrichtung_noetig():
        betrieb.pausieren()  # erst die Ersteinrichtung; sie startet die Verarbeitung
    betrieb.starten()
    hintergrund = Hintergrund(db, handy)
    hintergrund.starten()
    aktualisierung.im_hintergrund_pruefen()
    try:
        webview.start(gui="edgechromium", user_agent=KENNUNG, icon=str(SYMBOL))
    finally:
        beendet.set()
        haltung.stoppen()
        hintergrund.beenden()
        betrieb.beenden()
    return 0


if __name__ == "__main__":
    sys.exit(main())
