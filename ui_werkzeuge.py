"""Duplikate, Einlesen und Fristen-Scan im Hintergrund, immer nur eine Aufgabe.
Funde werden einzeln bestätigt.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable

import dokumente_scan
import duplikate
import fristen_scan
import kalender_sync
from app_settings import load_settings
from config import get_konfidenz_schwelle
from database import TERMIN, UHRZEIT_MUSTER, Database
from eingang import EingangFehler, pruefe_felder, vorschaubild
from extraction import FRIST_ARTEN, KATEGORIEN
from ordner_pflege import absender_ordner_auflisten
from storage import dokument_seitenpfade
from ui_daten import UiFehler, _datum_oder_none

logger = logging.getLogger(__name__)

SCAN_ARTEN = ("einlesen", "fristen", "termine")


class _Abgebrochen(Exception):
    pass


class Werkzeuge:
    def __init__(
        self, db: Database, sichern: Callable[[], None], eingang, handy=None,
        entferne: Callable = duplikate.entferne_duplikate,
    ) -> None:
        self.db = db
        self._sichern = sichern
        self.eingang = eingang  # eingang.Eingang: Erkennung bereit?
        self.handy = handy
        self._entferne = entferne
        self._schloss = threading.RLock()
        self._abbrechen = threading.Event()
        self.thread: threading.Thread | None = None
        self._art = ""
        self._text = ""
        self._anteil = 0.0
        self._fehler = ""
        self._abschluss = ""  # Zusammenfassung nach dem Lauf
        self._laeuft = False
        self._funde: dict[str, object] = {}  # je Kennung ein Kandidat oder eine Duplikat-Gruppe
        self._nummer = 0

    # --- Aufgaben -----------------------------------------------------------------

    def _zielordner(self) -> Path:
        zielordner = load_settings().zielordner
        if not zielordner or not Path(zielordner).is_dir():
            raise UiFehler("Es ist kein Zielordner eingerichtet bzw. er ist nicht erreichbar.")
        return Path(zielordner)

    def _starte(self, art: str, arbeit: Callable[[], dict[str, object]]) -> None:
        with self._schloss:
            if self._laeuft:
                raise UiFehler("Es läuft schon eine Suche. Bitte warte, bis sie fertig ist, oder brich sie ab.")
            self._abbrechen = threading.Event()
            self._art, self._text, self._anteil, self._fehler = art, "Start ...", 0.0, ""
            self._funde = {}
            self._abschluss = ""
            self._laeuft = True

        def lauf() -> None:
            try:
                funde = arbeit()
                with self._schloss:
                    self._funde = funde
                    self._text = self._abschluss
            except _Abgebrochen:
                self._text = "Abgebrochen."
            except Exception as e:  # noqa: BLE001
                logger.exception("Aufgabe '%s' fehlgeschlagen", art)
                self._fehler = f"Das hat nicht geklappt: {e}"
            finally:
                self._laeuft = False

        self.thread = threading.Thread(target=lauf, daemon=True, name=f"Werkzeug-{art}")
        self.thread.start()

    def abbrechen(self) -> None:
        self._abbrechen.set()

    def _melde(self, text: str, anteil: float) -> None:
        if self._abbrechen.is_set():
            raise _Abgebrochen
        self._text, self._anteil = text, max(0.0, min(1.0, anteil))

    def _neue_kennung(self) -> str:
        self._nummer += 1
        return f"f{self._nummer}"

    def _erkennung_bereit(self) -> None:
        if not self.eingang.bereit:
            raise UiFehler(
                "Dafür muss die Erkennung laufen: unter „Neue Dokumente“ die Verarbeitung starten und kurz warten."
            )

    # --- Dateien einlesen und Fristen-Scan --------------------------------------

    def einlesen_starten(self) -> None:
        """Dateien im Zielordner suchen, die Briefly nicht kennt, und erkennen."""
        self._erkennung_bereit()
        ordner = self._zielordner()

        def arbeit() -> dict:
            # Weitere Seiten bekannter mehrseitiger Dokumente sind keine neuen Funde.
            bekannt = {
                p for d in self.db.alle_dokumente() if len(d.quelldateien) > 1
                for p in dokument_seitenpfade(d.zielpfad, len(d.quelldateien)) or []
            }
            kandidaten = dokumente_scan.kandidaten_suchen(
                self.db, ordner,
                status_cb=lambda i, n, name: self._melde(f"({i}/{n}) {name}", (i - 1) / max(1, n)),
                abbrechen=self._abbrechen.is_set,
            )
            return {self._neue_kennung(): k for k in kandidaten if k.dateipfad not in bekannt}

        self._starte("einlesen", arbeit)

    def fristen_starten(self, absender: str = "") -> None:
        """Abgelegte Dokumente ohne Frist erneut auf Fristen prüfen."""
        self._erkennung_bereit()
        ordner = self._zielordner()
        if absender:
            if absender not in absender_ordner_auflisten(ordner):
                raise UiFehler("Diesen Absender-Ordner gibt es nicht.")
            ordner = ordner / absender

        def arbeit() -> dict:
            kandidaten = fristen_scan.kandidaten_suchen(
                self.db, ordner,
                status_cb=lambda i, n, name: self._melde(f"({i}/{n}) {name}", (i - 1) / max(1, n)),
                abbrechen=self._abbrechen.is_set,
            )
            return {self._neue_kennung(): k for k in kandidaten}

        self._starte("fristen", arbeit)

    def termine_starten(self) -> None:
        """Abgelegte Dokumente, die nach einer Einladung aussehen, erneut prüfen."""
        self._erkennung_bereit()

        def arbeit() -> dict:
            gefunden, geprueft, fehler = fristen_scan.termine_suchen(
                self.db,
                status_cb=lambda i, n, name: self._melde(f"({i}/{n}) {name}", (i - 1) / max(1, n)),
                abbrechen=self._abbrechen.is_set,
            )
            if self._abbrechen.is_set():
                raise _Abgebrochen
            if not geprueft and not fehler:
                self._abschluss = "Kein abgelegtes Dokument sieht nach einer noch nicht erfassten Einladung aus."
            else:
                self._abschluss = f"{geprueft} Dokument(e) geprüft, {len(gefunden)} Termin(e) gefunden."
                if fehler:
                    self._abschluss += f" {fehler} ließen sich nicht lesen."
            return {self._neue_kennung(): k for k in gefunden}

        self._starte("termine", arbeit)

    def _fund(self, kennung: str, art: str):
        with self._schloss:
            fund = self._funde.get(kennung) if self._art == art else None
        if fund is None:
            raise UiFehler("Dieser Fund ist nicht mehr da.")
        return fund

    def _entfernen(self, kennung: str) -> None:
        with self._schloss:
            self._funde.pop(kennung, None)

    def bild(self, kennung: str, breite: int, eintrag: str = "", seite: int = 1) -> str:
        """Eine Seite eines Fundes (bei Duplikaten: eines Eintrags der Gruppe)."""
        with self._schloss:
            fund = self._funde.get(kennung)
        if fund is None:
            raise UiFehler("Dieser Fund ist nicht mehr da.")
        pfade = self._duplikat_eintrag(fund, eintrag).pfade if eintrag else [fund.dateipfad]
        if len(pfade) > 1:  # ein Dokument aus mehreren Dateien: eine Seite je Datei
            if not 1 <= seite <= len(pfade):
                raise UiFehler("Keine Vorschau verfügbar.")
            return vorschaubild(pfade[seite - 1], 1, breite)
        return vorschaubild(pfade[0], seite, breite)

    def pfad(self, kennung: str, eintrag: str = "") -> Path:
        with self._schloss:
            fund = self._funde.get(kennung)
        if fund is None:
            raise UiFehler("Dieser Fund ist nicht mehr da.")
        pfad = self._duplikat_eintrag(fund, eintrag).pfade[0] if eintrag else fund.dateipfad
        if not pfad.is_file():
            raise UiFehler("Die Datei liegt nicht mehr am Ort.")
        return pfad

    def uebernehmen(self, kennung: str, felder: dict) -> None:
        """Einen bestätigten Fund in Briefly aufnehmen (nichts wird verschoben)."""
        with self._schloss:
            art = self._art
        if art not in SCAN_ARTEN:
            raise UiFehler("Dieser Fund ist nicht mehr da.")
        fund = self._fund(kennung, art)
        if art == "einlesen":
            try:
                sauber = pruefe_felder(felder)
            except EingangFehler as e:
                raise UiFehler(str(e)) from e
            daten = {**fund.daten, **sauber, "frist_art": sauber["frist_art"] if sauber["hat_frist"] else None}
            self._sichern()
            nummer = dokumente_scan.kandidat_uebernehmen(self.db, fund, daten)
            neue = self.db.fristen_fuer_dokument(nummer)
            self.eingang.volltext_starten()
        else:
            absender = str(felder.get("absender") or "").strip()[:200]
            datum = str(felder.get("frist_datum") or "")
            if _datum_oder_none(datum) != datum:
                raise UiFehler("Bitte ein gültiges Fristdatum wählen.")
            frist_art = str(felder.get("frist_art") or "").strip()[:80]
            uhrzeit = str(felder.get("termin_uhrzeit") or "").strip() if frist_art == TERMIN else ""
            if uhrzeit and not UHRZEIT_MUSTER.match(uhrzeit):
                raise UiFehler("Bitte eine gültige Uhrzeit angeben oder das Feld leer lassen.")
            ort = str(felder.get("termin_ort") or "").strip()[:200]
            self._sichern()
            alt = self._zu_ersetzen(fund, felder.get("ersetzen")) if art == "termine" else None
            if alt is None:
                nummer = fristen_scan.frist_uebernehmen(
                    self.db, fund, absender or None, datum, frist_art or None, uhrzeit or None, ort or None
                )
            else:
                nummer = alt.id
                termin = frist_art == TERMIN
                self.db.update_frist(nummer, {
                    "absender": absender or alt.absender, "frist_datum": datum, "frist_art": frist_art or None,
                    "uhrzeit": uhrzeit or None if termin else None, "ort": ort or None if termin else None,
                })
            neue = [f for f in [self.db.frist(nummer)] if not f.erledigt]
        self._entfernen(kennung)
        for frist in neue:
            threading.Thread(target=kalender_sync.frist_synchronisieren, args=(self.db, frist), daemon=True).start()
        self._handy_abgleichen()

    def _zu_ersetzen(self, fund, wert):
        """Der bisherige Eintrag desselben Dokuments, den der Termin ersetzen soll."""
        if str(wert or "0") == "0":
            return None
        alt = next((f for f in self.db.fristen_fuer_dokument(fund.dokument_id) if str(f.id) == str(wert)), None)
        if alt is None:
            raise UiFehler("Den Eintrag, der ersetzt werden soll, gibt es nicht mehr.")
        return alt

    def ueberspringen(self, kennung: str) -> None:
        self._entfernen(kennung)

    # --- Duplikate ---------------------------------------------------------------

    def duplikate_starten(self) -> None:
        ordner = load_settings().zielordner

        def arbeit() -> dict:
            gruppen = duplikate.analysiere(self.db, ordner, self._melde)
            return {self._neue_kennung(): g for g in gruppen}

        self._starte("duplikate", arbeit)

    @staticmethod
    def _duplikat_eintrag(gruppe, schluessel: str):
        eintrag = next((e for e in getattr(gruppe, "eintraege", []) if e.schluessel == schluessel), None)
        if eintrag is None:
            raise UiFehler("Diesen Eintrag gibt es nicht mehr.")
        return eintrag

    def duplikate_aufraeumen(self, kennung: str, behalten: str) -> dict:
        """Den gewählten Eintrag behalten, die übrigen in den Papierkorb; ihre
        Fristen gehen auf den behaltenen über."""
        gruppe = self._fund(kennung, "duplikate")
        wahl = self._duplikat_eintrag(gruppe, behalten)
        weg = [e for e in gruppe.eintraege if e.schluessel != wahl.schluessel]
        self._sichern()
        ergebnis = self._entferne(self.db, wahl, weg)
        for frist in ergebnis.entfernte_fristen:
            threading.Thread(target=kalender_sync.frist_entfernen, args=(self.db, frist), daemon=True).start()
        self._handy_abgleichen()
        if not ergebnis.fehler:
            self._entfernen(kennung)
        return {
            "entfernt": len(ergebnis.entfernt), "uebernommeneFristen": ergebnis.uebernommene_fristen,
            "fehler": [f"{e.pfade[0].name}: {text}" for e, text in ergebnis.fehler],
        }

    def kein_duplikat(self, kennung: str) -> None:
        self.db.add_duplikat_ausnahme(self._fund(kennung, "duplikate").key)
        self._entfernen(kennung)

    def ausnahmen_zuruecksetzen(self) -> None:
        self.db.loesche_duplikat_ausnahmen()

    # --- Anzeige ----------------------------------------------------------------------

    def _handy_abgleichen(self) -> None:
        if self.handy is not None:
            self.handy.starten(self.db)

    def stand(self) -> dict:
        with self._schloss:
            funde = list(self._funde.items())
            art, laeuft = self._art, self._laeuft
        zielordner = load_settings().zielordner
        wurzel = Path(zielordner) if zielordner else None

        def ort(pfad: Path) -> str:
            if wurzel is not None and pfad.is_relative_to(wurzel):
                return " / ".join(pfad.relative_to(wurzel).parts)
            return pfad.name

        if art == "duplikate":
            liste = [self._gruppe(kennung, g, ort) for kennung, g in funde]
        else:
            liste = [self._kandidat(kennung, k, ort) for kennung, k in funde]
        if art == "termine":
            for eintrag, (_kennung, k) in zip(liste, funde):
                eintrag["bisher"] = [
                    {"id": f.id, "art": f.frist_art or "Sonstige", "datum": f.frist_datum, "erledigt": f.erledigt}
                    for f in self.db.fristen_fuer_dokument(k.dokument_id)
                ]
        return {
            "art": art, "laeuft": laeuft, "text": self._text, "anteil": self._anteil, "fehler": self._fehler,
            "funde": liste, "kategorien": list(KATEGORIEN), "fristArten": list(FRIST_ARTEN),
            "absender": sorted(absender_ordner_auflisten(wurzel)) if wurzel else [],
        }

    @staticmethod
    def _kandidat(kennung: str, k, ort) -> dict:
        d = k.daten
        konfidenz = d.get("konfidenz")
        return {
            "id": kennung, "ort": ort(k.dateipfad),
            "unsicher": konfidenz is not None and konfidenz < get_konfidenz_schwelle(),
            "felder": {
                **{n: d.get(n) or "" for n in ("absender", "datum", "betreff", "kategorie", "empfaenger",
                                               "kurzzusammenfassung", "frist_datum", "frist_art",
                                               "termin_uhrzeit", "termin_ort")},
                "hat_frist": bool(d.get("hat_frist")),
            },
        }

    @staticmethod
    def _gruppe(kennung: str, g, ort) -> dict:
        eintraege = []
        for e in sorted(g.eintraege, key=lambda x: x.schluessel != g.behalten):
            dok = e.dokument
            eintraege.append({
                "schluessel": e.schluessel, "name": e.pfade[0].name, "ort": ort(e.pfade[0]), "erfasst": e.erfasst,
                "groesse": e.groesse, "seiten": e.seiten, "geaendert": e.geaendert.date().isoformat(),
                "aufloesung": list(e.aufloesung) if e.aufloesung else None, "fristen": len(e.fristen),
                "text": f"{dok.absender or '?'} – {dok.betreff or '?'} ({dok.datum or 'kein Datum'})" if dok else "",
            })
        return {
            "id": kennung, "art": g.art, "sicherheit": g.sicherheit, "begruendung": g.begruendung,
            "behalten": g.behalten, "eintraege": eintraege,
        }
