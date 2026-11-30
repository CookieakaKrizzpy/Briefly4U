// Archiv: abgelegte Dokumente suchen und filtern, ansehen, korrigieren,
// zurücklegen, entfernen; Absender-Ordner pflegen.
"use strict";

const ARCHIV_SCHRITT = 50; // so viele Einträge werden auf einmal gezeigt

let archivDaten = null; // letzter Stand von api.archiv()
let textTreffer = {}; // Kennung -> Ausschnitt aus dem Dokumenttext
let archivSichtbar = ARCHIV_SCHRITT;
let geoeffnet = null; // Dokument im Detail-Dialog
let sucheTimer;
const archivBilder = new Map(); // Kennung -> Bildadresse (null: wird geladen)

const filter = () => ({
  suche: $("#ar-suche").value.trim().toLowerCase(),
  absender: $("#ar-absender").value,
  jahr: $("#ar-jahr").value,
  kategorie: $("#ar-kategorie").value,
  sortierung: $("#ar-sortierung").value,
});

const deutschesDatum = (iso) => (/^\d{4}-\d{2}-\d{2}$/.test(iso)
  ? alsDatum(iso).toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit", year: "numeric" })
  : iso);
const jahrVon = (d) => (/^\d{4}/.test(d.datum) ? d.datum.slice(0, 4) : "ohne");

function gefiltert() {
  const f = filter();
  const woerter = f.suche.split(/\s+/).filter(Boolean);
  const liste = archivDaten.dokumente.filter((d) => {
    if (f.absender && d.absender !== f.absender) return false;
    if (f.jahr && jahrVon(d) !== f.jahr) return false;
    if (f.kategorie && d.kategorie !== f.kategorie) return false;
    if (!woerter.length || textTreffer[d.id] !== undefined) return true;
    const text = [d.absender, d.betreff, anzeige(d.kategorie), d.zusammenfassung, d.dateiname, d.ordner, d.datum, deutschesDatum(d.datum)]
      .join(" ").toLowerCase();
    return woerter.every((w) => text.includes(w));
  });
  const nach = {
    datum: (a, b) => (b.datum || "").localeCompare(a.datum || "") || b.id - a.id,
    abgelegt: (a, b) => b.abgelegt.localeCompare(a.abgelegt) || b.id - a.id,
    absender: (a, b) => a.absender.localeCompare(b.absender, "de") || (b.datum || "").localeCompare(a.datum || ""),
  };
  return liste.sort(nach[f.sortierung]);
}

function gruppenTitel(d, sortierung) {
  if (sortierung === "absender") return d.absender || "(kein Absender)";
  if (sortierung === "abgelegt") {
    return d.abgelegt ? `Abgelegt im ${alsDatum(d.abgelegt).toLocaleDateString("de-DE", { month: "long", year: "numeric" })}` : "Abgelegt";
  }
  return jahrVon(d) === "ohne" ? "Ohne Datum" : jahrVon(d);
}

// Ausschnitt mit [Treffer]-Klammern: Treffer hervorheben, alles als reinen Text.
function ausschnitt(text) {
  return el("span", { class: "ausschnitt" }, "Im Text: ",
    ...text.split(/(\[[^\]]*\])/).filter(Boolean).map((t) =>
      t.startsWith("[") && t.endsWith("]") ? el("mark", {}, t.slice(1, -1)) : t));
}

// Vorschaubilder erst laden, wenn die Zeile ins Bild kommt, und nacheinander.
let bildKette = Promise.resolve();
const beobachter = new IntersectionObserver((eintraege) => {
  for (const e of eintraege) {
    if (!e.isIntersecting) continue;
    beobachter.unobserve(e.target);
    const id = Number(e.target.dataset.id);
    if (archivBilder.has(id)) continue;
    archivBilder.set(id, null);
    bildKette = bildKette.then(async () => {
      const antwort = await rufe("archiv_bild", id, 1, 140);
      if (!antwort.ok) return;
      archivBilder.set(id, antwort.bild);
      const ziel = document.querySelector(`#ar-liste img[data-id="${id}"]`);
      if (ziel) ziel.src = antwort.bild;
    });
  }
}, { rootMargin: "200px" });

function archivZeile(d) {
  const bild = el("img", { class: "miniatur", alt: "", "data-id": d.id });
  if (archivBilder.get(d.id)) bild.src = archivBilder.get(d.id);
  else if (d.datei) beobachter.observe(bild);
  return el("li", { class: "zeile dokument" }, bild,
    el("button", { class: "text oeffner umbruch", type: "button", title: "Ansehen und bearbeiten", onclick: () => oeffneDokument(d.id) },
      el("b", {}, `${d.absender || "(kein Absender)"} – ${d.betreff || "(ohne Betreff)"}`),
      el("small", {}, `${d.datum ? deutschesDatum(d.datum) : "ohne Datum"} · ${d.dateiname}`),
      el("span", { class: "merkmale" },
        d.kategorie ? el("span", { class: "etikett" }, anzeige(d.kategorie)) : null,
        d.dateien > 1 ? el("span", { class: "etikett" }, `${d.dateien} Seiten`) : null,
        d.fristen ? chip({ stufe: "ernst", symbol: "frist", text: mehrzahl(d.fristen, "offene Frist / Termin", "offene Fristen / Termine") }) : null,
        d.datei ? null : chip({ stufe: "warnung", symbol: "warnung", text: "Datei fehlt" })),
      textTreffer[d.id] !== undefined ? ausschnitt(textTreffer[d.id]) : null),
    knopf("Öffnen", () => aktion("dokument_oeffnen", d.id)),
    knopf("Details", () => oeffneDokument(d.id), "haupt"));
}

function fuelleAuswahl(id, alle, werte) {
  const feld = $(id);
  const vorher = feld.value;
  feld.replaceChildren(el("option", { value: "" }, alle), ...werte.map(([wert, text]) => el("option", { value: wert }, text)));
  feld.value = werte.some(([w]) => w === vorher) ? vorher : "";
}

function zeigeFilter() {
  const dok = archivDaten.dokumente;
  const einmalig = (werte) => [...new Set(werte.filter(Boolean))];
  fuelleAuswahl("#ar-absender", "Alle Absender", einmalig(dok.map((d) => d.absender)).sort((a, b) => a.localeCompare(b, "de")).map((a) => [a, a]));
  const ohne = dok.filter((d) => jahrVon(d) === "ohne").length;
  fuelleAuswahl("#ar-jahr", "Alle Jahre", [
    ...einmalig(dok.map(jahrVon).filter((j) => j !== "ohne")).sort().reverse().map((j) => [j, j]),
    ...(ohne ? [["ohne", `Ohne Datum (${ohne})`]] : []),
  ]);
  fuelleAuswahl("#ar-kategorie", "Alle Kategorien", einmalig(dok.map((d) => d.kategorie)).sort().map((k) => [k, anzeige(k)]));
}

function zeigeArchiv() {
  const liste = gefiltert();
  const f = filter();
  const eingeschraenkt = f.suche || f.absender || f.jahr || f.kategorie;
  const gesamt = archivDaten.dokumente.length;
  $("#ar-summe").textContent = eingeschraenkt ? `${liste.length} von ${mehrzahl(gesamt, "Dokument", "Dokumenten")}` : mehrzahl(gesamt, "Dokument", "Dokumente");
  $("#ar-zuruecksetzen").hidden = !eingeschraenkt;

  beobachter.disconnect(); // vor dem Aufbauen: die neuen Zeilen melden sich selbst an
  const zeilen = [];
  let gruppe = null;
  for (const d of liste.slice(0, archivSichtbar)) {
    const titel = gruppenTitel(d, f.sortierung);
    if (titel !== gruppe) zeilen.push(el("li", { class: "gruppe" }, (gruppe = titel)));
    zeilen.push(archivZeile(d));
  }
  if (liste.length > archivSichtbar) {
    zeilen.push(el("li", { class: "mehr" }, el("button", { class: "knopf", type: "button", onclick: () => { archivSichtbar += ARCHIV_SCHRITT; zeigeArchiv(); } },
      `Weitere anzeigen (noch ${liste.length - archivSichtbar})`)));
  }
  if (!zeilen.length) zeilen.push(leer(eingeschraenkt ? "Keine Treffer." : "Noch nichts abgelegt."));
  $("#ar-liste").replaceChildren(...zeilen);
}

async function ladeArchiv() {
  const antwort = await api.archiv();
  if (!antwort.ok) {
    melde(antwort.meldung);
    return;
  }
  const neu = JSON.stringify(antwort.daten);
  if (neu === ladeArchiv.stand) return;
  ladeArchiv.stand = neu;
  archivDaten = antwort.daten;
  for (const id of archivBilder.keys()) if (!archivDaten.dokumente.some((d) => d.id === id)) archivBilder.delete(id);
  zeigeFilter();
  zeigeArchiv();
}

function sucheGeaendert() {
  clearTimeout(sucheTimer);
  archivSichtbar = ARCHIV_SCHRITT;
  textTreffer = {};
  if (archivDaten) zeigeArchiv(); // Angaben sofort, Text im Dokument gleich danach
  sucheTimer = setTimeout(async () => {
    const text = $("#ar-suche").value.trim();
    if (!text) return;
    const antwort = await rufe("archiv_suche", text);
    if (!antwort.ok || text !== $("#ar-suche").value.trim()) return;
    textTreffer = antwort.treffer;
    if (archivDaten) zeigeArchiv();
  }, 300);
}

// --- Ein Dokument -------------------------------------------------------------

const ARCHIV_FELDER = ["absender", "betreff", "datum", "empfaenger", "kategorie", "kurzzusammenfassung"];

async function ladeDokumentSeiten(d) {
  const spalte = $("#ar-vorschau");
  spalte.replaceChildren();
  if (!d.seiten) spalte.append(el("p", { class: "leise" }, "Die Datei liegt nicht mehr am gespeicherten Ort."));
  for (let nr = 1; nr <= Math.min(d.seiten, 20); nr++) {
    const bild = el("img", { alt: `Seite ${nr}`, title: "Klicken zum Vergrößern", onclick: () => bild.classList.toggle("gross") });
    if (d.bilder.includes(nr)) {
      spalte.append(el("button", { class: "knopf klein foto-bearbeiten", type: "button", "data-seite": String(nr), onclick: () => bearbeiteArchivFoto(d, nr) },
        d.seiten > 1 ? `Seite ${nr} drehen / zuschneiden` : "Foto drehen / zuschneiden"));
    }
    spalte.append(bild);
    const antwort = await rufe("archiv_bild", d.id, nr, 1200);
    if (geoeffnet !== d) return;
    if (antwort.ok) bild.src = antwort.bild;
    else bild.replaceWith(el("p", { class: "leise" }, antwort.meldung));
  }
}

const bearbeiteArchivFoto = (d, seiteNr) => bearbeiteFoto({ art: "archiv", id: d.id, seite: seiteNr }, async () => {
  archivBilder.delete(d.id);
  ladeArchiv.stand = null;
  await ladeArchiv();
  if (geoeffnet === d) ladeDokumentSeiten(d);
});

async function oeffneDokument(id) {
  const antwort = await rufe("archiv_detail", id);
  if (!antwort.ok) {
    melde(antwort.meldung);
    return;
  }
  const d = (geoeffnet = antwort.daten);
  $("#ar-titel").textContent = d.betreff || d.dateiname;
  $("#ar-ort").textContent = `${d.ordner} / ${d.jahr} / ${d.dateiname}`;
  vorschlaege("#ar-absender-liste", d.absenderListe);
  vorschlaege("#ar-kategorie-liste", d.kategorien);
  for (const name of ARCHIV_FELDER) $(`#ar-f-${name}`).value = d.felder[name];
  // Nicht als Datum lesbare alte Werte bleiben erhalten, solange das Feld leer bleibt.
  $("#ar-f-datum").dataset.unlesbar = d.felder.datum && !$("#ar-f-datum").value ? d.felder.datum : "";
  $("#ar-fristen").replaceChildren(...(d.alleFristen.length ? [
    el("b", {}, "Fristen und Termine"),
    ...d.alleFristen.map((f) => el("span", {}, `${anzeige(f.art)} – ${deutschesDatum(f.datum)}${uhrText(f.uhrzeit)}${
      f.erledigt ? " (erledigt)" : tageBis(f.datum) < 0 ? ` (${vorbeiText(f.art)})` : ""}`)),
    el("a", { href: "#fristen", onclick: () => $("#dialog-dokument").close() }, "Zu den Fristen und Terminen"),
  ] : []));
  for (const kennung of ["#ar-oeffnen", "#ar-ordner-oeffnen", "#ar-zurueck"]) $(kennung).disabled = !d.datei;
  $("#ar-fehler").textContent = "";
  $("#dialog-dokument").showModal();
  $("#ar-formular").scrollTop = 0;
  ladeDokumentSeiten(d);
}

async function speichereDokument(ereignis) {
  ereignis.preventDefault();
  const d = geoeffnet;
  const felder = Object.fromEntries(ARCHIV_FELDER.map((name) => [name, $(`#ar-f-${name}`).value]));
  felder.datum ||= $("#ar-f-datum").dataset.unlesbar;
  const speichern = $("#ar-speichern");
  speichern.disabled = true;
  let antwort = await rufe("archiv_speichern", d.id, felder, null);
  if (antwort.umbenennen) {
    const wahl = await waehle("Datei umbenennen?",
      `Passend zu den neuen Angaben umbenennen?\n\nNeuer Name: ${antwort.umbenennen.name}\nOrdner: ${antwort.umbenennen.ordner}`,
      "Umbenennen", "Nur Angaben speichern");
    antwort = wahl ? await rufe("archiv_speichern", d.id, felder, wahl === "ja") : { ok: false, meldung: "" };
  }
  speichern.disabled = false;
  if (!antwort.ok) {
    $("#ar-fehler").textContent = antwort.meldung ?? "";
    return;
  }
  $("#dialog-dokument").close();
  archivBilder.delete(d.id);
  await nachAenderung();
  melde(antwort.umbenannt ? "Gespeichert und Datei umbenannt." : "Gespeichert.");
}

async function legeZurueck() {
  const d = geoeffnet;
  const ja = await frage("Zurück in den Eingang?",
    "Die Datei(en) wandern zurück in den Eingangsordner und werden dort erneut analysiert. Das Dokument und seine Fristen werden aus Briefly entfernt.",
    "Zurücklegen");
  if (!ja) return;
  const antwort = await rufe("archiv_zurueck", d.id);
  if (!antwort.ok) {
    $("#ar-fehler").textContent = antwort.meldung;
    return;
  }
  $("#dialog-dokument").close();
  await nachAenderung();
  melde("Zurück im Eingang.");
}

async function entferneDokument() {
  const d = geoeffnet;
  const wahl = await waehle("Dokument entfernen?",
    `„${d.absender || "(kein Absender)"} – ${d.betreff}“ aus Briefly entfernen? Zugehörige Fristen werden mit entfernt.\n\nSollen auch die Datei(en) in den Papierkorb?`,
    "Auch in den Papierkorb", "Datei behalten");
  if (!wahl) return;
  const antwort = await rufe("archiv_entfernen", d.id, wahl === "ja");
  if (!antwort.ok) {
    $("#ar-fehler").textContent = antwort.meldung;
    return;
  }
  $("#dialog-dokument").close();
  await nachAenderung();
  melde(antwort.dateien ? "Entfernt; die Datei(en) liegen im Papierkorb."
    : antwort.dateienFehlen ? "Entfernt. Die Datei(en) waren nicht am erwarteten Ort – bitte selbst nachsehen." : "Aus Briefly entfernt.");
}

// --- Ordnerpflege -------------------------------------------------------------

const gewaehlteOrdner = () => [...document.querySelectorAll("#o-liste input:checked")].map((h) => h.value);

async function oeffneOrdner() {
  const antwort = await rufe("ordner_liste");
  if (!antwort.ok) {
    melde(antwort.meldung);
    return;
  }
  $("#o-liste").replaceChildren(...(antwort.ordner.length ? antwort.ordner.map((o) => {
    const haken = el("input", { type: "checkbox", value: o.name });
    haken.addEventListener("change", () => {
      // Beim reinen Umbenennen muss man den Namen nicht neu tippen.
      if (haken.checked && !$("#o-name").value.trim()) $("#o-name").value = o.name;
    });
    return el("label", {}, haken, el("span", {}, o.name), el("small", {}, o.jahre.join(", ")));
  }) : [el("p", { class: "leise" }, "Noch keine Ordner vorhanden.")]));
  $("#o-name").value = "";
  $("#o-fehler").textContent = "";
  $("#dialog-ordner").showModal();
}

async function fuehreZusammen(ereignis) {
  ereignis.preventDefault();
  const namen = gewaehlteOrdner();
  const neu = $("#o-name").value.trim();
  if (!namen.length || !neu) {
    $("#o-fehler").textContent = "Bitte mindestens einen Ordner auswählen und einen Namen angeben.";
    return;
  }
  const ja = await frage(namen.length > 1 ? "Ordner zusammenführen?" : "Ordner umbenennen?",
    `${namen.map((n) => `„${n}“`).join(", ")} → „${neu}“\n\nAlle enthaltenen Dateien werden verschoben und in Briefly nachgeführt.`,
    namen.length > 1 ? "Zusammenführen" : "Umbenennen");
  if (!ja) return;
  const antwort = await rufe("ordner_zusammenfuehren", namen, neu);
  if (!antwort.ok) {
    $("#o-fehler").textContent = antwort.meldung;
    return;
  }
  $("#dialog-ordner").close();
  await nachAenderung();
  melde(`${mehrzahl(antwort.anzahl, "Datei", "Dateien")} nach „${neu}“ verschoben.`);
}

async function pruefeAenderungen() {
  const antwort = await aktion("aenderungen_pruefen");
  if (!antwort.ok) return;
  await nachAenderung();
  const teile = [`${mehrzahl(antwort.aktualisiert, "Dokument", "Dokumente")} an neuem Ort wiedergefunden.`];
  if (antwort.mehrdeutig.length) teile.push(`Mehrfach vorhanden, bitte selbst prüfen:\n${antwort.mehrdeutig.join("\n")}`);
  if (antwort.nichtGefunden.length) teile.push(`Nicht gefunden:\n${antwort.nichtGefunden.join("\n")}`);
  await hinweis("Auf Änderungen geprüft", teile.join("\n\n"));
}

function richteArchivEin() {
  $("#ar-suche").addEventListener("input", sucheGeaendert);
  for (const id of ["#ar-absender", "#ar-jahr", "#ar-kategorie", "#ar-sortierung"]) {
    $(id).addEventListener("change", () => { archivSichtbar = ARCHIV_SCHRITT; if (archivDaten) zeigeArchiv(); });
  }
  $("#ar-zuruecksetzen").addEventListener("click", () => {
    for (const id of ["#ar-suche", "#ar-absender", "#ar-jahr", "#ar-kategorie"]) $(id).value = "";
    sucheGeaendert();
  });
  $("#ar-ordner").addEventListener("click", oeffneOrdner);
  $("#ar-pruefen").addEventListener("click", pruefeAenderungen);
  $("#form-dokument").addEventListener("submit", speichereDokument);
  $("#ar-schliessen").addEventListener("click", () => $("#dialog-dokument").close());
  $("#ar-oeffnen").addEventListener("click", () => aktion("dokument_oeffnen", geoeffnet.id));
  $("#ar-ordner-oeffnen").addEventListener("click", () => aktion("archiv_ordner_oeffnen", geoeffnet.id));
  $("#ar-zurueck").addEventListener("click", legeZurueck);
  $("#ar-entfernen").addEventListener("click", entferneDokument);
  $("#dialog-dokument").addEventListener("close", () => (geoeffnet = null));
  $("#form-ordner").addEventListener("submit", fuehreZusammen);
  $("#o-schliessen").addEventListener("click", () => $("#dialog-ordner").close());
}
