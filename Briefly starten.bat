@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

if not exist "ui_fenster.py" (
    echo ===================================================
    echo  FEHLER: ui_fenster.py wurde nicht neben dieser Datei gefunden.
    echo ===================================================
    echo.
    echo  Bitte die ZIP-Datei mit Rechtsklick - "Alle extrahieren"
    echo  komplett entpacken und diese .bat aus dem entpackten Ordner
    echo  heraus starten.
    echo.
    pause
    exit /b 1
)

if exist ".venv\Scripts\python.exe" goto :start

echo ===================================================
echo  Erste Einrichtung ^(nur beim allerersten Start^)
echo ===================================================
echo.

rem --- Python-Befehl automatisch ermitteln -----------------------------
rem Zuerst der "py"-Launcher, sonst python ohne den Platzhalter aus dem Store.
set "PYCMD="

py -3 --version >nul 2>nul
if not errorlevel 1 (
    set "PYCMD=py -3"
    goto :python_gefunden
)

where python >nul 2>nul
if errorlevel 1 goto :python_fehlt

for /f "delims=" %%P in ('where python') do (
    echo %%P | findstr /i "WindowsApps" >nul
    if errorlevel 1 (
        if not defined PYCMD set "PYCMD=python"
    )
)

if not defined PYCMD goto :python_ist_store_stub

:python_gefunden
echo Verwende Python: !PYCMD!
echo Erstelle virtuelle Umgebung ...
!PYCMD! -m venv .venv
if not exist ".venv\Scripts\python.exe" goto :venv_fehlgeschlagen

echo Installiere benoetigte Pakete ^(einmalig, kann einige Minuten dauern^) ...
".venv\Scripts\pip" install --upgrade pip >nul
".venv\Scripts\pip" install -r requirements.txt
if errorlevel 1 (
    echo FEHLER: Pakete konnten nicht installiert werden.
    pause
    exit /b 1
)

if not exist ".env" copy ".env.example" ".env" >nul

echo Einrichtung abgeschlossen.
echo.
goto :start

:python_fehlt
echo FEHLER: Python wurde nicht gefunden.
echo Bitte Python von https://www.python.org/downloads/ installieren.
echo WICHTIG beim Installer: Haken bei "Add python.exe to PATH" setzen
echo ^(der "py"-Launcher wird automatisch mitinstalliert^).
pause
exit /b 1

:python_ist_store_stub
echo ===================================================
echo  FEHLER: Nur der Microsoft-Store-Python-Platzhalter gefunden
echo ===================================================
echo.
echo  Bitte echtes Python installieren: https://www.python.org/downloads/
echo  ^(NICHT ueber den Microsoft Store^). Beim Installer "Add python.exe
echo  to PATH" ankreuzen, dann diese Datei erneut starten.
echo.
echo  Falls es weiterhin nicht klappt: Windows-Einstellungen - Apps -
echo  Erweiterte App-Einstellungen - App-Ausfuehrungsaliase - "python.exe"
echo  und "python3.exe" dort auf Aus stellen.
echo.
pause
exit /b 1

:venv_fehlgeschlagen
echo FEHLER: Virtuelle Umgebung konnte nicht erstellt werden.
pause
exit /b 1

:start
echo Starte Briefly ...
echo ^(Beim allerersten Start werden Ollama und das KI-Modell automatisch
echo  heruntergeladen - das kann ein paar Minuten dauern. Bitte warten,
echo  der Fortschritt wird im Fenster angezeigt.^)
echo.

".venv\Scripts\python" ui_fenster.py
if errorlevel 1 (
    echo.
    echo Die App wurde mit einem Fehler beendet - siehe logs\briefly.log
    pause
)
