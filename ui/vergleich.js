// Mögliche Duplikate als Bild nebeneinander: Dateinamen allein sagen nicht,
// welcher Brief es ist.
//
// Spalte: { titel, angaben: [Zeilen], seiten, bild(nr, breite) -> Antwort, oeffnen? }
"use strict";

const VERGLEICH_SEITEN = 20;

const seitenVon = (datei, seiten) => (datei.toLowerCase().endsWith(".pdf") ? Math.max(1, seiten) : 1);
const datumText = (iso) => (iso ? alsDatum(iso).toLocaleDateString("de-DE") : "ohne Datum");

// Eine im Eingang wartende Datei
function spalteEingang(e, titel) {
  return {
    titel,
    angaben: [`${e.absender || "(kein Absender)"} – ${e.betreff || "(ohne Betreff)"}`, datumText(e.datum), e.datei],
    seiten: seitenVon(e.datei, e.seiten),
    bild: (nr, breite) => rufe("eintrag_bild", e.id, nr, breite),
  };
}

// Das Gegenstück, wie es der Eingang nennt: abgelegtes Dokument oder wartende Datei
async function spalteZiel(ziel) {
  if (ziel.art === "eingang") return spalteEingang(ziel, "Wartet ebenfalls im Eingang");
  const antwort = await rufe("archiv_detail", ziel.id);
  if (!antwort.ok) {
    return { titel: "Schon abgelegt", angaben: [antwort.meldung], seiten: 0, bild: null };
  }
  const d = antwort.daten;
  return {
    titel: "Schon abgelegt",
    angaben: [`${d.absender || "(kein Absender)"} – ${d.betreff || "(ohne Betreff)"}`,
      `${datumText(d.datum)}${d.abgelegt ? ` · abgelegt am ${datumText(d.abgelegt)}` : ""}`, `${d.ordner} / ${d.jahr} / ${d.dateiname}`],
    seiten: d.seiten,
    bild: (nr, breite) => rufe("archiv_bild", d.id, nr, breite),
  };
}

function vergleichsBild(spalte, nr, breite, tun) {
  const bild = el("img", { alt: `${spalte.titel}, Seite ${nr}`, title: tun ? "Nebeneinander ansehen" : "Klicken zum Vergrößern" });
  bild.addEventListener("click", tun ?? (() => bild.classList.toggle("gross")));
  spalte.bild(nr, breite).then((a) => { if (a.ok) bild.src = a.bild; else bild.alt = a.meldung; });
  return bild;
}

// Erste Seite jeder Spalte klein nebeneinander (z. B. direkt im Prüfdialog)
function vergleichsStreifen(spalten, tun) {
  return el("div", { class: "v-paar" }, ...spalten.map((s) =>
    el("figure", {}, el("figcaption", {}, s.titel), s.seiten ? vergleichsBild(s, 1, 420, tun) : el("p", { class: "leise" }, s.angaben[0]))));
}

// Großer Vergleich; liefert den Wert des gedrückten Knopfs oder "" (geschlossen).
// knoepfe: [{ wert, text, art }]
function zeigeVergleich(titel, text, spalten, knoepfe = []) {
  const dialog = $("#dialog-vergleich");
  $("#v-titel").textContent = titel;
  $("#v-text").textContent = text;
  $("#v-spalten").replaceChildren(...spalten.map((s) => el("section", { class: "v-spalte" },
    el("h3", {}, s.titel),
    el("p", { class: "leise datei" }, ...s.angaben.map((zeile) => el("span", {}, zeile))),
    s.oeffnen ? el("button", { class: "knopf klein", type: "button", onclick: s.oeffnen }, "Datei öffnen") : null,
    el("div", { class: "vorschau" }, ...(s.seiten
      ? Array.from({ length: Math.min(s.seiten, VERGLEICH_SEITEN) }, (_, i) => vergleichsBild(s, i + 1, 1000))
      : [el("p", { class: "leise" }, "Keine Vorschau – die Datei liegt nicht mehr am gespeicherten Ort.")])))));
  let wahl = "";
  const schliesse = (wert) => { wahl = wert; dialog.close(); };
  $("#v-fuss").replaceChildren(
    ...knoepfe.map((k) => el("button", { class: `knopf ${k.art ?? ""}`.trim(), type: "button", "data-wert": k.wert, onclick: () => schliesse(k.wert) }, k.text)),
    el("button", { class: "knopf", type: "button", "data-wert": "", onclick: () => schliesse("") }, knoepfe.length ? "Abbrechen" : "Schließen"));
  dialog.showModal();
  return new Promise((fertig) => dialog.addEventListener("close", () => fertig(wahl), { once: true }));
}
