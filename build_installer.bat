@echo off
setlocal

if not exist ".venv\Scripts\python.exe" (
    echo Bitte zuerst "Briefly starten.bat" ausfuehren ^(richtet .venv ein^).
    exit /b 1
)

set /p VERSION=<VERSION
echo Baue Briefly %VERSION% ...

".venv\Scripts\python.exe" -m PyInstaller Briefly.spec --noconfirm
if errorlevel 1 (
    echo FEHLER beim Bauen der Anwendung.
    exit /b 1
)

set ISCC=
for %%P in (
    "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
    "%ProgramFiles%\Inno Setup 6\ISCC.exe"
    "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
) do if exist %%P set ISCC=%%~P

if "%ISCC%"=="" (
    echo Inno Setup 6 nicht gefunden. Installieren: winget install JRSoftware.InnoSetup
    exit /b 1
)

"%ISCC%" /DMyAppVersion=%VERSION% installer\Briefly.iss
if errorlevel 1 (
    echo FEHLER beim Bauen des Installers.
    exit /b 1
)

echo.
echo Fertig: installer_output\Briefly-Setup-%VERSION%.exe
