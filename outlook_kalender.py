"""Termine per COM in das lokale Outlook schreiben.

Die EntryID wird gespeichert, damit Änderungen denselben Termin treffen.
Ist Outlook nicht verfügbar, gibt es OutlookError.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from database import Frist
from reminders import termin_beginn

logger = logging.getLogger(__name__)

# Konstanten aus dem Outlook-Objektmodell, so braucht es keine Typbibliothek.
_OL_APPOINTMENT_ITEM = 1
_OL_FOLDER_CALENDAR = 9
_OL_FREE = 0
_OL_BUSY = 2


class OutlookError(Exception):
    """Outlook-Synchronisation fehlgeschlagen, etwa weil Outlook fehlt
    oder kein Mail-Profil eingerichtet."""


# Hier stehen die eingerichteten Mail-Profile in der Registry.
_PROFIL_REGISTRY_PFADE = (
    r"Software\Microsoft\Windows Messaging Subsystem\Profiles",
    r"Software\Microsoft\Windows NT\CurrentVersion\Windows Messaging Subsystem\Profiles",
)


def _hat_konfiguriertes_profil() -> bool:
    """Ob ein Outlook-Profil eingerichtet ist.

    Ohne Profil öffnet Dispatch() den Einrichtungsassistenten und der nächste
    Aufruf bleibt hängen. Das trifft auch Rechner mit neuem Outlook und leerem
    klassischem.
    """
    import winreg

    for pfad in _PROFIL_REGISTRY_PFADE:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, pfad) as schluessel:
                if winreg.QueryInfoKey(schluessel)[0] > 0:  # mind. ein Unterschlüssel = mind. ein Profil
                    return True
        except OSError:
            continue
    return False


def ist_verfuegbar() -> bool:
    """Ob Outlook angesteuert werden kann. Der Kalender selbst wird nicht geprüft."""
    try:
        import win32com.client  # noqa: F401
    except ImportError:
        return False

    try:
        _outlook_app()
    except Exception:
        return False
    return True


def _outlook_app():
    import win32com.client

    if not _hat_konfiguriertes_profil():
        raise OutlookError(
            "In Outlook ist kein E-Mail-Konto eingerichtet - Briefly kann Termine deshalb nicht "
            "eintragen. Falls du bereits das neue Outlook nutzt: das unterstützt die für Briefly "
            "nötige Automatisierung (noch) nicht, nur das klassische Outlook. Entweder dort einmalig "
            "dasselbe Konto einrichten (synct danach automatisch mit dem neuen Outlook), oder "
            "stattdessen die Thunderbird-Anbindung nutzen."
        )

    try:
        return win32com.client.Dispatch("Outlook.Application")
    except Exception as e:
        raise OutlookError(
            "Outlook konnte nicht angesteuert werden. Ist Outlook auf diesem "
            "Rechner installiert und mit einem Mail-Profil eingerichtet?"
        ) from e


def _kalender_ordner():
    app = _outlook_app()
    try:
        namespace = app.GetNamespace("MAPI")
        return namespace.GetDefaultFolder(_OL_FOLDER_CALENDAR)
    except Exception as e:
        raise OutlookError(f"Outlook-Kalenderordner konnte nicht geöffnet werden: {e}") from e


def _finde_termin(ordner, outlook_item_id: str):
    try:
        return ordner.Items.Item(outlook_item_id)
    except Exception:
        # Termin wurde in Outlook gelöscht: neu anlegen.
        return None


def eintrag_synchronisieren(frist: Frist) -> str:
    """Legt den Termin an oder aktualisiert ihn und liefert die EntryID."""
    try:
        frist_datum = date.fromisoformat(frist.frist_datum)
    except ValueError as e:
        raise OutlookError(f"Ungültiges Fristdatum für Outlook-Termin: {frist.frist_datum!r}") from e

    ordner = _kalender_ordner()
    termin = _finde_termin(ordner, frist.outlook_item_id) if frist.outlook_item_id else None

    try:
        if termin is None:
            termin = ordner.Items.Add(_OL_APPOINTMENT_ITEM)

        name = "Termin" if frist.ist_termin else f"Frist: {frist.frist_art or 'Frist'}"
        termin.Subject = f"{name} - {frist.absender or ''}".strip(" -")
        termin.Body = f"Dokument: {frist.dateipfad}"
        beginn = termin_beginn(frist)
        if beginn:
            termin.AllDayEvent = False
            termin.Start = beginn.strftime("%m/%d/%Y %H:%M")
            termin.Duration = 60  # Minuten
            termin.BusyStatus = _OL_BUSY
        else:
            termin.AllDayEvent = True
            termin.Start = frist_datum.strftime("%m/%d/%Y")
            termin.End = (frist_datum + timedelta(days=1)).strftime("%m/%d/%Y")
            termin.BusyStatus = _OL_FREE
        if frist.ist_termin:
            termin.Location = frist.ort or ""
        termin.ReminderSet = True
        termin.ReminderMinutesBeforeStart = 24 * 60  # 1 Tag vorher
        termin.Save()
        return str(termin.EntryID)
    except Exception as e:
        raise OutlookError(f"Outlook-Termin konnte nicht gespeichert werden: {e}") from e


def eintrag_entfernen(outlook_item_id: str) -> None:
    """Löscht einen zuvor angelegten Outlook-Termin. Kein Fehler, falls er in
    Outlook bereits (z.B. manuell) gelöscht wurde."""
    ordner = _kalender_ordner()
    termin = _finde_termin(ordner, outlook_item_id)
    if termin is None:
        return
    try:
        termin.Delete()
    except Exception as e:
        raise OutlookError(f"Outlook-Termin konnte nicht gelöscht werden: {e}") from e
