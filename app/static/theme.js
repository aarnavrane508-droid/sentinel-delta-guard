// Set the theme before first paint (no flash). Kept separate so the CSP can forbid inline scripts.
(function () {
  try {
    var t = localStorage.getItem("sentinel-theme");
    if (!t) t = window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", t);
  } catch (e) { /* storage blocked: keep default */ }
})();
