// Applies the stored colour theme before the first paint. It is a blocking
// classic script loaded from a file (not inline), so the Content-Security-Policy
// keeps script-src at 'self' without 'unsafe-inline'.
try {
  const preference = localStorage.getItem("leonaid.theme") ?? "system";
  const resolved =
    preference === "system"
      ? matchMedia("(prefers-color-scheme: dark)").matches
        ? "dark"
        : "light"
      : preference;
  document.documentElement.dataset.theme = resolved;
  document.documentElement.dataset.themePreference = preference;
  document.documentElement.style.colorScheme = resolved;
} catch {}

// Says so when the app's own files do not load, instead of a blank page. The
// app replaces the notice as soon as it starts.
addEventListener(
  "error",
  (event) => {
    const failed = event.target;
    if (
      !(failed instanceof HTMLScriptElement && failed.type === "module") &&
      !(failed instanceof HTMLLinkElement && failed.rel === "stylesheet")
    )
      return;
    const show = () => {
      const root = document.querySelector("#root");
      if (!root || root.childElementCount) return;
      const notice = document.createElement("div");
      notice.setAttribute("role", "alert");
      notice.style.cssText =
        "max-width:32rem;margin:20vh auto 0;padding:1rem;font:1rem/1.5 system-ui,sans-serif";
      const title = document.createElement("h1");
      title.style.fontSize = "1.25rem";
      title.textContent = "LeonAid konnte nicht geladen werden";
      const text = document.createElement("p");
      text.textContent =
        "Bitte die Internetverbindung prüfen und die Seite neu laden.";
      const reload = document.createElement("button");
      reload.type = "button";
      reload.style.cssText =
        "min-height:44px;margin-top:1rem;padding:0 1rem;font:inherit;color:inherit;background:none;border:1px solid;border-radius:6px";
      reload.textContent = "Neu laden";
      reload.addEventListener("click", () => location.reload());
      notice.append(title, text, reload);
      root.append(notice);
    };
    if (document.readyState === "loading")
      addEventListener("DOMContentLoaded", show, { once: true });
    else show();
  },
  true,
);
