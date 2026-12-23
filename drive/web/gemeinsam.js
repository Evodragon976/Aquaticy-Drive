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

/** Fragt den Server. Fehler kommen als Error mit einer Meldung zum Anzeigen und dem Status. */
export async function rufen(pfad, koerper) {
  let antwort;
  try {
    antwort = await fetch(pfad, koerper === undefined ? {} : {
      method: "POST", headers: { "X-Drive": "1", "Content-Type": "application/json" },
      body: JSON.stringify(koerper),
    });
  } catch {
    throw new Error("Keine Verbindung. Prüf dein Internet und versuch es noch einmal.");
  }
  const ergebnis = await antwort.json().catch(() => ({}));
  if (!antwort.ok) {
    const fehler = new Error(ergebnis.fehler || "Das hat nicht geklappt. Versuch es noch einmal.");
    fehler.status = antwort.status;
    throw fehler;
  }
  return ergebnis;
}

/** Startet einen Download, ohne die Seite zu verlassen. */
export function ladenVon(adresse, name) {
  const a = el("a", { href: adresse, download: name });
  document.body.append(a);
  a.click();
  a.remove();
}
