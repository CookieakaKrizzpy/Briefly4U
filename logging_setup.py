"""Logdatei mit Rotation (1 MB, drei alte Stände). Unbehandelte Fehler landen
darin, die .exe hat keine Konsole.
"""
from __future__ import annotations

import logging
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_MAX_BYTES = 1_000_000
LOG_BACKUP_COUNT = 3
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def create_file_handler(
    log_file: Path, max_bytes: int = LOG_MAX_BYTES, backup_count: int = LOG_BACKUP_COUNT
) -> RotatingFileHandler:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    return RotatingFileHandler(log_file, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8")


def setup_logging(log_dir: Path, dateiname: str = "briefly.log") -> None:
    """dateiname: zwei Programme in derselben Datei brächen das Rotieren."""
    handlers: list[logging.Handler] = [create_file_handler(log_dir / dateiname)]
    # Ohne Konsole ist sys.stderr None.
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, handlers=handlers)
    install_exception_hooks()


def install_exception_hooks() -> None:
    log = logging.getLogger("briefly.unbehandelt")
    urspruenglicher_hook = sys.excepthook

    def haupt_hook(exc_type, exc, tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            urspruenglicher_hook(exc_type, exc, tb)
            return
        log.critical("Unbehandelte Ausnahme", exc_info=(exc_type, exc, tb))

    def thread_hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is SystemExit:
            return
        name = args.thread.name if args.thread else "unbekannt"
        log.error("Unbehandelte Ausnahme im Thread '%s'", name, exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = haupt_hook
    threading.excepthook = thread_hook
