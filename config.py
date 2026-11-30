"""Konfiguration aus .env: Provider, Modell, API-Key.

"ollama" (Standard) erkennt lokal, "anthropic" über die Cloud-API.
"""
from __future__ import annotations

import os

from dotenv import load_dotenv

from app_paths import app_base_dir

PROJECT_ROOT = app_base_dir()

_env_loaded = False


def _ensure_env_loaded() -> None:
    global _env_loaded
    if _env_loaded:
        return
    load_dotenv(dotenv_path=PROJECT_ROOT / ".env")
    _env_loaded = True


def get_provider() -> str:
    """Welcher Extraktions-Provider verwendet wird: 'ollama' (Standard) oder 'anthropic'."""
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_PROVIDER", "ollama").strip().lower()


def get_client():
    """Anthropic-Client. RuntimeError, falls kein Key gesetzt ist."""
    import anthropic

    _ensure_env_loaded()
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY ist nicht gesetzt. Bitte briefly/.env anlegen "
            "(Vorlage: .env.example) oder die Umgebungsvariable ANTHROPIC_API_KEY setzen."
        )
    return anthropic.Anthropic(api_key=api_key)


def get_model() -> str:
    """Anthropic-Modell für die Extraktion. Über BRIEFLY_MODEL überschreibbar."""
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_MODEL", "claude-haiku-4-5")


def get_ollama_host() -> str:
    """Adresse von Ollama.

    Absichtlich nicht OLLAMA_HOST: Die Variable kann auf einen anderen Rechner
    zeigen, und dorthin sollen keine Dokumente gehen.
    """
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_OLLAMA_HOST", "http://127.0.0.1:11434")


def get_ollama_model() -> str:
    """Lokales Vision-Modell für Ollama. Über BRIEFLY_OLLAMA_MODEL überschreibbar."""
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_OLLAMA_MODEL", "qwen2.5vl:7b")


def get_ollama_num_ctx() -> int:
    """Kontextfenster (Tokens) für Ollama-Anfragen. Die üblichen 4096
    reichen für Prompt und Bild oft nicht."""
    _ensure_env_loaded()
    try:
        return int(os.environ.get("BRIEFLY_OLLAMA_NUM_CTX", "8192"))
    except ValueError:
        return 8192


def should_preprocess_photos() -> bool:
    """Ob Fotos vor der Analyse scanähnlich aufbereitet werden (Standard: an)."""
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_PREPROCESS", "true").strip().lower() not in ("false", "0", "no")


def should_erfasse_volltext() -> bool:
    """Ob der Text abgelegter Dokumente für die Volltextsuche gespeichert wird
    (Standard: an). Der Text bleibt wie alles andere lokal in der Datenbank."""
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_VOLLTEXT", "true").strip().lower() not in ("false", "0", "no")


def should_zeige_abgelaufene() -> bool:
    """Ob abgelaufene Fristen weiter hervorgehoben werden. Standard: nein."""
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_ABGELAUFENE_ANZEIGEN", "false").strip().lower() in ("true", "1", "yes")


def ist_icloud_sync_aktiv() -> bool:
    """Ob Fristen mit dem iCloud-Kalender abgeglichen werden (Standard: AUS)."""
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_ICLOUD_SYNC", "false").strip().lower() in ("true", "1", "yes")


def get_icloud_benutzer() -> str | None:
    """Apple-ID (E-Mail-Adresse). Das Passwort liegt im Windows-Passwortspeicher."""
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_ICLOUD_BENUTZER", "").strip() or None


def should_sende_absender() -> bool:
    """Ob Kalendereinträge/Mails den Absender der Frist enthalten (Standard: AUS)."""
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_HANDY_ABSENDER", "false").strip().lower() in ("true", "1", "yes")


def ist_mail_aktiv() -> bool:
    """Ob neue Fristen per E-Mail verschickt werden (Standard: AUS)."""
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_MAIL_AKTIV", "false").strip().lower() in ("true", "1", "yes")


def get_mail_anbieter() -> str:
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_MAIL_ANBIETER", "gmail").strip().lower() or "gmail"


def get_mail_benutzer() -> str | None:
    """Absenderadresse. Das App-Passwort liegt im Windows-Passwortspeicher."""
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_MAIL_BENUTZER", "").strip() or None


def get_mail_empfaenger() -> str:
    """Empfängeradresse, leer heißt: an die eigene."""
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_MAIL_AN", "").strip()


def should_debug_image_prep() -> bool:
    """Ob Zwischenschritte der Bildvorverarbeitung (Kantenerkennung, gewählte
    Kontur) als Bilder unter logs/image_debug/ gespeichert werden (Standard: aus)."""
    _ensure_env_loaded()
    return os.environ.get("BRIEFLY_DEBUG_IMAGE_PREP", "false").strip().lower() in ("true", "1", "yes")


def get_konfidenz_schwelle() -> float:
    """Ab welcher Konfidenz (0.0-1.0) ein Ergebnis als 'sicher genug' gilt -
    unterhalb wird im UI gewarnt und die Stapelverarbeitung überspringt es."""
    _ensure_env_loaded()
    try:
        wert = float(os.environ.get("BRIEFLY_KONFIDENZ_SCHWELLE", "0.7"))
    except ValueError:
        return 0.7
    return min(max(wert, 0.0), 1.0)


def get_erinnerung_vorlauf_tage() -> int:
    """Wie viele Tage im Voraus vor einer Frist erinnert wird (Standard: 7)."""
    _ensure_env_loaded()
    try:
        return max(0, int(os.environ.get("BRIEFLY_ERINNERUNG_VORLAUF_TAGE", "7")))
    except ValueError:
        return 7


def get_standard_empfaenger() -> str | None:
    """Empfänger, der eingetragen wird, wenn auf dem Schreiben keiner erkannt wurde."""
    _ensure_env_loaded()
    wert = os.environ.get("BRIEFLY_STANDARD_EMPFAENGER", "").strip()
    return wert or None


KALENDER_ANBINDUNGEN = ("aus", "outlook", "thunderbird")


def get_kalender_anbindung() -> str:
    """'aus' (Standard), 'outlook' oder 'thunderbird'."""
    _ensure_env_loaded()
    wert = os.environ.get("BRIEFLY_KALENDER_ANBINDUNG", "aus").strip().lower()
    return wert if wert in KALENDER_ANBINDUNGEN else "aus"


# Nur diese Schlüssel darf set_env_wert() in die .env schreiben.
EINSTELLBARE_ENV_SCHLUESSEL = frozenset({
    "BRIEFLY_PROVIDER",
    "BRIEFLY_MODEL",
    "BRIEFLY_OLLAMA_MODEL",
    "BRIEFLY_KONFIDENZ_SCHWELLE",
    "BRIEFLY_ERINNERUNG_VORLAUF_TAGE",
    "BRIEFLY_STANDARD_EMPFAENGER",
    "BRIEFLY_KALENDER_ANBINDUNG",
    "BRIEFLY_VOLLTEXT",
    "BRIEFLY_ABGELAUFENE_ANZEIGEN",
    "BRIEFLY_ICLOUD_SYNC",
    "BRIEFLY_ICLOUD_BENUTZER",
    "BRIEFLY_HANDY_ABSENDER",
    "BRIEFLY_MAIL_AKTIV",
    "BRIEFLY_MAIL_ANBIETER",
    "BRIEFLY_MAIL_BENUTZER",
    "BRIEFLY_MAIL_AN",
    "ANTHROPIC_API_KEY",
})


def set_env_wert(schluessel: str, wert: str) -> None:
    """Schreibt einen Wert in die .env und in os.environ, wirkt also sofort."""
    if schluessel not in EINSTELLBARE_ENV_SCHLUESSEL:
        raise ValueError(f"'{schluessel}' ist kein über die Einstellungen änderbarer Wert")

    _ensure_env_loaded()
    env_pfad = PROJECT_ROOT / ".env"
    zeilen = env_pfad.read_text(encoding="utf-8").splitlines() if env_pfad.is_file() else []

    praefix = f"{schluessel}="
    gefunden = False
    neue_zeilen = []
    for zeile in zeilen:
        if zeile.strip().startswith(praefix) or zeile.strip().startswith(f"# {praefix}"):
            neue_zeilen.append(f"{schluessel}={wert}")
            gefunden = True
        else:
            neue_zeilen.append(zeile)
    if not gefunden:
        neue_zeilen.append(f"{schluessel}={wert}")

    env_pfad.write_text("\n".join(neue_zeilen) + "\n", encoding="utf-8")
    os.environ[schluessel] = wert
