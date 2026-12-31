import type {
  CommitmentRecordResponse,
  CommitmentResponse,
  DeliveryConfigurationResponse,
} from "@leonaid/api-client";

import { deliveryDetailsMissing } from "./delivery-completion";

/* Formatting shared by the orders list, its pane and the bulk release. */

export type OrderStatus = CommitmentResponse["status"];
export type OrderRow = CommitmentRecordResponse;

export const statusLabels: Readonly<Record<OrderStatus, string>> = {
  cancelled: "Storniert",
  confirmed: "Bestätigt",
  draft: "Entwurf",
  invoiced: "Rechnung gestellt",
  review_ready: "Prüfbereit",
};

export const sourceLabels = {
  acquisition: "Akquise",
  admin: "Verwaltung",
  public_form: "Öffentliches Formular",
} as const;

export const NO_WINDOW = "none";
export const NO_CAPTURER = "none";

export const euro = (amountMinor: number, currency: string) =>
  new Intl.NumberFormat("de-DE", { currency, style: "currency" }).format(
    amountMinor / 100,
  );

export const berlinDate = new Intl.DateTimeFormat("de-DE", {
  dateStyle: "medium",
  timeZone: "Europe/Berlin",
});
export const berlinDateTime = new Intl.DateTimeFormat("de-DE", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "Europe/Berlin",
});
export const shortDay = new Intl.DateTimeFormat("de-DE", {
  day: "2-digit",
  month: "2-digit",
  timeZone: "Europe/Berlin",
});

export function lineLabel(commitment: CommitmentResponse) {
  return commitment.lines
    .map((line) => `${line.quantity} × ${line.description}`)
    .join(", ");
}

/** Draft or review-ready orders that still lack invoice or delivery data. */
export function detailsMissing(
  commitment: CommitmentResponse,
  deliveryOn: boolean,
) {
  const editable =
    commitment.status === "draft" || commitment.status === "review_ready";
  return (
    editable &&
    (!commitment.invoiceRecipient ||
      deliveryDetailsMissing(commitment, deliveryOn))
  );
}

/**
 * What the order list and its pane show. A review-ready order can still lack
 * data, for example when delivery planning was switched on after it came in.
 * Its invoice cannot be released yet, so it is not shown as "Prüfbereit".
 */
export type OrderDisplayStatus = OrderStatus | "incomplete";

export const displayStatusLabels: Readonly<Record<OrderDisplayStatus, string>> =
  { ...statusLabels, incomplete: "Angaben fehlen" };

export function displayStatus(
  commitment: CommitmentResponse,
  deliveryOn: boolean,
): OrderDisplayStatus {
  return commitment.status === "review_ready" &&
    detailsMissing(commitment, deliveryOn)
    ? "incomplete"
    : commitment.status;
}

/** "08" for a full hour, "08:30" otherwise (prototype: "07–09 Uhr"). */
export function clock(value: string) {
  const time = value.slice(0, 5);
  return time.endsWith(":00") ? time.slice(0, 2) : time;
}

export function weekdayDay(isoDay: string) {
  const date = new Date(`${isoDay}T12:00:00Z`);
  const weekday = new Intl.DateTimeFormat("de-DE", {
    weekday: "short",
    timeZone: "UTC",
  })
    .format(date)
    .replace(".", "");
  return `${weekday} ${isoDay.slice(8, 10)}.${isoDay.slice(5, 7)}.`;
}

export function configuredWindowLabel(
  window: DeliveryConfigurationResponse["windows"][number],
) {
  return `${weekdayDay(window.deliveryOn)} · ${clock(window.startsAt)}–${clock(window.endsAt)} Uhr`;
}

/** "2027-02-03": the calendar day of an instant in the given zone. */
function zonedDay(date: Date, zone: string) {
  return new Intl.DateTimeFormat("de-DE", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    timeZone: zone,
  })
    .format(date)
    .split(".")
    .reverse()
    .join("-");
}

/** Label from an order's stored window snapshot (the window may be gone). */
export function snapshotWindowLabel(snapshot: Record<string, string>) {
  const zone = snapshot.timezone ?? "Europe/Berlin";
  const start = new Date(snapshot.startsAt ?? "");
  const end = new Date(snapshot.endsAt ?? "");
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()))
    return "Lieferfenster";
  const time = (date: Date) =>
    clock(
      new Intl.DateTimeFormat("de-DE", {
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23",
        timeZone: zone,
      }).format(date),
    );
  return `${weekdayDay(zonedDay(start, zone))} · ${time(start)}–${time(end)} Uhr`;
}

/**
 * The delivery day of an order ("2027-02-03"), read from its window snapshot
 * in the window's own zone, or undefined when the order has no window.
 */
export function deliveryDay(commitment: CommitmentResponse) {
  const snapshot = commitment.deliveryWindowSnapshot;
  const start = new Date(snapshot?.startsAt ?? "");
  if (!snapshot || Number.isNaN(start.getTime())) return undefined;
  return zonedDay(start, snapshot.timezone ?? "Europe/Berlin");
}

/**
 * The service date an invoice starts with: the order's delivery day, as
 * that is when the service is rendered. Without a window, or with a day
 * outside the action's run the server would refuse, the given fallback.
 */
export function defaultServiceOn(
  commitment: CommitmentResponse,
  action: { readonly startsOn: string; readonly endsOn: string },
  fallback: string = action.endsOn,
) {
  const day = deliveryDay(commitment);
  return day && day >= action.startsOn && day <= action.endsOn ? day : fallback;
}

/** Core's receive time and the device's capture time differ by more. */
const OFFLINE_GAP_MS = 5 * 60_000;

/**
 * A PWA capture sent later from the offline queue (specs/pwa-offline-queue
 * §11.2): every queued capture carries `capturedAt`, also online, so only
 * a gap of more than 5 minutes (Core's own tolerance) counts as offline.
 */
export function capturedOffline(record: {
  readonly createdAt: string;
  readonly commitment: { readonly capturedAt?: string | null };
}): boolean {
  const captured = record.commitment.capturedAt;
  if (!captured) return false;
  return Date.parse(record.createdAt) - Date.parse(captured) > OFFLINE_GAP_MS;
}
