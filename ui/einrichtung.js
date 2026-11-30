// Ersteinrichtung beim ersten Start: Willkommen, Ordner, KI-Modell,
// dann Einrichten mit Fortschritt des Downloads.
"use strict";

const SCHRITTE = ["willkommen", "ordner", "modell", "einrichten"];
let einrichtung = null; // { schritt, daten, modell, empfehlung, fehler }
let einrichtungErledigt = false;
let einrichtungAbfrage;

async function oeffneEinrichtung() {
  if (einrichtung || einrichtungErledigt) return;
  einrichtung = { schritt: 0, daten: null, modell: "", empfehlung: "" };
  const antwort = await rufe("einstellungen");
  if (!antwort.ok) {
    einrichtung = null;
    melde(antwort.meldung);
    return;
  }
  einrichtung.daten = antwort.daten;
  einrichtung.modell = antwort.daten.erkennung.modell;
  $("#dialog-einrichtung").showModal();
  zeigeSchritt();
}

function gehe(schritt) {
  clearTimeout(einrichtungAbfrage);
  einrichtung.schritt = schritt;
  zeigeSchritt();
}

function fuss(...knoepfe) {
  $("#s-fuss").replaceChildren(...knoepfe.filter(Boolean));
}
const weiterKnopf = (text, tun, art = "haupt", id = "s-weiter") => el("button", { class: `knopf ${art}`.trim(), type: "button", id, onclick: tun }, text);

function zeigeSchritt() {
  const name = SCHRITTE[einrichtung.schritt];
  $("#s-fehler").textContent = "";
  $("#s-stufe").textContent = `Schritt ${einrichtung.schritt + 1} von ${SCHRITTE.length}`;
  ({ willkommen: schrittWillkommen, ordner: schrittOrdner, modell: schrittModell, einrichten: schrittEinrichten })[name]();
}

function schrittWillkommen() {
  $("#s-titel").textContent = "Willkommen bei Briefly";
  $("#s-inhalt").replaceChildren(
    el("p", {}, "Briefly liest deine Briefe aus, legt sie sortiert ab und erinnert dich an Fristen – lokal auf diesem PC."),
    el("p", { class: "leise" }, "Erkannte Fristen werden nie ungeprüft übernommen: Du bestätigst jedes Dokument und kannst Datum und Art korrigieren."));
  fuss(weiterKnopf("Los geht's", () => gehe(1)));
}

function schrittOrdner() {
  $("#s-titel").textContent = "Ordner wählen";
  const { ordner } = einrichtung.daten;
  const zeile = (art, titel) => el("div", { class: "ordnerzeile" },
    el("span", { class: "bezeichnung" }, titel), el("span", { class: "pfad" }, ordner[art] || "(noch nicht gewählt)"),
    el("button", { class: "knopf klein haupt", type: "button", id: `s-${art}`, onclick: async () => {
      const antwort = await rufe("einstellung_ordner_waehlen", art);
      if (!antwort.ok) {
        $("#s-fehler").textContent = antwort.meldung;
        return;
      }
      const neu = await rufe("einstellungen");
      if (neu.ok) einrichtung.daten = neu.daten;
      zeigeSchritt();
    } }, "Wählen"));
  $("#s-inhalt").replaceChildren(
    el("p", {}, "Wo landen neue Scans und Fotos, und wohin sollen sie sortiert abgelegt werden?"),
    zeile("eingang", "Eingangsordner"), zeile("ziel", "Zielordner"));
  const weiter = weiterKnopf("Weiter", () => gehe(einrichtung.daten.erkennung.provider === "ollama" ? 2 : 3));
  weiter.disabled = !(ordner.eingang && ordner.ziel);
  fuss(weiterKnopf("Zurück", () => gehe(0), "", "s-zurueck"), weiter);
}

function schrittModell() {
  $("#s-titel").textContent = "KI-Modell wählen";
  const karten = einrichtung.daten.erkennung.modelle.map((m) => {
    const wahl = el("input", { type: "radio", name: "s-modell", value: m.tag });
    wahl.checked = m.tag === einrichtung.modell;
    wahl.addEventListener("change", () => (einrichtung.modell = m.tag));
    return el("label", { class: "modell" }, wahl, el("span", {}, el("b", {}, m.titel), el("small", {}, m.text)));
  });
  $("#s-inhalt").replaceChildren(
    el("p", {}, "Die Erkennung läuft lokal über Ollama. Je nach Rechner passt ein anderes Modell besser."),
    el("p", { class: "erklaerung", id: "s-empfehlung" }, einrichtung.empfehlung || "Analysiere dein System ..."),
    el("div", { class: "modelle" }, ...karten));
  fuss(weiterKnopf("Zurück", () => gehe(1), "", "s-zurueck"), weiterKnopf("Einrichten", () => gehe(3)));
  if (!einrichtung.empfehlung) {
    const aktuell = einrichtung;
    const ausgang = aktuell.modell;
    rufe("hardware_analysieren").then((a) => {
      if (einrichtung !== aktuell) return;
      aktuell.empfehlung = a.ok ? a.text : "Für dein System gibt es keine Empfehlung.";
      // Nur vorauswählen, solange noch nicht selbst gewählt wurde.
      if (a.ok && aktuell.modell === ausgang && aktuell.daten.erkennung.modelle.some((m) => m.tag === a.tag)) aktuell.modell = a.tag;
      if (SCHRITTE[aktuell.schritt] === "modell") zeigeSchritt();
    });
  }
}

async function schrittEinrichten() {
  $("#s-titel").textContent = "Wird eingerichtet ...";
  $("#s-inhalt").replaceChildren(el("div", { class: "w-mitte" },
    el("i", { class: "kreisel" }), el("p", { id: "s-status" }, "Start ..."), el("progress", { id: "s-balken", max: "100" }),
    el("p", { class: "leise" }, "Beim ersten Mal werden Ollama und das Modell geladen (mehrere GB). Das kann dauern.")));
  fuss();
  const antwort = await rufe("einrichtung_abschliessen", einrichtung.modell);
  if (!antwort.ok) {
    zeigeEinrichtungsfehler(antwort.meldung, false);
    return;
  }
  verfolgeEinrichtung();
}

function zeigeEinrichtungsfehler(text, hilfe) {
  $("#s-titel").textContent = "Das hat noch nicht geklappt";
  $("#s-inhalt").replaceChildren(el("p", {}, text));
  fuss(hilfe ? weiterKnopf("Hilfe öffnen", () => aktion("eingang_hilfe", null), "", "s-hilfe") : null,
    weiterKnopf("Zurück", () => gehe(einrichtung.daten.erkennung.provider === "ollama" ? 2 : 1), "", "s-zurueck"),
    weiterKnopf("Erneut versuchen", () => zeigeSchritt()));
}

async function verfolgeEinrichtung() {
  if (!einrichtung || SCHRITTE[einrichtung.schritt] !== "einrichten") return;
  const antwort = await rufe("eingang_stand");
  if (antwort.ok) {
    const b = antwort.betrieb;
    if (b.art === "aktiv") {
      $("#s-titel").textContent = "Fertig";
      $("#s-inhalt").replaceChildren(el("p", {}, "Alles bereit. Lege Briefe in den Eingangsordner oder zieh sie ins Fenster."));
      fuss(weiterKnopf("Zu Briefly", beendeEinrichtung));
      return;
    }
    if (b.art === "fehler") {
      zeigeEinrichtungsfehler(b.text, b.hilfe);
      return;
    }
    if (b.art === "fremd") {
      $("#s-status").textContent = "Eine andere Briefly-Instanz verarbeitet noch – bitte beende sie.";
    } else if (b.text) $("#s-status").textContent = b.text;
    const balken = $("#s-balken");
    if (balken) b.fortschritt == null ? balken.removeAttribute("value") : (balken.value = b.fortschritt);
    await frageModell(b.frage);
  }
  einrichtungAbfrage = setTimeout(verfolgeEinrichtung, 1000);
}

// Rückfrage der App: ein bereits vorhandenes Modell verwenden?
let modellFrageOffen = false;
async function frageModell(offen) {
  // Keine andere offene Rückfrage überschreiben, sie bekäme sonst diese Antwort.
  if (!offen || modellFrageOffen || $("#dialog-frage").open) return;
  modellFrageOffen = true;
  const antwort = waehle("Vorhandenes Modell gefunden",
    `Auf diesem PC gibt es bereits ein eingerichtetes Ollama mit dem Modell „${offen.modell}“ (z. B. von einer anderen Anwendung).`,
    "Vorhandenes nutzen", "Eigene Kopie laden");
  $("#frage-nein").hidden = true;
  const wahl = await antwort;
  // Ohne Entscheidung (Esc) bleibt die Frage offen und erscheint erneut.
  if (wahl) await rufe("modell_frage_beantworten", wahl === "ja");
  modellFrageOffen = false;
}

async function beendeEinrichtung() {
  einrichtungErledigt = true;
  einrichtung = null;
  $("#dialog-einrichtung").close();
  await nachAenderung();
}

function richteEinrichtungEin() {
  const dialog = $("#dialog-einrichtung");
  dialog.addEventListener("cancel", (e) => e.preventDefault()); // nicht mit Esc schließbar
  // Beim zweiten Esc schließt er manchmal trotzdem, dann wieder öffnen.
  dialog.addEventListener("close", () => { if (einrichtung && !einrichtungErledigt) dialog.showModal(); });
}
