from __future__ import annotations

import pytest

from extraction import _normalize_date_string


class TestBereitsIsoFormat:
    def test_iso_datum_bleibt_unveraendert(self):
        assert _normalize_date_string("2026-03-15") == "2026-03-15"


class TestNumerischesDeutschesFormat:
    @pytest.mark.parametrize(
        "eingabe,erwartet",
        [
            ("15.03.2026", "2026-03-15"),
            ("15.3.2026", "2026-03-15"),
            ("15.3.26", "2026-03-15"),
            ("15/03/2026", "2026-03-15"),
            ("15-03-2026", "2026-03-15"),
        ],
    )
    def test_numerisches_format_wird_umgewandelt(self, eingabe, erwartet):
        assert _normalize_date_string(eingabe) == erwartet

    def test_datum_eingebettet_in_ort_den_praefix(self):
        """Datum mit Ort davor, wie in Geschäftsbriefen üblich."""
        assert _normalize_date_string("München, den 06.09.2024") == "2024-09-06"

    def test_datum_eingebettet_mit_label(self):
        assert _normalize_date_string("Datum: 06.09.2024") == "2024-09-06"


class TestAusgeschriebenerMonatsname:
    @pytest.mark.parametrize(
        "eingabe,erwartet",
        [
            ("15. März 2026", "2026-03-15"),
            ("15 März 2026", "2026-03-15"),
            ("5. Mrz 26", "2026-03-05"),
            ("1. Dezember 2025", "2025-12-01"),
            ("3. Jan 2026", "2026-01-03"),
        ],
    )
    def test_wortmonat_wird_umgewandelt(self, eingabe, erwartet):
        assert _normalize_date_string(eingabe) == erwartet

    def test_wortmonat_eingebettet_in_ort_den_praefix(self):
        assert _normalize_date_string("München, den 15. März 2026") == "2026-03-15"


class TestKeinFalscherTreffer:
    def test_zahl_ohne_trenner_wird_nicht_als_datum_erkannt(self):
        """Eine Rechnungs-/Kundennummer o.ä. darf nicht versehentlich als
        Datum missinterpretiert werden."""
        text = "Rechnungsnummer 15032026"
        assert _normalize_date_string(text) == text

    def test_ungueltiges_datum_bleibt_unveraendert(self):
        text = "32.13.2026"  # Tag/Monat existieren nicht
        assert _normalize_date_string(text) == text

    def test_unverstaendlicher_text_bleibt_unveraendert(self):
        text = "kein datum erkennbar"
        assert _normalize_date_string(text) == text


class TestRandfaelle:
    def test_leerer_string_bleibt_leer(self):
        assert _normalize_date_string("") == ""

    def test_none_bleibt_none(self):
        assert _normalize_date_string(None) is None

    def test_nicht_string_wert_bleibt_unveraendert(self):
        assert _normalize_date_string(42) == 42
