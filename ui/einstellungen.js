// Einstellungen: Ordner, Erkennung, Erinnerungen, "Fristen aufs Handy",
// Sicherung, Support und Updates. Passwörter werden nur an die App gegeben und
// nie zurückgezeigt.
"use strict";

let einstellungen = null; // letzter Stand von api.einstellungen()
let ungespeichert = false; // Änderungen im oberen Formular
const LAEUFT = "läuft";

function markiereUngespeichert(ja) {
  ungespeichert = ja;
  $("#e-leiste").hidden = !ja;
  if (!ja) $("#e-fehler").textContent = "";
}

const gewaehltesModell = () => {
  const wahl = document.querySelector('input[name="modell"]:checked');
  return wahl?.value || $("#e-modell-eigen").value.trim();
};

function zeigeAnbieterFelder() {
  const cloud = $("#e-provider").value === "anthropic";
  $("#e-ollama").hidden = cloud;
  $("#e-anthropic").hidden = !cloud;
}

function zeigeKalenderHinweis() {
  const art = $("#e-kalender").value;
  $("#e-kalender-hinweis").textContent = art === "thunderbird"
    ? `In Thunderbird einmalig als Netzwerkkalender abonnieren: Kalender → Neuer Kalender → Im Netzwerk → „iCalendar (ICS)“ mit der Adresse ${einstellungen.erinnerung.feed}. Gilt nur, solange Briefly den Eingang verarbeitet.`
    : art === "outlook" ? "Fristen werden direkt als Termine ins lokale Outlook geschrieben (setzt ein eingerichtetes Outlook-Profil voraus)." : "";
}

function fuelleFormular() {
  const { erkennung: e, erinnerung: r } = einstellungen;
  $("#e-provider").value = e.provider;
  const vorgabe = e.modelle.some((m) => m.tag === e.modell);
  $("#e-modelle").replaceChildren(...[...e.modelle, { tag: "", titel: "Eigenes Modell", text: "Name eines Ollama-Modells, das Bilder lesen kann." }].map((m) => {
    const wahl = el("input", { type: "radio", name: "modell", value: m.tag });
    wahl.checked = m.tag ? m.tag === e.modell : !vorgabe;
    return el("label", { class: "modell" }, wahl, el("span", {}, el("b", {}, m.titel), el("small", {}, m.text)));
  }));
  $("#e-modell-eigen").value = vorgabe ? "" : e.modell;
  $("#e-apikey").value = "";
  $("#e-apikey").placeholder = e.apiKeyGesetzt ? "gespeichert – leer lassen, um ihn zu behalten" : "API-Key";
  $("#e-volltext").checked = e.volltext;
  $("#e-schwelle").value = e.schwelle;
  $("#e-schwelle-wert").textContent = `${e.schwelle} %`;
  $("#e-empfaenger").value = e.empfaenger;
  $("#e-vorlauf").value = r.vorlauf;
  $("#e-kalender").value = r.kalender;
  $("#e-abgelaufene").checked = r.abgelaufene;
  zeigeAnbieterFelder();
  zeigeKalenderHinweis();
  markiereUngespeichert(false);
}

function fuelleHandy() {
  const { handy } = einstellungen;
  const { icloud, mail } = handy;
  $("#h-absender").checked = handy.absender;
  $("#i-aktiv").checked = icloud.aktiv;
  $("#i-benutzer").value = icloud.benutzer;
  $("#m-aktiv").checked = mail.aktiv;
  $("#m-anbieter").replaceChildren(...mail.anbieterListe.map((a) => el("option", { value: a.id }, a.name)));
  $("#m-anbieter").value = mail.anbieter;
  $("#m-benutzer").value = mail.benutzer;
  $("#m-empfaenger").value = mail.empfaenger;
  for (const [feld, gesetzt] of [["#i-passwort", icloud.passwortGesetzt], ["#m-passwort", mail.passwortGesetzt]]) {
    $(feld).value = "";
    $(feld).placeholder = gesetzt ? "gespeichert – leer lassen, um es zu behalten" : "App-Passwort";
  }
  $("#i-status").textContent = icloud.status;
  $("#m-status").textContent = mail.status;
}

// Anzeigen, die nichts überschreiben, was gerade getippt wird.
function zeigeStand() {
  $("#e-eingang").textContent = einstellungen.ordner.eingang || "(nicht gesetzt)";
  $("#e-ziel").textContent = einstellungen.ordner.ziel || "(nicht gesetzt)";
  $("#e-textanzahl").textContent = `Gespeicherter Text: ${mehrzahl(einstellungen.erkennung.textAnzahl, "Dokument", "Dokumente")}`;
  $("#s-letzte").textContent = einstellungen.sicherung ? `Letzte Sicherung: ${einstellungen.sicherung}` : "Noch keine Sicherung vorhanden.";
  $("#u-version").textContent = `Version ${einstellungen.version}`;
}

// formulare: auch die Eingabefelder neu füllen (beim Öffnen und nach dem Speichern)
async function ladeEinstellungen(formulare = true) {
  const antwort = await api.einstellungen();
  if (!antwort.ok) {
    melde(antwort.meldung);
    return false;
  }
  einstellungen = antwort.daten;
  zeigeStand();
  if (formulare) {
    if (!ungespeichert) fuelleFormular();
    fuelleHandy();
  }
  return true;
}

async function speichereEinstellungen(ereignis) {
  ereignis.preventDefault();
  const werte = {
    provider: $("#e-provider").value, modell: gewaehltesModell(), apiKey: $("#e-apikey").value,
    volltext: $("#e-volltext").checked, schwelle: Number($("#e-schwelle").value), empfaenger: $("#e-empfaenger").value,
    vorlauf: $("#e-vorlauf").value, kalender: $("#e-kalender").value, abgelaufene: $("#e-abgelaufene").checked,
  };
  let antwort = await rufe("einstellungen_speichern", werte, false);
  if (antwort.nachfrage) {
    if (!(await frage("Bitte bestätigen", antwort.nachfrage, "Speichern"))) return;
    antwort = await rufe("einstellungen_speichern", werte, true);
  }
  if (!antwort.ok) {
    $("#e-fehler").textContent = antwort.meldung;
    return;
  }
  markiereUngespeichert(false);
  await ladeEinstellungen();
  await ladeUebersicht();
  melde("Einstellungen gespeichert.");
}

// Eine Handy-Aktion ausführen: Knopf sperren, Ergebnis unter dem Abschnitt zeigen.
async function handyAktion(knopfElement, statusId, name, ...argumente) {
  const status = $(statusId);
  knopfElement.disabled = true;
  status.textContent = "Bitte warten ...";
  const antwort = await rufe(name, ...argumente);
  knopfElement.disabled = false;
  const text = antwort.ok ? antwort.text : `Fehler: ${antwort.meldung}`;
  if (antwort.ok && !name.endsWith("testen")) await ladeEinstellungen();
  status.textContent = text;
  return antwort.ok;
}

const icloudFormular = () => ({
  aktiv: $("#i-aktiv").checked, benutzer: $("#i-benutzer").value, passwort: $("#i-passwort").value, absender: $("#h-absender").checked,
});
const mailFormular = () => ({
  aktiv: $("#m-aktiv").checked, anbieter: $("#m-anbieter").value, benutzer: $("#m-benutzer").value,
  passwort: $("#m-passwort").value, empfaenger: $("#m-empfaenger").value, absender: $("#h-absender").checked,
});

// Der Abgleich läuft im Hintergrund, das Ergebnis kommt später.
async function verfolgeAbgleich(versuche = 15) {
  if (!versuche || seite !== "einstellungen") return;
  await new Promise((weiter) => setTimeout(weiter, 2000));
  if (!(await ladeEinstellungen(false))) return;
  const { status } = einstellungen.handy.icloud;
  $("#i-status").textContent = status;
  if (status.toLowerCase().includes(LAEUFT)) verfolgeAbgleich(versuche - 1);
}

async function stelleWiederHer() {
  const wahl = await aktion("sicherung_waehlen");
  if (!wahl.ok || !wahl.name) return;
  const ja = await frage("Wiederherstellen?",
    `Die Dokumentenliste und alle Fristen werden durch den Stand aus „${wahl.name}“ ersetzt.\n\nDer jetzige Stand wird vorher automatisch im Sicherungsordner abgelegt.`,
    "Wiederherstellen");
  if (!ja) return;
  const antwort = await aktion("sicherung_wiederherstellen");
  if (!antwort.ok) return;
  await ladeEinstellungen();
  await ladeUebersicht();
  melde(antwort.bisher ? `Wiederhergestellt. Bisheriger Stand: ${antwort.bisher}` : "Wiederhergestellt.", null, 12000);
}

function richteEinstellungenEin() {
  const formular = $("#form-einstellungen");
  formular.addEventListener("input", (e) => {
    markiereUngespeichert(true);
    if (e.target.id === "e-schwelle") $("#e-schwelle-wert").textContent = `${e.target.value} %`;
    if (e.target.id === "e-modell-eigen") document.querySelector('input[name="modell"][value=""]').checked = true;
    if (e.target.id === "e-provider") zeigeAnbieterFelder();
    if (e.target.id === "e-kalender") zeigeKalenderHinweis();
  });
  formular.addEventListener("submit", speichereEinstellungen);
  $("#e-verwerfen").addEventListener("click", () => { markiereUngespeichert(false); fuelleFormular(); });

  for (const art of ["eingang", "ziel"]) {
    $(`#e-${art}-aendern`).addEventListener("click", async () => {
      if ((await aktion("einstellung_ordner_waehlen", art)).ok) await ladeEinstellungen(false);
    });
    $(`#e-${art}-oeffnen`).addEventListener("click", () => aktion("einstellung_ordner_oeffnen", art));
  }
  $("#e-hardware").addEventListener("click", async () => {
    $("#e-hardware-text").textContent = "Analysiere dein System ...";
    const antwort = await rufe("hardware_analysieren");
    $("#e-hardware-text").textContent = antwort.ok ? antwort.text : antwort.meldung;
  });
  $("#e-text-loeschen").addEventListener("click", async () => {
    const ja = await frage("Dokumenttext löschen?",
      "Der gespeicherte Text wird gelöscht, die Dokumente bleiben unverändert. Ist die Textsuche eingeschaltet, wird er im Hintergrund neu erfasst.",
      "Löschen");
    if (ja && (await aktion("volltext_loeschen")).ok) await ladeEinstellungen(false);
  });

  $("#i-passwortseite").addEventListener("click", () => aktion("konto_seite_oeffnen", "icloud", ""));
  $("#i-testen").addEventListener("click", (e) => handyAktion(e.currentTarget, "#i-status", "icloud_testen", icloudFormular()));
  $("#i-speichern").addEventListener("click", async (e) => {
    if (await handyAktion(e.currentTarget, "#i-status", "icloud_speichern", icloudFormular())) verfolgeAbgleich();
  });
  $("#i-abmelden").addEventListener("click", async (e) => {
    const knopfElement = e.currentTarget;
    const wahl = await waehle("iCloud abmelden",
      "Das gespeicherte Passwort wird gelöscht und der Abgleich ausgeschaltet.\n\nSollen auch die von Briefly angelegten Termine aus dem Kalender entfernt werden?",
      "Auch Termine entfernen", "Nur abmelden");
    if (wahl) await handyAktion(knopfElement, "#i-status", "icloud_abmelden", icloudFormular(), wahl === "ja");
  });

  $("#m-passwortseite").addEventListener("click", () => aktion("konto_seite_oeffnen", "mail", $("#m-anbieter").value));
  $("#m-testen").addEventListener("click", (e) => handyAktion(e.currentTarget, "#m-status", "mail_testen", mailFormular()));
  $("#m-speichern").addEventListener("click", (e) => handyAktion(e.currentTarget, "#m-status", "mail_speichern", mailFormular()));
  $("#m-alle").addEventListener("click", (e) => handyAktion(e.currentTarget, "#m-status", "mail_alle_senden", mailFormular()));
  $("#m-abmelden").addEventListener("click", async (e) => {
    const knopfElement = e.currentTarget;
    if (await frage("E-Mail abmelden", "Das gespeicherte App-Passwort wird gelöscht und der Versand ausgeschaltet.", "Abmelden")) {
      await handyAktion(knopfElement, "#m-status", "mail_abmelden");
    }
  });

  $("#s-sichern").addEventListener("click", async () => { if ((await aktion("sicherung_speichern")).ok) await ladeEinstellungen(false); });
  $("#s-wiederherstellen").addEventListener("click", stelleWiederHer);
  $("#s-ordner").addEventListener("click", () => aktion("sicherungsordner_oeffnen"));
  $("#u-logs").addEventListener("click", () => aktion("logs_exportieren"));
  $("#u-pruefen").addEventListener("click", async () => {
    $("#u-ergebnis").textContent = "Suche nach Updates ...";
    const antwort = await rufe("update_pruefen");
    $("#u-ergebnis").textContent = antwort.ok ? antwort.text : antwort.meldung;
    $("#u-seite").hidden = !(antwort.ok && antwort.status === "update");
    await ladeUebersicht(); // Hinweis oben samt "Jetzt aktualisieren"
  });
  $("#u-seite").addEventListener("click", () => aktion("update_seite_oeffnen"));
}
