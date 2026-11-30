"""Kalendereinträge für iCloud und E-Mail.

Sie verlassen den Rechner und enthalten deshalb nur Art und Datum (bei
Terminen die Uhrzeit), Absender und Ort nur auf Wunsch.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from database import Frist
from reminders import termin_beginn

PRODID = "-//Briefly//Fristen//DE"
# Erinnerungen 7 Tage vorher und am Vortag um 9 Uhr, gerechnet ab 00:00 Uhr.
ERINNERUNGEN = (("-P6DT15H", "Frist in 7 Tagen"), ("-PT15H", "Frist morgen"))
TERMIN_TAGE = (("-P6DT15H", "Termin in 7 Tagen"), ("-PT15H", "Termin morgen"))
TERMIN_MIT_UHRZEIT = (("-P1D", "Termin morgen"), ("-PT2H", "Termin in 2 Stunden"))
_MAX_ZEILE_BYTES = 75


def titel(frist: Frist, mit_absender: bool) -> str:
    text = "Termin" if frist.ist_termin else f"Frist: {frist.frist_art or 'Frist'}"
    if mit_absender and frist.absender:
        text += f" - {frist.absender}"
    return text


def _escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
        .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "")
    )


def _falten(zeile: str) -> list[str]:
    """Zeilen über 75 Byte umbrechen (RFC 5545), ohne UTF-8-Zeichen zu zerteilen."""
    teile: list[str] = []
    aktuell = ""
    for zeichen in zeile:
        if len((aktuell + zeichen).encode("utf-8")) > _MAX_ZEILE_BYTES:
            teile.append(aktuell)
            aktuell = " "  # Fortsetzungszeilen beginnen mit einem Leerzeichen
        aktuell += zeichen
    teile.append(aktuell)
    return teile


def ereignis(frist: Frist, uid: str, mit_absender: bool, jetzt: datetime | None = None) -> list[str]:
    """VEVENT-Zeilen einer Frist. Wirft ValueError bei unlesbarem Datum."""
    tag = date.fromisoformat(frist.frist_datum)
    jetzt = jetzt or datetime.now(timezone.utc)
    beginn = termin_beginn(frist)
    if beginn:
        zeitraum = [f"DTSTART:{beginn:%Y%m%dT%H%M%S}", f"DTEND:{beginn + timedelta(hours=1):%Y%m%dT%H%M%S}"]
        erinnerungen = TERMIN_MIT_UHRZEIT
    else:
        zeitraum = [f"DTSTART;VALUE=DATE:{tag.strftime('%Y%m%d')}",
                    f"DTEND;VALUE=DATE:{(tag + timedelta(days=1)).strftime('%Y%m%d')}"]
        erinnerungen = TERMIN_TAGE if frist.ist_termin else ERINNERUNGEN
    zeilen = [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{jetzt.strftime('%Y%m%dT%H%M%SZ')}",
        *zeitraum,
        f"SUMMARY:{_escape(titel(frist, mit_absender))}",
        "DESCRIPTION:Aus Briefly",
        # Nur ein Termin mit Uhrzeit belegt Zeit im Kalender.
        f"TRANSP:{'OPAQUE' if beginn else 'TRANSPARENT'}",
    ]
    if mit_absender and frist.ist_termin and frist.ort:
        zeilen.append(f"LOCATION:{_escape(frist.ort)}")
    for ausloeser, text in erinnerungen:
        zeilen += ["BEGIN:VALARM", f"TRIGGER:{ausloeser}", "ACTION:DISPLAY", f"DESCRIPTION:{text}", "END:VALARM"]
    zeilen.append("END:VEVENT")
    return zeilen


def kalender(ereignisse: list[list[str]], methode: str | None = None) -> str:
    zeilen = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODID}", "CALSCALE:GREGORIAN"]
    if methode:
        zeilen.append(f"METHOD:{methode}")
    for ereignis_zeilen in ereignisse:
        zeilen += ereignis_zeilen
    zeilen.append("END:VCALENDAR")
    return "\r\n".join(teil for zeile in zeilen for teil in _falten(zeile)) + "\r\n"
