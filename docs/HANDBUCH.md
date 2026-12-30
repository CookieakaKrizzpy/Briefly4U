# Handbuch

## Ablauf

Neue Dateien im Eingangsordner erkennt Briefly selbst und analysiert sie.
Umbenannt und abgelegt wird erst nach deiner Bestätigung. Das gilt auch für
Fristen. War sich das Modell unsicher (unter 0,7), ist das beim Prüfen markiert.
Dann Absender und Datum genau ansehen.

Die Seiten sind Übersicht, Neue Dokumente, Fristen, Archiv und Einstellungen.
Dateien kannst du auch direkt ins Fenster ziehen.

## Fenster und Symbol neben der Uhr

Schließen versteckt das Fenster nur, Überwachung und Erinnerungen laufen weiter.
Öffnen, Pausieren und Beenden findest du im Menü des Symbols neben der Uhr. Beim
Maximieren oder mit F11 verschwindet die Titelleiste. Die Fensterknöpfe
erscheinen, wenn die Maus oben rechts an den Rand fährt.

Unter Einstellungen, "Start und Fenster" schaltest du den Autostart ein oder aus
und legst fest, ob Briefly beim Schließen weiterläuft oder sich beendet.
Erinnerungen kommen nur, solange es läuft.

## Fristen und Termine

Eine Frist heißt: bis zu einem Datum etwas tun. Ein Termin hat zusätzlich
Uhrzeit und Ort. Beim Prüfen wählst du "Weder noch", "Frist" oder "Termin".
Abgelegte Einträge änderst du über "Bearbeiten". "Termine nachprüfen" analysiert
alle abgelegten Dokumente, die nach einer Einladung aussehen und noch keinen
Termin haben.

Ein Brief kann mehrere Fristen haben, etwa zum Zahlen und zum Widersprechen.
Briefly schlägt sie beim Prüfen untereinander vor, und du kannst selbst welche
ergänzen. Zu jeder gehört ein kurzer Satz "Was muss ich tun?", der auch in den
Listen und in der Erinnerung steht.

Abgelaufenes bleibt unter "Abgelaufen" gespeichert und taucht in Übersicht und
Zählern nicht mehr auf. Unter Einstellungen, Erinnerungen lässt sich das ändern.
Erinnert wird standardmäßig ab sieben Tagen vorher.

## Mehrere Briefe in einem PDF

Briefly liest jede Seite lokal und schlägt vor, wo ein neuer Brief beginnt
(Seitenzahlen, Anreden, Titel, Antwortbögen, Zahlscheine). Bei mehr als einem
Brief erscheint unter "Neue Dokumente" die Schaltfläche "Prüfen & aufteilen".
Unsichere Stellen sind orange umrandet, Grenzen lassen sich ändern, leere Seiten
fallen weg. Das Original bleibt im Unterordner "Aufgeteilt (Originale)".

## Rückgängig

Direkt nach dem Ablegen bietet die Meldung unten "Rückgängig" an, später das
Archiv "Zurück in den Eingang". Die Dateien bekommen ihren alten Namen, Dokument
und Fristen werden entfernt, danach wird neu analysiert. Das geht, solange die
Dateien noch am Ablageort liegen.

## Suche

Die Suche im Archiv findet auch Wörter im Dokument. Den Text liest die
Texterkennung von Windows, bei PDFs mit Textebene kommt er direkt daraus. Dafür
muss ein Windows-Sprachpaket mit Texterkennung installiert sein.

Groß- und Kleinschreibung sind egal, "ueberweisung" findet "Überweisung".
Alle Suchwörter müssen vorkommen, Wortanfänge reichen. Der Text liegt in der
lokalen Datenbank. Abschalten und löschen kannst du ihn unter Einstellungen,
Erkennung.

## Duplikate

"Duplikate" im Archiv vergleicht alle Dateien im Zielordner:

- Identisch: Dateien sind bytegleich.
- Sehr ähnlich: derselbe Brief erneut aufgenommen. Bild, Absender und Datum
  passen. Gleiche Vorlagen mit anderem Inhalt zählen nicht.
- Folgeseite: gleiche Angaben, andere Bilder. Standardmäßig ausgeblendet.

Aufgeräumt wird nach Bestätigung. Die übrigen Dateien gehen in den Papierkorb,
ihre Fristen an den behaltenen Eintrag. Auf Laufwerken ohne Papierkorb wird
nichts gelöscht. "Kein Duplikat" blendet eine Gruppe dauerhaft aus.

Meldet Briefly schon beim Prüfen ein mögliches Duplikat, siehst du beide
Dokumente nebeneinander.

## Fotos bearbeiten

"Foto drehen / zuschneiden" beim Prüfen und im Archiv: drehen, Ausschnitt
aufziehen oder vier Ecken auf das Papier setzen. Das alte Foto geht in den
Papierkorb. iPhone-Fotos (HEIC) werden dabei als JPG gespeichert.

## Einlesen und Fristen-Scan

"Einlesen" (Archiv) findet Dateien im Zielordner, die Briefly nicht kennt. Der
"Fristen-Scan" prüft abgelegte Dokumente ohne Frist noch einmal. Beides läuft im
Hintergrund, lässt sich abbrechen und übernimmt Funde erst nach Bestätigung.

## Antwort entwerfen

Im Archiv öffnet "Antwort entwerfen" ein Schreiben aus einer festen Vorlage:
Widerspruch, Einspruch, Fristverlängerung, Unterlagen nachreichen,
Ratenzahlung, Termin verschieben oder allgemein. Absender, Datum und, falls im
Brieftext gefunden, Aktenzeichen oder Kundennummer sind eingetragen. Was Briefly
nicht weiß, steht in eckigen Klammern. Es ist keine Rechtsberatung. Frist und
Form stehen in der Belehrung des Briefs.

## Fristen aufs Handy

Ab Werk aus. Einrichten unter Einstellungen, "Fristen aufs Handy". Passwörter
liegen im Windows-Passwortspeicher.

iCloud-Kalender: Apple-ID und ein app-spezifisches Passwort von
account.apple.com eintragen, Verbindung testen, speichern. Briefly legt einen
Kalender "Briefly" an und gleicht ihn nach Änderungen, beim Start und alle paar
Stunden ab. Erinnert wird sieben Tage und einen Tag vorher um 9 Uhr. Andere
Kalender bleiben unberührt. Erledige Fristen in Briefly, am Handy gelöschte
werden wieder eingetragen.

E-Mail (Gmail oder iCloud): Adresse und App-Passwort eintragen, bei Gmail über
myaccount.google.com/apppasswords. Verschickt wird eine Mail mit Terminanhang,
sobald eine Frist neu ist oder sich ändert. Schon vorhandene schickt "Alle
offenen jetzt senden". Briefly liest kein Postfach. Übernommene Termine werden
nicht nachträglich geändert.

## Thunderbird und Outlook

Einstellbar unter Einstellungen, Kalender-Anbindung. Beides bleibt auf dem
Rechner.

- Thunderbird: den Netzwerkkalender `http://127.0.0.1:8420/fristen.ics`
  abonnieren. Er ist erreichbar, solange Briefly läuft.
- Outlook: Briefly schreibt die Termine direkt hinein. Ein Mail-Profil muss
  eingerichtet sein.

## Updates

Beim Start fragt Briefly die Release-Seite. Die installierte Version
aktualisiert sich über "Jetzt aktualisieren": Der Installer wird geladen, gegen
die SHA-256-Prüfsumme geprüft und still ausgeführt. Eine entpackte Kopie zeigt
nur den Link. Ist die Seite nicht erreichbar, steht das so da.

## Sicherung

Die Datenbank (`briefly.db`) wird täglich nach `backups/` gesichert, die letzten
sieben bleiben, dazu eine Sicherung vor jedem Versionswechsel. Unter
Einstellungen kannst du selbst sichern und wiederherstellen. Die Dokumente im
Zielordner sind darin nicht enthalten.

Unter "Zweiter Ort" wählst du eine externe oder zweite Festplatte. Dorthin kopiert
Briefly die Datenbank und neue oder geänderte Dokumente, alle paar Stunden,
solange es läuft. Dort wird nichts gelöscht. Ist die Festplatte nicht
angeschlossen, holt Briefly das beim nächsten Mal nach.

Kopiere die Datenbank nicht bei laufender App von Hand, daneben liegen noch die
Dateien `-wal` und `-shm`.

## Wenn etwas hakt

- Ein zweiter Start öffnet das laufende Fenster.
- Wird Ollama beendet, startet Briefly es bei der nächsten Analyse neu. Dabei
  wird nichts heruntergeladen.
- Das Protokoll liegt in `logs/briefly.log` (bis 1 MB, drei alte Stände). Unter
  Einstellungen lässt es sich als ZIP exportieren, ohne Dokumente und API-Key.

## Geschwindigkeit

Unter 12 GB Grafikspeicher rendert Briefly PDF-Seiten mit höchstens 120 dpi. Auf
einer 8-GB-Karte dauert eine Seite damit 20 bis 30 Sekunden statt über zwei
Minuten. Fotos bleiben unverändert (rund 80 Sekunden), verkleinert wurden
Absender falsch erkannt.

## Grenzen

- Von einem PDF werden höchstens 20 Seiten analysiert.
- Die Vorschläge zum Aufteilen können danebenliegen.
- Zusammengehörige Seiten werden vorgeschlagen, zusammengeführt wird erst nach
  Bestätigung.
