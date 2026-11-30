// Foto drehen und zuschneiden. Alle Koordinaten sind Anteile (0..1) des
// gedrehten Bilds; gerechnet wird in der App am Original.
"use strict";

const GRIFF = 11; // Griffradius in Bildschirmpunkten
let foto = null; // { ziel, bild, drehung, modus, punkte, fertig, ziehen, versatz }

const klemme = (v) => Math.min(1, Math.max(0, v));
const HINWEIS = {
  rechteck: "Ausschnitt aufziehen; innerhalb ziehen verschiebt ihn. Ohne Markierung wird nur die Drehung gespeichert.",
  vier: "Vier Eckpunkte setzen und an die Papierecken ziehen – das Blatt wird beim Speichern gerade gezogen.",
};

function zeichneFoto() {
  const flaeche = $("#b-flaeche");
  const g = flaeche.getContext("2d");
  const quer = foto.drehung % 180 !== 0;
  const [bw, bh] = quer ? [foto.bild.height, foto.bild.width] : [foto.bild.width, foto.bild.height];
  const rahmen = $("#b-rahmen");
  const skala = Math.min(rahmen.clientWidth / bw, rahmen.clientHeight / bh, 1);
  flaeche.width = Math.max(1, Math.round(bw * skala));
  flaeche.height = Math.max(1, Math.round(bh * skala));
  g.save();
  g.translate(flaeche.width / 2, flaeche.height / 2);
  g.rotate((foto.drehung * Math.PI) / 180);
  g.drawImage(foto.bild, (-foto.bild.width * skala) / 2, (-foto.bild.height * skala) / 2, foto.bild.width * skala, foto.bild.height * skala);
  g.restore();

  const px = foto.punkte.map(([x, y]) => [x * flaeche.width, y * flaeche.height]);
  g.strokeStyle = "#a78bfa";
  g.lineWidth = 2;
  if (foto.modus === "rechteck" && px.length === 2) {
    const [x, y] = [Math.min(px[0][0], px[1][0]), Math.min(px[0][1], px[1][1])];
    const [w, h] = [Math.abs(px[1][0] - px[0][0]), Math.abs(px[1][1] - px[0][1])];
    g.fillStyle = "rgb(8 6 16 / .55)"; // Abgeschnittenes abdunkeln
    g.beginPath();
    g.rect(0, 0, flaeche.width, flaeche.height);
    g.rect(x, y, w, h);
    g.fill("evenodd");
    g.strokeRect(x, y, w, h);
  }
  if (foto.modus === "vier" && px.length) {
    const mitte = [px.reduce((s, p) => s + p[0], 0) / px.length, px.reduce((s, p) => s + p[1], 0) / px.length];
    const rundum = [...px].sort((a, b) => Math.atan2(a[1] - mitte[1], a[0] - mitte[0]) - Math.atan2(b[1] - mitte[1], b[0] - mitte[0]));
    g.beginPath();
    rundum.forEach(([x, y], i) => g[i ? "lineTo" : "moveTo"](x, y));
    if (rundum.length > 2) g.closePath();
    g.stroke();
    for (const [x, y] of px) {
      g.beginPath();
      g.arc(x, y, GRIFF, 0, 2 * Math.PI);
      g.fillStyle = "rgb(139 92 246 / .55)";
      g.fill();
      g.stroke();
    }
  }
  $("#b-hinweis").textContent = HINWEIS[foto.modus];
  for (const k of document.querySelectorAll("#b-modus button")) k.setAttribute("aria-pressed", String(k.dataset.modus === foto.modus));
}

function stelleEin(aenderung) {
  Object.assign(foto, { punkte: [], ziehen: null }, aenderung);
  $("#b-fehler").textContent = "";
  zeichneFoto();
}

function punktAus(ereignis) {
  const r = $("#b-flaeche").getBoundingClientRect();
  return [klemme((ereignis.clientX - r.left) / r.width), klemme((ereignis.clientY - r.top) / r.height)];
}

function zeigerRunter(ereignis) {
  const p = punktAus(ereignis);
  const f = $("#b-flaeche");
  f.setPointerCapture?.(ereignis.pointerId);
  if (foto.modus === "rechteck") {
    const [a, b] = foto.punkte;
    const innen = a && b && p[0] > Math.min(a[0], b[0]) && p[0] < Math.max(a[0], b[0]) && p[1] > Math.min(a[1], b[1]) && p[1] < Math.max(a[1], b[1]);
    if (innen) Object.assign(foto, { ziehen: "alles", versatz: p });
    else Object.assign(foto, { punkte: [p, p], ziehen: 1 });
  } else {
    const naechster = foto.punkte.findIndex(([x, y]) => Math.hypot((x - p[0]) * f.clientWidth, (y - p[1]) * f.clientHeight) <= GRIFF * 2);
    if (naechster >= 0) foto.ziehen = naechster;
    else if (foto.punkte.length < 4) foto.ziehen = foto.punkte.push(p) - 1;
  }
  zeichneFoto();
}

function zeigerZiehen(ereignis) {
  if (!foto || foto.ziehen === null) return;
  const p = punktAus(ereignis);
  if (foto.ziehen === "alles") {
    // Verschieben, ohne das Bild zu verlassen
    const grenze = (i) => {
      const werte = foto.punkte.map((q) => q[i]);
      return Math.min(1 - Math.max(...werte), Math.max(-Math.min(...werte), p[i] - foto.versatz[i]));
    };
    const [dx, dy] = [grenze(0), grenze(1)];
    foto.punkte = foto.punkte.map(([x, y]) => [klemme(x + dx), klemme(y + dy)]);
    foto.versatz = p;
  } else foto.punkte[foto.ziehen] = p;
  zeichneFoto();
}

// Auswahl, wie sie die App erwartet (null: nur drehen)
function auswahlFuerApp() {
  if (foto.modus === "rechteck") {
    const [a, b] = foto.punkte;
    return a && (a[0] !== b[0] || a[1] !== b[1]) ? { art: "rechteck", punkte: foto.punkte } : null;
  }
  return foto.punkte.length ? { art: "vier", punkte: foto.punkte } : null;
}

// ziel: { art: "eingang", id } oder { art: "archiv", id, seite }; fertig wird nach dem Speichern gerufen
async function bearbeiteFoto(ziel, fertig) {
  const antwort = await rufe("bild_laden", ziel);
  if (!antwort.ok) {
    melde(antwort.meldung);
    return;
  }
  const bild = new Image();
  bild.src = antwort.bild;
  await bild.decode();
  foto = { ziel, bild, drehung: 0, modus: "rechteck", punkte: [], ziehen: null, fertig };
  $("#b-fehler").textContent = "";
  $("#b-speichern").disabled = false;
  $("#dialog-bild").showModal();
  zeichneFoto();
}

async function speichereFoto() {
  const auswahl = auswahlFuerApp();
  if (auswahl?.art === "vier" && auswahl.punkte.length !== 4) {
    $("#b-fehler").textContent = `Bitte alle vier Eckpunkte setzen (bisher ${auswahl.punkte.length}).`;
    return;
  }
  const knopfElement = $("#b-speichern");
  knopfElement.disabled = true;
  const antwort = await rufe("bild_speichern", foto.ziel, foto.drehung, auswahl);
  knopfElement.disabled = false;
  if (!antwort.ok) {
    $("#b-fehler").textContent = antwort.meldung;
    return;
  }
  const { fertig } = foto;
  $("#dialog-bild").close();
  melde(antwort.meldung);
  await fertig?.();
}

function richteBildEin() {
  const flaeche = $("#b-flaeche");
  flaeche.addEventListener("pointerdown", zeigerRunter);
  flaeche.addEventListener("pointermove", zeigerZiehen);
  for (const art of ["pointerup", "pointercancel"]) flaeche.addEventListener(art, () => foto && (foto.ziehen = null));
  for (const k of document.querySelectorAll("#b-modus button")) k.addEventListener("click", () => stelleEin({ modus: k.dataset.modus }));
  $("#b-links").addEventListener("click", () => stelleEin({ drehung: (foto.drehung + 270) % 360 }));
  $("#b-rechts").addEventListener("click", () => stelleEin({ drehung: (foto.drehung + 90) % 360 }));
  $("#b-zuruecksetzen").addEventListener("click", () => stelleEin({ drehung: 0 }));
  $("#b-speichern").addEventListener("click", speichereFoto);
  $("#b-abbrechen").addEventListener("click", () => $("#dialog-bild").close());
  $("#dialog-bild").addEventListener("close", () => (foto = null));
  addEventListener("resize", () => foto && zeichneFoto());
}
