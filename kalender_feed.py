"""Lokaler .ics-Feed, den Thunderbird als Netzwerkkalender abonniert
(http://127.0.0.1:<port>/fristen.ics). Läuft nur, solange Briefly läuft.
"""
from __future__ import annotations

import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from database import Database
from reminders import fristen_ics_inhalt

logger = logging.getLogger(__name__)

STANDARD_PORT = 8420
FEED_PFAD = "/fristen.ics"

_httpd: ThreadingHTTPServer | None = None
_thread: threading.Thread | None = None
_db: Database | None = None


class _FeedFehler(Exception):
    """Feed-Server konnte nicht gestartet werden (z.B. Port belegt)."""


def _mache_handler(db: Database) -> type[BaseHTTPRequestHandler]:
    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (von BaseHTTPRequestHandler vorgegeben)
            if self.path.split("?", 1)[0] != FEED_PFAD:
                self.send_error(404, "Nicht gefunden")
                return
            try:
                inhalt = fristen_ics_inhalt(db.alle_fristen(nur_offene=True))
            except Exception:
                logger.exception("Kalender-Feed konnte nicht erzeugt werden")
                self.send_error(500, "Interner Fehler beim Erzeugen des Kalenders")
                return

            daten = inhalt.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/calendar; charset=utf-8")
            self.send_header("Content-Length", str(len(daten)))
            self.end_headers()
            self.wfile.write(daten)

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            logger.debug("Kalender-Feed: " + format, *args)

    return FeedHandler


def laeuft() -> bool:
    return _httpd is not None


def starten(db: Database, port: int = STANDARD_PORT) -> str:
    """Startet den Server, falls nötig, und liefert die Adresse."""
    global _httpd, _thread, _db

    if _httpd is not None:
        return feed_url(_httpd.server_port)

    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), _mache_handler(db))
    except OSError as e:
        raise _FeedFehler(f"Kalender-Feed konnte nicht auf Port {port} gestartet werden: {e}") from e

    _db = db
    _httpd = httpd
    _thread = threading.Thread(target=httpd.serve_forever, name="briefly-kalender-feed", daemon=True)
    _thread.start()
    url = feed_url(httpd.server_port)
    logger.info("Kalender-Feed gestartet: %s", url)
    return url


def stoppen() -> None:
    """Beendet den Feed-Server, falls aktiv. Ungefährlich, wenn er nicht läuft."""
    global _httpd, _thread, _db

    if _httpd is None:
        return

    _httpd.shutdown()
    _httpd.server_close()
    if _thread is not None:
        _thread.join(timeout=2)

    logger.info("Kalender-Feed gestoppt")
    _httpd = None
    _thread = None
    _db = None


def feed_url(port: int = STANDARD_PORT) -> str:
    return f"http://127.0.0.1:{port}{FEED_PFAD}"
