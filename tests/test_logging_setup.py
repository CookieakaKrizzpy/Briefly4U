"""Tests für logging_setup.py."""
from __future__ import annotations

import logging
import sys
import threading
from logging.handlers import RotatingFileHandler

import pytest

import logging_setup


def test_handler_ist_rotierend_mit_begrenzter_groesse(tmp_path):
    handler = logging_setup.create_file_handler(tmp_path / "logs" / "briefly.log")
    try:
        assert isinstance(handler, RotatingFileHandler)
        assert handler.maxBytes == logging_setup.LOG_MAX_BYTES
        assert handler.backupCount == logging_setup.LOG_BACKUP_COUNT
        assert (tmp_path / "logs").is_dir()  # Ordner wird angelegt
    finally:
        handler.close()


def test_log_wird_rotiert_und_alte_staende_sind_begrenzt(tmp_path):
    datei = tmp_path / "briefly.log"
    handler = logging_setup.create_file_handler(datei, max_bytes=2000, backup_count=2)
    log = logging.getLogger("test.rotation")
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    try:
        for i in range(300):
            log.info("Zeile %s mit etwas Fülltext, damit die Datei schnell wächst", i)
    finally:
        log.removeHandler(handler)
        handler.close()

    assert (tmp_path / "briefly.log.1").is_file()
    assert (tmp_path / "briefly.log.2").is_file()
    assert not (tmp_path / "briefly.log.3").exists()  # nur 2 Backups
    assert datei.stat().st_size <= 2500


@pytest.fixture
def hooks_wiederherstellen():
    haupt, thread = sys.excepthook, threading.excepthook
    yield
    sys.excepthook, threading.excepthook = haupt, thread


def test_unbehandelte_ausnahme_im_hauptthread_landet_im_log(hooks_wiederherstellen, caplog):
    logging_setup.install_exception_hooks()

    try:
        raise ValueError("kaputt")
    except ValueError:
        with caplog.at_level(logging.CRITICAL, logger="briefly.unbehandelt"):
            sys.excepthook(*sys.exc_info())

    assert any("Unbehandelte Ausnahme" in r.message and r.exc_info for r in caplog.records)


def test_keyboard_interrupt_geht_an_den_urspruenglichen_hook(hooks_wiederherstellen, monkeypatch):
    aufgerufen = []
    monkeypatch.setattr(sys, "excepthook", lambda *a: aufgerufen.append(a))
    logging_setup.install_exception_hooks()

    sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)

    assert len(aufgerufen) == 1


def test_ausnahme_in_hintergrund_thread_landet_im_log(hooks_wiederherstellen, caplog):
    logging_setup.install_exception_hooks()

    def kaputt():
        raise RuntimeError("Thread-Fehler")

    with caplog.at_level(logging.ERROR, logger="briefly.unbehandelt"):
        t = threading.Thread(target=kaputt, name="Analyse-Worker")
        t.start()
        t.join()

    treffer = [r for r in caplog.records if "Analyse-Worker" in r.getMessage()]
    assert treffer and treffer[0].exc_info is not None


def test_setup_logging_schreibt_in_die_datei(tmp_path, hooks_wiederherstellen):
    root = logging.getLogger()
    vorher = list(root.handlers)
    for h in vorher:
        root.removeHandler(h)
    try:
        logging_setup.setup_logging(tmp_path / "logs")
        logging.getLogger("test").info("Hallo Log")
        for h in root.handlers:
            h.flush()
        assert "Hallo Log" in (tmp_path / "logs" / "briefly.log").read_text(encoding="utf-8")
    finally:
        for h in list(root.handlers):
            root.removeHandler(h)
            h.close()
        for h in vorher:
            root.addHandler(h)
