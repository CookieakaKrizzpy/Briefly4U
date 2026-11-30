@echo off
setlocal

if not exist ".venv\Scripts\python.exe" (
    echo Bitte zuerst "Briefly starten.bat" ausfuehren ^(richtet .venv ein^).
    pause
    exit /b 1
)

echo Baue Briefly.exe ...
".venv\Scripts\pyinstaller" Briefly.spec --noconfirm
if errorlevel 1 (
    echo FEHLER beim Bauen.
    pause
    exit /b 1
)

echo.
echo ===================================================
echo  Fertig! Die Anwendung liegt in: dist\Briefly\
echo  Ollama wird beim ersten Start geladen, falls keines vorhanden ist.
echo ===================================================
pause
