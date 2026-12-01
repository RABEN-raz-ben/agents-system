// Run before the first paint, independently of application module loading.
(() => {
  const system = matchMedia("(prefers-color-scheme: dark)");
  function applyTheme() {
    let preference = "system";
    try {
      const stored = localStorage.getItem("relay-theme");
      if (stored === "light" || stored === "dark") preference = stored;
    } catch {
      // The device preference still applies when storage is unavailable.
    }
    const resolved = preference === "system" ? (system.matches ? "dark" : "light") : preference;
    document.documentElement.dataset.themePreference = preference;
    document.documentElement.dataset.theme = resolved;
    document.querySelector('meta[name="theme-color"]').content =
      resolved === "dark" ? "#202322" : "#ffffff";
  }
  applyTheme();
  system.addEventListener("change", applyTheme);
  window.addEventListener("relay-theme-change", applyTheme);
})();
