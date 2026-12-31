import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import type {
  AcquisitionActivityWorkItemResponse,
  AcquisitionAssignmentHistoryResponse,
  CurrentIdentityResponse,
  LeonAidApiClient,
  RecordedAcquisitionActivityResponse,
} from "@leonaid/api-client";
import { MessageSquarePlus } from "lucide-react";
import {
  Button,
  DetailProps,
  DetailSection,
  DetailTimeline,
  StatusMessage,
} from "@leonaid/ui";

import { formatDate, formatDateTime } from "../shared/dates";
import { channelLabels, ContactSheet, outcomeLabels } from "./contact-sheet";

/*
 * The detail of one assignment in the web pipeline: the sponsor's place and
 * contact from the board row, and who is responsible, the next step and the
 * history from the assignment itself.
 */

export const assignmentStatusLabels = {
  committed: "Zugesagt",
  contacted: "Kontaktiert",
  declined: "Abgesagt",
  handed_over: "Übergeben",
  open: "Offen",
} as const;

type AssignmentStatus = keyof typeof assignmentStatusLabels;

/**
 * The name the boards give an assignment whose sponsor the CRM no longer
 * has (CRM_PARTY_GONE_LABEL in application/activities.py; a unit test keeps
 * both equal).
 */
export const CRM_PARTY_GONE_LABEL = "Im CRM nicht mehr vorhanden";

function statusOf(state: Record<string, unknown>): AssignmentStatus | null {
  const value = state.status;
  return typeof value === "string" && value in assignmentStatusLabels
    ? (value as AssignmentStatus)
    : null;
}

function textOf(state: Record<string, unknown>, key: string): string | null {
  const value = state[key];
  return typeof value === "string" && value ? value : null;
}

const UNSPECIFIC_CHANGE = "Zuordnung geändert";

/** One history entry in words: what changed, most important change first. */
export function historyText(
  entry: Pick<
    AcquisitionAssignmentHistoryResponse,
    "newState" | "previousState"
  >,
): string {
  const before = statusOf(entry.previousState);
  const after = statusOf(entry.newState);
  if (!before) {
    return after && after !== "open"
      ? `Zuordnung angelegt (${assignmentStatusLabels[after]})`
      : "Zuordnung angelegt";
  }
  if (after && before !== after) {
    return before === "handed_over"
      ? `Zuordnung wieder aufgenommen (${assignmentStatusLabels[after]})`
      : `Status: ${assignmentStatusLabels[before]} → ${assignmentStatusLabels[after]}`;
  }
  const step = textOf(entry.newState, "nextAction");
  if (step !== textOf(entry.previousState, "nextAction")) {
    return step ? `Nächster Schritt: ${step}` : "Nächsten Schritt entfernt";
  }
  const due = textOf(entry.newState, "dueAt");
  if (due !== textOf(entry.previousState, "dueAt")) {
    return due ? `Fällig am ${formatDate(due)}` : "Termin entfernt";
  }
  if (entry.newState.priority !== entry.previousState.priority) {
    return "Priorität geändert";
  }
  return UNSPECIFIC_CHANGE;
}

/** Changes of the assignment and recorded contacts, newest first. */
function timeline(
  history: readonly AcquisitionAssignmentHistoryResponse[],
  contacts: readonly RecordedAcquisitionActivityResponse[],
) {
  const contactTimes = new Set(
    contacts.map((contact) => Date.parse(contact.occurredAt)),
  );
  return [
    ...history
      .map((entry) => ({
        actor: entry.changedByDisplayName,
        at: entry.changedAt,
        id: entry.id,
        text: historyText(entry),
      }))
      // Recording a contact also saves the assignment; without a visible
      // change that entry only repeats the contact.
      .filter(
        (entry) =>
          entry.text !== UNSPECIFIC_CHANGE ||
          !contactTimes.has(Date.parse(entry.at)),
      ),
    // After the changes: a contact and the status it set share one moment,
    // and the contact is what happened.
    ...contacts.map((contact) => ({
      actor: contact.actorDisplayName,
      at: contact.occurredAt,
      id: contact.id,
      text: `Kontakt: ${outcomeLabels[contact.outcome]} · ${channelLabels[contact.channel]}${contact.note ? ` – ${contact.note}` : ""}`,
    })),
  ]
    .map((entry, index) => ({ ...entry, index }))
    .sort((a, b) => Date.parse(b.at) - Date.parse(a.at) || b.index - a.index)
    .map((entry) => ({
      dateTime: entry.at,
      id: entry.id,
      text: entry.text,
      time: `${formatDateTime(entry.at)} · ${entry.actor}`,
    }));
}

export interface AssignmentDetailProps {
  readonly actionId: string;
  readonly client: LeonAidApiClient;
  /** The contacts of this assignment among those the board has loaded. */
  readonly contacts: readonly RecordedAcquisitionActivityResponse[];
  /** The board holds only the action's latest contacts; older ones exist. */
  readonly contactsTruncated: boolean;
  readonly identity: Pick<
    CurrentIdentityResponse,
    "actionMemberships" | "userId"
  >;
  readonly item: AcquisitionActivityWorkItemResponse;
}

export function AssignmentDetail({
  actionId,
  client,
  contacts,
  contactsTruncated,
  identity,
  item,
}: AssignmentDetailProps) {
  const [sheet, setSheet] = useState(false);
  const contactButton = useRef<HTMLButtonElement>(null);
  const details = useQuery({
    queryFn: () => client.getAcquisitionAssignment(actionId, item.assignmentId),
    queryKey: ["acquisition-assignment", actionId, item.assignmentId],
  });
  const blocked = (channel: "email" | "phone") =>
    item.suppressedChannels.includes(channel) ? " (Kontaktsperre)" : "";
  // The sponsor was deleted in the CRM: no contact can be recorded any
  // more, so the pipeline itself offers to end the assignment.
  const gone = item.partyDisplayName === CRM_PARTY_GONE_LABEL;
  const endable =
    gone && ["open", "contacted", "committed"].includes(item.status);
  const acquirer = details.data?.assignment;
  // Core's rule: only the acquirer of the assignment records its contacts.
  const mayRecord =
    !gone &&
    item.status !== "handed_over" &&
    acquirer?.acquirerUserId === identity.userId &&
    identity.actionMemberships.some(
      (membership) =>
        membership.actionId === actionId && membership.role === "acquirer",
    );
  const queryClient = useQueryClient();
  const end = useMutation({
    mutationFn: () =>
      client.updateAcquisitionAssignment(actionId, item.assignmentId, {
        dueAt: null,
        nextAction: null,
        priority: item.priority,
        revision: item.revision,
        status: "declined",
      }),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({
          queryKey: ["acquisition-admin-board", actionId],
        }),
        queryClient.invalidateQueries({
          queryKey: ["acquisition-assignment", actionId, item.assignmentId],
        }),
      ]),
  });
  return (
    <div
      className="acq-admin-detail"
      data-assignment-id={item.assignmentId}
      data-testid="acquisition-assignment-detail"
    >
      {gone ? (
        <StatusMessage tone="warning">
          <strong>Sponsor im CRM nicht mehr vorhanden</strong>
          <p>
            Der Sponsor dieser Zuordnung wurde im CRM gelöscht. Name und
            Kontaktdaten stehen deshalb nicht mehr zur Verfügung.
            {endable
              ? " Sie können die Zuordnung als abgesagt abschließen."
              : ""}
          </p>
          {endable ? (
            <Button
              data-testid="acquisition-assignment-end"
              disabled={end.isPending}
              onClick={() => end.mutate()}
              variant="secondary"
            >
              Zuordnung abschließen
            </Button>
          ) : null}
          {end.isError ? (
            <p role="alert">
              Die Zuordnung konnte nicht abgeschlossen werden. Laden Sie die
              Seite neu und versuchen Sie es erneut.
            </p>
          ) : null}
        </StatusMessage>
      ) : null}
      <DetailSection title="Sponsor">
        <DetailProps
          items={[
            {
              label: "Ort",
              value:
                [item.postalCode, item.city].filter(Boolean).join(" ") ||
                "Nicht gepflegt",
            },
            {
              label: "Ansprechperson",
              value: item.contactName ?? "Nicht gepflegt",
            },
            {
              label: "E-Mail",
              value: item.email
                ? `${item.email}${blocked("email")}`
                : "Nicht gepflegt",
            },
            {
              label: "Telefon",
              value: item.phone
                ? `${item.phone}${blocked("phone")}`
                : "Nicht gepflegt",
            },
          ]}
        />
      </DetailSection>
      <DetailSection title="Zuordnung">
        <DetailProps
          items={[
            {
              label: "Akquisiteur",
              value:
                details.data?.assignment.acquirerDisplayName ??
                item.assignedAcquirers
                  .map((person) => person.displayName)
                  .join(", "),
            },
            { label: "Status", value: assignmentStatusLabels[item.status] },
            {
              label: "Nächster Schritt",
              value: item.nextAction ?? "Noch nicht geplant",
            },
            {
              label: "Fällig",
              value: item.dueAt ? formatDate(item.dueAt) : "Nicht terminiert",
            },
          ]}
        />
        {mayRecord ? (
          <div className="acq-admin-contact">
            <Button
              data-testid="acquisition-record-contact"
              icon={MessageSquarePlus}
              onClick={() => setSheet(true)}
              ref={contactButton}
              variant="primary"
            >
              Kontakt erfassen
            </Button>
            <ContactSheet
              actionId={actionId}
              client={client}
              item={item}
              onClose={() => setSheet(false)}
              open={sheet}
              returnFocus={contactButton}
              surface="web"
            />
          </div>
        ) : acquirer && !gone && item.status !== "handed_over" ? (
          <p
            className="acq-admin-contact-hint"
            data-testid="acquisition-contact-hint"
          >
            Kontakte zu diesem Sponsor erfasst {acquirer.acquirerDisplayName},
            in der Akquise-App oder hier.
          </p>
        ) : null}
      </DetailSection>
      <DetailSection title="Verlauf">
        {details.isPending ? (
          <p aria-live="polite" role="status">
            Verlauf wird geladen
          </p>
        ) : details.isError ? (
          <StatusMessage tone="error">
            <p>Der Verlauf konnte nicht geladen werden.</p>
            <Button onClick={() => void details.refetch()} variant="secondary">
              Erneut laden
            </Button>
          </StatusMessage>
        ) : (
          <>
            <DetailTimeline items={timeline(details.data.history, contacts)} />
            {contactsTruncated ? (
              <p className="acq-admin-contact-hint">
                Der Verlauf nennt nur Kontakte, die zu den letzten 100 der
                Aktion gehören.
              </p>
            ) : null}
          </>
        )}
      </DetailSection>
    </div>
  );
}
