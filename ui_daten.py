"""Daten und Aktionen der Oberfläche, ohne Fenster-Code.

Die Seite nennt nur Kennungen und kann so keine beliebigen Dateien öffnen.
"""
from __future__ import annotations

import logging
import shutil
import threading
from datetime import date, datetime
from pathlib import Path

import backup
import kalender_sync
import pdf_aufteilen
from app_settings import load_settings
from config import should_zeige_abgelaufene
from database import TERMIN, UHRZEIT_MUSTER, Database, Dokument, Frist
from extraction import FRIST_ARTEN
from storage import resolve_collision, sanitize_filename_component
from watcher import SUPPORTED_SUFFIXES, EingangsordnerWatcher

logger = logging.getLogger(__name__)

MONATE_IM_DIAGRAMM = 6
ZULETZT_ANZAHL = 4
WARTEND_ANZAHL = 6
ABSENDER_MAX = 200
MAX_ABLEGEN_BYTES = 80 * 1024 * 1024


class UiFehler(Exception):
    """Aktion nicht möglich."""


def _datum_oder_none(wert: str | None) -> str | None:
    try:
        return date.fromisoformat((wert or "")[:10]).isoformat()
    except ValueError:
        return None


def _letzte_monate(heute: date, anzahl: int) -> list[str]:
    monate = []
    jahr, monat = heute.year, heute.month
    for _ in range(anzahl):
        monate.append(f"{jahr:04d}-{monat:02d}")
        jahr, monat = (jahr - 1, 12) if monat == 1 else (jahr, monat - 1)
    return monate[::-1]


class Uebersicht:
    def __init__(self, db: Database, handy=None) -> None:
        self.db = db
        self.handy = handy  # handy_sync.Synchronisierer oder None
        self._gesichert = False
        self._seitenzahlen: dict[tuple[str, float], int] = {}

    # --- Anzeige -------------------------------------------------------------

    def daten(self, erkennung: dict, heute: date | None = None) -> dict:
        heute = heute or date.today()
        dokumente = self.db.alle_dokumente()  # neueste zuerst
        nach_id = {d.id: d for d in dokumente}

        je_monat = dict.fromkeys(_letzte_monate(heute, MONATE_IM_DIAGRAMM), 0)
        for d in dokumente:
            monat = (d.erstellt_am or "")[:7]
            if monat in je_monat:
                je_monat[monat] += 1

        wartend, wartend_gesamt = self._wartende()
        return {
            "gesamt": len(dokumente),
            "abgelaufeneAnzeigen": should_zeige_abgelaufene(),
            "sicherung": self._letzte_sicherung(heute),
            "erkennung": erkennung,
            "fristen": [self._frist(f, nach_id.get(f.dokument_id)) for f in self.db.alle_fristen(nur_offene=True)],
            "wartend": wartend,
            "wartendGesamt": wartend_gesamt,
            "monate": [{"monat": m, "anzahl": n} for m, n in je_monat.items()],
            "ohneDatum": sum(1 for d in dokumente if not d.datum),
            "zuletzt": [
                {
                    "id": d.id, "absender": d.absender or "(unbekannt)",
                    "betreff": d.betreff or Path(d.zielpfad).name, "kategorie": d.kategorie or "Sonstiges",
                    "abgelegt": _datum_oder_none(d.erstellt_am),
                }
                for d in dokumente[:ZULETZT_ANZAHL]
            ],
        }

    @staticmethod
    def _frist(f: Frist, dokument: Dokument | None) -> dict:
        return {
            "id": f.id,
            "absender": f.absender or (dokument.absender if dokument else None) or "(unbekannt)",
            "betreff": (dokument.betreff if dokument else None) or Path(f.dateipfad).name,
            "art": f.frist_art or "Sonstige",
            "datum": _datum_oder_none(f.frist_datum),
            "uhrzeit": f.uhrzeit or "",
            "ort": f.ort or "",
        }

    def fristen(self) -> dict:
        """Alle Fristen (auch erledigte) für die Fristen-Seite."""
        nach_id = {d.id: d for d in self.db.alle_dokumente()}
        eintraege = []
        for f in self.db.alle_fristen():
            dokument = nach_id.get(f.dokument_id)
            datei = Path(dokument.zielpfad if dokument else f.dateipfad)
            eintraege.append({
                **self._frist(f, dokument),
                "erledigt": f.erledigt,
                "dateiname": datei.name,
                "datei": datei.is_file(),
                # für den Bearbeiten-Dialog: nur was wirklich an der Frist gespeichert ist
                "absenderGespeichert": f.absender,
                "artGespeichert": f.frist_art,
            })
        return {"fristen": eintraege, "arten": list(FRIST_ARTEN), "abgelaufeneAnzeigen": should_zeige_abgelaufene()}

    def _eingangsdateien(self) -> list[Path]:
        eingang = load_settings().eingangsordner
        if not eingang:
            return []
        try:
            return EingangsordnerWatcher(eingang, on_new_file=lambda _p: None).bestehende_dateien()
        except OSError as e:
            logger.warning("Eingangsordner nicht lesbar: %s", e)
            return []

    def _wartende(self) -> tuple[list[dict], int]:
        dateien = []
        for pfad in self._eingangsdateien():
            try:
                if pfad.is_file():
                    dateien.append((pfad.stat().st_mtime, pfad))
            except OSError:
                continue
        dateien.sort(reverse=True)
        eintraege = []
        for geaendert, pfad in dateien[:WARTEND_ANZAHL]:
            pdf = pfad.suffix.lower() == ".pdf"
            seiten = 0
            if pdf:
                schluessel = (str(pfad), geaendert)
                if schluessel not in self._seitenzahlen:
                    self._seitenzahlen[schluessel] = pdf_aufteilen.seitenzahl(pfad)
                seiten = self._seitenzahlen[schluessel]
            eintraege.append({"id": pfad.name, "datei": pfad.name, "pdf": pdf, "seiten": seiten})
        return eintraege, len(dateien)

    @staticmethod
    def _letzte_sicherung(heute: date) -> str | None:
        try:
            zeiten = [p.stat().st_mtime for p in backup.backup_ordner().glob("*.db")]
        except OSError:
            return None
        if not zeiten:
            return None
        wann = datetime.fromtimestamp(max(zeiten))
        tage = (heute - wann.date()).days
        tag = "heute" if tage == 0 else "gestern" if tage == 1 else f"am {wann:%d.%m.%Y}"
        return f"{tag}, {wann:%H:%M} Uhr"

    # --- Aktionen ------------------------------------------------------------

    def frist(self, frist_id: int) -> Frist:
        frist = self.db.frist(frist_id)
        if frist is None:
            raise UiFehler("Diese Frist gibt es nicht mehr.")
        return frist

    def sichere_vor_aenderung(self) -> None:
        """Einmal je Sitzung, bevor die neue (noch junge) Oberfläche etwas ändert."""
        if self._gesichert:
            return
        ziel = backup.backup_ordner() / f"vor-neue-oberflaeche-{datetime.now():%Y%m%d-%H%M%S}.db"
        try:
            backup.sichern_nach(ziel, self.db.db_path)
        except backup.SicherungsFehler as e:
            raise UiFehler(f"Vorher ließ sich keine Sicherung anlegen, deshalb wurde nichts geändert: {e}") from e
        self._gesichert = True

    def setze_erledigt(self, frist_ids: list[int], erledigt: bool) -> None:
        """Eine oder mehrere Fristen erledigen bzw. wieder öffnen. Gibt es eine
        davon nicht mehr, wird gar nichts geändert."""
        if not frist_ids:
            raise UiFehler("Es ist keine Frist ausgewählt.")
        fristen = [self.frist(i) for i in frist_ids]
        self.sichere_vor_aenderung()
        for frist in fristen:
            self.db.markiere_erledigt(frist.id, erledigt=erledigt)
        abgleich = kalender_sync.frist_entfernen if erledigt else kalender_sync.frist_synchronisieren
        for frist in fristen:
            self._kalender(abgleich, self.frist(frist.id))
        self._handy_abgleichen()

    def speichere_frist(self, frist_id: int, absender: str, datum: str, art: str,
                        uhrzeit: str = "", ort: str = "") -> None:
        """Von Hand korrigierte Angaben einer Frist bzw. eines Termins übernehmen."""
        frist = self.frist(frist_id)
        absender, art = (absender or "").strip(), (art or "").strip()
        if len(absender) > ABSENDER_MAX:
            raise UiFehler(f"Der Absender darf höchstens {ABSENDER_MAX} Zeichen lang sein.")
        if _datum_oder_none(datum) != datum:
            raise UiFehler("Bitte ein gültiges Datum wählen.")
        if art and art not in FRIST_ARTEN and art != frist.frist_art:
            raise UiFehler("Diese Fristart gibt es nicht.")
        uhrzeit, ort = (uhrzeit or "").strip(), (ort or "").strip()
        if art != TERMIN:
            uhrzeit = ort = ""
        if uhrzeit and not UHRZEIT_MUSTER.match(uhrzeit):
            raise UiFehler("Bitte eine gültige Uhrzeit angeben (z. B. 08:30) oder das Feld leer lassen.")
        if len(ort) > ABSENDER_MAX:
            raise UiFehler(f"Der Ort darf höchstens {ABSENDER_MAX} Zeichen lang sein.")
        self.sichere_vor_aenderung()
        self.db.update_frist(frist.id, {
            "absender": absender or None, "frist_datum": datum, "frist_art": art or None,
            "uhrzeit": uhrzeit or None, "ort": ort or None,
        })
        if not frist.erledigt:
            self._kalender(kalender_sync.frist_synchronisieren, self.frist(frist.id))
        self._handy_abgleichen()

    def fristen_fuer_kalender(self, frist_ids: list[int] | None = None) -> tuple[list[Frist], int]:
        """Die gewählten (ohne Auswahl: alle offenen) Fristen mit lesbarem Datum
        und die Anzahl der übersprungenen."""
        if frist_ids is None:
            fristen = self.db.alle_fristen(nur_offene=True)
        else:
            fristen = [self.frist(i) for i in frist_ids]
        brauchbar = [f for f in fristen if _datum_oder_none(f.frist_datum) == f.frist_datum]
        if not brauchbar:
            raise UiFehler("Es gibt keine Frist mit lesbarem Datum zum Speichern.")
        return brauchbar, len(fristen) - len(brauchbar)

    def _kalender(self, abgleich, frist: Frist) -> None:
        threading.Thread(target=abgleich, args=(self.db, frist), daemon=True).start()

    def _handy_abgleichen(self) -> None:
        if self.handy is not None:
            self.handy.starten(self.db)

    def pfad_zur_frist(self, frist_id: int) -> Path:
        frist = self.frist(frist_id)
        dokument = self.db.get_dokument(frist.dokument_id) if frist.dokument_id else None
        return self._vorhandene_datei(dokument.zielpfad if dokument else frist.dateipfad)

    def pfad_zum_dokument(self, dokument_id: int) -> Path:
        dokument = self.db.get_dokument(dokument_id)
        if dokument is None:
            raise UiFehler("Dieses Dokument gibt es nicht mehr.")
        return self._vorhandene_datei(dokument.zielpfad)

    def pfad_im_eingang(self, name: str) -> Path:
        pfad = next((p for p in self._eingangsdateien() if p.name == name), None)
        if pfad is None:
            raise UiFehler("Die Datei liegt nicht mehr im Eingangsordner.")
        return pfad

    @staticmethod
    def _vorhandene_datei(wert: str) -> Path:
        pfad = Path(wert)
        if pfad.suffix.lower() not in SUPPORTED_SUFFIXES:
            raise UiFehler("Diese Dateiart öffnet Briefly nicht.")
        if not pfad.is_file():
            raise UiFehler(f"Die Datei liegt nicht mehr am Ablageort: {pfad.name}")
        return pfad

    def datei_aus_inhalt(self, name: str, inhalt: bytes) -> str:
        """Eine ins Fenster gezogene Datei in den Eingangsordner legen (nichts wird
        überschrieben). Gibt den vergebenen Dateinamen zurück."""
        eingang = load_settings().eingangsordner
        if not eingang or not Path(eingang).is_dir():
            raise UiFehler("Es ist kein Eingangsordner eingerichtet. Bitte unter „Einstellungen“ festlegen.")
        roh = Path(str(name).replace("\\", "/")).name  # nie Pfadanteile übernehmen
        endung = Path(roh).suffix.lower()
        if endung not in SUPPORTED_SUFFIXES:
            raise UiFehler(f"Nicht unterstützt: {roh}")
        if not inhalt:
            raise UiFehler(f"Die Datei ist leer: {roh}")
        if len(inhalt) > MAX_ABLEGEN_BYTES:
            raise UiFehler(f"Die Datei ist zu groß zum Hineinziehen: {roh} (nutze „Dateien hinzufügen“).")
        stamm = sanitize_filename_component(Path(roh).stem.lstrip("."), fallback="Datei")
        ziel = resolve_collision(Path(eingang) / f"{stamm}{endung}")
        zwischen = ziel.with_name(f".briefly-ablage-{ziel.name}")  # erst vollständig schreiben
        try:
            zwischen.write_bytes(inhalt)
            zwischen.replace(ziel)
        except OSError as e:
            raise UiFehler(f"Die Datei konnte nicht gespeichert werden: {e}") from e
        finally:
            zwischen.unlink(missing_ok=True)
        return ziel.name

    def dateien_in_den_eingang(self, quellen: list[str | Path]) -> tuple[int, list[str]]:
        """Kopiert Dateien in den Eingangsordner (Originale bleiben, nichts wird
        überschrieben). Gibt (Anzahl kopiert, übersprungene) zurück."""
        eingang = load_settings().eingangsordner
        if not eingang or not Path(eingang).is_dir():
            raise UiFehler("Es ist kein Eingangsordner eingerichtet. Bitte unter „Einstellungen“ festlegen.")
        kopiert, uebersprungen = 0, []
        for quelle in map(Path, quellen):
            if not quelle.is_file() or quelle.suffix.lower() not in SUPPORTED_SUFFIXES:
                uebersprungen.append(quelle.name)
                continue
            try:
                shutil.copy2(quelle, resolve_collision(Path(eingang) / quelle.name))
                kopiert += 1
            except OSError as e:
                uebersprungen.append(f"{quelle.name} ({e})")
        return kopiert, uebersprungen
