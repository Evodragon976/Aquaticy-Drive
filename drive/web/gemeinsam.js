// Was die App und die Seite fuer geteilte Dateien gemeinsam brauchen. Texte kommen nur als Text
// auf die Seite (nie als HTML), damit ein Dateiname oder ein Dokument hier nichts ausfuehren kann.

export const SVG = "http://www.w3.org/2000/svg";
export const $ = (id) => document.getElementById(id);

export function merken(name, wert) {
  try {
    if (wert === undefined) return localStorage.getItem("drive-" + name);
    localStorage.setItem("drive-" + name, wert);
  } catch { /* privates Fenster: dann ohne Merken */ }
  return null;
}

export function el(name, eigenschaften = {}, ...kinder) {
  const knoten = document.createElement(name);
  for (const [k, w] of Object.entries(eigenschaften)) {
    if (w === undefined || w === null || w === false) continue;
    if (k === "text") knoten.textContent = w;
    else if (k === "class") knoten.className = w;
    else if (k.startsWith("on")) knoten.addEventListener(k.slice(2), w);
    else if (k in knoten && typeof w !== "string") knoten[k] = w;
    else knoten.setAttribute(k, w === true ? "" : w);
  }
  knoten.append(...kinder.flat().filter((k) => k !== null && k !== undefined && k !== false));
  return knoten;
}

export function bild(name) {
  const svg = document.createElementNS(SVG, "svg");
  const nutzen = document.createElementNS(SVG, "use");
  nutzen.setAttribute("href", "#i-" + name);
  svg.setAttribute("aria-hidden", "true");
  svg.append(nutzen);
  return svg;
}

export const knopf = (symbol, text, tun, klasse = "") =>
  el("button", { type: "button", class: "knopf " + klasse, onclick: tun },
    symbol && bild(symbol), text);
export const rund = (symbol, text, tun) =>
  el("button", { type: "button", class: "rund", "aria-label": text, title: text, onclick: tun },
    bild(symbol));

export function groesse(n) {
  if (n < 1000) return n + " Byte";
  if (n < 1e6) {
    return (n / 1e3).toLocaleString("de", { maximumFractionDigits: n < 1e4 ? 1 : 0 }) + " KB";
  }
  if (n < 1e9) return (n / 1e6).toLocaleString("de", { maximumFractionDigits: n < 1e7 ? 1 : 0 })
    + " MB";
  return (n / 1e9).toLocaleString("de", { maximumFractionDigits: 2 }) + " GB";
}

export function tag(zeit) {
  const d = new Date(zeit * 1000);
  const heute = new Date();
  const mitternacht = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate());
  const vor = Math.round((mitternacht(heute) - mitternacht(d)) / 864e5);
  if (vor === 0) return "heute, " + d.toLocaleTimeString("de", { hour: "2-digit", minute: "2-digit" });
  if (vor === 1) return "gestern";
  const jahr = d.getFullYear() === heute.getFullYear() ? undefined : "numeric";
  return d.toLocaleDateString("de", { day: "numeric", month: "short", year: jahr });
}

export const zahlwort = (n, eins, viele) => (n === 1 ? eins : n.toLocaleString("de") + " " + viele);
export const dateienText = (n) => zahlwort(n, "1 Datei", "Dateien");
export const tageBis = (ende) => Math.max(0, Math.ceil((ende - Date.now() / 1000) / 86400));

/** Fragt den Server. Fehler kommen als Error mit einer Meldung zum Anzeigen und dem Status.
    `lies` holt den Inhalt aus der Antwort. */
export async function anfragen(pfad, wahl, lies) {
  let antwort;
  let ergebnis;
  try {
    antwort = await fetch(pfad, wahl);
    ergebnis = antwort.ok ? await lies(antwort) : await antwort.json().catch(() => ({}));
  } catch {
    throw new Error("Keine Verbindung. Prüf dein Internet und versuch es noch einmal.");
  }
  if (antwort.ok) return ergebnis;
  const fehler = new Error(ergebnis.fehler || "Das hat nicht geklappt. Versuch es noch einmal.");
  fehler.status = antwort.status;
  throw fehler;
}

export const rufen = (pfad, koerper) => anfragen(pfad, koerper === undefined ? {} : {
  method: "POST", headers: { "X-Drive": "1", "Content-Type": "application/json" },
  body: JSON.stringify(koerper),
}, (antwort) => antwort.json().catch(() => ({})));

/** Startet einen Download, ohne die Seite zu verlassen. */
export function ladenVon(adresse, name) {
  const a = el("a", { href: adresse, download: name });
  document.body.append(a);
  a.click();
  a.remove();
}

// -- Video und Ton --------------------------------------------------------------------------------

/** Zwei Teile (ablage.py). An dieser Grenze holt der Server keinen doppelt aus dem Speicher. */
const STUECK = 8 * 1024 * 1024;
/** Adresse aufgebraucht oder abgelaufen. */
const VERBRAUCHT = [410, 404];
let ganzDa = "";
let laedt = null;

/** Bricht das Laden ab und gibt den Arbeitsspeicher wieder frei. */
export function loslassen() {
  laedt?.abort();
  URL.revokeObjectURL(ganzDa);
  laedt = null;
  ganzDa = "";
}

/** Laedt die ganze Datei, Stueck fuer Stueck. Reisst die Verbindung ab, geht es dort weiter. Und wer
    das Fenster schliesst, hat hoechstens ein Stueck umsonst bestellt. */
async function ganzLaden(weg, ganz, signal, stand, erneuern) {
  const teile = [];
  let typ = "";
  let da = 0;
  let versuch = 0;
  let erneuert = -1;
  while (da < ganz) {
    const bis = Math.min((Math.floor(da / STUECK) + 1) * STUECK, ganz) - 1;
    try {
      await anfragen(weg, { signal, headers: { Range: `bytes=${da}-${bis}` } }, async (antwort) => {
        typ = antwort.headers.get("Content-Type");
        const leser = antwort.body.getReader();
        for (let t = await leser.read(); !t.done; t = await leser.read()) {
          teile.push(t.value);
          da += t.value.length;
          versuch = 0;
          stand.textContent = "Lädt … " + Math.floor((da / ganz) * 100) + " %";
        }
        if (da <= bis) throw new Error("Das war noch nicht alles.");
      });
    } catch (fehler) {
      if (erneuern && VERBRAUCHT.includes(fehler.status) && erneuert !== da) {
        erneuert = da;
        weg = await erneuern();
      } else if (fehler.status || signal.aborted || ++versuch > 3) {
        throw fehler;
      } else {
        await new Promise((f) => { setTimeout(f, 1000 * versuch); });
      }
    }
  }
  return URL.createObjectURL(new Blob(teile, { type: typ }));
}

/** Returns: eine Adresse, die geht. Eine neue zaehlt als Abruf. Darum gibt es sie nur, wenn die alte
    wirklich nichts mehr hergibt. */
export async function gehtNoch(weg, erneuern) {
  try {
    await anfragen(weg, { headers: { Range: "bytes=0-0" } }, (antwort) => antwort.arrayBuffer());
    return weg;
  } catch (fehler) {
    if (!erneuern || !VERBRAUCHT.includes(fehler.status)) throw fehler;
    return erneuern();
  }
}

/** Spielt eine Datei ab: `feld` zeigt erst den Fortschritt, dann den Spieler. Geht es nicht, sagt
    `kaputt` warum. Ohne Grund kennt der Browser das Format nicht. `erneuern` holt eine neue Adresse.

    Vercel merkt nicht, wenn ein Browser mitten in der Datei abbricht, und liefert ins Leere weiter.
    Chrome und Firefox bekommen darum nur kleine Happen (app.py). Safari und jeder Browser auf dem
    iPhone bestellen aber nach jedem Sprung alles bis zum Ende. Dort laedt die Datei einmal ganz,
    und danach kostet Springen nichts mehr. Kleine Dateien ueberall genauso. */
export async function abspielen(feld, { art, weg, groesse: ganz, poster, kaputt, erneuern }) {
  const stand = el("p", { class: "arbeitet", text: "Lädt …" });
  feld.replaceChildren(stand);
  loslassen();
  const stroemt = ganz > STUECK && !navigator.vendor.startsWith("Apple");
  if (!stroemt) {
    laedt = new AbortController();
    weg = await ganzLaden(weg, ganz, laedt.signal, stand, erneuern);
    ganzDa = weg;
  }
  if (!feld.isConnected) return; // Inzwischen ist etwas anderes offen. Sonst spielte es unsichtbar.
  const spieler = el(art, { src: weg, controls: true, playsinline: "", preload: "metadata", poster });
  const los = () => spieler.play().catch(() => {}); // Manche Browser wollen noch einen Tipp.
  let lief = false;
  let neu = false;
  let zuletzt = -Infinity;
  spieler.addEventListener("loadedmetadata", () => { lief = true; });
  spieler.addEventListener("error", async () => {
    const [stelle, spielte] = [spieler.currentTime, !spieler.paused];
    // War nur die Verbindung weg, geht es mit derselben Adresse weiter -- aber nicht immer wieder.
    // Eine beschaedigte Stelle (3) bleibt beschaedigt.
    const nochmal = lief && spieler.error?.code !== 3 && performance.now() - zuletzt > 60_000;
    // Geht auch eine neue Adresse nicht, hilft keine weitere.
    const darf = lief || !neu;
    lief = false;
    zuletzt = performance.now();
    let gute = "";
    let grund = null;
    try {
      if (stroemt) gute = await gehtNoch(weg, darf && erneuern);
    } catch (fehler) {
      grund = fehler;
    }
    if (!spieler.isConnected) return;
    neu = gute !== weg;
    if (!gute || !(neu || nochmal)) {
      kaputt(grund);
      return;
    }
    weg = gute;
    spieler.src = weg;
    spieler.currentTime = stelle;
    if (spielte) los();
  });
  feld.replaceChildren(spieler);
  los();
}

// -- Fenster --------------------------------------------------------------------------------------

/** Rueckfragen und die Anmeldung. Sie stehen nicht im Verlauf des Browsers. */
const klein = (fenster) => fenster.classList.contains("frage");

/** Oeffnet ein Fenster. Zurueck am Handy schliesst es, statt die Seite zu verlassen. */
export function oeffnen(fenster) {
  if (fenster.open) return;
  fenster.showModal();
  if (!klein(fenster)) history.pushState({ fenster: fenster.id }, "");
}

export function fensterZu(fenster) {
  if (!klein(fenster) && history.state?.fenster === fenster.id) history.back();
  fenster.close();
}

/** Schliesst alles, was offen ist. */
export function schliessen() {
  const auf = [...document.querySelectorAll("dialog[open]")];
  if (!auf.length) return;
  if (!auf.every(klein) && history.state?.fenster) history.back();
  for (const d of auf) d.close();
}

export const kopfzeile = (fenster, titel, ...mehr) => el("header", {},
  el("h2", { class: "kurz", text: titel }), ...mehr,
  rund("zu", "Schließen", () => fensterZu(fenster)));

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

// -- Anmelden: dieselbe Karte in der App und auf der Seite fuer geteilte Dateien ------------------

/** Stellt die Karte um. art: "anmelden" oder "neu" (Konto anlegen). */
export function torStellen(art) {
  const neu = art === "neu";
  const karte = $("tor-form");
  karte.dataset.art = art;
  $("tor-titel").textContent = neu ? "Konto anlegen" : karte.dataset.titel;
  $("tor-text").textContent = neu
    ? "Kostenlos und ohne E-Mail-Adresse. Nur du siehst deine Dateien." : karte.dataset.text;
  $("tor-knopf").textContent = neu ? "Konto anlegen" : "Anmelden";
  $("tor-hinweis").hidden = !neu;
  $("tor-frage").textContent = neu ? "Du hast schon ein Konto?" : "Noch kein Konto?";
  $("tor-wechsel").textContent = neu ? "Anmelden" : "Konto anlegen";
  $("tor-passwort").value = "";
  $("tor-passwort").autocomplete = neu ? "new-password" : "current-password";
  $("tor-fehler").textContent = "";
}

/** Verbindet die Knoepfe der Karte. `danach` laeuft, sobald man angemeldet ist. */
export function torVerbinden(danach) {
  const { name, passwort } = $("tor-form").elements;
  $("tor-wechsel").addEventListener("click", () => {
    torStellen($("tor-form").dataset.art === "neu" ? "anmelden" : "neu");
    name.focus();
  });
  $("tor-zeigen").addEventListener("click", () => {
    const sichtbar = passwort.type === "password";
    passwort.type = sichtbar ? "text" : "password";
    $("tor-zeigen").textContent = sichtbar ? "Verbergen" : "Anzeigen";
    $("tor-zeigen").setAttribute("aria-pressed", String(sichtbar));
  });
  $("tor-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("tor-knopf").disabled = true;
    $("tor-fehler").textContent = "";
    try {
      await rufen($("tor-form").dataset.art === "neu" ? "/api/registrieren" : "/api/anmelden",
        { name: name.value, passwort: passwort.value });
      passwort.value = "";
      await danach();
    } catch (fehler) {
      $("tor-fehler").textContent = fehler.message;
    } finally {
      $("tor-knopf").disabled = false;
    }
  });
}
