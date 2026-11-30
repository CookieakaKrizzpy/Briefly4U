"""Sicherung der Datenbank. Die Dokumente selbst liegen im Zielordner und gehören
nicht dazu.

Genutzt wird die Backup-API von SQLite, das geht auch bei laufender App.
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import date, datetime
from pathlib import Path

import database
from app_settings import AppSettings

logger = logging.getLogger(__name__)

BACKUP_ORDNER_NAME = "backups"
TAEGLICH_BEHALTEN = 7
VOR_UPDATE_BEHALTEN = 3
_ERFORDERLICHE_TABELLEN = {"dokumente", "fristen"}


class SicherungsFehler(Exception):
    """Sicherung/Wiederherstellung nicht möglich."""


def _db_pfad() -> Path:
    # Zur Aufrufzeit lesen, nicht beim Import (siehe Database.__init__).
    return Path(database.DEFAULT_DB_PATH)


def backup_ordner() -> Path:
    return _db_pfad().parent / BACKUP_ORDNER_NAME


def sichern_nach(ziel: Path, db_path: Path | None = None) -> None:
    """Schreibt eine konsistente Kopie der Datenbank nach `ziel` (wird überschrieben)."""
    quelle_pfad = Path(db_path) if db_path else _db_pfad()
    if not quelle_pfad.is_file():
        raise SicherungsFehler("Es gibt noch keine Datenbank, die gesichert werden könnte.")
    ziel = Path(ziel)
    try:
        ziel.parent.mkdir(parents=True, exist_ok=True)
        if ziel.exists():
            ziel.unlink()
        quelle = sqlite3.connect(quelle_pfad)
        kopie = sqlite3.connect(ziel)
        try:
            quelle.backup(kopie)
        finally:
            kopie.close()
            quelle.close()
    except (OSError, sqlite3.Error) as e:
        raise SicherungsFehler(f"Sicherung konnte nicht geschrieben werden: {e}") from e
    logger.info("Datenbank gesichert nach %s", ziel)


def pruefe_sicherung(pfad: Path) -> None:
    """Wirft SicherungsFehler, wenn `pfad` keine intakte Briefly-Datenbank ist."""
    pfad = Path(pfad)
    if not pfad.is_file():
        raise SicherungsFehler("Die gewählte Datei existiert nicht.")
    try:
        conn = sqlite3.connect(f"{pfad.resolve().as_uri()}?mode=ro", uri=True)
        try:
            tabellen = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not _ERFORDERLICHE_TABELLEN <= tabellen:
                raise SicherungsFehler("Das ist keine Briefly-Sicherung (Tabellen für Dokumente/Fristen fehlen).")
            ergebnis = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if ergebnis != "ok":
                raise SicherungsFehler(f"Die Sicherung ist beschädigt: {ergebnis}")
        finally:
            conn.close()
    except sqlite3.DatabaseError as e:
        raise SicherungsFehler(f"Die gewählte Datei ist keine lesbare Datenbank: {e}") from e


def wiederherstellen_aus(quelle: Path, db_path: Path | None = None) -> Path | None:
    """Spielt `quelle` ein und migriert aufs aktuelle Schema. Der bisherige Stand wird
    vorher gesichert; zurück kommt sein Pfad oder None, falls es keinen gab.
    """
    pruefe_sicherung(quelle)
    ziel_pfad = Path(db_path) if db_path else _db_pfad()

    sicherheitskopie: Path | None = None
    if ziel_pfad.is_file():
        stempel = datetime.now().strftime("%Y%m%d-%H%M%S")
        sicherheitskopie = ziel_pfad.parent / BACKUP_ORDNER_NAME / f"vor-wiederherstellung-{stempel}.db"
        sichern_nach(sicherheitskopie, ziel_pfad)

    try:
        quelle_conn = sqlite3.connect(f"{Path(quelle).resolve().as_uri()}?mode=ro", uri=True)
        ziel_conn = sqlite3.connect(ziel_pfad)
        try:
            quelle_conn.backup(ziel_conn)
        finally:
            ziel_conn.close()
            quelle_conn.close()
    except (OSError, sqlite3.Error) as e:
        raise SicherungsFehler(f"Wiederherstellung fehlgeschlagen: {e}") from e

    database.Database(ziel_pfad)  # Schema-Migration älterer Sicherungen
    logger.info("Datenbank aus %s wiederhergestellt (alter Stand: %s)", quelle, sicherheitskopie)
    return sicherheitskopie


def _aelteste_entfernen(ordner: Path, muster: str, behalten: int) -> None:
    dateien = sorted(ordner.glob(muster))  # Namensreihenfolge ist Altersreihenfolge
    for alt in dateien[: max(0, len(dateien) - behalten)]:
        try:
            alt.unlink()
        except OSError as e:
            logger.warning("Alte Sicherung konnte nicht gelöscht werden (%s): %s", alt, e)


def beim_start_sichern(
    settings: AppSettings, version: str, heute: date | None = None, db_path: Path | None = None
) -> list[Path]:
    """Sicherungen beim Start: nach einem Versionswechsel und höchstens einmal am Tag.

    Muss vor Database() laufen, sonst enthält die Sicherung schon das neue Schema.
    Wirft nie. Setzt zuletzt_genutzte_version, speichern muss der Aufrufer.
    """
    db = Path(db_path) if db_path else _db_pfad()
    angelegt: list[Path] = []
    ordner = db.parent / BACKUP_ORDNER_NAME
    heute = heute or date.today()

    try:
        if db.is_file():
            alte_version = settings.zuletzt_genutzte_version
            if alte_version and alte_version != version:
                ziel = ordner / f"vor-update-{alte_version}.db"
                if not ziel.exists():
                    _versuche_sichern(ziel, db, angelegt)
                _aelteste_entfernen(ordner, "vor-update-*.db", VOR_UPDATE_BEHALTEN)

            ziel = ordner / f"auto-{heute.isoformat()}.db"
            if not ziel.exists():
                _versuche_sichern(ziel, db, angelegt)
            _aelteste_entfernen(ordner, "auto-*.db", TAEGLICH_BEHALTEN)
    except Exception:
        logger.exception("Automatische Sicherung beim Start fehlgeschlagen (Start läuft normal weiter)")

    settings.zuletzt_genutzte_version = version
    return angelegt


def _versuche_sichern(ziel: Path, db: Path, angelegt: list[Path]) -> None:
    try:
        sichern_nach(ziel, db)
        angelegt.append(ziel)
    except SicherungsFehler as e:
        logger.warning("Automatische Sicherung übersprungen: %s", e)


def letzte_sicherung() -> datetime | None:
    ordner = backup_ordner()
    if not ordner.is_dir():
        return None
    zeiten = [p.stat().st_mtime for p in ordner.glob("*.db")]
    return datetime.fromtimestamp(max(zeiten)) if zeiten else None
