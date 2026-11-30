"""Passwörter im Windows-Anmeldeinformationsspeicher, damit sie weder in
Sicherungen noch im Support-Export landen.
"""
from __future__ import annotations

PRAEFIX = "Briefly:"
_NICHT_GEFUNDEN = 1168  # ERROR_NOT_FOUND


class GeheimnisFehler(Exception):
    """Der Passwortspeicher ist nicht nutzbar."""


def _win32cred():
    try:
        import pywintypes
        import win32cred
    except ImportError as e:
        raise GeheimnisFehler("Der Windows-Passwortspeicher ist nicht verfügbar.") from e
    return win32cred, pywintypes


def speichern(name: str, wert: str) -> None:
    win32cred, pywintypes = _win32cred()
    try:
        win32cred.CredWrite(
            {
                "Type": win32cred.CRED_TYPE_GENERIC,
                "TargetName": PRAEFIX + name,
                "UserName": "Briefly",
                "CredentialBlob": wert,
                "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
            },
            0,
        )
    except pywintypes.error as e:
        raise GeheimnisFehler(f"Das Passwort konnte nicht gespeichert werden: {e.strerror}") from e


def lesen(name: str) -> str | None:
    """Das gespeicherte Passwort oder None, falls keines hinterlegt ist."""
    win32cred, pywintypes = _win32cred()
    try:
        eintrag = win32cred.CredRead(PRAEFIX + name, win32cred.CRED_TYPE_GENERIC)
    except pywintypes.error as e:
        if e.winerror == _NICHT_GEFUNDEN:
            return None
        raise GeheimnisFehler(f"Das Passwort konnte nicht gelesen werden: {e.strerror}") from e
    blob = eintrag.get("CredentialBlob")
    if isinstance(blob, bytes):
        return blob.decode("utf-16-le")
    return blob or None


def loeschen(name: str) -> None:
    win32cred, pywintypes = _win32cred()
    try:
        win32cred.CredDelete(PRAEFIX + name, win32cred.CRED_TYPE_GENERIC, 0)
    except pywintypes.error as e:
        if e.winerror != _NICHT_GEFUNDEN:
            raise GeheimnisFehler(f"Das Passwort konnte nicht gelöscht werden: {e.strerror}") from e
