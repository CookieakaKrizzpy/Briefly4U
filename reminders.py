"""Benachrichtigungen zu anstehenden Fristen und Export als .ics."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from pathlib import Path

from config import get_erinnerung_vorlauf_tage
from database import Database, Frist

logger = logging.getLogger(__name__)

PRUEF_INTERVALL_SEKUNDEN = 6 * 60 * 60  # alle 6 Stunden


class ReminderError(Exception):
    """Fehler bei Benachrichtigung oder Export."""


def _notification_text(frist: Frist) -> tuple[str, str]:
    heute = date.today()
    try:
        frist_datum = date.fromisoformat(frist.frist_datum)
        tage_verbleibend = (frist_datum - heute).days
    except ValueError:
        tage_verbleibend = None

    if frist.ist_termin:
        wann = ("heute" if tage_verbleibend == 0 else f"in {tage_verbleibend} Tag(en)"
                if tage_verbleibend is not None and tage_verbleibend > 0 else f"am {frist.frist_datum}")
        titel = f"Termin {wann}{f' um {frist.uhrzeit} Uhr' if frist.uhrzeit else ''}"
        text = f"{frist.absender or 'Unbekannter Absender'} - {frist.ort or Path(frist.dateipfad).name}"
        return titel, text

    if tage_verbleibend is not None and tage_verbleibend < 0:
        zeitangabe = f"seit {abs(tage_verbleibend)} Tag(en) überfällig!"
    elif tage_verbleibend == 0:
        zeitangabe = "heute fällig!"
    elif tage_verbleibend is not None:
        zeitangabe = f"in {tage_verbleibend} Tag(en) fällig"
    else:
        zeitangabe = f"fällig am {frist.frist_datum}"

    titel = f"Frist {zeitangabe}: {frist.frist_art or 'Frist'}"
    text = f"{frist.absender or 'Unbekannter Absender'} - {Path(frist.dateipfad).name}"
    return titel, text


def pruefe_und_benachrichtige(db: Database, vorlauf_tage: int | None = None) -> list[Frist]:
    """Meldet anstehende Fristen, jede höchstens einmal am Tag, und liefert sie zurück.

    Ohne vorlauf_tage gilt die aktuelle Einstellung.
    """
    if vorlauf_tage is None:
        vorlauf_tage = get_erinnerung_vorlauf_tage()
    faellig = db.faellige_fristen(innerhalb_tage=vorlauf_tage, inkl_abgelaufene=False)
    heute_iso = date.today().isoformat()

    benachrichtigt: list[Frist] = []
    for frist in faellig:
        if frist.erinnerung_gesendet_am == heute_iso:
            continue  # heute schon erinnert

        titel, text = _notification_text(frist)
        try:
            _sende_notification(titel, text)
        except Exception as e:
            logger.warning("Notification konnte nicht angezeigt werden (Frist #%s): %s", frist.id, e)

        db.markiere_erinnerung_gesendet(frist.id)
        benachrichtigt.append(frist)
        logger.info("Erinnerung gesendet: %s", titel)

    return benachrichtigt


def _sende_notification(titel: str, text: str) -> None:
    from plyer import notification

    notification.notify(
        title=titel,
        message=text,
        app_name="Briefly",
        timeout=15,
    )


def _ics_escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def termin_beginn(frist: Frist) -> datetime | None:
    """Datum und Uhrzeit eines Termins; None bei Fristen oder ohne Uhrzeit."""
    if not (frist.ist_termin and frist.uhrzeit):
        return None
    try:
        return datetime.fromisoformat(f"{frist.frist_datum}T{frist.uhrzeit}")
    except ValueError:
        return None


def _frist_zu_vevent_zeilen(frist: Frist) -> list[str]:
    """VEVENT-Zeilen für eine Frist."""
    try:
        frist_datum = date.fromisoformat(frist.frist_datum)
    except ValueError as e:
        raise ReminderError(f"Ungültiges Fristdatum für ICS-Export: {frist.frist_datum!r}") from e

    dtstamp = datetime.now().strftime("%Y%m%dT%H%M%SZ")
    beginn = termin_beginn(frist)
    if beginn:  # Termin mit Uhrzeit: eine Stunde, ohne Zeitzone (Ortszeit)
        zeitraum = [f"DTSTART:{beginn:%Y%m%dT%H%M%S}", f"DTEND:{beginn + timedelta(hours=1):%Y%m%dT%H%M%S}"]
    else:
        zeitraum = [f"DTSTART;VALUE=DATE:{frist_datum:%Y%m%d}",
                    f"DTEND;VALUE=DATE:{frist_datum + timedelta(days=1):%Y%m%d}"]

    name = "Termin" if frist.ist_termin else f"Frist: {frist.frist_art or 'Frist'}"
    summary = _ics_escape(f"{name} - {frist.absender or ''}".strip(" -"))
    description = _ics_escape(f"Dokument: {frist.dateipfad}")
    uid = f"briefly-frist-{frist.id}@lokal"

    return [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{dtstamp}",
        *zeitraum,
        f"SUMMARY:{summary}",
        f"DESCRIPTION:{description}",
        *([f"LOCATION:{_ics_escape(frist.ort)}"] if frist.ist_termin and frist.ort else []),
        "BEGIN:VALARM",
        "TRIGGER:-P1D",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{'Termin morgen' if frist.ist_termin else 'Frist morgen fällig'}",
        "END:VALARM",
        *(["BEGIN:VALARM", "TRIGGER:-PT2H", "ACTION:DISPLAY", "DESCRIPTION:Termin in 2 Stunden", "END:VALARM"]
          if beginn else []),
        "END:VEVENT",
    ]


def frist_als_ics(frist: Frist, ziel_datei: str | Path) -> Path:
    """Exportiert eine einzelne Frist als .ics-Datei (ganztägiger Termin)
    zum Import in einen beliebigen Kalender."""
    ziel_pfad = Path(ziel_datei)
    ics_inhalt = "\r\n".join([
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Briefly//Fristenverwaltung//DE",
        "CALSCALE:GREGORIAN",
        *_frist_zu_vevent_zeilen(frist),
        "END:VCALENDAR",
        "",
    ])

    try:
        ziel_pfad.write_text(ics_inhalt, encoding="utf-8")
    except OSError as e:
        raise ReminderError(f".ics-Datei konnte nicht geschrieben werden: {e}") from e

    logger.info("Frist #%s als .ics exportiert: %s", frist.id, ziel_pfad)
    return ziel_pfad


def fristen_ics_inhalt(fristen: list[Frist]) -> str:
    """Kalender als .ics-Text, für Export und Feed.

    Ungültige Fristen werden übersprungen, leer ergibt einen leeren Kalender.
    """
    vevents: list[str] = []
    for frist in fristen:
        try:
            vevents.extend(_frist_zu_vevent_zeilen(frist))
        except ReminderError:
            logger.warning("Frist #%s übersprungen (ungültiges Datum)", frist.id)

    return "\r\n".join([
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Briefly//Fristenverwaltung//DE",
        "CALSCALE:GREGORIAN",
        *vevents,
        "END:VCALENDAR",
        "",
    ])


def fristen_als_ics(fristen: list[Frist], ziel_datei: str | Path) -> Path:
    """Exportiert mehrere Fristen in eine .ics-Datei."""
    ziel_pfad = Path(ziel_datei)
    ics_inhalt = fristen_ics_inhalt(fristen)
    if "BEGIN:VEVENT" not in ics_inhalt:
        raise ReminderError("Keine gültigen Fristen zum Exportieren vorhanden.")

    try:
        ziel_pfad.write_text(ics_inhalt, encoding="utf-8")
    except OSError as e:
        raise ReminderError(f".ics-Datei konnte nicht geschrieben werden: {e}") from e

    logger.info("%s Frist(en) als gemeinsame .ics exportiert: %s", len(fristen), ziel_pfad)
    return ziel_pfad
