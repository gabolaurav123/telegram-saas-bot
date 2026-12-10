"use strict";

window.ClubApp = (() => {
  const webApp = window.Telegram?.WebApp;
  let previousBack = null;
  function supported(version) {
    return typeof webApp?.isVersionAtLeast === "function" && webApp.isVersionAtLeast(version);
  }

  function ready() {
    if (!webApp) return;
    webApp.ready?.();
    webApp.expand?.();
    if (supported("6.1")) {
      // Older clients accept theme keys for the header, but not an arbitrary hex color.
      webApp.setHeaderColor?.(supported("6.9") ? "#31182b" : "bg_color");
      webApp.setBackgroundColor?.("#fbf6f0");
    }
    if (supported("7.10")) webApp.setBottomBarColor?.("#fbf6f0");
  }

  function back(handler) {
    if (!supported("6.1") || !webApp.BackButton) return;
    const button = webApp.BackButton;
    if (previousBack) button.offClick(previousBack);
    previousBack = handler;
    if (handler) {
      button.onClick(handler);
      button.show();
    } else {
      button.hide();
    }
  }

  async function request(path, options = {}) {
    const url = new URL(path, window.location.href);
    if (url.origin !== window.location.origin) throw new Error("Destino de la aplicación no válido.");
    const headers = new Headers(options.headers);
    headers.set("X-Telegram-Init-Data", webApp?.initData || "");
    headers.set("Accept", "application/json");
    if (typeof options.body === "string" && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const response = await fetch(url, { ...options, headers, cache: "no-store" });
    const payload = await response.json().catch(() => null);
    if (!response.ok || !payload?.ok) {
      const error = new Error(payload?.error || "No se pudo cargar la información. Inténtalo de nuevo.");
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  function brand(value) {
    const name = String(value || "").trim();
    const defaults = /^(?:premium(?: access)?|linea club|linn?a\s*calo+ff?(?: club)?)$/i;
    return !name || defaults.test(name) ? "Lina Calof Club" : name;
  }

  return { ready, back, request, brand };
})();
