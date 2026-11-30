"""Ohne echtes Outlook: Dispatch ist gemockt, weil er ohne Mail-Profil hängen bleibt."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

import outlook_kalender
from database import Frist
from outlook_kalender import OutlookError, eintrag_synchronisieren, ist_verfuegbar


def _frist(**overrides) -> Frist:
    basis = dict(
        id=1, dokument_id=None, dateipfad="/z/brief.jpg", absender="Finanzamt",
        frist_datum="2026-09-15", frist_art="Widerspruch", erledigt=False,
        erinnerung_gesendet_am=None, erstellt_am="2026-09-01T10:00:00", outlook_item_id=None,
    )
    basis.update(overrides)
    return Frist(**basis)


def test_ist_verfuegbar_true_wenn_profil_und_com_dispatch_klappen(monkeypatch):
    import win32com.client

    monkeypatch.setattr(outlook_kalender, "_hat_konfiguriertes_profil", lambda: True)
    monkeypatch.setattr(win32com.client, "Dispatch", lambda _prog_id: MagicMock())
    assert ist_verfuegbar() is True


def test_ist_verfuegbar_false_wenn_com_dispatch_fehlschlaegt(monkeypatch):
    import win32com.client

    def kaputt(_prog_id):
        raise Exception("Outlook nicht ansteuerbar")

    monkeypatch.setattr(outlook_kalender, "_hat_konfiguriertes_profil", lambda: True)
    monkeypatch.setattr(win32com.client, "Dispatch", kaputt)
    assert ist_verfuegbar() is False


def test_ungueltiges_datum_wirft_outlook_error_vor_jedem_com_zugriff():
    with pytest.raises(OutlookError):
        eintrag_synchronisieren(_frist(frist_datum="kein-datum"))


class TestHatKonfiguriertesProfil:
    """Ohne Mail-Profil darf Outlook nicht angesprochen werden."""

    def test_kein_profil_registriert_gibt_false(self, monkeypatch):
        import winreg

        def kein_schluessel(*a, **k):
            raise OSError("Schlüssel nicht gefunden")

        monkeypatch.setattr(winreg, "OpenKey", kein_schluessel)
        assert outlook_kalender._hat_konfiguriertes_profil() is False

    def test_leerer_profil_schluessel_ohne_unterschluessel_gibt_false(self, monkeypatch):
        import winreg

        schluessel_mock = MagicMock()
        schluessel_mock.__enter__.return_value = schluessel_mock
        schluessel_mock.__exit__.return_value = False
        monkeypatch.setattr(winreg, "OpenKey", lambda *a, **k: schluessel_mock)
        monkeypatch.setattr(winreg, "QueryInfoKey", lambda k: (0, 0, 0))  # 0 Unterschlüssel = kein Profil

        assert outlook_kalender._hat_konfiguriertes_profil() is False

    def test_vorhandenes_profil_gibt_true(self, monkeypatch):
        import winreg

        schluessel_mock = MagicMock()
        schluessel_mock.__enter__.return_value = schluessel_mock
        schluessel_mock.__exit__.return_value = False
        monkeypatch.setattr(winreg, "OpenKey", lambda *a, **k: schluessel_mock)
        monkeypatch.setattr(winreg, "QueryInfoKey", lambda k: (1, 0, 0))  # 1 Unterschlüssel = ein Profil

        assert outlook_kalender._hat_konfiguriertes_profil() is True


class TestOutlookAppOhneProfil:
    def test_wirft_klare_fehlermeldung_ohne_dispatch_aufzurufen(self, monkeypatch):
        import win32com.client

        aufgerufen = []
        monkeypatch.setattr(outlook_kalender, "_hat_konfiguriertes_profil", lambda: False)
        monkeypatch.setattr(win32com.client, "Dispatch", lambda _prog_id: aufgerufen.append(True))

        with pytest.raises(OutlookError, match="kein E-Mail-Konto eingerichtet"):
            outlook_kalender._outlook_app()

        assert aufgerufen == []  # Dispatch wurde nicht aufgerufen
