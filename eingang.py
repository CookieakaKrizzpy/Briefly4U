"""Eingangsordner verarbeiten: erkennen, analysieren, nach Bestätigung ablegen.

Verworfenes geht in den Papierkorb. Nach außen gibt es nur Kennungen, keine Pfade.
"""
from __future__ import annotations

import base64
import io
import logging
import queue
import threading
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

from PIL import Image, ImageOps

import extraction
import kalender_sync
import pdf_aufteilen
import volltext
from app_settings import load_settings
from config import (
    get_konfidenz_schwelle, get_ollama_host, get_ollama_model, get_provider, get_standard_empfaenger,
    should_erfasse_volltext,
)
from database import TERMIN, UHRZEIT_MUSTER, Database, Dokument
from ollama_bootstrap import OllamaBootstrapError, ensure_ready, selbstheilung_sperren, stop_ollama_server
from ordner_pflege import absender_ordner_auflisten, alle_jahre_auflisten
from storage import (
    StorageError, ablage_zurueck_in_eingang, dateigruppe_ablegen, dokument_seitenpfade, finde_aehnlichen_ordner,
    in_papierkorb,
)
from watcher import EingangsordnerWatcher

logger = logging.getLogger(__name__)

PARALLEL_ANALYSE_WORKER = 2  # schont schwächere Grafikkarten
BILD_MAX_BREITE = 1600
TEXTFELDER = {"absender": 200, "empfaenger": 200, "datum": 10, "ablage_jahr": 40, "betreff": 300,
              "kategorie": 80, "frist_datum": 10, "frist_art": 80, "termin_uhrzeit": 20, "termin_ort": 200,
              "kurzzusammenfassung": 4000}
OFFEN = ("wartet", "analysiert")
PDF_SCHLOSS = threading.RLock()  # PyMuPDF verträgt keine gleichzeitigen Zugriffe


class EingangFehler(Exception):
    """Aktion nicht möglich."""


class Nachfrage(Exception):
    """Erst nach ausdrücklicher Bestätigung weitermachen (z. B. mögliches Duplikat)."""

    def __init__(self, text: str, vergleich: dict | None = None) -> None:
        super().__init__(text)
        self.vergleich = vergleich  # womit die Seite das Dokument bildlich vergleichen kann


@dataclass
class Eintrag:
    id: str
    pfad: Path
    signatur: tuple[int, int]
    status: str = "wartet"  # wartet | analysiert | pruefen | sammel | fehler
    ergebnis: extraction.ExtractionResult | None = None
    gruppe: list[Path] = field(default_factory=list)
    datei_hash: str | None = None
    vorschlaege: list[pdf_aufteilen.Vorschlag] | None = None
    seiten: int = 0
    fehler: str = ""
    hilfe_url: str | None = None


def vorschaubild(pfad: Path, seite: int, breite: int) -> str:
    """Eine Seite (ab 1) als data:-Adresse für die Oberfläche."""
    breite = min(max(int(breite), 60), BILD_MAX_BREITE)
    try:
        if pfad.suffix.lower() == ".pdf":
            with PDF_SCHLOSS:
                if not 1 <= seite <= pdf_aufteilen.seitenzahl(pfad):
                    raise EingangFehler("Diese Seite gibt es nicht.")
                bild = pdf_aufteilen.seitenbild(pfad, seite, dpi=max(30, min(150, breite // 7)))
        else:
            with Image.open(pfad) as roh:
                bild = ImageOps.exif_transpose(roh).convert("RGB")
        bild.thumbnail((breite, breite * 2))
        puffer = io.BytesIO()
        bild.save(puffer, format="JPEG", quality=82)
    except EingangFehler:
        raise
    except Exception as fehler:  # noqa: BLE001
        logger.warning("Keine Vorschau für %s: %s", pfad, fehler)
        raise EingangFehler("Keine Vorschau verfügbar.") from fehler
    return "data:image/jpeg;base64," + base64.b64encode(puffer.getvalue()).decode("ascii")


def _signatur(pfad: Path) -> tuple[int, int] | None:
    try:
        stat = pfad.stat()
    except OSError:
        return None
    return stat.st_size, stat.st_mtime_ns


def _ist_datum(wert: str) -> bool:
    try:
        return date.fromisoformat(wert).isoformat() == wert
    except ValueError:
        return False


def pruefe_felder(felder: dict) -> dict:
    """Vom Nutzer bestätigte Angaben prüfen und vereinheitlichen (leer = None)."""
    sauber: dict = {}
    for name, laenge in TEXTFELDER.items():
        wert = str(felder.get(name) or "").strip()
        if len(wert) > laenge:
            raise EingangFehler(f"Das Feld '{name}' ist zu lang.")
        sauber[name] = wert or None
    sauber["hat_frist"] = bool(felder.get("hat_frist"))
    if sauber["datum"] and not _ist_datum(sauber["datum"]):
        raise EingangFehler("Bitte ein gültiges Datum wählen.")
    if sauber["hat_frist"] and not (sauber["frist_datum"] and _ist_datum(sauber["frist_datum"])):
        raise EingangFehler("Für eine Frist oder einen Termin fehlt ein gültiges Datum.")
    if not (sauber["hat_frist"] and sauber["frist_art"] == TERMIN):
        sauber["termin_uhrzeit"] = sauber["termin_ort"] = None
    elif sauber["termin_uhrzeit"] and not UHRZEIT_MUSTER.match(sauber["termin_uhrzeit"]):
        raise EingangFehler("Bitte eine gültige Uhrzeit angeben (z. B. 08:30) oder das Feld leer lassen.")
    return sauber


class Eingang:
    def __init__(
        self,
        db: Database,
        handy=None,
        extrahieren: Callable | None = None,
        bereitstellen: Callable | None = None,
        watcher_fabrik: Callable = EingangsordnerWatcher,
        papierkorb: Callable = in_papierkorb,
        bei_frist: Callable[[str, str], None] | None = None,  # (Titel, Text)
    ) -> None:
        self.db = db
        self.handy = handy
        self._extrahieren = extrahieren
        self._bereitstellen = bereitstellen
        self._watcher_fabrik = watcher_fabrik
        self._papierkorb = papierkorb
        self._bei_frist = bei_frist  # z. B. Windows-Benachrichtigung
        self.frist_hinweis = {"nummer": 0, "id": "", "titel": "", "text": ""}
        self.laufmeldung = ""  # Hinweise während der Analyse (z. B. Ollama-Neustart)
        self.fortschritt: float | None = None  # Modell-Download in Prozent
        self.frage_modell_erlaubt = False  # nur in der Ersteinrichtung
        self.frage: dict | None = None  # offene Rückfrage zu einem vorhandenen Modell
        self._frage_antwort = threading.Event()
        self._frage_nutzen = True

        self._schloss = threading.RLock()  # Einträge
        self._ablage_schloss = threading.Lock()  # nur eine Ablage/Änderung an Dateien zur Zeit
        self._eintraege: dict[str, Eintrag] = {}
        self._als_ein_brief: set[Path] = set()
        self._laufnummer = 0
        self._warteschlange: queue.Queue[str] = queue.Queue()
        self._ende = threading.Event()
        self._ende.set()
        self._watcher = None
        self._volltext_thread: threading.Thread | None = None

        self.bereit = False  # Watch-Folder läuft
        self.meldung = ""
        self.hilfe_url: str | None = None
        self.start_fehlgeschlagen = False

    # --- Start und Ende --------------------------------------------------------

    @property
    def aktiv(self) -> bool:
        return not self._ende.is_set()

    def starten(self) -> None:
        """Beginnt im Hintergrund: Erkennung bereitstellen, dann Eingang überwachen."""
        settings = load_settings()
        if not settings.eingangsordner or not settings.zielordner:
            raise EingangFehler("Eingangs- und Zielordner sind noch nicht eingerichtet. Bitte unter „Einstellungen“ festlegen.")
        if not Path(settings.eingangsordner).is_dir():
            raise EingangFehler(f"Den Eingangsordner gibt es nicht: {settings.eingangsordner}")
        ende = threading.Event()
        with self._schloss:
            self._ende = ende
            self._warteschlange = queue.Queue()
            self._eintraege.clear()
        self.bereit = self.start_fehlgeschlagen = False
        self.hilfe_url = None
        self.fortschritt = self.frage = None
        self.laufmeldung = ""
        extraction.status_hook = self._laufende_meldung
        self.meldung = "Erkennung wird vorbereitet ..."
        threading.Thread(target=self._anlauf, args=(ende, settings), daemon=True).start()

    def _anlauf(self, ende: threading.Event, settings) -> None:
        try:
            if get_provider() == "ollama":
                bereitstellen = self._bereitstellen or ensure_ready
                bereitstellen(
                    get_ollama_model(), get_ollama_host(), status_cb=self._status, progress_cb=self._fortschritt_melden,
                    bestaetigen_cb=(lambda modell: self._frage_vorhandenes_modell(modell, ende))
                    if self.frage_modell_erlaubt else None,
                )
            if ende.is_set():
                return
            watcher = self._watcher_fabrik(settings.eingangsordner, on_new_file=lambda p: self._neue_datei(p, ende))
            self._watcher = watcher
            watcher.start()
            for _ in range(PARALLEL_ANALYSE_WORKER):
                threading.Thread(target=self._arbeite, args=(ende, self._warteschlange), daemon=True).start()
            self.bereit = True
            self.frage_modell_erlaubt = False
            self.fortschritt = None
            self.meldung = ""
            self.volltext_starten()
        except OllamaBootstrapError as e:
            self._anlauf_gescheitert(ende, str(e), e.hilfe_url)
        except Exception as e:  # noqa: BLE001 (dem Nutzer melden statt still stehenzubleiben)
            logger.exception("Verarbeitung konnte nicht gestartet werden")
            self._anlauf_gescheitert(ende, f"Die Verarbeitung konnte nicht starten: {e}", None)

    def _anlauf_gescheitert(self, ende: threading.Event, meldung: str, hilfe_url: str | None) -> None:
        if ende.is_set():
            return
        self.meldung, self.hilfe_url, self.start_fehlgeschlagen = meldung, hilfe_url, True

    def _status(self, meldung: str) -> None:
        if not self.bereit:
            self.meldung = meldung

    def _fortschritt_melden(self, prozent: float | None) -> None:
        self.fortschritt = prozent

    def _laufende_meldung(self, meldung: str) -> None:
        self.laufmeldung = meldung

    def _frage_vorhandenes_modell(self, modell: str, ende: threading.Event) -> bool:
        """Läuft im Start-Thread und wartet dort auf die Antwort aus der Oberfläche."""
        self._frage_antwort.clear()
        self._frage_nutzen = True
        self.frage = {"modell": modell}
        while not self._frage_antwort.wait(0.2):
            if ende.is_set():
                break
        self.frage = None
        return self._frage_nutzen

    def frage_beantworten(self, nutzen: bool) -> None:
        if self.frage is None:
            raise EingangFehler("Diese Frage ist nicht mehr offen.")
        self._frage_nutzen = bool(nutzen)
        self._frage_antwort.set()

    def stoppen(self) -> None:
        if self._ende.is_set():
            return
        self._ende.set()
        self.bereit = False
        if self._watcher is not None:
            try:
                self._watcher.stop()
            except Exception:  # noqa: BLE001
                logger.exception("Watch-Folder ließ sich nicht sauber stoppen")
            self._watcher = None
        with self._schloss:
            self._eintraege.clear()

    def schliessen(self) -> None:
        """Beim Beenden: anhalten und das selbst gestartete Ollama stoppen."""
        self.stoppen()
        selbstheilung_sperren()
        stop_ollama_server()

    # --- Hintergrundarbeit ------------------------------------------------------

    def _neue_datei(self, pfad: Path, ende: threading.Event | None = None) -> None:
        pfad = Path(pfad)
        signatur = _signatur(pfad)
        if signatur is None or (ende is not None and ende.is_set()):
            return
        with self._schloss:
            vorhanden = next((e for e in self._eintraege.values() if e.pfad == pfad), None)
            if vorhanden is not None:
                if vorhanden.status in OFFEN or vorhanden.signatur == signatur:
                    return  # dieselbe Datei doppelt gemeldet
                del self._eintraege[vorhanden.id]
            self._laufnummer += 1
            eintrag = Eintrag(f"d{self._laufnummer}", pfad, signatur)
            self._eintraege[eintrag.id] = eintrag
            self._warteschlange.put(eintrag.id)

    def _arbeite(self, ende: threading.Event, warteschlange: queue.Queue) -> None:
        while not ende.is_set():
            try:
                kennung = warteschlange.get(timeout=0.3)
            except queue.Empty:
                continue
            self.verarbeite(kennung)

    def verarbeite(self, kennung: str) -> None:
        """Einen wartenden Eintrag analysieren (läuft in den Arbeits-Threads)."""
        with self._schloss:
            eintrag = self._eintraege.get(kennung)
            if eintrag is None or eintrag.status != "wartet":
                return
            eintrag.status = "analysiert"
        pfad = eintrag.pfad
        try:
            if pfad.suffix.lower() == ".pdf":
                with PDF_SCHLOSS:
                    eintrag.seiten = pdf_aufteilen.seitenzahl(pfad)
                    if pfad not in self._als_ein_brief:
                        eintrag.vorschlaege = pdf_aufteilen.sammel_vorschlag(pfad)
                if eintrag.vorschlaege:
                    eintrag.status = "sammel"
                    return
            ergebnis = (self._extrahieren or extraction.extract_document)(pfad)
            if not ergebnis.data.get("empfaenger") and get_standard_empfaenger():
                ergebnis.data["empfaenger"] = get_standard_empfaenger()
            try:
                eintrag.datei_hash = extraction.berechne_datei_hash(pfad)
            except OSError:
                eintrag.datei_hash = None
            eintrag.gruppe = self._watcher.gruppierungsvorschlag(pfad) if self._watcher else [pfad]
            eintrag.ergebnis = ergebnis
            eintrag.status = "pruefen"
            self._melde_frist(eintrag)
        except extraction.ExtractionError as e:
            logger.error("Extraktion fehlgeschlagen für %s: %s", pfad, e)
            eintrag.fehler, eintrag.hilfe_url, eintrag.status = str(e), e.hilfe_url, "fehler"
        except Exception as e:  # noqa: BLE001 (ein Dokument darf die Arbeit nicht beenden)
            logger.exception("Unerwarteter Fehler bei %s", pfad)
            eintrag.fehler, eintrag.status = f"Unerwarteter Fehler: {e}", "fehler"
        finally:
            self.laufmeldung = ""

    def _melde_frist(self, eintrag: Eintrag) -> None:
        """Eine neu erkannte, nicht abgelaufene Frist bzw. ein Termin soll sofort
        auffallen (übernommen wird erst beim Prüfen)."""
        daten = eintrag.ergebnis.data
        if not daten.get("hat_frist"):
            return
        datum = daten.get("frist_datum") or ""
        if _ist_datum(datum) and date.fromisoformat(datum) < date.today():
            return
        wann = date.fromisoformat(datum).strftime("%d.%m.%Y") if _ist_datum(datum) else "unbekanntes Datum"
        wer = daten.get("absender") or eintrag.pfad.name
        if daten.get("frist_art") == TERMIN:
            uhrzeit = daten.get("termin_uhrzeit")
            titel = "Neuer Termin erkannt"
            text = f"{wer}: Termin am {wann}{f' um {uhrzeit} Uhr' if uhrzeit else ''}"
        else:
            titel = "Neue Frist erkannt"
            text = f"{wer}: fällig am {wann} ({daten.get('frist_art') or 'Frist'})"
        with self._schloss:
            self.frist_hinweis = {"nummer": self.frist_hinweis["nummer"] + 1, "id": eintrag.id, "titel": titel, "text": text}
        if self._bei_frist:
            try:
                self._bei_frist(titel, text)
            except Exception:  # noqa: BLE001
                logger.debug("Frist-Benachrichtigung nicht möglich", exc_info=True)

    def volltext_starten(self) -> None:
        if not should_erfasse_volltext() or (self._volltext_thread and self._volltext_thread.is_alive()):
            return
        ende = self._ende

        def erfassen() -> None:
            try:
                volltext.indexiere_fehlende(self.db, abbrechen=ende)
            except Exception:  # noqa: BLE001
                logger.exception("Texterfassung fehlgeschlagen")

        self._volltext_thread = threading.Thread(target=erfassen, daemon=True, name="Volltext")
        self._volltext_thread.start()

    def _handy_abgleichen(self) -> None:
        if self.handy is not None:
            self.handy.starten(self.db)

    def _kalender(self, abgleich, fristen) -> None:
        for frist in fristen:
            threading.Thread(target=abgleich, args=(self.db, frist), daemon=True).start()

    # --- Anzeige ------------------------------------------------------------------

    def eintraege(self) -> list[dict]:
        with self._schloss:
            for e in list(self._eintraege.values()):
                if e.status != "analysiert" and not e.pfad.is_file():
                    del self._eintraege[e.id]  # außerhalb der App verschoben oder gelöscht
            liste = list(self._eintraege.values())
        return [self._kurz(e, liste) for e in liste]

    def _kurz(self, e: Eintrag, alle: list[Eintrag]) -> dict:
        kurz = {"id": e.id, "datei": e.pfad.name, "status": e.status, "seiten": e.seiten,
                "aufteilbar": e.seiten >= 2 and not pdf_aufteilen.ist_aufgeteilter_brief(e.pfad)}
        if e.status == "fehler":
            kurz.update(fehler=e.fehler, hilfe=bool(e.hilfe_url))
        elif e.status == "sammel":
            kurz["briefe"] = len(pdf_aufteilen.gruppen_aus_vorschlag(e.vorschlaege))
        elif e.status == "pruefen":
            d = e.ergebnis.data
            konfidenz = d.get("konfidenz") or 0.0
            duplikat, ziel = self._duplikat(e, alle)
            kurz.update(
                absender=d.get("absender") or "", betreff=d.get("betreff") or "", kategorie=d.get("kategorie") or "",
                datum=d.get("datum") or "", hatFrist=bool(d.get("hat_frist")), fristDatum=d.get("frist_datum") or "",
                fristArt=d.get("frist_art") or "", fristUhrzeit=d.get("termin_uhrzeit") or "",
                unsicher=konfidenz < get_konfidenz_schwelle(), duplikat=duplikat, duplikatZiel=ziel,
                nurTeilAnalysiert=extraction.MAX_PDF_SEITEN_FUER_ANALYSE if e.seiten > extraction.MAX_PDF_SEITEN_FUER_ANALYSE else 0,
            )
        return kurz

    def _duplikat(self, e: Eintrag, alle: list[Eintrag]) -> tuple[str, dict | None]:
        """Hinweis auf ein mögliches Duplikat samt Gegenstück. Entscheiden muss der Nutzer."""
        def abgelegt(dok: Dokument) -> str:
            return f"'{Path(dok.zielpfad).name}' (am {dok.erstellt_am[:10]})"

        def im_archiv(dok: Dokument) -> dict:
            return {"art": "archiv", "id": dok.id}

        def wartend(a: Eintrag) -> dict:
            d = a.ergebnis.data if a.ergebnis else {}
            return {
                "art": "eingang", "id": a.id, "datei": a.pfad.name,
                "seiten": a.seiten if a.pfad.suffix.lower() == ".pdf" else 1,
                **{n: d.get(n) or "" for n in ("absender", "datum", "betreff")},
            }

        frueher = alle[: alle.index(e)] if e in alle else []
        if e.datei_hash:
            dok = self.db.finde_dokument_nach_hash(e.datei_hash)
            if dok is not None:
                return f"bereits abgelegt als {abgelegt(dok)}", im_archiv(dok)
            gleich = next((a for a in frueher if a.datei_hash == e.datei_hash), None)
            if gleich is not None:
                return f"identisch mit der wartenden Datei '{gleich.pfad.name}'", wartend(gleich)
        d = e.ergebnis.data
        schluessel = _inhalts_schluessel(d)
        if schluessel is None:
            return "", None
        dok = self.db.finde_dokument_nach_inhalt(d.get("absender"), d.get("datum"), d.get("betreff"))
        if dok is not None:
            return f"vermutlich dasselbe wie {abgelegt(dok)}", im_archiv(dok)
        gleich = next(
            (a for a in frueher if a.ergebnis is not None and _inhalts_schluessel(a.ergebnis.data) == schluessel), None
        )
        if gleich is None:
            return "", None
        return f"vermutlich dasselbe wie die wartende Datei '{gleich.pfad.name}'", wartend(gleich)

    def _eintrag(self, kennung: str, *status: str) -> Eintrag:
        with self._schloss:
            eintrag = self._eintraege.get(kennung)
        if eintrag is None or not eintrag.pfad.is_file():
            raise EingangFehler("Dieses Dokument wartet nicht mehr.")
        if status and eintrag.status not in status:
            raise EingangFehler("Das geht bei diesem Dokument gerade nicht.")
        return eintrag

    def _gruppen_kandidaten(self, eintrag: Eintrag) -> list[Eintrag]:
        """Dateien, die zeitgleich ankamen und dazugehören könnten."""
        with self._schloss:
            return [
                a for a in self._eintraege.values()
                if a.id != eintrag.id and a.pfad in eintrag.gruppe and a.status != "sammel" and a.pfad.is_file()
            ]

    def detail(self, kennung: str) -> dict:
        """Alles für den Prüfdialog."""
        e = self._eintrag(kennung, "pruefen")
        d = e.ergebnis.data
        zielordner = load_settings().zielordner
        gruppe = []
        for a in self._gruppen_kandidaten(e):
            andere = a.ergebnis.data if a.ergebnis else None
            gleich = bool(andere) and all(
                (d.get(k) or "").strip().casefold() and (d.get(k) or "").strip().casefold() == (andere.get(k) or "").strip().casefold()
                for k in ("absender", "datum")
            )
            gruppe.append({
                "id": a.id, "datei": a.pfad.name, "gleich": gleich,
                "text": f"{andere.get('absender') or '?'}: {andere.get('betreff') or ''}" if andere else "wird noch analysiert",
            })
        datum = d.get("datum") or ""
        konfidenz = d.get("konfidenz")
        duplikat, ziel = self._duplikat(e, list(self._eintraege.values()))
        return {
            "id": e.id, "datei": e.pfad.name, "seiten": e.seiten if e.pfad.suffix.lower() == ".pdf" else 1,
            "bearbeitbar": e.pfad.suffix.lower() in extraction.SUPPORTED_IMAGE_TYPES,
            "felder": {
                **{k: d.get(k) or "" for k in TEXTFELDER},
                "ablage_jahr": datum[:4] if datum[:4].isdigit() and len(datum) >= 4 else "Unbekanntes_Jahr",
                "hat_frist": bool(d.get("hat_frist")),
            },
            "konfidenz": konfidenz,
            "unsicher": konfidenz is not None and konfidenz < get_konfidenz_schwelle(),
            "duplikat": duplikat,
            "duplikatZiel": ziel,
            "gruppe": gruppe,
            "absender": sorted(absender_ordner_auflisten(zielordner)) if zielordner else [],
            "jahre": sorted({*alle_jahre_auflisten(zielordner), "Unbekanntes_Jahr"}, reverse=True) if zielordner else [],
            "kategorien": list(extraction.KATEGORIEN),
            "fristArten": list(extraction.FRIST_ARTEN),
            "aehnlicherOrdner": self.aehnlicher_ordner(d.get("absender") or ""),
        }

    def aehnlicher_ordner(self, absender: str) -> str:
        zielordner = load_settings().zielordner
        if not absender.strip() or not zielordner:
            return ""
        gefunden = finde_aehnlichen_ordner(zielordner, absender.strip())
        return gefunden if gefunden and gefunden != absender.strip() else ""

    def bild(self, kennung: str, seite: int, breite: int) -> str:
        """Vorschau einer Seite als data:-Adresse."""
        return vorschaubild(self._eintrag(kennung).pfad, seite, breite)

    # --- Aktionen -----------------------------------------------------------------

    def tausche_datei(self, kennung: str, aendern: Callable[[Path], None]) -> None:
        """Die Datei eines wartenden Eintrags bearbeiten (z. B. zuschneiden),
        ohne dass er verschwindet oder erneut analysiert wird."""
        with self._ablage_schloss:
            eintrag = self._eintrag(kennung, "pruefen", "fehler")
            with self._schloss:
                aendern(eintrag.pfad)
                eintrag.signatur = _signatur(eintrag.pfad) or eintrag.signatur
                if eintrag.status == "pruefen":
                    try:
                        eintrag.datei_hash = extraction.berechne_datei_hash(eintrag.pfad)
                    except OSError:
                        eintrag.datei_hash = None

    def datei_pfad(self, kennung: str) -> Path:
        return self._eintrag(kennung).pfad

    def _gewaehlte(self, eintrag: Eintrag, gruppe_ids: list[str]) -> list[Eintrag]:
        erlaubt = {a.id: a for a in self._gruppen_kandidaten(eintrag)}
        if any(i not in erlaubt for i in gruppe_ids):
            raise EingangFehler("Eine der zugehörigen Dateien wartet nicht mehr. Bitte erneut prüfen.")
        return [eintrag, *(erlaubt[i] for i in dict.fromkeys(gruppe_ids))]

    def ablegen(self, kennung: str, felder: dict, gruppe_ids: list[str], trotz_duplikat: bool = False) -> dict:
        """Das geprüfte Dokument ablegen. Wirft Nachfrage bei möglichem Duplikat."""
        with self._ablage_schloss:
            eintrag = self._eintrag(kennung, "pruefen")
            sauber = pruefe_felder(felder)
            teile = self._gewaehlte(eintrag, gruppe_ids)
            daten = {**eintrag.ergebnis.data, **sauber}
            vorhanden = self.db.finde_dokument_nach_inhalt(daten["absender"], daten["datum"], daten["betreff"])
            if vorhanden is not None and not trotz_duplikat:
                raise Nachfrage(
                    "Ein Dokument mit demselben Absender, Datum und Betreff ist bereits abgelegt: "
                    f"'{Path(vorhanden.zielpfad).name}' (am {vorhanden.erstellt_am[:10]}).",
                    vergleich={"art": "archiv", "id": vorhanden.id},
                )
            return self._lege_ab(teile, daten)

    def _lege_ab(self, teile: list[Eintrag], daten: dict) -> dict:
        zielordner = load_settings().zielordner
        if not zielordner:
            raise EingangFehler("Es ist kein Zielordner eingerichtet.")
        quellen = [t.pfad for t in teile]
        try:
            ziele = dateigruppe_ablegen(quellen, zielordner, daten)
        except StorageError as e:
            raise EingangFehler(str(e)) from e
        dokument_id = self.db.add_dokument(
            quelldateien=[str(p) for p in quellen], zielpfad=str(ziele[0]), extraktion=daten,
            provider=get_provider(), datei_hash=teile[0].datei_hash,
        )
        with self._schloss:
            for t in teile:
                self._eintraege.pop(t.id, None)
        self._kalender(kalender_sync.frist_synchronisieren, self.db.fristen_fuer_dokument(dokument_id))
        self._handy_abgleichen()
        self.volltext_starten()
        ziel = ziele[0]
        return {"dokumentId": dokument_id, "ablageort": f"{ziel.parent.parent.name} / {ziel.parent.name} / {ziel.name}"}

    def ablegen_mehrere(self, kennungen: list[str]) -> dict:
        """Stapelablage ohne Einzelprüfung, nur für Einträge ohne Frist,
        niedrige Sicherheit, Duplikat oder ähnlichen Ordner."""
        if not kennungen:
            raise EingangFehler("Bitte zuerst Dokumente auswählen.")
        abgelegt: list[int] = []
        uebersprungen: list[str] = []
        for kennung in dict.fromkeys(kennungen):
            with self._ablage_schloss:
                try:
                    e = self._eintrag(kennung, "pruefen")
                except EingangFehler:
                    continue
                d = dict(e.ergebnis.data)
                if d.get("hat_frist"):
                    grund = "Termin erkannt" if d.get("frist_art") == TERMIN else "Frist erkannt"
                elif (d.get("konfidenz") or 0.0) < get_konfidenz_schwelle():
                    grund = "Erkennung unsicher"
                elif self._duplikat(e, list(self._eintraege.values()))[0]:
                    grund = "mögliches Duplikat"
                elif self.aehnlicher_ordner(d.get("absender") or ""):
                    grund = "ähnlicher Ordner vorhanden"
                else:
                    try:
                        abgelegt.append(self._lege_ab([e], d)["dokumentId"])
                        continue
                    except EingangFehler as fehler:
                        grund = str(fehler)
                uebersprungen.append(f"{e.pfad.name} ({grund})")
        return {"abgelegt": abgelegt, "uebersprungen": uebersprungen}

    def zuruecknehmen(self, dokument_id: int) -> None:
        """Eine Ablage rückgängig machen: Dateien zurück in den Eingang, Dokument
        samt Fristen und Kalendereinträgen entfernen."""
        with self._ablage_schloss:
            settings = load_settings()
            dok = self.db.get_dokument(dokument_id)
            if dok is None:
                raise EingangFehler("Dieses Dokument gibt es nicht mehr.")
            if not settings.eingangsordner:
                raise EingangFehler("Es ist kein Eingangsordner eingerichtet.")
            pfade = dokument_seitenpfade(dok.zielpfad, len(dok.quelldateien))
            if pfade is None:
                raise EingangFehler("Die Datei(en) liegen nicht mehr am erwarteten Ort im Zielordner.")
            try:
                ablage_zurueck_in_eingang(
                    pfade, [Path(q).name for q in dok.quelldateien], settings.eingangsordner, settings.zielordner
                )
            except StorageError as e:
                raise EingangFehler(str(e)) from e
            fristen = self.db.fristen_fuer_dokument(dok.id)
            self.db.delete_dokument(dok.id)
            self._kalender(kalender_sync.frist_entfernen, fristen)
            self._handy_abgleichen()

    def verwerfen(self, kennung: str, gruppe_ids: list[str]) -> int:
        """Dateien in den Papierkorb legen (z. B. Werbung)."""
        with self._ablage_schloss:
            eintrag = self._eintrag(kennung, "pruefen", "fehler", "sammel")
            teile = self._gewaehlte(eintrag, gruppe_ids)
            try:
                self._papierkorb([t.pfad for t in teile])
            except StorageError as e:
                raise EingangFehler(str(e)) from e
            with self._schloss:
                for t in teile:
                    self._eintraege.pop(t.id, None)
            return len(teile)

    def _neu_einreihen(self, eintrag: Eintrag) -> None:
        with self._schloss:
            eintrag.status, eintrag.fehler, eintrag.hilfe_url, eintrag.vorschlaege = "wartet", "", None, None
            self._warteschlange.put(eintrag.id)

    def erneut(self, kennung: str) -> None:
        self._neu_einreihen(self._eintrag(kennung, "fehler"))

    def als_einen_brief(self, kennung: str) -> None:
        eintrag = self._eintrag(kennung, "sammel")
        self._als_ein_brief.add(eintrag.pfad)
        self._neu_einreihen(eintrag)

    def hilfe_adresse(self, kennung: str | None) -> str:
        url = self.hilfe_url if kennung is None else self._eintrag(kennung).hilfe_url
        if not url or not url.startswith(("https://", "http://")):
            raise EingangFehler("Dazu gibt es keine Hilfeseite.")
        return url

    def aufteil_vorschlag(self, kennung: str) -> dict:
        eintrag = self._eintrag(kennung, "sammel", "pruefen")
        vorschlaege = eintrag.vorschlaege
        if vorschlaege is None:
            if eintrag.seiten < 2 or pdf_aufteilen.ist_aufgeteilter_brief(eintrag.pfad):
                raise EingangFehler("Dieses Dokument lässt sich nicht aufteilen.")
            try:
                with PDF_SCHLOSS:
                    vorschlaege = pdf_aufteilen.vorschlag_fuer(eintrag.pfad)
            except pdf_aufteilen.AufteilFehler as e:
                raise EingangFehler(str(e)) from e
        return {
            "id": eintrag.id, "datei": eintrag.pfad.name,
            "seiten": [
                {"nr": v.nr, "neu": v.beginnt_neu, "leer": v.leer, "sicherheit": v.sicherheit, "grund": v.grund}
                for v in vorschlaege
            ],
        }

    def aufteilen(self, kennung: str, briefe: list[list[int]]) -> dict:
        """Das Sammel-PDF im selben Ordner teilen; die Einzelbriefe meldet der
        Watch-Folder wie neue Dateien."""
        with self._ablage_schloss:
            eintrag = self._eintrag(kennung, "sammel", "pruefen")
            seiten = [s for brief in briefe for s in brief]
            if len(seiten) != len(set(seiten)):
                raise EingangFehler("Eine Seite wurde doppelt zugeordnet.")
            try:
                with PDF_SCHLOSS:
                    teile = pdf_aufteilen.teile(eintrag.pfad, briefe, eintrag.pfad.parent, original_ablegen=True)
            except (pdf_aufteilen.AufteilFehler, OSError) as e:
                raise EingangFehler(str(e)) from e
            with self._schloss:
                self._eintraege.pop(eintrag.id, None)
            return {"anzahl": len(teile), "originalGeblieben": eintrag.pfad.exists()}


def _inhalts_schluessel(daten: dict) -> tuple[str, str, str] | None:
    werte = tuple((daten.get(k) or "").strip().casefold() for k in ("absender", "datum", "betreff"))
    return werte if all(werte) else None


class Betrieb:
    """Nur eine Instanz verarbeitet den Eingang.

    Hält eine andere die Sperre, wartet dieses Fenster, bis sie beendet ist.
    """

    PRUEF_SEKUNDEN = 2.0

    def __init__(self, eingang: Eingang, sperre_fabrik: Callable, rufe_nach_vorn: Callable[[], None] | None = None) -> None:
        self.eingang = eingang
        self._sperre_fabrik = sperre_fabrik
        self.rufe_nach_vorn = rufe_nach_vorn or (lambda: None)
        self._sperre = None
        self._pausiert = False
        self._fremd = False
        self._fehler = ""
        self._hilfe_url: str | None = None
        self.anfragen = 0  # Startversuche anderer Instanzen währenddessen
        self._schloss = threading.RLock()
        self._ende = threading.Event()

    def starten(self) -> None:
        threading.Thread(target=self._schleife, daemon=True, name="Betrieb").start()

    def _schleife(self) -> None:
        while True:
            try:
                self.pruefe()
            except Exception:  # noqa: BLE001
                logger.exception("Betriebsprüfung fehlgeschlagen")
            if self._ende.wait(self.PRUEF_SEKUNDEN):
                return

    def pruefe(self) -> None:
        """Ein Schritt: Sperre übernehmen bzw. auf Anfragen und Startfehler reagieren."""
        with self._schloss:
            if self._pausiert or self._fehler:
                return
            if self._sperre is None:
                sperre = self._sperre_fabrik()
                self._fremd = sperre.already_running
                if self._fremd:
                    sperre.close()
                    return
                self._sperre = sperre
                try:
                    self.eingang.starten()
                except EingangFehler as e:
                    self._aufgeben(str(e), None)
                return
            if self.eingang.start_fehlgeschlagen:
                self._aufgeben(self.eingang.meldung, self.eingang.hilfe_url)
                return
            nach_vorn = self._sperre.anfrage_pruefen()
        if nach_vorn:
            self.anfragen += 1
            self.rufe_nach_vorn()

    def _freigeben(self) -> None:
        self.eingang.stoppen()
        if self._sperre is not None:
            self._sperre.close()
            self._sperre = None

    def _aufgeben(self, meldung: str, hilfe_url: str | None) -> None:
        self._freigeben()  # damit eine andere Instanz übernehmen kann
        self._fehler, self._hilfe_url = meldung, hilfe_url

    def pausieren(self) -> None:
        with self._schloss:
            self._pausiert = True
            self._freigeben()

    def fortsetzen(self) -> None:
        with self._schloss:
            self._pausiert, self._fehler, self._hilfe_url = False, "", None
        self.pruefe()

    def beenden(self) -> None:
        self._ende.set()
        with self._schloss:
            self._pausiert = True
            self._freigeben()
            self.eingang.schliessen()

    def hilfe_adresse(self) -> str:
        url = self._hilfe_url
        if not url or not url.startswith(("https://", "http://")):
            raise EingangFehler("Dazu gibt es keine Hilfeseite.")
        return url

    def stand(self) -> dict:
        with self._schloss:
            if self._pausiert:
                art, text = "pausiert", ""
            elif self._fehler:
                art, text = "fehler", self._fehler
            elif self._fremd and self._sperre is None:
                art, text = "fremd", ""
            elif self._sperre is not None and self.eingang.bereit:
                art, text = "aktiv", ""
            else:
                art, text = "vorbereitung", self.eingang.meldung
            if art == "aktiv":
                text = self.eingang.laufmeldung
            return {
                "art": art, "text": text, "hilfe": bool(self._hilfe_url), "anfragen": self.anfragen,
                "fortschritt": self.eingang.fortschritt if art == "vorbereitung" else None,
                "frage": self.eingang.frage, "frist": dict(self.eingang.frist_hinweis),
            }
