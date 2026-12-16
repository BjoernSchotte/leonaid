import {
  callHref,
  canSuggestOrder,
  haversineKm,
  moveStop,
  isAndroid,
  navigationLinks,
  nearestNextOrder,
  osmHref,
  placeStop,
  reconcileOrder,
  tourLengthKm,
  windowHint,
  windowHintLabel,
  type TourPoint,
} from "@leonaid/features";
import { describe, expect, it } from "vitest";

const w = (id: string) => (id === "c" ? "w2" : "w1");

describe("moveStop / placeStop", () => {
  it("swaps within a window", () => {
    expect(moveStop(["a", "b", "c"], "b", -1, w)).toEqual(["b", "a", "c"]);
  });
  it("does nothing at the list edge or across a window edge", () => {
    expect(moveStop(["a", "b", "c"], "b", 1, w)).toEqual(["a", "b", "c"]);
    expect(moveStop(["a", "b", "c"], "a", -1, w)).toEqual(["a", "b", "c"]);
  });
  it("places before/after a target in the same window only", () => {
    expect(placeStop(["a", "b", "c"], "a", "b", "after", w)).toEqual([
      "b",
      "a",
      "c",
    ]);
    expect(placeStop(["a", "b", "c"], "b", "a", "before", w)).toEqual([
      "b",
      "a",
      "c",
    ]);
    expect(placeStop(["a", "b", "c"], "a", "c", "after", w)).toEqual([
      "a",
      "b",
      "c",
    ]);
  });
});

const pt = (id: string, lon: number | null, windowId = "w1"): TourPoint => ({
  id,
  windowId,
  lat: lon === null ? null : 48,
  lon,
});

describe("nearestNextOrder", () => {
  const shuffled = [pt("b", 11.1), pt("c", 11.2), pt("a", 11.0)];
  it("starts at the given start point", () => {
    expect(nearestNextOrder(shuffled, { lat: 48, lon: 11.0 })).toEqual([
      "a",
      "b",
      "c",
    ]);
  });
  it("starts at the outlier without a start", () => {
    const points = [
      pt("a", 11.0),
      pt("b", 11.01),
      pt("c", 11.02),
      pt("d", 11.5),
    ];
    expect(nearestNextOrder(points, null)[0]).toBe("d");
  });
  it("keeps unlocated stops at the end of their window and chains windows", () => {
    const points = [
      pt("x", null),
      pt("b", 11.1),
      pt("a", 11.0),
      pt("d", 11.3, "w2"),
      pt("c", 11.2, "w2"),
    ];
    expect(nearestNextOrder(points, { lat: 48, lon: 11.0 })).toEqual([
      "a",
      "b",
      "x",
      "c",
      "d",
    ]);
  });
  it("canSuggestOrder needs 2 located stops in one window", () => {
    expect(canSuggestOrder([pt("a", 11), pt("b", 11.1, "w2")])).toBe(false);
    expect(canSuggestOrder([pt("a", 11), pt("b", 11.1)])).toBe(true);
  });
  it("measures length", () => {
    const km = haversineKm({ lat: 48, lon: 11 }, { lat: 48, lon: 11.1 });
    expect(km).toBeGreaterThan(7);
    expect(km).toBeLessThan(8);
    expect(tourLengthKm([pt("a", 11), pt("b", 11.1)], null)).toBeCloseTo(km);
  });
});

describe("links", () => {
  const address = {
    streetLine1: " Mühlenstraße 1 & 2 #4% ",
    postalCode: "80331",
    city: "München",
    recipientName: "Privater Name",
    streetLine2: "Privater Zusatz",
  };
  const postalTarget = "Mühlenstraße 1 & 2 #4%, 80331 München";

  it.each([
    { lat: 48.1, lon: 11.5, expected: "48.1,11.5" },
    { lat: 48.1234, lon: 11.54, expected: "48.1234,11.54" },
    { lat: 0, lon: -180, expected: "0,-180" },
    { lat: null, lon: 11.5, expected: postalTarget },
    { lat: 48, lon: null, expected: postalTarget },
    { lat: NaN, lon: 11.5, expected: postalTarget },
    { lat: 48, lon: Infinity, expected: postalTarget },
    { lat: -90.01, lon: 11.5, expected: postalTarget },
    { lat: 48, lon: 180.01, expected: postalTarget },
  ])("builds driving links for $lat, $lon", ({ lat, lon, expected }) => {
    const links = navigationLinks({ lat, lon, address })!;
    const apple = new URL(links.apple);
    const google = new URL(links.google);
    // The daddr form opens Apple Maps on every iOS version.
    expect(apple.origin + apple.pathname).toBe("https://maps.apple.com/");
    expect([...apple.searchParams]).toEqual([
      ["daddr", expected],
      ["dirflg", "d"],
    ]);
    const located = expected !== postalTarget;
    expect(links.geo).toBe(
      located
        ? `geo:${expected}?q=${expected}`
        : `geo:0,0?q=${encodeURIComponent(postalTarget)}`,
    );
    const osm = new URL(links.osm);
    expect(osm.origin + osm.pathname).toBe(
      located
        ? "https://www.openstreetmap.org/directions"
        : "https://www.openstreetmap.org/search",
    );
    expect([...osm.searchParams]).toEqual([
      [located ? "to" : "query", expected],
    ]);
    expect(google.origin + google.pathname).toBe(
      "https://www.google.com/maps/dir/",
    );
    expect([...google.searchParams]).toEqual([
      ["api", "1"],
      ["destination", expected],
      ["travelmode", "driving"],
      ["dir_action", "navigate"],
    ]);
  });

  it("requires a pin or usable postal address", () => {
    expect(
      navigationLinks({ lat: 48, lon: 11, address: null })?.apple,
    ).toContain("daddr=48%2C11");
    expect(navigationLinks({ lat: null, lon: null, address: null })).toBeNull();
    expect(
      navigationLinks({
        lat: 48,
        lon: null,
        address: { ...address, streetLine1: " " },
      }),
    ).toBeNull();
  });

  it("offers geo: only on Android", () => {
    expect(isAndroid("Mozilla/5.0 (Linux; Android 15; Pixel 9)")).toBe(true);
    expect(
      isAndroid("Mozilla/5.0 (iPhone; CPU iPhone OS 17_6 like Mac OS X)"),
    ).toBe(false);
    expect(isAndroid("Mozilla/5.0 (X11; Linux x86_64)")).toBe(false);
  });

  it("builds tel links", () => {
    expect(callHref(" ", "+49 (89) 123/45")).toBe("tel:+498912345");
    expect(callHref("089.1", "2")).toBe("tel:0891");
    expect(callHref(null, "")).toBeNull();
  });
});

describe("osmHref", () => {
  it("points at the pin, else searches the address", () => {
    expect(
      osmHref({
        lat: 48.37,
        lon: 10.9,
        address: "Lieferweg 2, 86150 Augsburg",
      }),
    ).toBe(
      "https://www.openstreetmap.org/?mlat=48.37&mlon=10.9#map=18/48.37/10.9",
    );
    expect(
      osmHref({ lat: null, lon: null, address: "Lieferweg 2, 86150 Augsburg" }),
    ).toBe(
      "https://www.openstreetmap.org/search?query=Lieferweg%202%2C%2086150%20Augsburg",
    );
  });
});

describe("windowHint", () => {
  const s = "2026-11-11T07:00:00Z";
  const e = "2026-11-11T09:00:00Z";
  it("reports running, upcoming and ended", () => {
    const hint = windowHint(s, e, new Date("2026-11-11T08:35:00Z"));
    expect(hint).toEqual({ kind: "running", minutesLeft: 25 });
    expect(windowHintLabel("08–10", hint)).toBe("08–10 · noch 25 min");
    expect(windowHint(s, e, new Date("2026-11-11T06:00:00Z"))).toEqual({
      kind: "upcoming",
    });
    const ended = windowHint(s, e, new Date("2026-11-11T09:00:00Z"));
    expect(ended).toEqual({ kind: "ended" });
    expect(windowHintLabel("08–10", ended)).toBe("08–10");
  });
});

describe("reconcileOrder", () => {
  const windows: Record<string, string> = {
    a: "w1",
    b: "w1",
    c: "w2",
    d: "w1",
  };
  const windowOf = (id: string) => windows[id] ?? "";

  it("keeps the local order and puts a new stop last in its own window", () => {
    expect(
      reconcileOrder(["b", "a", "c"], ["a", "b", "d", "c"], windowOf),
    ).toEqual(["b", "a", "d", "c"]);
  });

  it("drops stops the tour no longer has", () => {
    expect(reconcileOrder(["b", "a", "c"], ["a", "c"], windowOf)).toEqual([
      "a",
      "c",
    ]);
  });
});
