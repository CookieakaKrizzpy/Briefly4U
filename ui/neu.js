// Seite "Neue Dokumente": was im Eingang wartet, Prüfen und Ablegen,
// Stapelablage und das Aufteilen von Sammel-PDFs.
"use strict";

let neuStand = null; // letzter Stand von api.eingang_stand()
const neuAuswahl = new Set();
const miniaturen = new Map(); // Kennung -> Bildadresse (null: wird geladen)
let pruefDetail = null; // geöffneter Prüfdialog
let pruefTermin = null; // Frist-/Terminfelder des Prüfdialogs
let aufteilung = null; // geöffneter Aufteil-Dialog

// Fehler gehören in den offenen Dialog: Meldungen unten wären dahinter verdeckt.
async function rufe(name, ...argumente) {
  try {
    return await api[name](...argumente);
  } catch (e) {
    console.error(e);
    return { ok: false, meldung: "Das hat nicht geklappt." };
  }
}

async function ladeNeu() {
  const antwort = await api.eingang_stand();
  if (!antwort.ok) {
    melde(antwort.meldung);
    return;
  }
  const neu = JSON.stringify(antwort);
  if (neu === ladeNeu.stand) return;
  ladeNeu.stand = neu;
  neuStand = antwort;
  zeigeNeu();
}

async function nachAenderung() {
  ladeNeu.stand = null;
  await lade();
}

// --- Liste --------------------------------------------------------------------

const BETRIEB = {
  aktiv: (b) => ({ stufe: "gut", text: b.text || "Der Eingang wird verarbeitet.", knopf: ["Pausieren", "eingang_pausieren"] }),
  fremd: () => ({ stufe: "warnung", text: "Eine andere Briefly-Instanz verarbeitet den Eingang. Beende sie über das Symbol neben der Uhr (Rechtsklick → Beenden), dann übernimmt dieses Fenster von selbst." }),
  pausiert: () => ({ stufe: "warnung", text: "Pausiert – es wird gerade nichts verarbeitet.", knopf: ["Verarbeiten", "eingang_fortsetzen"] }),
  vorbereitung: (b) => ({ stufe: "laeuft", text: `${b.text || "Verarbeitung wird vorbereitet ..."}${b.fortschritt == null ? "" : ` (${Math.round(b.fortschritt)} %)`}` }),
  fehler: (b) => ({ stufe: "kritisch", text: b.text, knopf: ["Erneut versuchen", "eingang_fortsetzen"], hilfe: b.hilfe }),
};

function zeigeBetrieb() {
  const b = BETRIEB[neuStand.betrieb.art](neuStand.betrieb);
  const kasten = $("#betrieb");
  kasten.className = `betrieb glas ${b.stufe}`;
  kasten.replaceChildren(
    el("i", { class: b.stufe === "laeuft" ? "kreisel" : `punkt ${b.stufe === "gut" ? "gut" : "aus"}` }),
    el("span", {}, b.text));
  if (b.hilfe) kasten.append(el("button", { class: "knopf klein", type: "button", onclick: () => aktion("eingang_hilfe", null) }, "Hilfe öffnen"));
  if (b.knopf) {
    kasten.append(el("button", { class: "knopf klein", type: "button", onclick: async () => { await aktion(b.knopf[1]); await nachAenderung(); } }, b.knopf[0]));
  }
}

function miniatur(e) {
  const bild = el("img", { class: "miniatur", alt: "" });
  if (miniaturen.get(e.id)) bild.src = miniaturen.get(e.id);
  else if (!miniaturen.has(e.id)) {
    miniaturen.set(e.id, null);
    rufe("eintrag_bild", e.id, 1, 140).then((a) => {
      if (!a.ok) return;
      miniaturen.set(e.id, a.bild);
      const ziel = document.querySelector(`#dokumente li[data-id="${e.id}"] img`);
      if (ziel) ziel.src = a.bild;
    });
  }
  return bild;
}

const knopf = (text, tun, art = "") => el("button", { class: `knopf klein ${art}`.trim(), type: "button", onclick: tun }, text);

function fristMerkmal(e) {
  const termin = istTermin(e.fristArt);
  const vorbei = Boolean(e.fristDatum) && tageBis(e.fristDatum) < 0;
  const wann = e.fristDatum ? ` ${termin ? "am" : "bis"} ${alsDatum(e.fristDatum).toLocaleDateString("de-DE")}` : "";
  return chip({
    stufe: vorbei && !abgelaufeneZeigen ? "vorbei" : "ernst", symbol: "frist",
    text: `${anzeige(e.fristArt) || "Frist"}${wann}${uhrText(e.fristUhrzeit)}${vorbei ? ` (${vorbeiText(e.fristArt)})` : ""}`,
  });
}

// Beide Dokumente als Bild nebeneinander
async function vergleicheEintrag(e, knoepfe) {
  const gegenstueck = await spalteZiel(e.duplikatZiel);
  return zeigeVergleich("Mögliches Duplikat", e.duplikat, [spalteEingang(e, "Neu im Eingang"), gegenstueck], knoepfe);
}

function duplikatZeile(e) {
  return el("span", { class: "warnzeile" }, symbol("warnung"), el("span", {}, `Mögliches Duplikat: ${e.duplikat}`),
    e.duplikatZiel ? el("button", { class: "knopf klein vergleichen", type: "button", onclick: () => vergleicheEintrag(e) }, "Bilder vergleichen") : null);
}

// Im Prüfdialog stehen beide ersten Seiten direkt da.
async function zeigeDuplikatBilder(d) {
  const kasten = $("#p-duplikat");
  kasten.replaceChildren();
  if (!d.duplikatZiel) return;
  const neu = { ...d.felder, id: d.id, datei: d.datei, seiten: d.seiten };
  const gegenstueck = await spalteZiel(d.duplikatZiel);
  if (pruefDetail !== d) return;
  const gross = async () => {
    const wahl = await zeigeVergleich("Mögliches Duplikat", d.duplikat, [spalteEingang(neu, "Neu im Eingang"), gegenstueck],
      [{ wert: "verwerfen", text: "Neue Datei verwerfen", art: "gefahr" }]);
    if (wahl === "verwerfen" && pruefDetail === d) await verwerfeAusDialog();
  };
  kasten.replaceChildren(vergleichsStreifen([spalteEingang(neu, "Neu im Eingang"), gegenstueck], gross),
    el("button", { class: "knopf klein vergleichen", type: "button", onclick: gross }, "Groß nebeneinander ansehen"));
}

function dokumentZeile(e) {
  const zeile = (klasse, ...kinder) => el("li", { class: `zeile dokument ${klasse}`.trim(), "data-id": e.id }, ...kinder);
  if (e.status === "wartet" || e.status === "analysiert") {
    return zeile("laeuft", el("i", { class: "kreisel" }), el("span", { class: "text" },
      el("b", {}, e.datei), el("small", {}, e.status === "wartet" ? "wartet auf die Analyse" : "wird gelesen und analysiert ...")));
  }
  if (e.status === "fehler") {
    return zeile("fehlerzeile", el("span", { class: "marker" }, symbol("warnung")),
      el("span", { class: "text umbruch" }, el("b", {}, e.datei), el("small", {}, e.fehler)),
      e.hilfe ? knopf("Hilfe öffnen", () => aktion("eingang_hilfe", e.id)) : null,
      knopf("Verwerfen", () => verwerfe(e.id, [], [e.datei])),
      knopf("Erneut versuchen", async () => { await aktion("eintrag_erneut", e.id); await nachAenderung(); }, "haupt"));
  }
  if (e.status === "sammel") {
    return zeile("sammel", el("span", { class: "marker" }, symbol("stapel")),
      el("span", { class: "text umbruch" }, el("b", {}, e.datei),
        el("small", {}, `${e.seiten} Seiten – offenbar ${e.briefe} verschiedene Briefe. Bitte die Aufteilung prüfen.`)),
      knopf("Als einen Brief analysieren", async () => { await aktion("eintrag_ein_brief", e.id); await nachAenderung(); }),
      knopf("Prüfen & aufteilen", () => oeffneAufteilen(e.id), "haupt"));
  }
  const haken = el("input", { type: "checkbox", "aria-label": `${e.datei} auswählen` });
  haken.checked = neuAuswahl.has(e.id);
  haken.addEventListener("change", () => {
    neuAuswahl[haken.checked ? "add" : "delete"](e.id);
    zeigeNeu();
  });
  return zeile(haken.checked ? "gewaehlt" : "", haken, miniatur(e),
    el("span", { class: "text umbruch" },
      el("b", {}, `${e.absender || "(kein Absender erkannt)"} – ${e.betreff || "(ohne Betreff)"}`),
      el("small", {}, e.datei),
      el("span", { class: "merkmale" },
        e.kategorie ? el("span", { class: "etikett" }, anzeige(e.kategorie)) : null,
        e.hatFrist ? fristMerkmal(e) : null,
        e.unsicher ? chip({ stufe: "warnung", symbol: "warnung", text: "unsicher erkannt" }) : null),
      e.duplikat ? duplikatZeile(e) : null,
      e.nurTeilAnalysiert ? el("span", { class: "warnzeile" }, symbol("warnung"), `Nur die ersten ${e.nurTeilAnalysiert} von ${e.seiten} Seiten wurden analysiert.`) : null),
    e.aufteilbar ? knopf("Aufteilen", () => oeffneAufteilen(e.id)) : null,
    knopf("Prüfen", () => oeffnePruefen(e.id), "haupt"));
}

function zeigeNeu() {
  zeigeBetrieb();
  const woerter = $("#neu-suche").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const alle = neuStand.eintraege;
  const liste = alle.filter((e) => {
    const text = [e.datei, e.absender, e.betreff, anzeige(e.kategorie)].join(" ").toLowerCase();
    return woerter.every((w) => text.includes(w));
  });
  const pruefbar = liste.filter((e) => e.status === "pruefen");
  for (const id of neuAuswahl) if (!pruefbar.some((e) => e.id === id)) neuAuswahl.delete(id);
  for (const id of miniaturen.keys()) if (!alle.some((e) => e.id === id)) miniaturen.delete(id);

  const anzahl = alle.filter((e) => e.status === "pruefen" || e.status === "sammel").length;
  const laufen = alle.filter((e) => e.status === "wartet" || e.status === "analysiert").length;
  $("#neu-summe").textContent = alle.length ? `${anzahl} bereit zum Prüfen${laufen ? ` · ${laufen} in Arbeit` : ""}` : "Nichts wartet.";

  const wahl = el("input", { type: "checkbox", id: "neu-alle", "aria-label": "Alle prüfbaren Dokumente auswählen" });
  wahl.checked = pruefbar.length > 0 && neuAuswahl.size === pruefbar.length;
  wahl.indeterminate = neuAuswahl.size > 0 && !wahl.checked;
  wahl.disabled = !pruefbar.length;
  wahl.addEventListener("change", () => {
    for (const e of pruefbar) neuAuswahl[wahl.checked ? "add" : "delete"](e.id);
    zeigeNeu();
  });
  $("#neu-kopf").replaceChildren(wahl,
    el("label", { for: "neu-alle" }, neuAuswahl.size ? `${neuAuswahl.size} ausgewählt` : pruefbar.length ? "Alle auswählen" : ""));
  if (neuAuswahl.size) {
    $("#neu-kopf").append(el("button", { class: "knopf haupt klein", type: "button", id: "auswahl-ablegen", onclick: legeMehrereAb }, "Ausgewählte ablegen"));
  }
  $("#neu-karte").hidden = false;

  const leertext = woerter.length ? "Keine Treffer für diese Suche."
    : neuStand.betrieb.art === "aktiv" ? "Alles erledigt. Neue Dateien im Eingangsordner erscheinen hier."
    : "Hier erscheint etwas, sobald der Eingang verarbeitet wird.";
  $("#dokumente").replaceChildren(...(liste.length ? liste.map(dokumentZeile) : [leer(leertext)]));
}

// --- Ablegen ------------------------------------------------------------------

async function macheRueckgaengig(ids) {
  if ((await aktion("ablage_zurueck", ids)).ok) {
    await nachAenderung();
    melde("Zurück im Eingang – wird erneut analysiert.");
  }
}

async function legeMehrereAb() {
  const antwort = await aktion("eintraege_ablegen", [...neuAuswahl]);
  if (!antwort.ok) return;
  neuAuswahl.clear();
  await nachAenderung();
  const { abgelegt, uebersprungen } = antwort;
  const text = `${mehrzahl(abgelegt.length, "Dokument", "Dokumente")} abgelegt.`;
  if (uebersprungen.length) {
    await hinweis(text, `Diese bitte einzeln über „Prüfen“ bestätigen:\n${uebersprungen.join("\n")}`);
  }
  if (abgelegt.length) melde(text, { text: "Rückgängig", tun: () => macheRueckgaengig(abgelegt) }, 30000);
}

async function verwerfe(id, gruppe, dateien) {
  const ja = await frage("Wirklich verwerfen?", `In den Papierkorb:\n${dateien.join("\n")}`, "In den Papierkorb");
  if (!ja) return false;
  const antwort = await aktion("eintrag_verwerfen", id, gruppe);
  await nachAenderung();
  return antwort.ok;
}

// --- Prüfdialog ---------------------------------------------------------------

const FELDER = ["absender", "empfaenger", "datum", "ablage_jahr", "betreff", "kategorie", "kurzzusammenfassung"];

function vorschlaege(id, werte) {
  $(id).replaceChildren(...werte.map((w) => el("option", { value: w })));
}

function zeigeAehnlich(ordner) {
  const kasten = $("#p-aehnlich");
  kasten.hidden = !ordner;
  if (!ordner) return;
  kasten.replaceChildren(el("span", {}, `Es gibt schon den Ordner „${ordner}“.`),
    knopf("Diesen verwenden", () => { $("#p-absender").value = ordner; zeigeAehnlich(""); }));
}

async function ladeSeiten(detail) {
  const spalte = $("#p-vorschau");
  spalte.replaceChildren();
  for (let nr = 1; nr <= Math.min(detail.seiten, 20); nr++) {
    const bild = el("img", { alt: `Seite ${nr}`, title: "Klicken zum Vergrößern", onclick: () => bild.classList.toggle("gross") });
    spalte.append(bild);
    const antwort = await rufe("eintrag_bild", detail.id, nr, 1200);
    if (pruefDetail !== detail) return; // Dialog inzwischen geschlossen
    if (antwort.ok) bild.src = antwort.bild;
    else bild.replaceWith(el("p", { class: "leise" }, antwort.meldung));
  }
}

async function oeffnePruefen(id) {
  const antwort = await rufe("eintrag_detail", id);
  if (!antwort.ok) {
    melde(antwort.meldung);
    return;
  }
  const d = (pruefDetail = antwort.daten);
  $("#p-datei").textContent = d.datei;
  vorschlaege("#p-absender-liste", d.absender);
  vorschlaege("#p-jahr-liste", d.jahre);
  vorschlaege("#p-kategorie-liste", d.kategorien);
  for (const name of FELDER) $(`#p-${name}`).value = d.felder[name] ?? "";
  pruefTermin = terminBlock("p", d.felder, d.fristArten);
  $("#p-termin").replaceChildren(pruefTermin.element);
  $("#p-ablage_jahr").dataset.selbst = "";

  const warnungen = [];
  if (d.unsicher) warnungen.push(`Unsicher erkannt (${Math.round((d.konfidenz ?? 0) * 100)} %) – bitte Absender, Frist bzw. Termin genau prüfen.`);
  if (d.duplikat) warnungen.push(`Mögliches Duplikat: ${d.duplikat}`);
  $("#p-warnungen").replaceChildren(...warnungen.map((w) => el("p", { class: "warnzeile" }, symbol("warnung"), w)));

  $("#p-gruppe").hidden = !d.gruppe.length;
  $("#p-gruppe-liste").replaceChildren(...d.gruppe.map((g) => {
    const haken = el("input", { type: "checkbox", value: g.id });
    haken.checked = g.gleich;
    return el("label", {}, haken, el("span", {}, `${g.datei} – ${g.text}${g.gleich ? " (gleicher Absender und Datum)" : ""}`));
  }));
  zeigeAehnlich(d.aehnlicherOrdner);
  $("#p-fehler").textContent = "";
  $("#p-bestaetigen").disabled = false;
  $("#p-foto").hidden = !d.bearbeitbar;
  zeigeDuplikatBilder(d);
  $("#dialog-pruefen").showModal();
  $("#p-formular").scrollTop = 0;
  ladeSeiten(d);
}

const gewaehlteGruppe = () => [...document.querySelectorAll("#p-gruppe-liste input:checked")].map((h) => h.value);

async function bestaetigePruefung(ereignis) {
  ereignis.preventDefault();
  const detail = pruefDetail;
  const felder = Object.fromEntries(FELDER.map((name) => [name, $(`#p-${name}`).value]));
  Object.assign(felder, pruefTermin.lies());
  const gruppe = gewaehlteGruppe();
  const knopfAblegen = $("#p-bestaetigen");
  knopfAblegen.disabled = true; // kein doppeltes Ablegen
  let antwort = await rufe("eintrag_ablegen", detail.id, felder, gruppe, false);
  if (antwort.nachfrage) {
    const neu = spalteEingang({ ...felder, id: detail.id, datei: detail.datei, seiten: detail.seiten }, "Neu im Eingang");
    const wahl = await zeigeVergleich("Mögliches Duplikat",
      `${antwort.nachfrage} Trotzdem als neues, eigenes Dokument ablegen?`, [neu, await spalteZiel(antwort.vergleich)],
      [{ wert: "trotzdem", text: "Trotzdem ablegen", art: "haupt" }, { wert: "verwerfen", text: "Neue Datei verwerfen", art: "gefahr" }]);
    if (wahl === "verwerfen") {
      knopfAblegen.disabled = false;
      await verwerfeAusDialog();
      return;
    }
    antwort = wahl === "trotzdem" ? await rufe("eintrag_ablegen", detail.id, felder, gruppe, true) : { ok: false, meldung: "" };
  }
  knopfAblegen.disabled = false;
  if (!antwort.ok) {
    $("#p-fehler").textContent = antwort.meldung ?? "";
    return;
  }
  $("#dialog-pruefen").close();
  await nachAenderung();
  melde(`Abgelegt: ${antwort.ablageort}`, { text: "Rückgängig", tun: () => macheRueckgaengig([antwort.dokumentId]) }, 30000);
}

async function verwerfeAusDialog() {
  const detail = pruefDetail;
  const gruppe = gewaehlteGruppe();
  const dateien = [detail.datei, ...detail.gruppe.filter((g) => gruppe.includes(g.id)).map((g) => g.datei)];
  if (await verwerfe(detail.id, gruppe, dateien)) $("#dialog-pruefen").close();
}

// --- Aufteil-Dialog -----------------------------------------------------------

// Wie pdf_aufteilen.gruppen: ein Briefanfang auf einer ausgelassenen Seite gilt für die nächste.
function briefGruppen(seiten) {
  const briefe = [];
  let offen = false;
  for (const s of seiten) {
    if (s.leer) {
      offen ||= s.neu;
      continue;
    }
    if (s.neu || offen || !briefe.length) briefe.push([]);
    offen = false;
    briefe.at(-1).push(s.nr);
  }
  return briefe;
}

function aktualisiereAufteilung() {
  const briefe = briefGruppen(aufteilung.seiten);
  const briefVon = new Map(briefe.flatMap((seiten, i) => seiten.map((nr) => [nr, i + 1])));
  const ausgelassen = aufteilung.seiten.length - briefVon.size;
  for (const s of aufteilung.seiten) {
    const karte = $(`#a-seiten [data-nr="${s.nr}"]`);
    const brief = briefVon.get(s.nr);
    const marke = karte.querySelector(".brief");
    marke.textContent = brief ? `Brief ${brief}` : "ausgelassen";
    marke.className = `brief ${brief ? (brief % 2 ? "ungerade" : "gerade") : "ohne"}`;
    karte.querySelector(".beginnt").disabled = !brief || s.nr === briefe[0][0];
  }
  $("#a-summe").textContent = `${aufteilung.seiten.length} Seiten → ${mehrzahl(briefe.length, "Brief", "Briefe")}${ausgelassen ? `, ${mehrzahl(ausgelassen, "Seite", "Seiten")} ausgelassen` : ""}`;
  const ok = $("#a-bestaetigen");
  ok.textContent = `In ${mehrzahl(briefe.length, "Brief", "Briefe")} aufteilen`;
  ok.disabled = !(briefe.length >= 2 || (briefe.length === 1 && ausgelassen > 0));
}

function seitenKarte(s) {
  const unsicher = s.sicherheit === "unsicher";
  const schalter = (klasse, text, an, tun) => {
    const haken = el("input", { type: "checkbox", class: klasse });
    haken.checked = an;
    haken.addEventListener("change", () => { tun(haken.checked); aktualisiereAufteilung(); });
    return el("label", {}, haken, el("span", {}, text));
  };
  const bild = el("img", { alt: `Seite ${s.nr}`, title: "Klicken zum Vergrößern", onclick: () => zeigeGross(s.nr) });
  return el("li", { class: unsicher ? "unsicher" : "", "data-nr": s.nr },
    el("span", { class: "brief" }), bild,
    el("b", {}, `Seite ${s.nr}`), el("small", {}, `${s.sicherheit}: ${s.grund}`),
    schalter("beginnt", "Hier beginnt ein Brief", s.neu, (an) => (s.neu = an)),
    schalter("auslassen", "Seite auslassen", s.leer, (an) => (s.leer = an)));
}

async function zeigeGross(nr) {
  const antwort = await rufe("eintrag_bild", aufteilung.id, nr, 1400);
  if (!antwort.ok) return;
  $("#a-gross img").src = antwort.bild;
  $("#a-gross").hidden = false;
}

async function oeffneAufteilen(id) {
  melde("Die Seiten werden gelesen ...");
  const antwort = await rufe("eintrag_aufteil_vorschlag", id);
  if (!antwort.ok) {
    melde(antwort.meldung);
    return;
  }
  $("#meldung").hidden = true;
  const a = (aufteilung = antwort.daten);
  const unsicher = a.seiten.filter((s) => s.sicherheit === "unsicher").length;
  $("#a-datei").textContent = unsicher ? `${a.datei} · ${mehrzahl(unsicher, "Stelle ist", "Stellen sind")} unsicher (orange umrandet)` : a.datei;
  $("#a-seiten").replaceChildren(...a.seiten.map(seitenKarte));
  $("#a-fehler").textContent = "";
  $("#a-gross").hidden = true;
  aktualisiereAufteilung();
  $("#dialog-aufteilen").showModal();
  for (const s of a.seiten) {
    const bild = await rufe("eintrag_bild", a.id, s.nr, 260);
    if (aufteilung !== a) return;
    if (bild.ok) $(`#a-seiten [data-nr="${s.nr}"] img`).src = bild.bild;
  }
}

async function bestaetigeAufteilung() {
  const ok = $("#a-bestaetigen");
  ok.disabled = true;
  const antwort = await rufe("eintrag_aufteilen", aufteilung.id, briefGruppen(aufteilung.seiten));
  if (!antwort.ok) {
    $("#a-fehler").textContent = antwort.meldung;
    ok.disabled = false;
    return;
  }
  $("#dialog-aufteilen").close();
  await nachAenderung();
  if (antwort.originalGeblieben) {
    await hinweis("Original nicht verschoben", "Die Briefe wurden erstellt, aber das Sammel-PDF ließ sich nicht wegräumen. Bitte verschiebe es selbst, sonst wird es erneut angeboten.");
  }
  melde(`In ${mehrzahl(antwort.anzahl, "Brief", "Briefe")} aufgeteilt – die Analyse folgt.`);
}

function richteNeuEin() {
  $("#neu-suche").addEventListener("input", () => neuStand && zeigeNeu());
  $("#neu-hinzufuegen").addEventListener("click", async () => { if ((await aktion("dateien_hinzufuegen")).ok) await nachAenderung(); });
  $("#form-pruefen").addEventListener("submit", bestaetigePruefung);
  $("#p-spaeter").addEventListener("click", () => $("#dialog-pruefen").close());
  $("#p-verwerfen").addEventListener("click", verwerfeAusDialog);
  $("#dialog-pruefen").addEventListener("close", () => (pruefDetail = null));
  $("#p-absender").addEventListener("change", async () => {
    const antwort = await rufe("aehnlicher_ordner", $("#p-absender").value);
    zeigeAehnlich(antwort.ok ? antwort.ordner : "");
  });
  // Das Ablagejahr folgt dem Datum, solange es nicht von Hand geändert wurde.
  $("#p-ablage_jahr").addEventListener("input", (e) => (e.target.dataset.selbst = "ja"));
  $("#p-datum").addEventListener("change", () => {
    const jahr = $("#p-ablage_jahr");
    if (!jahr.dataset.selbst) jahr.value = $("#p-datum").value.slice(0, 4) || "Unbekanntes_Jahr";
  });
  $("#p-foto-bearbeiten").addEventListener("click", () => {
    const detail = pruefDetail;
    bearbeiteFoto({ art: "eingang", id: detail.id }, async () => {
      miniaturen.delete(detail.id);
      await nachAenderung();
      if (pruefDetail === detail) ladeSeiten(detail);
    });
  });
  $("#a-abbrechen").addEventListener("click", () => $("#dialog-aufteilen").close());
  $("#a-bestaetigen").addEventListener("click", bestaetigeAufteilung);
  $("#a-gross").addEventListener("click", () => ($("#a-gross").hidden = true));
  $("#dialog-aufteilen").addEventListener("close", () => (aufteilung = null));
}
