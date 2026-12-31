import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, describe, expect, it } from "vitest";

const script = (app: string) =>
  readFileSync(resolve(__dirname, `../../${app}/public/theme-init.js`), "utf8");

afterEach(() => {
  document.head.replaceChildren();
  document.body.replaceChildren();
});

describe.each(["web", "pwa"])("start of the %s app", (app) => {
  function start() {
    document.body.innerHTML = '<div id="root"></div>';
    // As the browser runs it: a classic script before the app's module.
    new Function("matchMedia", script(app))(() => ({ matches: false }));
    const module = document.createElement("script");
    module.type = "module";
    document.head.append(module);
    return module;
  }

  it("says so when the app's files do not load", () => {
    const module = start();
    module.dispatchEvent(new Event("error"));
    module.dispatchEvent(new Event("error"));
    const notices = document.querySelectorAll("[role=alert]");
    expect(notices).toHaveLength(1);
    expect(notices[0]!.textContent).toContain(
      "LeonAid konnte nicht geladen werden",
    );
    expect(notices[0]!.querySelector("button")!.textContent).toBe("Neu laden");
  });

  it("stays quiet for other failures and once the app runs", () => {
    const module = start();
    const image = document.createElement("img");
    document.head.append(image);
    image.dispatchEvent(new Event("error"));
    expect(document.querySelector("[role=alert]")).toBeNull();
    document.querySelector("#root")!.append(document.createElement("main"));
    module.dispatchEvent(new Event("error"));
    expect(document.querySelector("[role=alert]")).toBeNull();
  });
});
