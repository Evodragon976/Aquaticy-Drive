// Die Seite hinter einem geteilten Link: ansehen und herunterladen, ohne Konto. Die Marke steht
// hinter dem # der Adresse: Der Browser schickt sie nie von selbst mit, nur diese Seite fragt damit
// nach den Dateien.

import { $, abspielen, anfragen, bild, dateienText, el, gehtNoch, groesse, knopf, kopfzeile,
  ladenVon, loslassen, oeffnen, rufen, rund, schliessen, tageBis, torStellen, torVerbinden, zahlwort }
  from "/gemeinsam.js";

/** So viel von einer Textdatei zeigt die Seite. */
const ANFANG = 300_000;
const MINUTE = 60_000;

let marke = "";
let ausweis = "";
/** Nummer der Datei -> der letzte Abruf. Ansehen und einmal Herunterladen zaehlen zusammen einmal. */
const abrufe = new Map();
/** Nummer der Datei -> Bild oder Text, der schon zu sehen war. Beim zweiten Mal laedt nichts neu. */
const gezeigt = new Map();

function sagen(titel, text = "") {
  $("titel").textContent = titel;
  $("text").textContent = text;
  $("fehler").textContent = "";
}

async function linkOeffnen(passwort) {
  marke = location.hash.slice(1);
  $("dateien").className = "dateien liste";
  $("dateien").replaceChildren();
  $("alle").replaceChildren();
  $("wache").hidden = true;
  $("schloss").hidden = true;
  if (!marke) {
    sagen("Hier fehlt etwas", "Der Link ist nicht vollständig. Kopier ihn noch einmal ganz.");
    return;
  }
  let inhalt;
  try {
    inhalt = await rufen("/api/geteilt", { marke, passwort, ausweis });
  } catch (fehler) {
    if (fehler.status === 403 || fehler.status === 429) {
      $("schloss").hidden = false;
      $("fehler").textContent = fehler.message;
    } else sagen("Das klappt nicht", fehler.message);
    return;
  }
  if (inhalt.passwort) {
    sagen("Mit Passwort geschützt", "Das Passwort hast du von der Person, die dir den Link gab.");
    $("schloss").hidden = false;
    $("passwort").focus();
    return;
  }
  ausweis = inhalt.ausweis;
  auflisten(inhalt);
}

function auflisten({ dateien, bis, uebrig }) {
  if (!dateien.length || !uebrig) {
    sagen(dateien.length ? "Dieser Link ist aufgebraucht" : "Diese Dateien gibt es nicht mehr",
      "Frag die Person, von der du ihn hast.");
    return;
  }
  sagen(dateien.length === 1 ? "Eine Datei für dich" : dateienText(dateien.length) + " für dich",
    "Der Link gilt noch " + zahlwort(tageBis(bis), "1 Tag", "Tage") + ".");
  const eine = dateien.length === 1 ? dateien[0] : null;
  if (eine?.bild) $("dateien").className = "dateien kacheln";
  $("dateien").replaceChildren(...dateien.map((d) => zeile(d, !eine)));
  $("alle").replaceChildren(...eine && zeigbar(eine)
    ? [knopf(eine.ansehen === "audio" ? "audio" : "auge", wort(eine), () => ansehen(eine), "voll"),
      ladeKnopf("Herunterladen", dateien, "")]
    : [ladeKnopf(eine ? "Herunterladen" : "Alle herunterladen", dateien)]);
  $("wache").replaceChildren(bild("schild"),
    "Geprüft auf Schadprogramme. Öffne trotzdem nur, was du erwartest.");
  $("wache").hidden = false;
}

/** Eine Datei in der Liste. Ist es die einzige, stehen die Knoepfe gross darunter. */
function zeile(d, mitKnopf) {
  const inhalt = [el("span", { class: "bildchen" }, bild(d.art), d.bild
    ? el("img", { src: vorschau(d), alt: "", onerror: (e) => e.target.remove() }) : null),
  el("span", { class: "angaben" }, el("b", { class: "umbruch", text: d.name }),
    el("small", {}, groesse(d.groesse), ...mitKnopf && zeigbar(d)
      ? [" · ", el("span", { class: "tun", text: wort(d) })] : []))];
  const k = rund("runter", "„" + d.name + "“ herunterladen", () => einmal(k, () => holen([d])));
  return el("div", { class: "datei" }, zeigbar(d)
    ? el("button", { type: "button", class: "haupt", onclick: () => ansehen(d) }, ...inhalt)
    : el("div", { class: "haupt" }, ...inhalt), mitKnopf ? k : null);
}

const vorschau = (d) => "/api/geteilt/bild/" + d.bild;
// Kann der Browser das Format nicht zeigen (etwa Fotos vom iPhone), bleibt das kleine Vorschaubild.
const zeigbar = (d) => Boolean(d.ansehen || d.bild);
const wort = (d) => (d.ansehen === "audio" ? "Anhören" : d.ansehen ? "Ansehen" : "Vorschau ansehen");

/** Ein Tipp, ein Abruf: Solange etwas laeuft, ist der Knopf aus. */
async function einmal(k, tun) {
  k.disabled = true;
  await tun();
  k.disabled = false;
}

function ladeKnopf(text, dateien, klasse = "voll") {
  const k = knopf("runter", text, () => einmal(k, () => holen(dateien)), klasse);
  return k;
}

// -- Abrufen --------------------------------------------------------------------------------------

/** Die Adressen einer Datei. Ein neuer Abruf zaehlt beim Link mit -- darum gibt es ihn nur, wenn der
    letzte schon zum Herunterladen diente oder zu alt ist. */
function abruf(d, laden) {
  let a = abrufe.get(d.nr);
  if (!a || Date.now() - a.seit > (laden ? 25 : 170) * MINUTE || (laden && a.geladen)) {
    a = { seit: Date.now(), wege: rufen("/api/geteilt/holen", { marke, nr: d.nr, ausweis }) };
    abrufe.set(d.nr, a);
    a.wege.catch(() => { if (abrufe.get(d.nr) === a) abrufe.delete(d.nr); });
  }
  if (laden) a.geladen = true;
  return a.wege;
}

async function holen(dateien) {
  $("fehler").textContent = "";
  try {
    for (const [i, d] of dateien.entries()) {
      if (i) await new Promise((fertig) => { setTimeout(fertig, 700); });
      ladenVon((await abruf(d, true)).weg, d.name);
    }
  } catch (fehler) {
    scheitern(fehler);
  }
}

function scheitern(fehler) {
  schliessen();
  // Das Passwort gilt eine Stunde. Danach fragt die Seite noch einmal.
  if (fehler.status === 403) linkOeffnen();
  else $("fehler").textContent = fehler.message;
}

// -- Ansehen --------------------------------------------------------------------------------------

async function ansehen(d) {
  const feld = el("div", { class: "schau" }, el("p", { class: "arbeitet", text: "Öffnet …" }));
  $("blatt").replaceChildren(kopfzeile($("blatt"), d.name), feld,
    el("footer", {}, ladeKnopf("Herunterladen", [d])));
  oeffnen($("blatt"));
  try {
    const da = gezeigt.get(d.nr);
    if (da?.complete === false) feld.append(da); // Das Bild laedt noch.
    else if (da) feld.replaceChildren(da);
    else if (d.ansehen) await ARTEN[d.ansehen](feld, d, (await abruf(d)).ansehen);
    else {
      feld.replaceChildren(mitText(el("img", { src: vorschau(d), alt: d.name }),
        "Das ist nur eine kleine Vorschau. Lade die Datei herunter, dann siehst du sie ganz."));
    }
  } catch (fehler) {
    if (feld.isConnected) scheitern(fehler);
  }
}

const mitText = (oben, text) => el("div", { class: "mitte-text" }, oben, el("p", { class: "leise", text }));

/** Kein passendes Format oder keine Verbindung mehr: Herunterladen geht trotzdem. */
const gehtNicht = (d) => mitText(bild(d.art),
  "Dein Browser kann diese Datei nicht zeigen. Lade sie herunter.");

/** Holt eine neue Adresse. Beim Link zaehlt sie als Abruf. */
const neueAdresse = async (d) => {
  abrufe.delete(d.nr);
  return (await abruf(d)).ansehen;
};

const mitSpieler = (feld, d, weg) => abspielen(feld, { art: d.ansehen, weg, groesse: d.groesse,
  poster: d.bild ? vorschau(d) : null,
  kaputt: (grund) => (grund ? scheitern(grund) : feld.replaceChildren(gehtNicht(d))),
  erneuern: () => neueAdresse(d) });

/** Wie jede Art auf die Seite kommt. HTML und SVG gibt es hier nicht: Die zeigt Drive nie an. */
const ARTEN = {
  video: mitSpieler,
  audio: mitSpieler,
  bild(feld, d, weg) {
    // "Oeffnet ..." bleibt stehen, bis das Bild da ist.
    const zeigen = (inhalt) => b.parentElement?.replaceChildren(inhalt);
    let erneuern = () => neueAdresse(d);
    const b = el("img", { src: weg, alt: d.name, onload: () => zeigen(b), onerror: async () => {
      // Ist nur die Adresse aufgebraucht, hilft eine neue. Erst danach liegt es am Browser.
      try {
        const gute = await gehtNoch(weg, erneuern);
        if (gute !== weg) {
          erneuern = null;
          weg = gute;
          b.src = weg;
          return;
        }
        zeigen(gehtNicht(d));
      } catch (grund) {
        if (b.isConnected) scheitern(grund);
      }
      gezeigt.delete(d.nr);
    } });
    gezeigt.set(d.nr, b);
    feld.append(b);
  },
  pdf(feld, d, weg) {
    feld.replaceChildren(mitText(el("a", { class: "knopf voll", href: weg, target: "_blank",
      rel: "noopener" }, bild("auf"), "PDF öffnen"), "Sie öffnet sich in einem neuen Tab."));
  },
  async text(feld, d, weg) {
    const roh = await anfragen(weg, { headers: { Range: "bytes=0-" + (ANFANG - 1) } },
      (antwort) => antwort.arrayBuffer());
    const text = entziffern(new Uint8Array(roh));
    const inhalt = text.includes("\0")
      ? mitText(bild(d.art), "Darin steht kein lesbarer Text. Lade die Datei herunter.")
      : el("div", { class: "reintext" }, el("pre", { text }), d.groesse > ANFANG ? el("p",
        { class: "leise", text: "Das ist nur der Anfang. Lade die Datei herunter, dann hast du alles." })
        : null);
    gezeigt.set(d.nr, inhalt);
    feld.replaceChildren(inhalt);
  },
};

/** Erst UTF-8, sonst das alte Windows-Alphabet. Am Ende darf ein Zeichen abgeschnitten sein. */
function entziffern(roh) {
  const art = roh[0] === 0xFF && roh[1] === 0xFE ? "utf-16le"
    : roh[0] === 0xFE && roh[1] === 0xFF ? "utf-16be" : "utf-8";
  try {
    return new TextDecoder(art, { fatal: true }).decode(roh, { stream: true });
  } catch {
    return new TextDecoder("windows-1252").decode(roh);
  }
}

$("blatt").addEventListener("close", () => {
  if ($("blatt").open) return;
  $("blatt").replaceChildren(); // Was nicht mehr auf der Seite ist, spielt auch nicht weiter.
  loslassen();
});

// -- Anmelden, wer mag ----------------------------------------------------------------------------

function angemeldet(ja) {
  $("anmelden").hidden = ja;
  $("ohne-konto").hidden = ja;
  $("mein").hidden = !ja;
}

function torAuf(art) {
  torStellen(art);
  oeffnen($("tor"));
}

$("anmelden").addEventListener("click", () => torAuf("anmelden"));
$("konto-neu").addEventListener("click", () => torAuf("neu"));
$("tor-zu").addEventListener("click", () => $("tor").close());
torVerbinden(() => {
  $("tor").close();
  angemeldet(true);
});

// -- Start ----------------------------------------------------------------------------------------

$("schloss").addEventListener("submit", (e) => {
  e.preventDefault();
  linkOeffnen($("passwort").value);
});
window.addEventListener("hashchange", () => { // ein anderer Link im selben Tab
  ausweis = "";
  abrufe.clear();
  gezeigt.clear();
  linkOeffnen();
});
linkOeffnen();
rufen("/api/status").then((stand) => angemeldet(stand.angemeldet)).catch(() => {});
