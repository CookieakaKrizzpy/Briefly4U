"""Fotos drehen und zuschneiden (Rechteck oder vier Eckpunkte).

Drehung und Auswahl kommen als Anteile (0..1) des gedrehten Bilds. Das alte
Foto geht in den Papierkorb, bevor die neue Datei geschrieben wird.
"""
from __future__ import annotations

import base64
import io
import logging
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
import pillow_heif
from PIL import Image, ImageOps

from extraction import SUPPORTED_IMAGE_TYPES
from image_prep import four_point_transform
from storage import StorageError, in_papierkorb

logger = logging.getLogger(__name__)

pillow_heif.register_heif_opener()

VORSCHAU_KANTE = 1600
MINDEST_KANTE = 10  # Pixel im Original


class BildFehler(Exception):
    """Bearbeiten nicht möglich."""


def ist_bearbeitbar(pfad: str | Path) -> bool:
    return Path(pfad).suffix.lower() in SUPPORTED_IMAGE_TYPES


def _oeffne(pfad: Path) -> Image.Image:
    if not ist_bearbeitbar(pfad):
        raise BildFehler("Zuschneiden geht nur bei Fotos, nicht bei dieser Dateiart.")
    try:
        with Image.open(pfad) as roh:
            return ImageOps.exif_transpose(roh).convert("RGB")
    except Exception as e:  # noqa: BLE001
        logger.warning("Bild nicht lesbar (%s): %s", pfad, e)
        raise BildFehler("Das Bild konnte nicht gelesen werden - es ist möglicherweise beschädigt.") from e


def vorschau(pfad: str | Path) -> str:
    """Verkleinerte Ansicht als data:-Adresse (richtig herum nach Kamera-Angabe)."""
    bild = _oeffne(Path(pfad))
    bild.thumbnail((VORSCHAU_KANTE, VORSCHAU_KANTE))
    puffer = io.BytesIO()
    bild.save(puffer, format="JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(puffer.getvalue()).decode("ascii")


def _punkte(auswahl: dict, anzahl: int, breite: int, hoehe: int) -> list[tuple[float, float]]:
    try:
        roh = [(float(x), float(y)) for x, y in auswahl["punkte"]]
    except (KeyError, TypeError, ValueError):
        raise BildFehler("Die Auswahl ist ungültig.") from None
    if len(roh) != anzahl or any(not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0) for x, y in roh):
        raise BildFehler("Bitte alle vier Eckpunkte setzen." if anzahl == 4 else "Die Auswahl ist ungültig.")
    return [(x * breite, y * hoehe) for x, y in roh]


def anwenden(bild: Image.Image, drehung: int, auswahl: dict | None) -> Image.Image:
    """drehung in Grad im Uhrzeigersinn; auswahl: None, {"art": "rechteck",
    "punkte": [ecke, gegenecke]} oder {"art": "vier", "punkte": [4 Ecken]}."""
    if drehung % 90:
        raise BildFehler("Gedreht wird nur in Viertelschritten.")
    if drehung % 360:
        bild = bild.rotate(-drehung % 360, expand=True)
    if not auswahl:
        return bild
    if auswahl.get("art") == "rechteck":
        (x0, y0), (x1, y1) = _punkte(auswahl, 2, bild.width, bild.height)
        links, rechts = sorted((x0, x1))
        oben, unten = sorted((y0, y1))
        if rechts - links < MINDEST_KANTE or unten - oben < MINDEST_KANTE:
            raise BildFehler("Der markierte Ausschnitt ist zu klein.")
        return bild.crop((int(links), int(oben), int(round(rechts)), int(round(unten))))
    if auswahl.get("art") == "vier":
        punkte = np.array(_punkte(auswahl, 4, bild.width, bild.height), dtype="float32")
        try:
            entzerrt = four_point_transform(cv2.cvtColor(np.array(bild), cv2.COLOR_RGB2BGR), punkte)
        except (ValueError, cv2.error) as e:
            raise BildFehler("Aus diesen Eckpunkten lässt sich kein Bild bilden.") from e
        if min(entzerrt.shape[:2]) < MINDEST_KANTE:
            raise BildFehler("Der markierte Ausschnitt ist zu klein.")
        return Image.fromarray(cv2.cvtColor(entzerrt, cv2.COLOR_BGR2RGB))
    raise BildFehler("Die Auswahl ist ungültig.")


def bearbeite_datei(pfad: str | Path, drehung: int, auswahl: dict | None, papierkorb: Callable = in_papierkorb) -> None:
    pfad = Path(pfad)
    if not drehung % 360 and not auswahl:
        raise BildFehler("Es gibt nichts zu ändern.")
    neu = anwenden(_oeffne(pfad), drehung, auswahl)
    # Punkt am Anfang: der Watch-Folder übersieht die Zwischendatei.
    zwischen = pfad.with_name(f".briefly-bild-{pfad.stem}{pfad.suffix}")
    try:
        angaben = {"quality": 92} if pfad.suffix.lower() in (".jpg", ".jpeg", ".webp", ".heic", ".heif") else {}
        neu.save(zwischen, **angaben)
        papierkorb([pfad])
        zwischen.replace(pfad)
    except StorageError as e:
        raise BildFehler(f"Das bisherige Foto ließ sich nicht sichern, deshalb wurde nichts geändert: {e}") from e
    except (OSError, ValueError, KeyError) as e:
        raise BildFehler(f"Das Bild konnte nicht gespeichert werden: {e}") from e
    finally:
        zwischen.unlink(missing_ok=True)
    logger.info("Bild bearbeitet: %s -> %sx%s", pfad, neu.width, neu.height)
