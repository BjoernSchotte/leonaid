import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it } from "vitest";

import {
  LeonAidApiClient,
  type CurrentIdentityResponse,
} from "@leonaid/api-client";
import { HotkeyProvider, ToastProvider } from "@leonaid/ui";

import { nextWeek } from "../../../packages/features/src/acquisition/contact-sheet";
import { AcquisitionAdminPage } from "../../../packages/features/src/acquisition/acquisition-admin";

beforeAll(() => {
  // jsdom has neither; enough for the dialogs' open/close.
  HTMLDialogElement.prototype.showModal = function showModal() {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function close() {
    this.open = false;
  };
  Element.prototype.scrollIntoView = function scrollIntoView() {};
});

afterEach(cleanup);

const actionId = "action-1";
const assignmentId = "assignment-1";

function contact(overrides: Record<string, unknown> = {}) {
  return {
    actionId,
    actorDisplayName: "Kai Kombi",
    actorUserId: "kai",
    assignmentId,
    assignmentRevision: 2,
    channel: "phone",
    dueAt: null,
    id: "contact-1",
    nextAction: null,
    note: "Rückruf im Januar",
    occurredAt: "2026-12-30T10:00:00Z",
    outcome: "interested",
    partyDisplayName: "Metzgerei Hofwiese",
    partyId: "party-1",
    partyKind: "company",
    ...overrides,
  };
}

function renderPage(
  roles: readonly string[],
  acquirer = { id: "kai", name: "Kai Kombi" },
) {
  const posted: { body: unknown; url: string }[] = [];
  const client = new LeonAidApiClient("", async (input, init) => {
    const url = String(input);
    const json = (value: unknown, status = 200) =>
      new Response(JSON.stringify(value), {
        headers: { "Content-Type": "application/json" },
        status,
      });
    if (init?.method === "POST") {
      posted.push({ body: JSON.parse(String(init.body)), url });
      return json({}, 201);
    }
    if (url.includes("/acquisition/assignments/")) {
      return json({
        assignment: {
          acquirerDisplayName: acquirer.name,
          acquirerUserId: acquirer.id,
          actionId,
          id: assignmentId,
        },
        history: [
          {
            changedAt: "2026-12-30T10:00:00Z",
            changedByDisplayName: "Kai Kombi",
            id: "change-1",
            newState: { status: "contacted" },
            previousState: { status: "open" },
          },
          {
            // Saved with the contact, nothing visible changed. The contact
            // carries its capture time, this one the receive time.
            changedAt: "2026-12-30T10:00:04Z",
            changedByDisplayName: "Kai Kombi",
            id: "change-2",
            newState: { status: "contacted" },
            previousState: { status: "contacted" },
          },
        ],
      });
    }
    return json({
      actionId,
      activities: [
        contact(),
        contact({ assignmentId: "other", id: "contact-2", note: "Fremd" }),
      ],
      generatedAt: "2026-12-31T00:00:00Z",
      workItems: [
        {
          assignedAcquirers: [
            { displayName: acquirer.name, userId: acquirer.id },
          ],
          assignmentId,
          city: null,
          contactName: null,
          dueAt: null,
          email: null,
          nextAction: null,
          partyDisplayName: "Metzgerei Hofwiese",
          partyId: "party-1",
          partyKind: "company",
          phone: null,
          postalCode: null,
          priority: 0,
          revision: 2,
          status: "contacted",
          suppressedChannels: [],
          urgency: "none",
        },
      ],
    });
  });
  window.history.replaceState(
    null,
    "",
    `/admin/acquisition?action=${actionId}`,
  );
  const identity = {
    actionMemberships: roles.map((role) => ({
      actionId,
      actionName: "Krapfentaxi 2026",
      role,
    })),
    displayName: "Kai Kombi",
    globalRoles: [],
    navigation: [],
    userId: "kai",
  } as unknown as CurrentIdentityResponse;
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <HotkeyProvider>
        <ToastProvider>
          <AcquisitionAdminPage client={client} identity={identity} />
        </ToastProvider>
      </HotkeyProvider>
    </QueryClientProvider>,
  );
  return posted;
}

async function openDetail() {
  fireEvent.click(await screen.findByTestId("acquisition-admin-open"));
  return within(await screen.findByTestId("acquisition-assignment-detail"));
}

describe("contacts in the administration's sponsor dialog", () => {
  it("records a contact for the acquirer's own sponsor", async () => {
    const posted = renderPage(["charity_admin", "acquirer"]);
    const detail = await openDetail();
    fireEvent.click(await detail.findByTestId("acquisition-record-contact"));
    const sheet = within(screen.getByTestId("contact-sheet"));
    fireEvent.click(sheet.getByLabelText("Zugesagt"));
    fireEvent.click(sheet.getByTestId("activity-submit"));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]?.url).toContain(
      `/api/v1/actions/${actionId}/acquisition/activities`,
    );
    expect(posted[0]?.body).toMatchObject({
      channel: "phone",
      outcome: "committed",
      partyId: "party-1",
      revision: 2,
    });
    expect(await screen.findByText("Kontakt erfasst.")).toBeTruthy();
    expect(screen.queryByTestId("activity-submit")).toBeNull();
  });

  it("lists the contacts of this assignment with its changes", async () => {
    renderPage(["charity_admin", "acquirer"]);
    const detail = await openDetail();
    await detail.findByText(/^Kontakt: Interessiert/);
    const entries = detail
      .getAllByRole("listitem")
      .map((entry) => entry.textContent);
    expect(entries).toHaveLength(2);
    expect(entries[0]).toMatch(
      /^Kontakt: Interessiert · Telefon – Rückruf im Januar.*Kai Kombi$/,
    );
    expect(entries[1]).toMatch(/^Status: Offen → Kontaktiert/);
  });

  it("names who records the contacts of someone else's sponsor", async () => {
    renderPage(["charity_admin", "acquirer"], {
      id: "anna",
      name: "Anna Akquise",
    });
    const detail = await openDetail();
    const hint = await detail.findByTestId("acquisition-contact-hint");
    expect(hint.textContent).toContain("erfasst Anna Akquise");
    expect(detail.queryByTestId("acquisition-record-contact")).toBeNull();
  });

  it("closes on a backdrop click, not on a text selection that ends there", async () => {
    renderPage(["charity_admin", "acquirer"]);
    const detail = await openDetail();
    const button = await detail.findByTestId("acquisition-record-contact");
    fireEvent.click(button);
    const dialog = screen.getByTestId("contact-sheet");
    fireEvent.pointerDown(within(dialog).getByLabelText(/^Notiz/));
    fireEvent.click(dialog);
    expect(within(dialog).getByTestId("activity-submit")).toBeTruthy();
    fireEvent.pointerDown(dialog);
    fireEvent.click(dialog);
    expect(within(dialog).queryByTestId("activity-submit")).toBeNull();
    // A close the browser forces leaves the button working.
    fireEvent.click(button);
    (dialog as HTMLDialogElement).close();
    fireEvent(dialog, new Event("close"));
    expect(within(dialog).queryByTestId("activity-submit")).toBeNull();
    fireEvent.click(button);
    expect(within(dialog).getByTestId("activity-submit")).toBeTruthy();
  });

  it("offers no contact form to a manager without the acquirer role", async () => {
    renderPage(["charity_admin"]);
    const detail = await openDetail();
    await detail.findByText(/^Kontakt: Interessiert/);
    expect(detail.queryByTestId("acquisition-record-contact")).toBeNull();
  });
});

describe("proposed follow-up", () => {
  it.each([
    ["Thursday", "2026-12-31", "2027-01-07"],
    ["Saturday", "2027-01-02", "2027-01-11"],
    ["Sunday", "2027-01-03", "2027-01-11"],
  ])("from a %s falls on a working day next week", (_day, today, proposed) => {
    expect(nextWeek(new Date(`${today}T10:00:00Z`))).toBe(proposed);
  });
});
