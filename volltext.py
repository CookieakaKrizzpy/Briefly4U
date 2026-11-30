"""Text für die Volltextsuche: aus der Textebene eines PDFs, sonst über die
Texterkennung von Windows. Läuft lokal und im Hintergrund.
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
import threading
from pathlib import Path
from typing import Callable

from PIL import Image, ImageOps

from database import Database, Dokument
from storage import dokument_seitenpfade

logger = logging.getLogger(__name__)

MAX_TEXT_ZEICHEN = 200_000
PDF_MAX_SEITEN_TEXT = 100
OCR_MAX_SEITEN = 12
OCR_MAX_KANTE = 3000
MIN_ZEICHEN_PRO_SEITE = 25  # weniger: die PDF-Seite gilt als gescannt (keine brauchbare Textebene)
BILD_SUFFIXE = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif", ".bmp", ".tif", ".tiff"}

_ocr_lock = threading.Lock()  # eine OCR gleichzeitig: schont CPU und die Oberfläche
_engine_cache: dict[str, object] = {}


# --- Windows-Texterkennung --------------------------------------------------

def _engine():
    """Die OCR-Engine (Deutsch, sonst die Sprache(n) des Windows-Profils) oder
    None, wenn Windows keine bereitstellt (fehlendes Sprachpaket, nicht Windows)."""
    if "engine" not in _engine_cache:
        engine = None
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.media.ocr import OcrEngine

            if OcrEngine.is_language_supported(Language("de")):
                engine = OcrEngine.try_create_from_language(Language("de"))
            if engine is None:
                engine = OcrEngine.try_create_from_user_profile_languages()
        except Exception as e:  # noqa: BLE001 (Paket fehlt / kein Windows / COM-Fehler)
            logger.info("Windows-Texterkennung nicht verfügbar: %s", e)
        _engine_cache["engine"] = engine
    return _engine_cache["engine"]


def ocr_verfuegbar() -> bool:
    return _engine() is not None


def ocr_sprache() -> str | None:
    engine = _engine()
    return engine.recognizer_language.language_tag if engine is not None else None


async def _ocr_async(png: bytes) -> str:
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(png)
    await writer.store_async()
    writer.detach_stream()
    stream.seek(0)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    ergebnis = await _engine().recognize_async(bitmap)
    return ergebnis.text


def ocr_bild(bild: Image.Image) -> str:
    """Text eines Bildes (leer, wenn nichts erkannt wird). Setzt ocr_verfuegbar() voraus."""
    bild = ImageOps.exif_transpose(bild).convert("RGB")
    if max(bild.size) > OCR_MAX_KANTE:
        bild.thumbnail((OCR_MAX_KANTE, OCR_MAX_KANTE), Image.LANCZOS)
    puffer = io.BytesIO()
    bild.save(puffer, "PNG")
    with _ocr_lock:
        return asyncio.run(_ocr_async(puffer.getvalue()))


# --- Extraktion --------------------------------------------------------------

def _bereinigen(text: str) -> str:
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text).strip()
    return text[:MAX_TEXT_ZEICHEN]


def text_aus_pdf(pfad: Path) -> tuple[str, str]:
    """(Text, Quelle): 'pdf-text', 'ocr', 'gemischt' oder
    'ocr-nicht-verfuegbar', wenn gescannte Seiten vorkamen, aber keine OCR da ist."""
    import pymupdf

    teile: list[str] = []
    quellen: set[str] = set()
    ocr_fehlt = False
    ocr_seiten = 0
    with pymupdf.open(pfad) as dokument:
        for nr, seite in enumerate(dokument):
            if nr >= PDF_MAX_SEITEN_TEXT:
                break
            text = seite.get_text("text") or ""
            if len(text.strip()) >= MIN_ZEICHEN_PRO_SEITE:
                teile.append(text)
                quellen.add("pdf-text")
            elif ocr_seiten < OCR_MAX_SEITEN:
                if not ocr_verfuegbar():
                    ocr_fehlt = True
                    continue
                pixmap = seite.get_pixmap(matrix=pymupdf.Matrix(150 / 72, 150 / 72))
                teile.append(ocr_bild(Image.open(io.BytesIO(pixmap.tobytes("png")))))
                quellen.add("ocr")
                ocr_seiten += 1
    gesamt = _bereinigen("\n".join(teile))
    if not gesamt and ocr_fehlt:
        return "", "ocr-nicht-verfuegbar"
    quelle = "gemischt" if len(quellen) > 1 else (next(iter(quellen)) if quellen else "leer")
    return gesamt, quelle


def text_aus_bild(pfad: Path) -> tuple[str, str]:
    if not ocr_verfuegbar():
        return "", "ocr-nicht-verfuegbar"
    with Image.open(pfad) as bild:
        return _bereinigen(ocr_bild(bild)), "ocr"


def erfasse_text(pfade: list[Path]) -> tuple[str, str]:
    """Text aller Seiten eines Dokuments: (Text, Quelle). Quelle 'leer', wenn
    nichts erkannt wurde, 'ocr-nicht-verfuegbar', wenn die Erkennung nicht möglich war."""
    teile: list[str] = []
    quellen: set[str] = set()
    for pfad in pfade:
        if pfad.suffix.lower() == ".pdf":
            text, quelle = text_aus_pdf(pfad)
        elif pfad.suffix.lower() in BILD_SUFFIXE:
            text, quelle = text_aus_bild(pfad)
        else:
            continue
        if quelle == "ocr-nicht-verfuegbar":
            return "", quelle
        if text:
            teile.append(text)
            quellen.add(quelle)
    gesamt = _bereinigen("\n\n".join(teile))
    if not gesamt:
        return "", "leer"
    return gesamt, ("gemischt" if len(quellen) > 1 else next(iter(quellen)))


# --- Nachträgliche Erfassung ------------------------------------------------

def dokument_pfade(dok: Dokument) -> list[Path]:
    pfade = dokument_seitenpfade(dok.zielpfad, len(dok.quelldateien))
    if pfade:
        return pfade
    haupt = Path(dok.zielpfad)
    return [haupt] if haupt.is_file() else []


def indexiere_fehlende(
    db: Database,
    fortschritt: Callable[[int, int], None] | None = None,
    abbrechen: threading.Event | None = None,
) -> int:
    """Erfasst Dokumente ohne Text und liefert die Anzahl. Ohne erkennbaren Text wird
    'leer' gemerkt.
    """
    offen = db.dokumente_ohne_text()
    erfasst = 0
    for i, dok in enumerate(offen):
        if abbrechen is not None and abbrechen.is_set():
            break
        if fortschritt:
            fortschritt(i, len(offen))
        pfade = dokument_pfade(dok)
        if not pfade:
            continue
        try:
            text, quelle = erfasse_text(pfade)
        except Exception as e:  # noqa: BLE001 (ein kaputtes Dokument darf die übrigen nicht aufhalten)
            logger.warning("Text von Dokument %s nicht erfassbar: %s", dok.id, e)
            continue
        if quelle == "ocr-nicht-verfuegbar":
            logger.info("Texterkennung nicht verfügbar - Dokumenttexte bleiben unerfasst")
            break
        try:
            db.speichere_dokument_text(dok.id, text, quelle)
            erfasst += 1
        except Exception as e:  # noqa: BLE001 (z. B. Dokument zwischenzeitlich gelöscht)
            logger.info("Text von Dokument %s nicht gespeichert: %s", dok.id, e)
    if fortschritt:
        fortschritt(len(offen), len(offen))
    return erfasst
