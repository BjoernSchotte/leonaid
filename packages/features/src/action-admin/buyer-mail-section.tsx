import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import {
  ApiError,
  type BuyerMailConfigurationResponse,
  type LeonAidApiClient,
} from "@leonaid/api-client";
import {
  Badge,
  Button,
  ErrorState,
  Field,
  Select,
  Textarea,
  SkeletonRows,
  StatusMessage,
  Switch,
  useOptionalToast,
} from "@leonaid/ui";

import { actionErrorMessage } from "./errors";

export const buyerMailConfigurationKey = (actionId: string) =>
  ["buyer-mail-configuration", actionId] as const;

interface BuyerMailSectionProps {
  readonly actionId: string;
  readonly client: LeonAidApiClient;
  /** Archived action: the switches are shown, not changed. */
  readonly disabled: boolean;
  /** The action has the function "Auslieferung" (delivery windows). */
  readonly hasDelivery: boolean;
}

type Change = Partial<
  Pick<
    BuyerMailConfigurationResponse,
    | "internalOrderMails"
    | "deliveryDayMail"
    | "deliveryDaySendTime"
    | "teamOrderTo"
    | "teamOrderCc"
  >
>;

/** Addresses from a text field: comma, semicolon, space or line break. */
export function parseAddresses(value: string): string[] {
  return [
    ...new Set(
      value
        .split(/[\s,;]+/)
        .map((address) => address.trim().toLowerCase())
        .filter(Boolean),
    ),
  ];
}

/** The server's check (domain ``team_order_recipient``), for a hint only. */
export function isAddress(value: string): boolean {
  const at = value.lastIndexOf("@");
  if (at < 1 || value.indexOf("@") !== at) return false;
  const domain = value.slice(at + 1);
  return (
    domain.includes(".") &&
    !domain.startsWith(".") &&
    !domain.endsWith(".") &&
    value.length <= 254
  );
}

export const MAX_TEAM_ADDRESSES = 10;

/** 05:00 to 12:00 in half hours: the times the server accepts. */
export const SEND_TIMES: readonly string[] = Array.from(
  { length: 15 },
  (_, index) =>
    `${String(5 + Math.floor(index / 2)).padStart(2, "0")}:${index % 2 ? "30" : "00"}`,
);

/**
 * "E-Mails an Käufer" in the action's settings: the switches of
 * `action_buyer_mail_configuration`. A switch saves at once with the row's
 * revision; unlike the action's functions it can change while the action
 * runs. Mails for orders of the public form are not behind a switch.
 */
export function BuyerMailSection({
  actionId,
  client,
  disabled,
  hasDelivery,
}: BuyerMailSectionProps) {
  const cache = useQueryClient();
  const toast = useOptionalToast();
  const queryKey = buyerMailConfigurationKey(actionId);
  const [error, setError] = useState<string>();
  const query = useQuery({
    queryKey,
    queryFn: () => client.getBuyerMailConfiguration(actionId),
    refetchOnWindowFocus: false,
    retry: false,
  });
  const save = useMutation({
    mutationFn: (change: Change) => {
      const current = query.data!;
      return client.saveBuyerMailConfiguration(actionId, {
        expectedRevision: current.revision,
        internalOrderMails:
          change.internalOrderMails ?? current.internalOrderMails,
        deliveryDayMail: change.deliveryDayMail ?? current.deliveryDayMail,
        deliveryDaySendTime:
          change.deliveryDaySendTime ?? current.deliveryDaySendTime,
        // Sent only when the team form saves; a switch leaves the lists as
        // the server has them.
        ...(change.teamOrderTo !== undefined
          ? {
              teamOrderTo: change.teamOrderTo,
              teamOrderCc: change.teamOrderCc ?? [],
            }
          : {}),
      });
    },
    onMutate: () => setError(undefined),
    async onSuccess(result, change) {
      cache.setQueryData(queryKey, result);
      // The order list says per order whether a cancellation notifies.
      await cache.invalidateQueries({ queryKey: ["commitments", actionId] });
      if (change.internalOrderMails !== undefined) {
        toast?.show({
          title: result.internalOrderMails
            ? "Käufer erhalten ab jetzt E-Mails zu Bestellungen, die Mitglieder erfassen."
            : "Für Bestellungen, die Mitglieder erfassen, gehen keine E-Mails mehr an Käufer.",
          tone: "success",
        });
      }
      if (change.deliveryDayMail !== undefined) {
        toast?.show({
          title: result.deliveryDayMail
            ? `Käufer erhalten am Liefertag ab ${result.deliveryDaySendTime} Uhr eine E-Mail mit ihrem Lieferfenster.`
            : "Am Liefertag geht keine E-Mail mehr an Käufer.",
          tone: "success",
        });
      }
      if (change.teamOrderTo !== undefined) {
        toast?.show({
          title: result.teamOrderTo?.length
            ? "Neue Bestellungen werden an die eingetragenen Adressen gemeldet."
            : "Neue Bestellungen werden nicht mehr per E-Mail gemeldet.",
          tone: "success",
        });
      }
      if (change.deliveryDaySendTime !== undefined) {
        toast?.show({
          title: `Die E-Mail am Liefertag geht ab ${result.deliveryDaySendTime} Uhr hinaus.`,
          tone: "success",
        });
      }
    },
    async onError(cause) {
      // Someone else changed the switches: show their state.
      if (cause instanceof ApiError && cause.status === 409)
        await cache.invalidateQueries({ queryKey });
      setError(actionErrorMessage(cause).message);
    },
  });

  const heading = (
    <>
      <h2 className="tab-h2" id="buyer-mails-heading">
        E-Mails an Käufer
      </h2>
      <p className="small muted edit-section-intro">
        Wer über das öffentliche Bestellformular bestellt, erhält seine E-Mails
        immer. Hier legen Sie fest, welche E-Mails Käufer zusätzlich bekommen.
        Ein Schalter gilt sofort, auch während die Aktion läuft.
      </p>
      <p
        className="small muted edit-section-intro"
        data-testid="buyer-mail-privacy"
      >
        Bevor Sie einen Schalter einschalten: Die Datenschutzerklärung des Clubs
        muss diese E-Mails nennen (Abschnitt „Bestellungen, die ein Mitglied für
        Sie erfasst“). Ein System-Admin pflegt sie unter „Rechtliches“. LeonAid
        prüft das nicht.
      </p>
    </>
  );

  if (query.isPending) {
    return (
      <section
        aria-busy="true"
        aria-labelledby="buyer-mails-heading"
        className="edit-section"
        id="buyer-mails"
      >
        {heading}
        <SkeletonRows rows={2} />
      </section>
    );
  }
  if (query.isError) {
    return (
      <section
        aria-labelledby="buyer-mails-heading"
        className="edit-section"
        id="buyer-mails"
      >
        {heading}
        <ErrorState
          onRetry={() => void query.refetch()}
          title="Die E-Mail-Einstellungen konnten nicht geladen werden"
        >
          Der Server hat nicht geantwortet. Prüfen Sie die Verbindung und
          versuchen Sie es erneut.
        </ErrorState>
      </section>
    );
  }
  const configuration = query.data;
  return (
    <section
      aria-labelledby="buyer-mails-heading"
      className="edit-section"
      data-testid="buyer-mail-section"
      id="buyer-mails"
    >
      {heading}
      <ul className="choice-list">
        <li className="buyer-mail-switch">
          <div className="buyer-mail-switch-text">
            <label htmlFor="buyer-mail-internal">
              <strong>E-Mails für Bestellungen, die Mitglieder erfassen</strong>
            </label>
            <p className="small muted" id="buyer-mail-internal-description">
              Der Käufer erhält eine Bestellbestätigung, sobald die Bestellung
              prüfbereit ist, und eine Nachricht, wenn sie storniert wird. Das
              gilt für Bestellungen aus der Akquise und aus der Verwaltung, wenn
              in der Bestellung eine E-Mail-Adresse des Käufers steht. Entwürfe
              senden nichts.
            </p>
          </div>
          <Badge tone={configuration.internalOrderMails ? "ok" : "neutral"}>
            {configuration.internalOrderMails ? "An" : "Aus"}
          </Badge>
          <Switch
            aria-describedby="buyer-mail-internal-description"
            checked={configuration.internalOrderMails}
            data-testid="buyer-mail-internal"
            disabled={disabled || save.isPending}
            id="buyer-mail-internal"
            onChange={(event) =>
              save.mutate({ internalOrderMails: event.target.checked })
            }
          />
        </li>
        <li className="buyer-mail-switch">
          <div className="buyer-mail-switch-text">
            <label htmlFor="buyer-mail-delivery-day">
              <strong>E-Mail am Liefertag</strong>
            </label>
            <p className="small muted" id="buyer-mail-delivery-day-description">
              Der Käufer erhält am Tag der Lieferung eine E-Mail mit seinem
              Lieferfenster, zum Beispiel „Ihre Lieferung kommt heute zwischen
              10:00 und 12:00 Uhr“. Sie geht an jede offene Bestellung des Tages
              mit E-Mail-Adresse, auch an Bestellungen aus dem öffentlichen
              Formular. Stornierte und schon abgehakte Bestellungen bekommen
              keine.
              {hasDelivery
                ? null
                : " Diese Aktion hat die Funktion „Auslieferung“ nicht; der Schalter bleibt deshalb aus."}
            </p>
          </div>
          <Badge tone={configuration.deliveryDayMail ? "ok" : "neutral"}>
            {configuration.deliveryDayMail ? "An" : "Aus"}
          </Badge>
          <Switch
            aria-describedby="buyer-mail-delivery-day-description"
            checked={configuration.deliveryDayMail}
            data-testid="buyer-mail-delivery-day"
            disabled={
              disabled ||
              save.isPending ||
              // Switching off stays possible when the function is gone.
              (!hasDelivery && !configuration.deliveryDayMail)
            }
            id="buyer-mail-delivery-day"
            onChange={(event) =>
              save.mutate({ deliveryDayMail: event.target.checked })
            }
          />
        </li>
      </ul>
      {hasDelivery || configuration.deliveryDayMail ? (
        <Field
          className="buyer-mail-send-time"
          hint="Ortszeit der Aktion (Zeitzone der Lieferfenster). Ein Lieferfenster, das vor dieser Uhrzeit endet, bekommt keine E-Mail."
          label="E-Mail am Liefertag senden ab"
        >
          <Select
            data-testid="buyer-mail-send-time"
            disabled={disabled || save.isPending}
            onChange={(event) =>
              save.mutate({ deliveryDaySendTime: event.target.value })
            }
            value={configuration.deliveryDaySendTime}
          >
            {[...new Set([configuration.deliveryDaySendTime, ...SEND_TIMES])]
              .sort()
              .map((time) => (
                <option key={time} value={time}>
                  {time} Uhr
                </option>
              ))}
          </Select>
        </Field>
      ) : null}
      <TeamOrderMailForm
        // A new server state (save, someone else's change) resets the form.
        key={`${configuration.revision}`}
        cc={configuration.teamOrderCc ?? []}
        disabled={disabled}
        onSave={(teamOrderTo, teamOrderCc) =>
          save.mutate({ teamOrderTo, teamOrderCc })
        }
        pending={save.isPending}
        to={configuration.teamOrderTo ?? []}
      />
      {error ? <StatusMessage tone="error">{error}</StatusMessage> : null}
    </section>
  );
}

/**
 * "Neue Bestellungen melden an": the To and Cc lists of the club's mail on
 * every new order (``application.team_order_mails``). One mail per order to
 * all addresses, so the team sees who else knows.
 */
function TeamOrderMailForm({
  cc,
  disabled,
  onSave,
  pending,
  to,
}: {
  readonly cc: readonly string[];
  readonly disabled: boolean;
  readonly onSave: (to: string[], cc: string[]) => void;
  readonly pending: boolean;
  readonly to: readonly string[];
}) {
  const [toText, setToText] = useState(to.join("\n"));
  const [ccText, setCcText] = useState(cc.join("\n"));
  const toList = parseAddresses(toText);
  const ccList = parseAddresses(ccText);
  const problem = (list: string[]) => {
    const invalid = list.filter((address) => !isAddress(address));
    if (invalid.length)
      return `Keine gültige E-Mail-Adresse: ${invalid.slice(0, 3).join(", ")}`;
    if (list.length > MAX_TEAM_ADDRESSES)
      return `Höchstens ${MAX_TEAM_ADDRESSES} Adressen.`;
    return undefined;
  };
  const toError = problem(toList);
  const ccError =
    problem(ccList) ??
    (ccList.length && !toList.length
      ? "Kopie (CC) braucht mindestens eine Adresse unter „Empfänger (An)“."
      : undefined);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (toError || ccError) return;
    onSave(toList, ccList);
  };
  return (
    <form
      aria-labelledby="team-order-mail-heading"
      className="buyer-mail-team"
      data-testid="team-order-mail"
      noValidate
      onSubmit={submit}
    >
      <h3 className="buyer-mail-team-heading" id="team-order-mail-heading">
        Neue Bestellungen melden an
      </h3>
      <p className="small muted">
        Bei jeder neuen Bestellung geht eine kurze E-Mail an diese Adressen:
        Bestellnummer, Besteller, Positionen, Lieferfenster und ein Link in
        LeonAid. Anschrift, Telefon und Nachricht des Bestellers stehen nicht
        darin. Alle Empfänger erhalten dieselbe E-Mail und sehen einander.
        Bleibt „Empfänger (An)“ leer, geht keine E-Mail hinaus.
      </p>
      <Field
        error={toError}
        hint="Getrennt durch Komma oder Zeilenumbruch."
        label="Empfänger (An)"
        optional
      >
        <Textarea
          data-testid="team-order-mail-to"
          disabled={disabled || pending}
          onChange={(event) => setToText(event.target.value)}
          rows={2}
          value={toText}
        />
      </Field>
      <Field error={ccError} label="Kopie (CC)" optional>
        <Textarea
          data-testid="team-order-mail-cc"
          disabled={disabled || pending}
          onChange={(event) => setCcText(event.target.value)}
          rows={2}
          value={ccText}
        />
      </Field>
      <div className="tab-head">
        <Button
          data-testid="team-order-mail-save"
          disabled={disabled}
          loading={pending}
          type="submit"
          variant="primary"
        >
          Empfänger speichern
        </Button>
      </div>
    </form>
  );
}
