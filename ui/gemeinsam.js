// Bausteine, die alle Seiten nutzen. Texte werden nur als Text eingesetzt
// (Absender/Betreff stammen aus fremden Briefen und dürfen nie als HTML
// ausgeführt werden).
"use strict";

const $ = (sel) => document.querySelector(sel);
const inDerApp = navigator.userAgent.includes("BrieflyFenster");
let api; // Funktionen der App bzw. des Browser-Entwurfs, siehe app.js

// Werte aus der Datenbank (ohne Umlaute) -> Anzeige
const NAMEN = { Kuendigungsfrist: "Kündigungsfrist", Rueckgabefrist: "Rückgabefrist", Sonstige: "Sonstige Frist", Behoerde: "Behörde" };
const anzeige = (wert) => NAMEN[wert] ?? wert;
const mehrzahl = (n, eins, viele) => `${n} ${n === 1 ? eins : viele}`;

function el(tag, attribute = {}, ...kinder) {
  const knoten = document.createElement(tag);
  for (const [name, wert] of Object.entries(attribute)) {
    if (name === "class") knoten.className = wert;
    else if (name.startsWith("on")) knoten.addEventListener(name.slice(2), wert);
    else knoten.setAttribute(name, wert);
  }
  knoten.append(...kinder.filter((k) => k !== null && k !== undefined));
  return knoten;
}

function symbol(name) {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  const use = document.createElementNS(NS, "use");
  use.setAttribute("href", `#i-${name}`);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}

// --- Datum --------------------------------------------------------------------

const alsDatum = (iso) => {
  const [j, m, t] = iso.split("-").map(Number);
  return new Date(j, m - 1, t);
};
const heute = () => {
  const d = new Date();
  return new Date(d.getFullYear(), d.getMonth(), d.getDate());
};
const tageBis = (iso) => Math.round((alsDatum(iso) - heute()) / 86400000);
const kurzDatum = (iso) => alsDatum(iso).toLocaleDateString("de-DE", { day: "2-digit", month: "short" });
const langDatum = (iso) => alsDatum(iso).toLocaleDateString("de-DE", { weekday: "long", day: "numeric", month: "long" });

// Einstellung "abgelaufene weiter anzeigen"; gesetzt beim Laden der Daten.
let abgelaufeneZeigen = false;

const istTermin = (art) => art === "Termin";
const uhrText = (zeit) => (zeit ? `, ${zeit} Uhr` : "");
// "Zahlungsfrist" bzw. "Termin, 08:00 Uhr"
const titelVon = (f) => `${anzeige(f.art)}${uhrText(f.uhrzeit)}`;
const vorbeiText = (art) => (istTermin(art) ? "vorbei" : "abgelaufen");

// Dringlichkeit mit Symbol und Text, nicht nur Farbe.
function dringlichkeit(iso, art) {
  if (!iso) return { stufe: "warnung", symbol: "warnung", text: "Datum unklar" };
  const t = tageBis(iso);
  const termin = istTermin(art);
  if (t < 0) {
    // Standard: nur als abgelaufen kennzeichnen.
    if (!abgelaufeneZeigen) return { stufe: "vorbei", symbol: "uhr", text: vorbeiText(art) };
    const text = termin ? (t === -1 ? "war gestern" : `war vor ${-t} Tagen`)
      : t === -1 ? "seit gestern abgelaufen" : `seit ${-t} Tagen abgelaufen`;
    return { stufe: "kritisch", symbol: "warnung", text };
  }
  if (t === 0) return { stufe: "kritisch", symbol: "warnung", text: termin ? "heute" : "heute fällig" };
  if (t <= 7) return { stufe: "ernst", symbol: "uhr", text: t === 1 ? (termin ? "morgen" : "morgen fällig") : `in ${t} Tagen` };
  if (t <= 14) return { stufe: "warnung", symbol: "uhr", text: `in ${t} Tagen` };
  return { stufe: "gut", symbol: "uhr", text: `in ${t} Tagen` };
}

const chip = (d) => el("span", { class: `chip ${d.stufe}` }, symbol(d.symbol), el("span", {}, d.text));

// Datum als Kalenderblatt; bei anderen Jahren steht das Jahr hinter dem Monat.
const MONATE = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
function kalenderblatt(iso, stufe) {
  const tag = iso ? alsDatum(iso) : null;
  const jahr = tag && tag.getFullYear() !== heute().getFullYear() ? ` ’${String(tag.getFullYear()).slice(2)}` : "";
  return el("span", { class: `kalenderblatt ${stufe}`, title: tag ? tag.toLocaleDateString("de-DE") : "Datum unklar" },
    el("b", {}, tag ? String(tag.getDate()) : "?"), el("small", {}, tag ? MONATE[tag.getMonth()] + jahr : ""));
}

// --- Frist oder Termin eingeben -----------------------------------------------

// Umschalter "Weder noch / Frist / Termin" samt passenden Feldern; lies() liefert
// die Angaben so, wie die App sie erwartet. ohneKeins: eines von beiden ist Pflicht.
function terminBlock(praefix, felder, arten, ohneKeins = false) {
  let was = !felder.hat_frist && !ohneKeins ? "" : istTermin(felder.frist_art) ? "termin" : "frist";
  const eingabe = (typ, name, wert, mehr = {}) => {
    const e = el("input", { type: typ, id: `${praefix}-${name}`, autocomplete: "off", ...mehr });
    e.value = wert ?? "";
    return e;
  };
  const datum = eingabe("date", "frist_datum", felder.frist_datum);
  const uhrzeit = eingabe("time", "termin_uhrzeit", felder.termin_uhrzeit);
  const ort = eingabe("text", "termin_ort", felder.termin_ort, { maxlength: "200" });
  const fristArten = ["", ...new Set([...arten, felder.frist_art].filter((a) => a && !istTermin(a)))];
  const art = el("select", { id: `${praefix}-frist_art` }, ...fristArten.map((a) => el("option", { value: a }, a ? anzeige(a) : "(ohne Art)")));
  art.value = istTermin(felder.frist_art) ? "" : felder.frist_art ?? "";

  const datumTitel = el("span", {});
  const artFeld = el("label", {}, "Fristart", art);
  const uhrFeld = el("label", {}, "Uhrzeit", uhrzeit);
  const ortFeld = el("label", {}, "Ort", ort);
  const paar = el("div", { class: "paar" }, el("label", {}, datumTitel, datum), artFeld, uhrFeld);
  const wahl = [["", "Weder noch"], ["frist", "Frist"], ["termin", "Termin"]].filter(([w]) => w || !ohneKeins)
    .map(([wert, text]) => el("button", { type: "button", "data-was": wert, onclick: () => { was = wert; zeige(); } }, text));
  function zeige() {
    for (const k of wahl) k.setAttribute("aria-pressed", String(k.dataset.was === was));
    paar.hidden = !was;
    artFeld.hidden = was !== "frist";
    uhrFeld.hidden = ortFeld.hidden = was !== "termin";
    datumTitel.textContent = was === "termin" ? "Termin am" : "Fristdatum";
  }
  zeige();
  return {
    element: el("div", { class: "block" }, el("span", { class: "umschalter", role: "group", "aria-label": "Frist oder Termin" }, ...wahl), paar, ortFeld),
    lies: () => ({
      hat_frist: Boolean(was),
      frist_datum: was ? datum.value : "",
      frist_art: was === "termin" ? "Termin" : was ? art.value : "",
      termin_uhrzeit: was === "termin" ? uhrzeit.value : "",
      termin_ort: was === "termin" ? ort.value : "",
    }),
  };
}

// --- Meldungen und Aktionen ---------------------------------------------------

let meldungTimer;
function melde(text, knopf, dauer) {
  if (!text) return;
  const m = $("#meldung");
  m.replaceChildren(el("span", {}, text));
  if (knopf) m.append(el("button", { class: "knopf klein", type: "button", onclick: () => { m.hidden = true; knopf.tun(); } }, knopf.text));
  m.hidden = false;
  clearTimeout(meldungTimer);
  meldungTimer = setTimeout(() => (m.hidden = true), dauer ?? (knopf ? 9000 : 4500));
}

// Ruft eine Funktion der App auf und zeigt ihre Meldung.
async function aktion(name, ...argumente) {
  try {
    const antwort = await api[name](...argumente);
    melde(antwort.meldung);
    return antwort;
  } catch (e) {
    console.error(e);
    melde("Das hat nicht geklappt.");
    return { ok: false };
  }
}

// Fristen erledigen oder wieder öffnen, mit Rückgängig.
async function setzeErledigt(fristen, erledigt) {
  const ids = fristen.map((f) => f.id);
  if (!(await aktion("fristen_erledigt", ids, erledigt)).ok) return false;
  await lade();
  const was = fristen.length === 1 ? anzeige(fristen[0].art) : `${fristen.length} Einträge`;
  melde(`${was} ${erledigt ? "erledigt" : "wieder geöffnet"}.`, {
    text: "Rückgängig",
    tun: async () => { if ((await aktion("fristen_erledigt", ids, !erledigt)).ok) await lade(); },
  });
  return true;
}

function leer(text) {
  return el("li", { class: "leer" }, symbol("haken"), el("span", {}, text));
}

// Textblock, der die zugehörige Datei öffnet
const oeffner = (titel, unterzeile, tun) =>
  el("button", { class: "text oeffner", type: "button", title: "Brief öffnen", onclick: tun }, el("b", {}, titel), el("small", {}, unterzeile));
