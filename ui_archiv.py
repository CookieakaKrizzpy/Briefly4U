"""Archiv: anzeigen, suchen, korrigieren, zurücklegen, entfernen, Ordner pflegen.

Gelöschtes geht in den Papierkorb, vor der ersten Änderung wird gesichert. Die
Seite kennt nur Kennungen, Pfade kommen aus der Datenbank.
"""
from __future__ import annotations

import logging
import threading
from datetime import date
from pathlib import Path
from typing import Callable

import kalender_sync
from app_settings import load_settings
from bildbearbeitung import ist_bearbeitbar
from config import should_erfasse_volltext, should_zeige_abgelaufene
from database import Database, Dokument
from eingang import PDF_SCHLOSS, vorschaubild
from extraction import KATEGORIEN
from ordner_pflege import absender_ordner_auflisten, auf_aenderungen_pruefen, zusammenfuehren
from pdf_aufteilen import seitenzahl
from storage import (
    SEITEN_SUFFIX_RE, StorageError, build_target_path, dateigruppe_ablegen, dokument_seitenpfade, in_papierkorb,
    leere_ordner_aufraeumen, sanitize_filename_component,
)
from ui_daten import UiFehler
from watcher import SUPPORTED_SUFFIXES

logger = logging.getLogger(__name__)

FELDER = {"absender": 200, "empfaenger": 200, "datum": 10, "betreff": 300, "kategorie": 80, "kurzzusammenfassung": 4000}
NAMENSFELDER = ("absender", "datum", "betreff")  # stecken in Ordner- und Dateinamen


class UmbenennenFragen(Exception):
    """Die Datei passt nach der Korrektur nicht mehr zu ihrem Namen, deshalb erst fragen."""

    def __init__(self, name: str, ordner: str) -> None:
        super().__init__(name)
        self.name, self.ordner = name, ordner


class Archiv:
    def __init__(
        self,
        db: Database,
        sichern: Callable[[], None],
        zuruecklegen: Callable[[int], None],
        handy=None,
        papierkorb: Callable = in_papierkorb,
    ) -> None:
        self.db = db
        self._sichern = sichern  # einmal vor der ersten Änderung
        self._zuruecklegen = zuruecklegen  # eingang.Eingang.zuruecknehmen
        self.handy = handy
        self._papierkorb = papierkorb
        self._schloss = threading.Lock()  # nur eine Änderung zur Zeit

    # --- Anzeigen ----------------------------------------------------------------

    def _dokument(self, dokument_id: int) -> Dokument:
        dok = self.db.get_dokument(dokument_id)
        if dok is None:
            raise UiFehler("Dieses Dokument gibt es nicht mehr.")
        return dok

    @staticmethod
    def _kurz(dok: Dokument, fristen: int) -> dict:
        pfad = Path(dok.zielpfad)
        return {
            "id": dok.id, "absender": dok.absender or "", "betreff": dok.betreff or "",
            "kategorie": dok.kategorie or "", "datum": dok.datum or "", "abgelegt": (dok.erstellt_am or "")[:10],
            "zusammenfassung": dok.kurzzusammenfassung or "", "dateiname": pfad.name,
            "ordner": pfad.parent.parent.name, "jahr": pfad.parent.name,
            "datei": pfad.is_file(), "fristen": fristen, "dateien": len(dok.quelldateien),
        }

    def liste(self) -> dict:
        fristen: dict[int, int] = {}
        # Ohne die Einstellung zählen abgelaufene nicht als offen.
        ab = "" if should_zeige_abgelaufene() else date.today().isoformat()
        for frist in self.db.alle_fristen(nur_offene=True):
            if frist.dokument_id and frist.frist_datum >= ab:
                fristen[frist.dokument_id] = fristen.get(frist.dokument_id, 0) + 1
        return {
            "dokumente": [self._kurz(d, fristen.get(d.id, 0)) for d in self.db.alle_dokumente()],
            "volltext": should_erfasse_volltext(),
        }

    def suche(self, text: str) -> dict[str, str]:
        """Treffer im erkannten Dokumenttext: {Kennung: Textausschnitt}."""
        if not should_erfasse_volltext() or not text.strip():
            return {}
        return {str(dokument_id): ausschnitt for dokument_id, ausschnitt in self.db.suche_volltext(text.strip()[:200])}

    def _seiten(self, dok: Dokument) -> list[tuple[Path, int]]:
        """(Datei, Seite in der Datei) für alle Seiten eines Dokuments."""
        pfade = dokument_seitenpfade(dok.zielpfad, len(dok.quelldateien)) or [Path(dok.zielpfad)]
        seiten: list[tuple[Path, int]] = []
        for pfad in pfade:
            if not pfad.is_file() or pfad.suffix.lower() not in SUPPORTED_SUFFIXES:
                continue
            anzahl = 1
            if pfad.suffix.lower() == ".pdf":
                with PDF_SCHLOSS:
                    anzahl = max(1, seitenzahl(pfad))
            seiten += [(pfad, nr) for nr in range(1, anzahl + 1)]
        return seiten

    def detail(self, dokument_id: int) -> dict:
        dok = self._dokument(dokument_id)
        fristen = self.db.fristen_fuer_dokument(dok.id)
        zielordner = load_settings().zielordner
        seiten = self._seiten(dok)
        return {
            **self._kurz(dok, sum(not f.erledigt for f in fristen)),
            "felder": {name: getattr(dok, name) or "" for name in FELDER},
            "seiten": len(seiten),
            "bilder": [i for i, (pfad, _) in enumerate(seiten, start=1) if ist_bearbeitbar(pfad)],
            "alleFristen": [
                {"art": f.frist_art or "Sonstige", "datum": f.frist_datum, "uhrzeit": f.uhrzeit or "", "erledigt": f.erledigt}
                for f in fristen
            ],
            "kategorien": list(KATEGORIEN),
            "absenderListe": sorted(absender_ordner_auflisten(zielordner)) if zielordner else [],
        }

    def _seite(self, dokument_id: int, seite: int) -> tuple[Path, int]:
        seiten = self._seiten(self._dokument(dokument_id))
        if not 1 <= seite <= len(seiten):
            raise UiFehler("Keine Vorschau verfügbar.")
        return seiten[seite - 1]

    def bild(self, dokument_id: int, seite: int, breite: int) -> str:
        return vorschaubild(*self._seite(dokument_id, seite), breite)

    def foto_pfad(self, dokument_id: int, seite: int) -> Path:
        """Die Datei einer Seite, die sich zuschneiden lässt."""
        pfad, _ = self._seite(dokument_id, seite)
        if not ist_bearbeitbar(pfad):
            raise UiFehler("Zuschneiden geht nur bei Fotos.")
        return pfad

    def ordner_pfad(self, dokument_id: int) -> Path:
        ordner = Path(self._dokument(dokument_id).zielpfad).parent
        if not ordner.is_dir():
            raise UiFehler("Den Ordner gibt es nicht mehr.")
        return ordner

    # --- Ändern ------------------------------------------------------------------

    def speichern(self, dokument_id: int, felder: dict, umbenennen: bool | None = None) -> dict:
        """Korrigierte Angaben übernehmen. Passt der Dateiname danach nicht mehr,
        wirft die Methode UmbenennenFragen, solange `umbenennen` offen ist."""
        with self._schloss:
            dok = self._dokument(dokument_id)
            neu: dict = {}
            for name, laenge in FELDER.items():
                wert = str(felder.get(name) or "").strip()
                if len(wert) > laenge:
                    raise UiFehler(f"Das Feld '{name}' ist zu lang.")
                neu[name] = wert or None
            if neu["datum"] and neu["datum"] != dok.datum:
                from ui_daten import _datum_oder_none

                if _datum_oder_none(neu["datum"]) != neu["datum"]:
                    raise UiFehler("Bitte ein gültiges Datum wählen.")

            plan = self._umbenennung(dok, neu)
            if plan is not None and umbenennen is None:
                raise UmbenennenFragen(plan[1].name, f"{plan[1].parent.parent.name} / {plan[1].parent.name}")

            self._sichern()
            neuer_pfad = dok.zielpfad
            if plan is not None and umbenennen:
                try:
                    ziele = dateigruppe_ablegen(plan[0], load_settings().zielordner, plan[2])
                except StorageError as e:
                    raise UiFehler(str(e)) from e
                neuer_pfad = str(ziele[0])
                leere_ordner_aufraeumen([p.parent for p in plan[0]], Path(load_settings().zielordner))
            self.db.update_dokument(dok.id, {**neu, "zielpfad": neuer_pfad})
            self._fristen_nachziehen(dok, neu, neuer_pfad)
            return {"umbenannt": neuer_pfad != dok.zielpfad}

    def _umbenennung(self, dok: Dokument, neu: dict) -> tuple[list[Path], Path, dict] | None:
        """(jetzige Dateien, Wunschpfad, Daten dafür), falls sich eine Angabe
        geändert hat, die im Namen steckt, und die Dateien auffindbar sind."""
        zielordner = load_settings().zielordner
        if not zielordner or all(neu[n] == (getattr(dok, n) or None) for n in NAMENSFELDER):
            return None
        pfade = dokument_seitenpfade(dok.zielpfad, len(dok.quelldateien))
        if not pfade:
            return None
        alt = Path(dok.zielpfad)
        daten = dict(neu)
        if neu["datum"] == dok.datum:
            daten["ablage_jahr"] = alt.parent.name  # von Hand gewähltes Jahr behalten
        wunsch = build_target_path(zielordner, daten, alt.suffix)
        basis = SEITEN_SUFFIX_RE.sub(r"\1", alt.stem) if len(pfade) > 1 else alt.stem
        gleich = wunsch.stem.casefold() == basis.casefold() and str(wunsch.parent).casefold() == str(alt.parent).casefold()
        return None if gleich else (pfade, wunsch, daten)

    def _fristen_nachziehen(self, dok: Dokument, neu: dict, neuer_pfad: str) -> None:
        for frist in self.db.fristen_fuer_dokument(dok.id):
            aenderung = {}
            if neu["absender"] != frist.absender:
                aenderung["absender"] = neu["absender"]
            if neuer_pfad != dok.zielpfad:
                aenderung["dateipfad"] = neuer_pfad
            if not aenderung:
                continue
            self.db.update_frist(frist.id, aenderung)
            if not frist.erledigt:
                self._kalender(kalender_sync.frist_synchronisieren, self.db.frist(frist.id))
        self._handy_abgleichen()

    def zurueck_in_den_eingang(self, dokument_id: int) -> None:
        with self._schloss:
            self._dokument(dokument_id)
            self._sichern()
            self._zuruecklegen(dokument_id)

    def entfernen(self, dokument_id: int, mit_dateien: bool) -> dict:
        """Aus Briefly entfernen (samt Fristen); auf Wunsch gehen die Dateien in
        den Papierkorb. Klappt das nicht, wird gar nichts entfernt."""
        with self._schloss:
            dok = self._dokument(dokument_id)
            self._sichern()
            geloescht = 0
            if mit_dateien:
                pfade = dokument_seitenpfade(dok.zielpfad, len(dok.quelldateien))
                if pfade:
                    try:
                        self._papierkorb(pfade)
                    except StorageError as e:
                        raise UiFehler(f"{e} Das Dokument wurde nicht entfernt.") from e
                    geloescht = len(pfade)
            fristen = self.db.fristen_fuer_dokument(dok.id)
            self.db.delete_dokument(dok.id)
            for frist in fristen:
                self._kalender(kalender_sync.frist_entfernen, frist)
            self._handy_abgleichen()
            return {"dateien": geloescht, "dateienFehlen": mit_dateien and not geloescht}

    # --- Ordnerpflege ------------------------------------------------------------

    def _zielordner(self) -> str:
        zielordner = load_settings().zielordner
        if not zielordner or not Path(zielordner).is_dir():
            raise UiFehler("Es ist kein Zielordner eingerichtet bzw. er ist nicht erreichbar.")
        return zielordner

    def ordner(self) -> list[dict]:
        return [
            {"name": name, "jahre": jahre}
            for name, jahre in sorted(absender_ordner_auflisten(self._zielordner()).items(), key=lambda p: p[0].casefold())
        ]

    def zusammenfuehren(self, namen: list[str], neuer_name: str) -> int:
        """Absender-Ordner umbenennen bzw. zu einem zusammenführen."""
        with self._schloss:
            zielordner = self._zielordner()
            vorhandene = absender_ordner_auflisten(zielordner)
            namen = list(dict.fromkeys(namen))
            neuer_name = (neuer_name or "").strip()
            if not namen or any(n not in vorhandene for n in namen):
                raise UiFehler("Bitte vorhandene Ordner auswählen.")
            if not neuer_name or not sanitize_filename_component(neuer_name, fallback=""):
                raise UiFehler("Bitte einen gültigen Namen angeben.")
            if namen == [sanitize_filename_component(neuer_name)]:
                raise UiFehler("Der gewählte Ordner heißt bereits so.")
            self._sichern()
            try:
                anzahl = zusammenfuehren(self.db, zielordner, namen, neuer_name)
            except OSError as e:
                raise UiFehler(f"Nicht alles ließ sich verschieben: {e}. Nutze danach 'Auf Änderungen prüfen'.") from e
            self._handy_abgleichen()
            return anzahl

    def aenderungen_pruefen(self) -> dict:
        """Im Explorer verschobene oder umbenannte Ordner wiederfinden."""
        with self._schloss:
            zielordner = self._zielordner()
            self._sichern()
            e = auf_aenderungen_pruefen(self.db, zielordner)
            self._handy_abgleichen()
            return {
                "aktualisiert": e.aktualisiert,
                "mehrdeutig": [Path(p).name for p in e.mehrdeutig],
                "nichtGefunden": [Path(p).name for p in e.nicht_gefunden],
            }

    # --- Helfer ------------------------------------------------------------------

    def _kalender(self, abgleich, frist) -> None:
        threading.Thread(target=abgleich, args=(self.db, frist), daemon=True).start()

    def _handy_abgleichen(self) -> None:
        if self.handy is not None:
            self.handy.starten(self.db)
