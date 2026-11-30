// Werkzeug-Dialog: Duplikate suchen, Dateien einlesen, Fristen-Scan. Die Suche
// läuft in der App weiter, auch wenn der Dialog geschlossen wird. Jeder Fund
// wird einzeln bestätigt.
"use strict";

const WERKZEUGE = {
  einlesen: {
    titel: "Dateien einlesen",
    text: "Sucht im Zielordner nach Briefen, die Briefly nicht kennt (z. B. von Hand abgelegt oder nach einem Neuaufbau), und erkennt sie. Es wird nichts verschoben oder umbenannt; jeden Fund bestätigst du einzeln.",
  },
  fristen: {
    titel: "Fristen-Scan",
    text: "Prüft abgelegte Dokumente ohne Frist erneut darauf, ob eine darin steht. Das dauert je Datei einige Sekunden; jeden Fund bestätigst du einzeln.",
  },
  termine: {
    titel: "Termine nachprüfen",
    text: "Prüft schon abgelegte Dokumente, die nach einer Einladung aussehen und noch keinen Termin haben, erneut. Das dauert je Dokument etwa eine halbe bis eine Minute; jeden Fund bestätigst du einzeln.",
  },
  duplikate: {
    titel: "Duplikate",
    text: "Vergleicht abgelegte Dokumente und Dateien im Zielordner nach Inhalt, Bildmerkmalen und Daten. Nichts wird automatisch gelöscht; entfernte Dateien gehen in den Papierkorb.",
  },
};
const DUPLIKAT_ART = { identisch: "Identisch", aehnlich: "Sehr ähnlich", inhalt: "Folgeseite?" };

let werkzeug = null; // geöffnete Art
let werkzeugStand = null;
let fundSignatur = "";
let abfrage;
const duplikatFilter = { identisch: true, aehnlich: true, inhalt: false };

async function oeffneWerkzeug(art) {
  werkzeug = art;
  fundSignatur = "";
  $("#w-titel").textContent = WERKZEUGE[art].titel;
  $("#w-text").textContent = WERKZEUGE[art].text;
  $("#w-fehler").textContent = "";
  $("#w-inhalt").replaceChildren();
  $("#w-aktionen").replaceChildren();
  $("#dialog-werkzeug").showModal();
  await aktualisiereWerkzeug();
}

async function aktualisiereWerkzeug() {
  clearTimeout(abfrage);
  if (!werkzeug) return;
  const antwort = await rufe("werkzeug_stand");
  if (!werkzeug) return;
  if (!antwort.ok) {
    $("#w-fehler").textContent = antwort.meldung;
    return;
  }
  werkzeugStand = antwort.daten;
  zeigeWerkzeug();
  if (werkzeugStand.laeuft) abfrage = setTimeout(aktualisiereWerkzeug, 700);
}

function zeigeWerkzeug() {
  const s = werkzeugStand;
  const eigene = s.art === werkzeug;
  const inhalt = $("#w-inhalt");
  $("#w-fehler").textContent = eigene ? s.fehler : "";
  if (s.laeuft) {
    fundSignatur = "";
    $("#w-aktionen").replaceChildren();
    const andere = eigene ? "" : `Gerade läuft „${WERKZEUGE[s.art].titel}“. `;
    inhalt.replaceChildren(el("div", { class: "w-mitte" },
      el("i", { class: "kreisel" }),
      el("p", {}, andere + (s.text || "Bitte warten ...")),
      el("progress", { max: "1", value: String(s.anteil) }),
      el("button", { class: "knopf", type: "button", onclick: async () => { await rufe("werkzeug_abbrechen"); $("#w-text").textContent = "Wird nach der aktuellen Datei abgebrochen ..."; } }, "Abbrechen")));
    return;
  }
  const signatur = JSON.stringify([s.art, s.text, s.funde.map((f) => f.id), duplikatFilter]);
  if (signatur === fundSignatur) return; // nichts überschreiben, was gerade bearbeitet wird
  fundSignatur = signatur;
  $("#w-aktionen").replaceChildren();
  if (!eigene || !s.funde.length) zeigeStart(eigene);
  else if (werkzeug === "duplikate") zeigeDuplikate();
  else zeigeFund(s.funde[0]);
}

async function starteWerkzeug(absender = "") {
  const antwort = await rufe("werkzeug_starten", werkzeug, absender);
  if (!antwort.ok) {
    $("#w-fehler").textContent = antwort.meldung;
    return;
  }
  fundSignatur = "";
  await aktualisiereWerkzeug();
}

function zeigeStart(gelaufen) {
  const s = werkzeugStand;
  const ergebnis = !gelaufen ? "" : s.text || (s.fehler ? "" : werkzeug === "duplikate" ? "Keine Duplikate offen." : "Keine weiteren Funde.");
  let auswahl = null;
  if (werkzeug === "fristen") {
    auswahl = el("select", { id: "w-absender" }, el("option", { value: "" }, "Gesamter Zielordner"), ...s.absender.map((a) => el("option", { value: a }, a)));
  }
  const kasten = el("div", { class: "w-mitte" },
    ergebnis ? el("p", {}, ergebnis) : null,
    auswahl ? el("label", { class: "feld" }, "Welche Dokumente?", auswahl) : null,
    el("button", { class: "knopf haupt", type: "button", id: "w-start", onclick: () => starteWerkzeug(auswahl?.value ?? "") }, gelaufen ? "Erneut suchen" : "Suche starten"));
  if (werkzeug === "duplikate") {
    kasten.append(el("button", { class: "knopf klein", type: "button", onclick: async () => { if ((await aktion("ausnahmen_zuruecksetzen")).ok) melde("Ausgeblendete erscheinen bei der nächsten Suche wieder."); } },
      "Als „kein Duplikat“ Ausgeblendete wieder zeigen"));
  }
  $("#w-inhalt").replaceChildren(kasten);
}

function fundVorschau(id, breite, eintrag = "", tun = null) {
  const bild = el("img", { alt: "Vorschau", title: tun ? "Nebeneinander ansehen" : "Datei öffnen", onclick: tun ?? (() => aktion("fund_oeffnen", id, eintrag)) });
  rufe("fund_bild", id, breite, eintrag).then((a) => { if (a.ok) bild.src = a.bild; else bild.alt = a.meldung; });
  return bild;
}

// Alle Dateien einer Duplikat-Gruppe groß nebeneinander
function vergleicheGruppe(g) {
  return zeigeVergleich(`${DUPLIKAT_ART[g.art]} (${g.sicherheit} %)`, g.begruendung, g.eintraege.map((e) => ({
    titel: e.erfasst ? "In Briefly erfasst" : "Nur im Zielordner",
    angaben: [e.erfasst ? e.text : e.name, `${e.ort}`, `${groesse(e.groesse)} · geändert ${datumText(e.geaendert)}`],
    seiten: e.seiten || 1,
    bild: (nr, breite) => rufe("fund_bild", g.id, breite, e.schluessel, nr),
    oeffnen: () => aktion("fund_oeffnen", g.id, e.schluessel),
  })));
}

// Ein Fund aus "Einlesen" oder "Fristen-Scan": ansehen, korrigieren, übernehmen
function zeigeFund(fund) {
  const f = fund.felder;
  const feld = (name, titel, typ = "text", liste = null) => {
    const eingabe = el("input", { type: typ, id: `w-f-${name}`, autocomplete: "off" });
    eingabe.value = f[name] ?? "";
    if (liste) eingabe.setAttribute("list", liste);
    return el("label", {}, titel, eingabe);
  };
  const einlesen = werkzeug === "einlesen";
  // Beim Fristen-Scan geht es immer um eine Frist oder einen Termin.
  const termin = terminBlock("w-f", f, werkzeugStand.fristArten, !einlesen);
  // Termine nachprüfen: was soll aus dem bisherigen Eintrag des Dokuments werden?
  let ersetzen = null;
  if (fund.bisher?.length) {
    ersetzen = el("select", { id: "w-f-ersetzen" },
      ...fund.bisher.map((b) => el("option", { value: String(b.id) },
        `Ersetzt: ${anzeige(b.art)} am ${datumText(b.datum)}${b.erledigt ? " (erledigt)" : ""}`)),
      el("option", { value: "0" }, "Zusätzlich anlegen – nichts ersetzen"));
    // Ein Eintrag am selben Tag ist fast immer derselbe, nur falsch eingeordnet.
    ersetzen.value = String(fund.bisher.find((b) => b.datum === f.frist_datum)?.id ?? 0);
  }
  const formular = el("div", { class: "formular" },
    fund.unsicher ? el("p", { class: "warnzeile" }, symbol("warnung"), "Unsicher erkannt – bitte genau prüfen.") : null,
    feld("absender", "Absender", "text", "w-absenderliste"),
    ...(einlesen ? [feld("betreff", "Betreff"), feld("datum", "Datum", "date"), feld("kategorie", "Kategorie", "text", "w-kategorien")] : []),
    termin.element,
    ersetzen ? el("label", {}, "Bisheriger Eintrag", ersetzen) : null,
    einlesen ? null : el("p", { class: "leise" }, f.kurzzusammenfassung || ""),
    el("datalist", { id: "w-absenderliste" }, ...werkzeugStand.absender.map((a) => el("option", { value: a }))),
    el("datalist", { id: "w-kategorien" }, ...werkzeugStand.kategorien.map((k) => el("option", { value: k }))));
  const uebernehmen = async () => {
    const felder = { ...f };
    for (const name of ["absender", "betreff", "datum", "kategorie"]) {
      const eingabe = $(`#w-f-${name}`);
      if (eingabe) felder[name] = eingabe.value;
    }
    Object.assign(felder, termin.lies());
    if (ersetzen) felder.ersetzen = ersetzen.value;
    const antwort = await rufe("fund_uebernehmen", fund.id, felder);
    if (!antwort.ok) {
      $("#w-fehler").textContent = antwort.meldung;
      return;
    }
    await nachAenderung();
    await aktualisiereWerkzeug();
  };
  $("#w-inhalt").replaceChildren(
    el("p", { class: "leise datei" }, `${mehrzahl(werkzeugStand.funde.length, "Fund", "Funde")} offen · ${fund.ort}`),
    el("div", { class: "pruefen" }, el("div", { class: "vorschau" }, fundVorschau(fund.id, 1000)), formular));
  $("#w-aktionen").replaceChildren(
    el("button", { class: "knopf", type: "button", id: "w-ueberspringen", onclick: async () => { await rufe("fund_ueberspringen", fund.id); await aktualisiereWerkzeug(); } }, "Überspringen"),
    el("button", { class: "knopf haupt", type: "button", id: "w-uebernehmen", onclick: uebernehmen }, einlesen ? "In Briefly aufnehmen" : "Übernehmen"));
}

function groesse(byte) {
  return byte >= 1048576 ? `${(byte / 1048576).toFixed(1).replace(".", ",")} MB` : `${Math.max(1, Math.round(byte / 1024))} KB`;
}

function duplikatKarte(g) {
  let behalten = g.behalten;
  const zeilen = g.eintraege.map((e) => {
    const wahl = el("input", { type: "radio", name: `behalten-${g.id}`, value: e.schluessel });
    wahl.checked = e.schluessel === g.behalten;
    wahl.addEventListener("change", () => (behalten = e.schluessel));
    const angaben = [groesse(e.groesse), e.aufloesung ? `${e.aufloesung[0]}×${e.aufloesung[1]}` : "", e.seiten > 1 ? `${e.seiten} Seiten` : "",
      `geändert ${alsDatum(e.geaendert).toLocaleDateString("de-DE")}`].filter(Boolean).join(" · ");
    return el("li", { class: "zeile" }, el("label", { class: "wahl" }, wahl, "Behalten"), fundVorschau(g.id, 320, e.schluessel, () => vergleicheGruppe(g)),
      el("span", { class: "text umbruch" }, el("b", {}, e.name), el("small", {}, e.ort), el("small", {}, angaben),
        el("small", {}, e.erfasst ? `In Briefly: ${e.text}${e.fristen ? ` · ${mehrzahl(e.fristen, "Frist", "Fristen")}` : ""}` : "Nicht in Briefly erfasst")));
  });
  const aufraeumen = async () => {
    const weg = g.eintraege.filter((e) => e.schluessel !== behalten);
    const ja = await frage("Duplikate aufräumen?", `In den Papierkorb:\n${weg.map((e) => e.name).join("\n")}\n\nFristen gehen auf das behaltene Dokument über.`, "In den Papierkorb");
    if (!ja) return;
    const antwort = await rufe("duplikate_aufraeumen", g.id, behalten);
    if (!antwort.ok) {
      $("#w-fehler").textContent = antwort.meldung;
      return;
    }
    if (antwort.fehler.length) await hinweis("Nicht alles entfernt", antwort.fehler.join("\n"));
    await nachAenderung();
    await aktualisiereWerkzeug();
  };
  return el("li", { class: "gruppenkarte", "data-id": g.id },
    el("div", { class: "reihe" }, el("span", { class: `brief dup-${g.art}` }, `${DUPLIKAT_ART[g.art]} ${g.sicherheit} %`), el("span", { class: "leise" }, g.begruendung)),
    el("ul", { class: "liste" }, ...zeilen),
    el("div", { class: "reihe" },
      el("button", { class: "knopf klein vergleichen", type: "button", onclick: () => vergleicheGruppe(g) }, "Bilder nebeneinander"),
      el("button", { class: "knopf klein haupt aufraeumen", type: "button", onclick: aufraeumen }, "Gewählten behalten, andere in den Papierkorb"),
      el("button", { class: "knopf klein", type: "button", onclick: async () => { await rufe("kein_duplikat", g.id); await aktualisiereWerkzeug(); } }, "Kein Duplikat")));
}

function zeigeDuplikate() {
  const funde = werkzeugStand.funde;
  const filter = Object.entries(DUPLIKAT_ART).map(([art, name]) => {
    const haken = el("input", { type: "checkbox" });
    haken.checked = duplikatFilter[art];
    haken.addEventListener("change", () => { duplikatFilter[art] = haken.checked; zeigeWerkzeug(); });
    return el("label", { class: "wahl" }, haken, `${name} (${funde.filter((g) => g.art === art).length})`);
  });
  const sichtbar = funde.filter((g) => duplikatFilter[g.art]);
  $("#w-inhalt").replaceChildren(
    el("div", { class: "reihe" }, ...filter, el("button", { class: "knopf klein", type: "button", onclick: () => starteWerkzeug() }, "Erneut suchen")),
    el("ul", { class: "gruppenliste" }, ...(sichtbar.length ? sichtbar.map(duplikatKarte) : [leer("Mit dieser Auswahl gibt es nichts zu zeigen.")])));
}

function richteWerkzeugeEin() {
  for (const k of document.querySelectorAll("[data-werkzeug]")) k.addEventListener("click", () => oeffneWerkzeug(k.dataset.werkzeug));
  $("#w-schliessen").addEventListener("click", () => $("#dialog-werkzeug").close());
  $("#dialog-werkzeug").addEventListener("close", () => {
    if (werkzeugStand?.laeuft) melde("Die Suche läuft weiter – öffne das Werkzeug erneut, um die Funde zu sehen.");
    clearTimeout(abfrage);
    werkzeug = null;
  });
}
