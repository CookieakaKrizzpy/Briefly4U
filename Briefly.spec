# Build: build.bat oder pyinstaller Briefly.spec
# Ollama gehört nicht zum Build, die App lädt es bei Bedarf.

a = Analysis(
    ["ui_fenster.py"],
    pathex=[],
    binaries=[],
    datas=[
        (".env.example", "."),
        ("assets", "assets"),
        ("VERSION", "."),
        ("ui", "ui"),
        ("LICENSE", "."),
        ("THIRD_PARTY.md", "."),
    ],
    # plyer lädt sein Windows-Backend dynamisch, PyInstaller findet es nicht selbst.
    hiddenimports=["plyer.platforms.win.notification"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Die Oberfläche läuft in WebView2, Tk wird nicht gebraucht.
    excludes=["tkinter", "customtkinter", "tkinterdnd2"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Briefly",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    icon="assets/icon.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="Briefly",
)
