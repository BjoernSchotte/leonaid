import {
  onlineManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TypedInMemoryProvider } from "@openfeature/react-sdk";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  type DeliveryDropResponse,
  type DeliveryTourOrderRequest,
  type DeliveryTourResponse,
  type DeliveryTourStopResponse,
  type DeliveryTourWindowResponse,
  type CurrentIdentityResponse,
  type LeonAidApiClient,
  type MyTourResponse,
} from "@leonaid/api-client";
import {
  FEATURE_FLAGS,
  FeatureFlagProvider,
  driverStanding,
  MyTourPage,
  PwaDeliveryPage,
  PwaDriverStart,
  useLeonAidSettledFlag,
  useLocationHref,
} from "@leonaid/features";
import { ToastProvider } from "@leonaid/ui";

import { QueueController } from "../../../packages/features/src/offline/controller";
import type {
  CacheEntryInfo,
  CacheKind,
  CachedValue,
} from "../../../packages/features/src/offline/device-store";
import {
  MemoryQueueStore,
  type QueueEntry,
} from "../../../packages/features/src/offline/queue";
import {
  OfflineRuntimeContext,
  type OfflineRuntime,
} from "../../../packages/features/src/offline/runtime";
import { sendEntry } from "../../../packages/features/src/offline/sync";
import {
  saveTour,
  type TourCacheStore,
} from "../../../packages/features/src/offline/tour-cache";

const actionId = "20000000-0000-4000-8000-000000000001";
const DAY = "2099-12-05";

beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
  Element.prototype.scrollIntoView ??= () => {};
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function drop(
  id: string,
  buyerName: string,
  windowId: string,
  extra: Partial<DeliveryDropResponse> = {},
): DeliveryDropResponse {
  return {
    address: {
      city: "Augsburg",
      postalCode: "86150",
      recipientName: buyerName,
      streetLine1: `${buyerName.split(" ")[0]}weg 2`,
    },
    buyerName,
    commitmentId: id,
    contact: { driverNote: null, name: "Empfang", phone: "+49 821 123" },
    driverName: "Fahrerin Anna",
    driverUserId: "anna",
    missedAtClosure: false,
    orderStatus: "review_ready",
    quantities: [
      { quantity: 3, unit: "box" },
      { quantity: 12, unit: "piece" },
    ],
    revision: 0,
    state: "open",
    stateChangedAt: null,
    stateChangedByName: null,
    totalBoxes: 3,
    windowId,
    ...extra,
  };
}

function stop(
  value: DeliveryDropResponse,
  rank: number,
  extra: Partial<DeliveryTourStopResponse> = {},
): DeliveryTourStopResponse {
  return {
    baseRank: rank,
    driverRank: null,
    drop: value,
    effectiveRank: rank,
    lat: null,
    lon: null,
    newForDriver: false,
    ...extra,
  };
}

function tourWindow(
  windowId: string,
  startsAt: string,
  endsAt: string,
  stops: DeliveryTourStopResponse[],
): DeliveryTourWindowResponse {
  return { closed: false, endsAt, startsAt, stops, windowId };
}

/** Two windows: 08–10 (Bäckerei Kern, Autohaus Nord), 10–12 (Praxis Süd). */
function myTour(
  extra: {
    day?: string;
    driverOrderedAt?: string | null;
    windows?: DeliveryTourWindowResponse[];
  } = {},
): MyTourResponse {
  const day = extra.day ?? DAY;
  return {
    actionId,
    actionName: "Krapfentaxi",
    days: [day],
    map: {
      attribution: "© OpenStreetMap-Mitwirkende",
      tileUrl: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    },
    startPoint: null,
    timezone: "Europe/Berlin",
    tour: {
      day,
      driverName: "Fahrerin Anna",
      driverOrderedAt: extra.driverOrderedAt ?? null,
      driverUserId: "anna",
      revision: "r1",
      windows: extra.windows ?? [
        tourWindow("w1", `${day}T07:00:00Z`, `${day}T09:00:00Z`, [
          stop(drop("c1", "Bäckerei Kern", "w1"), 1),
          stop(drop("c2", "Autohaus Nord", "w1", { revision: 2 }), 2),
        ]),
        tourWindow("w2", `${day}T09:00:00Z`, `${day}T11:00:00Z`, [
          stop(drop("c3", "Praxis Süd", "w2"), 1),
        ]),
      ],
    },
  };
}

function fakeClient(initial: MyTourResponse) {
  let response = initial;
  let revision = 1;
  const mapTour = (
    change: (tour: DeliveryTourResponse) => DeliveryTourResponse,
  ) => {
    if (!response.tour) throw new Error("no tour");
    response = { ...response, tour: change(response.tour) };
    return response.tour!;
  };
  return {
    getMyTour: vi.fn(async () => response),
    setDeliveryState: vi.fn(
      async (
        _action: string,
        id: string,
        body: { delivered: boolean; missed?: boolean },
      ) => {
        let updated: DeliveryDropResponse | undefined;
        mapTour((tour) => ({
          ...tour,
          windows: tour.windows.map((item) => ({
            ...item,
            stops: item.stops.map((entry) => {
              if (entry.drop.commitmentId !== id) return entry;
              updated = {
                ...entry.drop,
                revision: entry.drop.revision + 1,
                state: body.delivered
                  ? "delivered"
                  : body.missed
                    ? "missed"
                    : "open",
              };
              return { ...entry, drop: updated };
            }),
          })),
        }));
        return updated!;
      },
    ),
    saveMyTourOrder: vi.fn(
      async (_action: string, body: { commitmentIds: string[] }) => {
        revision += 1;
        return mapTour((tour) => ({
          ...tour,
          driverOrderedAt: body.commitmentIds.length
            ? "2099-12-05T06:30:00Z"
            : null,
          revision: `r${revision}`,
          windows: tour.windows.map((item) => {
            const rankOf = (entry: DeliveryTourStopResponse) =>
              body.commitmentIds.length
                ? body.commitmentIds.indexOf(entry.drop.commitmentId)
                : entry.baseRank;
            const stops = [...item.stops]
              .sort((a, b) => rankOf(a) - rankOf(b))
              .map((entry, index) => ({
                ...entry,
                driverRank: body.commitmentIds.length ? index + 1 : null,
                effectiveRank: index + 1,
                newForDriver: false,
              }));
            return { ...item, stops };
          }),
        }));
      },
    ),
  } as unknown as LeonAidApiClient & Record<string, ReturnType<typeof vi.fn>>;
}

function tree(client: LeonAidApiClient, queries: QueryClient, offline = false) {
  return (
    <QueryClientProvider client={queries}>
      <ToastProvider>
        <MyTourPage actionId={actionId} client={client} offline={offline} />
      </ToastProvider>
    </QueryClientProvider>
  );
}

async function renderTour(client: LeonAidApiClient, ready = "tour-next-stop") {
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = render(tree(client, queries));
  await screen.findByTestId(ready);
  return {
    queries,
    rerender: (offline: boolean) =>
      view.rerender(tree(client, queries, offline)),
  };
}

const card = () => screen.getByTestId("tour-next-stop");
const dock = () => screen.getByTestId("tour-dock");
const mapsChoice = () =>
  within(card()).getByRole("button", { name: "In Karten öffnen" });
const providerNames = [/^Apple Karten/, /^Google Maps/, /^OpenStreetMap/];
function expectProviderTargets(destination: string) {
  for (const [name, param] of [
    [/^Apple Karten/, "daddr"],
    [/^Google Maps/, "destination"],
    // OSM routes to a pin and searches a postal address.
    [/^OpenStreetMap/, /^-?\d/.test(destination) ? "to" : "query"],
  ] as const) {
    const link = within(card()).getByRole("link", { name });
    expect(new URL(link.getAttribute("href")!).searchParams.get(param)).toBe(
      destination,
    );
    // Screen readers hear that the link leaves the app.
    expect(link.textContent).toContain("(öffnet Karten-App oder neuen Tab)");
    expect(link.getAttribute("referrerpolicy")).toBe("no-referrer");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(link.getAttribute("target")).toBe("_blank");
  }
}

const names = () =>
  screen
    .getAllByTestId("tour-stop")
    .map((row) => within(row).getByTestId("tour-stop-name").textContent);

/** jsdom has no layout: stack the rows 60 px apart for dnd-kit. */
function stackRows() {
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(
    function (this: Element) {
      const rows = [...document.querySelectorAll(".tour-row")];
      const index = rows.indexOf(this.closest(".tour-row") as Element);
      const top = Math.max(0, index) * 60;
      return {
        bottom: top + 56,
        height: 56,
        left: 0,
        right: 320,
        top,
        width: 320,
        x: 0,
        y: top,
        toJSON: () => ({}),
      } as DOMRect;
    },
  );
}

/**
 * The next order save waits until the returned function runs; later saves
 * go straight through.
 */
function holdNextSave(client: LeonAidApiClient) {
  const save = vi.mocked(client.saveMyTourOrder);
  const real = save.getMockImplementation()!;
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  save.mockImplementationOnce(async (...args) => {
    await held;
    return real(...args);
  });
  return () => act(async () => release());
}

/** As the server: a save with an old revision gets a 409. */
function strictRevisions(client: LeonAidApiClient) {
  const save = vi.mocked(client.saveMyTourOrder);
  const real = save.getMockImplementation()!;
  let current = "r1";
  save.mockImplementation(async (action, body) => {
    if (body.expectedRevision !== current) {
      throw new ApiError(409, {
        code: "tour_revision_conflict",
        message: "Die Tour wurde inzwischen geändert.",
        requestId: "req-409",
      });
    }
    const saved = await real(action, body);
    current = saved.revision;
    return saved;
  });
}

/** Lets the save pause of the last move run out. */
const pauseOver = () =>
  act(() => new Promise((resolve) => setTimeout(resolve, 700)));

/** Space, arrow, space on a grip (dnd-kit listens for keys on a timer). */
async function keyboardMove(name: string, key: string) {
  const press = async (value: string, code: string) => {
    await act(async () => {
      fireEvent.keyDown(document.activeElement!, { code, key: value });
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
  };
  screen.getByRole("button", { name: `Stopp verschieben: ${name}` }).focus();
  await press(" ", "Space");
  await press(key, key);
  await press(" ", "Space");
}

describe("Meine Tour", () => {
  it("docks the next stop with quantity, map slot, navigation, call and both outcomes", async () => {
    await renderTour(fakeClient(myTour()));
    expect(
      screen.getByRole("heading", { name: "Meine Tour", level: 1 }),
    ).toBeTruthy();
    expect(screen.getByTestId("tour-bar-sub").textContent).toBe(
      "Meine Tour · Sa 05.12.",
    );
    expect(screen.getByTestId("tour-progress").textContent).toBe("0/3");
    expect(
      screen.getByRole("meter", { name: "0 von 3 zugestellt" }),
    ).toBeTruthy();
    // No edit mode and no planner language (D16, critique P1-1).
    expect(screen.queryByText("Reihenfolge ändern")).toBeNull();
    expect(screen.queryByText("Fertig")).toBeNull();
    expect(screen.queryByText("Reihenfolge der Planung")).toBeNull();

    const next = within(card());
    expect(next.getByRole("heading", { name: "Bäckerei Kern" })).toBeTruthy();
    expect(screen.getByTestId("tour-dock-qty").textContent).toBe(
      "3 Boxen · 12 Stk",
    );
    // The address is plain text; the town shows only when it differs.
    expect(card().querySelector(".tour-dock-address")?.textContent).toBe(
      "Bäckereiweg 2, 86150 Augsburg",
    );
    expect(next.queryByRole("link", { name: /Bäckereiweg/ })).toBeNull();
    // No pin yet: no map box, one muted line and the OSM search.
    expect(next.getByTestId("tour-map").textContent).toBe(
      "Adresse ohne Kartenpunkt",
    );
    const osm = next.getByRole("link", { name: "In OpenStreetMap öffnen" });
    expect(osm.getAttribute("href")).toBe(
      "https://www.openstreetmap.org/search?query=B%C3%A4ckereiweg%202%2C%2086150%20Augsburg",
    );
    expect(osm.getAttribute("target")).toBe("_blank");
    expect(osm.getAttribute("rel")).toBe("noopener");
    expect(mapsChoice().getAttribute("aria-expanded")).toBe("false");
    expect(
      next.queryByRole("link", { name: /Apple Karten|Google Maps/ }),
    ).toBeNull();
    const fetch = vi.spyOn(globalThis, "fetch");
    const open = vi.spyOn(window, "open");
    fireEvent.click(mapsChoice());
    expect(mapsChoice().getAttribute("aria-expanded")).toBe("true");
    expectProviderTargets("Bäckereiweg 2, 86150 Augsburg");
    expect(fetch).not.toHaveBeenCalled();
    expect(open).not.toHaveBeenCalled();
    expect(
      next.getByRole("link", { name: "Empfang anrufen" }).getAttribute("href"),
    ).toBe("tel:+49821123");
    expect(next.getByRole("button", { name: "Zugestellt" })).toBeTruthy();
    expect(
      next.getByRole("button", { name: "Nicht da (nicht angetroffen)" })
        .textContent,
    ).toBe("Nicht da");
    // No contact panel: the phone is the call button.
    expect(screen.queryByText("Lieferkontakt")).toBeNull();

    // The list: every stop in order, the docked one marked; street and
    // quantity in the row, no link.
    expect(names()).toEqual(["Bäckerei Kern", "Autohaus Nord", "Praxis Süd"]);
    const rows = screen.getAllByTestId("tour-stop");
    expect(rows[0]!.classList.contains("is-current")).toBe(true);
    expect(rows[1]!.textContent).toContain("Autohausweg 2");
    expect(rows[1]!.textContent).toContain("3 Boxen · 12 Stk");
    expect(within(rows[1]!).queryByRole("link")).toBeNull();
    // Grips are always there where a window has two open stops.
    expect(
      within(rows[1]!).getByRole("button", {
        name: "Stopp verschieben: Autohaus Nord",
      }),
    ).toBeTruthy();
    expect(
      within(rows[2]!).queryByRole("button", { name: /Stopp verschieben/ }),
    ).toBeNull();
    // Window labels are headings with the window's count.
    expect(
      screen.getByRole("heading", { name: /08–10 Uhr · 0\/2/ }),
    ).toBeTruthy();
  });

  it("opens the provider disclosure by keyboard and resets it when selecting a different list stop", async () => {
    const user = userEvent.setup();
    await renderTour(fakeClient(myTour()));
    mapsChoice().focus();
    await user.keyboard("{Enter}");
    expectProviderTargets("Bäckereiweg 2, 86150 Augsburg");
    const providers = providerNames.map((name) =>
      within(card()).getByRole("link", { name }),
    );
    // The choices follow the toggle directly in tab order.
    for (const link of providers) {
      await user.tab();
      expect(document.activeElement).toBe(link);
    }
    await user.click(
      screen.getByRole("button", { name: /Autohaus Nord.*Autohausweg/ }),
    );
    expect(mapsChoice().getAttribute("aria-expanded")).toBe("false");
    await user.click(mapsChoice());
    expectProviderTargets("Autohausweg 2, 86150 Augsburg");
  });

  it("Zugestellt keeps the stop in place and moves the dock on to the next stop", async () => {
    const client = fakeClient(myTour());
    await renderTour(client);
    fireEvent.click(mapsChoice());
    expectProviderTargets("Bäckereiweg 2, 86150 Augsburg");
    fireEvent.click(within(card()).getByRole("button", { name: "Zugestellt" }));
    const done = await screen.findByTestId("tour-stop-done");
    expect(client.setDeliveryState).toHaveBeenCalledWith(actionId, "c1", {
      delivered: true,
      expectedRevision: 0,
      missed: false,
    });
    expect(done.textContent).toContain("Bäckerei Kern");
    // Collapsed: one line, no address, no grip.
    expect(done.textContent).not.toContain("Bäckereiweg");
    expect(
      within(done).queryByRole("button", { name: /verschieben/ }),
    ).toBeNull();
    expect(within(done).getByRole("img", { name: "Zugestellt" })).toBeTruthy();
    const heading = await within(card()).findByRole("heading", {
      name: "Autohaus Nord",
    });
    await waitFor(() => expect(document.activeElement).toBe(heading));
    expect(mapsChoice().getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(mapsChoice());
    expectProviderTargets("Autohausweg 2, 86150 Augsburg");
    expect(screen.getByTestId("tour-progress").textContent).toBe("1/3");
    // In place: the done line stays first in its window.
    const rows = [...document.querySelectorAll("ol.tour-rows > li")];
    expect(rows[0]).toBe(done);
    expect(await screen.findByText("Bäckerei Kern: zugestellt.")).toBeTruthy();

    const toggle = within(done).getByRole("button", { name: /Bäckerei Kern/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    const expanded = screen.getByTestId("tour-stop-done");
    expect(expanded.textContent).toContain("Bäckereiweg 2, 86150 Augsburg");
    expect(expanded.textContent).toContain("3 Boxen, 12 Stück");
    expect(
      within(expanded).getByRole("button", { name: "Rückgängig" }),
    ).toBeTruthy();
    // A finished stop opens a compact panel, never a second card.
    expect(
      within(expanded).queryByRole("button", { name: "In Karten öffnen" }),
    ).toBeNull();
  });

  it("Nicht angetroffen marks the stop missed on the server", async () => {
    const client = fakeClient(myTour());
    await renderTour(client);
    fireEvent.click(
      within(card()).getByRole("button", { name: /Nicht angetroffen/i }),
    );
    await screen.findByText("Bäckerei Kern: nicht angetroffen.");
    expect(client.setDeliveryState).toHaveBeenCalledWith(actionId, "c1", {
      delivered: false,
      expectedRevision: 0,
      missed: true,
    });
    expect(
      within(screen.getByTestId("tour-stop-done")).getByRole("img", {
        name: "Nicht angetroffen",
      }),
    ).toBeTruthy();
  });

  it("undo within 10 s restores the stop", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const client = fakeClient(myTour());
    await renderTour(client);
    fireEvent.click(within(card()).getByRole("button", { name: "Zugestellt" }));
    await screen.findByText("Bäckerei Kern: zugestellt.");
    await act(() => vi.advanceTimersByTimeAsync(9_000));
    const undo = screen.getByRole("button", { name: "Rückgängig" });
    fireEvent.click(undo);
    await waitFor(() =>
      expect(client.setDeliveryState).toHaveBeenLastCalledWith(actionId, "c1", {
        delivered: false,
        expectedRevision: 1,
        missed: false,
      }),
    );
    await waitFor(() =>
      expect(
        within(card()).getByRole("heading", { name: "Bäckerei Kern" }),
      ).toBeTruthy(),
    );
    expect(screen.queryByTestId("tour-stop-done")).toBeNull();
  });

  it("driver note shows on the next-stop card and on the stop row", async () => {
    const note = {
      name: "Empfang",
      phone: null,
      driverNote: "Hintereingang im Hof",
    };
    await renderTour(
      fakeClient(
        myTour({
          windows: [
            tourWindow("w1", `${DAY}T07:00:00Z`, `${DAY}T09:00:00Z`, [
              stop(drop("c1", "Bäckerei Kern", "w1", { contact: note }), 1),
              stop(drop("c2", "Autohaus Nord", "w1"), 2),
            ]),
          ],
        }),
      ),
    );
    expect(within(card()).getByTestId("driver-note").textContent).toContain(
      "Hintereingang im Hof",
    );
    const rows = screen.getAllByTestId("tour-stop");
    expect(within(rows[0]!).getByTestId("driver-note")).toBeTruthy();
    expect(within(rows[1]!).queryByTestId("driver-note")).toBeNull();
  });

  it("a long driver note folds in the dock behind mehr", async () => {
    const long = "Hinterhof, zweite Tür links, dann klingeln. "
      .repeat(4)
      .trim();
    await renderTour(
      fakeClient(
        myTour({
          windows: [
            tourWindow("w1", `${DAY}T07:00:00Z`, `${DAY}T09:00:00Z`, [
              stop(
                drop("c1", "Bäckerei Kern", "w1", {
                  contact: { name: null, phone: null, driverNote: long },
                }),
                1,
              ),
            ]),
          ],
        }),
      ),
    );
    const note = within(card()).getByTestId("driver-note");
    expect(note.textContent).toContain(long);
    expect(note.querySelector(".is-folded")).toBeTruthy();
    fireEvent.click(within(note).getByRole("button", { name: "mehr" }));
    expect(note.querySelector(".is-folded")).toBeNull();
    fireEvent.click(within(note).getByRole("button", { name: "weniger" }));
    expect(note.querySelector(".is-folded")).toBeTruthy();
  });

  it("a tapped open stop shows in the dock until the driver goes back", async () => {
    await renderTour(fakeClient(myTour()));
    fireEvent.click(screen.getByRole("button", { name: /Praxis Süd/ }));
    expect(
      within(card()).getByRole("heading", { name: "Praxis Süd" }),
    ).toBeTruthy();
    expect(card().textContent).toContain("Stopp 3");
    const rows = screen.getAllByTestId("tour-stop");
    expect(rows[2]!.classList.contains("is-current")).toBe(true);
    fireEvent.click(
      within(card()).getByRole("button", { name: "Zum nächsten Stopp" }),
    );
    expect(
      within(card()).getByRole("heading", { name: "Bäckerei Kern" }),
    ).toBeTruthy();
  });

  it("a move by keyboard saves at once with the revision, inside the window only, with undo", async () => {
    stackRows();
    const client = fakeClient(myTour());
    await renderTour(client);
    await keyboardMove("Bäckerei Kern", "ArrowDown");
    await waitFor(() =>
      expect(names()).toEqual(["Autohaus Nord", "Bäckerei Kern", "Praxis Süd"]),
    );
    // The dock follows: the new first stop is next.
    expect(
      within(card()).getByRole("heading", { name: "Autohaus Nord" }),
    ).toBeTruthy();
    // The last stop of 08–10 does not cross into 10–12.
    await keyboardMove("Bäckerei Kern", "ArrowDown");
    expect(names()).toEqual(["Autohaus Nord", "Bäckerei Kern", "Praxis Süd"]);
    await screen.findByText("Reihenfolge gespeichert.", undefined, {
      timeout: 3_000,
    });
    expect(client.saveMyTourOrder).toHaveBeenCalledTimes(1);
    expect(client.saveMyTourOrder).toHaveBeenCalledWith(actionId, {
      commitmentIds: ["c2", "c1", "c3"],
      day: DAY,
      expectedRevision: "r1",
    });
    expect(screen.getByTestId("tour-bar-sub").textContent).toContain(
      "Eigene Reihenfolge",
    );
    // "Rückgängig" saves the order from before, with the new revision.
    fireEvent.click(screen.getByRole("button", { name: "Rückgängig" }));
    await screen.findByText(
      "Vorherige Reihenfolge wiederhergestellt.",
      undefined,
      {
        timeout: 3_000,
      },
    );
    expect(client.saveMyTourOrder).toHaveBeenLastCalledWith(actionId, {
      commitmentIds: ["c1", "c2", "c3"],
      day: DAY,
      expectedRevision: "r2",
    });
    expect(names()).toEqual(["Bäckerei Kern", "Autohaus Nord", "Praxis Süd"]);
  });

  it("a move right before a day switch saves for its own day and leaves the new day's tour alone", async () => {
    stackRows();
    const DAY2 = "2099-12-06";
    const first = myTour();
    const client = fakeClient({ ...first, days: [DAY, DAY2] });
    const second: MyTourResponse = {
      ...myTour({
        day: DAY2,
        windows: [
          tourWindow("w9", `${DAY2}T07:00:00Z`, `${DAY2}T09:00:00Z`, [
            stop(drop("c8", "Hotel Ost", "w9"), 1),
            stop(drop("c9", "Kanzlei West", "w9"), 2),
          ]),
        ],
      }),
      days: [DAY, DAY2],
    };
    const loadFirst = vi.mocked(client.getMyTour).getMockImplementation()!;
    vi.mocked(client.getMyTour).mockImplementation(
      async (action: string, query?: { day?: string | null }) =>
        query?.day === DAY2 ? second : loadFirst(action, query),
    );
    const { queries } = await renderTour(client);
    await keyboardMove("Bäckerei Kern", "ArrowDown");
    expect(names()).toEqual(["Autohaus Nord", "Bäckerei Kern", "Praxis Süd"]);
    // Switch the day before the pause is over.
    fireEvent.click(screen.getByRole("button", { name: "Tour-Menü" }));
    fireEvent.change(await screen.findByTestId("tour-day-select"), {
      target: { value: DAY2 },
    });
    await waitFor(() =>
      expect(client.saveMyTourOrder).toHaveBeenCalledWith(actionId, {
        commitmentIds: ["c2", "c1", "c3"],
        day: DAY,
        expectedRevision: "r1",
      }),
    );
    await waitFor(() => expect(names()).toEqual(["Hotel Ost", "Kanzlei West"]));
    await screen.findByText("Reihenfolge gespeichert.");
    expect(
      queries.getQueryData<MyTourResponse>(["my-tour", actionId, DAY2])?.tour,
    ).toEqual(second.tour);
    expect(names()).toEqual(["Hotel Ost", "Kanzlei West"]);
    // The switch carried no undo for a tour no longer on screen.
    expect(screen.queryByRole("button", { name: "Rückgängig" })).toBeNull();
    window.history.replaceState({}, "", "/");
  });

  it("chained moves go out as one save", async () => {
    stackRows();
    const client = fakeClient(
      myTour({
        windows: [
          tourWindow("w1", `${DAY}T07:00:00Z`, `${DAY}T09:00:00Z`, [
            stop(drop("c1", "Bäckerei Kern", "w1"), 1),
            stop(drop("c2", "Autohaus Nord", "w1"), 2),
            stop(drop("c3", "Praxis Süd", "w1"), 3),
          ]),
        ],
      }),
    );
    await renderTour(client);
    await keyboardMove("Praxis Süd", "ArrowUp");
    await keyboardMove("Praxis Süd", "ArrowUp");
    expect(names()).toEqual(["Praxis Süd", "Bäckerei Kern", "Autohaus Nord"]);
    await screen.findByText("Reihenfolge gespeichert.", undefined, {
      timeout: 3_000,
    });
    expect(client.saveMyTourOrder).toHaveBeenCalledTimes(1);
    expect(client.saveMyTourOrder).toHaveBeenCalledWith(actionId, {
      commitmentIds: ["c3", "c1", "c2"],
      day: DAY,
      expectedRevision: "r1",
    });
  });

  it("Geplante Reihenfolge wiederherstellen drops a move queued behind a running save: no second save, no toast", async () => {
    stackRows();
    const client = fakeClient(
      myTour({ driverOrderedAt: "2099-12-05T06:00:00Z" }),
    );
    const releaseFirst = holdNextSave(client);
    await renderTour(client);
    await keyboardMove("Bäckerei Kern", "ArrowDown");
    await pauseOver();
    // The first save runs; the second move waits behind it.
    expect(client.saveMyTourOrder).toHaveBeenCalledTimes(1);
    await keyboardMove("Bäckerei Kern", "ArrowUp");
    await pauseOver();
    fireEvent.click(screen.getByRole("button", { name: "Tour-Menü" }));
    fireEvent.click(await screen.findByTestId("tour-reset-order"));
    await releaseFirst();
    await screen.findByText("Es gilt wieder die Reihenfolge der Planung.");
    expect(
      vi
        .mocked(client.saveMyTourOrder)
        .mock.calls.map(([, body]) => body.commitmentIds),
    ).toEqual([["c2", "c1", "c3"], []]);
    expect(vi.mocked(client.saveMyTourOrder).mock.calls[1]![1]).toEqual({
      commitmentIds: [],
      day: DAY,
      expectedRevision: "r2",
    });
    expect(screen.queryByText("Reihenfolge gespeichert.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Rückgängig" })).toBeNull();
  });

  it("Rückgängig of a day-A toast after a day-B move saves day A's order for day A", async () => {
    stackRows();
    const DAY2 = "2099-12-06";
    const client = fakeClient({ ...myTour(), days: [DAY, DAY2] });
    const dayB = myTour({
      day: DAY2,
      windows: [
        tourWindow("w9", `${DAY2}T07:00:00Z`, `${DAY2}T09:00:00Z`, [
          stop(drop("c8", "Hotel Ost", "w9"), 1),
          stop(drop("c9", "Kanzlei West", "w9"), 2),
        ]),
      ],
    });
    const second: MyTourResponse = {
      ...dayB,
      days: [DAY, DAY2],
      tour: { ...dayB.tour!, revision: "b1" },
    };
    const loadFirst = vi.mocked(client.getMyTour).getMockImplementation()!;
    vi.mocked(client.getMyTour).mockImplementation(
      async (action: string, query?: { day?: string | null }) =>
        query?.day === DAY2 ? second : loadFirst(action, query),
    );
    await renderTour(client);
    await keyboardMove("Bäckerei Kern", "ArrowDown");
    await screen.findByText("Reihenfolge gespeichert.", undefined, {
      timeout: 3_000,
    });
    const undoA = screen.getByRole("button", { name: "Rückgängig" });
    fireEvent.click(screen.getByRole("button", { name: "Tour-Menü" }));
    fireEvent.change(await screen.findByTestId("tour-day-select"), {
      target: { value: DAY2 },
    });
    await waitFor(() => expect(names()).toEqual(["Hotel Ost", "Kanzlei West"]));
    // A day-B move waits for its pause; then the day-A undo.
    await keyboardMove("Hotel Ost", "ArrowDown");
    fireEvent.click(undoA);
    await waitFor(() =>
      expect(client.saveMyTourOrder).toHaveBeenCalledWith(actionId, {
        commitmentIds: ["c1", "c2", "c3"],
        day: DAY,
        expectedRevision: "r2",
      }),
    );
    // The day-B move is not lost and keeps its own day and revision.
    await waitFor(
      () =>
        expect(client.saveMyTourOrder).toHaveBeenCalledWith(actionId, {
          commitmentIds: ["c9", "c8"],
          day: DAY2,
          expectedRevision: "b1",
        }),
      { timeout: 3_000 },
    );
    expect(client.saveMyTourOrder).toHaveBeenCalledTimes(3);
    window.history.replaceState({}, "", "/");
  });

  it("three moves during one slow save: the last save finishes the burst with a toast", async () => {
    stackRows();
    const client = fakeClient(
      myTour({
        windows: [
          tourWindow("w1", `${DAY}T07:00:00Z`, `${DAY}T09:00:00Z`, [
            stop(drop("c1", "Bäckerei Kern", "w1"), 1),
            stop(drop("c2", "Autohaus Nord", "w1"), 2),
            stop(drop("c3", "Praxis Süd", "w1"), 3),
          ]),
        ],
      }),
    );
    strictRevisions(client);
    const releaseFirst = holdNextSave(client);
    await renderTour(client);
    await keyboardMove("Praxis Süd", "ArrowUp");
    await pauseOver();
    // Save 1 runs; move 2 queues behind it, move 3 joins move 2.
    await keyboardMove("Praxis Süd", "ArrowUp");
    await pauseOver();
    await keyboardMove("Bäckerei Kern", "ArrowDown");
    await releaseFirst();
    await screen.findByText("Reihenfolge gespeichert.", undefined, {
      timeout: 3_000,
    });
    expect(
      vi
        .mocked(client.saveMyTourOrder)
        .mock.calls.map(([, body]) => [
          body.commitmentIds,
          body.expectedRevision,
        ]),
    ).toEqual([
      [["c1", "c3", "c2"], "r1"],
      [["c3", "c2", "c1"], "r2"],
    ]);
    expect(screen.getByRole("button", { name: "Rückgängig" })).toBeTruthy();
    // Nothing waits any more: no third save after another pause.
    await pauseOver();
    expect(client.saveMyTourOrder).toHaveBeenCalledTimes(2);
    expect(names()).toEqual(["Praxis Süd", "Autohaus Nord", "Bäckerei Kern"]);
  });

  it("a move while an undo waits is its own save with its own toast and Rückgängig", async () => {
    stackRows();
    const client = fakeClient(
      myTour({
        windows: [
          tourWindow("w1", `${DAY}T07:00:00Z`, `${DAY}T09:00:00Z`, [
            stop(drop("c1", "Bäckerei Kern", "w1"), 1),
            stop(drop("c2", "Autohaus Nord", "w1"), 2),
            stop(drop("c3", "Praxis Süd", "w1"), 3),
          ]),
        ],
      }),
    );
    strictRevisions(client);
    await renderTour(client);
    await keyboardMove("Praxis Süd", "ArrowUp");
    await screen.findByText("Reihenfolge gespeichert.", undefined, {
      timeout: 3_000,
    });
    const undo = screen.getByRole("button", { name: "Rückgängig" });
    const releaseSecond = holdNextSave(client);
    await keyboardMove("Praxis Süd", "ArrowUp");
    await pauseOver();
    // The undo waits behind save 2; a new move comes meanwhile.
    fireEvent.click(undo);
    await keyboardMove("Autohaus Nord", "ArrowUp");
    await releaseSecond();
    await screen.findByText(
      "Vorherige Reihenfolge wiederhergestellt.",
      undefined,
      { timeout: 3_000 },
    );
    // The first toast left with its "Rückgängig" click: this one is the
    // new move's.
    await screen.findByText("Reihenfolge gespeichert.", undefined, {
      timeout: 3_000,
    });
    expect(
      vi
        .mocked(client.saveMyTourOrder)
        .mock.calls.map(([, body]) => [
          body.commitmentIds,
          body.expectedRevision,
        ]),
    ).toEqual([
      [["c1", "c3", "c2"], "r1"],
      [["c3", "c1", "c2"], "r2"],
      [["c1", "c2", "c3"], "r3"],
      [["c2", "c1", "c3"], "r4"],
    ]);
    expect(
      screen.queryByText("Die Tour wurde inzwischen geändert."),
    ).toBeNull();
    // The new move's toast offers its own undo.
    expect(screen.getAllByRole("button", { name: "Rückgängig" })).toHaveLength(
      1,
    );
    expect(names()).toEqual(["Autohaus Nord", "Bäckerei Kern", "Praxis Süd"]);
  });

  it("back on a day whose released save still runs, a move takes that save's revision", async () => {
    stackRows();
    const DAY2 = "2099-12-06";
    const client = fakeClient({ ...myTour(), days: [DAY, DAY2] });
    const dayB = myTour({
      day: DAY2,
      windows: [
        tourWindow("w9", `${DAY2}T07:00:00Z`, `${DAY2}T09:00:00Z`, [
          stop(drop("c9", "Hotel Ost", "w9"), 1),
        ]),
      ],
    });
    const loadFirst = vi.mocked(client.getMyTour).getMockImplementation()!;
    vi.mocked(client.getMyTour).mockImplementation(
      async (action: string, query?: { day?: string | null }) =>
        query?.day === DAY2
          ? { ...dayB, days: [DAY, DAY2] }
          : loadFirst(action, query),
    );
    strictRevisions(client);
    const releaseFirst = holdNextSave(client);
    await renderTour(client);
    const chooseDay = async (value: string) => {
      fireEvent.click(screen.getByRole("button", { name: "Tour-Menü" }));
      fireEvent.change(await screen.findByTestId("tour-day-select"), {
        target: { value },
      });
    };
    await keyboardMove("Bäckerei Kern", "ArrowDown");
    // Day B: the move of day A goes out and waits for Core.
    await chooseDay(DAY2);
    await waitFor(() => expect(names()).toEqual(["Hotel Ost"]));
    expect(client.saveMyTourOrder).toHaveBeenCalledTimes(1);
    // Back on day A (still r1 there), a move before that save returns.
    await chooseDay(DAY);
    await waitFor(() =>
      expect(names()).toEqual(["Bäckerei Kern", "Autohaus Nord", "Praxis Süd"]),
    );
    await keyboardMove("Autohaus Nord", "ArrowUp");
    await releaseFirst();
    await waitFor(
      () => expect(client.saveMyTourOrder).toHaveBeenCalledTimes(2),
      { timeout: 3_000 },
    );
    expect(vi.mocked(client.saveMyTourOrder).mock.calls[1]![1]).toEqual({
      commitmentIds: ["c2", "c1", "c3"],
      day: DAY,
      expectedRevision: "r2",
    });
    await screen.findByText("Reihenfolge gespeichert.", undefined, {
      timeout: 3_000,
    });
    expect(
      screen.queryByText("Die Tour wurde inzwischen geändert."),
    ).toBeNull();
    window.history.replaceState({}, "", "/");
  });

  it("a failed undo drops the move waiting behind it: one error, no second save", async () => {
    stackRows();
    const client = fakeClient(
      myTour({
        windows: [
          tourWindow("w1", `${DAY}T07:00:00Z`, `${DAY}T09:00:00Z`, [
            stop(drop("c1", "Bäckerei Kern", "w1"), 1),
            stop(drop("c2", "Autohaus Nord", "w1"), 2),
            stop(drop("c3", "Praxis Süd", "w1"), 3),
          ]),
        ],
      }),
    );
    await renderTour(client);
    await keyboardMove("Praxis Süd", "ArrowUp");
    await screen.findByText("Reihenfolge gespeichert.", undefined, {
      timeout: 3_000,
    });
    const undo = screen.getByRole("button", { name: "Rückgängig" });
    const releaseSecond = holdNextSave(client);
    // The undo (third save) meets a change by the planner.
    vi.mocked(client.saveMyTourOrder).mockRejectedValueOnce(
      new ApiError(409, {
        code: "tour_revision_conflict",
        message: "Die Tour wurde inzwischen geändert.",
        requestId: "req-undo",
      }),
    );
    await keyboardMove("Praxis Süd", "ArrowUp");
    await pauseOver();
    fireEvent.click(undo);
    await keyboardMove("Autohaus Nord", "ArrowUp");
    await releaseSecond();
    await screen.findByText("Die Tour wurde inzwischen geändert.", undefined, {
      timeout: 3_000,
    });
    // The follower's pause runs out: it is not sent.
    await pauseOver();
    await pauseOver();
    expect(client.saveMyTourOrder).toHaveBeenCalledTimes(3);
    expect(
      screen.getAllByText("Die Tour wurde inzwischen geändert."),
    ).toHaveLength(1);
  });

  it("a day switch sends a waiting move of a tour already off screen, without undo", async () => {
    stackRows();
    const DAY2 = "2099-12-06";
    const client = fakeClient({ ...myTour(), days: [DAY, DAY2] });
    const { queries } = await renderTour(client);
    await keyboardMove("Bäckerei Kern", "ArrowDown");
    // A refetch takes the tour off the screen while the move waits.
    act(() => {
      queries.setQueryData<MyTourResponse>(
        ["my-tour", actionId, null],
        (current) => (current ? { ...current, tour: null } : current),
      );
    });
    await waitFor(() => expect(screen.queryByTestId("tour-stop")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Tour-Menü" }));
    fireEvent.change(await screen.findByTestId("tour-day-select"), {
      target: { value: DAY2 },
    });
    // Sent at the switch, not after the pause.
    await waitFor(
      () =>
        expect(client.saveMyTourOrder).toHaveBeenCalledWith(actionId, {
          commitmentIds: ["c2", "c1", "c3"],
          day: DAY,
          expectedRevision: "r1",
        }),
      { timeout: 300 },
    );
    await screen.findByText("Reihenfolge gespeichert.");
    expect(screen.queryByRole("button", { name: "Rückgängig" })).toBeNull();
    window.history.replaceState({}, "", "/");
  });

  it("Rückgängig while a newer move of the tour saves waits and sends its revision", async () => {
    stackRows();
    const client = fakeClient(
      myTour({
        windows: [
          tourWindow("w1", `${DAY}T07:00:00Z`, `${DAY}T09:00:00Z`, [
            stop(drop("c1", "Bäckerei Kern", "w1"), 1),
            stop(drop("c2", "Autohaus Nord", "w1"), 2),
            stop(drop("c3", "Praxis Süd", "w1"), 3),
          ]),
        ],
      }),
    );
    strictRevisions(client);
    await renderTour(client);
    await keyboardMove("Praxis Süd", "ArrowUp");
    await screen.findByText("Reihenfolge gespeichert.", undefined, {
      timeout: 3_000,
    });
    const undo = screen.getByRole("button", { name: "Rückgängig" });
    const releaseSecond = holdNextSave(client);
    await keyboardMove("Praxis Süd", "ArrowUp");
    await pauseOver();
    expect(client.saveMyTourOrder).toHaveBeenCalledTimes(2);
    fireEvent.click(undo);
    await releaseSecond();
    await screen.findByText(
      "Vorherige Reihenfolge wiederhergestellt.",
      undefined,
      { timeout: 3_000 },
    );
    expect(client.saveMyTourOrder).toHaveBeenLastCalledWith(actionId, {
      commitmentIds: ["c1", "c2", "c3"],
      day: DAY,
      expectedRevision: "r3",
    });
    expect(
      screen.queryByText("Die Tour wurde inzwischen geändert."),
    ).toBeNull();
    expect(names()).toEqual(["Bäckerei Kern", "Autohaus Nord", "Praxis Süd"]);
  });

  it("without the offline queue a save without answer says so and shows the server's order", async () => {
    stackRows();
    const client = fakeClient(myTour());
    vi.mocked(client.saveMyTourOrder).mockRejectedValueOnce(
      new TypeError("Failed to fetch"),
    );
    await renderTour(client);
    await keyboardMove("Bäckerei Kern", "ArrowDown");
    await waitFor(
      () =>
        expect(names()).toEqual([
          "Bäckerei Kern",
          "Autohaus Nord",
          "Praxis Süd",
        ]),
      { timeout: 3_000 },
    );
    expect(screen.queryByText(/Reihenfolge gemerkt/)).toBeNull();
    expect(screen.queryByText("Reihenfolge gespeichert.")).toBeNull();
  });

  it('conflict 409 shows "Die Tour wurde inzwischen geändert." and refetches', async () => {
    stackRows();
    const client = fakeClient(myTour());
    vi.mocked(client.saveMyTourOrder).mockRejectedValueOnce(
      new ApiError(409, {
        code: "tour_revision_conflict",
        message: "Die Tour wurde inzwischen geändert.",
        requestId: "req-1",
      }),
    );
    await renderTour(client);
    const loads = vi.mocked(client.getMyTour).mock.calls.length;
    await keyboardMove("Bäckerei Kern", "ArrowDown");
    await screen.findByText("Die Tour wurde inzwischen geändert.", undefined, {
      timeout: 3_000,
    });
    await waitFor(() =>
      expect(vi.mocked(client.getMyTour).mock.calls.length).toBeGreaterThan(
        loads,
      ),
    );
    // The server's order shows again.
    expect(names()).toEqual(["Bäckerei Kern", "Autohaus Nord", "Praxis Süd"]);
  });

  it("Geplante Reihenfolge wiederherstellen sits in the menu and sends an empty list", async () => {
    const client = fakeClient(
      myTour({ driverOrderedAt: "2099-12-05T06:00:00Z" }),
    );
    await renderTour(client);
    expect(screen.getByTestId("tour-bar-sub").textContent).toContain(
      "Eigene Reihenfolge",
    );
    fireEvent.click(screen.getByRole("button", { name: "Tour-Menü" }));
    fireEvent.click(await screen.findByTestId("tour-reset-order"));
    await screen.findByText("Es gilt wieder die Reihenfolge der Planung.");
    expect(client.saveMyTourOrder).toHaveBeenCalledWith(actionId, {
      commitmentIds: [],
      day: DAY,
      expectedRevision: "r1",
    });
    expect(screen.getByTestId("tour-bar-sub").textContent).not.toContain(
      "Eigene Reihenfolge",
    );
  });

  it("without an own order and with one day there is no menu", async () => {
    await renderTour(fakeClient(myTour()));
    expect(screen.queryByRole("button", { name: "Tour-Menü" })).toBeNull();
  });

  it("appended stop shows neu", async () => {
    const tour = myTour({ driverOrderedAt: "2099-12-05T06:00:00Z" });
    const windows = tour.tour!.windows;
    await renderTour(
      fakeClient(
        myTour({
          driverOrderedAt: "2099-12-05T06:00:00Z",
          windows: [
            windows[0]!,
            {
              ...windows[1]!,
              stops: [
                ...windows[1]!.stops,
                stop(drop("c4", "Kanzlei West", "w2"), 2, {
                  newForDriver: true,
                }),
              ],
            },
          ],
        }),
      ),
    );
    const rows = screen.getAllByTestId("tour-stop");
    const appended = rows.find((row) =>
      row.textContent?.includes("Kanzlei West"),
    )!;
    expect(within(appended).getByText("neu")).toBeTruthy();
    expect(rows.filter((row) => row.textContent?.includes("neu"))).toHaveLength(
      1,
    );
  });

  it("ended window shows Fenster vorbei", async () => {
    const day = "2020-12-05";
    await renderTour(
      fakeClient(
        myTour({
          day,
          windows: [
            tourWindow("w1", `${day}T07:00:00Z`, `${day}T09:00:00Z`, [
              stop(drop("c1", "Bäckerei Kern", "w1"), 1),
              stop(drop("c2", "Autohaus Nord", "w1"), 2),
              stop(
                drop("c5", "Hotel Ost", "w1", {
                  revision: 1,
                  state: "delivered",
                }),
                3,
              ),
            ]),
          ],
        }),
      ),
    );
    expect(within(card()).getByText("Fenster vorbei")).toBeTruthy();
    // The window label says it once; the rows stay short.
    expect(
      screen.getByRole("heading", { name: /08–10 Uhr.*Fenster vorbei/ }),
    ).toBeTruthy();
    expect(
      within(screen.getAllByTestId("tour-stop")[1]!).queryByText(
        "Fenster vorbei",
      ),
    ).toBeNull();
    expect(
      within(screen.getByTestId("tour-stop-done")).queryByText(
        "Fenster vorbei",
      ),
    ).toBeNull();
  });

  it("all done: the dock thanks the driver and done windows fold to one line", async () => {
    const delivered = { revision: 1, state: "delivered" as const };
    await renderTour(
      fakeClient(
        myTour({
          windows: [
            tourWindow("w1", `${DAY}T07:00:00Z`, `${DAY}T09:00:00Z`, [
              stop(drop("c1", "Bäckerei Kern", "w1", delivered), 1),
              stop(drop("c2", "Autohaus Nord", "w1", delivered), 2),
            ]),
          ],
        }),
      ),
      "tour-dock",
    );
    await screen.findByText("Alle 2 zugestellt. Danke!");
    expect(dock().textContent).toContain("Gib der Aktionsleitung Bescheid");
    const toggle = screen.getByRole("button", {
      name: /08–10 Uhr · alle 2 zugestellt/,
    });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByRole("meter").className).toContain("tone-ok");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getAllByTestId("tour-stop-done")).toHaveLength(2);
  });

  it("shows nothing offline and drops the cached tour", async () => {
    const client = fakeClient(myTour());
    const view = await renderTour(client);
    view.rerender(true);
    await screen.findByText(/Ohne Verbindung zeigen wir deine Tour nicht/);
    expect(screen.queryByTestId("tour-next-stop")).toBeNull();
    expect(screen.queryByTestId("tour-dock")).toBeNull();
    expect(
      view.queries.getQueryCache().findAll({ queryKey: ["my-tour"] }),
    ).toHaveLength(0);
  });

  describe("offline queue (§9)", () => {
    /** The device store's cache in memory, as IndexedDB keeps it. */
    class MemoryTourStore implements TourCacheStore {
      /** As an opened device store: the page writes Core's answer. */
      readonly open = true;
      readonly records = new Map<
        string,
        { kind: CacheKind; actionId: string; value: unknown; fetchedAt: string }
      >();
      async listCache(): Promise<CacheEntryInfo[]> {
        return [...this.records.values()].map(
          ({ actionId, fetchedAt, kind }) => ({ actionId, fetchedAt, kind }),
        );
      }
      async getCache<T>(
        kind: CacheKind,
        id: string,
      ): Promise<CachedValue<T> | undefined> {
        const record = this.records.get(`${kind}:${id}`);
        return record
          ? {
              fetchedAt: record.fetchedAt,
              value: structuredClone(record.value) as T,
            }
          : undefined;
      }
      async putCache(
        kind: CacheKind,
        id: string,
        value: unknown,
        fetchedAt: string,
      ) {
        this.records.set(`${kind}:${id}`, {
          actionId: id,
          fetchedAt,
          kind,
          value: structuredClone(value),
        });
      }
      async deleteCache(kind: CacheKind, id: string) {
        this.records.delete(`${kind}:${id}`);
      }
    }

    const stopQueues: (() => void)[] = [];
    afterEach(() => {
      for (const stop of stopQueues.splice(0)) stop();
    });

    /** Started offline from the device copy, with the queue of §9. */
    async function renderOffline(client: LeonAidApiClient) {
      const online = vi
        .spyOn(navigator, "onLine", "get")
        .mockReturnValue(false);
      const device = new MemoryTourStore();
      await saveTour(device, actionId, myTour(), new Date());
      const store = new MemoryQueueStore();
      const queue = new QueueController({
        send: (entry) => sendEntry(client, entry),
        store,
        userId: "anna",
      });
      stopQueues.push(queue.start());
      const runtime: OfflineRuntime = {
        enabled: true,
        queue,
        store: device as unknown as OfflineRuntime["store"],
      };
      const queries = new QueryClient({
        defaultOptions: { queries: { retry: false } },
      });
      const page = (offline: boolean) => (
        <QueryClientProvider client={queries}>
          <ToastProvider>
            <OfflineRuntimeContext.Provider value={runtime}>
              <MyTourPage
                actionId={actionId}
                client={client}
                offline={offline}
              />
            </OfflineRuntimeContext.Provider>
          </ToastProvider>
        </QueryClientProvider>
      );
      const view = render(page(true));
      await screen.findByTestId("tour-next-stop");
      return {
        entries: () => store.list(),
        reconnect: async () => {
          online.mockReturnValue(true);
          view.rerender(page(false));
          await act(async () => {
            window.dispatchEvent(new Event("online"));
          });
        },
      };
    }

    /** Started online with the queue of §9; the network can go later. */
    async function renderOnline(client: LeonAidApiClient) {
      const online = vi.spyOn(navigator, "onLine", "get").mockReturnValue(true);
      const device = new MemoryTourStore();
      const store = new MemoryQueueStore();
      const queue = new QueueController({
        send: (entry) => sendEntry(client, entry),
        store,
        userId: "anna",
      });
      stopQueues.push(queue.start());
      const runtime: OfflineRuntime = {
        enabled: true,
        queue,
        store: device as unknown as OfflineRuntime["store"],
      };
      const queries = new QueryClient({
        defaultOptions: { queries: { retry: false } },
      });
      const page = (offline: boolean) => (
        <QueryClientProvider client={queries}>
          <ToastProvider>
            <OfflineRuntimeContext.Provider value={runtime}>
              <MyTourPage
                actionId={actionId}
                client={client}
                offline={offline}
              />
            </OfflineRuntimeContext.Provider>
          </ToastProvider>
        </QueryClientProvider>
      );
      const view = render(page(false));
      await screen.findByTestId("tour-next-stop");
      // The page keeps Core's answer on the device.
      await waitFor(() => expect(device.records.size).toBe(1));
      return {
        entries: () => store.list(),
        /** The network goes; the app tells the page (lifecycle). */
        goOffline: () => {
          online.mockReturnValue(false);
          view.rerender(page(true));
        },
        /** The network goes, the page does not know yet. */
        dropNetwork: () => online.mockReturnValue(false),
        /** The network is back: the queue replays its entries. */
        reconnect: async () => {
          online.mockReturnValue(true);
          view.rerender(page(false));
          await act(async () => {
            window.dispatchEvent(new Event("online"));
          });
        },
      };
    }

    /**
     * Core for order saves, as delivery_tours.py: an order it already has
     * comes back without a revision check; any other needs the current
     * revision. `plan` shapes the next calls (no answer, no network).
     */
    function fakeCore(client: LeonAidApiClient) {
      const save = vi.mocked(client.saveMyTourOrder);
      const real = save.getMockImplementation()!;
      const state = { order: ["c1", "c2", "c3"], revision: "r1" };
      const conflicts: DeliveryTourOrderRequest[] = [];
      const plan: ((
        apply: () => Promise<DeliveryTourResponse>,
      ) => Promise<DeliveryTourResponse>)[] = [];
      const core = async (action: string, body: DeliveryTourOrderRequest) => {
        const same =
          body.commitmentIds.length === state.order.length &&
          body.commitmentIds.every((id, index) => id === state.order[index]);
        if (same) return (await client.getMyTour(action)).tour!;
        if (body.expectedRevision !== state.revision) {
          conflicts.push(body);
          throw new ApiError(409, {
            code: "tour_revision_conflict",
            message: "Die Tour wurde inzwischen geändert.",
            requestId: "req-core",
          });
        }
        const saved = await real(action, body);
        state.order = [...body.commitmentIds];
        state.revision = saved.revision;
        return saved;
      };
      save.mockImplementation(async (action, body) => {
        const step = plan.shift();
        const apply = () => core(action, body);
        return step ? step(apply) : apply();
      });
      return {
        conflicts,
        state,
        /** Core applies it, the answer never arrives. */
        lostAnswer: () => {
          let release = () => {};
          const held = new Promise<void>((resolve) => (release = resolve));
          plan.push(async (apply) => {
            await apply();
            await held;
            throw noNetwork();
          });
          return () => act(async () => release());
        },
        /** Core applies it once released, and answers. */
        slow: () => {
          let release = () => {};
          const held = new Promise<void>((resolve) => (release = resolve));
          plan.push(async (apply) => {
            await held;
            return apply();
          });
          return () => act(async () => release());
        },
        /** The request never reaches Core. */
        unreachable: () =>
          plan.push(async () => {
            throw noNetwork();
          }),
        /** The next call goes through as usual. */
        normal: () => plan.push((apply) => apply()),
      };
    }

    /** After the replay: nothing left in the queue, not even a conflict. */
    const replayed = (device: { entries: () => Promise<QueueEntry[]> }) =>
      waitFor(async () => expect(await device.entries()).toEqual([]), {
        timeout: 5_000,
      });

    const noNetwork = () => new TypeError("Failed to fetch");
    const threeStops = () =>
      myTour({
        windows: [
          tourWindow("w1", `${DAY}T07:00:00Z`, `${DAY}T09:00:00Z`, [
            stop(drop("c1", "Bäckerei Kern", "w1"), 1),
            stop(drop("c2", "Autohaus Nord", "w1"), 2),
            stop(drop("c3", "Praxis Süd", "w1"), 3),
          ]),
        ],
      });

    it("a move whose save gets no answer goes to the queue and stays on screen", async () => {
      stackRows();
      const client = fakeClient(threeStops());
      const device = await renderOnline(client);
      vi.mocked(client.saveMyTourOrder).mockRejectedValue(noNetwork());
      await keyboardMove("Praxis Süd", "ArrowUp");
      // The network drops during the pause.
      device.dropNetwork();
      await screen.findByText(
        "Reihenfolge gemerkt. Sie wird gesendet, sobald du online bist.",
        undefined,
        { timeout: 3_000 },
      );
      const entries = await device.entries();
      expect(entries).toHaveLength(1);
      const [entry] = entries;
      expect(entry?.kind === "tour-order" && entry.request).toEqual({
        commitmentIds: ["c1", "c3", "c2"],
        day: DAY,
        expectedRevision: "r1",
      });
      // It may be at Core already: a later move queues behind it.
      expect(entry?.everSent).toBe(true);
      expect(entry?.kind === "tour-order" && entry.fromOrder).toEqual([
        "c1",
        "c2",
        "c3",
      ]);
      expect(names()).toEqual(["Bäckerei Kern", "Praxis Süd", "Autohaus Nord"]);
      expect(screen.queryByText(/hat nicht geklappt/)).toBeNull();
    });

    it("an undo behind a save without answer goes to the queue too, not dropped", async () => {
      stackRows();
      const client = fakeClient(threeStops());
      const device = await renderOnline(client);
      await keyboardMove("Praxis Süd", "ArrowUp");
      await screen.findByText("Reihenfolge gespeichert.", undefined, {
        timeout: 3_000,
      });
      const undo = screen.getByRole("button", { name: "Rückgängig" });
      // From the second save on, no answer.
      let fail: () => void = () => {};
      const failed = new Promise<void>((resolve) => (fail = resolve));
      vi.mocked(client.saveMyTourOrder).mockImplementation(async () => {
        await failed;
        throw noNetwork();
      });
      await keyboardMove("Praxis Süd", "ArrowUp");
      await pauseOver();
      device.dropNetwork();
      fireEvent.click(undo);
      await act(async () => fail());
      await waitFor(
        async () => expect(await device.entries()).toHaveLength(2),
        { timeout: 3_000 },
      );
      const orders = (await device.entries()).map(
        (entry) => entry.kind === "tour-order" && entry.request.commitmentIds,
      );
      expect(orders).toEqual([
        ["c3", "c1", "c2"],
        ["c1", "c2", "c3"],
      ]);
      // The undo kept its meaning: no undo of the undo.
      expect(
        await screen.findByText("Vorherige Reihenfolge wiederhergestellt."),
      ).toBeTruthy();
      expect(screen.queryByText(/hat nicht geklappt/)).toBeNull();
      await waitFor(() =>
        expect(names()).toEqual([
          "Bäckerei Kern",
          "Autohaus Nord",
          "Praxis Süd",
        ]),
      );
    });

    it("an offline move behind a running save builds on its answer; Rückgängig shows the saved order", async () => {
      stackRows();
      const client = fakeClient(threeStops());
      const device = await renderOnline(client);
      const releaseSave = holdNextSave(client);
      await keyboardMove("Praxis Süd", "ArrowUp");
      await pauseOver();
      expect(client.saveMyTourOrder).toHaveBeenCalledTimes(1);
      // Offline while that save runs; the driver moves again.
      device.goOffline();
      await screen.findByTestId("tour-offline");
      await keyboardMove("Bäckerei Kern", "ArrowDown");
      await releaseSave();
      await screen.findByText(
        "Reihenfolge gemerkt. Sie wird gesendet, sobald du online bist.",
        undefined,
        { timeout: 3_000 },
      );
      const [entry] = await device.entries();
      // Core's answer (r2, its order), not the copy's revision.
      expect(entry?.kind === "tour-order" && entry.request).toEqual({
        commitmentIds: ["c3", "c1", "c2"],
        day: DAY,
        expectedRevision: "r2",
      });
      expect(entry?.kind === "tour-order" && entry.fromOrder).toEqual([
        "c1",
        "c3",
        "c2",
      ]);
      fireEvent.click(
        within(
          screen
            .getByText(
              "Reihenfolge gemerkt. Sie wird gesendet, sobald du online bist.",
            )
            .closest("[role=status], li, div")! as HTMLElement,
        ).getByRole("button", { name: "Rückgängig" }),
      );
      await waitFor(async () => expect(await device.entries()).toEqual([]));
      // Back at the order the driver saw: the saved one.
      await waitFor(() =>
        expect(names()).toEqual([
          "Bäckerei Kern",
          "Praxis Süd",
          "Autohaus Nord",
        ]),
      );
    });

    it("replay: a move during a save without answer ends at Core as the driver's last order", async () => {
      stackRows();
      const client = fakeClient(threeStops());
      const core = fakeCore(client);
      const device = await renderOnline(client);
      const answer = core.lostAnswer();
      await keyboardMove("Praxis Süd", "ArrowUp");
      await pauseOver();
      // Core has X; the driver moves on while no answer comes.
      await keyboardMove("Bäckerei Kern", "ArrowDown");
      device.dropNetwork();
      await answer();
      await screen.findByText(
        "Reihenfolge gemerkt. Sie wird gesendet, sobald du online bist.",
        undefined,
        { timeout: 3_000 },
      );
      const entries = await device.entries();
      expect(
        entries.map((entry) => [
          entry.kind === "tour-order" && entry.request.commitmentIds,
          entry.everSent ?? false,
        ]),
      ).toEqual([
        [["c1", "c3", "c2"], true],
        [["c3", "c1", "c2"], false],
      ]);
      await device.reconnect();
      await replayed(device);
      expect(core.state.order).toEqual(["c3", "c1", "c2"]);
      expect(core.conflicts).toEqual([]);
    });

    it("replay: an undo behind a diverted save ends at Core as the order before", async () => {
      stackRows();
      const client = fakeClient(threeStops());
      const core = fakeCore(client);
      const device = await renderOnline(client);
      core.normal();
      await keyboardMove("Praxis Süd", "ArrowUp");
      await screen.findByText("Reihenfolge gespeichert.", undefined, {
        timeout: 3_000,
      });
      const undo = screen.getByRole("button", { name: "Rückgängig" });
      const answer = core.lostAnswer();
      core.unreachable();
      await keyboardMove("Praxis Süd", "ArrowUp");
      await pauseOver();
      device.dropNetwork();
      fireEvent.click(undo);
      await answer();
      await waitFor(
        async () => expect(await device.entries()).toHaveLength(2),
        { timeout: 3_000 },
      );
      await device.reconnect();
      await replayed(device);
      expect(core.state.order).toEqual(["c1", "c2", "c3"]);
      expect(core.conflicts).toEqual([]);
    });

    it("replay: two offline moves behind a running save both reach Core", async () => {
      stackRows();
      const client = fakeClient(threeStops());
      const core = fakeCore(client);
      const device = await renderOnline(client);
      const release = core.slow();
      await keyboardMove("Praxis Süd", "ArrowUp");
      await pauseOver();
      device.goOffline();
      await screen.findByTestId("tour-offline");
      await keyboardMove("Praxis Süd", "ArrowUp");
      // The first offline move shows at once; the second builds on it.
      expect(names()).toEqual(["Praxis Süd", "Bäckerei Kern", "Autohaus Nord"]);
      await keyboardMove("Autohaus Nord", "ArrowUp");
      expect(names()).toEqual(["Praxis Süd", "Autohaus Nord", "Bäckerei Kern"]);
      await release();
      await screen.findByText(
        "Reihenfolge gemerkt. Sie wird gesendet, sobald du online bist.",
        undefined,
        { timeout: 3_000 },
      );
      const [entry] = await device.entries();
      expect(entry?.kind === "tour-order" && entry.request).toEqual({
        commitmentIds: ["c3", "c2", "c1"],
        day: DAY,
        expectedRevision: "r2",
      });
      expect(names()).toEqual(["Praxis Süd", "Autohaus Nord", "Bäckerei Kern"]);
      await device.reconnect();
      await replayed(device);
      expect(core.state.order).toEqual(["c3", "c2", "c1"]);
      expect(core.conflicts).toEqual([]);
    });

    /** The dock remounts per stop: read it fresh on every try. */
    const dockShows = (name: string) =>
      waitFor(() =>
        expect(
          within(card()).getByRole("heading", { level: 2 }).textContent,
        ).toBe(name),
      );

    const kinds = (entries: QueueEntry[]) => entries.map((entry) => entry.kind);

    it("Zugestellt offline is queued and shows at once; Rückgängig leaves no entry", async () => {
      const client = fakeClient(myTour());
      const device = await renderOffline(client);
      expect(screen.getByTestId("tour-offline").textContent).toContain(
        "speichert LeonAid auf diesem Gerät",
      );
      fireEvent.click(
        within(card()).getByRole("button", { name: "Zugestellt" }),
      );
      expect(
        await screen.findByText(
          "Bäckerei Kern: zugestellt. Wird gesendet, sobald du online bist.",
        ),
      ).toBeTruthy();
      // The dock moves on; the stop shows done and the count follows.
      await dockShows("Autohaus Nord");
      expect(screen.getByTestId("tour-stop-done").textContent).toContain(
        "Bäckerei Kern",
      );
      expect(screen.getByTestId("tour-progress").textContent).toBe("1/3");
      const [entry] = await device.entries();
      expect(entry?.kind === "delivery-state" && entry.request).toEqual({
        delivered: true,
        expectedRevision: 0,
        missed: false,
      });
      // "Nicht da" on the next stop goes the same way.
      fireEvent.click(
        within(card()).getByRole("button", { name: /^Nicht da/ }),
      );
      await dockShows("Praxis Süd");
      expect(kinds(await device.entries())).toEqual([
        "delivery-state",
        "delivery-state",
      ]);
      // Undo of the first mark: the unsent entry goes, the stop is open.
      fireEvent.click(
        within(
          screen
            .getByText(
              "Bäckerei Kern: zugestellt. Wird gesendet, sobald du online bist.",
            )
            .closest("[role=status], li, div")! as HTMLElement,
        ).getByRole("button", { name: "Rückgängig" }),
      );
      await dockShows("Bäckerei Kern");
      const left = await device.entries();
      expect(
        left.map((item) => item.kind === "delivery-state" && item.commitmentId),
      ).toEqual(["c2"]);
      // The unsent mark is gone: nothing is promised to be sent.
      expect(
        await screen.findByText("Bäckerei Kern ist wieder offen."),
      ).toBeTruthy();
      expect(
        screen.queryByText(
          "Bäckerei Kern ist wieder offen. Wird gesendet, sobald du online bist.",
        ),
      ).toBeNull();
      expect(client.setDeliveryState).not.toHaveBeenCalled();
    });

    it("Rückgängig of a move Core already has sends Core's new revision", async () => {
      stackRows();
      const client = fakeClient(myTour());
      // Core refuses an order against an old revision, as it does.
      const save = vi.mocked(client.saveMyTourOrder).getMockImplementation()!;
      let revision = "r1";
      vi.mocked(client.saveMyTourOrder).mockImplementation(
        async (action: string, body: DeliveryTourOrderRequest) => {
          if (body.expectedRevision !== revision) {
            throw new ApiError(409, {
              code: "tour_revision_conflict",
              message: "Die Tour wurde inzwischen geändert.",
              requestId: "r",
            });
          }
          const saved = await save(action, body);
          revision = saved.revision;
          return saved;
        },
      );
      const device = await renderOffline(client);
      await keyboardMove("Bäckerei Kern", "ArrowDown");
      await screen.findByText(
        "Reihenfolge gemerkt. Sie wird gesendet, sobald du online bist.",
      );
      await device.reconnect();
      await waitFor(async () => expect(await device.entries()).toEqual([]));
      // The page reloaded Core's tour (revision r2) after the send.
      await waitFor(() =>
        expect(
          vi.mocked(client.getMyTour).mock.calls.length,
        ).toBeGreaterThanOrEqual(2),
      );
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 50));
      });
      fireEvent.click(screen.getByRole("button", { name: "Rückgängig" }));
      await waitFor(() =>
        expect(client.saveMyTourOrder).toHaveBeenCalledTimes(2),
      );
      expect(vi.mocked(client.saveMyTourOrder).mock.calls[1]![1]).toEqual({
        commitmentIds: ["c1", "c2", "c3"],
        day: DAY,
        expectedRevision: "r2",
      });
      await waitFor(async () => expect(await device.entries()).toEqual([]));
      await waitFor(() =>
        expect(names()).toEqual([
          "Bäckerei Kern",
          "Autohaus Nord",
          "Praxis Süd",
        ]),
      );
    });

    it("someone who drives for no action sees that, also offline", async () => {
      vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
      const queue = new QueueController({
        send: async () => {
          throw new Error("nothing is sent");
        },
        store: new MemoryQueueStore(),
        userId: "klara",
      });
      stopQueues.push(queue.start());
      render(
        <QueryClientProvider client={new QueryClient()}>
          <ToastProvider>
            <OfflineRuntimeContext.Provider
              value={{
                enabled: true,
                queue,
                store:
                  new MemoryTourStore() as unknown as OfflineRuntime["store"],
              }}
            >
              <MyTourPage actionId="" client={fakeClient(myTour())} offline />
            </OfflineRuntimeContext.Provider>
          </ToastProvider>
        </QueryClientProvider>,
      );
      expect(
        await screen.findByText(
          "Dir ist noch keine Aktion als Ausfahrer zugeordnet.",
        ),
      ).toBeTruthy();
    });

    it("a move offline is queued, never shown as saved, and replays after reconnect", async () => {
      stackRows();
      const client = fakeClient(myTour());
      const device = await renderOffline(client);
      await keyboardMove("Bäckerei Kern", "ArrowDown");
      await waitFor(() =>
        expect(names()).toEqual([
          "Autohaus Nord",
          "Bäckerei Kern",
          "Praxis Süd",
        ]),
      );
      expect(
        await screen.findByText(
          "Reihenfolge gemerkt. Sie wird gesendet, sobald du online bist.",
        ),
      ).toBeTruthy();
      expect(screen.queryByText("Reihenfolge gespeichert.")).toBeNull();
      const [entry] = await device.entries();
      expect(entry?.kind === "tour-order" && entry.request).toEqual({
        commitmentIds: ["c2", "c1", "c3"],
        day: DAY,
        expectedRevision: "r1",
      });
      // Zugestellt for the new first stop, still offline.
      fireEvent.click(
        within(card()).getByRole("button", { name: "Zugestellt" }),
      );
      await dockShows("Bäckerei Kern");
      expect(client.saveMyTourOrder).not.toHaveBeenCalled();

      await device.reconnect();
      await waitFor(async () => expect(await device.entries()).toEqual([]));
      expect(client.saveMyTourOrder).toHaveBeenCalledWith(
        actionId,
        { commitmentIds: ["c2", "c1", "c3"], day: DAY, expectedRevision: "r1" },
        expect.anything(),
      );
      expect(client.setDeliveryState).toHaveBeenCalledWith(
        actionId,
        "c2",
        { delivered: true, expectedRevision: 2, missed: false },
        expect.anything(),
      );
      // Core's tour now holds both; the page shows it, online.
      await waitFor(() =>
        expect(screen.queryByTestId("tour-offline")).toBeNull(),
      );
      expect(names()).toEqual(["Bäckerei Kern", "Praxis Süd"]);
      expect(screen.getByTestId("tour-progress").textContent).toBe("1/3");
    });
  });

  describe("map (§7.2, D17)", () => {
    /** Bäckerei Kern and Praxis Süd have pins; Autohaus Nord has none. */
    function located() {
      const tour = myTour({
        windows: [
          tourWindow("w1", `${DAY}T07:00:00Z`, `${DAY}T09:00:00Z`, [
            stop(drop("c1", "Bäckerei Kern", "w1"), 1, {
              lat: 47.76,
              lon: 11.56,
            }),
            stop(drop("c2", "Autohaus Nord", "w1", { revision: 2 }), 2),
          ]),
          tourWindow("w2", `${DAY}T09:00:00Z`, `${DAY}T11:00:00Z`, [
            stop(drop("c3", "Praxis Süd", "w2"), 1, {
              lat: 47.77,
              lon: 11.57,
            }),
          ]),
        ],
      });
      return {
        ...tour,
        startPoint: {
          address: "Marktstraße 1, 83646 Bad Tölz",
          label: "Lions-Halle",
          lat: 47.75,
          lon: 11.55,
          locating: false,
        },
      };
    }
    /** Leaflet loads on the first map: wait for the pins. */
    const pinsOf = async (element: Element) => {
      await waitFor(() =>
        expect(element.querySelector(".tour-pin[data-pin-id]")).toBeTruthy(),
      );
      return pinsIn(element);
    };
    const pinsIn = (element: Element) =>
      [...element.querySelectorAll<HTMLElement>(".tour-pin[data-pin-id]")]
        .map((pin) => [pin.dataset.pinId, pin.textContent])
        .sort();

    afterEach(() => {
      window.history.replaceState(null, "", "/");
    });

    it("the dock shows only the stop's pin on a still map (Ruling 17); navigation uses the pin", async () => {
      await renderTour(fakeClient(located()));
      const map = within(card()).getByTestId("tour-map");
      expect(await pinsOf(map)).toEqual([["stop", "1"]]);
      // Street level at the house: the start point stays out of the dock.
      expect(map.querySelector(".tour-pin--start")).toBeNull();
      expect(map.querySelector(".leaflet-control-zoom")).toBeNull();
      expect(map.textContent).toContain("© OpenStreetMap-Mitwirkende");
      expect(
        within(card())
          .getByRole("link", { name: "In OpenStreetMap öffnen" })
          .getAttribute("href"),
      ).toBe(
        "https://www.openstreetmap.org/?mlat=47.76&mlon=11.56#map=18/47.76/11.56",
      );
      fireEvent.click(mapsChoice());
      expectProviderTargets("47.76,11.56");
    });

    it("Karte shows numbered pins in effective order, the start and a line through the open stops", async () => {
      const client = fakeClient(located());
      await renderTour(client);
      const toggle = screen.getByRole("button", { name: "Karte" });
      expect(toggle.getAttribute("aria-pressed")).toBe("false");
      fireEvent.click(toggle);
      const view = await screen.findByTestId("tour-mapview");
      expect(toggle.getAttribute("aria-pressed")).toBe("true");
      expect(window.location.search).toBe("?view=map");
      // Autohaus Nord has no pin; numbers follow the list (1, 2, 3).
      expect(await pinsOf(view)).toEqual([
        ["c1", "1"],
        ["c3", "3"],
      ]);
      expect(view.querySelector(".tour-pin--start")).toBeTruthy();
      expect(view.querySelector("path.tour-line")).toBeTruthy();
      expect(
        view
          .querySelector('[data-pin-id="c1"]')
          ?.classList.contains("is-selected"),
      ).toBe(true);
      // No list, but the next stop stays at hand.
      expect(screen.queryByTestId("tour-stop")).toBeNull();
      expect(
        within(card()).getByRole("heading", { name: "Bäckerei Kern" }),
      ).toBeTruthy();
      expect(
        within(card()).getByRole("button", { name: "Zugestellt" }),
      ).toBeTruthy();

      fireEvent.click(view.querySelector('[data-pin-id="c3"]')!);
      expect(
        within(card()).getByRole("heading", { name: "Praxis Süd" }),
      ).toBeTruthy();
      // The sheet has the same buttons, but no second map.
      expect(
        within(card()).getByRole("button", { name: "Zugestellt" }),
      ).toBeTruthy();
      expect(within(card()).queryByTestId("tour-map")).toBeNull();
      fireEvent.click(mapsChoice());
      expectProviderTargets("47.77,11.57");
      fireEvent.click(view.querySelector('[data-pin-id="c1"]')!);
      expect(mapsChoice().getAttribute("aria-expanded")).toBe("false");
      fireEvent.click(mapsChoice());
      expectProviderTargets("47.76,11.56");
      fireEvent.click(
        within(dock()).getByRole("button", { name: "Stoppkarte schließen" }),
      );
      expect(screen.queryByTestId("tour-dock")).toBeNull();
      // Closed for a full map, and back with one tap; focus goes along.
      const reopen = screen.getByRole("button", { name: "Nächster Stopp" });
      expect(document.activeElement).toBe(reopen);
      fireEvent.click(reopen);
      expect(document.activeElement).toBe(
        within(card()).getByRole("heading", { name: "Bäckerei Kern" }),
      );

      fireEvent.click(toggle);
      expect(await screen.findAllByTestId("tour-stop")).toHaveLength(3);
      expect(window.location.search).toBe("");
    });

    it("a tap on the dock map opens the map view with that stop in the sheet", async () => {
      await renderTour(fakeClient(located()));
      fireEvent.click(
        within(card()).getByRole("button", { name: "Karte groß öffnen" }),
      );
      expect(await screen.findByTestId("tour-mapview")).toBeTruthy();
      expect(
        within(card()).getByRole("heading", { name: "Bäckerei Kern" }),
      ).toBeTruthy();
    });

    it.each(["missed", "cancelled", "closed", "no destination"] as const)(
      "does not offer navigation for a %s stop",
      async (kind) => {
        const first = drop("c1", "Bäckerei Kern", "w1", {
          ...(kind === "no destination" ? { address: null } : {}),
          ...(kind === "missed" ? { state: "missed" } : {}),
          ...(kind === "cancelled" ? { orderStatus: "cancelled" } : {}),
        });
        const window = tourWindow(
          "w1",
          `${DAY}T07:00:00Z`,
          `${DAY}T09:00:00Z`,
          [
            stop(
              first,
              1,
              kind === "no destination" ? {} : { lat: 47.76, lon: 11.56 },
            ),
          ],
        );
        await renderTour(
          fakeClient(
            myTour({ windows: [{ ...window, closed: kind === "closed" }] }),
          ),
          "tour-dock",
        );
        if (kind !== "no destination") {
          fireEvent.click(screen.getByRole("button", { name: "Karte" }));
          const view = await screen.findByTestId("tour-mapview");
          await pinsOf(view);
          fireEvent.click(view.querySelector('[data-pin-id="c1"]')!);
          expect(
            screen.getByRole("heading", { name: "Bäckerei Kern" }),
          ).toBeTruthy();
        }
        expect(
          screen.queryByRole("button", { name: "In Karten öffnen" }),
        ).toBeNull();
        expect(
          screen.queryByRole("link", { name: /Apple Karten|Google Maps/ }),
        ).toBeNull();
      },
    );

    it("a done stop's pin opens a sheet with Rückgängig", async () => {
      const tour = located();
      const client = fakeClient({
        ...tour,
        tour: {
          ...tour.tour!,
          windows: tour.tour!.windows.map((item) => ({
            ...item,
            stops: item.stops.map((entry) =>
              entry.drop.commitmentId === "c1"
                ? { ...entry, drop: { ...entry.drop, state: "delivered" } }
                : entry,
            ),
          })),
        },
      });
      await renderTour(client);
      fireEvent.click(screen.getByRole("button", { name: "Karte" }));
      const view = await screen.findByTestId("tour-mapview");
      await pinsOf(view);
      const done = view.querySelector('[data-pin-id="c1"]')!;
      expect(done.classList.contains("tour-pin--done")).toBe(true);
      fireEvent.click(done);
      const sheet = screen.getByTestId("tour-done-sheet");
      expect(
        within(sheet).queryByRole("button", { name: "In Karten öffnen" }),
      ).toBeNull();
      fireEvent.click(
        within(sheet).getByRole("button", { name: "Rückgängig" }),
      );
      await waitFor(() =>
        expect(client.setDeliveryState).toHaveBeenCalledWith(actionId, "c1", {
          delivered: false,
          expectedRevision: 0,
          missed: false,
        }),
      );
    });

    it("the device location is opt-in and stays in the browser", async () => {
      const watchPosition = vi.fn(() => 3);
      const clearWatch = vi.fn();
      Object.defineProperty(navigator, "geolocation", {
        configurable: true,
        value: { clearWatch, watchPosition },
      });
      await renderTour(fakeClient(located()));
      fireEvent.click(screen.getByRole("button", { name: "Karte" }));
      await pinsOf(await screen.findByTestId("tour-mapview"));
      expect(watchPosition).not.toHaveBeenCalled();
      const locate = screen.getByRole("button", { name: "Mein Standort" });
      fireEvent.click(locate);
      expect(locate.getAttribute("aria-pressed")).toBe("true");
      expect(watchPosition).toHaveBeenCalledTimes(1);
      fireEvent.click(locate);
      expect(clearWatch).toHaveBeenCalledWith(3);
    });
  });
});

describe("PWA delivery route", () => {
  const identity = {
    actionMemberships: [],
    globalRoles: [],
    userId: "anna",
  } as unknown as CurrentIdentityResponse;

  it("waits for the flag: with delivery.tours on the board never loads", async () => {
    let answer: (value: unknown) => void = () => {};
    const client = fakeClient(myTour());
    const getDeliveryBoard = vi.fn();
    Object.assign(client, {
      getDeliveryBoard,
      getFeatureFlagEvaluations: vi.fn(
        () => new Promise((resolve) => (answer = resolve)),
      ),
    });
    const seen: (boolean | null)[] = [];
    function Probe() {
      seen.push(useLeonAidSettledFlag(FEATURE_FLAGS.deliveryTours));
      return null;
    }
    const queries = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={queries}>
        <ToastProvider>
          <FeatureFlagProvider
            client={client}
            identity={identity}
            surface="pwa"
          >
            <Probe />
            <PwaDeliveryPage
              actionId={actionId}
              client={client}
              offline={false}
            />
          </FeatureFlagProvider>
        </ToastProvider>
      </QueryClientProvider>,
    );
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(screen.queryByTestId("tour-next-stop")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Auslieferung" })).toBeNull();
    await act(async () => {
      answer({ flags: [{ enabled: true, key: "delivery.tours" }] });
    });
    await screen.findByTestId("tour-next-stop");
    expect(getDeliveryBoard).not.toHaveBeenCalled();
    // The nav label reads the same value: unknown, then on, never off.
    expect(seen[0]).toBeNull();
    expect(seen.at(-1)).toBe(true);
    expect(seen).not.toContain(false);
  });

  it("a driver-only user lands on the tour at /app/ with the flag on", async () => {
    window.history.replaceState({}, "", `/app/?action=${actionId}`);
    const client = fakeClient(myTour());
    const flags = (enabled: boolean) =>
      Object.assign(client, {
        getFeatureFlagEvaluations: vi.fn(async () => ({
          flags: enabled ? [{ enabled: true, key: "delivery.tours" }] : [],
        })),
      });
    const start = () => (
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <ToastProvider>
          <FeatureFlagProvider
            client={client}
            identity={identity}
            surface="pwa"
          >
            <PwaDriverStart fallback={<p>Start page</p>} />
          </FeatureFlagProvider>
        </ToastProvider>
      </QueryClientProvider>
    );
    flags(true);
    const view = render(start());
    // Never the acquirer start page while the flag loads ...
    expect(screen.queryByText("Start page")).toBeNull();
    // The URL moves in an effect after the render: wait for it.
    await waitFor(() =>
      expect(`${window.location.pathname}${window.location.search}`).toBe(
        `/app/delivery?action=${actionId}`,
      ),
    );
    // ... nor once it is on: the skeleton waits for the route.
    expect(screen.queryByText("Start page")).toBeNull();
    expect(view.container.querySelector(".delivery")).not.toBeNull();
    view.unmount();

    window.history.replaceState({}, "", "/app/");
    flags(false);
    render(start());
    await screen.findByText("Start page");
    expect(window.location.pathname).toBe("/app/");
  });

  it("after the driver start moves to the delivery route the tour loads once", async () => {
    window.history.replaceState({}, "", `/app/?action=${actionId}`);
    const client = fakeClient(myTour());
    Object.assign(client, {
      getFeatureFlagEvaluations: vi.fn(async () => ({
        flags: [{ enabled: true, key: "delivery.tours" }],
      })),
    });
    // Where the tour page was when it loaded: under the delivery route only.
    const loadedAt: string[] = [];
    const load = vi.mocked(client.getMyTour).getMockImplementation()!;
    vi.mocked(client.getMyTour).mockImplementation(async (...args) => {
      loadedAt.push(window.location.pathname);
      return load(...args);
    });
    // As the PWA app: the route follows the URL.
    function Shell() {
      useLocationHref();
      return window.location.pathname === "/app/delivery" ? (
        <PwaDeliveryPage actionId={actionId} client={client} offline={false} />
      ) : (
        <PwaDriverStart fallback={<p>Start page</p>} />
      );
    }
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <ToastProvider>
          <FeatureFlagProvider
            client={client}
            identity={identity}
            surface="pwa"
          >
            <Shell />
          </FeatureFlagProvider>
        </ToastProvider>
      </QueryClientProvider>,
    );
    await screen.findByTestId("tour-next-stop");
    expect(window.location.pathname).toBe("/app/delivery");
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(client.getMyTour).toHaveBeenCalledTimes(1);
    expect(loadedAt).toEqual(["/app/delivery"]);
    window.history.replaceState({}, "", "/");
  });

  it("driver standing follows the roles in the selected action", () => {
    const memberships = [
      { actionId: "a1", role: "driver" },
      { actionId: "a2", role: "driver" },
      { actionId: "a2", role: "acquirer" },
    ];
    expect(driverStanding(memberships, "a1")).toEqual({
      driver: true,
      driverOnly: true,
    });
    expect(driverStanding(memberships, "a2")).toEqual({
      driver: true,
      driverOnly: false,
    });
    // No ?action=: the first membership.
    expect(driverStanding(memberships, "")).toEqual({
      driver: true,
      driverOnly: true,
    });
    expect(driverStanding([{ actionId: "a3", role: "acquirer" }], "")).toEqual({
      driver: false,
      driverOnly: false,
    });
    expect(driverStanding([], "")).toEqual({
      driver: false,
      driverOnly: false,
    });
  });

  it("shows the board when the flag is off", async () => {
    const client = fakeClient(myTour());
    const getDeliveryBoard = vi.fn(async () => ({
      actionId,
      actionName: "Krapfentaxi",
      day: null,
      days: [],
      drivers: [],
      followUpTasks: false,
      manager: false,
      timezone: "Europe/Berlin",
      windows: [],
    }));
    Object.assign(client, {
      getDeliveryBoard,
      getFeatureFlagEvaluations: vi.fn(async () => ({ flags: [] })),
    });
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <ToastProvider>
          <FeatureFlagProvider
            client={client}
            identity={identity}
            surface="pwa"
          >
            <PwaDeliveryPage
              actionId={actionId}
              client={client}
              offline={false}
            />
          </FeatureFlagProvider>
        </ToastProvider>
      </QueryClientProvider>,
    );
    await screen.findByRole("heading", { name: "Auslieferung" });
    await waitFor(() => expect(getDeliveryBoard).toHaveBeenCalled());
    expect(client.getMyTour).not.toHaveBeenCalled();
  });

  function renderRoute(client: LeonAidApiClient, offline = false) {
    const queries = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={queries}>
        <ToastProvider>
          <FeatureFlagProvider
            client={client}
            identity={identity}
            surface="pwa"
          >
            <PwaDeliveryPage
              actionId={actionId}
              client={client}
              offline={offline}
            />
          </FeatureFlagProvider>
        </ToastProvider>
      </QueryClientProvider>,
    );
    return queries;
  }

  it("settles all flags off when the app opens offline without flags", async () => {
    onlineManager.setOnline(false);
    try {
      const client = fakeClient(myTour());
      Object.assign(client, {
        getDeliveryBoard: vi.fn(),
        // What fetch does without a network.
        getFeatureFlagEvaluations: vi.fn(async () => {
          throw new TypeError("Failed to fetch");
        }),
      });
      renderRoute(client, true);
      // Flag off: the board's offline notice, not an endless skeleton.
      await screen.findByText(/Ohne Verbindung zeigen wir keine Lieferungen/);
      expect(client.getMyTour).not.toHaveBeenCalled();
    } finally {
      onlineManager.setOnline(true);
    }
  });

  it("settles all flags off when OpenFeature refuses the values", async () => {
    vi.spyOn(
      TypedInMemoryProvider.prototype,
      "putConfiguration",
    ).mockRejectedValue(new Error("refused"));
    const client = fakeClient(myTour());
    const getDeliveryBoard = vi.fn(async () => ({
      actionId,
      actionName: "Krapfentaxi",
      day: null,
      days: [],
      drivers: [],
      followUpTasks: false,
      manager: false,
      timezone: "Europe/Berlin",
      windows: [],
    }));
    Object.assign(client, {
      getDeliveryBoard,
      getFeatureFlagEvaluations: vi.fn(async () => ({
        flags: [{ enabled: true, key: "delivery.tours" }],
      })),
    });
    renderRoute(client);
    // Flag off: the board, not an endless skeleton and not the tour.
    await screen.findByRole("heading", { name: "Auslieferung" });
    await waitFor(() => expect(getDeliveryBoard).toHaveBeenCalled());
    expect(client.getMyTour).not.toHaveBeenCalled();
  });

  it("keeps the page mounted while the flags reload", async () => {
    const client = fakeClient(myTour());
    const evaluations = vi.fn(async () => ({
      flags: [{ enabled: true, key: "delivery.tours" }],
    }));
    Object.assign(client, {
      getDeliveryBoard: vi.fn(),
      getFeatureFlagEvaluations: evaluations,
    });
    const queries = renderRoute(client);
    await screen.findByTestId("tour-next-stop");
    const loads = vi.mocked(client.getMyTour).mock.calls.length;
    const reload = async () => {
      const before = evaluations.mock.calls.length;
      await act(() =>
        queries.invalidateQueries({ queryKey: ["feature-flags"] }),
      );
      await waitFor(() =>
        expect(evaluations.mock.calls.length).toBeGreaterThan(before),
      );
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 20));
      });
    };
    // Same result, then a changed one: the tour stays, nothing reloads it.
    await reload();
    evaluations.mockResolvedValue({
      flags: [
        { enabled: true, key: "delivery.tours" },
        { enabled: true, key: "admin.preview_notice" },
      ],
    });
    await reload();
    expect(screen.getByTestId("tour-next-stop")).toBeTruthy();
    expect(vi.mocked(client.getMyTour).mock.calls.length).toBe(loads);
    expect(client.getDeliveryBoard).not.toHaveBeenCalled();
  });
});
