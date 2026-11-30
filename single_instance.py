"""Verhindert doppelte Instanzen.

Die erste hält ein Windows-Mutex, eine zweite bittet sie, ihr Fenster zu zeigen.
Der Name enthält den Programmordner, getrennte Kopien stören sich nicht.
"""
from __future__ import annotations

import ctypes
import hashlib
import sys
from ctypes import wintypes
from pathlib import Path

from app_paths import app_base_dir

_ERROR_ALREADY_EXISTS = 183
_WAIT_OBJECT_0 = 0


def name_fuer_ordner(ordner: Path | None = None) -> str:
    """Name der Sperre für einen Datenordner (ohne Angabe: der eigene)."""
    kennung = hashlib.sha256(str(ordner or app_base_dir()).casefold().encode("utf-8")).hexdigest()[:16]
    return f"Briefly-{kennung}"


class SingleInstance:
    def __init__(self, name: str | None = None) -> None:
        self.already_running = False
        self._mutex = None
        self._event = None
        self._k32 = None
        if sys.platform != "win32":
            return

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateEventW.restype = wintypes.HANDLE
        k32.SetEvent.argtypes = [wintypes.HANDLE]
        k32.SetEvent.restype = wintypes.BOOL
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        self._k32 = k32

        name = name or name_fuer_ordner()
        self._mutex = k32.CreateMutexW(None, False, f"Local\\{name}-mutex")
        self.already_running = ctypes.get_last_error() == _ERROR_ALREADY_EXISTS
        # Auto-Reset-Ereignis: einmal gesetzt, wird es vom ersten erfolgreichen Warten zurückgesetzt.
        self._event = k32.CreateEventW(None, False, False, f"Local\\{name}-zeigen")

    def signal_existing(self) -> None:
        """Bittet die bereits laufende Instanz, ihr Fenster zu zeigen."""
        if self._k32 is not None and self._event:
            self._k32.SetEvent(self._event)

    def anfrage_pruefen(self) -> bool:
        """True genau einmal pro signal_existing()-Aufruf einer zweiten Instanz."""
        if self._k32 is None or not self._event:
            return False
        return self._k32.WaitForSingleObject(self._event, 0) == _WAIT_OBJECT_0

    def close(self) -> None:
        if self._k32 is None:
            return
        for handle in (self._event, self._mutex):
            if handle:
                self._k32.CloseHandle(handle)
        self._event = self._mutex = None
