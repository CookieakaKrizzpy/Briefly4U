// Erfundene Beispieldaten für den Entwurf im Browser. In der App liefert Python
// dieselbe Struktur über dieselben Funktionen (ui_fenster.Bruecke).
(function () {
  const inTagen = (n) => {
    const d = new Date();
    d.setDate(d.getDate() + n);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  };

  window.BEISPIELDATEN = {
    gesamt: 148,
    sicherung: "heute, 08:12 Uhr",
    erkennung: { ok: true, titel: "Erkennung bereit", detail: "läuft lokal auf diesem PC" },
    fristen: [
      { id: 1, absender: "Finanzamt Musterstadt", betreff: "Einkommensteuerbescheid", art: "Widerspruchsfrist", datum: inTagen(4) },
      { id: 2, absender: "Stadtwerke Musterstadt", betreff: "Jahresabrechnung Strom", art: "Zahlungsfrist", datum: inTagen(9) },
      { id: 3, absender: "Beispiel Versicherung AG", betreff: "Beitragsanpassung", art: "Kuendigungsfrist", datum: inTagen(23) },
      { id: 4, absender: "Musterversand GmbH", betreff: "Ihre Bestellung", art: "Rueckgabefrist", datum: inTagen(27) },
      { id: 5, absender: "Amt für Beispiele", betreff: "Nachweise einreichen", art: "Sonstige", datum: inTagen(-3) },
      { id: 6, absender: "Beispielbank eG", betreff: "Zustimmung zu neuen Bedingungen", art: "Sonstige", datum: inTagen(75) },
      { id: 7, absender: "Vermietung Mustermann", betreff: "Nebenkostenabrechnung", art: "Zahlungsfrist", datum: inTagen(-48), dateiFehlt: true },
      { id: 8, absender: "Stadtkasse Musterstadt", betreff: "Gebührenbescheid", art: "Zahlungsfrist", datum: inTagen(-400) },
      { id: 9, absender: "Muster Krankenkasse", betreff: "Fragebogen", art: "Sonstige", datum: inTagen(-20), erledigt: true },
      { id: 10, absender: "Amt Musterstadt", betreff: "Einladung zum Gespräch", art: "Termin", datum: inTagen(2), uhrzeit: "08:00", ort: "Musterweg 1, Raum 3.14" },
      { id: 11, absender: "Praxis Dr. Beispiel", betreff: "Terminbestätigung", art: "Termin", datum: inTagen(-6), uhrzeit: "14:15", ort: "Praxis" },
    ],
    wartend: [
      { id: "Scan Stapel November.pdf", datei: "Scan Stapel November.pdf", pdf: true, seiten: 23 },
      { id: "Krankenkasse.pdf", datei: "Krankenkasse.pdf", pdf: true, seiten: 1 },
      { id: "IMG_2041.heic", datei: "IMG_2041.heic", pdf: false, seiten: 0 },
    ],
    wartendGesamt: 3,
    monate: [
      { monat: "2026-06", anzahl: 11 },
      { monat: "2026-07", anzahl: 18 },
      { monat: "2026-08", anzahl: 9 },
      { monat: "2026-09", anzahl: 24 },
      { monat: "2026-10", anzahl: 17 },
      { monat: "2026-11", anzahl: 31 },
    ],
    zuletzt: [
      { id: 1, absender: "Stadtwerke Musterstadt", betreff: "Jahresabrechnung Strom", kategorie: "Rechnung", abgelegt: inTagen(0) },
      { id: 2, absender: "Finanzamt Musterstadt", betreff: "Einkommensteuerbescheid", kategorie: "Finanzamt", abgelegt: inTagen(-1) },
      { id: 3, absender: "Beispiel Versicherung AG", betreff: "Beitragsanpassung", kategorie: "Versicherung", abgelegt: inTagen(-1) },
      { id: 4, absender: "Vermietung Mustermann", betreff: "Nebenkostenabrechnung", kategorie: "Vertrag", abgelegt: inTagen(-5) },
    ],
  };

  // Zum Ansehen des leeren Zustands: index.html?leer
  if (new URLSearchParams(location.search).has("leer")) {
    Object.assign(window.BEISPIELDATEN, { fristen: [], wartend: [], wartendGesamt: 0, zuletzt: [] });
  }

  const nurInDerApp = async () => ({ ok: false, meldung: "Entwurf: Das geht nur im Programmfenster." });
  const fristen = window.BEISPIELDATEN.fristen;
  for (const f of fristen) Object.assign(f, { erledigt: f.erledigt ?? false, uhrzeit: f.uhrzeit ?? "", ort: f.ort ?? "" });
  const arten = ["Zahlungsfrist", "Widerspruchsfrist", "Kuendigungsfrist", "Rueckgabefrist", "Termin", "Sonstige"];
  const finde = (id) => fristen.find((f) => f.id === id);

  // --- Eingang ---------------------------------------------------------------
  const dokument = (id, datei, absender, betreff, kategorie, mehr = {}) => ({
    id, datei, status: "pruefen", seiten: 1, aufteilbar: false, absender, betreff, kategorie, datum: inTagen(-2),
    hatFrist: false, fristDatum: "", fristArt: "", unsicher: false, duplikat: "", nurTeilAnalysiert: 0, ...mehr,
  });
  let eingang = [
    { id: "d1", datei: "Scan Stapel November.pdf", status: "sammel", seiten: 6, aufteilbar: true, briefe: 3 },
    dokument("d2", "Krankenkasse.pdf", "Muster Krankenkasse", "Einladung zur Beratung", "Versicherung",
      { seiten: 2, aufteilbar: true, hatFrist: true, fristDatum: inTagen(6), fristArt: "Termin", fristUhrzeit: "10:30", ort: "Filiale Musterstadt" }),
    dokument("d3", "IMG_2041.heic", "Beispielbank eG", "Neue Entgelte ab Januar", "Bank",
      { unsicher: true, hatFrist: true, fristDatum: inTagen(30), fristArt: "Sonstige", duplikat: "vermutlich dasselbe wie 'Entgelte.pdf'",
        duplikatZiel: { art: "archiv", id: 5 } }),
    dokument("d4", "Rechnung.pdf", "Stadtwerke Musterstadt", "Abschlagsrechnung", "Rechnung"),
    { id: "d5", datei: "unscharf.jpg", status: "fehler", seiten: 0, aufteilbar: false, fehler: "Das Bild konnte nicht gelesen werden.", hilfe: false },
    { id: "d6", datei: "Brief vom Amt.pdf", status: "analysiert", seiten: 1, aufteilbar: false },
  ];
  if (new URLSearchParams(location.search).has("leer")) eingang = [];
  let betrieb = "aktiv";
  const zurueck = new Map(); // Dokumentnummer -> Eintrag (für "Rückgängig")
  let nummer = 100;
  const legeAb = (id) => {
    const e = eingang.find((x) => x.id === id);
    eingang = eingang.filter((x) => x !== e);
    zurueck.set(++nummer, e);
    return nummer;
  };
  // Eine Seite als gezeichnetes Beispielblatt
  const blatt = (nr) => "data:image/svg+xml," + encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="420" height="594"><rect width="420" height="594" fill="#f4f3f8"/>` +
    `<text x="40" y="70" font-family="sans-serif" font-size="22" fill="#333">Beispielbrief – Seite ${nr}</text>` +
    Array.from({ length: 16 }, (_, i) => `<rect x="40" y="${120 + i * 26}" width="${i % 5 === 4 ? 200 : 340}" height="9" rx="4" fill="#c9c6d8"/>`).join("") +
    `</svg>`);

  // --- Archiv ----------------------------------------------------------------
  const absenderListe = ["Stadtwerke Musterstadt", "Finanzamt Musterstadt", "Beispiel Versicherung AG", "Vermietung Mustermann", "Beispielbank eG"];
  const themen = ["Jahresabrechnung", "Bescheid", "Beitragsanpassung", "Nebenkostenabrechnung", "Kontoauszug"];
  const kategorien = ["Rechnung", "Finanzamt", "Versicherung", "Vertrag", "Bank"];
  let archiv = Array.from({ length: 64 }, (_, i) => {
    const a = i % 5;
    const datum = i % 21 === 20 ? "" : inTagen(-i * 17);
    return {
      id: i + 1, absender: absenderListe[a], betreff: `${themen[a]} ${i + 1}`, kategorie: kategorien[a], datum,
      abgelegt: inTagen(-Math.floor(i / 3)), zusammenfassung: "Erfundenes Beispielschreiben.",
      dateiname: `${datum || "Unbekanntes_Datum"}_${absenderListe[a]}_${themen[a]}.pdf`, ordner: absenderListe[a],
      jahr: datum.slice(0, 4) || "Unbekanntes_Jahr", datei: i !== 7, fristen: i === 1 ? 1 : 0, dateien: i === 3 ? 2 : 1,
    };
  });
  if (new URLSearchParams(location.search).has("leer")) archiv = [];
  const imArchiv = (id) => archiv.find((d) => d.id === id);

  // --- Einstellungen -------------------------------------------------------
  const einstellungen = {
    ordner: { eingang: "C:\\Beispiel\\Eingang", ziel: "C:\\Beispiel\\Archiv" },
    erkennung: {
      provider: "ollama", modell: "qwen2.5vl:7b", apiKeyGesetzt: false, volltext: true, textAnzahl: 140, schwelle: 70, empfaenger: "Erika Muster",
      modelle: [
        { tag: "qwen2.5vl:3b", titel: "Schnell & genügsam", text: "Für schwächere Hardware – kleinerer Download, etwas ungenauer." },
        { tag: "qwen2.5vl:7b", titel: "Empfohlen", text: "Guter Kompromiss, empfohlen ab 8 GB Grafikspeicher." },
      ],
    },
    erinnerung: { vorlauf: 7, kalender: "aus", feed: "http://127.0.0.1:8420/fristen.ics", abgelaufene: new URLSearchParams(location.search).has("abgelaufen") },
    handy: {
      absender: false,
      icloud: { aktiv: false, benutzer: "", passwortGesetzt: false, status: "Noch nicht synchronisiert." },
      mail: { aktiv: true, anbieter: "gmail", anbieterListe: [{ id: "gmail", name: "Gmail" }, { id: "icloud", name: "iCloud" }],
        benutzer: "erika@example.org", empfaenger: "", passwortGesetzt: true, status: "Noch nichts gesendet." },
    },
    sicherung: "29.11.2026 08:12", version: "1.5.0",
  };
  const text = (t) => async () => ({ ok: true, text: t });

  // --- Werkzeuge, Foto, Update ------------------------------------------------
  const adresse = new URLSearchParams(location.search);
  let update = { version: adresse.has("update") ? "9.9.9" : "", installierbar: true, megabyte: 98, laeuft: false, anteil: 0, fehler: "" };
  let einrichtungNoetig = adresse.has("neuling");
  let werkzeugStand = { art: "", laeuft: false, text: "", anteil: 0, fehler: "", funde: [] };
  const kandidat = (id, absender) => ({ id, ort: `${absender} / 2026 / brief.pdf`, unsicher: id === "f2",
    felder: { absender, datum: inTagen(-40), betreff: "Gefundenes Schreiben", kategorie: "Rechnung", empfaenger: "", kurzzusammenfassung: "Erfunden.",
      hat_frist: id === "f1", frist_datum: id === "f1" ? inTagen(12) : "", frist_art: id === "f1" ? "Zahlungsfrist" : "" } });
  const gruppe = (id, art, name) => ({ id, art, sicherheit: art === "identisch" ? 100 : 80, begruendung: "Erfundene Begründung.", behalten: `d${id}1`,
    eintraege: [1, 2].map((n) => ({ schluessel: `d${id}${n}`, name: `${name}_${n}.pdf`, ort: `${name} / 2026`, erfasst: n === 1, groesse: 90000 * n,
      seiten: 1, geaendert: inTagen(-n), aufloesung: null, fristen: n === 1 ? 1 : 0, text: n === 1 ? `${name} – Abrechnung` : "" })) });
  const einladung = () => { const k = kandidat("f1", "Amt Musterstadt");
    Object.assign(k.felder, { hat_frist: true, frist_art: "Termin", termin_uhrzeit: "08:30", termin_ort: "Raum 117", betreff: "Einladung" });
    return { ...k, bisher: [{ id: 5, art: "Zahlungsfrist", datum: k.felder.frist_datum || inTagen(12), erledigt: false }] }; };
  const fundeFuer = (art) => art === "duplikate" ? [gruppe("g1", "identisch", "Stadtwerke"), gruppe("g2", "aehnlich", "Bank"), gruppe("g3", "inhalt", "Amt")]
    : art === "termine" ? [einladung()]
    : [kandidat("f1", "Stadtwerke Musterstadt"), kandidat("f2", "Beispielbank eG")];

  let vollbild = adresse.has("vollbild");
  window.ENTWURF_API = {
    fenster_stand: async () => ({ ok: true, vollbild }),
    fenster_steuern: async (aktion) => { if (aktion === "vollbild") vollbild = !vollbild; else if (aktion === "verkleinern") vollbild = false; return { ok: true }; },
    werkzeug_starten: async (art) => {
      werkzeugStand = { art, laeuft: true, text: "(1/2) brief.pdf", anteil: 0.5, fehler: "", funde: [] };
      setTimeout(() => (werkzeugStand = { art, laeuft: false, text: "", anteil: 1, fehler: "", funde: fundeFuer(art) }), 900);
      return { ok: true };
    },
    werkzeug_stand: async () => ({ ok: true, daten: { ...structuredClone(werkzeugStand), kategorien: ["Rechnung", "Bank"], fristArten: arten, absender: ["Stadtwerke Musterstadt"] } }),
    werkzeug_abbrechen: async () => { werkzeugStand = { ...werkzeugStand, laeuft: false, text: "Abgebrochen.", funde: [] }; return { ok: true }; },
    fund_bild: async () => ({ ok: true, bild: blatt(1) }),
    fund_oeffnen: nurInDerApp,
    fund_uebernehmen: async (id, f) => (f.hat_frist && !f.frist_datum ? { ok: false, meldung: "Bitte ein gültiges Fristdatum wählen." }
      : (werkzeugStand.funde = werkzeugStand.funde.filter((x) => x.id !== id), { ok: true })),
    fund_ueberspringen: async (id) => { werkzeugStand.funde = werkzeugStand.funde.filter((x) => x.id !== id); return { ok: true }; },
    duplikate_aufraeumen: async (id) => { werkzeugStand.funde = werkzeugStand.funde.filter((x) => x.id !== id); return { ok: true, entfernt: 1, uebernommeneFristen: 0, fehler: [] }; },
    kein_duplikat: async (id) => { werkzeugStand.funde = werkzeugStand.funde.filter((x) => x.id !== id); return { ok: true }; },
    ausnahmen_zuruecksetzen: async () => ({ ok: true }),
    bild_laden: async () => ({ ok: true, bild: blatt(1) }),
    bild_speichern: async (ziel, drehung, auswahl) => (!drehung && !auswahl ? { ok: false, meldung: "Es gibt nichts zu ändern." } : { ok: true, meldung: "Foto gespeichert (Entwurf)." }),
    datei_ablegen: async (name) => (/\.(pdf|jpe?g|png|heic|webp|gif|heif)$/i.test(name) ? { ok: true, datei: name } : { ok: false, meldung: `Nicht unterstützt: ${name}` }),
    update_stand: async () => ({ ok: true, update: structuredClone(update) }),
    update_installieren: async () => { update = { ...update, laeuft: true, anteil: 0.4 }; setTimeout(() => (update = { ...update, laeuft: false, fehler: "Entwurf: nichts installiert." }), 1200); return { ok: true }; },
    einrichtung_abschliessen: async () => { einrichtungNoetig = false; betrieb = "aktiv"; return { ok: true }; },
    modell_frage_beantworten: async () => ({ ok: true }),
    einstellungen: async () => ({ ok: true, daten: structuredClone(einstellungen) }),
    einstellung_ordner_waehlen: nurInDerApp,
    einstellung_ordner_oeffnen: nurInDerApp,
    einstellungen_speichern: async (werte, bestaetigt) => {
      if (!/^[\w.\-:/]+$/.test(werte.modell)) return { ok: false, meldung: "Bitte einen gültigen Modellnamen angeben, z. B. qwen2.5vl:7b." };
      const e = einstellungen.erkennung;
      if (!bestaetigt && (werte.provider !== e.provider || werte.modell !== e.modell)) return { ok: false, nachfrage: "Ist das Modell noch nicht vorhanden, wird es heruntergeladen (mehrere GB)." };
      Object.assign(e, { provider: werte.provider, modell: werte.modell, volltext: werte.volltext, schwelle: werte.schwelle, empfaenger: werte.empfaenger });
      Object.assign(einstellungen.erinnerung, { vorlauf: Number(werte.vorlauf), kalender: werte.kalender, abgelaufene: werte.abgelaufene });
      return { ok: true };
    },
    volltext_loeschen: async () => { einstellungen.erkennung.textAnzahl = 0; return { ok: true, meldung: "Gespeicherten Text gelöscht." }; },
    hardware_analysieren: async () => ({ ok: true, tag: "qwen2.5vl:3b", text: "Erkannt: Beispiel-Grafikkarte.\n\nEmpfehlung: Schnell & genügsam" }),
    icloud_testen: async (f) => (f.benutzer.includes("@") ? { ok: true, text: "Anmeldung erfolgreich." } : { ok: false, meldung: "Bitte Apple-ID und app-spezifisches Passwort eingeben." }),
    icloud_speichern: async (f) => { Object.assign(einstellungen.handy.icloud, { aktiv: f.aktiv, benutzer: f.benutzer, status: "Abgeglichen." }); return { ok: true, text: "Gespeichert – der Abgleich läuft." }; },
    icloud_abmelden: async () => { einstellungen.handy.icloud.status = "Abgemeldet."; einstellungen.handy.icloud.aktiv = false; return { ok: true, text: "Abgemeldet." }; },
    mail_testen: text("Testmail gesendet (Entwurf)."),
    mail_speichern: async (f) => { einstellungen.handy.mail.aktiv = f.aktiv; einstellungen.handy.mail.status = "Gespeichert."; return { ok: true, text: "Gespeichert." }; },
    mail_alle_senden: text("2 Fristen gesendet (Entwurf)."),
    mail_abmelden: async () => { Object.assign(einstellungen.handy.mail, { aktiv: false, passwortGesetzt: false, status: "Abgemeldet." }); return { ok: true, text: "Abgemeldet." }; },
    konto_seite_oeffnen: nurInDerApp,
    sicherung_speichern: nurInDerApp,
    sicherung_waehlen: async () => ({ ok: true, name: "auto-2026-11-28.db" }),
    sicherung_wiederherstellen: async () => ({ ok: true, bisher: "vor-wiederherstellung.db" }),
    sicherungsordner_oeffnen: nurInDerApp,
    logs_exportieren: nurInDerApp,
    update_pruefen: async () => { update.version = "9.9.9"; return { ok: true, status: "update", text: "Neue Version verfügbar: 9.9.9" }; },
    update_seite_oeffnen: nurInDerApp,
    archiv: async () => ({ ok: true, daten: { dokumente: structuredClone(archiv), volltext: true } }),
    archiv_suche: async (text) => ({ ok: true, treffer: text.toLowerCase().includes("zähler") ? { 1: "… Stand am [Zähler] 4711 …", 6: "… [Zähler] abgelesen …" } : {} }),
    archiv_detail: async (id) => {
      const d = imArchiv(id);
      return { ok: true, daten: {
        ...structuredClone(d), seiten: d.datei ? d.dateien : 0, bilder: d.id === 4 ? [1, 2] : [],
        felder: { absender: d.absender, empfaenger: "Erika Muster", datum: d.datum, betreff: d.betreff, kategorie: d.kategorie, kurzzusammenfassung: d.zusammenfassung },
        alleFristen: d.fristen ? [{ art: "Zahlungsfrist", datum: inTagen(9), erledigt: false }] : [],
        kategorien, absenderListe,
      } };
    },
    archiv_bild: async (id, nr) => ({ ok: true, bild: blatt(nr) }),
    archiv_ordner_oeffnen: nurInDerApp,
    archiv_speichern: async (id, felder, umbenennen) => {
      const d = imArchiv(id);
      const nameBetroffen = ["absender", "datum", "betreff"].some((n) => felder[n] !== d[n]);
      if (nameBetroffen && umbenennen === null) return { ok: false, umbenennen: { name: `${felder.datum}_${felder.absender}_${felder.betreff}.pdf`, ordner: `${felder.absender} / ${felder.datum.slice(0, 4)}` } };
      Object.assign(d, { absender: felder.absender, betreff: felder.betreff, datum: felder.datum, kategorie: felder.kategorie, zusammenfassung: felder.kurzzusammenfassung });
      return { ok: true, umbenannt: Boolean(nameBetroffen && umbenennen) };
    },
    archiv_zurueck: async (id) => { archiv = archiv.filter((d) => d.id !== id); return { ok: true }; },
    archiv_entfernen: async (id, mit) => { archiv = archiv.filter((d) => d.id !== id); return { ok: true, dateien: mit ? 1 : 0, dateienFehlen: false }; },
    ordner_liste: async () => ({ ok: true, ordner: absenderListe.map((name) => ({ name, jahre: ["2025", "2026"] })) }),
    ordner_zusammenfuehren: async (namen, ziel) => {
      const betroffen = archiv.filter((d) => namen.includes(d.ordner));
      for (const d of betroffen) Object.assign(d, { ordner: ziel, absender: ziel });
      return { ok: true, anzahl: betroffen.length };
    },
    aenderungen_pruefen: async () => ({ ok: true, aktualisiert: 2, mehrdeutig: [], nichtGefunden: ["Alt.pdf"] }),
    uebersicht: async () => {
      const daten = structuredClone(window.BEISPIELDATEN);
      daten.fristen = daten.fristen.filter((f) => !f.erledigt);
      daten.betrieb = { art: betrieb, text: "", hilfe: false, anfragen: 0 };
      daten.abgelaufeneAnzeigen = einstellungen.erinnerung.abgelaufene;
      daten.wartend = eingang.slice(0, 6).map((e) => ({ id: e.datei, datei: e.datei, pdf: e.datei.endsWith(".pdf"), seiten: e.seiten, eintrag: e }));
      daten.wartendGesamt = eingang.length;
      daten.ohneDatum = archiv.filter((d) => !d.datum).length;
      daten.update = structuredClone(update);
      daten.einrichtungNoetig = einrichtungNoetig;
      return { ok: true, daten };
    },
    eingang_stand: async () => ({ ok: true, betrieb: { art: betrieb, text: "", hilfe: false, anfragen: 0, fortschritt: null, frage: null, frist: { nummer: adresse.has("frist") ? 1 : 0, id: "d2", titel: "Neuer Termin erkannt", text: "Muster Krankenkasse: Termin bald" } }, eintraege: betrieb === "aktiv" ? structuredClone(eingang) : [] }),
    eingang_pausieren: async () => { betrieb = "pausiert"; return { ok: true }; },
    eingang_fortsetzen: async () => { betrieb = "aktiv"; return { ok: true }; },
    eingang_hilfe: nurInDerApp,
    eintrag_bild: async (id, nr) => ({ ok: true, bild: blatt(nr) }),
    eintrag_detail: async (id) => {
      const e = eingang.find((x) => x.id === id);
      return { ok: true, daten: {
        id, datei: e.datei, seiten: e.seiten, bearbeitbar: e.datei.endsWith(".heic"),
        felder: { absender: e.absender, empfaenger: "Erika Muster", datum: e.datum, ablage_jahr: e.datum.slice(0, 4), betreff: e.betreff,
          kategorie: e.kategorie, hat_frist: e.hatFrist, frist_datum: e.fristDatum, frist_art: e.fristArt,
          termin_uhrzeit: e.fristUhrzeit ?? "", termin_ort: e.ort ?? "", kurzzusammenfassung: "Erfundene Zusammenfassung." },
        konfidenz: e.unsicher ? 0.55 : 0.94, unsicher: e.unsicher, duplikat: e.duplikat, duplikatZiel: e.duplikatZiel ?? null,
        gruppe: id === "d4" ? [{ id: "d3", datei: "IMG_2041.heic", text: "Beispielbank eG: Neue Entgelte ab Januar", gleich: false }] : [],
        absender: ["Muster Krankenkasse", "Stadtwerke Musterstadt AG"], jahre: ["2026", "2025", "Unbekanntes_Jahr"],
        kategorien: ["Behoerde", "Finanzamt", "Versicherung", "Bank", "Rechnung", "Vertrag", "Werbung", "Sonstiges"],
        fristArten: arten,
        aehnlicherOrdner: id === "d4" ? "Stadtwerke Musterstadt AG" : "",
      } };
    },
    aehnlicher_ordner: async (name) => ({ ok: true, ordner: name === "Stadtwerke Musterstadt" ? "Stadtwerke Musterstadt AG" : "" }),
    eintrag_ablegen: async (id, felder, gruppe, trotz) => {
      if (felder.hat_frist && !felder.frist_datum) return { ok: false, meldung: "Für eine Frist oder einen Termin fehlt ein gültiges Datum." };
      if (id === "d3" && !trotz) return { ok: false, nachfrage: "Ein Dokument mit demselben Absender, Datum und Betreff ist bereits abgelegt.", vergleich: { art: "archiv", id: 5 } };
      const dokumentId = legeAb(id);
      for (const g of gruppe) legeAb(g);
      return { ok: true, dokumentId, ablageort: `${felder.absender} / ${felder.ablage_jahr} / Beispiel.pdf` };
    },
    eintraege_ablegen: async (ids) => {
      const gut = ids.filter((id) => { const e = eingang.find((x) => x.id === id); return !e.hatFrist && !e.unsicher; });
      const uebersprungen = ids.filter((id) => !gut.includes(id)).map((id) => `${eingang.find((x) => x.id === id).datei} (Frist erkannt)`);
      return { ok: true, abgelegt: gut.map(legeAb), uebersprungen };
    },
    ablage_zurueck: async (ids) => { for (const id of ids) eingang.push(zurueck.get(id)); return { ok: true }; },
    eintrag_verwerfen: async (id, gruppe) => { eingang = eingang.filter((e) => e.id !== id && !gruppe.includes(e.id)); return { ok: true }; },
    eintrag_erneut: async (id) => { eingang.find((e) => e.id === id).status = "analysiert"; return { ok: true }; },
    eintrag_ein_brief: async (id) => { eingang.find((e) => e.id === id).status = "analysiert"; return { ok: true }; },
    eintrag_aufteil_vorschlag: async (id) => ({ ok: true, daten: { id, datei: eingang.find((e) => e.id === id).datei, seiten: [
      { nr: 1, neu: true, leer: false, sicherheit: "sicher", grund: "erste Seite" },
      { nr: 2, neu: false, leer: false, sicherheit: "sicher", grund: "'Seite 2 von 2'" },
      { nr: 3, neu: false, leer: true, sicherheit: "sicher", grund: "leere bzw. einfarbige Seite" },
      { nr: 4, neu: true, leer: false, sicherheit: "wahrscheinlich", grund: "Anrede 'Sehr geehrte'" },
      { nr: 5, neu: true, leer: false, sicherheit: "unsicher", grund: "kein eindeutiger Hinweis - bitte prüfen" },
      { nr: 6, neu: false, leer: false, sicherheit: "wahrscheinlich", grund: "Anlage ('Zahlschein')" },
    ] } }),
    eintrag_aufteilen: async (id, briefe) => { eingang = eingang.filter((e) => e.id !== id); return { ok: true, anzahl: briefe.length, originalGeblieben: false }; },
    fristen: async () => ({
      ok: true,
      daten: {
        arten, abgelaufeneAnzeigen: einstellungen.erinnerung.abgelaufene,
        fristen: structuredClone(fristen).map((f) => ({
          ...f, absenderGespeichert: f.absender, artGespeichert: f.art, dateiname: `${f.betreff}.pdf`, datei: !f.dateiFehlt,
        })),
      },
    }),
    fristen_erledigt: async (ids, erledigt) => { for (const id of ids) finde(id).erledigt = erledigt; return { ok: true }; },
    frist_speichern: async (id, felder) => {
      if (!felder.datum) return { ok: false, meldung: "Bitte ein Datum wählen." };
      const termin = felder.art === "Termin";
      Object.assign(finde(id), { absender: felder.absender || "(unbekannt)", datum: felder.datum, art: felder.art || "Sonstige",
        uhrzeit: termin ? felder.uhrzeit : "", ort: termin ? felder.ort : "" });
      return { ok: true };
    },
    fristen_kalender: nurInDerApp,
    frist_oeffnen: nurInDerApp,
    dokument_oeffnen: nurInDerApp,
    eingang_oeffnen: nurInDerApp,
    dateien_hinzufuegen: nurInDerApp,
  };
})();
