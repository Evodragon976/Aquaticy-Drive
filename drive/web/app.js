// Aquaticy Drive im Browser: Dateien, Hochladen, Zusammenfassen, Links und Einstellungen.

import { $, SVG, bild, dateienText, el, groesse, knopf, ladenVon, merken, rufen, rund, tag, tageBis,
  zahlwort } from "/gemeinsam.js";

const ARTEN = [["bild", "Bilder"], ["video", "Videos"], ["dokument", "Dokumente"],
  ["audio", "Audio"], ["andere", "Andere"]];
const FARBEN = { bild: "#41b8f5", video: "#0a5fc7", dokument: "#1c9a8a", audio: "#e09a00",
  andere: "#7f93a1" };
const VERSION = document.body.dataset.version;

let daten = null;
let gewaehlt = new Set();
let waehlt = false;
let offen = "";
let modell = merken("modell") === "max" ? "max" : "standard";
let ansicht = merken("ansicht") === "kacheln" ? "kacheln" : "liste";
let sortierung = merken("sortierung") || "neu";
let zuletzt = 0;
let beruehrt = Date.now();
const antworten = new Map();

class Abgemeldet extends Error {}

async function api(pfad, koerper) {
  try {
    return await rufen(pfad, koerper);
  } catch (fehler) {
    if (fehler.status !== 401 || !daten) throw fehler;
    torZeigen("anmelden");
    throw new Abgemeldet("Melde dich noch einmal an.");
  }
}

let meldungsUhr = 0;
function melden(text, art = "schlecht") {
  const feld = $("meldung");
  clearTimeout(meldungsUhr);
  feld.className = "meldung " + art;
  feld.replaceChildren(el("p", { text }), rund("zu", "Meldung schließen", () => {
    feld.hidden = true;
  }));
  feld.hidden = false;
  if (!document.querySelector("dialog[open]")) feld.scrollIntoView({ block: "nearest" });
  if (art === "gut") meldungsUhr = setTimeout(() => { feld.hidden = true; }, 5000);
}

/** Fuehrt eine Aenderung aus und laedt danach die Liste neu. */
async function machen(tun) {
  try {
    const ergebnis = await tun();
    await laden();
    return ergebnis ?? true;
  } catch (fehler) {
    if (!(fehler instanceof Abgemeldet)) {
      schliessen();
      melden(fehler.message);
    }
    return null;
  }
}

// -- Anmelden -------------------------------------------------------------------------------------

/** Zeigt die Anmeldung. art: "anmelden" oder "neu" (Konto anlegen). */
function torZeigen(art) {
  daten = null;
  for (const d of document.querySelectorAll("dialog[open]")) d.close();
  $("app").hidden = true;
  $("tor").hidden = false;
  const neu = art === "neu";
  $("tor-form").dataset.art = art;
  $("tor-titel").textContent = neu ? "Konto anlegen" : "Aquaticy Drive";
  $("tor-text").textContent = neu
    ? "Kostenlos und ohne E-Mail-Adresse. Nur du siehst deine Dateien."
    : "Melde dich an. Dann siehst du deine Dateien auf jedem Gerät.";
  $("tor-knopf").textContent = neu ? "Konto anlegen" : "Anmelden";
  $("tor-hinweis").hidden = !neu;
  $("tor-frage").textContent = neu ? "Du hast schon ein Konto?" : "Noch kein Konto?";
  $("tor-wechsel").textContent = neu ? "Anmelden" : "Konto anlegen";
  const passwort = $("tor-form").elements.passwort;
  passwort.value = "";
  passwort.autocomplete = neu ? "new-password" : "current-password";
  $("tor-fehler").textContent = "";
}

$("tor-wechsel").addEventListener("click", () => {
  torZeigen($("tor-form").dataset.art === "neu" ? "anmelden" : "neu");
  $("tor-form").elements.name.focus();
});
$("tor-zeigen").addEventListener("click", () => {
  const feld = $("tor-form").elements.passwort;
  const sichtbar = feld.type === "password";
  feld.type = sichtbar ? "text" : "password";
  $("tor-zeigen").textContent = sichtbar ? "Verbergen" : "Anzeigen";
  $("tor-zeigen").setAttribute("aria-pressed", String(sichtbar));
});

$("tor-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const felder = $("tor-form").elements;
  const neu = $("tor-form").dataset.art === "neu";
  $("tor-knopf").disabled = true;
  $("tor-fehler").textContent = "";
  try {
    await api(neu ? "/api/registrieren" : "/api/anmelden",
      { name: felder.name.value, passwort: felder.passwort.value });
    felder.passwort.value = "";
    await laden();
  } catch (fehler) {
    $("tor-fehler").textContent = fehler.message;
  } finally {
    $("tor-knopf").disabled = false;
  }
});

// -- Liste laden und zeigen -----------------------------------------------------------------------

async function laden(pfad = "/api/liste") {
  zuletzt = Date.now();
  const neu = await api(pfad);
  if (!neu.dateien) return; // nebenbei nachgesehen, und es gibt nichts Neues
  daten = neu;
  gewaehlt = new Set([...gewaehlt].filter((id) => neu.dateien.some((d) => d.id === id)));
  $("tor").hidden = true;
  $("app").hidden = false;
  zeigen();
}

const datei = (id) => daten?.dateien.find((d) => d.id === id);
const ordnerVon = (id) => daten?.ordner.find((o) => o.id === id);
const linksVon = (id) => daten?.links.filter((l) => l.dateien.includes(id)) ?? [];

function weg() {
  const [art, wert = ""] = location.hash.slice(1).split("/");
  if (art === "favoriten") return { art, titel: "Favoriten" };
  if (art === "geteilt") return { art, titel: "Geteilt" };
  const bekannt = art === "art" && ARTEN.find(([k]) => k === wert);
  if (bekannt) return { art, wert, titel: bekannt[1] };
  if (art === "ordner" && ordnerVon(wert)) return { art, wert, titel: ordnerVon(wert).name };
  return { art: "", wert: "", titel: "Meine Dateien" };
}

const imOrdner = () => (weg().art === "ordner" ? weg().wert : "");
const sucht = () => $("suche").value.trim().toLocaleLowerCase("de");

function sichtbare() {
  const w = weg();
  const suche = sucht();
  const liste = daten.dateien.filter((d) => {
    if (suche) return d.name.toLocaleLowerCase("de").includes(suche);
    if (w.art === "favoriten") return d.fav;
    if (w.art === "geteilt") return linksVon(d.id).length > 0;
    if (w.art === "art") return d.art === w.wert;
    return d.ordner === w.wert;
  });
  const nach = {
    neu: (a, b) => b.hoch - a.hoch, alt: (a, b) => a.hoch - b.hoch,
    name: (a, b) => a.name.localeCompare(b.name, "de", { numeric: true }),
    groesse: (a, b) => b.groesse - a.groesse,
  };
  return liste.sort(nach[sortierung] || nach.neu);
}

function zeigen() {
  if (!daten) return;
  const w = weg();
  const suche = sucht();
  const liste = sichtbare();
  $("app").classList.toggle("waehlt", waehlt);
  wegeZeigen(w, suche);
  artenZeigen(w, suche);
  titelZeigen(w, suche, liste.length);
  hinweisZeigen();
  const ordner = daten.ordner.filter((o) => (suche
    ? o.name.toLocaleLowerCase("de").includes(suche)
    : (w.art === "" || w.art === "ordner") && o.in === w.wert))
    .sort((a, b) => a.name.localeCompare(b.name, "de", { numeric: true }));
  $("ordner").replaceChildren(...ordner.map(ordnerKarte));
  $("dateien").className = "dateien " + ansicht;
  $("dateien").replaceChildren(...liste.map(dateiZeile));
  leerZeigen(w, suche, liste.length + ordner.length);
  auswahlZeigen();
  $("sortieren").value = sortierung;
  $("auswaehlen").setAttribute("aria-pressed", String(waehlt));
  $("auswaehlen").hidden = !liste.length && !waehlt;
  $("neuer-ordner").hidden = Boolean(suche) || !["", "ordner"].includes(w.art);
  $("ansicht").querySelector("use").setAttribute("href",
    ansicht === "liste" ? "#i-kacheln" : "#i-liste");
  if (offen && !datei(offen) && $("blatt").open) schliessen();
}

const geteilte = () => daten.dateien.filter((d) => linksVon(d.id).length);

function wegeZeigen(w, suche) {
  const punkt = (ziel, symbol, text, zahl, an) => el("a", { class: "weg", href: ziel,
    "aria-current": an ? "page" : null }, bild(symbol), el("span", { class: "kurz", text }),
  zahl ? el("span", { class: "zahl", text: String(zahl) }) : null);
  $("wege").replaceChildren(
    punkt("#", "alle", "Meine Dateien", daten.dateien.length, !suche && w.art === ""),
    punkt("#favoriten", "stern", "Favoriten", daten.dateien.filter((d) => d.fav).length,
      !suche && w.art === "favoriten"),
    punkt("#geteilt", "link", "Geteilt", geteilte().length, !suche && w.art === "geteilt"),
    ...ARTEN.map(([art, text]) => punkt("#art/" + art, art, text,
      daten.dateien.filter((d) => d.art === art).length, !suche && w.wert === art)));
  pegelFuellen($("pegel"));
}

function pegelFuellen(knoten) {
  const { belegt, grenze, schwelle } = daten.speicher;
  const anteil = Math.min(1, belegt / grenze);
  if (!knoten.firstChild) {
    const welle = () => {
      const svg = document.createElementNS(SVG, "svg");
      svg.setAttribute("viewBox", "0 0 400 12");
      svg.setAttribute("preserveAspectRatio", "none");
      const p = document.createElementNS(SVG, "path");
      p.setAttribute("d", "M0 7q50-9 100 0t100 0 100 0 100 0V12H0z");
      svg.append(p);
      return svg;
    };
    knoten.append(el("span", { class: "wasser" }, welle(), welle()),
      el("span", { class: "marke80" }, el("span", { text: Math.round(schwelle * 100) + " %" })),
      el("span", { class: "schild" }, el("b"), el("small")));
  }
  knoten.querySelector(".wasser").style.setProperty("--stand", (anteil * 100).toFixed(1) + "%");
  knoten.querySelector("b").textContent = groesse(belegt);
  knoten.querySelector("small").textContent = "von " + groesse(grenze) + " belegt";
}

function artenZeigen(w, suche) {
  const feld = $("arten");
  const pegel = feld.querySelector(".handy-pegel")
    || el("button", { type: "button", class: "pegel handy-pegel",
      "aria-label": "Speicher und Einstellungen", onclick: einstellungen });
  pegelFuellen(pegel);
  const kachel = (ziel, symbol, text, liste, an, klasse = "") => el("a",
    { class: "art " + klasse, href: ziel, "aria-current": an ? "page" : null },
    bild(symbol), el("b", { text }),
    el("small", { text: liste.length ? groesse(liste.reduce((s, d) => s + d.groesse, 0)) : "leer" }));
  const kacheln = [
    kachel("#favoriten", "stern", "Favoriten", daten.dateien.filter((d) => d.fav),
      w.art === "favoriten", "nur-handy"),
    kachel("#geteilt", "link", "Geteilt", geteilte(), w.art === "geteilt", "nur-handy"),
    ...ARTEN.map(([art, text]) => kachel("#art/" + art, art, text,
      daten.dateien.filter((d) => d.art === art), w.wert === art)),
  ];
  // Der Pegel bleibt derselbe Knoten, sonst springt das Wasser bei jedem Neuladen auf null.
  const stelle = feld.scrollLeft;
  for (const alt of feld.querySelectorAll(".art")) alt.remove();
  if (!pegel.isConnected) feld.prepend(pegel);
  feld.append(...kacheln);
  feld.scrollLeft = stelle;
  feld.hidden = Boolean(suche) || w.art === "ordner";
}

function titelZeigen(w, suche, anzahl) {
  const titel = $("titel");
  titel.className = "";
  if (suche) {
    titel.textContent = anzahl ? dateienText(anzahl) + " gefunden" : "Nichts gefunden";
    return;
  }
  if (w.art !== "ordner") {
    titel.textContent = w.titel;
    return;
  }
  const kette = [];
  for (let o = ordnerVon(w.wert); o && kette.length < 40; o = ordnerVon(o.in)) kette.unshift(o);
  titel.className = "pfad";
  titel.replaceChildren(el("a", { href: "#", text: "Meine Dateien" }),
    ...kette.flatMap((o, i) => [el("i", { text: "/" }), i === kette.length - 1
      ? document.createTextNode(o.name) : el("a", { href: "#ordner/" + o.id, text: o.name })]));
}

/** Sagt, was seit dem letzten Besuch von selbst geloescht wurde, und warnt vor der Grenze. */
function hinweisZeigen() {
  const belegtVon = $("meldung").hidden ? "" : $("meldung").className;
  if (belegtVon.includes("schlecht")) return; // Ein Fehler bleibt stehen, bis ihn jemand schliesst.
  const gesehen = Number(merken("gesehen") || 0);
  const neu = daten.protokoll.filter((p) => p.wann > gesehen);
  if (neu.length) merken("gesehen", String(neu[0].wann));
  if (neu.length && gesehen) {
    const namen = neu.slice(0, 2).map((p) => "„" + p.name + "“").join(", ");
    const mehr = neu.length > 2 ? " und " + (neu.length - 2) + " weitere" : "";
    melden("Automatisch gelöscht: " + namen + mehr + (neu.some((p) => p.grund === "virus")
      ? ". Darin war ein Schadprogramm." : ". Mit einem Stern bleibt eine Datei immer da."), "");
    return;
  }
  if (!gesehen && !neu.length) merken("gesehen", "1");
  const { belegt, grenze, schwelle } = daten.speicher;
  if (!belegtVon && belegt / grenze >= schwelle - 0.08
    && merken("gewarnt") !== new Date().toDateString()) {
    merken("gewarnt", new Date().toDateString());
    const prozent = Math.round((belegt / grenze) * 100);
    melden("Dein Speicher ist zu " + prozent + " % voll. Ab " + Math.round(schwelle * 100)
      + " % löscht Drive deine ältesten Dateien ohne Stern.", "");
  }
}

function bildchen(d) {
  const feld = el("span", { class: "bildchen" }, bild(d.art));
  if (d.vorschau) {
    feld.append(el("img", { src: "/api/vorschau/" + d.id, alt: "", loading: "lazy",
      decoding: "async", draggable: "false", onerror: (e) => e.target.remove() }));
  }
  return feld;
}

function dateiZeile(d) {
  const an = gewaehlt.has(d.id);
  const klein = el("small", {}, groesse(d.groesse) + " · " + tag(d.hoch));
  if (d.ende && tageBis(d.ende) <= 7) {
    klein.append(" · ", el("span", { class: "bald",
      text: "noch " + zahlwort(tageBis(d.ende), "1 Tag", "Tage") }));
  }
  const zeile = el("div", { class: "datei" + (an ? " gewaehlt" : ""), draggable: "true" },
    el("button", { type: "button", class: "haupt", "aria-pressed": waehlt ? String(an) : null,
      onclick: (e) => {
        if (waehlt || e.ctrlKey || e.metaKey) umschalten(d.id);
        else dateiOeffnen(d.id);
      } },
    el("span", { class: "haken" }, bild("haken")), bildchen(d),
    el("span", { class: "angaben" }, el("b", { class: "kurz", text: d.name }), klein),
    linksVon(d.id).length ? el("span", { class: "linkmarke", title: "Per Link geteilt" },
      bild("link"), el("span", { class: "nur-vorlesen", text: "Per Link geteilt" })) : null,
    d.schutz.stufe !== "sauber" ? el("span", { class: "hinweismarke",
      title: "Ai-guard rät zur Vorsicht" }, bild("achtung"),
    el("span", { class: "nur-vorlesen", text: "Ai-guard rät zur Vorsicht" })) : null),
    sternKnopf(d));
  zeile.addEventListener("dragstart", (e) => {
    if (!gewaehlt.has(d.id)) gewaehlt = new Set([d.id]);
    e.dataTransfer.setData("application/x-drive", "dateien");
    e.dataTransfer.effectAllowed = "move";
  });
  zeile.addEventListener("dragend", () => {
    if (!waehlt) gewaehlt.clear();
  });
  return zeile;
}

function sternKnopf(d) {
  const k = rund("stern", d.fav ? "Stern wegnehmen" : "Als Favorit behalten", () => {
    d.fav = !d.fav;
    k.setAttribute("aria-pressed", String(d.fav));
    machen(() => api("/api/dateien", { tat: "favorit", ids: [d.id], an: d.fav }));
  });
  k.classList.add("stern");
  k.setAttribute("aria-pressed", String(d.fav));
  return k;
}

function ordnerKarte(o) {
  const anzahl = daten.dateien.filter((d) => d.ordner === o.id).length;
  const karte = el("div", { class: "ordnerkarte" },
    el("a", { href: "#ordner/" + o.id, draggable: "false", title: o.name + ", " + dateienText(anzahl) },
      bild("alle"), el("span", { class: "kurz", text: o.name })),
    rund("stift", "Ordner „" + o.name + "“ ändern", () => ordnerAendern(o)));
  const unser = (e) => e.dataTransfer.types.includes("application/x-drive");
  karte.addEventListener("dragover", (e) => {
    if (!unser(e)) return;
    e.preventDefault();
    karte.classList.add("ziel");
  });
  karte.addEventListener("dragleave", () => karte.classList.remove("ziel"));
  karte.addEventListener("drop", (e) => {
    if (!unser(e)) return;
    e.preventDefault();
    verschiebenNach([...gewaehlt], o.id);
  });
  return karte;
}

function leerZeigen(w, suche, anzahl) {
  const feld = $("leer");
  feld.hidden = anzahl > 0;
  if (anzahl) return;
  const texte = {
    suche: ["Keine Datei mit diesem Namen", "Die Suche schaut nur in die Namen, nicht in den Inhalt."],
    geteilt: ["Noch nichts geteilt", "Öffne eine Datei und tippe auf „Link teilen“. Wer den Link hat, kann sie herunterladen."],
    favoriten: ["Noch keine Favoriten", "Tippe bei einer Datei auf den Stern. Dann löscht Drive sie nie von selbst."],
    art: ["Hier ist noch nichts", "Lade etwas hoch. Drive sortiert es von selbst ein."],
    ordner: ["Der Ordner ist leer", "Lade etwas hoch oder verschiebe Dateien hierher."],
    alles: ["Lade deine erste Datei hoch", "Zum Beispiel vom Tablet. Danach holst du sie am Handy ab. Ai-guard und ClamAV prüfen jede Datei."],
  };
  const [titel, text] = texte[suche ? "suche" : w.art || "alles"];
  feld.replaceChildren(bild(suche ? "suche"
    : { favoriten: "stern", geteilt: "link" }[w.art] || "hoch"),
    el("h2", { text: titel }), el("p", { text }));
  if (!suche && !["favoriten", "geteilt"].includes(w.art)) feld.append(knopf("hoch", "Hochladen", waehlen, "voll"));
}

// -- Mehrere auswaehlen ---------------------------------------------------------------------------

function umschalten(id) {
  waehlt = true;
  if (!gewaehlt.delete(id)) gewaehlt.add(id);
  zeigen();
}

function auswahlAus() {
  waehlt = false;
  gewaehlt.clear();
  zeigen();
}

function auswahlZeigen() {
  const leiste = $("auswahl");
  const zeigt = waehlt && gewaehlt.size > 0;
  leiste.hidden = !zeigt;
  document.querySelector(".plus").hidden = zeigt;
  if (!zeigt) return;
  const ids = [...gewaehlt];
  const alleFav = ids.every((id) => datei(id).fav);
  leiste.replaceChildren(el("b", { text: ids.length + " gewählt" }),
    rund("runter", "Herunterladen", () => vieleHolen(ids)),
    rund("stern", alleFav ? "Sterne wegnehmen" : "Als Favoriten behalten", () => machen(
      () => api("/api/dateien", { tat: "favorit", ids, an: !alleFav }))),
    rund("link", "Link teilen", () => linkMachen(ids)),
    rund("verschieben", "Verschieben", () => verschiebenFragen(ids)),
    rund("muell", "Löschen", () => loeschenFragen(ids)),
    rund("zu", "Auswahl beenden", auswahlAus));
}

// -- Fenster --------------------------------------------------------------------------------------

/** Oeffnet ein Fenster. Zurueck am Handy schliesst es, statt die App zu verlassen. */
function oeffnen(fenster) {
  if (fenster.open) return;
  fenster.showModal();
  if (fenster !== $("frage")) history.pushState({ fenster: fenster.id }, "");
}

function schliessen() {
  const auf = [...document.querySelectorAll("dialog[open]")];
  if (!auf.length) return;
  if (auf.some((d) => d !== $("frage")) && history.state?.fenster) history.back();
  for (const d of auf) d.close();
}

window.addEventListener("popstate", () => {
  const soll = history.state?.fenster;
  for (const d of document.querySelectorAll("dialog[open]")) if (d.id !== soll) d.close();
});
for (const fenster of document.querySelectorAll("dialog")) {
  fenster.addEventListener("click", (e) => {
    if (e.target !== fenster) return;
    const r = fenster.getBoundingClientRect();
    const drin = e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top
      && e.clientY <= r.bottom;
    if (!drin) fensterZu(fenster);
  });
  fenster.addEventListener("cancel", (e) => {
    e.preventDefault();
    fensterZu(fenster);
  });
}

function fensterZu(fenster) {
  if (fenster !== $("frage") && history.state?.fenster === fenster.id) history.back();
  fenster.close();
}

$("blatt").addEventListener("close", () => {
  if ($("blatt").open) return; // schon wieder offen: Das Ereignis kommt erst nach dem Schliessen
  offen = "";
  // Sonst spielt ein Video hinter dem geschlossenen Fenster weiter.
  $("blatt").replaceChildren();
});
$("frage").addEventListener("close", () => {
  if (!$("frage").open) $("frage").replaceChildren();
});

const kopfzeile = (fenster, titel, ...mehr) => el("header", {},
  el("h2", { class: "kurz", text: titel }), ...mehr,
  rund("zu", "Schließen", () => fensterZu(fenster)));

/** Eine Rueckfrage. `feld` ist ein Textfeld, `inhalt` freier Inhalt. */
function fragen({ titel, text, feld, ja, rot, tun, mehr = [], inhalt, zu = "Abbrechen" }) {
  const fenster = $("frage");
  const eingabe = feld ? el("input", { value: feld.wert || "", maxlength: "180", required: true,
    autocomplete: "off" }) : null;
  const senden = el("button", { class: "knopf " + (rot ? "rot" : "voll"), type: "submit", text: ja });
  const formular = el("form", { onsubmit: (e) => {
    e.preventDefault();
    const wert = eingabe?.value.trim();
    if (eingabe && !wert) return;
    fenster.close();
    tun(wert);
  } }, el("h2", { text: titel }), text ? el("p", { class: "leise", text }) : null,
  eingabe ? el("label", {}, feld.name, eingabe) : null, inhalt,
  el("div", { class: "reihe" }, ...mehr,
    knopf("", ja || zu !== "Abbrechen" ? zu : "Schließen", () => fenster.close()),
    ja ? senden : null));
  fenster.replaceChildren(formular);
  oeffnen(fenster);
  if (eingabe) {
    eingabe.focus();
    const punkt = eingabe.value.lastIndexOf(".");
    eingabe.setSelectionRange(0, punkt > 0 && feld.datei ? punkt : eingabe.value.length);
  }
}

// -- Aktionen -------------------------------------------------------------------------------------

function ordnerNeu() {
  fragen({ titel: "Neuer Ordner", feld: { name: "Name" }, ja: "Anlegen",
    tun: (name) => machen(() => api("/api/ordner", { tat: "neu", name, in: imOrdner() })) });
}

function ordnerAendern(o) {
  const loeschen = knopf("", "Löschen", () => {
    $("frage").close();
    fragen({ titel: "Ordner „" + o.name + "“ löschen?",
      text: "Alle Dateien und Ordner darin werden auch gelöscht, auch Favoriten. Das lässt sich nicht zurücknehmen.",
      ja: "Löschen", rot: true, tun: async () => {
        const oben = o.in;
        const ok = await machen(() => api("/api/ordner", { tat: "loeschen", id: o.id }));
        if (ok && location.hash === "#ordner/" + o.id) {
          location.hash = oben ? "ordner/" + oben : "";
        }
      } });
  }, "rot");
  fragen({ titel: "Ordner ändern", feld: { name: "Name", wert: o.name }, ja: "Speichern",
    mehr: [loeschen],
    tun: (name) => machen(() => api("/api/ordner", { tat: "umbenennen", id: o.id, name })) });
}

function umbenennen(d) {
  fragen({ titel: "Datei umbenennen", feld: { name: "Name", wert: d.name, datei: true },
    ja: "Speichern", tun: async (name) => {
      if (await machen(() => api("/api/dateien", { tat: "umbenennen", id: d.id, name }))) {
        if (offen === d.id) dateiOeffnen(d.id);
      }
    } });
}

function loeschenFragen(ids) {
  const eine = ids.length === 1 && datei(ids[0]);
  fragen({ titel: eine ? "„" + eine.name + "“ löschen?" : dateienText(ids.length) + " löschen?",
    text: "Die Datei ist dann auf allen Geräten weg. Das lässt sich nicht zurücknehmen."
      .replace("Die Datei ist", eine ? "Die Datei ist" : "Die Dateien sind"),
    ja: "Löschen", rot: true, tun: async () => {
      if (await machen(() => api("/api/dateien", { tat: "loeschen", ids }))) {
        schliessen();
        auswahlAus();
      }
    } });
}

async function verschiebenNach(ids, ordner) {
  if (await machen(() => api("/api/dateien", { tat: "verschieben", ids, ordner }))) auswahlAus();
}

function verschiebenFragen(ids) {
  const gleich = new Set(ids.map((id) => datei(id).ordner));
  const hier = gleich.size === 1 ? [...gleich][0] : null;
  const ziele = el("div", { class: "ziele" });
  const gezeigt = new Set();
  const dazu = (id, name, tiefe) => {
    gezeigt.add(id);
    const k = el("button", { type: "button", disabled: id === hier, onclick: () => {
      $("frage").close();
      verschiebenNach(ids, id);
    } }, bild("alle"), el("span", { class: "kurz", text: name + (id === hier ? " (hier)" : "") }));
    k.style.setProperty("--tief-e", tiefe);
    ziele.append(k);
    for (const o of daten.ordner.filter((x) => x.in === id && !gezeigt.has(x.id))
      .sort((a, b) => a.name.localeCompare(b.name, "de"))) dazu(o.id, o.name, tiefe + 1);
  };
  dazu("", "Meine Dateien", 0);
  fragen({ titel: "Wohin verschieben?", inhalt: ziele,
    text: daten.ordner.length ? "" : "Du hast noch keinen Ordner. Lege zuerst einen an." });
}

const adresse = (d, mehr = "") => "/api/datei/" + d.id
  + (d.schutz.stufe === "sauber" ? "" : "?trotzdem=1") + mehr;

const holen = (d) => ladenVon(adresse(d), d.name);

function herunterladen(d) {
  if (d.schutz.stufe === "sauber") {
    holen(d);
    return;
  }
  fragen({ titel: "Trotzdem herunterladen?", ja: "Trotzdem laden", rot: true,
    text: d.schutz.gruende.join(" ") + " Öffne die Datei nur, wenn du sie kennst.",
    tun: () => holen(d) });
}

async function vieleHolen(ids) {
  const alle = ids.map(datei).filter(Boolean);
  const gut = alle.filter((d) => d.schutz.stufe === "sauber");
  for (const d of gut) {
    holen(d);
    await new Promise((fertig) => setTimeout(fertig, 600));
  }
  auswahlAus();
  if (gut.length < alle.length) {
    melden(dateienText(alle.length - gut.length)
      + " nicht geladen, weil Ai-guard zur Vorsicht rät. Öffne sie einzeln.", "");
  }
}

/** Am Handy der kurze Weg in Fotos, Dateien oder eine andere App. */
function appKnopf(d) {
  const probe = new File([""], "probe.txt", { type: "text/plain" });
  if (!navigator.canShare?.({ files: [probe] }) || d.groesse > 60e6
      || d.schutz.stufe !== "sauber") return null;
  let bereit = null;
  const k = knopf("auf", "An App senden", async () => {
    try {
      if (!bereit) {
        k.disabled = true;
        k.lastChild.textContent = "Lädt …";
        const antwort = await fetch(adresse(d));
        if (!antwort.ok) throw new Error();
        const typ = d.mime === "application/octet-stream" ? "" : d.mime;
        bereit = new File([await antwort.blob()], d.name, { type: typ });
      }
      await navigator.share({ files: [bereit] });
      k.lastChild.textContent = "An App senden";
    } catch (fehler) {
      // Nach langem Laden will der Browser einen neuen Tipp auf den Knopf.
      if (fehler.name === "NotAllowedError" && bereit) k.lastChild.textContent = "Jetzt senden";
      else if (fehler.name === "AbortError") k.lastChild.textContent = "An App senden";
      else k.lastChild.textContent = "Senden ging nicht";
    } finally {
      k.disabled = false;
    }
  });
  return k;
}

// -- Eine Datei -----------------------------------------------------------------------------------

function dateiOeffnen(id) {
  const d = datei(id);
  if (!d) return;
  offen = id;
  const sauber = d.schutz.stufe === "sauber";
  const zeigbar = sauber && d.mime !== "application/octet-stream";
  const gross = el("div", { class: "gross" });
  const quelle = "/api/datei/" + id + "?zeigen=1";
  if (zeigbar && d.mime.startsWith("image/")) {
    gross.append(el("img", { src: d.groesse < 15e6 || !d.vorschau ? quelle : "/api/vorschau/" + id,
      alt: d.name, onerror: (e) => e.target.replaceWith(bild(d.art)) }));
  } else if (zeigbar && /^(video|audio)\//.test(d.mime)) {
    gross.append(el(d.mime.slice(0, 5), { src: quelle, controls: true, preload: "metadata",
      playsinline: "", poster: d.vorschau ? "/api/vorschau/" + id : null }));
  } else if (d.vorschau) {
    gross.append(el("img", { src: "/api/vorschau/" + id, alt: "" }));
  } else {
    gross.append(bild(d.art));
  }
  const ordner = d.ordner ? ordnerVon(d.ordner)?.name : "Meine Dateien";
  const bleibt = d.fav ? "immer, weil es ein Favorit ist"
    : d.ende ? "noch " + zahlwort(tageBis(d.ende), "1 Tag", "Tage")
      : "bis der Speicher voll ist";
  const fakten = el("dl", { class: "fakten" });
  for (const [k, w] of [["Größe", groesse(d.groesse)], ["Hochgeladen", tag(d.hoch)],
    ["Ordner", ordner], ["Bleibt", bleibt]]) {
    fakten.append(el("dt", { text: k }), el("dd", { text: w }));
  }
  $("blatt").replaceChildren(
    kopfzeile($("blatt"), d.name, sternKnopf(d)),
    el("div", { class: "innen" }, gross,
      el("div", { class: "taten" }, knopf("runter", "Herunterladen", () => herunterladen(d), "voll"),
        zeigbar && d.mime === "application/pdf" ? el("a", { class: "knopf", href: quelle,
          target: "_blank", rel: "noopener" }, bild("auf"), "Ansehen") : null,
        knopf("link", "Link teilen", () => linkMachen([id])), appKnopf(d)),
      wache(d), linkListe(linksVon(id)),
      helfer(d), fakten,
      el("div", { class: "taten" }, knopf("stift", "Umbenennen", () => umbenennen(d)),
        knopf("verschieben", "Verschieben", () => verschiebenFragen([id])),
        knopf("muell", "Löschen", () => loeschenFragen([id]), "rot"))));
  oeffnen($("blatt"));
  $("blatt").scrollTop = 0;
}

const datum = (iso) => new Date(iso + "T12:00:00").toLocaleDateString("de",
  { day: "numeric", month: "long", year: "numeric" });

/** Was die Pruefung ergab -- und ein Knopf, wenn ClamAV noch fehlt. */
function wache(d) {
  const s = d.schutz;
  const offenGeblieben = s.clamav === "offen";
  const gut = s.stufe === "sauber" && !offenGeblieben;
  const [titel, text] = s.stufe !== "sauber" ? ["Ai-guard rät zur Vorsicht", s.gruende.join(" ")]
    : offenGeblieben ? ["ClamAV hat noch nicht geprüft",
      "Ai-guard hat nichts gefunden. Der Virenscanner war aber nicht erreichbar."]
      : [s.clamav ? "Ai-guard und ClamAV haben nichts gefunden" : "Ai-guard hat nichts gefunden",
        (s.signaturen ? "Virenliste vom " + datum(s.signaturen) + ". " : "")
        + "Ganz neue Viren kennt kein Scanner. Öffne nur, was du kennst."];
  const inhalt = el("div", {}, el("b", { text: titel }), text);
  if (offenGeblieben) {
    const k = knopf("", "Jetzt prüfen", async () => {
      k.disabled = true;
      k.textContent = "Prüft …";
      if (await machen(() => api("/api/pruefen", { id: d.id }))) dateiOeffnen(d.id);
    });
    inhalt.append(k);
  }
  return el("div", { class: "wache" + (gut ? "" : " vorsicht") }, bild(gut ? "schild" : "achtung"),
    inhalt);
}

// -- Links ----------------------------------------------------------------------------------------

const linkAdresse = (l) => location.origin + "/t#" + l.marke;

async function kopieren(text, k) {
  const vorher = k.lastChild.textContent;
  try {
    await navigator.clipboard.writeText(text);
    k.lastChild.textContent = "Kopiert";
  } catch {
    k.lastChild.textContent = "Markier den Link";
  }
  setTimeout(() => { k.lastChild.textContent = vorher; }, 2500);
}

/** Der Link zum Kopieren und Verschicken. */
function linkFeld(l) {
  const adresse = linkAdresse(l);
  const feld = el("input", { value: adresse, readonly: true, "aria-label": "Link",
    onfocus: (e) => e.target.select() });
  const k = knopf("kopieren", "Kopieren", () => kopieren(adresse, k), "voll");
  return el("div", { class: "linkfeld" }, feld, el("div", { class: "taten" }, k,
    navigator.share ? knopf("auf", "Senden", () => navigator.share({ url: adresse })
      .catch(() => {})) : null));
}

function linkListe(links, mitNamen = false) {
  if (!links.length) return null;
  const namen = (l) => l.dateien.map((id) => datei(id)?.name).filter(Boolean).join(", ");
  return el("section", { class: "links" }, el("h2", { text: links.length === 1 ? "Geteilt per Link"
    : "Geteilt per Link (" + links.length + ")" }), ...links.map((l) => el("div", { class: "link" },
    mitNamen ? el("b", { class: "kurz", text: namen(l) }) : null,
    el("p", { class: "leise fein", text: [l.dateien.length > 1 ? dateienText(l.dateien.length) : "",
      "gilt noch " + zahlwort(tageBis(l.bis), "1 Tag", "Tage"),
      l.zahl + " von " + l.hoechstens + " Downloads", l.passwort ? "mit Passwort" : ""]
      .filter(Boolean).join(" · ") }),
    linkFeld(l), knopf("muell", "Link löschen", () => linkLoeschen(l)))));
}

function linkLoeschen(l) {
  const zurueck = offen;
  fragen({ titel: "Link löschen?", text: "Er geht dann sofort nicht mehr. Deine Dateien bleiben.",
    ja: "Link löschen", rot: true, tun: async () => {
      if (await machen(() => api("/api/teilen", { tat: "loeschen", id: l.id }))) {
        if (zurueck && $("blatt").open) dateiOeffnen(zurueck);
        if ($("einstellungen").open) einstellungen();
      }
    } });
}

/** Fragt Dauer, Anzahl und Passwort und zeigt danach den fertigen Link. */
function linkMachen(ids) {
  const geht = ids.filter((id) => datei(id)?.teilbar);
  if (geht.length < ids.length) {
    const grund = "Teilen geht nur mit Dateien, bei denen Ai-guard und ClamAV nichts gefunden haben.";
    fragen({ titel: ids.length === 1 ? "Diese Datei lässt sich nicht teilen"
      : dateienText(ids.length - geht.length) + " nicht teilbar", text: grund });
    return;
  }
  const wahl = (name, stufen, vorgabe) => {
    const feld = el("select", {}, ...stufen.map(([w, text]) => el("option", { value: w, text })));
    feld.value = vorgabe;
    return [el("label", {}, name, feld), feld];
  };
  const [tageFeld, tage] = wahl("Wie lange gilt der Link?",
    [["1", "1 Tag"], ["7", "7 Tage"], ["30", "30 Tage"]], "7");
  const [malFeld, mal] = wahl("Wie oft darf man herunterladen?",
    [["1", "1-mal"], ["5", "5-mal"], ["20", "20-mal"], ["100", "100-mal"]], "20");
  const passwort = el("input", { type: "text", autocomplete: "off", maxlength: "200",
    placeholder: "Ohne Passwort", autocapitalize: "off", spellcheck: "false" });
  const zurueck = offen;
  fragen({
    titel: ids.length === 1 ? "Link für „" + datei(ids[0]).name + "“"
      : "Link für " + dateienText(ids.length),
    text: "Wer den Link hat, kann die " + (ids.length === 1 ? "Datei" : "Dateien")
      + " herunterladen, auch ohne Konto.",
    inhalt: el("div", { class: "felder" }, tageFeld, malFeld,
      el("label", {}, "Passwort (wenn du willst)", passwort)),
    ja: "Link machen",
    tun: async () => {
      const neu = await machen(() => api("/api/teilen", { tat: "neu", ids,
        tage: Number(tage.value), mal: Number(mal.value), passwort: passwort.value }));
      if (!neu) return;
      if (waehlt) auswahlAus();
      if (zurueck) dateiOeffnen(zurueck);
      fragen({ titel: "Dein Link ist fertig", inhalt: linkFeld(neu), zu: "Fertig",
        text: passwort.value ? "Schick das Passwort getrennt vom Link." : "" });
    },
  });
}

/** Eine Reihe von Knoepfen, von denen genau einer gilt. */
function umschalter(name, stufen, jetzt, tun) {
  const reihe = el("div", { class: "schalter" + (stufen.length > 2 ? " drei" : ""), role: "group",
    "aria-label": name });
  for (const [k, text] of stufen) {
    reihe.append(el("button", { type: "button", text, "aria-pressed": String(jetzt === k),
      onclick: (e) => {
        for (const b of reihe.children) b.setAttribute("aria-pressed", String(b === e.target));
        tun(k);
      } }));
  }
  return reihe;
}

/** Aquaticy Standard und Max: zusammenfassen, fragen, Text oeffnen. */
function helfer(d) {
  const ausgabe = el("div", { class: "antwort", "aria-live": "polite" });
  const frage = el("input", { type: "text", placeholder: "Frag etwas zur Datei", maxlength: "300",
    "aria-label": "Frage zur Datei", autocomplete: "off", enterkeyhint: "send" });
  const zeigenAus = () => {
    const alt = antworten.get(d.id + modell);
    ausgabe.replaceChildren(...(alt ? alt.map(block) : []));
  };
  let lauf = 0;
  const holenAntwort = async (text) => {
    const meiner = ++lauf;
    const mit = modell;
    ausgabe.replaceChildren(el("p", { class: "arbeitet",
      text: "Aquaticy " + (mit === "max" ? "Max" : "Standard") + " liest die Datei …" }));
    try {
      const { bloecke } = await api("/api/lesen", { id: d.id, modell: mit, frage: text });
      if (!text) antworten.set(d.id + mit, bloecke);
      if (meiner === lauf) ausgabe.replaceChildren(...bloecke.map(block));
    } catch (fehler) {
      if (meiner === lauf) ausgabe.replaceChildren(el("p", { class: "fehler", text: fehler.message }));
    }
  };
  const schalter = umschalter("Modell", [["standard", "Standard"], ["max", "Max"]], modell, (k) => {
    modell = k;
    lauf++;
    merken("modell", k);
    zeigenAus();
  });
  zeigenAus();
  return el("section", { class: "helfer" },
    el("h2", { text: "Worum geht es?" }), schalter,
    el("div", { class: "taten" }, knopf("", "Zusammenfassen", () => holenAntwort(""), "voll"),
      knopf("buch", "Text öffnen", () => textOeffnen(d))),
    el("form", { class: "fragen", onsubmit: (e) => {
      e.preventDefault();
      if (frage.value.trim()) holenAntwort(frage.value.trim());
    } }, frage, el("button", { type: "submit", class: "knopf", "aria-label": "Fragen" }, bild("senden"))),
    ausgabe,
    el("p", { class: "leise fein", text: "Standard und Max sind keine Sprachmodelle. Sie wählen Sätze aus deiner Datei aus. Max liest gründlicher." }));
}

function block(b) {
  const teil = (...inhalt) => el("section", {}, b.titel ? el("h3", { text: b.titel }) : null, ...inhalt);
  if (b.art === "satz") return el("p", { class: "satz", text: b.text });
  if (b.art === "saetze") {
    return teil(...b.saetze.map((s) => el("p", { class: "zeile" }, s.text,
      s.wo ? el("span", { class: "wo", text: s.wo }) : null)));
  }
  if (b.art === "liste") return teil(el("ul", {}, ...b.punkte.map((p) => el("li", { text: p }))));
  if (b.art === "worte") {
    return teil(el("div", { class: "worte" }, ...b.worte.map((w) => el("span", { text: w }))));
  }
  if (b.art === "fakten" || b.art === "paare") {
    const paare = b.fakten || b.paare;
    return teil(el("dl", { class: b.art }, ...paare.flatMap(([k, w]) => [el("dt", { text: k }),
      el("dd", { text: w })])));
  }
  if (b.art === "tabelle") {
    const [kopf = [], ...zeilen] = b.zeilen;
    return teil(el("div", { class: "rollen", tabindex: "0" }, el("table", {},
      el("thead", {}, el("tr", {}, ...kopf.map((z) => el("th", { text: String(z) })))),
      el("tbody", {}, ...zeilen.map((r) => el("tr", {}, ...r.map((z) => el("td", { text: String(z) }))))))));
  }
  return el("p", { class: "hinweis", text: b.text || "" });
}

async function textOeffnen(d) {
  const inhalt = el("div", { class: "innen" }, el("p", { class: "arbeitet", text: "Öffnet die Datei …" }));
  $("lesen").replaceChildren(kopfzeile($("lesen"), d.name), inhalt);
  oeffnen($("lesen"));
  try {
    const { abschnitte, bloecke, hinweis } = await api("/api/lesen", { id: d.id, was: "text" });
    if (bloecke) inhalt.replaceChildren(...bloecke.map(block));
    else {
      inhalt.replaceChildren(el("div", { class: "lesetext" }, ...abschnitte.map((a) => el("section", {},
        a.titel ? el("h3", { text: a.titel }) : null, el("p", { text: a.text }))),
      abschnitte.length ? null : el("p", { class: "hinweis", text: "In der Datei steht kein Text." }),
      hinweis ? el("p", { class: "hinweis", text: hinweis }) : null));
    }
  } catch (fehler) {
    inhalt.replaceChildren(el("p", { class: "fehler", text: fehler.message }));
  }
}

// -- Hochladen ------------------------------------------------------------------------------------

const warteschlange = [];
let aktiv = 0;

function waehlen() {
  $("wahl").value = "";
  $("wahl").click();
}

function hochladen(dateien) {
  const ordner = imOrdner();
  for (const f of dateien) {
    const u = { f, ordner, stand: "wartet", fertig: 0, abbruch: new AbortController(), zeile: null };
    uploadZeile(u);
    warteschlange.push(u);
  }
  weiter();
}

function weiter() {
  while (aktiv < 2) {
    const u = warteschlange.find((x) => x.stand === "wartet");
    if (!u) break;
    aktiv++;
    u.stand = "laeuft";
    einerHoch(u).finally(() => {
      aktiv--;
      weiter();
      if (!aktiv || Date.now() - zuletzt > 3000) laden().catch(() => {});
      if (!aktiv && warteschlange.every((x) => x.stand === "gut")) {
        const stand = warteschlange.length;
        setTimeout(() => {
          if (!aktiv && warteschlange.length === stand) uploadsWeg();
        }, 9000);
      }
    });
  }
  uploadTitel();
}

function uploadsWeg() {
  warteschlange.length = 0;
  $("laeuft").replaceChildren();
  $("laeuft").hidden = true;
}

function uploadTitel() {
  const offene = warteschlange.filter((u) => u.stand === "wartet" || u.stand === "laeuft").length;
  const feld = $("laeuft");
  if (!feld.firstChild) {
    feld.append(el("header", {}, el("h2"), rund("zu", "Fenster schließen", () => {
      if (warteschlange.some((u) => u.stand === "wartet" || u.stand === "laeuft")) {
        feld.querySelector("ul").hidden = !feld.querySelector("ul").hidden;
        return;
      }
      uploadsWeg();
    })), el("ul"));
  }
  feld.hidden = !warteschlange.length;
  const fertige = warteschlange.filter((u) => u.stand === "gut").length;
  feld.querySelector("h2").textContent = offene ? "Lädt " + dateienText(offene) + " hoch"
    : fertige ? dateienText(fertige) + " hochgeladen" : "Nicht hochgeladen";
}

function uploadZeile(u) {
  uploadTitel();
  u.text = el("small", { text: "Wartet" });
  u.balken = el("i");
  u.knopf = rund("zu", "Abbrechen: " + u.f.name, () => {
    if (u.stand === "wartet") uploadEnde(u, "schlecht", "Abgebrochen");
    else u.abbruch.abort();
    uploadTitel();
  });
  u.zeile = el("li", {}, el("div", { class: "angaben" }, el("b", { class: "kurz", text: u.f.name }),
    u.text, el("span", { class: "balken" }, u.balken)), u.knopf);
  $("laeuft").hidden = false;
  $("laeuft").querySelector("ul").append(u.zeile);
}

function uploadEnde(u, stand, text) {
  u.stand = stand;
  u.zeile.className = stand;
  u.text.textContent = text;
  u.balken.parentNode.hidden = true;
  u.knopf.hidden = true;
}

/** Ein Teil mit Fortschritt. Bei schwachem Netz bis zu vier Versuche. */
async function teilHoch(u, marke, n, stueck) {
  for (let versuch = 0; ; versuch++) {
    if (u.abbruch.signal.aborted) throw new DOMException("", "AbortError");
    let zuvor = 0;
    const ergebnis = await new Promise((fertig, ab) => {
      const x = new XMLHttpRequest();
      const stopp = () => x.abort();
      u.abbruch.signal.addEventListener("abort", stopp, { once: true });
      x.open("PUT", "/api/hochladen/teil?n=" + n);
      x.setRequestHeader("X-Drive", "1");
      x.setRequestHeader("X-Marke", marke);
      x.setRequestHeader("Content-Type", "application/octet-stream");
      x.timeout = 180000;
      x.upload.onprogress = (e) => {
        u.fertig += Math.min(e.loaded, stueck.size) - zuvor;
        zuvor = Math.min(e.loaded, stueck.size);
        fortschritt(u);
      };
      x.onload = () => fertig({ status: x.status, text: x.responseText });
      x.onerror = x.ontimeout = () => fertig({ status: 0, text: "" });
      x.onabort = () => ab(new DOMException("", "AbortError"));
      x.onloadend = () => u.abbruch.signal.removeEventListener("abort", stopp);
      x.send(stueck);
    });
    if (ergebnis.status === 200) {
      u.fertig += stueck.size - zuvor;
      fortschritt(u);
      return;
    }
    u.fertig -= zuvor;
    let grund = "";
    try { grund = JSON.parse(ergebnis.text).fehler; } catch { /* keine Antwort aus der App */ }
    const klar = ergebnis.status >= 400 && ergebnis.status < 500 && ergebnis.status !== 429;
    if (klar || versuch >= 3) {
      throw new Error(grund || "Die Verbindung ist abgebrochen. Versuch es noch einmal.");
    }
    await new Promise((f) => setTimeout(f, 1000 * 2 ** versuch));
  }
}

function fortschritt(u) {
  const anteil = Math.min(1, u.fertig / u.f.size);
  u.balken.style.setProperty("--anteil", anteil.toFixed(3));
  u.text.textContent = anteil < 1 ? Math.floor(anteil * 100) + " % von " + groesse(u.f.size)
    : "Prüft auf Viren …";
}

async function einerHoch(u) {
  let marke = "";
  try {
    if (!u.f.size) throw new Error("Die Datei ist leer.");
    if (daten && u.f.size > daten.max_datei) {
      throw new Error("Zu groß. Möglich sind höchstens " + groesse(daten.max_datei) + ".");
    }
    u.text.textContent = "Beginnt …";
    const start = await api("/api/hochladen/start",
      { name: u.f.name, groesse: u.f.size, ordner: u.ordner });
    marke = start.marke;
    const kleines = kleinesBild(u.f).catch(() => "");
    let naechster = 0;
    const arbeiter = async () => {
      while (naechster < start.teile) {
        const n = naechster++;
        await teilHoch(u, marke, n, u.f.slice(n * start.teil, (n + 1) * start.teil));
      }
    };
    await Promise.all([arbeiter(), arbeiter(), arbeiter()]);
    u.text.textContent = "Prüft auf Viren …";
    u.knopf.hidden = true;
    const ende = await fertigMelden(marke, await kleines);
    marke = "";
    const weg = ende.geloescht.length;
    uploadEnde(u, "gut", weg ? "Fertig. Platz gemacht: " + dateienText(weg) + " gelöscht"
      : "Fertig und geprüft");
  } catch (fehler) {
    const selbst = fehler.name === "AbortError";
    u.abbruch.abort();
    uploadEnde(u, "schlecht", selbst ? "Abgebrochen" : fehler.message);
    if (marke && fehler.status !== 422) api("/api/hochladen/abbruch", { marke }).catch(() => {});
  }
}

/** Der letzte Schritt darf wiederholt werden: Drive erkennt eine schon fertige Datei. */
async function fertigMelden(marke, kleines) {
  for (let versuch = 0; ; versuch++) {
    try {
      return await api("/api/hochladen/fertig", { marke, bild: kleines });
    } catch (fehler) {
      if ((fehler.status && fehler.status < 500) || fehler.status === 507
        || fehler instanceof Abgemeldet || versuch >= 2) throw fehler;
      await new Promise((f) => setTimeout(f, 1500 * (versuch + 1)));
    }
  }
}

/** Das kleine Vorschaubild rechnet das Geraet selbst (Bild oder ein Standbild aus dem Video). */
async function kleinesBild(f) {
  const video = f.type.startsWith("video/");
  if (!video && !f.type.startsWith("image/")) return "";
  if (f.type === "image/svg+xml") return "";
  const url = URL.createObjectURL(f);
  try {
    const quelle = await Promise.race([
      video ? standbild(url) : bildLaden(url),
      new Promise((_, ab) => setTimeout(() => ab(new Error("zu langsam")), 15000)),
    ]);
    const b = quelle.videoWidth || quelle.naturalWidth;
    const h = quelle.videoHeight || quelle.naturalHeight;
    if (!b || !h) return "";
    for (const [kante, guete] of [[520, 0.76], [420, 0.66], [320, 0.55]]) {
      const mal = Math.min(1, kante / Math.max(b, h));
      const flaeche = el("canvas", { width: Math.max(1, Math.round(b * mal)),
        height: Math.max(1, Math.round(h * mal)) });
      const stift = flaeche.getContext("2d");
      stift.fillStyle = "#fff";
      stift.fillRect(0, 0, flaeche.width, flaeche.height);
      stift.drawImage(quelle, 0, 0, flaeche.width, flaeche.height);
      const roh = flaeche.toDataURL("image/jpeg", guete).split(",")[1];
      if (roh && roh.length * 0.75 < 88000) return roh;
    }
    return "";
  } finally {
    URL.revokeObjectURL(url);
  }
}

async function bildLaden(url) {
  const b = new Image();
  b.src = url;
  await b.decode();
  return b;
}

function standbild(url) {
  return new Promise((fertig, ab) => {
    const v = el("video", { muted: true, playsinline: "", preload: "auto" });
    v.onerror = () => ab(new Error("kein Standbild"));
    v.onloadeddata = () => { v.currentTime = Math.min(1, (v.duration || 0) / 4); };
    v.onseeked = () => fertig(v);
    v.src = url;
  });
}

// -- Einstellungen --------------------------------------------------------------------------------

const fristText = (t) => (t === 0 ? "Nie nach Zeit" : t === 365 ? "Nach 1 Jahr"
  : "Nach " + t + " Tagen");

function einstellungen() {
  const { belegt, grenze, schwelle } = daten.speicher;
  const streifen = el("div", { class: "streifen", role: "img",
    "aria-label": groesse(belegt) + " von " + groesse(grenze) + " belegt" });
  const legende = el("dl", { class: "fakten" });
  for (const [art, name] of ARTEN) {
    const summe = daten.dateien.filter((d) => d.art === art).reduce((s, d) => s + d.groesse, 0);
    if (!summe) continue;
    const stueck = el("i");
    stueck.style.setProperty("--breite", (summe / grenze) * 100 + "%");
    stueck.style.setProperty("--farbe", FARBEN[art]);
    streifen.append(stueck);
    legende.append(el("dt", { text: name }), el("dd", { text: groesse(summe) }));
  }
  const frist = el("select", { onchange: () => machen(
    () => api("/api/frist", { tage: Number(frist.value) })).then((ok) => {
    if (ok) $("frist-ok").textContent = "Gespeichert. Die Frist beginnt für jede Datei beim Hochladen.";
  }) }, ...daten.fristen.map((t) => el("option", { value: String(t), text: fristText(t) })));
  frist.value = String(daten.tage);
  const alt = el("input", { type: "password", autocomplete: "current-password", required: true });
  const neu = el("input", { type: "password", autocomplete: "new-password", required: true });
  const stand = el("p", { class: "leise", role: "status" });
  const passwort = el("form", { class: "block", onsubmit: async (e) => {
    e.preventDefault();
    stand.className = "leise";
    try {
      await api("/api/passwort", { alt: alt.value, neu: neu.value });
      alt.value = neu.value = "";
      stand.textContent = "Gespeichert. Alle anderen Geräte sind jetzt abgemeldet.";
    } catch (fehler) {
      stand.className = "fehler";
      stand.textContent = fehler.message;
    }
  } }, el("h2", { text: "Passwort ändern" }), el("label", {}, "Jetziges Passwort", alt),
  el("label", {}, "Neues Passwort (mindestens 10 Zeichen)", neu),
  el("button", { class: "knopf", type: "submit", text: "Passwort speichern" }), stand);
  const abmelden = async (ueberall) => {
    try {
      await api("/api/abmelden", { ueberall });
      schliessen();
      antworten.clear();
      torZeigen("anmelden");
    } catch (fehler) {
      stand.className = "fehler";
      stand.textContent = fehler.message;
    }
  };
  const app = matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  $("einstellungen").replaceChildren(kopfzeile($("einstellungen"), "Einstellungen"),
    el("div", { class: "innen" },
      el("div", { class: "block" }, el("h2", { text: "Speicher" }), streifen,
        el("p", { text: groesse(belegt) + " von " + groesse(grenze) + " belegt" }), legende,
        el("p", { class: "leise", text: "Ab " + Math.round(schwelle * 100)
          + " % löscht Drive deine ältesten Dateien. Dateien mit Stern bleiben immer da." })),
      daten.links.length ? el("div", { class: "block" }, linkListe(daten.links, true)) : null,
      el("div", { class: "block" }, el("h2", { text: "Dateien automatisch löschen" }),
        el("label", {}, "Wann?", frist),
        el("p", { class: "leise", id: "frist-ok", role: "status",
          text: "Gilt für alle Dateien ohne Stern." })),
      el("div", { class: "block" }, el("h2", { text: "Aussehen" }),
        umschalter("Aussehen", [["auto", "Automatisch"], ["hell", "Hell"], ["schwarz", "Schwarz"]],
          merken("farbe") || "auto", (k) => {
            merken("farbe", k);
            window.dispatchEvent(new CustomEvent("drive-farbe", { detail: k }));
          }),
        el("p", { class: "leise", text: "Automatisch richtet sich nach deinem Gerät." })),
      daten.protokoll.length ? el("div", { class: "block" }, el("h2", { text: "Zuletzt automatisch gelöscht" }),
        el("ul", { class: "protokoll" }, ...daten.protokoll.slice(0, 8).map((p) => el("li", {}, p.name,
          el("small", { text: tag(p.wann) + { voll: ", weil dein Speicher voll war",
            virus: ", weil ein Schadprogramm darin war" }[p.grund] || ", weil die Frist um war" }))))) : null,
      app ? null : el("div", { class: "block" }, el("h2", { text: "Als App" }),
        el("p", { class: "leise", text: "iPhone und iPad: Tippe auf Teilen, dann auf „Zum Home-Bildschirm“. Android: Öffne das Menü und tippe auf „App installieren“." })),
      passwort,
      el("div", { class: "block" }, el("h2", { text: "Angemeldet als " + daten.name }),
        el("div", { class: "taten" }, knopf("", "Abmelden", () => abmelden(false)),
          knopf("", "Auf allen Geräten abmelden", () => abmelden(true)),
          knopf("", "Konto löschen", kontoLoeschen, "rot"))),
      el("p", { class: "leise", text: "Aquaticy Drive " + VERSION })));
  oeffnen($("einstellungen"));
}

function kontoLoeschen() {
  const passwort = el("input", { type: "password", autocomplete: "current-password",
    required: true });
  const fehler = el("p", { class: "fehler", role: "alert" });
  const senden = el("button", { class: "knopf rot", type: "submit", text: "Alles löschen" });
  const fenster = $("frage");
  fenster.replaceChildren(el("form", { onsubmit: async (e) => {
    e.preventDefault();
    senden.disabled = true;
    try {
      await api("/api/konto/loeschen", { passwort: passwort.value });
      fenster.close();
      schliessen();
      antworten.clear();
      torZeigen("neu");
    } catch (grund) {
      fehler.textContent = grund.message;
      senden.disabled = false;
    }
  } }, el("h2", { text: "Konto löschen?" }), el("p", { class: "leise",
    text: "Alle deine Dateien, Ordner und Links sind dann weg, auch Favoriten. Das lässt sich nicht zurücknehmen." }),
  el("label", {}, "Dein Passwort", passwort), fehler, el("div", { class: "reihe" },
    knopf("", "Abbrechen", () => fenster.close()), senden)));
  oeffnen(fenster);
}

// -- Start ----------------------------------------------------------------------------------------

for (const k of document.querySelectorAll(".hochladen")) k.addEventListener("click", waehlen);
$("wahl").addEventListener("change", () => hochladen([...$("wahl").files]));
$("pegel").addEventListener("click", einstellungen);
$("zu-einstellungen").addEventListener("click", einstellungen);
$("neuer-ordner").addEventListener("click", ordnerNeu);
$("auswaehlen").addEventListener("click", () => {
  if (waehlt) auswahlAus();
  else {
    waehlt = true;
    zeigen();
  }
});
$("ansicht").addEventListener("click", () => {
  ansicht = ansicht === "liste" ? "kacheln" : "liste";
  merken("ansicht", ansicht);
  zeigen();
});
$("sortieren").addEventListener("change", (e) => {
  sortierung = e.target.value;
  merken("sortierung", sortierung);
  zeigen();
});
$("suche").addEventListener("input", zeigen);
for (const a of document.querySelectorAll(".marke")) {
  a.addEventListener("click", () => {
    $("suche").value = "";
    laden().catch((f) => melden(f.message));
  });
}
window.addEventListener("hashchange", () => {
  $("suche").value = "";
  waehlt = false;
  gewaehlt.clear();
  zeigen();
  window.scrollTo(0, 0);
});

const vonAussen = (e) => daten && e.dataTransfer?.types.includes("Files")
  && !document.querySelector("dialog[open]");
window.addEventListener("dragover", (e) => {
  if (e.dataTransfer?.types.includes("Files")) e.preventDefault();
  if (vonAussen(e)) $("ablegen").hidden = false;
});
window.addEventListener("dragleave", (e) => {
  if (!e.relatedTarget) $("ablegen").hidden = true;
});
window.addEventListener("drop", (e) => {
  $("ablegen").hidden = true;
  if (!e.dataTransfer?.types.includes("Files")) return;
  e.preventDefault();
  if (!vonAussen(e)) return;
  const stuecke = [...e.dataTransfer.items].filter((i) => i.kind === "file");
  const ordner = stuecke.filter((i) => i.webkitGetAsEntry?.()?.isDirectory);
  if (ordner.length) melden("Ganze Ordner gehen nicht. Zieh die Dateien darin hierher.");
  hochladen(stuecke.filter((i) => !ordner.includes(i)).map((i) => i.getAsFile()).filter(Boolean));
});

window.addEventListener("beforeunload", (e) => {
  if (aktiv) e.preventDefault();
});

// Was ein anderes Geraet hochlaedt, soll hier von selbst auftauchen -- aber nur, solange jemand
// die Seite wirklich benutzt. Von selbst schaut die App nur in den Zwischenspeicher von Vercel:
// Der ist kostenlos und hoechstens eine Minute alt.
const nachsehen = (abstand, still) => {
  if (!daten || document.hidden || aktiv || waehlt || Date.now() - zuletzt < abstand
    || document.querySelector("dialog[open]")) return;
  laden(still ? "/api/liste?still=" + daten.nr : undefined).catch(() => {});
};
for (const art of ["pointerdown", "keydown", "scroll"]) {
  window.addEventListener(art, () => { beruehrt = Date.now(); }, { passive: true });
}
document.addEventListener("visibilitychange", () => {
  beruehrt = Date.now();
  nachsehen(3000);
});
setInterval(() => { if (Date.now() - beruehrt < 150000) nachsehen(40000, true); }, 45000);

async function anfangen() {
  try {
    await laden();
  } catch (fehler) {
    torZeigen("anmelden");
    if (fehler.status !== 401) $("tor-fehler").textContent = fehler.message;
  }
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
anfangen();
