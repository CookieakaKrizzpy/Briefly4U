"""Sammel-PDFs in einzelne Briefe teilen.

Jede Seite wird lokal gelesen, daraus entsteht ein Vorschlag, wo ein Brief
beginnt (Seitenzahlen, Anreden, Titel, Zahlscheine). Geteilt wird erst nach
Bestätigung.
"""
from __future__ import annotations

import io
import logging
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image, ImageStat

import volltext
from storage import resolve_collision, sanitize_filename_component

logger = logging.getLogger(__name__)

ORIGINAL_UNTERORDNER = "Aufgeteilt (Originale)"
_TEIL_NAME = re.compile(r"_Brief-\d{2,3}(_\d+)?\.pdf$", re.IGNORECASE)
_OCR_DPI = 200
_MIN_TEXT_PDF = 25
_LEER_ABWEICHUNG = 4.0  # Standardabweichung der Helligkeit: darunter ist die Seite einfarbig (leer/schwarz)

SICHER, WAHRSCHEINLICH, UNSICHER = "sicher", "wahrscheinlich", "unsicher"


class AufteilFehler(Exception):
    """Aufteilen nicht möglich."""


@dataclass
class Seite:
    nr: int  # ab 1
    text: str
    leer: bool = False


@dataclass
class Vorschlag:
    nr: int
    beginnt_neu: bool
    leer: bool
    sicherheit: str
    grund: str


def ist_aufgeteilter_brief(pfad: str | Path) -> bool:
    """Von diesem Modul erzeugte Einzelbriefe: nicht erneut aufteilen und nicht
    mit anderen Dateien zu einem Dokument zusammenfassen."""
    return bool(_TEIL_NAME.search(Path(pfad).name))


def seitenzahl(pfad: str | Path) -> int:
    import pymupdf

    try:
        with pymupdf.open(pfad) as dokument:
            if dokument.needs_pass:
                return 0
            return dokument.page_count
    except Exception as e:  # noqa: BLE001 (kaputte Datei wie ein normales Dokument behandeln)
        logger.info("Seitenzahl nicht lesbar (%s): %s", pfad, e)
        return 0


def seitenbild(pfad: str | Path, nr: int, dpi: int) -> Image.Image:
    """Eine Seite (ab 1) als Bild für die Vorschau."""
    import pymupdf

    with pymupdf.open(pfad) as dokument:
        pixmap = dokument[nr - 1].get_pixmap(dpi=dpi)
    return Image.open(io.BytesIO(pixmap.tobytes("png"))).convert("RGB")


def vorschlag_fuer(pfad: str | Path) -> list[Vorschlag]:
    return bewerte(lese_seiten(pfad))


def sammel_vorschlag(pfad: str | Path) -> list[Vorschlag] | None:
    """Enthält dieses PDF offenbar mehrere Briefe? Dann der Aufteilungs-Vorschlag,
    sonst None (= wie ein normales Dokument analysieren)."""
    if ist_aufgeteilter_brief(pfad) or seitenzahl(pfad) < 2:
        return None
    try:
        vorschlaege = vorschlag_fuer(pfad)
    except AufteilFehler as e:
        logger.warning("Aufteilung nicht prüfbar (%s): %s", pfad, e)
        return None
    return vorschlaege if len(gruppen_aus_vorschlag(vorschlaege)) >= 2 else None


def lese_seiten(pfad: str | Path, fortschritt: Callable[[int, int], None] | None = None) -> list[Seite]:
    """Text jeder Seite (lokal). Einfarbige Seiten ohne Text gelten als leer."""
    import pymupdf

    seiten: list[Seite] = []
    ocr = volltext.ocr_verfuegbar()
    try:
        with pymupdf.open(pfad) as dokument:
            anzahl = dokument.page_count
            for i, seite in enumerate(dokument):
                if fortschritt:
                    fortschritt(i, anzahl)
                text = (seite.get_text("text") or "").strip()
                leer = False
                if len(text) < _MIN_TEXT_PDF:
                    pixmap = seite.get_pixmap(dpi=_OCR_DPI)
                    with Image.open(io.BytesIO(pixmap.tobytes("png"))) as bild:
                        einfarbig = ImageStat.Stat(bild.convert("L")).stddev[0] < _LEER_ABWEICHUNG
                        if einfarbig:
                            leer = not text
                        elif ocr:
                            text = volltext.ocr_bild(bild).strip() or text
                seiten.append(Seite(i + 1, " ".join(text.split()), leer))
    except Exception as e:  # noqa: BLE001
        raise AufteilFehler(f"Das PDF konnte nicht gelesen werden: {e}") from e
    return seiten


# --- Regeln ----------------------------------------------------------------

_SEITE_VON = re.compile(r"\bSeite\s*(\d{1,3})\s*(?:von|/)\s*(\d{1,3})\b", re.IGNORECASE)
_STRICH_NR = re.compile(r"(?<![\w-])-\s?(\d{1,2})\s?-(?![\w-])")
_ANREDE = re.compile(r"\b(Sehr geehrte[rs]?\b|Guten Tag\b|Liebe[rs]? [A-ZÄÖÜ]|Hallo [A-ZÄÖÜ])")
_RUECKBEZUG = re.compile(r"\bBlatt\s*1\b|\bFortsetzung\b|\bAntwortschreiben\b", re.IGNORECASE)
_ANLAGE_AM_ANFANG = re.compile(
    r"(SEPA\s*-?\s*[UÜ]berw|[UÜ]berweisung\s*/\s*Zahlschein|Zahlschein|Rechtsbehelfsbelehrung|"
    r"Rechtsfolgenbelehrung|R[uü]ckseite\b|Anlage\b)", re.IGNORECASE,
)
_TITEL_AM_ANFANG = re.compile(
    r"\b(MITTEILUNG|RECHNUNG|MAHNUNG|BESCHEID|EINLADUNG|KONTOAUSZUG|K[UÜ]NDIGUNG)\b"
)
_LANGE_NUMMER = re.compile(r"\d{8,}")


def _seite_von(text: str) -> tuple[int, int] | None:
    m = _SEITE_VON.search(text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _strich_oben(text: str) -> int | None:
    m = _STRICH_NR.search(text[:25])
    return int(m.group(1)) if m else None


def _strich_unten(text: str) -> int | None:
    ab = int(len(text) * 0.75)
    treffer = [int(m.group(1)) for m in _STRICH_NR.finditer(text) if m.start() >= ab]
    return treffer[-1] if treffer else None


def _bewerte_seite(seite: Seite, vorige: Seite) -> tuple[bool, str, str]:
    """(beginnt neuen Brief, Sicherheit, Begründung) im Vergleich zur vorigen Seite."""
    text = seite.text
    von = _seite_von(text)
    if von:
        if von[0] == 1:
            return True, SICHER, f"'Seite 1 von {von[1]}'"
        return False, SICHER, f"'Seite {von[0]} von {von[1]}'"
    oben = _strich_oben(text)
    if oben and oben >= 2:
        return False, SICHER, f"Seitenzahl '- {oben} -' am Seitenanfang"
    davor = _seite_von(vorige.text)
    if davor and davor[0] < davor[1]:
        return False, SICHER, f"vorige Seite war '{davor[0]} von {davor[1]}'"
    if _RUECKBEZUG.search(text[:600]):
        return False, WAHRSCHEINLICH, "verweist auf das vorige Blatt (Antwortbogen/Fortsetzung)"
    anfang = _ANLAGE_AM_ANFANG.search(text[:60])
    if anfang and not _ANREDE.search(text):
        return False, WAHRSCHEINLICH, f"Anlage ('{anfang.group(1).strip()}')"
    anrede = _ANREDE.search(text)
    if anrede:
        return True, WAHRSCHEINLICH, f"Anrede '{anrede.group(1).strip()}'"
    titel = _TITEL_AM_ANFANG.search(text[:100])
    if titel:
        return True, WAHRSCHEINLICH, f"Titel '{titel.group(1)}'"
    unten = _strich_unten(vorige.text)
    if unten and unten >= 2:
        return False, WAHRSCHEINLICH, f"vorige Seite kündigt Seite {unten} an"
    if text[:1].islower():
        return False, UNSICHER, "Text läuft mitten im Satz weiter"
    if set(_LANGE_NUMMER.findall(text)) & set(_LANGE_NUMMER.findall(vorige.text)):
        return False, UNSICHER, "gleiche Vorgangsnummer wie die vorige Seite"
    return True, UNSICHER, "kein eindeutiger Hinweis - bitte prüfen"


def bewerte(seiten: list[Seite]) -> list[Vorschlag]:
    ergebnis: list[Vorschlag] = []
    vorige: Seite | None = None
    for seite in seiten:
        if seite.leer:
            ergebnis.append(Vorschlag(seite.nr, False, True, SICHER, "leere bzw. einfarbige Seite"))
            continue
        if vorige is None:
            ergebnis.append(Vorschlag(seite.nr, True, False, SICHER, "erste Seite"))
        elif not seite.text:
            ergebnis.append(Vorschlag(seite.nr, True, False, UNSICHER, "kein Text erkannt - bitte prüfen"))
        else:
            neu, sicherheit, grund = _bewerte_seite(seite, vorige)
            ergebnis.append(Vorschlag(seite.nr, neu, False, sicherheit, grund))
        vorige = seite
    return ergebnis


def gruppen(auswahl: list[tuple[int, bool, bool]]) -> list[list[int]]:
    """Seitenlisten je Brief. Ein Briefanfang auf einer ausgelassenen Seite gilt für
    die nächste.
    """
    ergebnis: list[list[int]] = []
    offen = False
    for nr, beginnt_neu, auslassen in auswahl:
        if auslassen:
            offen = offen or beginnt_neu
            continue
        if beginnt_neu or offen or not ergebnis:
            ergebnis.append([])
        offen = False
        ergebnis[-1].append(nr)
    return ergebnis


def gruppen_aus_vorschlag(vorschlaege: list[Vorschlag]) -> list[list[int]]:
    return gruppen([(v.nr, v.beginnt_neu, v.leer) for v in vorschlaege])


# --- Teilen ------------------------------------------------------------------

def teile(
    pfad: str | Path,
    seiten_je_brief: list[list[int]],
    zielordner: str | Path,
    original_ablegen: bool = False,
) -> list[Path]:
    """Schreibt je Brief ein PDF, erst in einen Zwischenordner.

    Mit original_ablegen wandert das Original nach "Aufgeteilt (Originale)".
    """
    import pymupdf

    pfad, zielordner = Path(pfad), Path(zielordner)
    if not seiten_je_brief:
        raise AufteilFehler("Es sind keine Seiten ausgewählt.")
    zielordner.mkdir(parents=True, exist_ok=True)
    stamm = sanitize_filename_component(_TEIL_NAME.sub("", pfad.stem), fallback="Sammel")[:60]
    zwischen = Path(tempfile.mkdtemp(prefix=".briefly-teile-", dir=zielordner))
    erzeugt: list[Path] = []
    try:
        with pymupdf.open(pfad) as original:
            for nr, seiten in enumerate(seiten_je_brief, start=1):
                if not seiten or any(not 1 <= s <= original.page_count for s in seiten):
                    raise AufteilFehler("Ungültige Seitenauswahl.")
                teil = pymupdf.open()
                for s in seiten:
                    teil.insert_pdf(original, from_page=s - 1, to_page=s - 1)
                datei = zwischen / f"{stamm}_Brief-{nr:02d}.pdf"
                teil.save(datei, garbage=3, deflate=True)
                teil.close()
        for datei, seiten in zip(sorted(zwischen.glob("*.pdf")), seiten_je_brief):
            if seitenzahl(datei) != len(seiten):
                raise AufteilFehler(f"Prüfung fehlgeschlagen: {datei.name} hat nicht die erwartete Seitenzahl.")
        for datei in sorted(zwischen.glob("*.pdf")):
            ziel = resolve_collision(zielordner / datei.name)
            datei.replace(ziel)
            erzeugt.append(ziel)
    except AufteilFehler:
        _entferne(erzeugt)
        raise
    except Exception as e:  # noqa: BLE001
        _entferne(erzeugt)
        raise AufteilFehler(f"Das PDF konnte nicht aufgeteilt werden: {e}") from e
    finally:
        shutil.rmtree(zwischen, ignore_errors=True)

    if original_ablegen:
        ablage = zielordner / ORIGINAL_UNTERORDNER
        try:
            ablage.mkdir(exist_ok=True)
            shutil.move(str(pfad), str(resolve_collision(ablage / pfad.name)))
        except OSError as e:
            logger.warning("Original konnte nicht abgelegt werden (%s): %s", pfad, e)
    logger.info("%s in %s Briefe geteilt", pfad.name, len(erzeugt))
    return erzeugt


def _entferne(dateien: list[Path]) -> None:
    for datei in dateien:
        datei.unlink(missing_ok=True)
