import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  LeonAidApiClient,
  type AcquisitionActivityWorkItemResponse,
  type CurrentIdentityResponse,
} from "@leonaid/api-client";
import { HotkeyProvider, ToastProvider } from "@leonaid/ui";

import { AcquisitionAdminPage } from "../../../packages/features/src/acquisition/acquisition-admin";
import {
  formatSponsorSort,
  parseSponsorSort,
  sortSponsors,
  toggleSponsorSort,
} from "../../../packages/features/src/acquisition/sponsor-sort";
import { SponsorWorkspace } from "../../../packages/features/src/acquisition/sponsor-workspace";

const actionId = "20000000-0000-4000-8000-000000000001";

function item(
  name: string,
  changes: Partial<AcquisitionActivityWorkItemResponse> = {},
): AcquisitionActivityWorkItemResponse {
  return {
    assignedAcquirers: [],
    assignmentId: `assignment-${name}`,
    city: null,
    contactName: null,
    dueAt: null,
    email: null,
    nextAction: null,
    partyDisplayName: name,
    partyId: `party-${name}`,
    partyKind: "company",
    phone: null,
    postalCode: null,
    priority: 0,
    revision: 1,
    status: "open",
    suppressedChannels: [],
    urgency: "none",
    ...changes,
  };
}

const names = (items: readonly AcquisitionActivityWorkItemResponse[]) =>
  items.map((entry) => entry.partyDisplayName);

// The server's order: due date first, then priority.
const board = [
  item("Zahnarzt Müller", {
    dueAt: "2027-01-05T09:00:00Z",
    status: "contacted",
    postalCode: "97072",
    city: "Würzburg",
    assignedAcquirers: [{ displayName: "Ralf", userId: "r" }],
  }),
  item("autohaus Ost", {
    dueAt: "2027-01-07T09:00:00Z",
    status: "committed",
    postalCode: "97070",
    city: "Würzburg",
    assignedAcquirers: [{ displayName: "Christine", userId: "c" }],
  }),
  item("Ärztehaus 10", { status: "open" }),
  item("Ärztehaus 9", { status: "declined", postalCode: "97299" }),
];

describe("sponsor sort orders", () => {
  it("keeps the server's order by default and sorts names the German way", () => {
    expect(names(sortSponsors(board, parseSponsorSort(null)))).toEqual(
      names(board),
    );
    // Case and umlauts are ignored, numbers count as numbers.
    expect(
      names(sortSponsors(board, { key: "name", direction: "asc" })),
    ).toEqual([
      "Ärztehaus 9",
      "Ärztehaus 10",
      "autohaus Ost",
      "Zahnarzt Müller",
    ]);
    expect(
      names(sortSponsors(board, { key: "name", direction: "desc" })),
    ).toEqual([
      "Zahnarzt Müller",
      "autohaus Ost",
      "Ärztehaus 10",
      "Ärztehaus 9",
    ]);
  });

  it("puts missing values last in both directions", () => {
    for (const direction of ["asc", "desc"] as const) {
      const sorted = names(sortSponsors(board, { key: "place", direction }));
      expect(sorted.at(-1)).toBe("Ärztehaus 10");
      const byAcquirer = names(
        sortSponsors(board, { key: "acquirer", direction }),
      );
      expect(byAcquirer.slice(2).sort()).toEqual([
        "Ärztehaus 10",
        "Ärztehaus 9",
      ]);
    }
    expect(
      names(sortSponsors(board, { key: "due", direction: "desc" })),
    ).toEqual([
      "autohaus Ost",
      "Zahnarzt Müller",
      "Ärztehaus 10",
      "Ärztehaus 9",
    ]);
  });

  it("sorts status in pipeline order", () => {
    expect(
      names(sortSponsors(board, { key: "status", direction: "asc" })),
    ).toEqual([
      "Ärztehaus 10",
      "Zahnarzt Müller",
      "autohaus Ost",
      "Ärztehaus 9",
    ]);
  });

  it("round-trips through the URL and ignores unknown values", () => {
    expect(formatSponsorSort(parseSponsorSort("name-desc"))).toBe("name-desc");
    expect(formatSponsorSort(parseSponsorSort("due-asc"))).toBeNull();
    expect(parseSponsorSort("price-asc")).toEqual(parseSponsorSort(null));
    expect(parseSponsorSort("name-up")).toEqual(parseSponsorSort(null));
    const name = toggleSponsorSort(parseSponsorSort(null), "name");
    expect(name).toEqual({ key: "name", direction: "asc" });
    expect(toggleSponsorSort(name, "name").direction).toBe("desc");
    expect(toggleSponsorSort(name, "status").direction).toBe("asc");
  });
});

function boardClient() {
  return new LeonAidApiClient(
    "",
    async () =>
      new Response(
        JSON.stringify({
          actionId,
          generatedAt: "2027-01-01T00:00:00Z",
          workItems: board,
          activities: [],
        }),
        { headers: { "Content-Type": "application/json" } },
      ),
  );
}

function renderWith(page: React.ReactNode) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <HotkeyProvider>
        <ToastProvider>{page}</ToastProvider>
      </HotkeyProvider>
    </QueryClientProvider>,
  );
}

describe("admin acquisition table", () => {
  it("sorts by a column header, flips on the second click and keeps it in the URL", async () => {
    window.history.replaceState(
      null,
      "",
      `/admin/acquisition?action=${actionId}`,
    );
    const identity = {
      userId: "admin",
      displayName: "Admin",
      globalRoles: [],
      actionMemberships: [
        { actionId, actionName: "Krapfentaxi 2027", role: "charity_admin" },
      ],
      navigation: [],
    } as unknown as CurrentIdentityResponse;
    renderWith(
      <AcquisitionAdminPage client={boardClient()} identity={identity} />,
    );
    const list = await screen.findByTestId("acquisition-admin-list");
    const rowNames = () =>
      within(list)
        .getAllByTestId("acquisition-admin-open")
        .map((button) => button.textContent);
    expect(rowNames()).toEqual(names(board));

    const header = screen.getByTestId("acquisition-admin-sort-name");
    fireEvent.click(header);
    expect(rowNames()).toEqual([
      "Ärztehaus 9",
      "Ärztehaus 10",
      "autohaus Ost",
      "Zahnarzt Müller",
    ]);
    expect(header.closest("th")?.getAttribute("aria-sort")).toBe("ascending");
    expect(window.location.search).toContain("sort=name-asc");

    fireEvent.click(header);
    expect(rowNames()[0]).toBe("Zahnarzt Müller");
    expect(header.closest("th")?.getAttribute("aria-sort")).toBe("descending");
    expect(window.location.search).toContain("sort=name-desc");
  });
});

describe("PWA sponsor list", () => {
  it("sorts by the chosen order and keeps it when the status filter changes", async () => {
    window.history.replaceState(null, "", `/app/sponsors?action=${actionId}`);
    const identity = {
      userId: "acquirer",
      displayName: "Anna Akquise",
      globalRoles: [],
      actionMemberships: [
        { actionId, actionName: "Krapfentaxi 2027", role: "acquirer" },
      ],
      navigation: [],
    } as unknown as CurrentIdentityResponse;
    renderWith(<SponsorWorkspace client={boardClient()} identity={identity} />);
    const list = await screen.findByTestId("sponsor-list");
    const rowNames = () =>
      board
        .map((entry) => entry.partyDisplayName)
        .filter((name) => list.textContent?.includes(name))
        .sort(
          (left, right) =>
            list.textContent!.indexOf(left) - list.textContent!.indexOf(right),
        );
    expect(rowNames()).toEqual(names(board));

    fireEvent.change(screen.getByTestId("sponsor-sort"), {
      target: { value: "name-asc" },
    });
    expect(window.location.search).toContain("sort=name-asc");
    expect(rowNames()).toEqual([
      "Ärztehaus 9",
      "Ärztehaus 10",
      "autohaus Ost",
      "Zahnarzt Müller",
    ]);

    fireEvent.click(screen.getByTestId("sponsor-status-open"));
    expect(window.location.search).toContain("status=open");
    expect(window.location.search).toContain("sort=name-asc");
  });
});
