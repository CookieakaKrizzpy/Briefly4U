// Übersicht: nächste Frist, Kennzahlen, Listen und Diagramm.
"use strict";

const FRISTEN_SICHTBAR = 6;

let daten; // letzter Stand von api.uebersicht()
let abgelaufeneOffen = false;

function zeigeKopf() {
  const jetzt = new Date();
  const stunde = jetzt.getHours();
  const gruss = stunde < 11 ? "Guten Morgen" : stunde < 18 ? "Guten Tag" : "Guten Abend";
  $("#gruss").textContent = gruss;
  $("#datum").textContent = jetzt.toLocaleDateString("de-DE", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
}

// Offene Fristen nach Lage: kommende (nächste zuerst), abgelaufene (jüngste zuerst), ohne lesbares Datum
function fristenNachLage() {
  const mitDatum = daten.fristen.filter((f) => f.datum);
  return {
    kommende: mitDatum.filter((f) => tageBis(f.datum) >= 0).sort((a, b) => a.datum.localeCompare(b.datum)),
    abgelaufene: mitDatum.filter((f) => tageBis(f.datum) < 0).sort((a, b) => b.datum.localeCompare(a.datum)),
    unklar: daten.fristen.filter((f) => !f.datum),
  };
}

function zeigeNaechsteFrist() {
  const karte = $("#naechste");
  karte.replaceChildren();
  const { kommende, abgelaufene } = fristenNachLage();
  const f = kommende[0];
  if (!f) {
    karte.className = "naechste glas frei";
    karte.append(el("div", { class: "inhalt" },
      el("p", { class: "vorzeile", id: "naechste-titel" }, "Als Nächstes"),
      el("h2", {}, "Keine anstehenden Fristen oder Termine"),
      el("p", { class: "leise" }, abgelaufeneZeigen && abgelaufene.length
        ? `${abgelaufene.length === 1 ? "Eine abgelaufene Frist ist" : `${abgelaufene.length} abgelaufene Einträge sind`} noch offen.`
        : "Neue erscheinen hier, sobald ein Brief eine Frist oder einen Termin enthält."),
      abgelaufeneZeigen && abgelaufene.length ? el("a", { class: "knopf", href: "#fristen/abgelaufen" }, symbol("frist"), el("span", {}, "Jetzt aufräumen")) : null));
    return;
  }
  const t = tageBis(f.datum);
  const d = dringlichkeit(f.datum, f.art);
  karte.className = `naechste glas ${d.stufe}`;
  // Ring: voller Kreis = 30 Tage Vorlauf, er leert sich bis zum Stichtag.
  const anteil = Math.max(0.03, Math.min(1, t / 30));
  const ring = el("div", { class: "ring", style: `--anteil:${anteil}` },
    el("div", {}, el("b", {}, String(t)), el("small", {}, t === 1 ? "Tag" : "Tage")));
  karte.append(ring, el("div", { class: "inhalt" },
    el("p", { class: "vorzeile", id: "naechste-titel" }, istTermin(f.art) ? "Nächster Termin" : "Nächste Frist"),
    el("h2", {}, titelVon(f)),
    el("p", { class: "wer" }, `${f.absender} · ${f.ort || f.betreff}`),
    el("p", { class: "wann" }, chip(d), el("span", {}, langDatum(f.datum))),
    el("div", { class: "aktionen" },
      el("button", { class: "knopf haupt", type: "button", onclick: () => aktion("frist_oeffnen", f.id) }, symbol("brief"), el("span", {}, "Brief öffnen")),
      el("button", { class: "knopf", type: "button", onclick: () => setzeErledigt([f], true) }, symbol("haken"), el("span", {}, "Erledigt")),
      el("button", { class: "knopf", type: "button", title: "Als Termin für den Kalender speichern", onclick: () => aktion("fristen_kalender", [f.id]) }, symbol("frist"), el("span", {}, "Kalender")))));
}

function zeigeKennzahlen() {
  const { kommende, abgelaufene } = fristenNachLage();
  const ueberfaellig = abgelaufene.length;
  const bald = kommende.filter((f) => tageBis(f.datum) <= 30);
  const termine = bald.filter((f) => istTermin(f.art)).length;
  const monat = daten.monate.at(-1)?.anzahl ?? 0;
  const kacheln = [
    { name: "Warten auf Prüfung", wert: daten.wartendGesamt, zusatz: "im Eingangsordner", symbol: "eingang", ton: "akzent", ziel: "#neu" },
    ...(abgelaufeneZeigen ? [
      { name: "In 30 Tagen", wert: bald.length, zusatz: "Fristen und Termine", symbol: "frist", ton: "akzent", ziel: "#fristen/anstehend" },
      { name: "Überfällig", wert: ueberfaellig, zusatz: ueberfaellig ? "bitte prüfen" : "alles im Plan", symbol: ueberfaellig ? "warnung" : "haken", ton: ueberfaellig ? "kritisch" : "gut", ziel: "#fristen/abgelaufen" },
    ] : [
      { name: "Fristen in 30 Tagen", wert: bald.length - termine, zusatz: "offen", symbol: "frist", ton: "akzent", ziel: "#fristen/anstehend" },
      { name: "Termine in 30 Tagen", wert: termine, zusatz: "anstehend", symbol: "uhr", ton: "akzent", ziel: "#fristen/anstehend" },
    ]),
    { name: "Im Archiv", wert: daten.gesamt, zusatz: `+${monat} diesen Monat`, symbol: "archiv", ton: "akzent", ziel: "#archiv" },
  ];
  $("#kennzahlen").replaceChildren(...kacheln.map((k) =>
    el("button", { class: `kachel glas ${k.ton}`, type: "button", onclick: () => (location.hash = k.ziel) },
      el("span", { class: "marker" }, symbol(k.symbol)),
      el("span", { class: "name" }, k.name),
      el("b", {}, String(k.wert)),
      el("small", {}, k.zusatz))));
  $("#nav-neu").textContent = daten.wartendGesamt || "";
  $("#nav-fristen").textContent = (abgelaufeneZeigen && ueberfaellig) || "";
  $("#nav-archiv").textContent = daten.ohneDatum || "";
}

function fristZeile(f) {
  const d = dringlichkeit(f.datum, f.art);
  return el("li", { class: "zeile" },
    kalenderblatt(f.datum, d.stufe),
    oeffner(titelVon(f), [f.absender, f.ort].filter(Boolean).join(" · "), () => aktion("frist_oeffnen", f.id)),
    chip(d),
    el("button", { class: "rund", type: "button", title: "Als erledigt markieren", "aria-label": `${anzeige(f.art)} von ${f.absender} als erledigt markieren`, onclick: () => setzeErledigt([f], true) }, symbol("haken")));
}

function zeigeFristenKarte() {
  const { kommende, abgelaufene, unklar } = fristenNachLage();
  const zeilen = kommende.slice(0, FRISTEN_SICHTBAR).map(fristZeile);
  if (kommende.length > FRISTEN_SICHTBAR) zeilen.push(el("li", { class: "leer" }, `und ${kommende.length - FRISTEN_SICHTBAR} weitere`));
  zeilen.push(...unklar.map(fristZeile));
  if (!zeilen.length) zeilen.push(leer("Nichts steht an."));
  if (abgelaufeneZeigen && abgelaufene.length) {
    zeilen.push(el("li", {}, el("button", {
      class: "aufklappen", type: "button", "aria-expanded": String(abgelaufeneOffen),
      onclick: () => { abgelaufeneOffen = !abgelaufeneOffen; zeigeFristenKarte(); },
    }, symbol("warnung"), el("span", {}, mehrzahl(abgelaufene.length, "abgelaufene Frist", "abgelaufene Fristen")),
      el("em", {}, abgelaufeneOffen ? "Ausblenden" : "Anzeigen"))));
    if (abgelaufeneOffen) zeilen.push(...abgelaufene.map(fristZeile));
  }
  $("#fristen").replaceChildren(...zeilen);
}

function zeigeWartend() {
  const zeilen = daten.wartend.map((w) => {
    const stapel = w.pdf && w.seiten > 1;
    const art = w.pdf ? (w.seiten ? `PDF · ${mehrzahl(w.seiten, "Seite", "Seiten")}` : "PDF") : "Foto / Scan";
    const e = w.eintrag; // Stand der Verarbeitung, wenn dieses Fenster sie macht
    const stand = !e ? art : e.status === "pruefen" ? `${e.absender || "(kein Absender erkannt)"} · bereit zum Prüfen`
      : e.status === "sammel" ? `${art} – offenbar ${e.briefe} Briefe` : e.status === "fehler" ? "Analyse fehlgeschlagen" : "wird analysiert ...";
    const weiter = e && ["pruefen", "sammel", "fehler"].includes(e.status);
    return el("li", { class: stapel ? "zeile sammel" : "zeile" },
      el("span", { class: "marker" }, symbol(stapel ? "stapel" : "brief")),
      el("span", { class: "text" }, el("b", { title: w.datei }, w.datei), el("small", {}, stand)),
      weiter
        ? el("button", { class: "knopf haupt klein", type: "button", onclick: () => (location.hash = `#neu/${e.id}`) }, e.status === "sammel" ? "Aufteilen" : e.status === "fehler" ? "Ansehen" : "Prüfen")
        : el("button", { class: "knopf klein", type: "button", onclick: () => aktion("eingang_oeffnen", w.id) }, "Ansehen"));
  });
  const weitere = daten.wartendGesamt - daten.wartend.length;
  if (weitere > 0) zeilen.push(el("li", { class: "leer" }, `und ${weitere} weitere`));
  if (zeilen.length && daten.betrieb.art !== "aktiv") {
    zeilen.push(el("li", { class: "hinweis" }, "Dieses Fenster verarbeitet den Eingang gerade nicht – Näheres unter „Neue Dokumente“."));
  }
  $("#wartend").replaceChildren(...(zeilen.length ? zeilen : [leer("Nichts wartet.")]));
}

function zeigeZuletzt() {
  $("#zuletzt").replaceChildren(...(daten.zuletzt.length ? daten.zuletzt.map((d) => {
    const t = d.abgelegt ? tageBis(d.abgelegt) : null;
    const wann = t === null ? "" : t === 0 ? "heute" : t === -1 ? "gestern" : kurzDatum(d.abgelegt);
    return el("li", { class: "zeile" },
      el("span", { class: "marker" }, symbol("brief")),
      oeffner(d.betreff, d.absender, () => aktion("dokument_oeffnen", d.id)),
      el("span", { class: "etikett" }, anzeige(d.kategorie)),
      el("span", { class: "leise wann-kurz" }, wann));
  }) : [leer("Noch nichts abgelegt.")]));
}

function zeigeDiagramm() {
  const monate = daten.monate;
  const max = Math.max(1, ...monate.map((m) => m.anzahl));
  const stufe = max <= 10 ? 5 : max <= 40 ? 10 : Math.ceil(max / 40) * 10;
  const oben = Math.ceil(max / stufe) * stufe;
  const name = (iso, laenge) => alsDatum(`${iso}-01`).toLocaleDateString("de-DE", { month: laenge });
  const tip = $("#tooltip");

  const raster = el("div", { class: "raster", "aria-hidden": "true" });
  for (let w = 0; w <= oben; w += stufe) raster.append(el("i", { style: `bottom:${(w / oben) * 100}%` }, el("span", {}, String(w))));

  const saeulen = el("div", { class: "saeulen" }, ...monate.map((m, i) => {
    const text = `${name(m.monat, "long")}: ${mehrzahl(m.anzahl, "Dokument", "Dokumente")}`;
    const zeige = (e) => {
      const r = e.currentTarget.querySelector("i").getBoundingClientRect();
      tip.textContent = text;
      tip.hidden = false;
      tip.style.left = `${r.left + r.width / 2}px`;
      tip.style.top = `${r.top - 8}px`;
    };
    const weg = () => (tip.hidden = true);
    return el("div", { class: "spalte", tabindex: "0", role: "img", "aria-label": text, onpointerenter: zeige, onfocus: zeige, onpointerleave: weg, onblur: weg },
      el("i", { style: `height:${(m.anzahl / oben) * 100}%` }, i === monate.length - 1 ? el("b", {}, String(m.anzahl)) : null),
      el("span", {}, name(m.monat, "short")));
  }));

  tip.hidden = true;
  $("#diagramm").replaceChildren(raster, saeulen);
  $("#diagramm-summe").textContent = `${monate.reduce((s, m) => s + m.anzahl, 0)} in ${monate.length} Monaten`;
}

function zeigeUebersicht() {
  zeigeKopf();
  zeigeNaechsteFrist();
  zeigeKennzahlen();
  zeigeFristenKarte();
  zeigeWartend();
  zeigeDiagramm();
  zeigeZuletzt();
}
