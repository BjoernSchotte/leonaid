import type {
  InvoiceDeliveryResponse,
  InvoiceRecordResponse,
} from "@leonaid/api-client";

import { formatDate, formatDateTime, formatMoney } from "./invoice-format";

export interface InvoiceHistoryEntry {
  readonly dateTime: string;
  readonly id: string;
  readonly text: string;
  readonly time: string;
}

/**
 * What happened to one invoice, newest first: approval, deliveries, payments,
 * cancellation and refund, each with its time and who did it. It is derived
 * from the invoice record itself, so it cannot contradict the page above it.
 */
export function invoiceHistory(
  record: InvoiceRecordResponse,
): InvoiceHistoryEntry[] {
  const { invoice, cancellation } = record;
  const entries: InvoiceHistoryEntry[] = [];
  const add = (
    id: string,
    dateTime: string,
    text: string,
    actor?: string | null,
  ) =>
    entries.push({
      dateTime,
      id,
      text,
      time: actor
        ? `${formatDateTime(dateTime)} · ${actor}`
        : formatDateTime(dateTime),
    });
  const addDelivery = (delivery: InvoiceDeliveryResponse, subject: string) => {
    add(
      `${delivery.id}:requested`,
      delivery.requestedAt,
      `Versand der ${subject} an ${delivery.recipientEmail} beauftragt`,
      delivery.requestedByDisplayName,
    );
    if (delivery.lastRetriedAt) {
      add(
        `${delivery.id}:retried`,
        delivery.lastRetriedAt,
        `Fehlgeschlagener Versand der ${subject} erneut gestartet`,
        delivery.lastRetriedByDisplayName,
      );
    }
    if (delivery.sentAt) {
      add(`${delivery.id}:sent`, delivery.sentAt, `${subject} versendet`);
    }
  };

  add(
    "approved",
    invoice.issuedAt,
    "Rechnung freigegeben und ausgestellt",
    record.approvedByDisplayName,
  );
  for (const delivery of record.deliveries) addDelivery(delivery, "Rechnung");
  for (const payment of record.payments ?? []) {
    const amount = formatMoney(payment.amountMinor, payment.currency);
    add(
      payment.id,
      payment.recordedAt,
      `Zahlung über ${amount} erfasst, eingegangen am ${formatDate(payment.receivedOn)}`,
      payment.recordedByDisplayName,
    );
    if (payment.reversal) {
      add(
        payment.reversal.id,
        payment.reversal.reversedAt,
        `Zahlung über ${amount} zurückgebucht: ${payment.reversal.reason}`,
        payment.reversal.reversedByDisplayName,
      );
    }
  }
  if (cancellation) {
    add(
      cancellation.id,
      cancellation.requestedAt,
      `Rechnung storniert: ${cancellation.reason}`,
      cancellation.requestedByDisplayName,
    );
    // A withdrawal clears the marker on the cancellation and keeps it here.
    for (const item of cancellation.refundWithdrawals) {
      const refund = `Erstattung vom ${formatDate(item.settledOn)}`;
      add(
        `${item.id}:settled`,
        item.settledAt,
        `${refund} vermerkt`,
        item.settledByDisplayName,
      );
      add(
        `${item.id}:withdrawn`,
        item.withdrawnAt,
        `Vermerk der ${refund} zurückgenommen: ${item.reason}`,
        item.withdrawnByDisplayName,
      );
    }
    if (cancellation.refundSettledOn && cancellation.refundSettledAt) {
      add(
        "refund",
        cancellation.refundSettledAt,
        `Erstattung vom ${formatDate(cancellation.refundSettledOn)} vermerkt`,
        cancellation.refundSettledByDisplayName,
      );
    }
  }
  for (const delivery of record.cancellationDeliveries ?? []) {
    addDelivery(delivery, "Stornorechnung");
  }
  // Newest first; entries of the same moment keep their order of cause.
  return entries
    .map((entry, index) => ({ entry, index }))
    .sort(
      (a, b) =>
        Date.parse(b.entry.dateTime) - Date.parse(a.entry.dateTime) ||
        b.index - a.index,
    )
    .map(({ entry }) => entry);
}
