// Hell oder Schwarz, noch bevor die Seite erscheint -- sonst blitzt sie erst weiss auf.
// Gewaehlt wird in den Einstellungen; "auto" richtet sich nach dem Geraet.
(() => {
  const dunkel = matchMedia("(prefers-color-scheme: dark)");
  const wahl = () => {
    try { return localStorage.getItem("drive-farbe") || "auto"; } catch { return "auto"; }
  };
  const setzen = (w = wahl()) => {
    const schwarz = w === "schwarz" || (w !== "hell" && dunkel.matches);
    document.documentElement.dataset.farbe = schwarz ? "schwarz" : "hell";
    document.querySelector("meta[name=theme-color]").content = schwarz ? "#000000" : "#f3f7fa";
  };
  dunkel.addEventListener("change", () => setzen());
  addEventListener("storage", () => setzen());
  addEventListener("drive-farbe", (e) => setzen(e.detail));
  setzen();
})();
