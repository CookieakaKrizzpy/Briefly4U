"""Duplikate im Archiv finden und aufräumen.

- "identisch": alle Seiten sind bytegleich.
- "aehnlich": Bilder decken sich und Absender und Datum passen, also derselbe
  Brief erneut aufgenommen. Das Bild allein reicht nicht, Kontoauszüge sehen
  sich zu ähnlich.
- "inhalt": gleiche Angaben, andere Bilder, meist Folgeseiten.
"""
from __future__ import annotations

import difflib
import hashlib
import io
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from PIL import Image, ImageOps

from database import Database, Dokument, Frist
from storage import StorageError, dokument_seitenpfade, in_papierkorb

logger = logging.getLogger(__name__)

BILD_SUFFIXE = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif"}
UNTERSTUETZT = BILD_SUFFIXE | {".pdf"}
DHASH_VORFILTER = 16  # max. Hamming-Abstand (von 64 Bit), ab dem sich der teure Merkmalsvergleich lohnt
# Anteil übereinstimmender Bildmerkmale. An echten Aufnahmen gemessen: derselbe
# Brief liegt bei 0,25 bis 0,8, andere Seiten derselben Vorlage höchstens bei 0,17.
MERKMAL_SCHWELLE = 0.25
MERKMAL_SCHWELLE_DATUM_UNKLAR = 0.35  # strenger, wenn das Datum nicht bestätigt, dass es derselbe Brief ist
ABSENDER_AEHNLICHKEIT = 0.85

ProgressCb = Callable[[str, float], None]  # (Text, 0.0-1.0)


@dataclass
class Eintrag:
    schluessel: str  # "d<ID>" für ein Dokument in Briefly, "f<hash>" für eine nicht erfasste Datei
    dokument: Dokument | None
    pfade: list[Path]
    datei_hashes: tuple[str, ...]
    bild_hash: int | None
    groesse: int
    geaendert: datetime
    aufloesung: tuple[int, int] | None
    fristen: list[Frist] = field(default_factory=list)
    # Aus der Datenbank, sonst aus dem Ablagepfad abgeleitet.
    absender: str | None = None
    datum: str | None = None

    @property
    def seiten(self) -> int:
        return len(self.pfade)

    @property
    def erfasst(self) -> bool:
        return self.dokument is not None


@dataclass
class Gruppe:
    art: str  # "identisch" | "aehnlich" | "inhalt"
    eintraege: list[Eintrag]
    begruendung: str
    sicherheit: int  # 0-100, grobe Einschätzung
    behalten: str  # Schlüssel des empfohlenen Eintrags

    @property
    def key(self) -> str:
        return "|".join(sorted(e.schluessel for e in self.eintraege))


# --- Hashes --------------------------------------------------------------

_hash_cache: dict[tuple[str, int, int], str] = {}


def datei_hash(pfad: Path) -> str:
    """SHA-256, gemerkt pro (Pfad, Größe, Änderungszeit), damit ein neuer Scan
    liest unveränderte Dateien nicht noch einmal."""
    st = pfad.stat()
    cache_key = (str(pfad), st.st_size, st.st_mtime_ns)
    if cache_key not in _hash_cache:
        h = hashlib.sha256()
        with open(pfad, "rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                h.update(block)
        _hash_cache[cache_key] = h.hexdigest()
    return _hash_cache[cache_key]


def _lade_bild(pfad: Path) -> Image.Image:
    if pfad.suffix.lower() == ".pdf":
        from extraction import _pdf_erste_seite_als_png

        return Image.open(io.BytesIO(_pdf_erste_seite_als_png(pfad, dpi=60)))
    return Image.open(pfad)


def bild_hash(pfad: Path) -> tuple[int | None, tuple[int, int] | None]:
    """(64-Bit-dHash, Auflösung) der ersten Seite, (None, None) wenn nicht lesbar."""
    try:
        with _lade_bild(pfad) as img:
            img = ImageOps.exif_transpose(img)
            aufloesung = img.size
            klein = img.convert("L").resize((9, 8), Image.LANCZOS)
        px = list(klein.tobytes())
        bits = 0
        for zeile in range(8):
            for spalte in range(8):
                bits = (bits << 1) | (px[zeile * 9 + spalte] > px[zeile * 9 + spalte + 1])
        return bits, aufloesung
    except Exception as e:
        logger.info("Kein Bild-Hash für %s: %s", pfad, e)
        return None, None


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


_merkmal_cache: dict[str, tuple | None] = {}


def _merkmale(eintrag: Eintrag):
    """ORB-Merkmale der ersten Seite. Sie vertragen schiefe und anders zugeschnittene Fotos."""
    schluessel = eintrag.datei_hashes[0]
    if schluessel not in _merkmal_cache:
        try:
            import cv2
            import numpy as np

            with _lade_bild(eintrag.pfade[0]) as img:
                grau = ImageOps.exif_transpose(img).convert("L")
            grau.thumbnail((900, 900))
            kp, des = cv2.ORB_create(nfeatures=1500).detectAndCompute(np.array(grau), None)
            _merkmal_cache[schluessel] = (kp, des) if des is not None and len(kp) >= 20 else None
        except Exception as e:
            logger.info("Keine Bildmerkmale für %s: %s", eintrag.pfade[0], e)
            _merkmal_cache[schluessel] = None
    return _merkmal_cache[schluessel]


def merkmal_uebereinstimmung(a: Eintrag, b: Eintrag) -> tuple[int, float]:
    """(Anzahl, Anteil) passender Merkmale, per RANSAC auf eine gemeinsame Verzerrung geprüft."""
    ma, mb = _merkmale(a), _merkmale(b)
    if ma is None or mb is None:
        return 0, 0.0
    try:
        import cv2
        import numpy as np

        paare = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(ma[1], mb[1])
        if len(paare) < 10:
            return 0, 0.0
        quelle = np.float32([ma[0][p.queryIdx].pt for p in paare]).reshape(-1, 1, 2)
        ziel = np.float32([mb[0][p.trainIdx].pt for p in paare]).reshape(-1, 1, 2)
        _, maske = cv2.findHomography(quelle, ziel, cv2.RANSAC, 6.0)
        treffer = int(maske.sum()) if maske is not None else 0
        return treffer, treffer / min(len(ma[0]), len(mb[0]))
    except Exception as e:
        logger.info("Merkmalsvergleich fehlgeschlagen: %s", e)
        return 0, 0.0


# --- Erfassung -----------------------------------------------------------

def _dokument_pfade(dok: Dokument) -> list[Path]:
    pfade = dokument_seitenpfade(dok.zielpfad, len(dok.quelldateien))
    if pfade:
        return pfade
    haupt = Path(dok.zielpfad)
    return [haupt] if haupt.is_file() else []


_DATUM_IM_NAMEN = re.compile(r"^(\d{4}-\d{2}-\d{2}|\d{4})_")


def _metadaten_aus_pfad(pfad: Path) -> tuple[str | None, str | None]:
    """(Absender, Datum) aus <Absender>/<Jahr>/<Datum>_<Absender>_<Betreff>.<ext>."""
    treffer = _DATUM_IM_NAMEN.match(pfad.name)
    absender = pfad.parent.parent.name if pfad.parent.parent != pfad.parent else None
    return absender or None, treffer.group(1) if treffer else None


def _eintrag(schluessel: str, dok: Dokument | None, pfade: list[Path], fristen: list[Frist]) -> Eintrag:
    hashes = tuple(datei_hash(p) for p in pfade)
    bh, aufl = bild_hash(pfade[0])
    stats = [p.stat() for p in pfade]
    absender, datum = (dok.absender, dok.datum) if dok is not None else _metadaten_aus_pfad(pfade[0])
    return Eintrag(
        absender=absender,
        datum=datum or None,
        schluessel=schluessel,
        dokument=dok,
        pfade=pfade,
        datei_hashes=hashes,
        bild_hash=bh,
        groesse=sum(s.st_size for s in stats),
        geaendert=datetime.fromtimestamp(max(s.st_mtime for s in stats)),
        aufloesung=aufl,
        fristen=fristen,
    )


def erfasse(db: Database, zielordner: str | Path | None, fortschritt: ProgressCb | None = None) -> list[Eintrag]:
    """Liest alle Dokumente aus der Datenbank (soweit die Dateien noch da sind)
    und alle weiteren Bild-/PDF-Dateien im Zielordner, die Briefly nicht kennt."""
    meldung = fortschritt or (lambda text, anteil: None)
    dokumente = db.alle_dokumente()
    bekannte: set[str] = set()
    eintraege: list[Eintrag] = []

    for i, dok in enumerate(dokumente):
        meldung(f"Lese Dokument {i + 1} von {len(dokumente)} ...", 0.6 * i / max(1, len(dokumente)))
        pfade = _dokument_pfade(dok)
        if not pfade:
            continue  # Datei fehlt
        bekannte.update(_norm(p) for p in pfade)
        try:
            eintraege.append(_eintrag(f"d{dok.id}", dok, pfade, db.fristen_fuer_dokument(dok.id)))
        except OSError as e:
            logger.warning("Dokument %s übersprungen: %s", dok.id, e)

    if zielordner and Path(zielordner).is_dir():
        kandidaten = [
            p for p in Path(zielordner).rglob("*")
            if p.is_file() and p.suffix.lower() in UNTERSTUETZT and _norm(p) not in bekannte
        ]
        for i, pfad in enumerate(kandidaten):
            meldung(f"Prüfe Datei {i + 1} von {len(kandidaten)} im Zielordner ...", 0.6 + 0.3 * i / max(1, len(kandidaten)))
            try:
                h = datei_hash(pfad)
                eintraege.append(_eintrag(f"f{h[:16]}", None, [pfad], []))
            except OSError as e:
                logger.warning("Datei %s übersprungen: %s", pfad, e)
    return eintraege


def _norm(pfad: Path | str) -> str:
    import os

    return os.path.normcase(os.path.normpath(str(pfad)))


# --- Vergleich -----------------------------------------------------------

def _inhaltsschluessel(dok: Dokument | None) -> tuple[str, str, str] | None:
    if dok is None or not dok.datum or not dok.betreff:
        return None
    return ((dok.absender or "").casefold(), dok.datum, dok.betreff.casefold())


def _gleicher_absender(a: Eintrag, b: Eintrag) -> bool:
    x, y = (a.absender or "").casefold().strip(), (b.absender or "").casefold().strip()
    if not x or not y:
        return False
    return x == y or x in y or y in x or difflib.SequenceMatcher(None, x, y).ratio() >= ABSENDER_AEHNLICHKEIT


def _datum_vertraeglich(a: Eintrag, b: Eintrag) -> tuple[bool, bool]:
    """(verträglich, bestätigt): verträglich = nicht widersprüchlich (gleich oder
    mindestens eines unbekannt), bestätigt = beide bekannt und gleich."""
    if a.datum and b.datum:
        return a.datum == b.datum, a.datum == b.datum
    return True, False


def vergleiche(a: Eintrag, b: Eintrag) -> tuple[str, int, str] | None:
    """(Art, Sicherheit, Begründung) für zwei Einträge oder None."""
    if a.datei_hashes == b.datei_hashes:
        return "identisch", 100, "Dateiinhalt Byte für Byte gleich"

    vertraeglich, bestaetigt = _datum_vertraeglich(a, b)
    if (
        a.seiten == b.seiten and a.bild_hash is not None and b.bild_hash is not None
        and hamming(a.bild_hash, b.bild_hash) <= DHASH_VORFILTER
        and vertraeglich and _gleicher_absender(a, b)
    ):
        treffer, anteil = merkmal_uebereinstimmung(a, b)
        if anteil >= (MERKMAL_SCHWELLE if bestaetigt else MERKMAL_SCHWELLE_DATUM_UNKLAR):
            zusatz = "gleiches Datum" if bestaetigt else "Datum bei mindestens einer Datei unbekannt"
            sicherheit = min(99, int(60 + anteil * 60))
            return "aehnlich", sicherheit, (
                f"{treffer} Bildmerkmale deckungsgleich ({anteil:.0%}) - derselbe Brief erneut fotografiert/gescannt; "
                f"gleicher Absender, {zusatz}"
            )

    ka, kb = _inhaltsschluessel(a.dokument), _inhaltsschluessel(b.dokument)
    if ka and ka == kb:
        return "inhalt", 40, "Gleicher Absender, Datum und Betreff, aber optisch verschieden - vermutlich weitere Seite desselben Briefs"
    return None


_STUFEN = {"identisch": 3, "aehnlich": 2, "inhalt": 1}


def empfehle_behalten(eintraege: list[Eintrag]) -> str:
    """Welcher Eintrag am ehesten behalten werden sollte: erfasst in Briefly,
    mit Fristen, im passenden Jahresordner, größer/höher aufgelöst, älter."""
    def punkte(e: Eintrag) -> tuple:
        jahr = (e.dokument.datum or "")[:4] if e.dokument else ""
        im_jahr = bool(jahr) and any(part == jahr for part in e.pfade[0].parts)
        unbekannt = any("Unbekannt" in part for part in e.pfade[0].parts)
        return (
            len(e.fristen) > 0,
            e.erfasst,
            im_jahr and not unbekannt,
            not unbekannt,
            e.groesse,
            -(e.geaendert.timestamp()),
        )

    return max(eintraege, key=punkte).schluessel


def gruppiere(eintraege: list[Eintrag], fortschritt: ProgressCb | None = None) -> list[Gruppe]:
    """Verbindet alle Einträge mit Duplikat-Hinweis zu Gruppen (zusammenhängende
    Komponenten): ist A≡B und C≈A, landen alle drei in einer Gruppe."""
    meldung = fortschritt or (lambda text, anteil: None)
    n = len(eintraege)
    eltern = list(range(n))

    def wurzel(i: int) -> int:
        while eltern[i] != i:
            eltern[i] = eltern[eltern[i]]
            i = eltern[i]
        return i

    kanten: dict[tuple[int, int], tuple[str, int, str]] = {}
    for i in range(n):
        if i % 20 == 0:
            meldung("Vergleiche Dokumente ...", 0.9 + 0.1 * i / max(1, n))
        for j in range(i + 1, n):
            treffer = vergleiche(eintraege[i], eintraege[j])
            if treffer:
                kanten[(i, j)] = treffer
                eltern[wurzel(i)] = wurzel(j)

    komponenten: dict[int, list[int]] = {}
    for i in range(n):
        komponenten.setdefault(wurzel(i), []).append(i)

    gruppen: list[Gruppe] = []
    for mitglieder in komponenten.values():
        if len(mitglieder) < 2:
            continue
        kanten_der_gruppe = [v for (i, j), v in kanten.items() if i in mitglieder and j in mitglieder]
        schwaechste = min(kanten_der_gruppe, key=lambda k: _STUFEN[k[0]])
        alle_hashes = {eintraege[i].datei_hashes for i in mitglieder}
        art = "identisch" if len(alle_hashes) == 1 else schwaechste[0]
        mitglieder_eintraege = [eintraege[i] for i in mitglieder]
        gruppen.append(Gruppe(
            art=art,
            eintraege=mitglieder_eintraege,
            begruendung=schwaechste[2] if art != "identisch" else "Dateiinhalt Byte für Byte gleich",
            sicherheit=min(k[1] for k in kanten_der_gruppe) if art != "identisch" else 100,
            behalten=empfehle_behalten(mitglieder_eintraege),
        ))
    gruppen.sort(key=lambda g: (-_STUFEN[g.art], -g.sicherheit, g.eintraege[0].pfade[0].name))
    return gruppen


def analysiere(db: Database, zielordner: str | Path | None, fortschritt: ProgressCb | None = None) -> list[Gruppe]:
    """Kompletter Ablauf: erfassen, vergleichen, vom Nutzer als "kein Duplikat"
    markierte Gruppen ausblenden."""
    gruppen = gruppiere(erfasse(db, zielordner, fortschritt), fortschritt)
    ausnahmen = db.duplikat_ausnahmen()
    return [g for g in gruppen if g.key not in ausnahmen]


# --- Aufräumen -----------------------------------------------------------

@dataclass
class EntfernErgebnis:
    entfernt: list[Eintrag] = field(default_factory=list)
    fehler: list[tuple[Eintrag, str]] = field(default_factory=list)
    uebernommene_fristen: int = 0
    entfernte_fristen: list[Frist] = field(default_factory=list)  # für den Kalender-Abgleich durch den Aufrufer


def entferne_duplikate(db: Database, behalten: Eintrag, zu_entfernen: list[Eintrag]) -> EntfernErgebnis:
    """Legt die übrigen Dateien in den Papierkorb und entfernt ihre Einträge.

    Fristen gehen auf den behaltenen Eintrag über. Scheitert das Löschen, bleibt
    der Eintrag bestehen.
    """
    ergebnis = EntfernErgebnis()
    ziel_id = behalten.dokument.id if behalten.dokument is not None else None
    ziel_pfad = str(behalten.pfade[0])
    # Auch eine nicht erfasste Datei kann schon eigenständige Fristen haben.
    bekannt = {
        (f.frist_datum, f.frist_art) for f in db.alle_fristen()
        if (f.dokument_id == ziel_id if ziel_id is not None else f.dateipfad == ziel_pfad)
    }
    for eintrag in zu_entfernen:
        if eintrag.schluessel == behalten.schluessel:
            continue
        try:
            in_papierkorb(eintrag.pfade)
        except StorageError as e:
            ergebnis.fehler.append((eintrag, str(e)))
            continue
        if eintrag.dokument is not None:
            for frist in eintrag.fristen:
                if (frist.frist_datum, frist.frist_art) in bekannt:
                    ergebnis.entfernte_fristen.append(frist)
                    continue
                # Ohne Eintrag bleibt die Frist an der Datei hängen.
                db.verschiebe_frist(frist.id, ziel_id, ziel_pfad)
                bekannt.add((frist.frist_datum, frist.frist_art))
                ergebnis.uebernommene_fristen += 1
            db.delete_dokument(eintrag.dokument.id)
        ergebnis.entfernt.append(eintrag)
    return ergebnis
