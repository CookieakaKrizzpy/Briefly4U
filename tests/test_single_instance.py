"""Tests für single_instance.py."""
from __future__ import annotations

import sys
import uuid

import pytest

from single_instance import SingleInstance

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="nutzt Windows-Mutex")


@pytest.fixture
def name():
    return f"BrieflyTest-{uuid.uuid4().hex}"


def test_erste_instanz_laeuft_nicht_schon(name):
    erste = SingleInstance(name)
    try:
        assert erste.already_running is False
    finally:
        erste.close()


def test_zweite_instanz_erkennt_die_erste(name):
    erste = SingleInstance(name)
    zweite = SingleInstance(name)
    try:
        assert zweite.already_running is True
    finally:
        zweite.close()
        erste.close()


def test_nach_beenden_der_ersten_darf_eine_neue_starten(name):
    erste = SingleInstance(name)
    erste.close()
    neue = SingleInstance(name)
    try:
        assert neue.already_running is False
    finally:
        neue.close()


def test_zweite_instanz_kann_erste_zum_fenster_zeigen_auffordern(name):
    erste = SingleInstance(name)
    zweite = SingleInstance(name)
    try:
        assert erste.anfrage_pruefen() is False
        zweite.signal_existing()
        assert erste.anfrage_pruefen() is True
        assert erste.anfrage_pruefen() is False  # genau einmal pro Signal
    finally:
        zweite.close()
        erste.close()


def test_verschiedene_namen_blockieren_sich_nicht(name):
    a = SingleInstance(name + "-a")
    b = SingleInstance(name + "-b")
    try:
        assert a.already_running is False and b.already_running is False
    finally:
        a.close()
        b.close()


def test_standardname_haengt_vom_programmordner_ab(monkeypatch, tmp_path):
    import single_instance

    monkeypatch.setattr(single_instance, "app_base_dir", lambda: tmp_path / "a")
    name_a = single_instance.name_fuer_ordner()
    monkeypatch.setattr(single_instance, "app_base_dir", lambda: tmp_path / "b")
    assert single_instance.name_fuer_ordner() != name_a


def test_zweiter_prozess_erkennt_die_laufende_instanz(name):
    """Der echte Anwendungsfall: ein zweiter Doppelklick = ein zweiter Prozess."""
    import subprocess
    from pathlib import Path

    projekt = Path(__file__).resolve().parent.parent
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from single_instance import SingleInstance; s = SingleInstance(sys.argv[2]); "
        "print(s.already_running); s.signal_existing()"
    )
    erste = SingleInstance(name)
    try:
        ergebnis = subprocess.run(
            [sys.executable, "-c", code, str(projekt), name], capture_output=True, text=True, timeout=30
        )
        assert ergebnis.stdout.strip() == "True"
        assert erste.anfrage_pruefen() is True  # der zweite Prozess hat das Signal gesetzt
    finally:
        erste.close()
