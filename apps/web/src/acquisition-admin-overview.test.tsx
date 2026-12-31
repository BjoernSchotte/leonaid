import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import {
  LeonAidApiClient,
  type CurrentIdentityResponse,
} from "@leonaid/api-client";
import { HotkeyProvider, ToastProvider } from "@leonaid/ui";

import { AcquisitionAdminPage } from "../../../packages/features/src/acquisition/acquisition-admin";

afterEach(cleanup);

const kai = { displayName: "Kai Kombi", userId: "kai" };
const anna = { displayName: "Anna Akquise", userId: "anna" };

function workItem(
  id: string,
  acquirer: typeof kai,
  lastContactAt: string | null,
  overrides: Record<string, unknown> = {},
) {
  return {
    acquirerDisplayName: acquirer.displayName,
    acquirerUserId: acquirer.userId,
    assignedAcquirers: [acquirer],
    assignmentId: id,
    city: null,
    contactName: null,
    dueAt: null,
    email: null,
    lastContactAt,
    nextAction: null,
    partyDisplayName: `Sponsor ${id}`,
    partyId: `party-${id}`,
    partyKind: "company",
    phone: null,
    postalCode: null,
    priority: 0,
    revision: 1,
    status: "contacted",
    suppressedChannels: [],
    urgency: "none",
    ...overrides,
  };
}

function renderPage(userId: string) {
  const shared = {
    assignedAcquirers: [anna, kai],
    partyDisplayName: "Sponsor geteilt",
    partyId: "party-shared",
  };
  const client = new LeonAidApiClient(
    "",
    async () =>
      new Response(
        JSON.stringify({
          acquirers: [
            { ...anna, lastContactAt: null, sponsorCount: 1 },
            { ...kai, lastContactAt: "2026-12-02T10:00:00Z", sponsorCount: 2 },
          ],
          actionId: "action-1",
          activities: [],
          generatedAt: "2026-12-31T00:00:00Z",
          workItems: [
            workItem("1", kai, "2026-12-02T10:00:00Z"),
            workItem("2", anna, null, shared),
            workItem("3", kai, null, shared),
            workItem("4", kai, "2026-11-02T10:00:00Z", {
              assignedAcquirers: [anna],
              status: "handed_over",
            }),
          ],
        }),
        { headers: { "Content-Type": "application/json" } },
      ),
  );
  window.history.replaceState(null, "", "/admin/acquisition?action=action-1");
  render(
    <QueryClientProvider client={new QueryClient()}>
      <HotkeyProvider>
        <ToastProvider>
          <AcquisitionAdminPage
            client={client}
            identity={
              {
                actionMemberships: [
                  {
                    actionId: "action-1",
                    actionName: "Krapfentaxi 2026",
                    role: "charity_admin",
                  },
                ],
                displayName: "Kai Kombi",
                globalRoles: [],
                navigation: [],
                userId,
              } as unknown as CurrentIdentityResponse
            }
          />
        </ToastProvider>
      </HotkeyProvider>
    </QueryClientProvider>,
  );
}

const rows = async () =>
  within(await screen.findByTestId("acquisition-admin-list"))
    .getAllByRole("row")
    .slice(1);

describe("acquisition overview of the administration", () => {
  it("names one acquirer per row and who shares the sponsor", async () => {
    renderPage("kai");
    const [own, annas, shared, handedOver] = await rows();
    expect(own!.textContent).toContain("Kai Kombi");
    expect(within(own!).getByText("Ich")).toBeTruthy();
    expect(own!.textContent).not.toContain("gemeinsam mit");
    expect(within(annas!).queryByText("Ich")).toBeNull();
    expect(annas!.textContent).toContain("gemeinsam mit Kai Kombi");
    expect(annas!.textContent).toContain("Noch keiner");
    expect(shared!.textContent).toContain("gemeinsam mit Anna Akquise");
    // Handed over: the former acquirer shares nothing and owns nothing.
    expect(handedOver!.textContent).toContain("Kai Kombi");
    expect(handedOver!.textContent).not.toContain("gemeinsam mit");
    expect(within(handedOver!).queryByText("Ich")).toBeNull();
  });

  it("filters to the own sponsors", async () => {
    renderPage("kai");
    await rows();
    const filter = screen.getByTestId("acquisition-admin-own");
    fireEvent.click(filter);
    expect(filter.getAttribute("aria-pressed")).toBe("true");
    expect(await rows()).toHaveLength(2);
    expect(window.location.search).toContain("mine=1");
    fireEvent.click(filter);
    expect(await rows()).toHaveLength(4);
    expect(window.location.search).not.toContain("mine");
  });

  it("finds a row by the acquirer it names", async () => {
    renderPage("klara");
    await rows();
    fireEvent.change(screen.getByRole("searchbox"), {
      target: { value: "kai" },
    });
    expect((await rows()).map((row) => row.dataset.assignmentId)).toEqual([
      "1",
      "2",
      "3",
      "4",
    ]);
  });

  it("offers no own filter to a manager without sponsors", async () => {
    renderPage("klara");
    await rows();
    expect(screen.queryByTestId("acquisition-admin-own")).toBeNull();
    expect(screen.queryByText("Ich")).toBeNull();
  });

  it("lists every acquirer with the last contact and sorts by it", async () => {
    renderPage("klara");
    await rows();
    const listed = within(screen.getByTestId("acquirer-overview"))
      .getAllByRole("listitem", { hidden: true })
      .map((item) => item.textContent);
    expect(listed[0]).toContain("Anna Akquise1 Sponsor");
    expect(listed[0]).toContain("Noch keiner");
    expect(listed[1]).toContain("Kai Kombi2 Sponsoren");
    fireEvent.click(screen.getByTestId("acquisition-admin-sort-contact"));
    // Never contacted is the longest silence.
    expect((await rows()).map((row) => row.dataset.assignmentId)).toEqual([
      "2",
      "3",
      "4",
      "1",
    ]);
  });
});
