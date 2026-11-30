"""Handyfotos wie Scans aufbereiten: drehen, entzerren, Licht ausgleichen.

Klappt das nicht, bleibt das Original.
"""
from __future__ import annotations

import io
import logging

import numpy as np
from PIL import Image, ImageOps

from app_paths import app_base_dir

logger = logging.getLogger(__name__)

try:
    import cv2
    _CV2_AVAILABLE = True
except ImportError:
    _CV2_AVAILABLE = False

MAX_LONG_SIDE = 2200  # Begrenzung für Bildgröße/API-Kosten
JPEG_QUALITY = 92
MIN_CONTOUR_AREA_RATIO = 0.2  # Kontur muss mind. 20% der Bildfläche einnehmen

DEBUG_DIR = app_base_dir() / "logs" / "image_debug"


def _save_debug(debug_label: str, suffix: str, arr: np.ndarray) -> None:
    """Speichert einen Zwischenschritt der Bildvorverarbeitung zur Fehlersuche
    (nur wenn debug_label gesetzt ist, siehe config.should_debug_image_prep)."""
    try:
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(DEBUG_DIR / f"{debug_label}_{suffix}.jpg"), arr)
    except Exception as e:
        logger.debug("Debug-Bild '%s' konnte nicht gespeichert werden: %s", suffix, e)


def order_points(pts: np.ndarray) -> np.ndarray:
    """Sortiert 4 Punkte als oben-links, oben-rechts, unten-rechts, unten-links."""
    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]
    rect[3] = pts[np.argmax(diff)]
    return rect


def four_point_transform(image: np.ndarray, pts: np.ndarray) -> np.ndarray:
    rect = order_points(pts)
    (tl, tr, br, bl) = rect

    width_a = np.linalg.norm(br - bl)
    width_b = np.linalg.norm(tr - tl)
    max_width = max(int(width_a), int(width_b))

    height_a = np.linalg.norm(tr - br)
    height_b = np.linalg.norm(tl - bl)
    max_height = max(int(height_a), int(height_b))

    if max_width < 50 or max_height < 50:
        raise ValueError("Erkannte Kontur zu klein für eine sinnvolle Perspektivkorrektur")

    dst = np.array([
        [0, 0],
        [max_width - 1, 0],
        [max_width - 1, max_height - 1],
        [0, max_height - 1],
    ], dtype="float32")

    m = cv2.getPerspectiveTransform(rect, dst)
    return cv2.warpPerspective(image, m, (max_width, max_height))


def _document_mask_candidates(bgr: np.ndarray, gray: np.ndarray) -> list[np.ndarray]:
    """Trennt Papier vom Untergrund, vor allem über die Farbsättigung.

    Kanten und Helligkeit scheitern an dicht bedrucktem Papier auf grauem Grund.
    Papier und Schrift sind aber farblos, der Untergrund hat meist einen Farbstich.
    Die Helligkeit dient als Ersatz bei neutralem Untergrund.
    """
    h, w = gray.shape[:2]
    blur_kernel = max(15, (min(h, w) // 40) | 1)
    morph_kernel = np.ones((max(15, (min(h, w) // 30) | 1),) * 2, np.uint8)

    def _bereinigt(mask: np.ndarray) -> np.ndarray:
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, morph_kernel)
        return cv2.morphologyEx(mask, cv2.MORPH_OPEN, morph_kernel)

    saturation = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)[:, :, 1]
    sat_blurred = cv2.GaussianBlur(saturation, (blur_kernel, blur_kernel), 0)
    # INV, da niedrige Sättigung (Papier/Text) zu Vordergrund (255) werden soll.
    _, sat_mask = cv2.threshold(sat_blurred, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    gray_blurred = cv2.GaussianBlur(gray, (blur_kernel, blur_kernel), 0)
    _, bright_mask = cv2.threshold(gray_blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    return [_bereinigt(sat_mask), _bereinigt(bright_mask), _bereinigt(cv2.bitwise_not(bright_mask))]


def _find_document_contour(bgr: np.ndarray, gray: np.ndarray, debug_label: str | None = None) -> np.ndarray | None:
    image_area = gray.shape[0] * gray.shape[1]

    if debug_label:
        _save_debug(debug_label, "1_graustufen", gray)

    for i, mask in enumerate(_document_mask_candidates(bgr, gray), start=1):
        if debug_label:
            _save_debug(debug_label, f"2_maske_variante{i}", mask)

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            continue
        largest = max(contours, key=cv2.contourArea)
        if cv2.contourArea(largest) < MIN_CONTOUR_AREA_RATIO * image_area:
            continue

        peri = cv2.arcLength(largest, True)
        approx = cv2.approxPolyDP(largest, 0.02 * peri, True)
        if len(approx) == 4:
            if debug_label:
                overlay = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
                cv2.drawContours(overlay, [approx], -1, (0, 255, 0), 4)
                _save_debug(debug_label, f"3_gewaehlte_kontur_variante{i}", overlay)
            return approx.reshape(4, 2).astype("float32")

    return None


def _enhance_lighting(image: np.ndarray) -> np.ndarray:
    """Gleicht ungleichmäßige Beleuchtung/Schatten aus und hebt den Kontrast an."""
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    l_channel, a_channel, b_channel = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    l_channel = clahe.apply(l_channel)
    lab = cv2.merge((l_channel, a_channel, b_channel))
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)


def _encode(image: Image.Image) -> bytes:
    if max(image.size) > MAX_LONG_SIDE:
        ratio = MAX_LONG_SIDE / max(image.size)
        new_size = (int(image.width * ratio), int(image.height * ratio))
        image = image.resize(new_size, Image.LANCZOS)

    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=JPEG_QUALITY)
    return buf.getvalue()


def preprocess_photo(raw_bytes: bytes, debug_label: str | None = None) -> tuple[bytes, str]:
    """Liefert (JPEG-Bytes, Medientyp). Bei Fehlern bleibt es beim gedrehten Original.

    Mit debug_label landen die Zwischenschritte in logs/image_debug/.
    """
    try:
        pil_image = Image.open(io.BytesIO(raw_bytes))
        pil_image = ImageOps.exif_transpose(pil_image)
        pil_image = pil_image.convert("RGB")
    except Exception as e:
        logger.warning("Bild konnte nicht geöffnet werden, verwende Rohdaten unverändert: %s", e)
        return raw_bytes, "image/jpeg"

    if not _CV2_AVAILABLE:
        logger.info("opencv nicht installiert - nur EXIF-Korrektur, keine Perspektivkorrektur")
        return _encode(pil_image), "image/jpeg"

    try:
        image = cv2.cvtColor(np.array(pil_image), cv2.COLOR_RGB2BGR)
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

        if debug_label:
            _save_debug(debug_label, "0_original", image)

        contour = _find_document_contour(image, gray, debug_label=debug_label)
        if contour is not None:
            image = four_point_transform(image, contour)
            logger.info("Perspektivkorrektur angewendet (Blattkontur erkannt)")
        else:
            logger.info("Keine klare Blattkontur erkannt - Perspektive unverändert")

        image = _enhance_lighting(image)

        if debug_label:
            _save_debug(debug_label, "5_ergebnis", image)
            logger.info("Debug-Bilder gespeichert unter: %s", DEBUG_DIR)

        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        result_image = Image.fromarray(rgb)
        return _encode(result_image), "image/jpeg"
    except Exception as e:
        logger.warning("Bildvorverarbeitung fehlgeschlagen, verwende Original (nur EXIF-korrigiert): %s", e)
        return _encode(pil_image), "image/jpeg"
