// Runs before the first paint (a plain script: the CSP allows no inline script). It sets the
// page colours of the saved theme, so the page is never white before the app's bundle runs.
// The values are bg-page and text of the themes in src/theme/themes.ts.
(function () {
  var themes = { "bob-dark": ["#141720", "#cccccc", "dark"], "bob-light": ["#ffffff", "#161616", "light"] };
  var saved;
  try { saved = localStorage.getItem("bobos.console.theme"); } catch (e) { saved = null; }
  var t = themes[saved] || themes["bob-dark"];
  var root = document.documentElement;
  root.style.setProperty("--bg-page", t[0]);
  root.style.setProperty("--text", t[1]);
  root.style.setProperty("color-scheme", t[2]);
})();
