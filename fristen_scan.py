"""Sucht in abgelegten Dokumenten nach übersehenen Fristen.

Jeder Fund muss bestätigt werden.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from database import TERMIN, Database, Dokument
from extraction import SUPPORTED_IMAGE_TYPES, SUPPORTED_PDF_TYPES, ExtractionError, extract_document

StatusCallback = Callable[[int, int, str], None]
AbbrechenCallback = Callable[[], bool]
_ENDUNGEN = set(SUPPORTED_IMAGE_TYPES) | set(SUPPORTED_PDF_TYPES)


@dataclass
class FristKandidat:
    dateipfad: Path
    daten: dict


def _relevante_dateien(ordner: Path) -> list[Path]:
    return sorted(p for p in ordner.rglob("*") if p.is_file() and p.suffix.lower() in _ENDUNGEN)


def kandidaten_suchen(
    db: Database,
    ordner: str | Path,
    status_cb: StatusCallback | None = None,
    abbrechen: AbbrechenCallback | None = None,
) -> list[FristKandidat]:
    """Prüft alle Dateien unterhalb von `ordner` ohne Frist und liefert die mit Fund.

    status_cb(aktuell, gesamt, dateiname) meldet den Fortschritt, abbrechen() wird
    zwischen zwei Dateien geprüft.
    """
    ordner = Path(ordner)
    bekannte_pfade = {str(Path(f.dateipfad)) for f in db.alle_fristen()}
    dateien = _relevante_dateien(ordner)

    kandidaten: list[FristKandidat] = []
    for i, datei in enumerate(dateien, start=1):
        if abbrechen is not None and abbrechen():
            break
        if status_cb is not None:
            status_cb(i, len(dateien), datei.name)
        if str(datei) in bekannte_pfade:
            continue  # hat schon eine Frist

        try:
            result = extract_document(datei)
        except ExtractionError:
            continue  # einzelne kaputte/unlesbare Datei darf den Scan nicht abbrechen

        if result.data.get("hat_frist") and result.data.get("frist_datum"):
            kandidaten.append(FristKandidat(dateipfad=datei, daten=result.data))

    return kandidaten


def frist_uebernehmen(
    db: Database, kandidat: FristKandidat, absender: str | None, frist_datum: str, frist_art: str | None,
    uhrzeit: str | None = None, ort: str | None = None,
) -> int:
    """Speichert eine bestätigte Frist, wenn möglich beim passenden Dokument."""
    dokument = db.finde_dokument_nach_zielpfad(str(kandidat.dateipfad))
    return db.add_frist(
        dateipfad=str(kandidat.dateipfad),
        frist_datum=frist_datum,
        dokument_id=dokument.id if dokument else None,
        absender=absender,
        frist_art=frist_art,
        uhrzeit=uhrzeit,
        ort=ort,
    )


# --- Abgelegte Einladungen erneut als Termine prüfen -----------------------------

# Nur Dokumente, die danach aussehen: jede Prüfung kostet eine KI-Anfrage.
_EINLADUNG = re.compile(
    r"einladung|eingeladen|vorladung|vorgeladen|meldetermin|laden (wir )?sie|termin(bestätigung|vorschlag|vereinbarung)"
    r"|\btermin am\b|bitte kommen sie|persönlichen (meldung|gespräch)|vorsprache|anhörungstermin",
    re.IGNORECASE,
)
_TERMIN_WORT = re.compile(r"\btermine?\b", re.IGNORECASE)  # nur in Betreff und Zusammenfassung


@dataclass
class TerminKandidat:
    dateipfad: Path
    daten: dict
    dokument_id: int


def moegliche_termine(db: Database) -> list[Dokument]:
    """Abgelegte Dokumente, die nach einer Einladung aussehen und noch keinen
    Termin haben, die neuesten zuerst."""
    mit_termin = {f.dokument_id for f in db.alle_fristen() if f.ist_termin}
    treffer = []
    for dok in db.alle_dokumente():
        pfad = Path(dok.zielpfad)
        if dok.id in mit_termin or pfad.suffix.lower() not in _ENDUNGEN or not pfad.is_file():
            continue
        kopf = f"{dok.betreff or ''}\n{dok.kurzzusammenfassung or ''}"
        if _EINLADUNG.search(kopf) or _TERMIN_WORT.search(kopf) or _EINLADUNG.search(db.dokument_text(dok.id) or ""):
            treffer.append(dok)
    return sorted(treffer, key=lambda d: d.datum or "", reverse=True)


def termine_suchen(
    db: Database,
    status_cb: StatusCallback | None = None,
    abbrechen: AbbrechenCallback | None = None,
) -> tuple[list[TerminKandidat], int, int]:
    """Prüft die möglichen Einladungen erneut. Liefert (gefundene Termine,
    Anzahl geprüft, Anzahl nicht lesbar). Übernommen wird nichts."""
    dokumente = moegliche_termine(db)
    gefunden: list[TerminKandidat] = []
    geprueft = fehler = 0
    for i, dok in enumerate(dokumente, start=1):
        if abbrechen is not None and abbrechen():
            break
        pfad = Path(dok.zielpfad)
        if status_cb is not None:
            status_cb(i, len(dokumente), pfad.name)
        try:
            daten = extract_document(pfad).data
        except ExtractionError:
            fehler += 1
            continue
        geprueft += 1
        if daten.get("frist_art") == TERMIN and daten.get("frist_datum"):
            # Absender und Betreff hat der Nutzer beim Ablegen bestätigt.
            daten = {**daten, "absender": dok.absender or daten.get("absender"), "betreff": dok.betreff or daten.get("betreff")}
            gefunden.append(TerminKandidat(dateipfad=pfad, daten=daten, dokument_id=dok.id))
    return gefunden, geprueft, fehler
