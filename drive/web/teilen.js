// Die Seite hinter einem geteilten Link. Die Marke steht hinter dem # der Adresse: Der Browser
// schickt sie nie von selbst mit, nur diese Seite fragt damit nach den Dateien.

import { $, bild, dateienText, el, groesse, knopf, ladenVon, rufen, rund, tageBis, zahlwort }
  from "/gemeinsam.js";

let marke = "";
let ausweis = "";

function zeigen(titel, text = "") {
  $("titel").textContent = titel;
  $("text").textContent = text;
  $("fehler").textContent = "";
}

async function oeffnen(passwort) {
  marke = location.hash.slice(1);
  $("dateien").replaceChildren();
  $("alle").replaceChildren();
  $("wache").hidden = true;
  $("schloss").hidden = true;
  if (!marke) {
    zeigen("Hier fehlt etwas", "Der Link ist nicht vollständig. Kopier ihn noch einmal ganz.");
    return;
  }
  let inhalt;
  try {
    inhalt = await rufen("/api/geteilt", { marke, passwort, ausweis });
  } catch (fehler) {
    if (fehler.status === 403 || fehler.status === 429) {
      $("schloss").hidden = false;
      $("fehler").textContent = fehler.message;
    } else zeigen("Das klappt nicht", fehler.message);
    return;
  }
  if (inhalt.passwort) {
    zeigen("Mit Passwort geschützt", "Das Passwort hast du von der Person, die dir den Link gab.");
    $("schloss").hidden = false;
    $("passwort").focus();
    return;
  }
  ausweis = inhalt.ausweis;
  auflisten(inhalt);
}

function auflisten({ dateien, bis, uebrig }) {
  if (!dateien.length || !uebrig) {
    zeigen(dateien.length ? "Dieser Link ist aufgebraucht" : "Diese Dateien gibt es nicht mehr",
      "Frag die Person, von der du ihn hast.");
    return;
  }
  zeigen(dateien.length === 1 ? "Eine Datei für dich" : dateienText(dateien.length) + " für dich",
    "Der Link gilt noch " + zahlwort(tageBis(bis), "1 Tag", "Tage") + ".");
  $("dateien").replaceChildren(...dateien.map((d) => {
    const symbol = el("span", { class: "bildchen" }, bild(d.art), d.bild
      ? el("img", { src: "/api/geteilt/bild/" + d.bild, alt: "",
        onerror: (e) => e.target.remove() }) : null);
    return el("div", { class: "datei" }, el("div", { class: "haupt" }, symbol,
      el("span", { class: "angaben" }, el("b", { class: "umbruch", text: d.name }),
        el("small", { text: groesse(d.groesse) }))),
    rund("runter", "„" + d.name + "“ herunterladen", () => holen([d])));
  }));
  const k = knopf("runter", dateien.length === 1 ? "Herunterladen" : "Alle herunterladen",
    async () => {
      k.disabled = true;
      await holen(dateien);
      k.disabled = false;
    }, "voll");
  $("alle").replaceChildren(k);
  $("wache").replaceChildren(bild("schild"),
    "Geprüft auf Schadprogramme. Öffne trotzdem nur, was du erwartest.");
  $("wache").hidden = false;
}

async function holen(dateien) {
  $("fehler").textContent = "";
  try {
    for (const [i, d] of dateien.entries()) {
      if (i) await new Promise((fertig) => { setTimeout(fertig, 700); });
      const { weg } = await rufen("/api/geteilt/holen", { marke, nr: d.nr, ausweis });
      ladenVon(weg, d.name);
    }
  } catch (fehler) {
    $("fehler").textContent = fehler.message;
  }
}

$("schloss").addEventListener("submit", (e) => {
  e.preventDefault();
  oeffnen($("passwort").value);
});
window.addEventListener("hashchange", () => {
  ausweis = "";
  oeffnen();
});
oeffnen();
