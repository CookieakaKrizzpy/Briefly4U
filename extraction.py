"""Erkennung: Bild oder PDF an ein Vision-Modell geben und die Angaben als JSON
zurückbekommen.

Fristen dürfen nie ungeprüft übernommen werden.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import io
import json
import logging
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable

import pillow_heif
from PIL import Image, ImageOps

from config import (
    get_client,
    get_model,
    get_ollama_host,
    get_ollama_model,
    get_ollama_num_ctx,
    get_provider,
    should_debug_image_prep,
    should_preprocess_photos,
)
from database import TERMIN
from image_prep import preprocess_photo

logger = logging.getLogger(__name__)

# HEIC (iPhone-Fotos) für Pillow lesbar machen.
pillow_heif.register_heif_opener()

HEIC_SUFFIXES = {".heic", ".heif"}

SUPPORTED_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    # Werden vor dem Senden zu JPEG, HEIC versteht kein Anbieter.
    ".heic": "image/jpeg",
    ".heif": "image/jpeg",
}
SUPPORTED_PDF_TYPES = {".pdf": "application/pdf"}

KATEGORIEN = [
    "Behoerde", "Finanzamt", "Versicherung", "Bank",
    "Rechnung", "Vertrag", "Werbung", "Sonstiges",
]
FRIST_ARTEN = [
    "Zahlungsfrist", "Widerspruchsfrist", "Kuendigungsfrist", "Rueckgabefrist", TERMIN, "Sonstige",
]
DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"

# Striktes JSON-Schema für Anthropic (unterstützt nullable Union-Typen).
EXTRACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "absender": {"type": "string"},
        "empfaenger": {"type": ["string", "null"]},
        "datum": {"type": ["string", "null"], "pattern": DATE_PATTERN},
        "betreff": {"type": "string"},
        "kategorie": {"type": "string", "enum": KATEGORIEN},
        "hat_frist": {"type": "boolean"},
        "frist_datum": {"type": ["string", "null"], "pattern": DATE_PATTERN},
        "frist_art": {"type": ["string", "null"], "enum": FRIST_ARTEN + [None]},
        "termin_uhrzeit": {"type": ["string", "null"]},
        "termin_ort": {"type": ["string", "null"]},
        "kurzzusammenfassung": {"type": "string"},
        "konfidenz": {"type": "number", "minimum": 0, "maximum": 1},
    },
    "required": [
        "absender", "empfaenger", "datum", "betreff", "kategorie",
        "hat_frist", "frist_datum", "frist_art", "termin_uhrzeit", "termin_ort",
        "kurzzusammenfassung", "konfidenz",
    ],
    "additionalProperties": False,
}

# Für Ollama ohne nullable Typen, die nicht jedes Backend beherrscht. Leer heißt
# unbekannt.
OLLAMA_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "absender": {"type": "string"},
        "empfaenger": {"type": "string"},
        "datum": {"type": "string"},
        "betreff": {"type": "string"},
        "kategorie": {"type": "string", "enum": KATEGORIEN},
        "hat_frist": {"type": "boolean"},
        "frist_datum": {"type": "string"},
        "frist_art": {"type": "string", "enum": FRIST_ARTEN + [""]},
        "termin_uhrzeit": {"type": "string"},
        "termin_ort": {"type": "string"},
        "kurzzusammenfassung": {"type": "string"},
        "konfidenz": {"type": "number"},
    },
    "required": [
        "absender", "empfaenger", "datum", "betreff", "kategorie",
        "hat_frist", "frist_datum", "frist_art", "termin_uhrzeit", "termin_ort",
        "kurzzusammenfassung", "konfidenz",
    ],
}

# Gemeinsamer Feld-für-Feld-Regelblock, von SYSTEM_PROMPT genutzt.
_FELD_REGELN = """- "absender": Name der Organisation/Person, die den Brief geschickt hat (z. B. "Finanzamt München",
  "AOK Bayern", "Amazon"). Möglichst präzise, aber knapp.
- "empfaenger": Name des Empfängers falls erkennbar, sonst leer lassen.
- "datum": Ausstellungsdatum des Briefs im Format YYYY-MM-DD. Bei deutschen Geschäfts-
  briefen steht es meist oben rechts im Briefkopf, oft als "Ort, den TT.MM.JJJJ"
  (nur das Datum selbst übernehmen, ohne Ortsname/"den") - manchmal auch ausgeschrieben
  ("15. März 2026") oder in der Fußzeile/Betreffzeile. Suche gründlich im gesamten
  Dokument, bevor du das Feld leer lässt - aber kein Rateergebnis erfinden, wenn
  wirklich kein Datum erkennbar ist.
- "betreff": Kurzer, prägnanter Betreff (max. ca. 8 Wörter).
- "kategorie": Genau eine der vorgegebenen Kategorien, die am besten passt.
- "hat_frist": true, wenn der Brief eine konkrete Frist (Zahlung, Widerspruch, Kündigung,
  Rückgabe o. ä.) ODER einen Termin enthält, sonst false.
- "frist_datum": Das konkrete Fristdatum als YYYY-MM-DD, falls hat_frist true ist und ein
  Datum erkennbar ist. Bei einer relativen Frist (z. B. "innerhalb von 14 Tagen ab Zugang")
  ohne erkennbares Bezugsdatum: leer lassen, NICHT selbst hochrechnen. Nur ein Datum
  eintragen, das im Dokument klar erkennbar oder eindeutig berechenbar ist. Bei einem
  Termin ist es das Datum des Termins.
- "frist_art": Leer lassen, wenn hat_frist false ist, sonst genau eine Art. Frage zuerst:
  Soll der Empfänger etwas BIS zu einem Datum tun oder AN einem Datum erscheinen?
  Etwas BIS zu einem Datum tun ist eine Frist: "Zahlungsfrist" nur, wenn Geld gezahlt werden
  soll; sonst "Widerspruchsfrist", "Kuendigungsfrist", "Rueckgabefrist" oder - etwa beim
  Einreichen von Unterlagen oder Antworten - "Sonstige". Das gilt auch, wenn der Brief das
  Wort "Termin" benutzt (z. B. "Zahlungstermin"). "Termin" NUR, wenn eine Person zu einem
  bestimmten Zeitpunkt anwesend sein soll: Einladung, Vorladung, Meldetermin beim Jobcenter,
  Arzt-, Gerichts- oder Handwerkertermin, Besprechung, Anhörung. Enthält ein solcher Brief
  zusätzlich eine Widerspruchsbelehrung, gilt trotzdem "Termin".
- "termin_uhrzeit": Nur bei "Termin": die Uhrzeit als HH:MM, sonst leer.
- "termin_ort": Nur bei "Termin": Ort, Adresse oder Raum des Termins, knapp, sonst leer.
- "kurzzusammenfassung": 1-2 Sätze, worum es im Brief geht.
- "konfidenz": Deine Sicherheit (0.0-1.0), speziell bezogen auf die Korrektheit von Absender
  UND Frist (datum + Art). Sei konservativ - bei schlechter Bildqualität, unklarer Handschrift,
  mehrdeutigem oder nicht eindeutig erkennbarem Fristdatum lieber einen niedrigeren Wert
  (< 0.7) vergeben, da Fehler bei Fristen echten Schaden anrichten können (z. B. verpasste
  Widerspruchsfrist). Erfinde niemals Daten, die im Dokument nicht klar erkennbar sind."""

SYSTEM_PROMPT = f"""Du analysierst gescannte oder fotografierte Briefe/Dokumente (deutsche Post,
Behörden, Banken, Versicherungen, Rechnungen, Verträge, Werbung usw.) und extrahierst
strukturierte Daten exakt gemäß dem vorgegebenen JSON-Schema.

Regeln:
{_FELD_REGELN}

Antworte NUR mit dem JSON-Objekt gemäß Schema, kein zusätzlicher Text.
"""

USER_INSTRUCTION = (
    "Analysiere dieses Dokument und liefere die strukturierten Daten exakt gemäß "
    "dem vorgegebenen JSON-Schema. Falls mehrere Bilder angehängt sind, sind das mehrere Seiten "
    "DESSELBEN Dokuments (keine separaten Dokumente) - beziehe alle Seiten ein, z. B. wenn "
    "Absender, Betreff oder eine Frist erst auf einer späteren Seite oder Anlage stehen."
)

NULLABLE_FIELDS = ("empfaenger", "datum", "frist_datum", "frist_art", "termin_uhrzeit", "termin_ort")
_NULL_SENTINELS = {"", "null", "none", "unbekannt", "keine", "k.a.", "n/a"}
DATE_FIELDS = ("datum", "frist_datum")

_DATE_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Ohne Anker, weil Modelle oft "München, den 06.09.2024" statt nur das Datum
# liefern. \b verhindert Treffer in langen Nummern.
_DATE_DE_RE = re.compile(r"\b(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{2,4})\b")

_MONATE_DE = {
    "januar": 1, "jan": 1,
    "februar": 2, "feb": 2,
    "märz": 3, "maerz": 3, "mrz": 3,
    "april": 4, "apr": 4,
    "mai": 5,
    "juni": 6, "jun": 6,
    "juli": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "oktober": 10, "okt": 10,
    "november": 11, "nov": 11,
    "dezember": 12, "dez": 12,
}
# Längste Monatsnamen zuerst, damit z. B. "september" nicht schon durch "sep" abgeschnitten wird.
_DATE_DE_WORT_RE = re.compile(
    r"\b(\d{1,2})\.?\s*(" + "|".join(sorted(_MONATE_DE, key=len, reverse=True)) + r")\.?\s*(\d{4}|\d{2})\b",
    re.IGNORECASE,
)


def _gueltiges_datum(year: int, month: int, day: int) -> str | None:
    try:
        date(year, month, day)
    except ValueError:
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def _normalize_date_string(value: Any) -> Any:
    """Bringt deutsche Datumsangaben auf JJJJ-MM-TT, auch mit Text drumherum."""
    if not isinstance(value, str) or not value.strip():
        return value
    text = value.strip()
    if _DATE_ISO_RE.match(text):
        return text

    m = _DATE_DE_RE.search(text)
    if m:
        day, month, year = m.groups()
        if len(year) == 2:
            year = "20" + year
        ergebnis = _gueltiges_datum(int(year), int(month), int(day))
        if ergebnis:
            return ergebnis

    m = _DATE_DE_WORT_RE.search(text)
    if m:
        day, monat_wort, year = m.groups()
        if len(year) == 2:
            year = "20" + year
        ergebnis = _gueltiges_datum(int(year), _MONATE_DE[monat_wort.casefold()], int(day))
        if ergebnis:
            return ergebnis

    logger.warning("Datum '%s' entspricht keinem bekannten Format - unverändert übernommen", text)
    return text


def _normalize_dates(data: dict[str, Any]) -> dict[str, Any]:
    for field in DATE_FIELDS:
        if data.get(field):
            data[field] = _normalize_date_string(data[field])
    return data


class ExtractionError(Exception):
    """Fehler bei der Erkennung. `hilfe_url` zeigt die Oberfläche als Knopf."""

    def __init__(self, message: str, hilfe_url: str | None = None, verbindung: bool = False) -> None:
        super().__init__(message)
        self.hilfe_url = hilfe_url
        # Server nicht erreichbar: Ein Neustart kann helfen.
        self.verbindung = verbindung


@dataclass
class ExtractionResult:
    data: dict[str, Any]
    quelle_datei: Path


def _heic_zu_jpeg(raw: bytes) -> bytes:
    """HEIC zu JPEG, unabhängig von der Vorverarbeitung."""
    pil_image = Image.open(io.BytesIO(raw))
    pil_image = ImageOps.exif_transpose(pil_image).convert("RGB")
    puffer = io.BytesIO()
    pil_image.save(puffer, format="JPEG", quality=92)
    return puffer.getvalue()


def _read_and_preprocess_image(file_path: Path) -> tuple[bytes, str]:
    try:
        raw = file_path.read_bytes()
    except OSError as e:
        raise ExtractionError(f"Datei konnte nicht gelesen werden: {file_path} ({e})") from e

    if not raw:
        raise ExtractionError(f"Datei ist leer: {file_path}")

    suffix = file_path.suffix.lower()
    if suffix not in SUPPORTED_IMAGE_TYPES:
        unterstuetzt = sorted(set(SUPPORTED_IMAGE_TYPES) | set(SUPPORTED_PDF_TYPES))
        raise ExtractionError(
            f"Nicht unterstütztes Dateiformat '{suffix}'. Unterstützt: {', '.join(unterstuetzt)}"
        )

    media_type = SUPPORTED_IMAGE_TYPES[suffix]

    if suffix in HEIC_SUFFIXES:
        try:
            raw = _heic_zu_jpeg(raw)
        except Exception as e:
            raise ExtractionError(f"HEIC-Datei konnte nicht gelesen werden: {file_path.name} ({e})") from e
        media_type = "image/jpeg"

    if should_preprocess_photos():
        try:
            debug_label = file_path.stem if should_debug_image_prep() else None
            raw, media_type = preprocess_photo(raw, debug_label=debug_label)
        except Exception as e:  # Vorverarbeitung darf die Extraktion nie verhindern
            logger.warning("Bildvorverarbeitung übersprungen für %s: %s", file_path.name, e)

    return raw, media_type


MAX_PDF_SEITEN_FUER_ANALYSE = 20

# Je mehr Seiten, desto weniger dpi. Eine Seite mit 200 dpi braucht rund 4000
# Tokens, bei 100 dpi etwa ein Viertel.
_PDF_DPI_STUFEN = ((1, 200), (5, 150), (MAX_PDF_SEITEN_FUER_ANALYSE, 100))


def _dpi_fuer_seitenanzahl(anzahl_seiten: int) -> int:
    for grenze, dpi in _PDF_DPI_STUFEN:
        if anzahl_seiten <= grenze:
            return dpi
    return _PDF_DPI_STUFEN[-1][1]


def _pdf_seiten_als_png(
    file_path: Path, dpi: int | None = None, max_seiten: int = MAX_PDF_SEITEN_FUER_ANALYSE,
    max_dpi: int | None = None,
) -> list[bytes]:
    """Rendert bis zu max_seiten Seiten als PNG, damit auch Fristen auf späteren
    Seiten gefunden werden.

    Ohne dpi richtet sich die Auflösung nach der Seitenzahl, gedeckelt durch max_dpi.
    """
    try:
        import pymupdf
    except ImportError as e:
        raise ExtractionError(
            "Das Python-Paket 'PyMuPDF' ist nicht installiert (für lokale "
            "PDF-Verarbeitung nötig). Installieren mit: pip install pymupdf"
        ) from e

    try:
        dokument = pymupdf.open(file_path)
    except Exception as e:
        raise ExtractionError(f"PDF konnte nicht geöffnet werden: {file_path.name} ({e})") from e

    try:
        if dokument.page_count == 0:
            raise ExtractionError(f"PDF enthält keine Seiten: {file_path.name}")
        if dokument.page_count > max_seiten:
            logger.warning(
                "PDF hat %s Seiten - nur die ersten %s werden analysiert: %s",
                dokument.page_count, max_seiten, file_path.name,
            )
        anzahl = min(dokument.page_count, max_seiten)
        automatisch = _dpi_fuer_seitenanzahl(anzahl)
        aufloesung = dpi if dpi is not None else min(automatisch, max_dpi or automatisch)
        zoom = aufloesung / 72  # PyMuPDF rendert Seiten standardmäßig mit 72 DPI
        matrix = pymupdf.Matrix(zoom, zoom)
        return [dokument[i].get_pixmap(matrix=matrix).tobytes("png") for i in range(anzahl)]
    finally:
        dokument.close()


def _pdf_erste_seite_als_png(file_path: Path, dpi: int = 200) -> bytes:
    """Nur die erste Seite, für die Vorschau."""
    return _pdf_seiten_als_png(file_path, dpi=dpi, max_seiten=1)[0]


# Großzügig geschätzte Tokens je Bild und Auflösung.
_GESCHAETZTE_TOKENS_PRO_SEITE = {200: 4500, 150: 3200, 120: 2000, 100: 1700}
MAX_NUM_CTX_MEHRSEITIG = 32768


def _num_ctx_fuer_mehrseitige_anfrage(anzahl_bilder: int, dpi: int) -> int:
    """Das Kontextfenster muss mit der Seitenzahl wachsen, sonst meldet Ollama
    exceed_context_size_error. Gilt nur bei mehreren Bildern.
    """
    pro_bild = _GESCHAETZTE_TOKENS_PRO_SEITE.get(dpi, 4500)
    benoetigt = 2000 + anzahl_bilder * pro_bild
    ziel = min(max(get_ollama_num_ctx(), benoetigt), MAX_NUM_CTX_MEHRSEITIG)
    potenz = 1
    while potenz < ziel:
        potenz *= 2
    return potenz


def _normalize_nullable_fields(data: dict[str, Any]) -> dict[str, Any]:
    for field in NULLABLE_FIELDS:
        value = data.get(field)
        if isinstance(value, str) and value.strip().lower() in _NULL_SENTINELS:
            data[field] = None
    return data


# Reihenfolge zählt: "12.10." in einem Datum darf nicht als Uhrzeit gelten.
_UHRZEIT_FORMEN = (
    re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])"),
    re.compile(r"(?<![\d.])([01]?\d|2[0-3])\.([0-5]\d)\s*Uhr", re.IGNORECASE),
    re.compile(r"(?<![\d.:])([01]?\d|2[0-3])()\s*(?:Uhr|h\b)", re.IGNORECASE),
)


def _normalize_uhrzeit(wert: Any) -> str | None:
    """"8 Uhr", "um 08.00 Uhr" oder "8:00" wird "08:00", Unlesbares None."""
    if not isinstance(wert, str):
        return None
    for form in _UHRZEIT_FORMEN:
        m = form.search(wert)
        if m:
            return f"{int(m[1]):02d}:{m[2] or '00'}"
    return None


def _normalize_termin(data: dict[str, Any]) -> dict[str, Any]:
    """Uhrzeit und Ort gibt es nur bei Terminen."""
    if data.get("frist_art") == TERMIN:
        data["termin_uhrzeit"] = _normalize_uhrzeit(data.get("termin_uhrzeit"))
        data["termin_ort"] = str(data.get("termin_ort") or "").strip()[:200] or None
        if data.get("frist_datum"):
            data["hat_frist"] = True
    else:
        data["termin_uhrzeit"] = data["termin_ort"] = None
    return data


def _validate_result(data: dict[str, Any]) -> None:
    """Zusätzliche Plausibilitätsprüfung über das JSON-Schema hinaus."""
    if data.get("hat_frist") and not data.get("frist_datum") and not data.get("frist_art"):
        logger.warning(
            "hat_frist=true, aber weder frist_datum noch frist_art gesetzt - "
            "Konfidenz sollte niedrig sein und wird geprüft."
        )
    konfidenz = data.get("konfidenz")
    if not isinstance(konfidenz, (int, float)) or not (0.0 <= konfidenz <= 1.0):
        raise ExtractionError(f"Ungültige Konfidenz im Modell-Ergebnis: {konfidenz!r}")


# --- Provider: Anthropic (Cloud) -------------------------------------------


def _build_anthropic_content_block(file_path: Path) -> dict:
    suffix = file_path.suffix.lower()

    try:
        raw = file_path.read_bytes()
    except OSError as e:
        raise ExtractionError(f"Datei konnte nicht gelesen werden: {file_path} ({e})") from e

    if not raw:
        raise ExtractionError(f"Datei ist leer: {file_path}")

    if suffix in SUPPORTED_IMAGE_TYPES:
        raw, media_type = _read_and_preprocess_image(file_path)
        b64 = base64.standard_b64encode(raw).decode("utf-8")
        return {
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": b64},
        }
    if suffix in SUPPORTED_PDF_TYPES:
        b64 = base64.standard_b64encode(raw).decode("utf-8")
        return {
            "type": "document",
            "source": {"type": "base64", "media_type": SUPPORTED_PDF_TYPES[suffix], "data": b64},
        }

    unterstuetzt = sorted(set(SUPPORTED_IMAGE_TYPES) | set(SUPPORTED_PDF_TYPES))
    raise ExtractionError(
        f"Nicht unterstütztes Dateiformat '{suffix}'. Unterstützt: {', '.join(unterstuetzt)}"
    )


def _extract_via_anthropic(file_path: Path) -> dict[str, Any]:
    import anthropic

    content_block = _build_anthropic_content_block(file_path)

    try:
        client = get_client()
    except RuntimeError as e:
        raise ExtractionError(str(e)) from e

    try:
        response = client.messages.create(
            model=get_model(),
            max_tokens=2048,
            system=SYSTEM_PROMPT,
            output_config={
                "format": {"type": "json_schema", "schema": EXTRACTION_SCHEMA},
                "effort": "low",
            },
            messages=[{
                "role": "user",
                "content": [content_block, {"type": "text", "text": USER_INSTRUCTION}],
            }],
        )
    except anthropic.APITimeoutError as e:
        raise ExtractionError(f"Zeitüberschreitung bei der API-Anfrage: {e}") from e
    except anthropic.AuthenticationError as e:
        raise ExtractionError(
            f"API-Authentifizierung fehlgeschlagen - ANTHROPIC_API_KEY prüfen: {e}"
        ) from e
    except anthropic.RateLimitError as e:
        raise ExtractionError(f"API-Rate-Limit erreicht, bitte später erneut versuchen: {e}") from e
    except anthropic.APIStatusError as e:
        raise ExtractionError(f"API-Fehler ({e.status_code}): {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise ExtractionError(f"Netzwerkfehler - Internetverbindung prüfen: {e}") from e

    if response.stop_reason == "refusal":
        detail = ""
        if response.stop_details:
            detail = f" ({response.stop_details.category})"
        raise ExtractionError(f"Anfrage wurde vom Modell abgelehnt{detail}.")

    try:
        text_block = next(b.text for b in response.content if b.type == "text")
        return json.loads(text_block)
    except (StopIteration, json.JSONDecodeError) as e:
        raise ExtractionError(f"Modellantwort konnte nicht als JSON gelesen werden: {e}") from e


# --- Provider: Ollama (lokal) ------------------------------------------------


def _friendly_ollama_error(e: Exception) -> tuple[str, str | None]:
    """(Meldung, Hilfe-URL), nach Fehlertyp und Statuscode.

    Nicht nach Wörtern: "not found" steht auch in Startfehlern von Ollama.
    """
    import ollama as ollama_lib

    if isinstance(e, ConnectionError):
        return (
            "Konnte keine Verbindung zu Ollama herstellen. Läuft Ollama gerade? "
            f"Host: {get_ollama_host()} - starte Ollama (z. B. 'ollama serve' oder die "
            "Ollama-App unter Windows) und versuche es erneut.",
            "https://ollama.com/download/windows",
        )
    if isinstance(e, ollama_lib.ResponseError):
        if e.status_code == 404:
            model = get_ollama_model()
            return (
                f"Modell '{model}' ist in Ollama nicht installiert. "
                f"Installieren mit: ollama pull {model}",
                f"https://ollama.com/library/{model}",
            )
        return (
            f"Ollama meldet einen internen Fehler: {e.error} - hilft oft: Ollama "
            "neu installieren (überschreibt eine kaputte/unvollständige Installation).",
            "https://ollama.com/download/windows",
        )
    return (f"Ollama-Fehler: {e}", None)


def _ist_verbindungsfehler(e: Exception) -> bool:
    """Server weg oder Verbindung abgerissen."""
    if isinstance(e, (ConnectionError, TimeoutError)):
        return True
    try:
        import httpx

        return isinstance(e, httpx.TransportError)
    except ImportError:
        return False


# Wird von der GUI gesetzt, um Statusmeldungen der Selbstheilung anzuzeigen.
status_hook: Callable[[str], None] | None = None


def _ollama_erholen() -> bool:
    """Startet Ollama neu, falls es nicht läuft. Wirft nie."""
    try:
        from ollama_bootstrap import erholen

        return erholen(get_ollama_host(), status_cb=status_hook or (lambda _m: None))
    except Exception as e:  # noqa: BLE001
        logger.warning("Ollama-Selbstheilung fehlgeschlagen: %s", e)
        return False


@functools.lru_cache(maxsize=1)
def _max_pdf_dpi() -> int:
    """Passende PDF-Auflösung für diese Grafikkarte (einmal je Programmlauf ermittelt)."""
    from hardware_check import analysiere_system, empfohlene_pdf_dpi

    dpi = empfohlene_pdf_dpi(analysiere_system())
    logger.info("PDF-Seiten gehen mit höchstens %s dpi an das lokale Modell", dpi)
    return dpi


def _extract_via_ollama(file_path: Path) -> dict[str, Any]:
    suffix = file_path.suffix.lower()
    if suffix in SUPPORTED_PDF_TYPES:
        # Gerenderte PDF-Seiten brauchen keine Fotokorrektur.
        max_dpi = _max_pdf_dpi()
        bilder = _pdf_seiten_als_png(file_path, max_dpi=max_dpi)
        dpi = min(_dpi_fuer_seitenanzahl(len(bilder)), max_dpi)
        num_ctx = (
            _num_ctx_fuer_mehrseitige_anfrage(len(bilder), dpi)
            if len(bilder) > 1
            else get_ollama_num_ctx()
        )
    else:
        raw, _media_type = _read_and_preprocess_image(file_path)
        bilder = [raw]
        num_ctx = get_ollama_num_ctx()

    try:
        import ollama as ollama_lib
    except ImportError as e:
        raise ExtractionError(
            "Das Python-Paket 'ollama' ist nicht installiert. "
            "Installieren mit: pip install ollama"
        ) from e

    client = ollama_lib.Client(host=get_ollama_host())

    try:
        response = client.chat(
            model=get_ollama_model(),
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": USER_INSTRUCTION, "images": bilder},
            ],
            format=OLLAMA_SCHEMA,
            # 4096 Tokens reichen für Prompt und Bild oft nicht.
            options={"temperature": 0.1, "num_ctx": num_ctx},
        )
    except Exception as e:
        logger.error("Ollama-Aufruf fehlgeschlagen für %s: %r", file_path.name, e)
        meldung, hilfe_url = _friendly_ollama_error(e)
        raise ExtractionError(meldung, hilfe_url, verbindung=_ist_verbindungsfehler(e)) from e

    content = response["message"]["content"]
    try:
        return json.loads(content)
    except json.JSONDecodeError as e:
        raise ExtractionError(
            f"Antwort des lokalen Modells konnte nicht als JSON gelesen werden: {e}"
        ) from e


# --- Öffentliche API ----------------------------------------------------------


def berechne_datei_hash(file_path: str | Path) -> str:
    """SHA-256 der Datei, blockweise gelesen."""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def extract_document(file_path: str | Path) -> ExtractionResult:
    """Analysiert eine Datei. Jeder erwartbare Fehler wird zu ExtractionError."""
    path = Path(file_path)
    if not path.is_file():
        raise ExtractionError(f"Datei nicht gefunden: {path}")

    provider = get_provider()
    if provider == "ollama":
        try:
            data = _extract_via_ollama(path)
        except ExtractionError as e:
            # Ollama ist weg: einmal neu starten und noch einmal versuchen.
            if not e.verbindung or not _ollama_erholen():
                raise
            logger.info("Ollama wieder erreichbar - zweiter Versuch für %s", path.name)
            data = _extract_via_ollama(path)
    elif provider == "anthropic":
        data = _extract_via_anthropic(path)
    else:
        raise ExtractionError(
            f"Unbekannter Provider '{provider}' (BRIEFLY_PROVIDER). Erlaubt: ollama, anthropic."
        )

    data = _normalize_nullable_fields(data)
    data = _normalize_dates(data)
    data = _normalize_termin(data)
    _validate_result(data)

    logger.info(
        "Extraktion OK (%s): %s -> Absender=%r Kategorie=%s hat_frist=%s art=%s frist_datum=%s konfidenz=%.2f",
        provider, path.name, data.get("absender"), data.get("kategorie"),
        data.get("hat_frist"), data.get("frist_art"), data.get("frist_datum"), data.get("konfidenz"),
    )

    return ExtractionResult(data=data, quelle_datei=path)
