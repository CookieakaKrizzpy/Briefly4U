"""Tests für support.py."""
from __future__ import annotations

import zipfile

import pytest

import support


def _logs(tmp_path):
    ordner = tmp_path / "logs"
    ordner.mkdir()
    (ordner / "briefly.log").write_text("aktuell", encoding="utf-8")
    (ordner / "briefly.log.1").write_text("alt", encoding="utf-8")
    (ordner / "andere.txt").write_text("gehoert nicht dazu", encoding="utf-8")
    return ordner


def test_zip_enthaelt_logs_und_systeminfo(tmp_path, isolierte_umgebung):
    ordner = _logs(tmp_path)

    ziel = support.logs_exportieren(tmp_path / "out" / "support.zip", ordner)

    with zipfile.ZipFile(ziel) as zf:
        namen = set(zf.namelist())
        assert namen == {"systeminfo.txt", "logs/briefly.log", "logs/briefly.log.1"}
        info = zf.read("systeminfo.txt").decode("utf-8")
    assert "Briefly:" in info and "Provider:" in info and "Ollama-Modell:" in info


def test_zip_enthaelt_nie_env_oder_api_key(tmp_path, isolierte_umgebung, monkeypatch):
    (isolierte_umgebung / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-GEHEIM\n", encoding="utf-8")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-GEHEIM")
    ordner = _logs(tmp_path)

    ziel = support.logs_exportieren(tmp_path / "support.zip", ordner)

    with zipfile.ZipFile(ziel) as zf:
        alles = b"".join(zf.read(n) for n in zf.namelist())
    assert b"sk-ant-GEHEIM" not in alles
    assert not any(n.endswith(".env") for n in zipfile.ZipFile(ziel).namelist())


def test_ohne_logordner_gibt_es_trotzdem_eine_zip_mit_systeminfo(tmp_path, isolierte_umgebung):
    ziel = support.logs_exportieren(tmp_path / "support.zip", tmp_path / "gibt-es-nicht")

    with zipfile.ZipFile(ziel) as zf:
        assert zf.namelist() == ["systeminfo.txt"]


def test_schreibfehler_wird_zu_support_fehler(tmp_path, isolierte_umgebung):
    blockiert = tmp_path / "datei.txt"
    blockiert.write_text("x")

    with pytest.raises(support.SupportFehler):
        support.logs_exportieren(blockiert / "unter" / "support.zip", tmp_path)
