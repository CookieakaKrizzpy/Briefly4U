"""Updates über die GitHub-Releases dieses Projekts.

In der installierten Version wird der Installer geladen, gegen die
veröffentlichte SHA-256-Prüfsumme geprüft und still gestartet. Ohne Prüfsumme
gibt es nur den Link zur Release-Seite.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from app_paths import app_base_dir, resource_base_dir

logger = logging.getLogger(__name__)

GITHUB_REPO = "CookieakaKrizzpy/Briefly4U"
API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
DOWNLOAD_PREFIX = f"https://github.com/{GITHUB_REPO}/releases/download/"
INSTALLER_NAME_RE = re.compile(r"^Briefly-Setup-\d+(\.\d+)*\.exe$")
ANFRAGE_TIMEOUT_SEKUNDEN = 5
DOWNLOAD_TIMEOUT_SEKUNDEN = 30
_BLOCK = 1024 * 1024


@dataclass
class UpdateInfo:
    version: str
    release_url: str
    installer_url: str | None = None
    installer_name: str | None = None
    installer_groesse: int | None = None
    installer_sha256: str | None = None

    @property
    def direkt_installierbar(self) -> bool:
        """Installer-Download ist möglich und prüfbar (Prüfsumme bekannt)."""
        return bool(self.installer_url and self.installer_name and self.installer_sha256 and self.installer_groesse)


@dataclass
class UpdatePruefung:
    status: str  # "aktuell" | "update" | "fehler"
    info: UpdateInfo | None = None
    fehler: str | None = None


class UpdateFehler(Exception):
    """Download/Installation des Updates nicht möglich."""


def aktuelle_version() -> str:
    """Liest die eigene Versionsnummer aus der mitgelieferten VERSION-Datei."""
    pfad = resource_base_dir() / "VERSION"
    try:
        return pfad.read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"


def _versions_tupel(version: str) -> tuple[int, ...]:
    """Wandelt 'v1.2.3' oder '1.2.3' in (1, 2, 3) zum Vergleichen um."""
    teile = re.findall(r"\d+", version)
    return tuple(int(t) for t in teile) or (0,)


def ist_neuer(remote_version: str, lokale_version: str) -> bool:
    return _versions_tupel(remote_version) > _versions_tupel(lokale_version)


def _installer_asset(daten: dict) -> dict:
    for asset in daten.get("assets", []):
        name = asset.get("name") or ""
        url = asset.get("browser_download_url") or ""
        if INSTALLER_NAME_RE.match(name) and url.startswith(DOWNLOAD_PREFIX):
            digest = asset.get("digest") or ""
            return {
                "installer_url": url,
                "installer_name": name,
                "installer_groesse": asset.get("size"),
                "installer_sha256": digest.removeprefix("sha256:").lower() if digest.startswith("sha256:") else None,
            }
    return {}


def pruefe() -> UpdatePruefung:
    """Liefert 'update', 'aktuell' oder 'fehler'. Wirft nie."""
    request = urllib.request.Request(API_URL, headers={"Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=ANFRAGE_TIMEOUT_SEKUNDEN) as response:
            daten = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        grund = {
            404: "Der Update-Server ist nicht öffentlich erreichbar (404).",
            403: "GitHub hat die Anfrage begrenzt (403) - bitte später erneut versuchen.",
        }.get(e.code, f"Der Update-Server antwortete mit Fehler {e.code}.")
        logger.info("Update-Check nicht möglich (kein Problem, App läuft normal weiter): HTTP %s", e.code)
        return UpdatePruefung("fehler", fehler=grund)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as e:
        logger.info("Update-Check nicht möglich (kein Problem, App läuft normal weiter): %s", e)
        return UpdatePruefung("fehler", fehler="Keine Verbindung zum Update-Server (kein Internet?).")

    remote_version = daten.get("tag_name") or ""
    if not remote_version:
        return UpdatePruefung("fehler", fehler="Der Update-Server lieferte keine Versionsangabe.")
    if not ist_neuer(remote_version, aktuelle_version()):
        return UpdatePruefung("aktuell")

    info = UpdateInfo(
        version=remote_version.lstrip("vV"),
        release_url=daten.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases/latest",
        **_installer_asset(daten),
    )
    return UpdatePruefung("update", info=info)


def pruefe_auf_update() -> UpdateInfo | None:
    """UpdateInfo, falls es eine neuere Version gibt, sonst None (auch bei
    Fehlern). Wirft nie."""
    return pruefe().info


# --- Update in der App ----------------------------------------------------

def kann_selbst_installieren() -> bool:
    """Nur mit Uninstaller neben der .exe, eine entpackte Kopie würde sonst doppelt
    installiert.
    """
    return bool(getattr(sys, "frozen", False)) and (app_base_dir() / "unins000.exe").is_file()


def installer_herunterladen(
    info: UpdateInfo,
    fortschritt: Callable[[float], None] | None = None,
    ziel_ordner: Path | None = None,
) -> Path:
    """Lädt und prüft den Installer. Bei Fehlern bleibt nichts Ausführbares zurück."""
    if not info.direkt_installierbar:
        raise UpdateFehler("Für dieses Update gibt es keinen prüfbaren Installer - bitte über die Release-Seite laden.")
    if not (info.installer_url or "").startswith(DOWNLOAD_PREFIX) or not INSTALLER_NAME_RE.match(info.installer_name or ""):
        raise UpdateFehler("Der Installer stammt nicht von der erwarteten Adresse - Download abgebrochen.")

    ordner = Path(ziel_ordner) if ziel_ordner else Path(tempfile.gettempdir()) / "Briefly-Update"
    ordner.mkdir(parents=True, exist_ok=True)
    ziel = ordner / info.installer_name
    teil = ordner / (info.installer_name + ".part")
    gesamt = int(info.installer_groesse)

    if shutil.disk_usage(ordner).free < gesamt * 2:
        raise UpdateFehler(f"Zu wenig freier Speicherplatz für das Update ({gesamt / 1024 ** 2:.0f} MB nötig).")

    hasher = hashlib.sha256()
    geladen = 0
    try:
        request = urllib.request.Request(info.installer_url, headers={"User-Agent": "Briefly"})
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SEKUNDEN) as antwort, open(teil, "wb") as f:
            while block := antwort.read(_BLOCK):
                f.write(block)
                hasher.update(block)
                geladen += len(block)
                if fortschritt:
                    fortschritt(min(1.0, geladen / gesamt))
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        teil.unlink(missing_ok=True)
        raise UpdateFehler(f"Der Download ist fehlgeschlagen: {e}") from e

    if geladen != gesamt or hasher.hexdigest() != info.installer_sha256:
        teil.unlink(missing_ok=True)
        raise UpdateFehler("Der Download ist beschädigt (Größe oder Prüfsumme stimmt nicht) - bitte erneut versuchen.")

    ziel.unlink(missing_ok=True)
    teil.replace(ziel)
    return ziel


def installer_starten(pfad: Path) -> None:
    """Startet den Installer unabhängig von Briefly."""
    DETACHED_PROCESS, CREATE_NEW_PROCESS_GROUP = 0x00000008, 0x00000200
    try:
        subprocess.Popen(
            [str(pfad), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
            close_fds=True, creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
        )
    except OSError as e:
        raise UpdateFehler(f"Der Installer konnte nicht gestartet werden: {e}") from e
