; Bauen mit build_installer.bat, die Version kommt aus der Datei VERSION.
; Installiert pro Nutzer, weil Briefly seine Daten neben der .exe speichert.

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif

[Setup]
AppId={{B7C2D5E1-4A6F-4C3B-9E8A-2F1D7A5B6C41}
AppName=Briefly
AppVersion={#MyAppVersion}
AppPublisher=Briefly
AppPublisherURL=https://github.com/CookieakaKrizzpy/Briefly4U
DefaultDirName={localappdata}\Programs\Briefly
DefaultGroupName=Briefly
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\installer_output
OutputBaseFilename=Briefly-Setup-{#MyAppVersion}
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\Briefly.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "autostart"; Description: "Briefly beim Windows-Start im Hintergrund starten (damit Fristen-Erinnerungen immer erscheinen)"; GroupDescription: "Weitere Optionen:"; Flags: unchecked

[InstallDelete]
; Reste früherer Versionen entfernen, Nutzerdaten bleiben.
Type: filesandordirs; Name: "{app}\_internal"
Type: files; Name: "{app}\BrieflyNeu.exe"
Type: files; Name: "{group}\Briefly (neue Oberfläche).lnk"
Type: files; Name: "{userdesktop}\Briefly (neue Oberfläche).lnk"

[Files]
; Ohne Nutzerdaten und ohne den nachgeladenen Ollama-Ordner.
Source: "..\dist\Briefly\*"; DestDir: "{app}"; Excludes: "ollama_bin,ollama_bin\*,ollama_download,ollama_download\*,briefly.db,.env,settings.json,logs,logs\*"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Briefly"; Filename: "{app}\Briefly.exe"
Name: "{userdesktop}\Briefly"; Filename: "{app}\Briefly.exe"; Tasks: desktopicon

[Registry]
; Autostart nur mit Symbol neben der Uhr, ohne Fenster.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Briefly"; ValueData: """{app}\Briefly.exe"" --versteckt"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\Briefly.exe"; Description: "Briefly jetzt starten"; Flags: nowait postinstall skipifsilent
; Beim stillen Update aus der App gibt es keine "Briefly jetzt starten"-Auswahl, deshalb direkt neu starten.
Filename: "{app}\Briefly.exe"; Flags: nowait runasoriginaluser; Check: WizardSilent

[UninstallDelete]
; Den nachgeladenen Ollama-Ordner mit entfernen.
Type: filesandordirs; Name: "{app}\ollama_bin"
Type: filesandordirs; Name: "{app}\ollama_download"
