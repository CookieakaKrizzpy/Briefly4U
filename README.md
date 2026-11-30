<div align="center">
  <img src="logo.png" alt="Briefly Logo" width="140" />

  # Briefly

  Post sortieren und Fristen im Blick behalten, auf dem eigenen PC.

  ![Windows](https://img.shields.io/badge/windows-10%20%7C%2011-7C3AED)
  ![Lizenz](https://img.shields.io/badge/lizenz-AGPL--3.0-7C3AED)
  ![Version](https://img.shields.io/github/v/release/CookieakaKrizzpy/Briefly4U?color=7C3AED&label=version)
</div>

Briefly liest Fotos und Scans deiner Briefe aus, benennt die Dateien
vernünftig, legt sie nach Absender und Jahr ab und erinnert dich an Fristen und
Termine.

Das Projekt ist noch jung. Wenn etwas hakt oder fehlt, schreib es in die
[Issues](../../issues), bitte ohne Fotos oder Angaben aus echten Briefen.

## Wie es dazu kam

Server einrichten, mit Docker-Containern jonglieren, nachts um drei einen
Fehler jagen: geht alles. Ein Brief vom Amt: Endgegner.

Mein bewährtes System sah so aus: Post öffnen, "mache ich gleich" denken, den
Brief auf den Stapel legen und mich dann mit irgendetwas beschäftigen, das
garantiert kein Brief ist. Je amtlicher der Umschlag aussah, desto gründlicher
habe ich ihn vergessen. Gelb und mit Fenster hatte praktisch keine Chance, die
Frist darin auch nicht.

Mehr Disziplin wäre eine Lösung gewesen. Ich habe mich für die realistische
entschieden und Briefly gebaut. Jetzt reicht ein Foto, bevor der Brief im
Stapel verschwindet, und das Merken übernimmt jemand, der dafür geeignet ist.

Solche Programme gibt es auch zu kaufen. So kompliziert ist die Idee aber nicht,
und beim Selbermachen lernt man deutlich mehr als aus dem zehnten Tutorial.

## Was es kann

- Absender, Datum, Betreff, Kategorie und Fristen erkennen. Abgelegt wird erst,
  wenn du es bestätigt hast.
- Einladungen und Vorladungen als Termin mit Uhrzeit und Ort übernehmen.
- Mehrere Briefe, die in einem PDF gelandet sind, wieder trennen.
- Nach Absender und Jahr ablegen und dabei ähnliche Schreibweisen eines
  Absenders bemerken.
- Eine falsche Ablage rückgängig machen.
- Auch den Text in den Briefen durchsuchen.
- Doppelt abfotografierte Briefe finden und nebeneinander zeigen.
- Fotos drehen und zuschneiden.
- An Fristen erinnern, auf Wunsch auch über iCloud-Kalender, Outlook,
  Thunderbird oder E-Mail.
- Die Datenbank täglich sichern.

Alle Einzelheiten stehen im [Handbuch](docs/HANDBUCH.md).

## Datenschutz

Die Erkennung läuft über [Ollama](https://ollama.com) mit einem Modell auf
deinem Rechner, deine Dokumente werden nicht hochgeladen. Wer will, kann in den
Einstellungen auf die Cloud-Erkennung von Anthropic umschalten. Ab Werk ist sie
aus.

Ins Netz geht Briefly für die Einrichtung, die Suche nach Updates und, falls
eingeschaltet, für die Handy-Funktionen. Dabei werden Fristart und Datum
übertragen, bei Terminen auch die Uhrzeit, Absender und Ort nur auf Wunsch.

Es gibt kein Tracking. Die Oberfläche läuft in Microsofts WebView2, das Briefly
vom Netz trennt, und beim selbst gestarteten Ollama sind die Cloud-Funktionen
abgeschaltet. Läuft auf deinem PC schon ein eigenes Ollama, gelten dessen
Einstellungen. Für die Diagnosedaten von Windows gilt, was du dort eingestellt
hast.

## Screenshots

Alle Angaben in den Bildern sind erfunden.

<table>
  <tr>
    <td align="center" colspan="2">Übersicht<br/><img src="screenshots/uebersicht.png" width="780" /></td>
  </tr>
  <tr>
    <td align="center">Neue Dokumente<br/><img src="screenshots/neue-dokumente.png" width="380" /></td>
    <td align="center">Termin prüfen<br/><img src="screenshots/pruefen-termin.png" width="380" /></td>
  </tr>
  <tr>
    <td align="center">Fristen und Termine<br/><img src="screenshots/fristen.png" width="380" /></td>
    <td align="center">Archiv<br/><img src="screenshots/archiv.png" width="380" /></td>
  </tr>
  <tr>
    <td align="center" colspan="2">Mögliche Duplikate<br/><img src="screenshots/duplikat.png" width="780" /></td>
  </tr>
</table>

## Installieren

Du brauchst Windows 10 oder 11, die WebView2-Laufzeit (bei Windows 11 dabei) und
rund 8 GB freien Speicher. Empfohlen ist eine NVIDIA-Grafikkarte mit mindestens
8 GB. Auf so einer Karte dauert eine PDF-Seite etwa eine halbe Minute, ein Foto
gut eine Minute. Ohne Grafikkarte funktioniert es auch, aber viel langsamer.

Lade unter [Releases](../../releases) die Datei `Briefly-Setup-<Version>.exe`
(etwa 80 MB) und führe sie aus. Administratorrechte sind nicht nötig. Beim
ersten Start lädt Briefly Ollama und das Modell herunter, falls sie fehlen.

Ein Update installierst du einfach darüber, Dokumente, Fristen und Einstellungen
bleiben erhalten. Der Installer ist nicht signiert, deshalb meldet sich
eventuell Windows SmartScreen. Dort geht es über "Weitere Informationen" und
"Trotzdem ausführen" weiter.

## Aus dem Quellcode starten

Nötig ist [Python](https://www.python.org/downloads/) 3.11 oder neuer.

```powershell
git clone https://github.com/CookieakaKrizzpy/Briefly4U.git
```

Dann im Ordner `Briefly starten.bat` doppelklicken. Beim ersten Mal richtet sie
eine virtuelle Umgebung ein. Ist Briefly auch installiert, nutzt der Start aus
dem Quellcode dessen Daten. Mit `ui_fenster.py --daten ORDNER` nimmt er einen
anderen Ordner.

Tests:

```powershell
.venv\Scripts\python.exe -m pytest
```

Für den Installer braucht es einmalig Inno Setup:

```powershell
winget install JRSoftware.InnoSetup
```

```powershell
.\build_installer.bat
```

## Lizenz

Copyright © 2026 DanteDi

Briefly steht unter der [GNU Affero General Public License, Version 3](LICENSE).
Du darfst es nutzen, verändern und weitergeben. Gibst du eine veränderte Fassung
weiter oder bietest sie als Dienst an, muss ihr Quellcode unter derselben Lizenz
verfügbar sein. Eine Gewährleistung gibt es nicht. Die Lizenzen der enthaltenen
Bibliotheken stehen in [THIRD_PARTY.md](THIRD_PARTY.md).
