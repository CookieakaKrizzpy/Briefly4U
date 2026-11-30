"""Ollama bereitstellen: Server starten und Modell laden, falls etwas fehlt.

Gesucht wird in BRIEFLY_OLLAMA_BIN, in ollama_bin/ neben der App und im PATH.
Sonst wird Ollama heruntergeladen.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from app_paths import app_base_dir
from config import get_ollama_model as get_ollama_model_name

logger = logging.getLogger(__name__)

StatusCallback = Callable[[str], None]

STARTUP_TIMEOUT_SECONDS = 30
_server_process: subprocess.Popen | None = None
_server_job = None  # Windows-Job-Objekt: der Server samt seinen Modell-Prozessen


class OllamaBootstrapError(Exception):
    """Ollama ließ sich nicht bereitstellen. `hilfe_url` zeigt die Oberfläche als Knopf."""

    def __init__(self, message: str, hilfe_url: str | None = None) -> None:
        super().__init__(message)
        self.hilfe_url = hilfe_url


def _noop(_msg: str) -> None:
    pass


def _bundled_ollama_dir() -> Path:
    return app_base_dir() / "ollama_bin"


def find_ollama_executable() -> Path | None:
    env_override = os.environ.get("BRIEFLY_OLLAMA_BIN")
    if env_override:
        p = Path(env_override)
        if p.is_file():
            return p
        logger.warning("BRIEFLY_OLLAMA_BIN gesetzt, aber Datei nicht gefunden: %s", p)

    bundled_dir = _bundled_ollama_dir()
    for candidate in (bundled_dir / "ollama.exe", bundled_dir / "bin" / "ollama", bundled_dir / "ollama"):
        if candidate.is_file():
            return candidate

    system_binary = shutil.which("ollama")
    if system_binary:
        return Path(system_binary)

    return None


OLLAMA_RELEASE_API = "https://api.github.com/repos/ollama/ollama/releases/latest"
OLLAMA_DOWNLOAD_URL = "https://github.com/ollama/ollama/releases/latest/download/ollama-windows-amd64.zip"
OLLAMA_ASSET_NAME = "ollama-windows-amd64.zip"
OLLAMA_DOWNLOAD_SEITE = "https://ollama.com/download/windows"
# ZIP (~1,6 GB) + entpackter Ordner (~1,9 GB) liegen kurz gleichzeitig auf der Platte.
OLLAMA_MIN_FREIER_SPEICHER = 5 * 1024**3
_DOWNLOAD_BLOCK = 1024 * 1024
_NETZ_TIMEOUT_SEKUNDEN = 30


def _oeffne_url(url: str, bereich_ab: int = 0):
    import urllib.request

    headers = {"User-Agent": "Briefly"}
    if bereich_ab:
        headers["Range"] = f"bytes={bereich_ab}-"
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=_NETZ_TIMEOUT_SEKUNDEN)


def _ollama_release_info() -> tuple[int | None, str | None]:
    """(Größe, SHA-256) des aktuellen ZIPs. Schlägt die Abfrage fehl, wird ohne
    Prüfsumme geladen.
    """
    import json

    try:
        with _oeffne_url(OLLAMA_RELEASE_API) as resp:
            daten = json.loads(resp.read())
        for asset in daten.get("assets", []):
            if asset.get("name") == OLLAMA_ASSET_NAME:
                digest = asset.get("digest") or ""
                sha = digest.removeprefix("sha256:") if digest.startswith("sha256:") else None
                return asset.get("size"), sha
    except Exception as e:
        logger.warning("Ollama-Release-Info nicht abrufbar, lade ohne Prüfsumme: %s", e)
    return None, None


def _sha256_datei(pfad: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(pfad, "rb") as f:
        while block := f.read(_DOWNLOAD_BLOCK):
            h.update(block)
    return h.hexdigest()


def ollama_herunterladen(
    status_cb: StatusCallback = _noop,
    progress_cb: Callable[[float | None], None] = _noop,
) -> Path:
    """Lädt Ollama (rund 1,6 GB) nach ollama_bin/ und liefert den Pfad zur ollama.exe.

    Abgebrochene Downloads werden fortgesetzt. Entpackt wird erst in einen
    Zwischenordner, damit nie ein halbes ollama_bin/ liegen bleibt.
    """
    import zipfile

    ziel = _bundled_ollama_dir()
    arbeitsordner = ziel.parent / "ollama_download"
    teil_datei = arbeitsordner / (OLLAMA_ASSET_NAME + ".part")
    entpackt = ziel.parent / "ollama_bin.neu"

    try:
        arbeitsordner.mkdir(parents=True, exist_ok=True)
        frei = shutil.disk_usage(arbeitsordner).free
        if frei < OLLAMA_MIN_FREIER_SPEICHER:
            raise OllamaBootstrapError(
                f"Zu wenig freier Speicherplatz für Ollama: {frei / 1024**3:.1f} GB frei, "
                f"mindestens {OLLAMA_MIN_FREIER_SPEICHER / 1024**3:.0f} GB nötig."
            )

        status_cb("Lade Ollama herunter (einmalig, ca. 1,6 GB - bitte warten) ...")
        progress_cb(None)
        erwartete_groesse, erwartete_sha = _ollama_release_info()

        schon_da = teil_datei.stat().st_size if teil_datei.is_file() else 0
        if erwartete_groesse and schon_da > erwartete_groesse:
            teil_datei.unlink()
            schon_da = 0

        if not (erwartete_groesse and schon_da == erwartete_groesse):
            resp = _oeffne_url(OLLAMA_DOWNLOAD_URL, bereich_ab=schon_da)
            with resp:
                if schon_da and getattr(resp, "status", 200) != 206:
                    schon_da = 0  # Server ignoriert Range, also von vorn
                gesamt = erwartete_groesse or (schon_da + int(resp.headers.get("Content-Length") or 0)) or None
                geladen = schon_da
                letzter_pct = -1
                with open(teil_datei, "ab" if schon_da else "wb") as f:
                    while block := resp.read(_DOWNLOAD_BLOCK):
                        f.write(block)
                        geladen += len(block)
                        if gesamt:
                            pct = int(geladen / gesamt * 100)
                            if pct != letzter_pct:
                                status_cb(f"Lade Ollama: {pct}% ({geladen / 1024**2:.0f} von {gesamt / 1024**2:.0f} MB)")
                                progress_cb(float(pct))
                                letzter_pct = pct

        status_cb("Prüfe Download ...")
        if erwartete_sha and _sha256_datei(teil_datei) != erwartete_sha:
            teil_datei.unlink()
            raise OllamaBootstrapError(
                "Der Ollama-Download ist beschädigt (Prüfsumme stimmt nicht). Bitte erneut versuchen.",
                hilfe_url=OLLAMA_DOWNLOAD_SEITE,
            )

        status_cb("Entpacke Ollama ...")
        if entpackt.exists():
            shutil.rmtree(entpackt)
        with zipfile.ZipFile(teil_datei) as zf:
            zf.extractall(entpackt)
        if not (entpackt / "ollama.exe").is_file():
            raise OllamaBootstrapError(
                "Das heruntergeladene Ollama-Paket enthält keine ollama.exe.", hilfe_url=OLLAMA_DOWNLOAD_SEITE
            )
        if ziel.exists():
            shutil.rmtree(ziel)
        entpackt.rename(ziel)
        shutil.rmtree(arbeitsordner, ignore_errors=True)
    except OllamaBootstrapError:
        raise
    except (OSError, zipfile.BadZipFile) as e:
        raise OllamaBootstrapError(
            f"Ollama konnte nicht automatisch heruntergeladen werden: {e}", hilfe_url=OLLAMA_DOWNLOAD_SEITE
        ) from e
    finally:
        shutil.rmtree(entpackt, ignore_errors=True)

    progress_cb(100)
    status_cb("Ollama bereit.")
    return ziel / "ollama.exe"


def _models_dir() -> Path:
    """Wo heruntergeladene Modelle liegen, wenn wir den Server selbst starten."""
    override = os.environ.get("BRIEFLY_OLLAMA_MODELS_DIR")
    if override:
        return Path(override)
    return Path.home() / ".briefly" / "ollama-models"


def is_ollama_running(host: str) -> bool:
    try:
        import ollama as ollama_lib

        ollama_lib.Client(host=host, timeout=3).list()
        return True
    except Exception:
        return False


MIN_VERSION = (0, 5, 0)  # ab hier: zuverlässige Unterstützung für strukturiertes JSON-Format


def _get_ollama_version(host: str) -> tuple[int, ...] | None:
    import json
    import urllib.request

    try:
        with urllib.request.urlopen(f"{host}/api/version", timeout=3) as resp:
            data = json.loads(resp.read())
        version_str = data.get("version", "")
        return tuple(int(p) for p in version_str.split(".")[:3] if p.isdigit())
    except Exception as e:
        logger.warning("Ollama-Version konnte nicht ermittelt werden: %s", e)
        return None


def check_min_version(host: str, status_cb: StatusCallback = _noop) -> None:
    """Warnt/bricht ab, falls die laufende Ollama-Version zu alt für strukturiertes
    JSON ist. Sonst scheitert jede Analyse mit einem 400-Fehler."""
    version = _get_ollama_version(host)
    if version is None:
        return  # Version unbekannt, trotzdem weitermachen
    if version < MIN_VERSION:
        version_str = ".".join(str(v) for v in version)
        raise OllamaBootstrapError(
            f"Die installierte Ollama-Version ({version_str}) ist zu alt für dieses "
            "Programm (strukturiertes JSON wird erst ab Version 0.5 zuverlässig "
            "unterstützt). Bitte Ollama aktualisieren: Ollama-Symbol im Infobereich "
            "rechtsklicken -> 'Restart to update', oder die neueste Version "
            "installieren (einfach über die bestehende Installation drüberinstallieren).",
            hilfe_url="https://ollama.com/download/windows",
        )


def _server_env(erzwinge_eigenen_modellordner: bool, host: str | None = None) -> tuple[dict[str, str], Path]:
    """Umgebung für den Ollama-Prozess.

    Ein gesetztes OLLAMA_MODELS hat Vorrang (spart einen Download), außer mit
    erzwinge_eigenen_modellordner. OLLAMA_HOST wird überschrieben, sonst lauscht
    der Server womöglich woanders, als Briefly sucht.
    """
    models_dir = _models_dir()
    models_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    # Sonst fragt der Server von sich aus bei ollama.com an.
    env["OLLAMA_NO_CLOUD"] = "1"
    if host:
        env["OLLAMA_HOST"] = host.removeprefix("http://").removeprefix("https://").rstrip("/")
    if erzwinge_eigenen_modellordner:
        env["OLLAMA_MODELS"] = str(models_dir)
    else:
        env.setdefault("OLLAMA_MODELS", str(models_dir))
    return env, models_dir


def _job_fuer(prozess):
    """Windows-Job-Objekt, damit die llama-server-Prozesse mit Ollama enden. Sie
    halten sonst den Grafikspeicher belegt, auch nach einem Absturz.
    """
    try:
        import win32job

        job = win32job.CreateJobObject(None, "")
        art = win32job.JobObjectExtendedLimitInformation
        grenzen = win32job.QueryInformationJobObject(job, art)
        grenzen["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, art, grenzen)
        win32job.AssignProcessToJobObject(job, int(prozess._handle))
        return job
    except Exception as e:  # noqa: BLE001
        logger.warning("Modell-Prozesse lassen sich nicht an den Ollama-Server binden: %s", e)
        return None


def _job_beenden() -> None:
    global _server_job
    job, _server_job = _server_job, None
    if job is None:
        return
    try:
        import win32job

        win32job.TerminateJobObject(job, 0)
    except Exception as e:  # noqa: BLE001
        logger.warning("Modell-Prozesse konnten nicht beendet werden: %s", e)
    finally:
        job.Close()


def _server_starten_und_warten(exe: Path, host: str, env: dict[str, str]) -> None:
    global _server_process, _server_job
    _job_beenden()  # Reste eines abgestürzten Servers
    try:
        _server_process = subprocess.Popen(
            [str(exe), "serve"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # Ohne das Flag öffnet Windows ein Konsolenfenster.
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as e:
        raise OllamaBootstrapError(f"Ollama-Server konnte nicht gestartet werden: {e}") from e
    _server_job = _job_fuer(_server_process)

    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if is_ollama_running(host):
            logger.info("Ollama-Server erfolgreich gestartet (PID %s)", _server_process.pid)
            return
        if _server_process.poll() is not None:
            raise OllamaBootstrapError(
                f"Ollama-Server ist unerwartet beendet worden (Exit-Code {_server_process.returncode})."
            )
        time.sleep(0.5)

    raise OllamaBootstrapError(
        f"Ollama-Server ist nach {STARTUP_TIMEOUT_SECONDS}s nicht erreichbar geworden."
    )


def start_ollama_server(
    host: str,
    status_cb: StatusCallback = _noop,
    progress_cb: Callable[[float | None], None] = _noop,
) -> None:
    """Startet Ollama, falls keines läuft, und lädt es notfalls vorher herunter."""
    if is_ollama_running(host):
        return

    exe = find_ollama_executable()
    if exe is None:
        exe = ollama_herunterladen(status_cb, progress_cb)

    status_cb("Starte lokales KI-Modell (Ollama) ...")
    env, _ = _server_env(erzwinge_eigenen_modellordner=False, host=host)
    _server_starten_und_warten(exe, host, env)


ERHOLUNG_MIN_ABSTAND_SEKUNDEN = 20
_erholung_lock = threading.Lock()
_letzte_erholung = float("-inf")
_erholung_gesperrt = threading.Event()


def selbstheilung_sperren() -> None:
    """Beim Beenden: kein Neustart mehr, auch nicht durch eine laufende Analyse."""
    _erholung_gesperrt.set()
    with _erholung_lock:
        pass


def erholen(host: str, status_cb: StatusCallback = _noop) -> bool:
    """Startet ein abgestürztes oder beendetes Ollama neu. True, wenn alles bereit ist.

    Das Lock lässt nur einen Thread starten, nach einem Fehlschlag gibt es eine
    Pause. Heruntergeladen wird hier nichts.
    """
    global _letzte_erholung
    with _erholung_lock:
        if _erholung_gesperrt.is_set():
            return False
        if is_ollama_running(host):
            return True
        if time.monotonic() - _letzte_erholung < ERHOLUNG_MIN_ABSTAND_SEKUNDEN:
            return False
        _letzte_erholung = time.monotonic()
        if find_ollama_executable() is None:
            logger.warning("Ollama-Selbstheilung nicht möglich: keine ollama.exe gefunden")
            return False
        status_cb("Ollama antwortet nicht - starte es neu ...")
        try:
            start_ollama_server(host, status_cb)
        except OllamaBootstrapError as e:
            logger.warning("Ollama-Neustart fehlgeschlagen: %s", e)
            return False
        if not is_model_available(get_ollama_model_name(), host):
            logger.warning("Ollama läuft wieder, aber das Modell fehlt")
            return False
        status_cb("Ollama wieder bereit.")
        return True


def neustarten_mit_eigenem_modellordner(host: str, status_cb: StatusCallback = _noop) -> None:
    """Startet den eigenen Server mit eigenem Modellordner neu.

    Nur für einen Server, den Briefly selbst gestartet hat.
    """
    if _server_process is None:
        raise OllamaBootstrapError(
            "Das laufende Ollama wurde nicht von Briefly gestartet und kann daher nicht für einen "
            "eigenen, unabhängigen Download neu gestartet werden. Bitte das andere Ollama beenden "
            "und Briefly neu starten, um stattdessen eine eigene Kopie herunterzuladen."
        )
    stop_ollama_server()

    exe = find_ollama_executable()
    if exe is None:
        raise OllamaBootstrapError(
            "Ollama wurde nicht gefunden (weder mitgeliefert noch systemweit installiert). "
            "Bitte Ollama installieren.",
            hilfe_url="https://ollama.com/download/windows",
        )

    status_cb("Starte eigene, unabhängige Ollama-Instanz für Briefly ...")
    env, _ = _server_env(erzwinge_eigenen_modellordner=True, host=host)
    _server_starten_und_warten(exe, host, env)


def stop_ollama_server() -> None:
    """Beendet den selbst gestarteten Server. Ein fremder bleibt laufen."""
    global _server_process
    if _server_process is not None:
        if _server_process.poll() is None:
            try:
                _server_process.terminate()
                _server_process.wait(timeout=5)
                logger.info("Von Briefly gestarteter Ollama-Server beendet (PID %s)", _server_process.pid)
            except subprocess.TimeoutExpired:
                _server_process.kill()
            except Exception as e:
                logger.warning("Ollama-Server konnte beim Beenden nicht sauber gestoppt werden: %s", e)
        _server_process = None
    _job_beenden()

    # Auch Reste früherer Sitzungen beenden, sonst gelten sie beim nächsten Start als
    # fremder Server. Betrifft nur die ollama.exe in ollama_bin/.
    _verwaiste_eigene_ollama_prozesse_beenden()


def _verwaiste_eigene_ollama_prozesse_beenden() -> None:
    ziel = _bundled_ollama_dir() / "ollama.exe"
    if not ziel.is_file():
        return
    ziel_norm = str(ziel.resolve()).casefold()

    try:
        import win32com.client

        wmi = win32com.client.GetObject("winmgmts:")
        prozesse = wmi.ExecQuery("SELECT ProcessId, ExecutablePath FROM Win32_Process WHERE Name='ollama.exe'")
        for proc in prozesse:
            pfad = (proc.ExecutablePath or "").casefold()
            if pfad == ziel_norm:
                _prozess_hart_beenden(proc.ProcessId)
    except Exception as e:
        logger.warning("Verwaiste Ollama-Prozesse konnten nicht geprüft werden: %s", e)


def _prozess_hart_beenden(pid: int) -> None:
    import win32api
    import win32con

    try:
        handle = win32api.OpenProcess(win32con.PROCESS_TERMINATE, False, pid)
    except Exception as e:
        logger.warning("Verwaister Ollama-Prozess (PID %s) konnte nicht geöffnet werden: %s", pid, e)
        return
    try:
        win32api.TerminateProcess(handle, 0)
        logger.info("Verwaisten Ollama-Prozess aus einer früheren Sitzung beendet (PID %s)", pid)
    except Exception as e:
        logger.warning("Verwaister Ollama-Prozess (PID %s) konnte nicht beendet werden: %s", pid, e)
    finally:
        win32api.CloseHandle(handle)


def is_model_available(model: str, host: str) -> bool:
    try:
        import ollama as ollama_lib

        installed = ollama_lib.Client(host=host, timeout=5).list()
        names = {m.get("model") or m.get("name") for m in installed.get("models", [])}
        # Ollama normalisiert z.B. "qwen2.5vl:7b", deshalb auch ohne Tag vergleichen
        return any(n == model or (n and n.split(":")[0] == model.split(":")[0]) for n in names)
    except Exception as e:
        logger.warning("Konnte installierte Modelle nicht abfragen: %s", e)
        return False


def pull_model(
    model: str,
    host: str,
    status_cb: StatusCallback = _noop,
    progress_cb: Callable[[float | None], None] = _noop,
) -> None:
    """Lädt das Modell, falls es fehlt. progress_cb bekommt 0 bis 100 oder None."""
    if is_model_available(model, host):
        progress_cb(100)
        return

    import ollama as ollama_lib

    status_cb(f"Lade KI-Modell '{model}' herunter (einmalig, mehrere GB - bitte warten) ...")
    progress_cb(None)
    client = ollama_lib.Client(host=host)

    last_reported = -1
    try:
        for progress in client.pull(model, stream=True):
            status = progress.get("status", "")
            total = progress.get("total")
            completed = progress.get("completed")
            if total and completed:
                pct = int(completed / total * 100)
                if pct != last_reported:
                    status_cb(f"Lade '{model}': {pct}% ({status})")
                    progress_cb(float(pct))
                    last_reported = pct
            elif status:
                status_cb(f"Lade '{model}': {status}")
    except Exception as e:
        raise OllamaBootstrapError(
            f"Modell '{model}' konnte nicht heruntergeladen werden: {e}"
        ) from e

    progress_cb(100)
    status_cb(f"Modell '{model}' bereit.")


def ensure_ready(
    model: str,
    host: str,
    status_cb: StatusCallback = _noop,
    progress_cb: Callable[[float | None], None] = _noop,
    bestaetigen_cb: Callable[[str], bool] | None = None,
) -> None:
    """Sorgt dafür, dass Ollama läuft und das Modell da ist. Sonst OllamaBootstrapError.

    bestaetigen_cb wird gefragt, wenn ein Modell schon vorhanden ist, das Briefly
    nicht selbst geladen hat (etwa über ein fremdes OLLAMA_MODELS). Bei False
    startet Briefly den eigenen Server mit eigenem Modellordner neu. Läuft ein
    fremder Server, wird nur informiert.
    """
    lief_bereits_vorher = is_ollama_running(host)
    start_ollama_server(host, status_cb, progress_cb)
    check_min_version(host, status_cb)

    if bestaetigen_cb is not None and is_model_available(model, host):
        if lief_bereits_vorher:
            status_cb(f"Bereits laufendes Ollama mit Modell '{model}' gefunden - wird verwendet.")
        elif not bestaetigen_cb(model):
            neustarten_mit_eigenem_modellordner(host, status_cb)

    pull_model(model, host, status_cb, progress_cb)
