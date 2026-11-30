"""SQLite-Datenbank für Dokumente und Fristen.

Ein Dokument kann aus mehreren Dateien bestehen. Fristen stehen in einer
eigenen Tabelle, damit "erledigt" und Erinnerungen davon unabhängig sind.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from app_paths import app_base_dir

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = app_base_dir() / "briefly.db"
DB_LOCK_TIMEOUT_SEKUNDEN = 30

# Nur Einträge dieser Art haben Uhrzeit und Ort.
TERMIN = "Termin"
UHRZEIT_MUSTER = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

# Volltextindex. Die Trigger halten ihn aktuell, remove_diacritics lässt
# "Muller" auch "Müller" finden.
FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS dokument_fts USING fts5(
    text, content='dokument_text', content_rowid='dokument_id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS dokument_text_ai AFTER INSERT ON dokument_text BEGIN
    INSERT INTO dokument_fts(rowid, text) VALUES (new.dokument_id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS dokument_text_ad AFTER DELETE ON dokument_text BEGIN
    INSERT INTO dokument_fts(dokument_fts, rowid, text) VALUES ('delete', old.dokument_id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS dokument_text_au AFTER UPDATE ON dokument_text BEGIN
    INSERT INTO dokument_fts(dokument_fts, rowid, text) VALUES ('delete', old.dokument_id, old.text);
    INSERT INTO dokument_fts(rowid, text) VALUES (new.dokument_id, new.text);
END;
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS dokumente (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quelldateien TEXT NOT NULL,      -- JSON-Liste der ursprünglichen Dateipfade
    zielpfad TEXT NOT NULL,          -- abgelegter Pfad im Zielordner
    absender TEXT,
    empfaenger TEXT,
    datum TEXT,
    betreff TEXT,
    kategorie TEXT,
    kurzzusammenfassung TEXT,
    konfidenz REAL,
    provider TEXT,                   -- 'ollama' oder 'anthropic'
    datei_hash TEXT,                 -- SHA-256 der ersten Quelldatei, für Duplikat-Erkennung
    erstellt_am TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fristen (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dokument_id INTEGER REFERENCES dokumente(id) ON DELETE CASCADE,
    dateipfad TEXT NOT NULL,
    absender TEXT,
    frist_datum TEXT NOT NULL,
    frist_art TEXT,
    erledigt INTEGER NOT NULL DEFAULT 0,
    erinnerung_gesendet_am TEXT,
    erstellt_am TEXT NOT NULL,
    uhrzeit TEXT,                    -- nur Termine: "HH:MM"
    ort TEXT                         -- nur Termine
);

-- Vom Nutzer als "kein Duplikat" bestätigte Gruppen (siehe duplikate.py) - bleiben
-- bei weiteren Analysen ausgeblendet, solange sich die Gruppe nicht ändert.
CREATE TABLE IF NOT EXISTS duplikat_ausnahmen (
    gruppe_key TEXT PRIMARY KEY,
    erstellt_am TEXT NOT NULL
);

-- Erkannter Volltext je Dokument (Quelle: PDF-Textebene oder Windows-Texterkennung),
-- Grundlage der Volltextsuche (siehe volltext.py). Verschwindet mit dem Dokument.
CREATE TABLE IF NOT EXISTS dokument_text (
    dokument_id INTEGER PRIMARY KEY REFERENCES dokumente(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    quelle TEXT NOT NULL,
    erfasst_am TEXT NOT NULL
);

-- Was zuletzt an einen externen Dienst (z. B. iCloud) übertragen wurde - nur um
-- unveränderte Fristen nicht erneut zu senden (siehe handy_sync.py).
CREATE TABLE IF NOT EXISTS sync_status (
    ziel TEXT NOT NULL,
    frist_id INTEGER NOT NULL,
    pruefsumme TEXT NOT NULL,
    stand TEXT NOT NULL,
    PRIMARY KEY (ziel, frist_id)
);

CREATE TABLE IF NOT EXISTS meta (
    schluessel TEXT PRIMARY KEY,
    wert TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_fristen_datum ON fristen(frist_datum);
CREATE INDEX IF NOT EXISTS idx_fristen_erledigt ON fristen(erledigt);
"""

# Nur diese Spalten dürfen per update geändert werden, die SQL wird zusammengesetzt.
DOKUMENT_EDITIERBARE_FELDER = frozenset({
    "absender", "empfaenger", "datum", "betreff", "kategorie", "kurzzusammenfassung", "zielpfad",
})
FRIST_EDITIERBARE_FELDER = frozenset({"absender", "dateipfad", "frist_datum", "frist_art", "uhrzeit", "ort"})


@dataclass
class Dokument:
    id: int
    quelldateien: list[str]
    zielpfad: str
    absender: str | None
    empfaenger: str | None
    datum: str | None
    betreff: str | None
    kategorie: str | None
    kurzzusammenfassung: str | None
    konfidenz: float | None
    provider: str | None
    datei_hash: str | None
    erstellt_am: str


@dataclass
class Frist:
    id: int
    dokument_id: int | None
    dateipfad: str
    absender: str | None
    frist_datum: str
    frist_art: str | None
    erledigt: bool
    erinnerung_gesendet_am: str | None
    erstellt_am: str
    outlook_item_id: str | None = None
    uhrzeit: str | None = None
    ort: str | None = None

    @property
    def ist_termin(self) -> bool:
        return self.frist_art == TERMIN


def _row_to_dokument(row: sqlite3.Row) -> Dokument:
    return Dokument(
        id=row["id"],
        quelldateien=json.loads(row["quelldateien"]),
        zielpfad=row["zielpfad"],
        absender=row["absender"],
        empfaenger=row["empfaenger"],
        datum=row["datum"],
        betreff=row["betreff"],
        kategorie=row["kategorie"],
        kurzzusammenfassung=row["kurzzusammenfassung"],
        konfidenz=row["konfidenz"],
        provider=row["provider"],
        datei_hash=row["datei_hash"],
        erstellt_am=row["erstellt_am"],
    )


def _row_to_frist(row: sqlite3.Row) -> Frist:
    spalten = row.keys()
    return Frist(
        id=row["id"],
        dokument_id=row["dokument_id"],
        dateipfad=row["dateipfad"],
        absender=row["absender"],
        frist_datum=row["frist_datum"],
        frist_art=row["frist_art"],
        erledigt=bool(row["erledigt"]),
        erinnerung_gesendet_am=row["erinnerung_gesendet_am"],
        erstellt_am=row["erstellt_am"],
        # Die Spalte fehlt, solange die Migration noch nicht gelaufen ist.
        outlook_item_id=row["outlook_item_id"] if "outlook_item_id" in spalten else None,
        uhrzeit=row["uhrzeit"] if "uhrzeit" in spalten else None,
        ort=row["ort"] if "ort" in spalten else None,
    )


def _schreibvarianten(wort: str) -> set[str]:
    """Das Suchwort und seine deutschen Alternativschreibweisen passend zum
    Index (dort sind ä/ö/ü zu a/o/u gefaltet, ß bleibt ß)."""
    w = wort.lower().replace('"', "")
    gefaltet = w.replace("ae", "a").replace("oe", "o").replace("ue", "u")
    return {w, gefaltet, w.replace("ss", "ß"), gefaltet.replace("ss", "ß")} - {""}


class Database:
    """Zugriff auf die SQLite-Datei."""

    def __init__(self, db_path: str | Path | None = None):
        # Erst hier lesen, damit Tests DEFAULT_DB_PATH ersetzen können.
        self.db_path = Path(db_path if db_path is not None else DEFAULT_DB_PATH)
        self.fts_verfuegbar = False
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        # Mehrere Threads schreiben, deshalb 30 s statt 5 s auf die Sperre warten.
        conn = sqlite3.connect(self.db_path, timeout=DB_LOCK_TIMEOUT_SEKUNDEN)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA synchronous = NORMAL")  # mit WAL sicher und deutlich schneller
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            # WAL, damit Lesen nicht auf schreibende Threads wartet.
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            try:
                conn.executescript(FTS_SCHEMA)
                self.fts_verfuegbar = True
            except sqlite3.OperationalError as e:  # SQLite ohne FTS5: Suche fällt auf LIKE zurück
                logger.warning("FTS5 nicht verfügbar, Volltextsuche nutzt den langsameren Fallback: %s", e)
                self.fts_verfuegbar = False
            # Ältere Datenbanken haben die Spalte noch nicht. Der Index kommt deshalb erst
            # hier und steht nicht in SCHEMA.
            spalten = {row["name"] for row in conn.execute("PRAGMA table_info(dokumente)")}
            if "datei_hash" not in spalten:
                conn.execute("ALTER TABLE dokumente ADD COLUMN datei_hash TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_dokumente_hash ON dokumente(datei_hash)")

            # Outlook-EntryID je Frist, damit Termine aktualisiert statt doppelt angelegt werden.
            frist_spalten = {row["name"] for row in conn.execute("PRAGMA table_info(fristen)")}
            if "outlook_item_id" not in frist_spalten:
                conn.execute("ALTER TABLE fristen ADD COLUMN outlook_item_id TEXT")
            # Migration für Datenbanken von vor den Terminen
            for spalte in ("uhrzeit", "ort"):
                if spalte not in frist_spalten:
                    conn.execute(f"ALTER TABLE fristen ADD COLUMN {spalte} TEXT")
            conn.commit()

    @contextmanager
    def _cursor(self) -> Iterator[sqlite3.Cursor]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            yield cur
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # --- Dokumente -----------------------------------------------------

    def add_dokument(
        self,
        quelldateien: list[str],
        zielpfad: str,
        extraktion: dict[str, Any],
        provider: str,
        datei_hash: str | None = None,
    ) -> int:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO dokumente
                   (quelldateien, zielpfad, absender, empfaenger, datum, betreff,
                    kategorie, kurzzusammenfassung, konfidenz, provider, datei_hash, erstellt_am)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    json.dumps(quelldateien, ensure_ascii=False),
                    zielpfad,
                    extraktion.get("absender"),
                    extraktion.get("empfaenger"),
                    extraktion.get("datum"),
                    extraktion.get("betreff"),
                    extraktion.get("kategorie"),
                    extraktion.get("kurzzusammenfassung"),
                    extraktion.get("konfidenz"),
                    provider,
                    datei_hash,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            dokument_id = cur.lastrowid

        if extraktion.get("hat_frist") and extraktion.get("frist_datum"):
            self.add_frist(
                dokument_id=dokument_id,
                dateipfad=zielpfad,
                absender=extraktion.get("absender"),
                frist_datum=extraktion["frist_datum"],
                frist_art=extraktion.get("frist_art"),
                uhrzeit=extraktion.get("termin_uhrzeit"),
                ort=extraktion.get("termin_ort"),
            )

        logger.info("Dokument #%s gespeichert: %s", dokument_id, zielpfad)
        return dokument_id

    def get_dokument(self, dokument_id: int) -> Dokument | None:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM dokumente WHERE id = ?", (dokument_id,))
            row = cur.fetchone()
            return _row_to_dokument(row) if row else None

    def alle_dokumente(self) -> list[Dokument]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM dokumente ORDER BY erstellt_am DESC")
            return [_row_to_dokument(r) for r in cur.fetchall()]

    def finde_dokument_nach_hash(self, datei_hash: str) -> Dokument | None:
        """Dokument mit bytegleicher Datei."""
        with self._cursor() as cur:
            cur.execute(
                "SELECT * FROM dokumente WHERE datei_hash = ? ORDER BY erstellt_am DESC LIMIT 1", (datei_hash,)
            )
            row = cur.fetchone()
            return _row_to_dokument(row) if row else None

    def finde_dokument_nach_zielpfad(self, zielpfad: str) -> Dokument | None:
        """Dokument zu einem Ablagepfad."""
        with self._cursor() as cur:
            cur.execute("SELECT * FROM dokumente WHERE zielpfad = ? LIMIT 1", (zielpfad,))
            row = cur.fetchone()
            return _row_to_dokument(row) if row else None

    def finde_dokument_nach_inhalt(
        self, absender: str | None, datum: str | None, betreff: str | None
    ) -> Dokument | None:
        """Dokument mit gleichem Absender, Datum und Betreff.

        Findet erneut fotografierte Briefe, bei denen der Datei-Hash nie passt.
        """
        if not absender or not datum or not betreff:
            return None  # zu unspezifisch für einen sinnvollen Vergleich
        with self._cursor() as cur:
            cur.execute(
                """SELECT * FROM dokumente
                   WHERE LOWER(absender) = LOWER(?) AND datum = ? AND LOWER(betreff) = LOWER(?)
                   ORDER BY erstellt_am DESC LIMIT 1""",
                (absender, datum, betreff),
            )
            row = cur.fetchone()
            return _row_to_dokument(row) if row else None

    def delete_dokument(self, dokument_id: int) -> None:
        """Entfernt ein Dokument samt Fristen. Dateien bleiben liegen."""
        with self._cursor() as cur:
            cur.execute("DELETE FROM dokumente WHERE id = ?", (dokument_id,))
        logger.info("Dokument #%s aus der Datenbank entfernt", dokument_id)

    def update_dokument(self, dokument_id: int, felder: dict[str, Any]) -> None:
        """Korrigiert Angaben eines abgelegten Dokuments."""
        updates = {k: v for k, v in felder.items() if k in DOKUMENT_EDITIERBARE_FELDER}
        if not updates:
            return
        setzungen = ", ".join(f"{k} = ?" for k in updates)
        with self._cursor() as cur:
            cur.execute(f"UPDATE dokumente SET {setzungen} WHERE id = ?", (*updates.values(), dokument_id))
        logger.info("Dokument #%s aktualisiert: %s", dokument_id, sorted(updates))

    def aktualisiere_pfad_und_absender(self, alter_pfad: str, neuer_pfad: str, neuer_absender: str) -> None:
        """Zieht den gespeicherten Pfad nach, wenn eine Datei verschoben oder umbenannt wurde."""
        with self._cursor() as cur:
            cur.execute(
                "UPDATE dokumente SET zielpfad = ?, absender = ? WHERE zielpfad = ?",
                (neuer_pfad, neuer_absender, alter_pfad),
            )
            cur.execute(
                "UPDATE fristen SET dateipfad = ?, absender = ? WHERE dateipfad = ?",
                (neuer_pfad, neuer_absender, alter_pfad),
            )

    def fristen_fuer_dokument(self, dokument_id: int) -> list[Frist]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM fristen WHERE dokument_id = ?", (dokument_id,))
            return [_row_to_frist(r) for r in cur.fetchall()]

    # --- Fristen ---------------------------------------------------------

    def add_frist(
        self,
        dateipfad: str,
        frist_datum: str,
        dokument_id: int | None = None,
        absender: str | None = None,
        frist_art: str | None = None,
        uhrzeit: str | None = None,
        ort: str | None = None,
    ) -> int:
        if frist_art != TERMIN:
            uhrzeit = ort = None
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO fristen
                   (dokument_id, dateipfad, absender, frist_datum, frist_art, erledigt, erstellt_am, uhrzeit, ort)
                   VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)""",
                (
                    dokument_id,
                    dateipfad,
                    absender,
                    frist_datum,
                    frist_art,
                    datetime.now().isoformat(timespec="seconds"),
                    uhrzeit,
                    ort,
                ),
            )
            frist_id = cur.lastrowid
        logger.info("Frist #%s angelegt: %s am %s", frist_id, frist_art, frist_datum)
        return frist_id

    def alle_fristen(self, nur_offene: bool = False) -> list[Frist]:
        query = "SELECT * FROM fristen"
        if nur_offene:
            query += " WHERE erledigt = 0"
        query += " ORDER BY frist_datum ASC, uhrzeit ASC"
        with self._cursor() as cur:
            cur.execute(query)
            return [_row_to_frist(r) for r in cur.fetchall()]

    def faellige_fristen(
        self, innerhalb_tage: int = 7, ab: date | None = None, inkl_abgelaufene: bool = True
    ) -> list[Frist]:
        """Offene Fristen der nächsten `innerhalb_tage` Tage, wahlweise ohne abgelaufene."""
        ab = ab or date.today()
        grenze = ab + timedelta(days=innerhalb_tage)
        untergrenze = "" if inkl_abgelaufene else ab.isoformat()
        with self._cursor() as cur:
            cur.execute(
                """SELECT * FROM fristen
                   WHERE erledigt = 0 AND frist_datum <= ? AND frist_datum >= ?
                   ORDER BY frist_datum ASC""",
                (grenze.isoformat(), untergrenze),
            )
            return [_row_to_frist(r) for r in cur.fetchall()]

    def abgelaufene_fristen(self, ab: date | None = None) -> list[Frist]:
        """Offene Fristen, deren Datum vor `ab` (Standard: heute) liegt."""
        ab = ab or date.today()
        with self._cursor() as cur:
            cur.execute(
                "SELECT * FROM fristen WHERE erledigt = 0 AND frist_datum < ? ORDER BY frist_datum ASC",
                (ab.isoformat(),),
            )
            return [_row_to_frist(r) for r in cur.fetchall()]

    def markiere_erledigt(self, frist_id: int, erledigt: bool = True) -> None:
        with self._cursor() as cur:
            cur.execute(
                "UPDATE fristen SET erledigt = ? WHERE id = ?",
                (1 if erledigt else 0, frist_id),
            )

    def markiere_erinnerung_gesendet(self, frist_id: int, wann: date | None = None) -> None:
        wann = wann or date.today()
        with self._cursor() as cur:
            cur.execute(
                "UPDATE fristen SET erinnerung_gesendet_am = ? WHERE id = ?",
                (wann.isoformat(), frist_id),
            )

    def verschiebe_frist(self, frist_id: int, dokument_id: int | None, dateipfad: str) -> None:
        """Hängt eine Frist an ein anderes Dokument (z. B. beim Zusammenführen
        von Duplikaten, damit sie nicht mit dem entfernten Dokument verschwindet)."""
        with self._cursor() as cur:
            cur.execute(
                "UPDATE fristen SET dokument_id = ?, dateipfad = ? WHERE id = ?", (dokument_id, dateipfad, frist_id)
            )

    # --- Volltext ------------------------------------------------------------

    def speichere_dokument_text(self, dokument_id: int, text: str, quelle: str) -> None:
        """Speichert/ersetzt den erkannten Text eines Dokuments (auch leer: Dann wurde
        nichts erkannt, und es wird nicht erneut versucht)."""
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO dokument_text (dokument_id, text, quelle, erfasst_am) VALUES (?, ?, ?, ?)
                   ON CONFLICT(dokument_id) DO UPDATE SET text = excluded.text, quelle = excluded.quelle,
                   erfasst_am = excluded.erfasst_am""",
                (dokument_id, text, quelle, datetime.now().isoformat(timespec="seconds")),
            )

    def dokument_text(self, dokument_id: int) -> str | None:
        with self._cursor() as cur:
            cur.execute("SELECT text FROM dokument_text WHERE dokument_id = ?", (dokument_id,))
            row = cur.fetchone()
            return row[0] if row else None

    def dokumente_ohne_text(self) -> list[Dokument]:
        with self._cursor() as cur:
            cur.execute(
                """SELECT d.* FROM dokumente d LEFT JOIN dokument_text t ON t.dokument_id = d.id
                   WHERE t.dokument_id IS NULL ORDER BY d.id"""
            )
            return [_row_to_dokument(r) for r in cur.fetchall()]

    def anzahl_dokumente_mit_text(self) -> int:
        with self._cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM dokument_text WHERE text != ''")
            return cur.fetchone()[0]

    def loesche_alle_dokument_texte(self) -> None:
        with self._cursor() as cur:
            cur.execute("DELETE FROM dokument_text")

    def suche_volltext(self, suchtext: str, limit: int = 300) -> list[tuple[int, str]]:
        """Sucht Dokumente, die alle Wörter enthalten (auch als Wortanfang).

        Liefert [(dokument_id, Textausschnitt)], beste Treffer zuerst. "ue" und "ss"
        finden auch "ü" und "ß".
        """
        woerter = re.findall(r"\w+", suchtext, re.UNICODE)
        if not woerter:
            return []
        if not self.fts_verfuegbar:
            return self._suche_volltext_fallback(woerter, limit)
        ausdruck = " AND ".join(
            "(" + " OR ".join(f'"{v}"*' for v in sorted(_schreibvarianten(w))) + ")" for w in woerter
        )
        with self._cursor() as cur:
            try:
                cur.execute(
                    """SELECT rowid, snippet(dokument_fts, 0, '[', ']', ' … ', 14) FROM dokument_fts
                       WHERE dokument_fts MATCH ? ORDER BY rank LIMIT ?""",
                    (ausdruck, limit),
                )
                return [(r[0], r[1]) for r in cur.fetchall()]
            except sqlite3.OperationalError as e:
                logger.warning("Volltextsuche fehlgeschlagen (%s): %s", ausdruck, e)
                return []

    def _suche_volltext_fallback(self, woerter: list[str], limit: int) -> list[tuple[int, str]]:
        bedingung = " AND ".join("LOWER(text) LIKE ?" for _ in woerter)
        with self._cursor() as cur:
            cur.execute(
                f"SELECT dokument_id, text FROM dokument_text WHERE {bedingung} LIMIT ?",
                [f"%{w.lower()}%" for w in woerter] + [limit],
            )
            ergebnis = []
            for dokument_id, text in cur.fetchall():
                pos = text.lower().find(woerter[0].lower())
                ergebnis.append((dokument_id, ("… " + text[max(0, pos - 40):pos + 80] + " …").replace("\n", " ")))
            return ergebnis

    # --- Abgleich mit externen Diensten -------------------------------------

    def installations_id(self) -> str:
        """Zufällige, feste Kennung der Datenbank. Sie trennt die eigenen
        Kalendereinträge von denen anderer Briefly-Installationen."""
        with self._cursor() as cur:
            cur.execute("INSERT OR IGNORE INTO meta (schluessel, wert) VALUES ('installation_id', ?)",
                        (uuid.uuid4().hex[:12],))
            cur.execute("SELECT wert FROM meta WHERE schluessel = 'installation_id'")
            return cur.fetchone()[0]

    def sync_staende(self, ziel: str) -> dict[int, str]:
        with self._cursor() as cur:
            cur.execute("SELECT frist_id, pruefsumme FROM sync_status WHERE ziel = ?", (ziel,))
            return {r[0]: r[1] for r in cur.fetchall()}

    def setze_sync_stand(self, ziel: str, frist_id: int, pruefsumme: str) -> None:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO sync_status (ziel, frist_id, pruefsumme, stand) VALUES (?, ?, ?, ?)
                   ON CONFLICT(ziel, frist_id) DO UPDATE SET pruefsumme = excluded.pruefsumme, stand = excluded.stand""",
                (ziel, frist_id, pruefsumme, datetime.now().isoformat(timespec="seconds")),
            )

    def loesche_sync_stand(self, ziel: str, frist_id: int | None = None) -> None:
        """Vergisst den Übertragungsstand einer Frist (ohne frist_id: aller Fristen)."""
        with self._cursor() as cur:
            if frist_id is None:
                cur.execute("DELETE FROM sync_status WHERE ziel = ?", (ziel,))
            else:
                cur.execute("DELETE FROM sync_status WHERE ziel = ? AND frist_id = ?", (ziel, frist_id))

    # --- Duplikat-Ausnahmen --------------------------------------------------

    def duplikat_ausnahmen(self) -> set[str]:
        with self._cursor() as cur:
            cur.execute("SELECT gruppe_key FROM duplikat_ausnahmen")
            return {r[0] for r in cur.fetchall()}

    def add_duplikat_ausnahme(self, gruppe_key: str) -> None:
        with self._cursor() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO duplikat_ausnahmen (gruppe_key, erstellt_am) VALUES (?, ?)",
                (gruppe_key, datetime.now().isoformat(timespec="seconds")),
            )

    def loesche_duplikat_ausnahmen(self) -> None:
        with self._cursor() as cur:
            cur.execute("DELETE FROM duplikat_ausnahmen")

    def update_frist(self, frist_id: int, felder: dict[str, Any]) -> None:
        """Hält eine Frist mit nachträglich korrigierten Dokument-Metadaten
        (Absender, Dateipfad nach Umbenennung) synchron."""
        updates = {k: v for k, v in felder.items() if k in FRIST_EDITIERBARE_FELDER}
        if not updates:
            return
        setzungen = ", ".join(f"{k} = ?" for k in updates)
        with self._cursor() as cur:
            cur.execute(f"UPDATE fristen SET {setzungen} WHERE id = ?", (*updates.values(), frist_id))

    def frist(self, frist_id: int) -> Frist | None:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM fristen WHERE id = ?", (frist_id,))
            row = cur.fetchone()
            return _row_to_frist(row) if row else None

    def setze_outlook_item_id(self, frist_id: int, outlook_item_id: str | None) -> None:
        """Speichert oder löscht die Outlook-EntryID einer Frist."""
        with self._cursor() as cur:
            cur.execute(
                "UPDATE fristen SET outlook_item_id = ? WHERE id = ?", (outlook_item_id, frist_id)
            )
