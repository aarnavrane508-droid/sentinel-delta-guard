// Set the theme before first paint (no flash). Kept separate so the CSP can forbid inline scripts.
(function () {
  try {
    var t = localStorage.getItem("sentinel-theme");
    if (!t) t = "dark";   // Sentinel is designed dark-first (iOS Stocks style); the theme button switches to light
    document.documentElement.setAttribute("data-theme", t);
  } catch (e) { /* storage blocked: keep default */ }
})();
