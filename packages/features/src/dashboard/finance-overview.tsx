import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  HandCoins,
  type LucideIcon,
  MailWarning,
  Receipt,
  ReceiptEuro,
} from "lucide-react";
import { useMemo, useState } from "react";

import type {
  CurrentIdentityResponse,
  LeonAidApiClient,
} from "@leonaid/api-client";
import { ErrorState, Icon, SkeletonRows } from "@leonaid/ui";
import { ADMIN_BASE } from "@leonaid/ui/base-paths";

import {
  invoiceActionOptions,
  useActionInUrl,
} from "../action-admin/action-location";
import { actionErrorMessage } from "../action-admin/errors";
import { releaseSelection } from "../commitments/bulk-release";
import { formatMoney } from "../invoices/invoice-format";
import { invoiceRows, type InvoiceRow } from "../invoices/invoice-model";

interface FinanceTask {
  readonly icon: LucideIcon;
  readonly count: number;
  readonly label: string;
  readonly detail: string;
  readonly href: string;
  readonly tone: "danger" | "info" | "warn";
}

/** The roles whose overview is this page when they lead no campaign. */
export function hasFinanceOverview(identity: CurrentIdentityResponse): boolean {
  return (
    identity.globalRoles.includes("finance_reader") ||
    identity.globalRoles.includes("finance_manager") ||
    identity.actionMemberships.some((item) => item.role === "finance_reader")
  );
}

const openMinor = (rows: readonly InvoiceRow[]) =>
  rows.reduce((sum, row) => sum + row.record.openMinor, 0);

/**
 * "Übersicht" of a finance role: what is open in the invoices of one action.
 * The campaign dashboard is for charity admins; Core refuses it here.
 */
export function FinanceOverview({
  client,
  heading,
  identity,
}: {
  readonly client: LeonAidApiClient;
  readonly heading: string;
  readonly identity: CurrentIdentityResponse;
}) {
  const actions = useMemo(() => invoiceActionOptions(identity), [identity]);
  const [actionId, setActionId] = useState(() => {
    const requested = new URLSearchParams(window.location.search).get("action");
    return (
      actions.find((item) => item.actionId === requested)?.actionId ??
      actions[0]?.actionId ??
      ""
    );
  });
  useActionInUrl(actionId);
  // Same right as the order list: only then are there invoices to release.
  const releases = identity.globalRoles.includes("finance_manager");
  const invoices = useQuery({
    enabled: Boolean(actionId),
    queryFn: () => client.listInvoices(actionId),
    queryKey: ["invoices", actionId],
  });
  const orders = useQuery({
    enabled: releases && Boolean(actionId),
    queryFn: () => client.listCommitments(actionId),
    queryKey: ["commitments", actionId],
  });
  const delivery = useQuery({
    enabled: releases && Boolean(actionId),
    queryFn: () => client.getDeliveryConfiguration(actionId),
    queryKey: ["delivery-configuration", actionId],
  });
  const queries = releases ? [invoices, orders, delivery] : [invoices];
  const failed = queries.find((query) => query.isError);

  const action = encodeURIComponent(actionId);
  const invoicesHref = (view: string) =>
    `${ADMIN_BASE}invoices?action=${action}&view=${view}`;
  const rows = invoiceRows(invoices.data?.items ?? [], []);
  // Amounts of one list share the action's currency.
  const currency = rows[0]?.record.invoice.currency ?? "EUR";
  const withStatus = (...statuses: InvoiceRow["status"][]) =>
    rows.filter((row) => statuses.includes(row.status));
  const overdue = withStatus("overdue");
  const outstanding = withStatus("open", "partial", "overdue");
  const paid = withStatus("paid", "overpaid");
  const cancelled = withStatus("cancelled");
  const releasable = releaseSelection(
    orders.data?.items ?? [],
    Boolean(delivery.data?.enabled),
  ).eligible.length;

  const tasks: FinanceTask[] = [
    {
      icon: Receipt,
      count: releasable,
      label: "Rechnungen freigeben",
      detail: "Prüfbereite Bestellungen",
      href: `${ADMIN_BASE}orders?action=${action}`,
      tone: "info" as const,
    },
    {
      icon: ReceiptEuro,
      count: overdue.length,
      label: "Überfällige Rechnungen",
      detail: `${formatMoney(openMinor(overdue), currency)} offen`,
      href: invoicesHref("overdue"),
      tone: "danger" as const,
    },
    {
      icon: MailWarning,
      count: rows.filter((row) => row.dispatch === "failed").length,
      label: "Versand fehlgeschlagen",
      detail: "Rechnung nicht zugestellt",
      href: `${invoicesHref("all")}&f.sent=failed`,
      tone: "warn" as const,
    },
    {
      icon: HandCoins,
      count: rows.filter((row) => row.refund === "open").length,
      label: "Erstattungen offen",
      detail: "Stornierte Rechnungen mit Zahlungseingang",
      href: `${invoicesHref("all")}&f.refund=open`,
      tone: "warn" as const,
    },
  ].filter((task) => task.count > 0);

  const figures = [
    {
      label: "Offen",
      note: `${outstanding.length} ${outstanding.length === 1 ? "Rechnung" : "Rechnungen"}`,
      value: formatMoney(openMinor(outstanding), currency),
      view: "open",
    },
    {
      label: "Bezahlt",
      note: "vollständig eingegangen",
      value: String(paid.length),
      view: "paid",
    },
    {
      label: "Storniert",
      note: "mit Stornogrund",
      value: String(cancelled.length),
      view: "cancelled",
    },
  ];

  return (
    <div className="dashboard" data-testid="finance-overview">
      <header className="page-header">
        <div>
          <div className="page-heading">
            <h1>{heading}</h1>
          </div>
          <p className="page-sub">
            {actions.length > 1 ? (
              <label className="select-inline">
                <span className="sr-only">Charity-Aktion</span>
                <select
                  data-testid="finance-overview-action"
                  onChange={(event) => setActionId(event.target.value)}
                  value={actionId}
                >
                  {actions.map((item) => (
                    <option key={item.actionId} value={item.actionId}>
                      {item.actionName}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              actions[0]?.actionName
            )}
          </p>
        </div>
      </header>
      {failed ? (
        <ErrorState
          onRetry={() =>
            void Promise.all(queries.map((query) => query.refetch()))
          }
          title="Finanzstand nicht erreichbar"
        >
          {actionErrorMessage(failed.error).message}
        </ErrorState>
      ) : queries.some((query) => query.isPending) ? (
        <SkeletonRows rows={6} />
      ) : (
        <div className="dash-grid">
          <section aria-labelledby="finance-tasks" className="dash-queue">
            <h2 className="dash-h2" id="finance-tasks">
              Offene Punkte
            </h2>
            {tasks.length ? (
              <ol className="queue" data-testid="finance-queue">
                {tasks.map((task) => (
                  <li key={task.label}>
                    <a className="queue-item" href={task.href}>
                      <span
                        aria-hidden="true"
                        className={`queue-icon tone-${task.tone}`}
                      >
                        <Icon icon={task.icon} size={16} />
                      </span>
                      <span className="queue-text">
                        <span className="queue-label">{task.label}</span>
                        <span className="queue-detail">{task.detail}</span>
                      </span>
                      <span className="queue-count num">{task.count}</span>
                      <Icon
                        className="queue-arrow"
                        icon={ArrowRight}
                        size={16}
                      />
                    </a>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="muted">
                Nichts offen. Überfällige Rechnungen und fehlgeschlagener
                Versand erscheinen hier.
              </p>
            )}
          </section>
          <aside aria-label="Rechnungen der Aktion" className="dash-facts">
            {figures.map((figure) => (
              <section className="fact" key={figure.view}>
                <h2 className="dash-h2">
                  <a href={invoicesHref(figure.view)}>{figure.label}</a>
                </h2>
                <p className="fact-mid num">{figure.value}</p>
                <p className="fact-note">{figure.note}</p>
              </section>
            ))}
          </aside>
        </div>
      )}
    </div>
  );
}
