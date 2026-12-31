import { useMutation } from "@tanstack/react-query";
import {
  Database,
  Download,
  FileSearch,
  Info,
  Search,
  ShieldAlert,
  UserX,
} from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import type {
  LeonAidApiClient,
  PrivacyConsentResponse,
  PrivacyErasureResponse,
  PrivacySubjectReportResponse,
} from "@leonaid/api-client";
import {
  Badge,
  Button,
  ConfirmDialog,
  DetailProps,
  EmptyState,
  Field,
  Icon,
  Input,
  Modal,
  NextStep,
  StatusMessage,
  useOptionalToast,
} from "@leonaid/ui";

import {
  actionErrorMessage,
  type ActionErrorMessage,
} from "../action-admin/errors";
import { assignmentStatusLabels } from "../acquisition/assignment-detail";
import { outcomeLabels } from "../acquisition/contact-sheet";
import { statusLabels as orderStatusLabels } from "../commitments/order-format";
import { donationStatusLabels } from "../donations/donation-model";
import { caseStatusLabels } from "../inbox/inbox-model";
import { formatDateTime } from "../shared/dates";

export interface PrivacyAdminPageProps {
  readonly client: LeonAidApiClient;
}

const purposeLabels = {
  acquisition: "Akquise",
  club_newsletter: "Newsletter des Clubs",
  inbox_case_handling: "Anfrage über das Kontaktformular",
  marketing: "Marketing",
  public_order_fulfilment: "Öffentliche Bestellung",
} as const;

const referenceLabels = {
  activity: "Kontaktaktivität",
  assignment: "Akquise-Zuordnung",
  commitment: "Bestellung / Zusage",
  document: "Dokument",
  donation: "Spende",
  inbox_case: "Eingang (Anfrage)",
  invoice: "Rechnung",
} as const;

const channelLabels = {
  email: "E-Mail",
  phone: "Telefon",
  postal: "Post",
} as const;

type Reference = PrivacySubjectReportResponse["references"][number];

const referenceStatusLabels: Readonly<
  Record<Reference["referenceType"], Readonly<Record<string, string>>>
> = {
  activity: outcomeLabels,
  assignment: assignmentStatusLabels,
  commitment: orderStatusLabels,
  document: {
    available: "Verfügbar",
    deleted: "Gelöscht",
    pending: "In Erstellung",
  },
  donation: donationStatusLabels,
  inbox_case: caseStatusLabels,
  invoice: {
    cancelled: "Storniert",
    draft: "Entwurf",
    issued: "Ausgestellt",
    paid: "Bezahlt",
    sent: "Versendet",
  },
};

/** What a person can withdraw, and what each withdrawal ends. */
type Withdrawal =
  | { readonly kind: "consent"; readonly consent: PrivacyConsentResponse }
  | { readonly kind: "photos"; readonly commitmentId: string };

function withdrawalText(target: Withdrawal | null) {
  if (target?.kind === "photos")
    return {
      action: "Einwilligung widerrufen",
      confirm: "Jetzt widerrufen",
      consequence:
        "Fotos dieser Lieferung dürfen nicht mehr veröffentlicht werden. Bestellung und Fahrertour zeigen keine Erlaubnis mehr. Schon veröffentlichte Fotos nehmen Sie selbst zurück.",
      done: "Einwilligung zu Fotos widerrufen.",
      title: "Einwilligung zu Fotos widerrufen?",
    };
  if (target?.consent.purpose === "club_newsletter")
    return {
      action: "Einwilligung widerrufen",
      confirm: "Jetzt widerrufen",
      consequence:
        "Diese Adresse bekommt keinen Newsletter mehr. Kontakt zur Akquise bleibt erlaubt. Der Nachweis bleibt mit dem Zeitpunkt des Widerrufs erhalten.",
      done: "Einwilligung zum Newsletter widerrufen.",
      title: "Newsletter-Einwilligung widerrufen?",
    };
  if (target?.consent.purpose === "inbox_case_handling")
    return {
      action: "Einwilligung widerrufen",
      confirm: "Jetzt widerrufen",
      consequence:
        "Der Widerruf wird am Nachweis festgehalten. Die Anfrage selbst bleibt im Eingang, bis die Daten der Person anonymisiert werden.",
      done: "Einwilligung zur Anfrage widerrufen.",
      title: "Einwilligung zur Anfrage widerrufen?",
    };
  return {
    action: "Kontakt sperren",
    confirm: "Kontakt jetzt sperren",
    consequence:
      "Akquise und Marketing per E-Mail werden gesperrt, eine Einwilligung zum Newsletter endet. Der Nachweis bleibt mit dem Sperrzeitpunkt nachvollziehbar.",
    done: "Kontakt gesperrt. Keine Akquise und kein Marketing mehr an diese Adresse.",
    title: "Folgekontakt sperren?",
  };
}

/** The legal basis of one record, or plainly that none is on file. */
function legalBasis(consent: PrivacyConsentResponse): string {
  if (consent.evidenceKind === "explicit_consent")
    return "Einwilligung der Person";
  if (consent.legalBasis)
    return consent.legalConfigurationVersion
      ? `${consent.legalBasis} (Rechtliche Angaben, Version ${consent.legalConfigurationVersion})`
      : consent.legalBasis;
  return consent.legalBasisStatus === "legal_review_pending"
    ? "noch nicht geprüft"
    : "keine hinterlegt";
}

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

function saveExport(report: PrivacySubjectReportResponse) {
  const blob = new Blob([JSON.stringify(report, null, 2)], {
    type: "application/json",
  });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.download = `leonaid-datenauskunft-${new Date()
    .toISOString()
    .slice(0, 10)}.json`;
  anchor.href = url;
  anchor.click();
  URL.revokeObjectURL(url);
}

/**
 * Datenschutz (prototype System.tsx Privacy): exact-address lookup,
 * Auskunft, Kontaktsperre and anonymization. Invoices stay untouched
 * (statutory retention); the server checks the confirmation and asks for
 * a fresh sign-in.
 */
export function PrivacyTab({ client }: PrivacyAdminPageProps) {
  const toast = useOptionalToast();
  const eraseFormId = useId();
  const [email, setEmail] = useState("");
  const [inputError, setInputError] = useState("");
  const [report, setReport] = useState<PrivacySubjectReportResponse | null>(
    null,
  );
  const [error, setError] = useState<ActionErrorMessage>();
  const [revokeTarget, setRevokeTarget] = useState<Withdrawal | null>(null);
  const [eraseOpen, setEraseOpen] = useState(false);
  const [erasureConfirmation, setErasureConfirmation] = useState("");
  const [erasureResult, setErasureResult] =
    useState<PrivacyErasureResponse | null>(null);
  const failed = (cause: unknown) => setError(actionErrorMessage(cause));
  /*
   * Reload the found subject after a change. The change itself succeeded,
   * so a failed reload only leaves the previous report on screen.
   */
  async function reloadSubject(subjectEmail: string) {
    try {
      setReport(await client.lookupPrivacySubject({ email: subjectEmail }));
    } catch {
      toast?.show({
        title: "Der neue Stand konnte nicht geladen werden. Suchen Sie erneut.",
        tone: "error",
      });
    }
  }

  const lookup = useMutation({
    mutationFn: (subjectEmail: string) =>
      client.lookupPrivacySubject({ email: subjectEmail }),
    onSuccess: (data) => {
      setReport(data);
      setErasureResult(null);
      setErasureConfirmation("");
    },
    onError: failed,
  });
  const exportSubject = useMutation({
    mutationFn: (subjectEmail: string) =>
      client.exportPrivacySubject({ email: subjectEmail }),
    onSuccess: (data) => {
      saveExport(data);
      toast?.show({
        title: "Auskunft erstellt und heruntergeladen.",
        tone: "success",
      });
    },
    onError: failed,
  });
  const revoke = useMutation({
    mutationFn: async (target: Withdrawal) => {
      const body = { reason: "Kontaktwunsch der betroffenen Person" };
      if (target.kind === "photos")
        await client.revokePrivacyPhotoConsent(target.commitmentId, body);
      else await client.revokePrivacyConsent(target.consent.id, body);
    },
    onSuccess: async (_result, target) => {
      setRevokeTarget(null);
      toast?.show({ title: withdrawalText(target).done, tone: "success" });
      if (report) await reloadSubject(report.subjectEmail);
    },
    onError: (cause) => {
      setRevokeTarget(null);
      failed(cause);
    },
  });
  const erase = useMutation({
    // The found subject, not the search field: it may have been edited since.
    mutationFn: (subjectEmail: string) =>
      client.erasePrivacySubject({
        confirmation: erasureConfirmation,
        email: subjectEmail,
      }),
    onSuccess: async (result, subjectEmail) => {
      setEraseOpen(false);
      setErasureResult(result);
      toast?.show({
        title: "Daten anonymisiert. Protokolleintrag erstellt.",
        tone: "success",
      });
      await reloadSubject(subjectEmail);
    },
    onError: (cause) => {
      setEraseOpen(false);
      failed(cause);
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    const normalized = email.trim().toLowerCase();
    if (!EMAIL.test(normalized)) {
      setInputError(
        "Bitte eine vollständige E-Mail-Adresse eingeben. Gesucht wird nur nach exakter Übereinstimmung.",
      );
      return;
    }
    setInputError("");
    setError(undefined);
    setEmail(normalized);
    lookup.mutate(normalized);
  }

  const busy =
    lookup.isPending ||
    exportSubject.isPending ||
    revoke.isPending ||
    erase.isPending;

  const photoConsents =
    report?.orderDeliveries.filter((order) => order.photoConsentAt) ?? [];
  const evidenceCount = (report?.consents.length ?? 0) + photoConsents.length;
  const withdrawal = withdrawalText(revokeTarget);

  return (
    <div className="privacy">
      <form className="privacy-search" noValidate onSubmit={submit}>
        <Field
          error={inputError || undefined}
          hint="Die Adresse aus der Anfrage der betroffenen Person. Gesucht wird nur nach exakter Übereinstimmung."
          label="E-Mail-Adresse der betroffenen Person"
        >
          <Input
            autoComplete="off"
            data-testid="privacy-email"
            id="privacy-email"
            onChange={(event) => setEmail(event.target.value)}
            placeholder="name@unternehmen.de"
            type="email"
            value={email}
          />
        </Field>
        <Button
          icon={Search}
          loading={lookup.isPending}
          type="submit"
          variant="primary"
        >
          Nachweise suchen
        </Button>
      </form>

      {error ? (
        <StatusMessage tone="error">
          <strong>Vorgang nicht abgeschlossen</strong>
          <p>{error.message}</p>
        </StatusMessage>
      ) : null}

      {erasureResult ? (
        <StatusMessage tone="success">
          <strong>Anonymisierung abgeschlossen</strong>
          <p>
            {erasureResult.anonymizedCommitments} operative Bestellung(en)
            anonymisiert; {erasureResult.retainedInvoiceIds.length} Rechnung(en)
            und {erasureResult.retainedDocumentIds.length} Dokument(e) gemäß
            freigegebener Frist von {erasureResult.retention.invoiceDays} Tagen
            unverändert erhalten.
          </p>
          <p>
            Noch offen: Die Person im CRM (Twenty) löscht ein System-Admin von
            Hand.
          </p>
        </StatusMessage>
      ) : null}

      {report === null ? (
        <EmptyState
          description="Geben Sie die exakte E-Mail-Adresse ein. Sie sehen dann Nachweise mit ihrer Rechtsgrundlage, Kontaktsperren und gespeicherte Bestellungen dieser Person."
          icon={FileSearch}
          title="Nach einer Person suchen"
        />
      ) : !report.found ? (
        <EmptyState
          description={
            <>
              Zu <strong>{report.subjectEmail || email}</strong> sind keine
              Nachweise, Bestellungen oder Kontakte gespeichert. Die Suche
              enthält bewusst keine unscharfen Treffer.
            </>
          }
          icon={FileSearch}
          title="Keine Daten zu dieser Adresse"
        />
      ) : (
        <>
          {!erasureResult ? (
            <NextStep
              action={
                <Button
                  disabled={busy}
                  icon={Download}
                  loading={exportSubject.isPending}
                  onClick={() => exportSubject.mutate(report.subjectEmail)}
                  variant="primary"
                >
                  Auskunft erstellen
                </Button>
              }
              consequence="Auskunft als JSON-Datei herunterladen. Dabei ändert sich nichts an den gespeicherten Daten."
              data-testid="privacy-next-step"
            />
          ) : null}

          <div className="system-grid">
            <section
              aria-labelledby="privacy-subject-title"
              className="panel"
              data-testid="privacy-summary"
            >
              <header className="panel-header">
                <h2 className="mono" id="privacy-subject-title">
                  {report.subjectEmail}
                </h2>
                {erasureResult ? (
                  <span className="stamp tone-neutral">Anonymisiert</span>
                ) : (
                  <Badge tone="info">
                    {evidenceCount}{" "}
                    {evidenceCount === 1 ? "Nachweis" : "Nachweise"}
                  </Badge>
                )}
              </header>
              <ul className="svc-list" aria-label="Nachweise und Sperren">
                {report.consents.map((consent) => {
                  const active = consent.revokedAt === null;
                  const target = { consent, kind: "consent" } as const;
                  const blocks =
                    withdrawalText(target).action === "Kontakt sperren";
                  return (
                    <li
                      className="svc-row"
                      data-consent-id={consent.id}
                      key={consent.id}
                    >
                      <Icon icon={active ? Info : ShieldAlert} size={16} />
                      <span className="svc-name">
                        {consent.evidenceKind === "notice_acknowledgement"
                          ? "Datenschutzhinweis zur Kenntnis genommen"
                          : "Einwilligung"}{" "}
                        · {purposeLabels[consent.purpose]}
                      </span>
                      <span className="svc-state">
                        {active ? (
                          <Button
                            disabled={busy}
                            onClick={() => setRevokeTarget(target)}
                            size="sm"
                            variant="secondary"
                          >
                            {withdrawalText(target).action}
                          </Button>
                        ) : (
                          <Badge tone="warn">
                            {blocks ? "Gesperrt" : "Widerrufen"}
                          </Badge>
                        )}
                      </span>
                      <span className="svc-detail small muted">
                        Textversion{" "}
                        <span className="mono">{consent.textVersion}</span> ·{" "}
                        {consent.source} · erfasst{" "}
                        {formatDateTime(consent.grantedAt)}
                        {consent.revokedAt
                          ? ` · ${blocks ? "gesperrt" : "widerrufen"} ${formatDateTime(consent.revokedAt)}`
                          : ""}
                      </span>
                      <span
                        className="svc-detail small muted"
                        data-testid="privacy-legal-basis"
                      >
                        Rechtsgrundlage: {legalBasis(consent)}
                      </span>
                    </li>
                  );
                })}
                {photoConsents.map((order) => (
                  <li className="svc-row" key={`photos-${order.commitmentId}`}>
                    <Icon
                      icon={order.photoConsentRevokedAt ? ShieldAlert : Info}
                      size={16}
                    />
                    <span className="svc-name">
                      Einwilligung · Fotos bei der Lieferung
                    </span>
                    <span className="svc-state">
                      {order.photoConsentRevokedAt ? (
                        <Badge tone="warn">Widerrufen</Badge>
                      ) : (
                        <Button
                          disabled={busy}
                          onClick={() =>
                            setRevokeTarget({
                              commitmentId: order.commitmentId,
                              kind: "photos",
                            })
                          }
                          size="sm"
                          variant="secondary"
                        >
                          Einwilligung widerrufen
                        </Button>
                      )}
                    </span>
                    <span className="svc-detail small muted">
                      Textversion{" "}
                      <span className="mono">
                        {order.photoConsentTextVersion}
                      </span>{" "}
                      · erfasst {formatDateTime(order.photoConsentAt!)}
                      {order.photoConsentRevokedAt
                        ? ` · widerrufen ${formatDateTime(order.photoConsentRevokedAt)}`
                        : ""}
                    </span>
                    <span className="svc-detail small muted">
                      Rechtsgrundlage: Einwilligung der Person
                    </span>
                  </li>
                ))}
              </ul>
              <div className="panel-pad stack">
                {report.consents.some(
                  (consent) =>
                    consent.revokedAt === null &&
                    withdrawalText({ consent, kind: "consent" }).action ===
                      "Kontakt sperren",
                ) ? (
                  <p className="small muted">
                    <strong>Kontakt sperren:</strong> Akquise und Marketing per
                    E-Mail enden, der Newsletter auch. Der Nachweis bleibt
                    erhalten, Bestellungen und Rechnungen ändern sich nicht.
                  </p>
                ) : null}
                {report.suppressions.length ? (
                  <div className="callout tone-warn" role="status">
                    <Icon icon={ShieldAlert} size={16} />
                    <span>
                      <strong>Folgekontakt gesperrt:</strong>{" "}
                      {report.suppressions
                        .map(
                          (item) =>
                            `${purposeLabels[item.purpose]} per ${channelLabels[item.channel]}`,
                        )
                        .join(" · ")}
                    </span>
                  </div>
                ) : (
                  <p className="small muted">
                    <strong>Keine Kontaktsperre:</strong> Akquise und Marketing
                    sind für diese Adresse nicht gesperrt.
                  </p>
                )}
                <DetailProps
                  items={report.references.map((item) => ({
                    label: referenceLabels[item.referenceType],
                    value: (
                      <span>
                        <span className="mono">{item.label}</span>
                        {item.status ? (
                          <span className="subtle">
                            {" "}
                            (
                            {referenceStatusLabels[item.referenceType][
                              item.status
                            ] ?? item.status}
                            )
                          </span>
                        ) : null}
                      </span>
                    ),
                  }))}
                />
                <div className="callout">
                  <Icon icon={Info} size={16} />
                  <span>
                    Rechnungen bleiben unverändert erhalten (gesetzliche
                    Aufbewahrung). Eine Anonymisierung ersetzt nur Kontaktdaten
                    außerhalb der Rechnungsbelege.
                  </span>
                </div>
              </div>
            </section>

            <section
              aria-labelledby="privacy-retention-title"
              className="panel"
              data-testid="privacy-retention"
            >
              <header className="panel-header">
                <h2 id="privacy-retention-title">Aufbewahrung</h2>
                <span className="small muted">
                  Freigegebene Rechtsgrundlage · Version{" "}
                  {report.retention.legalConfigurationVersion}
                </span>
              </header>
              <div className="panel-pad">
                <DetailProps
                  items={[
                    {
                      label: "Rechnungen & PDFs",
                      value: `${report.retention.invoiceDays} Tage`,
                    },
                    {
                      label: "Bestellungen",
                      value: `${report.retention.commitmentDays} Tage`,
                    },
                    {
                      label: "Kontaktdaten",
                      value: `${report.retention.contactDays} Tage`,
                    },
                    {
                      label: "Einwilligungsnachweise",
                      value: `${report.retention.consentEvidenceDays} Tage`,
                    },
                    {
                      label: "Protokoll",
                      value: `${report.retention.auditDays} Tage`,
                    },
                  ]}
                />
              </div>
            </section>

            {!erasureResult ? (
              <section
                aria-labelledby="privacy-erase-title"
                className="panel"
                data-testid="privacy-erase"
              >
                <header className="panel-header">
                  <h2 id="privacy-erase-title">Daten anonymisieren</h2>
                </header>
                <div className="panel-pad stack">
                  <p className="small muted">
                    Ersetzt Bestell- und Kontaktdaten dieser Person endgültig.
                    Rechnungen bleiben unverändert (gesetzliche Aufbewahrung).
                    Zur Sicherheit wiederholen Sie im nächsten Schritt die
                    E-Mail-Adresse.
                  </p>
                  <div className="cluster">
                    <Button
                      disabled={busy}
                      icon={UserX}
                      onClick={() => {
                        setErasureConfirmation("");
                        setEraseOpen(true);
                      }}
                      size="sm"
                      variant="danger"
                    >
                      Anonymisieren …
                    </Button>
                  </div>
                </div>
              </section>
            ) : null}

            <section aria-labelledby="open-title" className="panel">
              <header className="panel-header">
                <h2 id="open-title">Offene Entscheidungen</h2>
              </header>
              <ul className="panel-pad stack small">
                {report.openLegalDecisions.map((decision) => (
                  <li className="cluster" key={decision}>
                    <Icon icon={Database} size={14} />
                    {decision}
                  </li>
                ))}
                <li className="cluster">
                  <Icon icon={Database} size={14} />
                  Löschung im CRM (Twenty) erfolgt noch manuell durch die
                  Systemverwaltung.
                </li>
              </ul>
            </section>
          </div>
        </>
      )}

      <ConfirmDialog
        confirmLabel={withdrawal.confirm}
        description={withdrawal.consequence}
        onConfirm={() => revokeTarget && revoke.mutate(revokeTarget)}
        onOpenChange={(open) =>
          !open && !revoke.isPending && setRevokeTarget(null)
        }
        open={revokeTarget !== null}
        pending={revoke.isPending}
        title={withdrawal.title}
        tone="danger"
      />
      <Modal
        description="Bestell- und Kontaktdaten werden unwiderruflich anonymisiert. Ausgestellte Rechnungen und ihre PDFs bleiben unverändert erhalten."
        footer={
          <>
            <Button
              disabled={erase.isPending}
              onClick={() => setEraseOpen(false)}
              variant="ghost"
            >
              Abbrechen
            </Button>
            <Button
              disabled={erasureConfirmation !== report?.subjectEmail}
              form={eraseFormId}
              icon={UserX}
              loading={erase.isPending}
              type="submit"
              variant="danger"
            >
              Verbindlich anonymisieren
            </Button>
          </>
        }
        onClose={() => {
          if (!erase.isPending) setEraseOpen(false);
        }}
        open={eraseOpen && Boolean(report?.found)}
        role="alertdialog"
        size="sm"
        title="Operative Daten anonymisieren?"
      >
        <form
          id={eraseFormId}
          onSubmit={(event) => {
            event.preventDefault();
            if (report && erasureConfirmation === report.subjectEmail) {
              erase.mutate(report.subjectEmail);
            }
          }}
        >
          <Field
            hint="Zur Bestätigung die gefundene E-Mail-Adresse exakt wiederholen."
            label="Bestätigung"
          >
            <Input
              autoComplete="off"
              data-testid="privacy-erasure-confirmation"
              onChange={(event) => setErasureConfirmation(event.target.value)}
              placeholder={report?.subjectEmail}
              type="email"
              value={erasureConfirmation}
            />
          </Field>
        </form>
      </Modal>
    </div>
  );
}
