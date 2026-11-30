# Verwendete Software Dritter

Briefly steht unter der GNU Affero General Public License, Version 3 (siehe
[LICENSE](LICENSE)). Der Installer enthält die folgenden Bestandteile; für sie
gelten ihre eigenen Lizenzen.

## Python-Pakete

| Paket | Zweck | Lizenz |
|---|---|---|
| [PyMuPDF](https://github.com/pymupdf/PyMuPDF) (mit MuPDF) | PDFs lesen und darstellen | AGPL-3.0 (oder kommerzielle Lizenz von Artifex) |
| [pillow-heif](https://github.com/bigcat88/pillow_heif) | HEIC-Fotos | BSD-3-Clause; die Programmpakete insgesamt GPL, siehe unten |
| [Pillow](https://github.com/python-pillow/Pillow) | Bildverarbeitung | MIT-CMU |
| [opencv-python-headless](https://github.com/opencv/opencv-python) | Perspektive und Belichtung | Apache-2.0 |
| [NumPy](https://github.com/numpy/numpy) (mit OpenBLAS) | Rechnen mit Bilddaten | BSD-3-Clause und weitere |
| [pywebview](https://github.com/r0x0r/pywebview) | Programmfenster | BSD-3-Clause |
| [pythonnet](https://github.com/pythonnet/pythonnet), [clr-loader](https://github.com/pythonnet/clr-loader) | Brücke zu .NET | MIT |
| [bottle](https://github.com/bottlepy/bottle), [proxy_tools](https://github.com/jtushman/proxy_tools) | von pywebview benötigt | MIT |
| [pystray](https://github.com/moses-palmer/pystray), [six](https://github.com/benjaminp/six) | Symbol neben der Uhr | LGPL-3.0, MIT |
| [plyer](https://github.com/kivy/plyer) | Benachrichtigungen | MIT |
| [watchdog](https://github.com/gorakhargosh/watchdog) | Eingangsordner überwachen | Apache-2.0 |
| [pywin32](https://github.com/mhammond/pywin32) | Windows- und Outlook-Zugriff | PSF-2.0 |
| [PyWinRT](https://github.com/pywinrt/pywinrt) | Windows-Texterkennung | MIT |
| [python-dotenv](https://github.com/theskumar/python-dotenv) | Konfiguration | BSD-3-Clause |
| [ollama-python](https://github.com/ollama/ollama-python) | Anbindung an Ollama | MIT |
| [anthropic](https://github.com/anthropics/anthropic-sdk-python) | optionale Cloud-Erkennung | MIT |
| [HTTPX](https://github.com/encode/httpx), httpcore, httpx2, httpcore2 | Netzwerkzugriffe | BSD-3-Clause |
| [anyio](https://github.com/agronholm/anyio), [h11](https://github.com/python-hyper/h11), [sniffio](https://github.com/python-trio/sniffio), [truststore](https://github.com/sethmlarson/truststore) | von den Netzwerkpaketen benötigt | MIT bzw. MIT/Apache-2.0 |
| [idna](https://github.com/kjd/idna) | Internationale Domainnamen | BSD-3-Clause |
| [certifi](https://github.com/certifi/python-certifi) | Stammzertifikate | MPL-2.0 |
| [pydantic](https://github.com/pydantic/pydantic), pydantic-core, annotated-types, typing-inspection | Datenprüfung | MIT |
| [typing_extensions](https://github.com/python/typing_extensions) | Typen | PSF-2.0 |
| [jiter](https://github.com/pydantic/jiter), [docstring_parser](https://github.com/rr-/docstring_parser) | von anthropic benötigt | MIT |

## In diesen Paketen enthaltene Bibliotheken

| Bibliothek | Lizenz | Quellcode |
|---|---|---|
| x265 | GPL-2.0-or-later | <https://bitbucket.org/multicoreware/x265_git> |
| libheif | LGPL-3.0 | <https://github.com/strukturag/libheif> |
| libde265 | LGPL-3.0 | <https://github.com/strukturag/libde265> |
| FFmpeg (in OpenCV) | LGPL-2.1 | <https://github.com/FFmpeg/FFmpeg> |
| libgcc, libstdc++ | GPL-3.0 mit GCC-Laufzeitausnahme | <https://gcc.gnu.org> |
| libwinpthread | MIT und BSD | <https://www.mingw-w64.org> |
| OpenSSL | Apache-2.0 | <https://github.com/openssl/openssl> |
| SQLite | gemeinfrei | <https://sqlite.org> |
| libffi | MIT | <https://github.com/libffi/libffi> |
| Microsoft WebView2 SDK, Visual-C++-Laufzeit | Lizenzbedingungen von Microsoft | <https://developer.microsoft.com/microsoft-edge/webview2/> |

Weitere von OpenCV mitgebrachte Bibliotheken nennt die Datei
`LICENSE-3RD-PARTY.txt` im Paket
[opencv-python](https://github.com/opencv/opencv-python).

## Laufzeit und Build

| Bestandteil | Lizenz |
|---|---|
| [Python](https://www.python.org) | PSF-2.0 |
| [PyInstaller](https://pyinstaller.org) (Startprogramm der .exe) | GPL-2.0-or-later mit Ausnahme für gebaute Programme |
| [Inno Setup](https://jrsoftware.org/isinfo.php) (Installer) | Inno-Setup-Lizenz |

## Nicht im Installer enthalten

[Ollama](https://github.com/ollama/ollama) (MIT) und das KI-Modell werden bei
Bedarf bei der Einrichtung heruntergeladen. Das Standardmodell
`qwen2.5vl:7b` steht unter Apache-2.0; für andere Modelle gelten deren eigene
Bedingungen.
