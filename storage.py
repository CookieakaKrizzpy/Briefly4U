"""Benennen und Ablegen:
<Zielordner>/<Absender>/<Jahr>/<Datum>_<Absender>_<Betreff>.<ext>

Vorhandene Dateien werden nie überschrieben, es kommt _2, _3 dazu.
"""
from __future__ import annotations

import difflib
import logging
import re
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

# Zeichen, die unter Windows in Dateinamen verboten sind, plus Steuerzeichen.
_INVALID_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_TRAILING_DOTS_SPACES_RE = re.compile(r"[. ]+$")
_WHITESPACE_RE = re.compile(r"\s+")

MAX_COMPONENT_LENGTH = 100  # pro Namensbestandteil (Ordner-/Dateiname), grobzügig unter Windows-Limits

# Reservierte Windows-Gerätenamen (auch mit Endung problematisch, z.B. "CON.txt")
_RESERVED_WINDOWS_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

# Seitenendung bei mehrseitigen Dokumenten.
SEITEN_SUFFIX_RE = re.compile(r"^(.*)_S(\d+)$")


class StorageError(Exception):
    """Fehler beim Umbenennen oder Ablegen."""


def sanitize_filename_component(text: str, fallback: str = "Unbekannt") -> str:
    """Für Datei- und Ordnernamen: verbotene Zeichen raus, Länge begrenzen."""
    if not text or not text.strip():
        return fallback

    cleaned = _INVALID_CHARS_RE.sub("", text)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    cleaned = _TRAILING_DOTS_SPACES_RE.sub("", cleaned)

    if not cleaned:
        return fallback

    if cleaned.upper() in _RESERVED_WINDOWS_NAMES:
        cleaned = f"_{cleaned}"

    if len(cleaned) > MAX_COMPONENT_LENGTH:
        cleaned = cleaned[:MAX_COMPONENT_LENGTH].rstrip()

    return cleaned or fallback


def _kurz_betreff(betreff: str | None, max_woerter: int = 6) -> str:
    if not betreff:
        return "Dokument"
    woerter = betreff.split()[:max_woerter]
    return " ".join(woerter)


def build_target_path(
    zielordner: str | Path,
    extraktion: dict,
    original_extension: str,
) -> Path:
    """Zielpfad ohne Prüfung auf Namenskollisionen.

    "ablage_jahr" ersetzt das Jahr aus dem Datum.
    """
    zielordner = Path(zielordner)

    datum = extraktion.get("datum")
    ablage_jahr = (extraktion.get("ablage_jahr") or "").strip()
    if ablage_jahr:
        jahr = sanitize_filename_component(ablage_jahr, fallback="Unbekanntes_Jahr")
    elif datum and len(datum) >= 4 and datum[:4].isdigit():
        jahr = datum[:4]
    else:
        jahr = "Unbekanntes_Jahr"

    absender = sanitize_filename_component(extraktion.get("absender"), fallback="Unbekannter_Absender")
    datum_praefix = sanitize_filename_component(datum or "Unbekanntes_Datum")
    betreff = sanitize_filename_component(_kurz_betreff(extraktion.get("betreff")), fallback="Dokument")

    ext = original_extension if original_extension.startswith(".") else f".{original_extension}"
    ext = ext.lower()

    dateiname = f"{datum_praefix}_{absender}_{betreff}{ext}"
    # Gesamtlänge des Dateinamens zusätzlich begrenzen (Windows MAX_PATH-Reserve)
    if len(dateiname) > 180:
        overflow = len(dateiname) - 180
        betreff = betreff[: max(len(betreff) - overflow, 1)].rstrip()
        dateiname = f"{datum_praefix}_{absender}_{betreff}{ext}"

    return zielordner / absender / jahr / dateiname


def resolve_collision(target_path: Path) -> Path:
    """Hängt bei Namenskollision _2, _3, ... an, statt zu überschreiben."""
    if not target_path.exists():
        return target_path

    stem, suffix = target_path.stem, target_path.suffix
    counter = 2
    while True:
        candidate = target_path.with_name(f"{stem}_{counter}{suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


def file_ablegen(quelle: str | Path, zielordner: str | Path, extraktion: dict) -> Path:
    """Verschiebt eine bestätigte Datei in den Zielordner, ohne zu überschreiben."""
    quelle = Path(quelle)
    if not quelle.is_file():
        raise StorageError(f"Quelldatei nicht gefunden: {quelle}")

    wunsch_pfad = build_target_path(zielordner, extraktion, quelle.suffix)
    ziel_pfad = resolve_collision(wunsch_pfad)

    try:
        ziel_pfad.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(quelle), str(ziel_pfad))
    except OSError as e:
        raise StorageError(f"Datei konnte nicht abgelegt werden ({quelle} -> {ziel_pfad}): {e}") from e

    logger.info("Datei abgelegt: %s -> %s", quelle, ziel_pfad)
    return ziel_pfad


def dateigruppe_ablegen(
    quelldateien: list[str | Path], zielordner: str | Path, extraktion: dict
) -> list[Path]:
    """Legt mehrere Seiten unter einem Namen mit _S1, _S2 ab."""
    if len(quelldateien) == 1:
        return [file_ablegen(quelldateien[0], zielordner, extraktion)]

    ergebnisse: list[Path] = []
    for i, quelle in enumerate(quelldateien, start=1):
        quelle = Path(quelle)
        if not quelle.is_file():
            raise StorageError(f"Quelldatei nicht gefunden: {quelle}")

        wunsch_pfad = build_target_path(zielordner, extraktion, quelle.suffix)
        wunsch_pfad = wunsch_pfad.with_name(f"{wunsch_pfad.stem}_S{i}{wunsch_pfad.suffix}")
        ziel_pfad = resolve_collision(wunsch_pfad)

        try:
            ziel_pfad.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(quelle), str(ziel_pfad))
        except OSError as e:
            raise StorageError(f"Datei konnte nicht abgelegt werden ({quelle} -> {ziel_pfad}): {e}") from e

        logger.info("Datei (Seite %s) abgelegt: %s -> %s", i, quelle, ziel_pfad)
        ergebnisse.append(ziel_pfad)

    return ergebnisse


def ablage_zurueck_in_eingang(
    zielpfade: list[str | Path],
    originalnamen: list[str],
    eingangsordner: str | Path,
    zielordner: str | Path | None = None,
) -> list[Path]:
    """Legt Dateien unter altem Namen zurück in den Eingang.

    Alles oder nichts. Leere Ordner im Zielordner werden danach entfernt.
    """
    zielpfade = [Path(p) for p in zielpfade]
    if len(zielpfade) != len(originalnamen):
        raise StorageError("Anzahl der Dateien und ursprünglichen Namen passt nicht zusammen.")
    fehlend = [p.name for p in zielpfade if not p.is_file()]
    if fehlend:
        raise StorageError("Nicht mehr am Ablageort gefunden (verschoben oder gelöscht?): " + ", ".join(fehlend))

    eingang = Path(eingangsordner)
    verschoben: list[tuple[Path, Path]] = []  # (alter Ablageort, neuer Platz im Eingang)
    try:
        eingang.mkdir(parents=True, exist_ok=True)
        for ziel, name in zip(zielpfade, originalnamen):
            zurueck = resolve_collision(eingang / Path(name).name)
            shutil.move(str(ziel), str(zurueck))
            verschoben.append((ziel, zurueck))
    except OSError as e:
        for alt, neu in reversed(verschoben):
            try:
                shutil.move(str(neu), str(alt))
            except OSError:
                logger.error("Rückgängig-Rollback fehlgeschlagen: %s konnte nicht nach %s zurück", neu, alt)
        raise StorageError(f"Ablage konnte nicht rückgängig gemacht werden: {e}") from e

    if zielordner is not None:
        leere_ordner_aufraeumen([alt.parent for alt, _ in verschoben], Path(zielordner))

    logger.info("Ablage rückgängig gemacht: %s", [str(neu) for _, neu in verschoben])
    return [neu for _, neu in verschoben]


def leere_ordner_aufraeumen(ordner: list[Path], wurzel: Path) -> None:
    """Entfernt leere Ordner (und leere Elternordner) unterhalb von `wurzel` -
    nie `wurzel` selbst und nie etwas außerhalb davon."""
    wurzel = wurzel.resolve()
    for start in set(ordner):
        aktuell = start.resolve()
        while aktuell != wurzel and wurzel in aktuell.parents:
            try:
                aktuell.rmdir()  # nur leere Ordner
            except OSError:
                break
            aktuell = aktuell.parent


def in_papierkorb(pfade: list[str | Path]) -> None:
    """In den Papierkorb, alles oder nichts.

    Auf Laufwerken ohne Papierkorb wird nichts gelöscht, Windows würde endgültig
    löschen.
    """
    import sys

    if sys.platform != "win32":
        raise StorageError("Der Papierkorb steht nur unter Windows zur Verfügung.")
    import ctypes
    from ctypes import wintypes

    dateien = [Path(p).resolve() for p in pfade]
    fehlend = [p.name for p in dateien if not p.is_file()]
    if fehlend:
        raise StorageError("Datei nicht gefunden: " + ", ".join(fehlend))
    DRIVE_FIXED = 3
    for p in dateien:
        if ctypes.windll.kernel32.GetDriveTypeW(p.anchor) != DRIVE_FIXED:
            raise StorageError(
                f"Auf dem Laufwerk von '{p.name}' gibt es keinen Papierkorb - die Datei wurde nicht gelöscht."
            )

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
            ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    von = "\0".join(str(p) for p in dateien) + "\0\0"
    puffer = ctypes.create_unicode_buffer(von, len(von))  # eingebettete NULs bleiben erhalten
    op = SHFILEOPSTRUCTW(
        None, FO_DELETE, ctypes.cast(puffer, ctypes.c_void_p), None,
        FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI, False, None, None,
    )
    ergebnis = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if ergebnis != 0 or op.fAnyOperationsAborted:
        raise StorageError(f"Die Datei(en) konnten nicht in den Papierkorb gelegt werden (Code {ergebnis}).")
    logger.info("In den Papierkorb gelegt: %s", [str(p) for p in dateien])


AEHNLICHKEITS_SCHWELLE = 0.75


def finde_aehnlichen_ordner(zielordner: str | Path, absender: str) -> str | None:
    """Ähnlich benannter Absender-Ordner, damit nicht für jede Schreibweise ein neuer
    entsteht. None, wenn es keinen gibt oder der Name exakt existiert.
    """
    zielordner = Path(zielordner)
    if not zielordner.is_dir():
        return None

    ziel_name = sanitize_filename_component(absender, fallback="Unbekannter_Absender")
    ziel_norm = " ".join(ziel_name.casefold().split())

    bester_treffer: tuple[float, str] | None = None
    for kandidat in zielordner.iterdir():
        if not kandidat.is_dir():
            continue
        if kandidat.name == ziel_name:
            return None  # existiert schon genau so

        kandidat_norm = " ".join(kandidat.name.casefold().split())
        enthalten = ziel_norm in kandidat_norm or kandidat_norm in ziel_norm
        ratio = difflib.SequenceMatcher(None, ziel_norm, kandidat_norm).ratio()
        if enthalten or ratio >= AEHNLICHKEITS_SCHWELLE:
            score = max(ratio, 0.9) if enthalten else ratio
            if bester_treffer is None or score > bester_treffer[0]:
                bester_treffer = (score, kandidat.name)

    return bester_treffer[1] if bester_treffer else None


def _naechster_freier_basisname(ziel_ordner: Path, basis: str, suffixe: list[str], ext: str) -> str:
    """Freier Basisname für alle Seiten zugleich, damit sie zusammenbleiben."""
    kandidat = basis
    counter = 1
    while any((ziel_ordner / f"{kandidat}{suf}{ext}").exists() for suf in suffixe):
        counter += 1
        kandidat = f"{basis}_{counter}"
    return kandidat


def _verschiebe_und_loese_kollisionen(quell_ordner: Path, ziel_ordner: Path) -> list[tuple[Path, Path]]:
    """Verschiebt alle Dateien eines Ordners, Seiten eines Dokuments bleiben beisammen."""
    ziel_ordner.mkdir(parents=True, exist_ok=True)
    verschoben: list[tuple[Path, Path]] = []

    dateien = [p for p in quell_ordner.iterdir() if p.is_file()]
    gruppen: dict[str, list[Path]] = {}
    for datei in dateien:
        m = SEITEN_SUFFIX_RE.match(datei.stem)
        basis = m.group(1) if m else datei.stem
        gruppen.setdefault(f"{basis}{datei.suffix}", []).append(datei)

    for gruppen_dateien in gruppen.values():
        gruppen_dateien.sort()
        beispiel = gruppen_dateien[0]
        m = SEITEN_SUFFIX_RE.match(beispiel.stem)
        alte_basis = m.group(1) if m else beispiel.stem
        suffixe = [
            (SEITEN_SUFFIX_RE.match(d.stem).group(0)[len(alte_basis):] if SEITEN_SUFFIX_RE.match(d.stem) else "")
            for d in gruppen_dateien
        ]
        neue_basis = _naechster_freier_basisname(ziel_ordner, alte_basis, suffixe, beispiel.suffix)

        for datei, suffix in zip(gruppen_dateien, suffixe):
            neuer_pfad = ziel_ordner / f"{neue_basis}{suffix}{datei.suffix}"
            try:
                shutil.move(str(datei), str(neuer_pfad))
            except OSError as e:
                raise StorageError(f"Datei konnte nicht verschoben werden ({datei} -> {neuer_pfad}): {e}") from e
            verschoben.append((datei, neuer_pfad))

    return verschoben


def _absender_in_dateinamen_ersetzen(ordner: Path, alter_absender: str, neuer_absender: str) -> dict[Path, Path]:
    """Ersetzt den Absender im Dateinamen, nur beim ersten Vorkommen (steht direkt
    nach dem Datum). Liefert {neuer Pfad: alter Pfad}.
    """
    umbenannt: dict[Path, Path] = {}
    if alter_absender == neuer_absender:
        return umbenannt
    for datei in ordner.iterdir():
        if not datei.is_file() or alter_absender not in datei.stem:
            continue
        neuer_stem = datei.stem.replace(alter_absender, neuer_absender, 1)
        neuer_pfad = datei.with_name(f"{neuer_stem}{datei.suffix}")
        if neuer_pfad == datei or neuer_pfad.exists():
            continue  # Kollision im Quellordner selbst, so lassen,
            # wird beim anschließenden Verschieben ohnehin kollisionssicher gehandhabt
        try:
            datei.rename(neuer_pfad)
            umbenannt[neuer_pfad] = datei
        except OSError as e:
            logger.warning("Absender im Dateinamen konnte nicht angepasst werden (%s): %s", datei, e)
    return umbenannt


def ordner_umbenennen_oder_zusammenfuehren(
    zielordner: str | Path, quell_absender_liste: list[str], neuer_absender: str
) -> list[tuple[Path, Path]]:
    """Benennt Absender-Ordner um oder führt sie über alle Jahre zusammen.

    Liefert je Datei (alter Pfad, neuer Pfad).
    """
    ziel_name = sanitize_filename_component(neuer_absender, fallback="Unbekannter_Absender")
    ziel_ordner = Path(zielordner) / ziel_name

    verschoben: list[tuple[Path, Path]] = []
    for quell_absender in quell_absender_liste:
        quell_ordner = Path(zielordner) / quell_absender
        if not quell_ordner.is_dir() or quell_ordner.resolve() == ziel_ordner.resolve():
            continue

        for jahr_ordner in sorted(p for p in quell_ordner.iterdir() if p.is_dir()):
            bisher = _absender_in_dateinamen_ersetzen(jahr_ordner, quell_absender, ziel_name)
            verschoben.extend(
                (bisher.get(alt, alt), neu)
                for alt, neu in _verschiebe_und_loese_kollisionen(jahr_ordner, ziel_ordner / jahr_ordner.name)
            )
            try:
                jahr_ordner.rmdir()
            except OSError:
                pass  # nicht leer, bleibt stehen

        try:
            quell_ordner.rmdir()
        except OSError:
            pass  # nicht leer, bleibt stehen

    logger.info("%s Datei(en) aus %s nach '%s' zusammengeführt", len(verschoben), quell_absender_liste, ziel_name)
    return verschoben


def dokument_seitenpfade(hauptpfad: str | Path, anzahl_seiten: int) -> list[Path] | None:
    """Alle Seiten eines Dokuments, ausgehend vom Pfad der ersten.

    None, wenn das Namensmuster nicht passt oder eine Seite fehlt.
    """
    hauptpfad = Path(hauptpfad)
    if anzahl_seiten < 1:
        return None
    if anzahl_seiten == 1:
        return [hauptpfad] if hauptpfad.is_file() else None

    m = SEITEN_SUFFIX_RE.match(hauptpfad.stem)
    if not m:
        return None
    basis = m.group(1)
    pfade = [hauptpfad.with_name(f"{basis}_S{i}{hauptpfad.suffix}") for i in range(1, anzahl_seiten + 1)]
    return pfade if all(p.is_file() for p in pfade) else None
