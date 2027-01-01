/*
 * "Kontakt mit …" bottom sheet of the sponsor detail (prototype
 * pwa/Acquire.tsx ContactSheet): outcome, way of contact, follow-up, note.
 */
import { X } from "lucide-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type RefObject,
} from "react";

import {
  ApiError,
  type AcquisitionActivityWorkItemResponse,
  type LeonAidApiClient,
  type RecordAcquisitionActivityRequest,
} from "@leonaid/api-client";
import {
  Button,
  Field,
  Icon,
  Input,
  StatusIcon,
  StatusMessage,
  Textarea,
  useOptionalToast,
  type StatusShape,
} from "@leonaid/ui";

import type { SubmitOutcome } from "../offline/controller";
import { useOfflineRuntime } from "../offline/runtime";
import { localIsoDate } from "../shared/dates";

type Outcome = RecordAcquisitionActivityRequest["outcome"];
type Channel = RecordAcquisitionActivityRequest["channel"];

export const outcomeLabels: Readonly<Record<Outcome, string>> = {
  reached: "Erreicht",
  no_answer: "Nicht erreicht",
  interested: "Interessiert",
  follow_up: "Später nachfassen",
  committed: "Zugesagt",
  declined: "Abgesagt",
};

const outcomeShapes: Readonly<Record<Outcome, StatusShape>> = {
  reached: "open",
  no_answer: "draft",
  interested: "review",
  follow_up: "progress",
  committed: "done",
  declined: "cancelled",
};

export const channelLabels: Readonly<Record<Channel, string>> = {
  phone: "Telefon",
  email: "E-Mail",
  in_person: "Persönlich",
};

const OUTCOMES: readonly Outcome[] = [
  "no_answer",
  "reached",
  "interested",
  "follow_up",
  "committed",
  "declined",
];

/** A follow-up is planned unless the sponsor decided (prototype rule). */
function plansFollowUp(outcome: Outcome) {
  return outcome !== "committed" && outcome !== "declined";
}

/** The proposed follow-up: a week later, on a working day. */
export function nextWeek(now: Date = new Date()) {
  const day = new Date(`${localIsoDate(now)}T12:00:00Z`);
  day.setUTCDate(day.getUTCDate() + 7);
  const weekend = { 0: 1, 6: 2 }[day.getUTCDay()] ?? 0;
  day.setUTCDate(day.getUTCDate() + weekend);
  return day.toISOString().slice(0, 10);
}

type Surface = "pwa" | "web";

/** The app says "du", the administration says "Sie". */
function errorCopy(error: unknown, surface: Surface) {
  const du = surface === "pwa";
  if (
    error instanceof ApiError &&
    error.detail.code === "assignment_revision_conflict"
  ) {
    return du
      ? "Der Sponsor wurde parallel geändert. Der aktuelle Stand ist geladen; prüfe deine Angaben und speichere erneut."
      : "Der Sponsor wurde parallel geändert. Der aktuelle Stand ist geladen; prüfen Sie Ihre Angaben und speichern Sie erneut.";
  }
  if (error instanceof ApiError && error.detail.code === "contact_suppressed") {
    return du
      ? "Dieser Kontaktweg ist für den Sponsor gesperrt. Wähle einen erlaubten Kontaktweg."
      : "Dieser Kontaktweg ist für den Sponsor gesperrt. Wählen Sie einen erlaubten Kontaktweg.";
  }
  if (error instanceof ApiError && error.status === 403) {
    return du
      ? "Du bist dieser Aktion nicht als Akquisiteur zugeordnet."
      : "Sie sind dieser Aktion nicht als Akquisiteur zugeordnet.";
  }
  return du
    ? "Der Kontakt konnte nicht gespeichert werden. Prüfe deine Verbindung; deine Eingaben bleiben erhalten."
    : "Der Kontakt konnte nicht gespeichert werden. Prüfen Sie die Verbindung; Ihre Eingaben bleiben erhalten.";
}

/** The confirmation of §12.3: sent, kept on the device, or a decision. */
function queuedToast(outcome: SubmitOutcome | null) {
  if (!outcome || outcome.state === "accepted" || outcome.state === "sent") {
    return { title: "Kontakt erfasst.", tone: "success" as const };
  }
  if (outcome.state === "queued") {
    return {
      title:
        outcome.reason === "paused"
          ? "Kontakt gespeichert. Melde dich wieder an, damit LeonAid ihn senden kann."
          : outcome.reason === "retry"
            ? "Kontakt gespeichert. LeonAid ist gerade nicht erreichbar; die App sendet ihn gleich."
            : "Kontakt gespeichert. Wird gesendet, sobald du wieder online bist.",
      tone: "success" as const,
    };
  }
  return {
    title:
      "Kontakt gespeichert. Er braucht deine Entscheidung in der Warteschlange.",
    tone: "info" as const,
  };
}

export function ContactSheet({
  actionId,
  client,
  dependsOn = null,
  item,
  onClose,
  open,
  returnFocus,
  surface = "pwa",
}: {
  readonly actionId: string;
  readonly client: LeonAidApiClient;
  /** A sponsor draft this contact waits for (offline queue §9.2). */
  readonly dependsOn?: string | null;
  readonly item: AcquisitionActivityWorkItemResponse;
  readonly onClose: () => void;
  readonly open: boolean;
  /** Takes the focus when the sheet closes ("Kontakt erfassen"). */
  readonly returnFocus?: RefObject<HTMLElement | null>;
  readonly surface?: Surface;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const queries = useQueryClient();
  const toast = useOptionalToast();
  const allowed = (channel: Channel) =>
    channel === "in_person" ||
    !item.suppressedChannels.includes(channel as "email" | "phone");
  const [outcome, setOutcome] = useState<Outcome>("no_answer");
  const [channel, setChannel] = useState<Channel>(
    allowed("phone") ? "phone" : "in_person",
  );
  const [dueOn, setDueOn] = useState(nextWeek);
  const [nextAction, setNextAction] = useState("Nachfassen");
  const [note, setNote] = useState("");

  const opener = useRef<Element | null>(null);
  const pointerDownOnBackdrop = useRef(false);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      // A failed save of an earlier opening is not shown again.
      record.reset();
      opener.current = document.activeElement;
      dialog.showModal();
    }
    if (!open && dialog.open) {
      dialog.close();
      // The sheet returns the focus itself (no reliance on the browser's
      // or the shared Modal's fallback): to "Kontakt erfassen", else to
      // what had it before.
      const target =
        returnFocus?.current ??
        (opener.current instanceof HTMLElement ? opener.current : null);
      target?.focus();
    }
  }, [open]);

  // The app's board, and the administration's board and detail.
  const refresh = () =>
    Promise.all(
      [
        "acquisition-activity-board",
        "acquisition-admin-board",
        "acquisition-assignment",
      ].map((key) => queries.invalidateQueries({ queryKey: [key, actionId] })),
    );

  const runtime = useOfflineRuntime();
  // Drain mode (flag off, entries left) sends old entries but queues none.
  const queue = runtime.enabled ? runtime.queue : null;
  const record = useMutation({
    // With offline capture on, every contact goes through the queue, also
    // online (specs/pwa-offline-queue §9.1): saved first, then sent.
    mutationFn: async (
      body: RecordAcquisitionActivityRequest,
    ): Promise<SubmitOutcome | null> => {
      if (!queue) {
        await client.recordAcquisitionActivity(actionId, body);
        return null;
      }
      return queue.submit({
        actionId,
        assignmentId: item.assignmentId,
        base: { assignmentRevision: body.revision },
        dependsOn,
        kind: "activity",
        party: {
          displayName: item.partyDisplayName,
          id: item.partyId,
          kind: item.partyKind,
        },
        request: body,
      });
    },
    onError: () => void refresh(),
    onSuccess: async (outcome) => {
      toast?.show(queuedToast(outcome));
      setNote("");
      await refresh();
      onClose();
    },
  });

  const followUp = plansFollowUp(outcome);
  const pairMissing =
    followUp &&
    ((dueOn.length > 0 && nextAction.trim().length === 0) ||
      (dueOn.length === 0 && nextAction.trim().length > 0));

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pairMissing || !allowed(channel)) return;
    record.mutate({
      channel,
      dueOn: followUp && dueOn ? dueOn : null,
      nextAction: followUp && dueOn ? nextAction.trim() : null,
      note: note.trim() || null,
      outcome,
      partyId: item.partyId,
      partyKind: item.partyKind,
      revision: item.revision,
    });
  }

  return (
    <dialog
      aria-labelledby="contact-sheet-title"
      className={surface === "web" ? "pwa-sheet is-centered" : "pwa-sheet"}
      data-testid="contact-sheet"
      onCancel={(event) => {
        event.preventDefault();
        if (!record.isPending) onClose();
      }}
      onClick={(event) => {
        // A text selection that ends on the backdrop does not close it.
        const onBackdrop =
          pointerDownOnBackdrop.current && event.target === ref.current;
        pointerDownOnBackdrop.current = false;
        if (onBackdrop && !record.isPending) onClose();
      }}
      onClose={(event) => {
        if (event.target !== ref.current || !open) return;
        // Chromium closes on a repeated Esc without asking. While a contact
        // is being saved the form comes back, so its result is seen.
        if (record.isPending) ref.current.showModal();
        else onClose();
      }}
      onPointerDown={(event) => {
        pointerDownOnBackdrop.current = event.target === ref.current;
      }}
      ref={ref}
    >
      {open ? (
        <form className="pwa-sheet-body" id="activity-form" onSubmit={submit}>
          <header className="pwa-sheet-header">
            <h2 id="contact-sheet-title">
              Kontakt mit {item.partyDisplayName}
            </h2>
            <button
              aria-label="Schließen"
              className="pwa-sheet-close"
              disabled={record.isPending}
              onClick={onClose}
              type="button"
            >
              <Icon icon={X} size={20} />
            </button>
          </header>
          <fieldset className="pwa-fieldset">
            <legend className="field-label">Wie ist es gelaufen?</legend>
            <div className="pwa-options">
              {OUTCOMES.map((value) => (
                <label
                  className={`pwa-option${outcome === value ? " is-checked" : ""}`}
                  key={value}
                >
                  <input
                    checked={outcome === value}
                    className="sr-only"
                    name="outcome"
                    onChange={() => setOutcome(value)}
                    type="radio"
                    value={value}
                  />
                  {/* Decorative: the word follows. */}
                  <StatusIcon
                    label=""
                    size={16}
                    status={outcomeShapes[value]}
                  />
                  {outcomeLabels[value]}
                </label>
              ))}
            </div>
          </fieldset>
          <fieldset className="pwa-fieldset">
            <legend className="field-label">Kontaktweg</legend>
            <div aria-label="Kontaktweg" className="pwa-segment" role="group">
              {(["phone", "email", "in_person"] as const).map((value) => (
                <button
                  aria-pressed={channel === value}
                  disabled={!allowed(value)}
                  key={value}
                  onClick={() => setChannel(value)}
                  title={
                    allowed(value) ? undefined : "Für diesen Sponsor gesperrt"
                  }
                  type="button"
                >
                  {channelLabels[value]}
                </button>
              ))}
            </div>
            {item.suppressedChannels.some(
              (value) => value === "email" || value === "phone",
            ) ? (
              <p className="small muted">
                Gesperrte Kontaktwege sind nicht wählbar.
              </p>
            ) : null}
          </fieldset>
          {followUp ? (
            <>
              <Field label="Wiedervorlage am" optional>
                <Input
                  id="activity-due-on"
                  min={localIsoDate()}
                  onChange={(event) => setDueOn(event.target.value)}
                  type="date"
                  value={dueOn}
                />
              </Field>
              <Field
                error={
                  pairMissing
                    ? "Datum und nächster Schritt gehören zusammen."
                    : undefined
                }
                label="Nächster Schritt"
              >
                <Input
                  id="activity-next-action"
                  maxLength={300}
                  onChange={(event) => setNextAction(event.target.value)}
                  value={nextAction}
                />
              </Field>
            </>
          ) : null}
          <Field label="Notiz" optional>
            <Textarea
              id="activity-note"
              maxLength={2000}
              onChange={(event) => setNote(event.target.value)}
              placeholder="z. B. Chefin ab Montag wieder da"
              rows={3}
              value={note}
            />
          </Field>
          {record.isError ? (
            <StatusMessage tone="error">
              {errorCopy(record.error, surface)}
            </StatusMessage>
          ) : null}
          <Button
            className="pwa-wide"
            data-testid="activity-submit"
            disabled={Boolean(pairMissing)}
            loading={record.isPending}
            size="lg"
            type="submit"
            variant="primary"
          >
            Speichern
          </Button>
        </form>
      ) : null}
    </dialog>
  );
}
