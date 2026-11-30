// Fristen-Seite: anstehende, abgelaufene und erledigte Fristen; suchen,
// mehrere auf einmal erledigen, bearbeiten, als Termine speichern.
"use strict";

const REITER = [
  { id: "anstehend", name: "Anstehend", leer: "Keine anstehenden Fristen." },
  { id: "abgelaufen", name: "Abgelaufen", leer: "Nichts abgelaufen – alles im Plan." },
  { id: "erledigt", name: "Erledigt", leer: "Noch keine Frist erledigt." },
];

let fristenDaten = null; // letzter Stand von api.fristen()
let reiter = null; // null: beim ersten Anzeigen wählen
const auswahl = new Set();

const lageVon = (f) => (f.erledigt ? "erledigt" : f.datum && tageBis(f.datum) < 0 ? "abgelaufen" : "anstehend");

function gruppenName(f) {
  if (!f.datum) return "Datum unklar";
  if (reiter !== "anstehend") return f.datum.slice(0, 4);
  const t = tageBis(f.datum);
  return t <= 7 ? "In den nächsten 7 Tagen" : t <= 30 ? "In den nächsten 30 Tagen" : "Später";
}

// Was gerade zu sehen ist: Reiter und Suchtext; anstehende aufsteigend, sonst jüngste zuerst.
function sichtbareFristen() {
  const woerter = $("#fristen-suche").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const richtung = reiter === "anstehend" ? 1 : -1;
  return fristenDaten.fristen
    .filter((f) => lageVon(f) === reiter)
    .filter((f) => {
      const text = [f.absender, anzeige(f.art), f.betreff, f.ort, f.dateiname].join(" ").toLowerCase();
      return woerter.every((w) => text.includes(w));
    })
    .sort((a, b) => (!a.datum || !b.datum ? (a.datum ? -1 : b.datum ? 1 : 0) : richtung * a.datum.localeCompare(b.datum)));
}

const ausgewaehlte = (liste) => liste.filter((f) => auswahl.has(f.id));

function waehleReiter(id) {
  if (id !== reiter) auswahl.clear();
  reiter = id;
  if (fristenDaten) zeigeFristenSeite();
}

async function erledigeMehrere(fristen, erledigt) {
  if (erledigt && fristen.length > 1) {
    const ja = await frage(`${fristen.length} Fristen als erledigt markieren?`,
      "Sie stehen danach unter „Erledigt“ und lassen sich dort wieder öffnen. Zugehörige Kalendereinträge werden entfernt.",
      "Als erledigt markieren");
    if (!ja) return;
  }
  if (await setzeErledigt(fristen, erledigt)) {
    auswahl.clear();
    zeigeFristenSeite();
  }
}

function rundKnopf(name, titel, f, tun) {
  return el("button", { class: `rund ${name}`, type: "button", title: titel, "aria-label": `${titel}: ${anzeige(f.art)} von ${f.absender}`, onclick: tun }, symbol(name));
}

function seitenZeile(f) {
  const d = f.erledigt ? { stufe: "gut", symbol: "haken", text: "erledigt" } : dringlichkeit(f.datum, f.art);
  const haken = el("input", { type: "checkbox", "aria-label": `${anzeige(f.art)} von ${f.absender} auswählen` });
  haken.checked = auswahl.has(f.id);
  haken.addEventListener("change", () => {
    auswahl[haken.checked ? "add" : "delete"](f.id);
    haken.closest("li").classList.toggle("gewaehlt", haken.checked);
    zeigeListenkopf(sichtbareFristen());
  });
  return el("li", { class: `zeile frist${haken.checked ? " gewaehlt" : ""}` },
    haken,
    kalenderblatt(f.datum, d.stufe),
    oeffner(titelVon(f), [f.absender, f.betreff, f.ort].filter(Boolean).join(" · "), () => aktion("frist_oeffnen", f.id)),
    f.datei ? null : el("span", { class: "etikett", title: "Die Datei liegt nicht mehr am gespeicherten Ort." }, "Datei fehlt"),
    chip(d),
    el("span", { class: "werkzeuge" },
      rundKnopf("frist", "Als Termin speichern", f, () => aktion("fristen_kalender", [f.id])),
      rundKnopf("stift", "Bearbeiten", f, () => bearbeite(f)),
      f.erledigt
        ? rundKnopf("zurueck", "Wieder öffnen", f, () => erledigeMehrere([f], false))
        : rundKnopf("haken", "Als erledigt markieren", f, () => erledigeMehrere([f], true))));
}

function zeigeListenkopf(liste) {
  const kopf = $("#listenkopf");
  const gewaehlt = ausgewaehlte(liste);
  const alle = el("input", { type: "checkbox", id: "alle-waehlen", "aria-label": "Alle sichtbaren Fristen auswählen" });
  alle.checked = liste.length > 0 && gewaehlt.length === liste.length;
  alle.indeterminate = gewaehlt.length > 0 && !alle.checked;
  alle.disabled = !liste.length;
  alle.addEventListener("change", () => {
    for (const f of liste) auswahl[alle.checked ? "add" : "delete"](f.id);
    zeigeFristenSeite();
  });
  const text = gewaehlt.length ? `${gewaehlt.length} ausgewählt` : liste.length ? "Alle auswählen" : "";
  const erledigt = reiter === "erledigt";
  kopf.replaceChildren(alle, el("label", { for: "alle-waehlen" }, text));
  if (gewaehlt.length) {
    kopf.append(
      el("button", { class: "knopf haupt klein", type: "button", id: "auswahl-erledigen", onclick: () => erledigeMehrere(gewaehlt, !erledigt) },
        erledigt ? "Wieder öffnen" : "Als erledigt markieren"),
      el("button", { class: "knopf klein", type: "button", onclick: () => aktion("fristen_kalender", gewaehlt.map((f) => f.id)) }, "Als Termine speichern"),
      el("button", { class: "knopf klein", type: "button", onclick: () => { auswahl.clear(); zeigeFristenSeite(); } }, "Auswahl aufheben"));
  }
}

function zeigeFristenSeite() {
  const anzahl = Object.fromEntries(REITER.map((r) => [r.id, fristenDaten.fristen.filter((f) => lageVon(f) === r.id).length]));
  reiter ??= abgelaufeneZeigen && !anzahl.anstehend && anzahl.abgelaufen ? "abgelaufen" : "anstehend";

  $("#fristen-summe").textContent = `${anzahl.anstehend} anstehend · ${anzahl.abgelaufen} abgelaufen · ${anzahl.erledigt} erledigt`;
  $("#reiter").replaceChildren(...REITER.map((r) =>
    el("button", { class: `reiter-knopf ${r.id === "abgelaufen" && !abgelaufeneZeigen ? "" : r.id}`.trim(), type: "button", role: "tab", "aria-selected": String(r.id === reiter), onclick: () => (location.hash = `#fristen/${r.id}`) },
      el("span", {}, r.name), el("b", {}, String(anzahl[r.id])))));

  const liste = sichtbareFristen();
  const vorhanden = new Set(liste.map((f) => f.id));
  for (const id of auswahl) if (!vorhanden.has(id)) auswahl.delete(id); // nur Sichtbares bleibt ausgewählt
  zeigeListenkopf(liste);

  const zeilen = [];
  let gruppe = null;
  for (const f of liste) {
    const name = gruppenName(f);
    if (name !== gruppe) zeilen.push(el("li", { class: "gruppe" }, (gruppe = name)));
    zeilen.push(seitenZeile(f));
  }
  if (!zeilen.length) {
    zeilen.push(leer($("#fristen-suche").value.trim() ? "Keine Treffer für diese Suche." : REITER.find((r) => r.id === reiter).leer));
  }
  $("#fristen-gruppen").replaceChildren(...zeilen);
}

// --- Dialoge ------------------------------------------------------------------

// Rückfrage mit bis zu zwei Wegen; liefert "ja", "alternativ" oder "" (abgebrochen).
function waehle(titel, text, ja, alternativ) {
  const dialog = $("#dialog-frage");
  $("#frage-titel").textContent = titel;
  $("#frage-text").textContent = text;
  $("#frage-ja").textContent = ja;
  $("#frage-nein").hidden = false;
  $("#frage-alternativ").hidden = !alternativ;
  $("#frage-alternativ").textContent = alternativ ?? "";
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise((fertig) => dialog.addEventListener("close",
    () => fertig(["ja", "alternativ"].includes(dialog.returnValue) ? dialog.returnValue : ""), { once: true }));
}

// Rückfrage; liefert true, wenn bestätigt.
const frage = async (titel, text, ja) => (await waehle(titel, text, ja)) === "ja";

// Nur zur Kenntnis nehmen (ein Knopf).
function hinweis(titel, text) {
  const antwort = frage(titel, text, "Verstanden");
  $("#frage-nein").hidden = true;
  return antwort;
}

function bearbeite(f) {
  const dialog = $("#dialog-frist");
  dialog.dataset.id = f.id;
  $("#bearbeiten-datei").textContent = f.dateiname;
  $("#feld-absender").value = f.absenderGespeichert ?? "";
  $("#feld-datum").value = f.datum ?? "";
  const arten = ["", ...fristenDaten.arten];
  if (f.artGespeichert && !arten.includes(f.artGespeichert)) arten.push(f.artGespeichert);
  $("#feld-art").replaceChildren(...arten.map((a) => el("option", { value: a }, a ? anzeige(a) : "(ohne Art)")));
  $("#feld-art").value = f.artGespeichert ?? "";
  $("#feld-uhrzeit").value = f.uhrzeit ?? "";
  $("#feld-ort").value = f.ort ?? "";
  zeigeTerminFelder();
  $("#bearbeiten-fehler").textContent = "";
  dialog.showModal();
}

function zeigeTerminFelder() {
  const termin = istTermin($("#feld-art").value);
  $("#feld-termin").hidden = !termin;
  $("#bearbeiten-titel").textContent = termin ? "Termin bearbeiten" : "Frist bearbeiten";
}

async function speichereBearbeitung(ereignis) {
  ereignis.preventDefault();
  const dialog = $("#dialog-frist");
  const felder = {
    absender: $("#feld-absender").value, datum: $("#feld-datum").value, art: $("#feld-art").value,
    uhrzeit: $("#feld-uhrzeit").value, ort: $("#feld-ort").value,
  };
  let antwort;
  try {
    antwort = await api.frist_speichern(Number(dialog.dataset.id), felder);
  } catch (e) {
    console.error(e);
    antwort = { ok: false, meldung: "Das hat nicht geklappt." };
  }
  if (!antwort.ok) {
    $("#bearbeiten-fehler").textContent = antwort.meldung; // Meldungen unten wären hinter dem Dialog verdeckt
    return;
  }
  dialog.close();
  await lade();
  melde("Gespeichert.");
}

async function ladeFristen() {
  const antwort = await api.fristen();
  if (!antwort.ok) {
    melde(antwort.meldung);
    return;
  }
  const neu = new Date().toDateString() + JSON.stringify(antwort.daten);
  if (neu === ladeFristen.stand) return;
  ladeFristen.stand = neu;
  fristenDaten = antwort.daten;
  abgelaufeneZeigen = Boolean(fristenDaten.abgelaufeneAnzeigen);
  zeigeFristenSeite();
}

function richteFristenEin() {
  $("#fristen-suche").addEventListener("input", () => fristenDaten && zeigeFristenSeite());
  $("#alle-exportieren").addEventListener("click", () => aktion("fristen_kalender", null));
  $("#form-frist").addEventListener("submit", speichereBearbeitung);
  $("#feld-art").addEventListener("change", zeigeTerminFelder);
  $("#bearbeiten-abbrechen").addEventListener("click", () => $("#dialog-frist").close());
}
