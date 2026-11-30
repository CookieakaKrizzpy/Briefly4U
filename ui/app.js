// Start, Seitenwechsel, Nachladen und Ablegefläche.
"use strict";

const SEITEN = { uebersicht: "Übersicht", neu: "Neue Dokumente", fristen: "Fristen und Termine", archiv: "Archiv", einstellungen: "Einstellungen" };
let stand = ""; // zuletzt gezeigte Daten der Übersicht
let seite = "uebersicht";
let anfragenGesehen = 0; // weitere Startversuche, siehe zeigeAnfrage
let fristGesehen = 0; // zuletzt gemeldete neu erkannte Frist

function zeigeStatus() {
  const { ok, titel, detail } = daten.erkennung;
  $("#erkennung-punkt").className = `punkt ${ok ? "gut" : "aus"}`;
  $("#erkennung-titel").textContent = titel;
  $("#erkennung-detail").textContent = detail;
  $("#sicherung-punkt").className = `punkt ${daten.sicherung ? "gut" : "aus"}`;
  $("#sicherung-titel").textContent = daten.sicherung ? "Gesichert" : "Keine Sicherung";
  $("#sicherung").textContent = daten.sicherung ?? "noch keine vorhanden";
}

async function ladeUebersicht() {
  const antwort = await api.uebersicht();
  if (!antwort.ok) {
    melde(antwort.meldung);
    return;
  }
  if (antwort.daten.erkennung.offen) setTimeout(ladeUebersicht, 3000); // Status wird noch geprüft
  // Auch den Tag vergleichen, nach Mitternacht ändern sich die Angaben.
  const neu = new Date().toDateString() + JSON.stringify(antwort.daten);
  if (neu === stand) return;
  stand = neu;
  daten = antwort.daten;
  abgelaufeneZeigen = Boolean(daten.abgelaufeneAnzeigen);
  zeigeAnfrage();
  zeigeStatus();
  zeigeUpdate(daten.update);
  if (daten.einrichtungNoetig) oeffneEinrichtung();
  zeigeUebersicht(); // auch im Hintergrund: Zähler in der Seitenleiste
}

// Eine weitere Briefly-Instanz wurde gestartet, kann aber nicht loslegen, solange hier verarbeitet wird.
function zeigeAnfrage() {
  const anfragen = daten.betrieb.anfragen;
  if (anfragen <= anfragenGesehen) return;
  anfragenGesehen = anfragen;
  melde("Eine weitere Briefly-Instanz wartet, solange dieses Fenster den Eingang verarbeitet.", {
    text: "Pausieren",
    tun: async () => { await aktion("eingang_pausieren"); await nachAenderung(); },
  }, 20000);
}

// --- Laufende Hinweise ----------------------------------------------------------

function zeigeUpdate(update) {
  const banner = $("#update-banner");
  banner.hidden = !update?.version;
  if (banner.hidden) return;
  const text = update.laeuft ? `Lade Update ${update.version} ... ${Math.round(update.anteil * 100)} %`
    : update.fehler ? update.fehler : `Briefly ${update.version} ist verfügbar.`;
  banner.className = `betrieb glas ${update.fehler ? "kritisch" : "gut"}`;
  banner.replaceChildren(el("i", { class: update.laeuft ? "kreisel" : "punkt gut" }), el("span", {}, text));
  if (update.laeuft) return;
  banner.append(update.installierbar
    ? el("button", { class: "knopf klein haupt", type: "button", id: "update-jetzt", onclick: () => installiereUpdate(update) }, update.fehler ? "Erneut versuchen" : "Jetzt aktualisieren")
    : el("button", { class: "knopf klein", type: "button", onclick: () => aktion("update_seite_oeffnen") }, "Download-Seite öffnen"));
}

async function installiereUpdate(update) {
  const ja = await frage("Update installieren?",
    `Briefly ${update.version} wird heruntergeladen (ca. ${update.megabyte} MB). Danach beendet sich Briefly, das Update wird installiert und Briefly startet neu.\n\nDokumente, Fristen und Einstellungen bleiben erhalten. Laufende Analysen werden abgebrochen.`,
    "Jetzt aktualisieren");
  if (!ja || !(await aktion("update_installieren")).ok) return;
  verfolgeUpdate();
}

async function verfolgeUpdate() {
  const antwort = await rufe("update_stand");
  if (!antwort.ok) return;
  zeigeUpdate(antwort.update);
  if (antwort.update.laeuft) setTimeout(verfolgeUpdate, 800);
}

// Kurze Abfrage: neu erkannte Frist melden, offene Rückfrage zum Modell stellen.
async function pruefeHinweise() {
  const antwort = await rufe("eingang_stand");
  if (!antwort.ok) return;
  const { frist, frage: modellFrage } = antwort.betrieb;
  if (!einrichtung) await frageModell(modellFrage);
  if (frist && frist.nummer > fristGesehen) {
    fristGesehen = frist.nummer;
    melde(`${frist.titel} – ${frist.text}`, { text: "Prüfen", tun: () => (location.hash = `#neu/${frist.id}`) }, 20000);
  }
}

async function lade() {
  await ladeUebersicht();
  if (seite === "fristen") await ladeFristen();
  if (seite === "neu") await ladeNeu();
  if (seite === "archiv") await ladeArchiv();
}

// Adresse wie #fristen/abgelaufen bestimmt Seite und Reiter.
async function wechsle() {
  const [name, unter] = location.hash.slice(1).split("/");
  const neu = Object.hasOwn(SEITEN, name) ? name : "uebersicht";
  if (neu !== seite) $("main").scrollTop = 0;
  seite = neu;
  for (const s of Object.keys(SEITEN)) $(`#seite-${s}`).hidden = s !== seite;
  for (const link of document.querySelectorAll("nav a[data-seite]")) {
    const aktiv = link.dataset.seite === seite;
    link.classList.toggle("aktiv", aktiv);
    if (aktiv) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.title = `Briefly – ${SEITEN[seite]}`;
  $("#tooltip").hidden = true;
  if (seite === "fristen") {
    if (REITER.some((r) => r.id === unter)) waehleReiter(unter);
    if (api) await ladeFristen();
  }
  if (seite === "archiv" && api) await ladeArchiv();
  if (seite === "einstellungen" && api) await ladeEinstellungen(); // nur beim Öffnen, nicht laufend
  if (seite === "neu" && api) {
    ladeNeu.stand = null;
    await ladeNeu();
    if (unter) {
      history.replaceState(null, "", "#neu"); // beim Zurückkehren nicht erneut öffnen
      const eintrag = neuStand?.eintraege.find((e) => e.id === unter);
      if (eintrag?.status === "pruefen") await oeffnePruefen(unter);
      if (eintrag?.status === "sammel") await oeffneAufteilen(unter);
    }
  }
}

// --- Bewegung und Ablegen -----------------------------------------------------

// Die Fristkarte neigt sich leicht zur Maus.
function neigung(karte) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  karte.addEventListener("pointermove", (e) => {
    const r = karte.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width - 0.5;
    const y = (e.clientY - r.top) / r.height - 0.5;
    karte.style.transform = `perspective(1100px) rotateX(${(-y * 3).toFixed(2)}deg) rotateY(${(x * 3).toFixed(2)}deg)`;
    karte.style.setProperty("--mx", `${(x + 0.5) * 100}%`);
    karte.style.setProperty("--my", `${(y + 0.5) * 100}%`);
  });
  karte.addEventListener("pointerleave", () => (karte.style.transform = ""));
}

function ablegeFlaeche() {
  const flaeche = $("#ablegen");
  let tiefe = 0;
  const mitDateien = (e) => e.dataTransfer?.types.includes("Files");
  addEventListener("dragenter", (e) => { if (mitDateien(e)) { tiefe++; flaeche.hidden = false; } });
  addEventListener("dragleave", (e) => { if (mitDateien(e) && --tiefe <= 0) flaeche.hidden = true; });
  addEventListener("dragover", (e) => e.preventDefault()); // sonst öffnet das Fenster die Datei selbst
  addEventListener("dragstart", (e) => e.preventDefault()); // gezogene Vorschaubilder sind keine neuen Dateien
  addEventListener("drop", (e) => {
    e.preventDefault();
    tiefe = 0;
    flaeche.hidden = true;
    if (e.dataTransfer?.files.length) legeAbgelegteAb([...e.dataTransfer.files]);
  });
}

const alsBase64 = (datei) => new Promise((fertig, fehler) => {
  const leser = new FileReader();
  leser.onload = () => fertig(String(leser.result).split(",")[1] ?? "");
  leser.onerror = () => fehler(leser.error);
  leser.readAsDataURL(datei);
});

// Hineingezogene Dateien nacheinander in den Eingangsordner legen.
async function legeAbgelegteAb(dateien) {
  let abgelegt = 0;
  const probleme = [];
  for (const datei of dateien) {
    if (datei.size > 80 * 1024 * 1024) {
      probleme.push(`${datei.name}: zu groß – bitte „Dateien hinzufügen“ nutzen`);
      continue;
    }
    melde(`Übernehme ${datei.name} ...`);
    try {
      const antwort = await rufe("datei_ablegen", datei.name, await alsBase64(datei));
      if (antwort.ok) abgelegt++;
      else probleme.push(antwort.meldung);
    } catch (e) {
      console.error(e);
      probleme.push(`${datei.name}: nicht lesbar`);
    }
  }
  await nachAenderung();
  const text = `${mehrzahl(abgelegt, "Datei", "Dateien")} in den Eingangsordner gelegt.`;
  if (probleme.length) await hinweis(text, probleme.join("\n"));
  else melde(text);
}

// --- Vollbild ohne obere Leiste -------------------------------------------------

let vollbildHinweisGezeigt = false;

async function pruefeVollbild() {
  if (!api) return;
  const antwort = await rufe("fenster_stand");
  if (!antwort.ok) return;
  $("#fensterknoepfe").hidden = !antwort.vollbild;
  if (antwort.vollbild && !vollbildHinweisGezeigt) {
    vollbildHinweisGezeigt = true;
    melde("Vollbild: Fensterknöpfe erscheinen, wenn du mit der Maus oben rechts an den Rand fährst. F11 beendet das Vollbild.", null, 8000);
  }
}

function richteFensterEin() {
  let warte;
  // Jede Größenänderung kann das Vollbild begonnen oder beendet haben.
  addEventListener("resize", () => { clearTimeout(warte); warte = setTimeout(pruefeVollbild, 200); });
  addEventListener("keydown", async (e) => {
    if (e.key !== "F11") return;
    e.preventDefault();
    await aktion("fenster_steuern", "vollbild");
    setTimeout(pruefeVollbild, 300);
  });
  for (const k of document.querySelectorAll("[data-fenster]")) {
    k.addEventListener("click", async () => {
      await aktion("fenster_steuern", k.dataset.fenster);
      setTimeout(pruefeVollbild, 300);
    });
  }
}

async function verbinde() {
  // In der App stellt pywebview die Funktionen bereit, im Browser gibt es nur den Entwurf.
  if (!inDerApp) return window.ENTWURF_API;
  if (!window.pywebview?.api?.uebersicht) await new Promise((bereit) => addEventListener("pywebviewready", bereit, { once: true }));
  return window.pywebview.api;
}

(async function start() {
  zeigeKopf();
  neigung($("#naechste"));
  ablegeFlaeche();
  richteFristenEin();
  richteNeuEin();
  richteArchivEin();
  richteEinstellungenEin();
  richteBildEin();
  richteWerkzeugeEin();
  richteEinrichtungEin();
  richteFensterEin();
  $("#hinzufuegen").addEventListener("click", async () => { if ((await aktion("dateien_hinzufuegen")).ok) await lade(); });
  // Die Suche der Übersicht führt ins Archiv.
  $("#suche").addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || !e.target.value.trim()) return;
    $("#ar-suche").value = e.target.value;
    e.target.value = "";
    location.hash = "#archiv";
    sucheGeaendert();
  });
  addEventListener("hashchange", wechsle);
  await wechsle();
  api = await verbinde();
  await wechsle();
  await lade();
  await pruefeVollbild();
  setInterval(() => seite === "neu" && ladeNeu(), 1500); // Fortschritt der Analyse
  setInterval(pruefeHinweise, 4000);
  addEventListener("focus", lade);
  setInterval(lade, 20000);
})();
