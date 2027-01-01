import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  type LegalConfigurationStateResponse,
  type LegalConfigurationValuesResponse,
  type LegalConfigurationVersionResponse,
  type LeonAidApiClient,
} from "@leonaid/api-client";
import {
  LegalConfigurationPage,
  legalPart,
  resetCommandPaletteState,
} from "@leonaid/features";
import { HotkeyProvider, ToastProvider } from "@leonaid/ui";

import { installDialogPolyfill } from "../../../packages/ui/src/test-utils/dialog-polyfill";

const simoneId = "10000000-0000-4000-8000-000000000001";
const klaraId = "10000000-0000-4000-8000-000000000002";

beforeAll(() => {
  installDialogPolyfill();
  window.matchMedia ??= ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener() {},
    removeEventListener() {},
    addListener() {},
    removeListener() {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
});

afterEach(() => {
  cleanup();
  resetCommandPaletteState();
  window.history.replaceState(null, "", "/admin/legal");
  vi.restoreAllMocks();
});

function values(
  overrides: Partial<LegalConfigurationValuesResponse> = {},
): LegalConfigurationValuesResponse {
  return {
    activationBlockers: [],
    activationWarnings: [],
    bankAccountHolder: "Förderverein Lions Club Musterstadt e. V.",
    bic: null,
    consentTextVersion: "public-order-v1",
    donations: null,
    eInvoiceDecision: "pending",
    eInvoiceEvidenceId: null,
    iban: "DE02120300000000202051",
    legalForm: "registered_association",
    imprintPhone: "+49 821 123456",
    imprintRepresentatives: "Vorstand: Erika Muster (Präsidentin)",
    issuer: {
      city: "Augsburg",
      countryCode: "DE",
      email: "rechnung@verein.invalid",
      legalName: "Förderverein Lions Club Musterstadt e. V.",
      postalCode: "86150",
      streetLine1: "Musterstraße 12",
      taxIdentifier: "103/123/45678",
    },
    numberPrefix: "KT",
    numberWidth: 5,
    paymentTermsDays: 14,
    privacyContactEmail: "datenschutz@verein.invalid",
    privacyEvidenceId: "DATENSCHUTZ-2026-01",
    publicOrderLegalBasis: "Vertragserfüllung",
    publicOrderNoticeText: "Wir verarbeiten Ihre Bestellung.",
    retention: {
      auditDays: 3650,
      commitmentDays: 3650,
      consentEvidenceDays: 3650,
      contactDays: 730,
      invoiceDays: 3650,
    },
    taxEvidenceId: "STEUER-2026-01",
    taxNote: "Steuerbefreit.",
    taxRateBasisPoints: 0,
    taxTreatment: "tax_exempt",
    ...overrides,
  };
}

function version(
  number: number,
  by: { id: string; name: string },
  overrides: Partial<LegalConfigurationValuesResponse> = {},
): LegalConfigurationVersionResponse {
  return {
    createdAt: "2026-11-03T09:00:00Z",
    createdByDisplayName: by.name,
    createdByUserId: by.id,
    id: `00000000-0000-4000-8000-00000000000${number}`,
    values: values(overrides),
    version: number,
  };
}

const klara = { id: klaraId, name: "Klara Kern" };
const simone = { id: simoneId, name: "Simone System" };

const active = version(1, simone);
const pendingDraft = version(2, klara, {
  eInvoiceDecision: "not_required",
  eInvoiceEvidenceId: "ERECHNUNG-1",
});

function stateWith(
  overrides: Partial<LegalConfigurationStateResponse> = {},
): LegalConfigurationStateResponse {
  return {
    active,
    draft: pendingDraft,
    draftApproval: null,
    production: false,
    revision: 4,
    ...overrides,
  };
}

const approval = {
  approvedAt: "2026-11-03T10:00:00Z",
  approvedByDisplayName: "Simone System",
  approvedByUserId: simoneId,
  evidenceId: "FREIGABE-1",
};

function fakeClient(initial: LegalConfigurationStateResponse) {
  return {
    getLegalConfiguration: vi.fn(async () => initial),
    saveLegalConfigurationDraft: vi.fn(),
    approveLegalConfigurationDraft: vi.fn(async () =>
      stateWith({ draftApproval: approval, revision: 5 }),
    ),
    activateLegalConfigurationDraft: vi.fn(async () =>
      stateWith({
        active: pendingDraft,
        draft: null,
        draftApproval: null,
        revision: 6,
      }),
    ),
  };
}

function renderPage(
  client: ReturnType<typeof fakeClient>,
  url = "/admin/legal/e-invoice",
) {
  window.history.replaceState(null, "", url);
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <ToastProvider>
        <HotkeyProvider>
          <LegalConfigurationPage
            client={client as unknown as LeonAidApiClient}
          />
        </HotkeyProvider>
      </ToastProvider>
    </QueryClientProvider>,
  );
}

describe("legalPart", () => {
  it("reads the part from the path and falls back to the first", () => {
    expect(legalPart("/admin/legal/e-invoice")).toBe("e-invoice");
    expect(legalPart("/admin/legal/imprint")).toBe("imprint");
    expect(legalPart("/admin/legal/privacy-page")).toBe("privacy-page");
    expect(legalPart("/admin/legal/")).toBe("carrier");
    expect(legalPart("/admin/legal/unknown")).toBe("carrier");
  });
});

describe("LegalConfigurationPage review and activation", () => {
  it("lets the author review and activate her own draft in one step", async () => {
    // Klara wrote the draft; no second person is needed (ADR-0018).
    const client = fakeClient(stateWith());
    renderPage(client);

    const draft = await screen.findByTestId("legal-draft");
    expect(within(draft).getByText(/Wartet auf Prüfung/)).toBeTruthy();
    expect(within(draft).getByText(/Geändert von/)).toBeTruthy();
    // The diff shows the e-invoice change against the active version.
    expect(within(draft).getByText(/Noch zu prüfen/)).toBeTruthy();
    expect(within(draft).getByText(/Nicht erforderlich/)).toBeTruthy();
    expect(screen.queryByText(/zweite/)).toBeNull();
    expect(screen.queryByLabelText(/Nachweis-ID der Freigabe/)).toBeNull();

    fireEvent.click(
      screen.getByRole("button", { name: "Prüfen und aktivieren" }),
    );
    const dialog = await screen.findByRole("alertdialog", {
      name: "Version 2 aktivieren?",
    });
    expect(client.approveLegalConfigurationDraft).not.toHaveBeenCalled();
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Prüfen und aktivieren" }),
    );
    // Approval without an evidence id (the server records one), then the
    // activation with the revision the approval returned.
    await waitFor(() =>
      expect(client.activateLegalConfigurationDraft).toHaveBeenCalledWith(
        pendingDraft.id,
        { expectedRevision: 5 },
      ),
    );
    expect(client.approveLegalConfigurationDraft).toHaveBeenCalledWith(
      pendingDraft.id,
      { expectedRevision: 4 },
    );
    expect(await screen.findByText("Version 2 aktiv")).toBeTruthy();
    expect(screen.getByText("Kein offener Entwurf")).toBeTruthy();
  });

  it("activates an already approved draft without a second approval", async () => {
    const client = fakeClient(stateWith({ draftApproval: approval }));
    renderPage(client);

    expect(
      await screen.findByText(
        /Freigegeben von Simone System .* Nachweis FREIGABE-1/,
      ),
    ).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: "Prüfen und aktivieren" }),
    );
    const dialog = await screen.findByRole("alertdialog", {
      name: "Version 2 aktivieren?",
    });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Prüfen und aktivieren" }),
    );
    await waitFor(() =>
      expect(client.activateLegalConfigurationDraft).toHaveBeenCalledWith(
        pendingDraft.id,
        { expectedRevision: 4 },
      ),
    );
    expect(client.approveLegalConfigurationDraft).not.toHaveBeenCalled();
  });

  it("shows a refused approval and keeps the draft open", async () => {
    const client = fakeClient(stateWith());
    client.approveLegalConfigurationDraft.mockRejectedValueOnce(
      new ApiError(409, {
        code: "legal_configuration_revision_conflict",
        message: "Die Konfiguration wurde inzwischen geändert.",
        requestId: "req-legal-1",
      }),
    );
    renderPage(client);

    fireEvent.click(
      await screen.findByRole("button", { name: "Prüfen und aktivieren" }),
    );
    fireEvent.click(
      within(
        await screen.findByRole("alertdialog", {
          name: "Version 2 aktivieren?",
        }),
      ).getByRole("button", { name: "Prüfen und aktivieren" }),
    );
    expect(
      await screen.findByText(
        /Die Konfiguration wurde inzwischen geändert\..*req-legal-1/,
      ),
    ).toBeTruthy();
    expect(client.activateLegalConfigurationDraft).not.toHaveBeenCalled();
    expect(screen.getByText(/Wartet auf Prüfung/)).toBeTruthy();
  });

  it("blocks the activation when e-invoices are required", async () => {
    const client = fakeClient(
      stateWith({
        draft: version(2, klara, {
          activationBlockers: ["e_invoice_scope_required"],
        }),
        draftApproval: approval,
      }),
    );
    renderPage(client);

    expect((await screen.findByTestId("legal-blockers")).textContent).toContain(
      "E-Rechnungen sind erforderlich",
    );
    expect(screen.queryByRole("button", { name: /aktivieren/ })).toBeNull();
    expect(
      within(screen.getByTestId("legal-next-step")).getByRole("button", {
        name: "Entwurf bearbeiten",
      }),
    ).toBeTruthy();
  });

  it("activates an approved draft despite warnings (E-060)", async () => {
    const client = fakeClient(
      stateWith({
        draft: version(2, klara, {
          activationWarnings: [
            "e_invoice_decision_pending",
            "imprint_phone_missing",
          ],
        }),
        draftApproval: approval,
      }),
    );
    renderPage(client);

    const warnings = (await screen.findByTestId("legal-warnings")).textContent;
    expect(warnings).toContain(
      "Die E-Rechnungs-Pflicht ist noch nicht entschieden.",
    );
    expect(warnings).toContain("Im Impressum fehlt die Telefonnummer.");
    expect(screen.queryByTestId("legal-blockers")).toBeNull();
    expect(
      screen.getByRole("button", { name: "Prüfen und aktivieren" }),
    ).toBeTruthy();
  });

  it("saves an edited draft with the current revision", async () => {
    const client = fakeClient(stateWith({ draft: null }));
    client.saveLegalConfigurationDraft.mockResolvedValueOnce(stateWith());
    renderPage(client);

    fireEvent.click(
      await screen.findByRole("button", { name: "Neuen Entwurf beginnen" }),
    );
    const editor = screen.getByTestId("legal-editor");
    fireEvent.change(within(editor).getByLabelText(/^E-Rechnung/), {
      target: { value: "not_required" },
    });
    fireEvent.change(
      within(editor).getByLabelText(/Nachweis-ID der Entscheidung/),
      { target: { value: "erechnung-1" } },
    );
    expect(within(editor).getByText("Nicht gespeichert")).toBeTruthy();
    fireEvent.click(
      within(editor).getByRole("button", { name: "Als Entwurf speichern" }),
    );
    await waitFor(() =>
      expect(client.saveLegalConfigurationDraft).toHaveBeenCalledWith(
        expect.objectContaining({
          eInvoiceDecision: "not_required",
          eInvoiceEvidenceId: "ERECHNUNG-1",
          expectedRevision: 4,
          issuer: expect.objectContaining({
            legalName: active.values.issuer.legalName,
          }),
        }),
      ),
    );
    expect(await screen.findByTestId("legal-draft")).toBeTruthy();
  });

  it("opens the part with the first empty required field instead of saving", async () => {
    const client = fakeClient(stateWith({ active: null, draft: null }));
    renderPage(client, "/admin/legal/e-invoice");

    fireEvent.click(
      await screen.findByRole("button", { name: "Neuen Entwurf beginnen" }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Als Entwurf speichern" }),
    );
    expect(
      await screen.findByText(
        "Bitte füllen Sie „Name des Trägers“ im Bereich Träger & Anschrift aus.",
      ),
    ).toBeTruthy();
    expect(window.location.pathname).toBe("/admin/legal/carrier");
    expect(client.saveLegalConfigurationDraft).not.toHaveBeenCalled();
  });

  it("names the blockers when the server refuses the activation", async () => {
    const approved = stateWith({ draftApproval: approval });
    const client = fakeClient(approved);
    client.activateLegalConfigurationDraft.mockRejectedValueOnce(
      new ApiError(409, {
        code: "legal_configuration_activation_blocked",
        message: "Für diesen Betrieb ist eine E-Rechnung erforderlich.",
        requestId: "req-legal-2",
      }),
    );
    renderPage(client);
    fireEvent.click(
      await screen.findByRole("button", { name: "Prüfen und aktivieren" }),
    );
    // Meanwhile someone else recorded that e-invoices are required.
    client.getLegalConfiguration.mockResolvedValue(
      stateWith({
        draft: version(2, klara, {
          activationBlockers: ["e_invoice_scope_required"],
        }),
        draftApproval: approval,
      }),
    );
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Prüfen und aktivieren" }),
    );
    expect(
      await screen.findByText(
        "Nicht aktivierbar: E-Rechnungen sind erforderlich; das liegt außerhalb des ERP-light-Piloten.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText(/e_invoice_scope_required/)).toBeNull();
  });

  it("does not call never-active versions replaced", async () => {
    const client = fakeClient(
      stateWith({ active: version(3, simone), draft: null }),
    );
    renderPage(client);
    const versions = await screen.findByTestId("legal-versions");
    expect(versions.textContent).toContain("Version 3 · aktiv");
    expect(versions.textContent).toContain("Version 1 bis 2");
    expect(versions.textContent).not.toContain("ersetzt");
  });

  it("trims and upper-cases evidence IDs before saving", async () => {
    const client = fakeClient(stateWith({ draft: null }));
    client.saveLegalConfigurationDraft.mockResolvedValueOnce(stateWith());
    renderPage(client);
    fireEvent.click(
      await screen.findByRole("button", { name: "Neuen Entwurf beginnen" }),
    );
    const editor = screen.getByTestId("legal-editor");
    fireEvent.change(
      within(editor).getByLabelText(/Nachweis-ID der Entscheidung/),
      { target: { value: "  erechnung-2 " } },
    );
    fireEvent.click(
      within(editor).getByRole("button", { name: "Als Entwurf speichern" }),
    );
    await waitFor(() =>
      expect(client.saveLegalConfigurationDraft).toHaveBeenCalledWith(
        expect.objectContaining({ eInvoiceEvidenceId: "ERECHNUNG-2" }),
      ),
    );
  });

  it("saves the Impressum fields; empty optional ones go out as null", async () => {
    const client = fakeClient(stateWith({ draft: null }));
    client.saveLegalConfigurationDraft.mockResolvedValueOnce(stateWith());
    renderPage(client, "/admin/legal/imprint");

    fireEvent.click(
      await screen.findByRole("button", { name: "Neuen Entwurf beginnen" }),
    );
    const editor = screen.getByTestId("legal-editor");
    expect(
      (within(editor).getByLabelText(/^Telefon/) as HTMLInputElement).type,
    ).toBe("tel");
    fireEvent.change(within(editor).getByLabelText(/^Registergericht/), {
      target: { value: "Amtsgericht Augsburg" },
    });
    fireEvent.change(within(editor).getByLabelText(/^Registernummer/), {
      target: { value: "VR 1234" },
    });
    fireEvent.change(within(editor).getByLabelText(/^Umsatzsteuer-ID/), {
      target: { value: " de123456789 " },
    });
    fireEvent.click(
      within(editor).getByRole("button", { name: "Als Entwurf speichern" }),
    );
    await waitFor(() =>
      expect(client.saveLegalConfigurationDraft).toHaveBeenCalledWith(
        expect.objectContaining({
          imprintContentResponsibleAddress: null,
          imprintContentResponsibleName: null,
          imprintPhone: "+49 821 123456",
          imprintRegisterCourt: "Amtsgericht Augsburg",
          imprintRegisterNumber: "VR 1234",
          imprintRepresentatives: "Vorstand: Erika Muster (Präsidentin)",
          imprintVatId: "DE123456789",
        }),
      ),
    );
  });

  it("requires the representatives before saving", async () => {
    const client = fakeClient(
      stateWith({
        active: version(1, simone, { imprintRepresentatives: null }),
        draft: null,
      }),
    );
    renderPage(client);
    fireEvent.click(
      await screen.findByRole("button", { name: "Neuen Entwurf beginnen" }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Als Entwurf speichern" }),
    );
    expect(
      await screen.findByText(
        "Bitte füllen Sie „Vertretungsberechtigte“ im Bereich Impressum aus.",
      ),
    ).toBeTruthy();
    expect(window.location.pathname).toBe("/admin/legal/imprint");
    expect(client.saveLegalConfigurationDraft).not.toHaveBeenCalled();
  });

  it("starts the privacy texts from the template, incl. device storage", async () => {
    const client = fakeClient(stateWith({ draft: null }));
    client.saveLegalConfigurationDraft.mockResolvedValueOnce(stateWith());
    renderPage(client, "/admin/legal/privacy-page");
    fireEvent.click(
      await screen.findByRole("button", { name: "Neuen Entwurf beginnen" }),
    );
    const editor = screen.getByTestId("legal-editor");
    const notice = within(editor).getByLabelText(
      /^Datenschutzhinweis für Mitglieder/,
    ) as HTMLTextAreaElement;
    expect(notice.value).toContain("## Speicherung auf deinem Gerät");
    // The push paragraph (mails-documents-donations-push, Appendix A.4).
    expect(notice.value).toContain("## Benachrichtigungen auf deinem Gerät");
    expect(notice.value).toContain(
      "Rechtsgrundlage ist deine Einwilligung (Art. 6 Abs. 1 Buchst. a DSGVO)",
    );
    expect(notice.value).toContain("Telefonnummer und E-Mail-Adresse");
    expect(notice.value).toContain("14 Tage");
    expect(notice.value).toContain(
      "Wenn du dich abmeldest, in der Akquise-App oder im Verwaltungsbereich, löscht die App",
    );
    // What the offline start and an unsent order keep (D8, stage review).
    expect(notice.value).toContain(
      "dein Name, deine Aktionen und deine Rollen",
    );
    expect(notice.value).toContain("Bestellungen mit Rechnungsadresse");
    expect(notice.value).toContain(
      "neue Sponsoren als Entwurf mit Name, Ansprechperson, E-Mail-Adresse, PLZ und Ort",
    );
    expect(notice.value).toContain("nur auf diesem Gerät, verschlüsselt");
    expect(notice.value).toContain("Endet deine Mitarbeit in einer Aktion");
    // E-017: a street added during the CRM check, and how long it stays.
    expect(notice.value).toContain(
      "Ergänzt du bei der Prüfung eines Entwurfs im CRM die Straße, bleibt sie verschlüsselt auf dem Gerät, bis die Prüfung abgeschlossen ist, längstens 14 Tage.",
    );
    // With tours and offline capture on, the driver's tour is on the device.
    expect(notice.value).toContain(
      "je Stopp mit Name des Bestellers, Lieferadresse, Kontakt für die Lieferung",
    );
    expect(notice.value).toContain(
      "abgesehen von den Stopps deiner eigenen Tour",
    );
    expect(notice.value).toContain("spätestens 12 Stunden nach seinem Ende");
    expect(notice.value).toContain("## Karte in der Auslieferung");
    // Entries that cannot be sent any more wait for "Verwerfen".
    expect(notice.value).toContain(
      "Du kannst sie noch lesen und verwerfen; bis dahin bleiben sie auf dem Gerät.",
    );
    expect(notice.value).not.toContain("nach zwei Tagen löscht die App sie");
    // The device section describes the offline queue: the club must decide
    // consciously whether it applies yet.
    expect(notice.value).toContain(
      "[[Diesen Abschnitt nur behalten, wenn die Offline-Erfassung",
    );
    const policy = within(editor).getByLabelText(
      /^Datenschutzerklärung/,
    ) as HTMLTextAreaElement;
    // Geocoding of the delivery address (delivery.tours).
    expect(policy.value).toContain("## Planung der Lieferung");
    // Club facts stay placeholders for the club to fill in.
    expect(policy.value).toContain("[[");
    fireEvent.click(
      within(editor).getByRole("button", { name: "Als Entwurf speichern" }),
    );
    await waitFor(() =>
      expect(client.saveLegalConfigurationDraft).toHaveBeenCalledWith(
        expect.objectContaining({
          memberPrivacyNoticeText: notice.value,
          privacyPolicyText: policy.value,
        }),
      ),
    );
  });

  it("keeps a stored privacy text instead of the template", async () => {
    const stored = "## Eigener Text\n\nDer Club hat diesen Text geschrieben.";
    const client = fakeClient(
      stateWith({
        active: version(1, simone, { privacyPolicyText: stored }),
        draft: null,
      }),
    );
    renderPage(client, "/admin/legal/privacy-page");
    fireEvent.click(
      await screen.findByRole("button", { name: "Neuen Entwurf beginnen" }),
    );
    expect(
      (
        within(screen.getByTestId("legal-editor")).getByLabelText(
          /^Datenschutzerklärung/,
        ) as HTMLTextAreaElement
      ).value,
    ).toBe(stored);
  });

  it("labels the Impressum and privacy warnings", async () => {
    const client = fakeClient(
      stateWith({
        draft: version(2, klara, {
          activationWarnings: [
            "legal_form_missing",
            "imprint_representatives_missing",
            "imprint_phone_missing",
            "imprint_register_missing",
            "imprint_vat_id_missing",
            "privacy_policy_missing",
            "member_privacy_notice_missing",
            "template_placeholder_open",
          ],
        }),
      }),
    );
    renderPage(client);
    const blockers = (await screen.findByTestId("legal-warnings")).textContent;
    for (const label of [
      "Die Rechtsform des Trägers ist nicht gewählt.",
      "Im Impressum fehlen die vertretungsberechtigten Personen.",
      "Im Impressum fehlt die Telefonnummer.",
      "Im Impressum fehlt der Registereintrag",
      "sie gehört auch ins Impressum",
      "Die Datenschutzerklärung fehlt.",
      "Der Datenschutzhinweis für Mitglieder fehlt.",
      "offene Vorlagen-Platzhalter",
    ]) {
      expect(blockers).toContain(label);
    }
    expect(blockers).not.toContain("_missing");
  });

  it("shows stored privacy texts as stored and a new policy as a change", async () => {
    const policy = "## Verantwortlicher\n\nDer Club schreibt diesen Text.";
    const client = fakeClient(
      stateWith({
        // Activated before the privacy page existed: no texts.
        active: version(1, simone),
        draft: version(2, klara, { privacyPolicyText: policy }),
      }),
    );
    renderPage(client, "/admin/legal/privacy-page");

    const parts = await screen.findByRole("navigation", {
      name: "Bereiche der rechtlichen Angaben",
    });
    const privacyPart = parts.querySelector(
      'a[href="/admin/legal/privacy-page"]',
    );
    expect(privacyPart?.textContent).toContain("Entwurf v2");
    const draft = screen.getByTestId("legal-draft");
    const diff = within(draft).getByRole("group", { name: "Änderungen" });
    // Before: nothing stored; after: the whole new text. No template.
    expect(diff.textContent).toContain("−");
    expect(diff.textContent).toContain("Der Club schreibt diesen Text.");
    expect(diff.textContent).not.toContain("[[");
    expect(screen.queryByText(/Hosting-Anbieter/)).toBeNull();
  });

  it("does not present the template as the active text", async () => {
    const client = fakeClient(
      stateWith({ active: version(1, simone), draft: null }),
    );
    renderPage(client, "/admin/legal/privacy-page");
    const heading = await screen.findByText("Geltende Angaben · Version 1");
    const current = heading.closest("section")!;
    expect(current.textContent).not.toContain("Hosting-Anbieter");
    expect(current.textContent).not.toContain("[[");
    // Nothing stored yet: shown as empty.
    expect(within(current).getAllByText("–").length).toBeGreaterThan(0);
  });

  it("warns when the active version misses newer requirements", async () => {
    const client = fakeClient(
      stateWith({
        active: version(1, simone, {
          activationWarnings: [
            "imprint_representatives_missing",
            "privacy_policy_missing",
          ],
        }),
        draft: null,
      }),
    );
    renderPage(client);
    const warning = await screen.findByTestId("legal-active-warnings");
    expect(warning.textContent).toContain(
      "Die aktive Version 1 ist unvollständig:",
    );
    expect(warning.textContent).toContain(
      "Im Impressum fehlen die vertretungsberechtigten Personen.",
    );
    expect(warning.textContent).toContain("Die Datenschutzerklärung fehlt.");
    expect(warning.textContent).not.toContain("_missing");
  });

  it("shows no warning for a complete active version", async () => {
    const client = fakeClient(stateWith({ draft: null }));
    renderPage(client);
    await screen.findByText("Kein offener Entwurf");
    expect(screen.queryByTestId("legal-active-warnings")).toBeNull();
  });

  it("requires an explicit legal form and shows its change for review", async () => {
    const client = fakeClient(
      stateWith({
        active: version(1, simone, { legalForm: null }),
        draft: version(2, klara, { legalForm: "unregistered_association" }),
      }),
    );
    renderPage(client, "/admin/legal/carrier");
    const diff = within(await screen.findByTestId("legal-draft")).getByRole(
      "group",
      { name: "Änderungen" },
    );
    expect(diff.textContent).toContain("Rechtsform");
    expect(diff.textContent).toContain("Nicht eingetragener Verein");
  });

  it("does not save without a legal form", async () => {
    const client = fakeClient(
      stateWith({
        active: version(1, simone, { legalForm: null }),
        draft: null,
      }),
    );
    renderPage(client);
    fireEvent.click(
      await screen.findByRole("button", { name: "Neuen Entwurf beginnen" }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Als Entwurf speichern" }),
    );
    expect(
      await screen.findByText(
        "Bitte füllen Sie „Rechtsform“ im Bereich Träger & Anschrift aus.",
      ),
    ).toBeTruthy();
    expect(client.saveLegalConfigurationDraft).not.toHaveBeenCalled();
  });

  it("sends the chosen legal form", async () => {
    const client = fakeClient(stateWith({ draft: null }));
    client.saveLegalConfigurationDraft.mockResolvedValueOnce(stateWith());
    renderPage(client, "/admin/legal/carrier");
    fireEvent.click(
      await screen.findByRole("button", { name: "Neuen Entwurf beginnen" }),
    );
    const editor = screen.getByTestId("legal-editor");
    fireEvent.change(within(editor).getByLabelText(/^Rechtsform/), {
      target: { value: "ggmbh" },
    });
    fireEvent.click(
      within(editor).getByRole("button", { name: "Als Entwurf speichern" }),
    );
    await waitFor(() =>
      expect(client.saveLegalConfigurationDraft).toHaveBeenCalledWith(
        expect.objectContaining({ legalForm: "ggmbh" }),
      ),
    );
  });
});

describe("LegalConfigurationPage part Spenden", () => {
  const receivingBody: NonNullable<
    LegalConfigurationValuesResponse["donations"]
  > = {
    assessmentPeriodFrom: 2021,
    assessmentPeriodTo: 2023,
    bankAccountHolder: "Förderverein Lions Club Musterstadt e. V.",
    bic: "BYLADEM1001",
    city: "Musterstadt",
    countryCode: "DE",
    iban: "DE02120300000000202051",
    legalForm: "registered_association",
    legalName: "Förderverein Lions Club Musterstadt e. V.",
    machineNotifiedOn: null,
    noticeDate: "2025-03-15",
    noticeKind: "freistellungsbescheid",
    numberWidth: 4,
    pledgePrefix: "SP26-",
    pledgeText:
      "Ihre Spende ist freiwillig. Sie erhalten dafür keine Gegenleistung.",
    postalCode: "12345",
    purposes: "Förderung der Jugendhilfe",
    receiptLiabilityText:
      "Hinweis: Wer vorsätzlich oder grob fahrlässig eine unrichtige Zuwendungsbestätigung erstellt, haftet.",
    receiptPrefix: "ZB26-",
    signatoryFunction: "Schatzmeisterin",
    signatoryName: "Erika Mustermann",
    signing: "by_hand",
    streetLine1: "Marktplatz 1",
    taxNumber: "123/456/78901",
    taxOffice: "Finanzamt Musterstadt",
  };

  const field = (key: string) =>
    document.getElementById(`legal-field-${key}`) as
      | HTMLInputElement
      | HTMLSelectElement
      | HTMLTextAreaElement
      | null;
  const set = (key: string, value: string) =>
    fireEvent.change(field(key)!, { target: { value } });

  async function startDraft(
    activeDonations: LegalConfigurationValuesResponse["donations"],
  ) {
    const client = fakeClient(
      stateWith({
        active: version(1, simone, { donations: activeDonations }),
        draft: null,
      }),
    );
    client.saveLegalConfigurationDraft.mockResolvedValueOnce(stateWith());
    renderPage(client, "/admin/legal/donations");
    fireEvent.click(
      await screen.findByRole("button", { name: "Neuen Entwurf beginnen" }),
    );
    return client;
  }

  const save = () =>
    fireEvent.click(
      within(screen.getByTestId("legal-editor")).getByRole("button", {
        name: "Als Entwurf speichern",
      }),
    );

  it("has its own part in the list", () => {
    expect(legalPart("/admin/legal/donations")).toBe("donations");
  });

  it("sends null while the club takes no donations", async () => {
    const client = await startDraft(null);
    expect((field("donationsEnabled") as HTMLInputElement).checked).toBe(false);
    expect(field("donationLegalName")).toBeNull();
    save();
    await waitFor(() =>
      expect(client.saveLegalConfigurationDraft).toHaveBeenCalledTimes(1),
    );
    const request = client.saveLegalConfigurationDraft.mock.calls[0]?.[0];
    // The field is sent: leaving it out would keep the stored value.
    expect(request).toHaveProperty("donations", null);
  });

  it("sends the receiving body, without a period for § 60a and with the machine date", async () => {
    const client = await startDraft(null);
    fireEvent.click(field("donationsEnabled")!);
    // The default notice kind carries an assessment period.
    expect(field("donationAssessmentFrom")).not.toBeNull();
    expect(field("donationAssessmentTo")).not.toBeNull();
    expect(field("donationMachineNotifiedOn")).toBeNull();

    set("donationLegalName", " Förderverein Lions Club Musterstadt e. V. ");
    expect(
      (field("donationLegalNameAddition") as HTMLInputElement).maxLength,
    ).toBe(200);
    set(
      "donationLegalNameAddition",
      " das Hilfswerk des Lions Clubs Musterstadt ",
    );
    set("donationLegalForm", "registered_association");
    set("donationStreetLine1", "Marktplatz 1");
    set("donationPostalCode", "12345");
    set("donationCity", "Musterstadt");
    set("donationTaxOffice", "Finanzamt Musterstadt");
    set("donationTaxNumber", "123/456/78901");
    set("donationNoticeKind", "feststellung_60a");
    expect(field("donationAssessmentFrom")).toBeNull();
    expect(field("donationAssessmentTo")).toBeNull();
    set("donationNoticeDate", "2025-03-15");
    set("donationPurposes", "Förderung der Jugendhilfe");
    set("donationBankAccountHolder", "Förderverein Lions Club Musterstadt");
    set("donationIban", "DE02 1203 0000 0000 2020 51");
    set("donationSignatoryName", "Erika Mustermann");
    set("donationSignatoryFunction", "Schatzmeisterin");
    set("donationSigning", "machine");
    set("donationMachineNotifiedOn", "2025-04-01");
    set("donationPledgePrefix", "sp26-");
    set("donationReceiptPrefix", "zb26-");
    fireEvent.click(screen.getByTestId("legal-template-donationPledgeText"));
    fireEvent.click(
      screen.getByTestId("legal-template-donationReceiptLiabilityText"),
    );
    expect(field("donationPledgeText")!.value).toBe(
      "Ihre Spende ist freiwillig. Sie erhalten dafür keine Gegenleistung. Dieses Schreiben ist keine Rechnung. Nach Eingang Ihrer Zahlung senden wir Ihnen eine Zuwendungsbestätigung für Ihre Steuererklärung.",
    );
    expect(field("donationReceiptLiabilityText")!.value).toMatch(
      /^Hinweis: Wer vorsätzlich oder grob fahrlässig .*\(§ 63 Abs\. 5 AO\)\.$/,
    );
    save();
    await waitFor(() =>
      expect(client.saveLegalConfigurationDraft).toHaveBeenCalledTimes(1),
    );
    expect(
      client.saveLegalConfigurationDraft.mock.calls[0]?.[0].donations,
    ).toEqual({
      assessmentPeriodFrom: null,
      assessmentPeriodTo: null,
      bankAccountHolder: "Förderverein Lions Club Musterstadt",
      bic: null,
      city: "Musterstadt",
      countryCode: "DE",
      iban: "DE02 1203 0000 0000 2020 51",
      legalForm: "registered_association",
      legalName: "Förderverein Lions Club Musterstadt e. V.",
      // Always sent: an omitted value would keep the stored one.
      legalNameAddition: "das Hilfswerk des Lions Clubs Musterstadt",
      logo: null,
      machineNotifiedOn: "2025-04-01",
      noticeDate: "2025-03-15",
      noticeKind: "feststellung_60a",
      numberWidth: 4,
      pledgePrefix: "SP26-",
      pledgeText: expect.stringMatching(/^Ihre Spende ist freiwillig\./),
      postalCode: "12345",
      purposes: "Förderung der Jugendhilfe",
      receiptLiabilityText: expect.stringMatching(/^Hinweis: Wer vorsätzlich/),
      receiptPrefix: "ZB26-",
      signatoryFunction: "Schatzmeisterin",
      signatoryName: "Erika Mustermann",
      signing: "machine",
      streetLine1: "Marktplatz 1",
      taxNumber: "123/456/78901",
      taxOffice: "Finanzamt Musterstadt",
    });
  });

  it("shows the stored part and keeps the period for a Freistellungsbescheid", async () => {
    const client = fakeClient(
      stateWith({
        active: version(1, simone, { donations: receivingBody }),
        draft: null,
      }),
    );
    client.saveLegalConfigurationDraft.mockResolvedValueOnce(stateWith());
    renderPage(client, "/admin/legal/donations");
    const current = within(await screen.findByTestId("legal-current"));
    expect(current.getByText("Empfangende Körperschaft")).toBeTruthy();
    expect(current.getByText("Freistellungsbescheid")).toBeTruthy();
    expect(current.getByText("15.03.2025")).toBeTruthy();
    expect(current.getByText("2021")).toBeTruthy();
    expect(current.getByText("eigenhändig")).toBeTruthy();
    expect(current.getByText("SP26-")).toBeTruthy();
    // Signed by hand: no date of a notice to the tax office.
    expect(current.queryByText("Dem Finanzamt angezeigt am")).toBeNull();

    fireEvent.click(
      screen.getByRole("button", { name: "Neuen Entwurf beginnen" }),
    );
    expect((field("donationsEnabled") as HTMLInputElement).checked).toBe(true);
    set("donationAssessmentTo", "2024");
    save();
    await waitFor(() =>
      expect(client.saveLegalConfigurationDraft).toHaveBeenCalledTimes(1),
    );
    expect(
      client.saveLegalConfigurationDraft.mock.calls[0]?.[0].donations,
    ).toEqual({
      ...receivingBody,
      assessmentPeriodTo: 2024,
      // A stored body without the addition sends null: no line.
      legalNameAddition: null,
      logo: null,
    });
  });

  it("keeps a stored addition to the name and clears an emptied one", async () => {
    const client = await startDraft({
      ...receivingBody,
      legalNameAddition: "das Hilfswerk des Lions Clubs Musterstadt",
    });
    expect(field("donationLegalNameAddition")!.value).toBe(
      "das Hilfswerk des Lions Clubs Musterstadt",
    );
    expect(
      screen.getAllByText("Zusatz zur Bezeichnung").length,
    ).toBeGreaterThan(0);
    set("donationLegalNameAddition", "   ");
    save();
    await waitFor(() =>
      expect(client.saveLegalConfigurationDraft).toHaveBeenCalledTimes(1),
    );
    const donations =
      client.saveLegalConfigurationDraft.mock.calls[0]?.[0].donations;
    expect(donations).toHaveProperty("legalNameAddition", null);
    expect(donations).toHaveProperty("legalName", receivingBody.legalName);
  });

  it("shows a club without donations as such", async () => {
    renderPage(
      fakeClient(stateWith({ draft: null })),
      "/admin/legal/donations",
    );
    const current = within(await screen.findByTestId("legal-current"));
    expect(current.getByText("Der Club nimmt Spenden entgegen")).toBeTruthy();
    expect(current.getByText("Nein")).toBeTruthy();
    expect(current.queryByText("Empfangende Körperschaft")).toBeNull();
  });

  it("refuses equal number prefixes and a missing machine date", async () => {
    const client = await startDraft(receivingBody);
    set("donationReceiptPrefix", "sp26-");
    save();
    expect(
      await screen.findByText(
        "Die Präfixe für Rechnungen, Spendenzusagen und Zuwendungsbestätigungen müssen sich unterscheiden.",
      ),
    ).toBeTruthy();
    set("donationReceiptPrefix", "ZB26-");
    set("donationSigning", "machine");
    // The date of the notice to the tax office is required with "machine":
    // the browser's own check holds the form back.
    const notified = field("donationMachineNotifiedOn") as HTMLInputElement;
    expect(notified.required).toBe(true);
    expect(notified.validity.valueMissing).toBe(true);
    save();
    expect(client.saveLegalConfigurationDraft).not.toHaveBeenCalled();
  });

  it("shows a new receiving body as a change for review", async () => {
    renderPage(
      fakeClient(
        stateWith({ draft: version(2, klara, { donations: receivingBody }) }),
      ),
      "/admin/legal/donations",
    );
    const draft = within(await screen.findByTestId("legal-draft"));
    expect(draft.getByText("Der Club nimmt Spenden entgegen")).toBeTruthy();
    expect(draft.getByText("Name der Körperschaft")).toBeTruthy();
    // By hand: the machine date is in neither version and is no change.
    expect(draft.queryByText("Dem Finanzamt angezeigt am")).toBeNull();
  });

  describe("logos", () => {
    const clubLogo = {
      height: 120,
      mediaType: "image/png" as const,
      sha256: "a".repeat(64),
      sizeBytes: 2048,
      width: 480,
    };
    const newLogo = {
      height: 300,
      mediaType: "image/jpeg" as const,
      sha256: "b".repeat(64),
      sizeBytes: 4096,
      width: 600,
    };

    function withLogos(initial: LegalConfigurationStateResponse) {
      const client = fakeClient(initial);
      const logos = {
        getLegalLogo: vi.fn(
          async () => new Blob([new Uint8Array([1])], { type: "image/png" }),
        ),
        uploadLegalLogo: vi.fn(async () => newLogo),
      };
      URL.createObjectURL = vi.fn(() => "blob:logo-preview");
      URL.revokeObjectURL = vi.fn();
      return Object.assign(client, logos);
    }

    it("uploads a club logo and sends its reference with the draft", async () => {
      const client = withLogos(stateWith({ draft: null }));
      client.saveLegalConfigurationDraft.mockResolvedValueOnce(stateWith());
      renderPage(
        client as unknown as ReturnType<typeof fakeClient>,
        "/admin/legal/carrier",
      );
      fireEvent.click(
        await screen.findByRole("button", { name: "Neuen Entwurf beginnen" }),
      );
      const editor = screen.getByTestId("legal-editor");
      const file = new File([new Uint8Array([137, 80, 78, 71])], "logo.jpg", {
        type: "image/jpeg",
      });
      fireEvent.change(within(editor).getByLabelText(/^Logo des Vereins/), {
        target: { files: [file] },
      });
      await waitFor(() =>
        expect(client.uploadLegalLogo).toHaveBeenCalledWith({ file }),
      );
      expect(
        await within(editor).findByTestId("legal-field-issuerLogo-preview"),
      ).toBeTruthy();
      expect(client.getLegalLogo).toHaveBeenCalledWith(newLogo.sha256);
      expect(editor.textContent).toContain("JPEG, 600 × 300 px");
      fireEvent.click(
        within(editor).getByRole("button", { name: "Als Entwurf speichern" }),
      );
      await waitFor(() =>
        expect(client.saveLegalConfigurationDraft).toHaveBeenCalledWith(
          expect.objectContaining({
            issuer: expect.objectContaining({ logo: newLogo }),
          }),
        ),
      );
    });

    it("removes a stored logo with an explicit null", async () => {
      const withLogo = version(1, simone, {
        issuer: { ...values().issuer, logo: clubLogo },
      });
      const client = withLogos(stateWith({ active: withLogo, draft: null }));
      client.saveLegalConfigurationDraft.mockResolvedValueOnce(stateWith());
      renderPage(
        client as unknown as ReturnType<typeof fakeClient>,
        "/admin/legal/carrier",
      );
      fireEvent.click(
        await screen.findByRole("button", { name: "Neuen Entwurf beginnen" }),
      );
      const editor = screen.getByTestId("legal-editor");
      expect(editor.textContent).toContain("PNG, 480 × 120 px");
      fireEvent.click(
        within(editor).getByRole("button", { name: "Logo entfernen" }),
      );
      expect(editor.textContent).toContain("Kein Logo hinterlegt.");
      fireEvent.click(
        within(editor).getByRole("button", { name: "Als Entwurf speichern" }),
      );
      await waitFor(() =>
        expect(client.saveLegalConfigurationDraft).toHaveBeenCalledWith(
          expect.objectContaining({
            issuer: expect.objectContaining({ logo: null }),
          }),
        ),
      );
    });

    it("shows a refused upload at the field and keeps the old logo", async () => {
      const client = withLogos(stateWith({ draft: null }));
      client.uploadLegalLogo.mockRejectedValueOnce(
        new ApiError(422, {
          code: "document_logo_media_type_unsupported",
          message: "Bitte laden Sie das Logo als PNG oder JPEG hoch.",
          requestId: "req-logo",
        }),
      );
      renderPage(
        client as unknown as ReturnType<typeof fakeClient>,
        "/admin/legal/carrier",
      );
      fireEvent.click(
        await screen.findByRole("button", { name: "Neuen Entwurf beginnen" }),
      );
      const editor = screen.getByTestId("legal-editor");
      fireEvent.change(within(editor).getByLabelText(/^Logo des Vereins/), {
        target: { files: [new File(["GIF89a"], "logo.gif")] },
      });
      await waitFor(() => expect(client.uploadLegalLogo).toHaveBeenCalled());
      expect(await within(editor).findByText(/PNG oder JPEG/)).toBeTruthy();
      expect(editor.textContent).toContain("Kein Logo hinterlegt.");
    });

    it("lists a new logo among the changes for review", async () => {
      const client = withLogos(
        stateWith({
          active: version(1, simone),
          draft: version(2, klara, {
            issuer: { ...values().issuer, logo: clubLogo },
          }),
        }),
      );
      renderPage(
        client as unknown as ReturnType<typeof fakeClient>,
        "/admin/legal/carrier",
      );
      const diff = within(await screen.findByTestId("legal-draft")).getByRole(
        "group",
        { name: "Änderungen" },
      );
      expect(diff.textContent).toContain("Logo des Vereins");
      expect(diff.textContent).toContain("PNG, 480 × 120 px");
    });
  });
});
