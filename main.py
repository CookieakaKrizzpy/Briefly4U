"""Eine Datei auf der Konsole erkennen lassen:

    python main.py pfad/zum/brief.jpg
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from app_paths import app_base_dir
from config import get_konfidenz_schwelle, get_ollama_host, get_ollama_model, get_provider
from logging_setup import setup_logging
from extraction import ExtractionError, extract_document
from ollama_bootstrap import OllamaBootstrapError, ensure_ready

# Windows-Konsolen nutzen oft nicht UTF-8, sonst gehen Umlaute kaputt.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

PROJECT_ROOT = app_base_dir()
LOG_DIR = PROJECT_ROOT / "logs"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Analysiert einen gescannten/fotografierten Brief per Vision-LLM."
    )
    parser.add_argument("datei", help="Pfad zu einem Scan/Foto (png/jpg/webp/gif) oder PDF")
    args = parser.parse_args()

    setup_logging(LOG_DIR)
    logger = logging.getLogger("briefly.cli")

    if get_provider() == "ollama":
        try:
            ensure_ready(get_ollama_model(), get_ollama_host(), status_cb=lambda msg: print(msg, file=sys.stderr))
        except OllamaBootstrapError as e:
            logger.error("Ollama-Bereitstellung fehlgeschlagen: %s", e)
            print(f"FEHLER: {e}", file=sys.stderr)
            return 1

    try:
        result = extract_document(args.datei)
    except ExtractionError as e:
        logger.error("Extraktion fehlgeschlagen für %s: %s", args.datei, e)
        print(f"FEHLER: {e}", file=sys.stderr)
        return 1

    data = result.data
    print(json.dumps(data, indent=2, ensure_ascii=False))

    konfidenz = data.get("konfidenz", 1.0)
    if konfidenz < get_konfidenz_schwelle():
        print(
            f"\nAchtung: Niedrige Konfidenz ({konfidenz:.2f} < {get_konfidenz_schwelle()}) - "
            "Absender und Frist unbedingt manuell prüfen, bevor irgendetwas übernommen wird!",
            file=sys.stderr,
        )

    if data.get("hat_frist"):
        print(
            f"\nFrist erkannt: {data.get('frist_datum')} ({data.get('frist_art')}) - "
            "vor Übernahme in die Fristenverwaltung bitte bestätigen.",
            file=sys.stderr,
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
