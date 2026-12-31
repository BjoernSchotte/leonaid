import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ClockAlert,
  Contact,
  Search,
  Users,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type {
  AcquirerActivityResponse,
  AcquisitionActivityWorkItemResponse,
  CurrentIdentityResponse,
  LeonAidApiClient,
} from "@leonaid/api-client";
import {
  Badge,
  Button,
  EmptyState,
  Icon,
  Modal,
  StatusMessage,
} from "@leonaid/ui";

import { CampaignEditorLink } from "../action-admin/campaign-editor-link";
import {
  adminActionOptions,
  requestedUnlistedAction,
  useActionInUrl,
} from "../action-admin/action-location";
import { formatDateTime, isoDay, relativeDay } from "../shared/dates";
import { AssignmentDetail, assignmentStatusLabels } from "./assignment-detail";
import {
  formatSponsorSort,
  parseSponsorSort,
  sortSponsors,
  toggleSponsorSort,
  type SponsorSort,
  type SponsorSortKey,
} from "./sponsor-sort";

type AssignmentFilter =
  | "all"
  | "open"
  | "contacted"
  | "committed"
  | "declined"
  | "handed_over";

const PIPELINE_FILTERS: readonly (readonly [AssignmentFilter, string])[] = [
  ["all", "Alle"],
  ["open", "Offen"],
  ["contacted", "Kontaktiert"],
  ["committed", "Zugesagt"],
  ["declined", "Abgesagt"],
  ["handed_over", "Übergeben"],
];

interface AcquisitionAdminPageProps {
  readonly client: LeonAidApiClient;
  readonly identity: CurrentIdentityResponse;
}

const statusLabels = assignmentStatusLabels;

const ASSIGNMENT_ID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * A column header that sorts the table: a button inside the th, with
 * aria-sort on the active column (WAI-ARIA sortable table pattern).
 */
function SortableHeader({
  column,
  label,
  onSort,
  sort,
}: {
  readonly column: SponsorSortKey;
  readonly label: string;
  readonly onSort: (column: SponsorSortKey) => void;
  readonly sort: SponsorSort;
}) {
  const active = sort.key === column;
  return (
    <th
      aria-sort={
        active
          ? sort.direction === "asc"
            ? "ascending"
            : "descending"
          : undefined
      }
      scope="col"
    >
      <button
        className="acq-admin-sort"
        data-testid={`acquisition-admin-sort-${column}`}
        onClick={() => onSort(column)}
        type="button"
      >
        {label}
        <Icon
          icon={
            active
              ? sort.direction === "asc"
                ? ArrowUp
                : ArrowDown
              : ArrowUpDown
          }
          size={14}
        />
      </button>
    </th>
  );
}

function LastContact({ at }: { readonly at?: string | null }) {
  // An older server does not send it.
  if (at === undefined) return <>–</>;
  return at ? (
    <time dateTime={at} title={formatDateTime(at)}>
      {relativeDay(isoDay(at))}
    </time>
  ) : (
    <>Noch keiner</>
  );
}

/** The others who look after the same sponsor, each with a row of their own. */
function SharedWith({
  item,
}: {
  readonly item: AcquisitionActivityWorkItemResponse;
}) {
  if (!item.acquirerUserId || item.status === "handed_over") return null;
  const others = item.assignedAcquirers.filter(
    (person) => person.userId !== item.acquirerUserId,
  );
  return others.length ? (
    <span className="acq-admin-shared">
      gemeinsam mit {others.map((person) => person.displayName).join(", ")}
    </span>
  ) : null;
}

/** Who has been in touch with sponsors, the longest silent first. */
function AcquirerOverview({
  acquirers,
}: {
  readonly acquirers: readonly AcquirerActivityResponse[];
}) {
  return (
    <details className="acq-admin-acquirers" data-testid="acquirer-overview">
      <summary>Akquisiteure und ihr letzter Kontakt</summary>
      <ul>
        {acquirers.map((acquirer) => (
          <li key={acquirer.userId}>
            <strong>{acquirer.displayName}</strong>
            <span>
              {acquirer.sponsorCount === 1
                ? "1 Sponsor"
                : `${acquirer.sponsorCount} Sponsoren`}
            </span>
            <span>
              Letzter Kontakt: <LastContact at={acquirer.lastContactAt} />
            </span>
          </li>
        ))}
      </ul>
    </details>
  );
}

/** The latest contacts of the action the board loads (Core's maximum). */
const CONTACT_LIMIT = 100;

/** The assignment a link asks to open (`?open=<id>`, e.g. a search hit). */
function requestedAssignment(): string | null {
  const value = new URLSearchParams(window.location.search).get("open");
  return value && ASSIGNMENT_ID.test(value) ? value : null;
}

/** Keeps `?open=` in step with the detail, without a history entry. */
function replaceOpenInUrl(assignmentId: string | null) {
  const url = new URL(window.location.href);
  if (assignmentId) url.searchParams.set("open", assignmentId);
  else url.searchParams.delete("open");
  window.history.replaceState(
    window.history.state,
    "",
    `${url.pathname}${url.search}${url.hash}`,
  );
}

function formatDue(item: AcquisitionActivityWorkItemResponse) {
  if (!item.dueAt) return "Nicht terminiert";
  const date = new Intl.DateTimeFormat("de-DE", {
    dateStyle: "medium",
    timeZone: "Europe/Berlin",
  }).format(new Date(item.dueAt));
  if (item.urgency === "overdue") return `Überfällig · ${date}`;
  if (item.urgency === "today") return `Heute · ${date}`;
  return date;
}

export function AcquisitionAdminPage({
  client,
  identity,
}: AcquisitionAdminPageProps) {
  // Mirrors may_manage_action: Core lists every action for a system admin.
  const memberActions = useMemo(
    () => adminActionOptions(identity, ["charity_admin"]),
    [identity],
  );
  // A system admin manages every action. A search hit links to
  // ?action=<id>; keep that action selectable for the whole visit.
  const [unlistedActionId] = useState(() =>
    requestedUnlistedAction(
      memberActions,
      identity.globalRoles.includes("system_admin"),
    ),
  );
  const unlistedAction = useQuery({
    enabled: Boolean(unlistedActionId),
    queryFn: () => client.getCharityAction(unlistedActionId!),
    queryKey: ["charity-action", unlistedActionId],
  });
  const memberships = useMemo(
    () =>
      unlistedActionId
        ? [
            {
              actionId: unlistedActionId,
              actionName: unlistedAction.data?.name ?? "Charity-Aktion",
            },
            ...memberActions,
          ]
        : memberActions,
    [memberActions, unlistedAction.data?.name, unlistedActionId],
  );
  const query = new URLSearchParams(window.location.search);
  const requestedAction = query.get("action");
  const requestedStatus = query.get("status");
  const [actionId, setActionId] = useState(
    memberships.find((item) => item.actionId === requestedAction)?.actionId ??
      memberships[0]?.actionId ??
      "",
  );
  useActionInUrl(actionId);
  // The assignment whose detail is open. A link may ask for one of any
  // status, so it wins over a `?status=` in the same link.
  const [openId, setOpenId] = useState(requestedAssignment);
  // The row stays marked after its detail closes, so the eye finds it again.
  const [markedId, setMarkedId] = useState(openId);
  const [filter, setFilter] = useState<AssignmentFilter>(
    !openId &&
      ["open", "contacted", "committed", "declined", "handed_over"].includes(
        requestedStatus ?? "",
      )
      ? (requestedStatus as AssignmentFilter)
      : "all",
  );
  const filterTabs = useRef<(HTMLButtonElement | null)[]>([]);
  const chooseFilter = (value: AssignmentFilter) => {
    setFilter(value);
    const url = new URL(window.location.href);
    if (value === "all") url.searchParams.delete("status");
    else url.searchParams.set("status", value);
    window.history.replaceState({}, "", `${url.pathname}${url.search}`);
  };
  const [sort, setSort] = useState<SponsorSort>(() =>
    parseSponsorSort(query.get("sort")),
  );
  const chooseSort = (key: SponsorSortKey) => {
    const next = toggleSponsorSort(sort, key);
    setSort(next);
    const url = new URL(window.location.href);
    const value = formatSponsorSort(next);
    if (value) url.searchParams.set("sort", value);
    else url.searchParams.delete("sort");
    window.history.replaceState(
      window.history.state,
      "",
      `${url.pathname}${url.search}${url.hash}`,
    );
  };
  const [search, setSearch] = useState("");
  const [onlyOwn, setOnlyOwn] = useState(query.get("mine") === "1");
  const toggleOwn = () => {
    setOnlyOwn(!onlyOwn);
    const url = new URL(window.location.href);
    if (onlyOwn) url.searchParams.delete("mine");
    else url.searchParams.set("mine", "1");
    window.history.replaceState(
      window.history.state,
      "",
      `${url.pathname}${url.search}${url.hash}`,
    );
  };
  const board = useQuery({
    enabled: Boolean(actionId),
    queryFn: () =>
      client.getAcquisitionActivityBoard(actionId, {
        limit: CONTACT_LIMIT,
        scope: "action",
      }),
    queryKey: ["acquisition-admin-board", actionId],
  });
  // A handed-over sponsor belongs to someone else.
  const isOwn = (item: AcquisitionActivityWorkItemResponse) =>
    item.acquirerUserId === identity.userId && item.status !== "handed_over";
  // Offered to a manager who also acquires, with sponsors of their own.
  const hasOwn = board.data?.workItems.some(isOwn) ?? false;
  const normalizedSearch = search.trim().toLocaleLowerCase("de-DE");
  const filtered =
    board.data?.workItems.filter((item) => {
      if (filter !== "all" && item.status !== filter) return false;
      if (onlyOwn && hasOwn && !isOwn(item)) return false;
      if (!normalizedSearch) return true;
      return [
        item.partyDisplayName,
        item.postalCode,
        item.city,
        item.acquirerDisplayName,
        ...item.assignedAcquirers.map((acquirer) => acquirer.displayName),
      ]
        .filter(Boolean)
        .some((value) =>
          value?.toLocaleLowerCase("de-DE").includes(normalizedSearch),
        );
    }) ?? [];
  const visible = sortSponsors(filtered, sort);
  const openItem = openId
    ? (board.data?.workItems.find((item) => item.assignmentId === openId) ??
      null)
    : null;
  const openMissing = Boolean(openId) && board.isSuccess && !openItem;
  const openAssignment = useCallback((assignmentId: string | null) => {
    setOpenId(assignmentId);
    if (assignmentId) setMarkedId(assignmentId);
    replaceOpenInUrl(assignmentId);
  }, []);
  // Bring the row of the open assignment into view once per assignment: a
  // link from the search lands on a long table.
  const openRow = useRef<HTMLTableRowElement | null>(null);
  const scrolledTo = useRef<string | null>(null);
  const openRowId = openItem?.assignmentId ?? null;
  useEffect(() => {
    if (!openRowId || scrolledTo.current === openRowId) return;
    scrolledTo.current = openRowId;
    openRow.current?.scrollIntoView({ block: "center" });
  }, [openRowId]);

  if (memberships.length === 0) {
    return (
      <EmptyState
        description="Sobald Sie eine Charity-Aktion verwalten, erscheint hier ihre aktionsweite Sponsor-Pipeline."
        headingLevel={2}
        icon={Contact}
        title="Keine verwaltete Akquise-Aktion"
      />
    );
  }

  return (
    <div className="acq-admin-page">
      <header className="acq-page__header acq-page__header--with-action">
        <div>
          <p className="acq-eyebrow">Aktionsweite Akquise</p>
          <h1>Sponsor-Pipeline</h1>
          <p>
            Zuständigkeiten und Status aller Akquisiteure in einer prüfbaren
            Arbeitsliste.
          </p>
        </div>
        <div className="acq-field acq-action-picker">
          <label htmlFor="acquisition-admin-action">Charity-Aktion</label>
          <select
            data-testid="acquisition-admin-action"
            id="acquisition-admin-action"
            onChange={(event) => {
              // The open assignment belongs to the action that is left.
              openAssignment(null);
              setMarkedId(null);
              setActionId(event.target.value);
            }}
            value={actionId}
          >
            {memberships.map((membership) => (
              <option key={membership.actionId} value={membership.actionId}>
                {membership.actionName}
              </option>
            ))}
          </select>
          <CampaignEditorLink actionId={actionId} identity={identity} />
        </div>
      </header>

      <div className="acq-admin-toolbar">
        <div
          aria-label="Pipeline nach Status filtern"
          className="acq-tabs"
          role="tablist"
        >
          {PIPELINE_FILTERS.map(([value, label], index) => (
            <button
              aria-selected={filter === value}
              data-testid={`admin-pipeline-filter-${value}`}
              key={value}
              onClick={() => chooseFilter(value)}
              onKeyDown={(event) => {
                // ui Tabs pattern: arrows, Home and End move and select.
                const last = PIPELINE_FILTERS.length - 1;
                const next =
                  event.key === "ArrowRight"
                    ? index === last
                      ? 0
                      : index + 1
                    : event.key === "ArrowLeft"
                      ? index === 0
                        ? last
                        : index - 1
                      : event.key === "Home"
                        ? 0
                        : event.key === "End"
                          ? last
                          : -1;
                if (next < 0) return;
                event.preventDefault();
                chooseFilter(PIPELINE_FILTERS[next]![0]);
                filterTabs.current[next]?.focus();
              }}
              ref={(element) => {
                filterTabs.current[index] = element;
              }}
              role="tab"
              tabIndex={filter === value ? 0 : -1}
              type="button"
            >
              {label}
            </button>
          ))}
        </div>
        {hasOwn ? (
          <button
            aria-pressed={onlyOwn}
            className="acq-admin-own-filter"
            data-testid="acquisition-admin-own"
            onClick={toggleOwn}
            type="button"
          >
            Nur meine
          </button>
        ) : null}
        <label className="acq-search">
          <Icon icon={Search} size={18} />
          <span className="sr-only">Pipeline durchsuchen</span>
          <input
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Sponsor, Ort oder Akquisiteur"
            type="search"
            value={search}
          />
        </label>
      </div>

      {board.isPending ? (
        <div aria-live="polite" className="acq-skeleton" role="status">
          <span />
          <span />
          <span />
          <p className="sr-only">Sponsor-Pipeline wird geladen</p>
        </div>
      ) : board.isError ? (
        <StatusMessage tone="error">
          <strong>Sponsor-Pipeline nicht erreichbar</strong>
          <p>Die aktionsweiten Zuständigkeiten konnten nicht geladen werden.</p>
          <Button onClick={() => void board.refetch()} variant="secondary">
            Erneut laden
          </Button>
        </StatusMessage>
      ) : (
        <>
          {openMissing ? (
            <StatusMessage tone="warning">
              <strong>Zuordnung nicht gefunden</strong>
              <p data-testid="acquisition-open-missing">
                Der Link verweist auf eine Zuordnung, die es in dieser
                Charity-Aktion nicht oder nicht mehr gibt.
              </p>
            </StatusMessage>
          ) : null}
          {board.data.acquirers?.length ? (
            <AcquirerOverview acquirers={board.data.acquirers} />
          ) : null}
          <p aria-live="polite" className="acq-admin-result-count">
            {visible.length}{" "}
            {visible.length === 1 ? "Zuordnung" : "Zuordnungen"}
          </p>

          {visible.length ? (
            <div
              className="acq-admin-table-wrap"
              data-testid="acquisition-admin-list"
            >
              <table>
                <caption className="sr-only">
                  Sponsor-Zuordnungen der ausgewählten Charity-Aktion
                </caption>
                <thead>
                  <tr>
                    <SortableHeader
                      column="name"
                      label="Sponsor"
                      onSort={chooseSort}
                      sort={sort}
                    />
                    <SortableHeader
                      column="acquirer"
                      label="Akquisiteur"
                      onSort={chooseSort}
                      sort={sort}
                    />
                    <SortableHeader
                      column="status"
                      label="Status"
                      onSort={chooseSort}
                      sort={sort}
                    />
                    <SortableHeader
                      column="contact"
                      label="Letzter Kontakt"
                      onSort={chooseSort}
                      sort={sort}
                    />
                    <SortableHeader
                      column="due"
                      label="Nächster Schritt"
                      onSort={chooseSort}
                      sort={sort}
                    />
                  </tr>
                </thead>
                <tbody>
                  {visible.map((item) => (
                    <tr
                      aria-current={
                        item.assignmentId === markedId ? "true" : undefined
                      }
                      data-assignment-id={item.assignmentId}
                      data-status={item.status}
                      key={item.assignmentId}
                      ref={item.assignmentId === openId ? openRow : undefined}
                    >
                      <th scope="row">
                        <button
                          aria-haspopup="dialog"
                          className="acq-admin-open"
                          data-testid="acquisition-admin-open"
                          onClick={() => openAssignment(item.assignmentId)}
                          type="button"
                        >
                          {item.partyDisplayName}
                        </button>
                        <span>
                          {[item.postalCode, item.city]
                            .filter(Boolean)
                            .join(" ") || "Ort nicht gepflegt"}
                        </span>
                      </th>
                      <td>
                        <span className="acq-admin-assignees">
                          <Icon icon={Users} size={16} />
                          {item.acquirerDisplayName ??
                            item.assignedAcquirers
                              .map((person) => person.displayName)
                              .join(", ")}
                          {isOwn(item) ? (
                            <Badge tone="accent">Ich</Badge>
                          ) : null}
                        </span>
                        <SharedWith item={item} />
                      </td>
                      <td>
                        <span className="acq-admin-status">
                          {statusLabels[item.status]}
                        </span>
                      </td>
                      <td data-testid="acquisition-admin-last-contact">
                        <LastContact at={item.lastContactAt} />
                      </td>
                      <td>
                        <strong>
                          {item.nextAction ?? "Noch nicht geplant"}
                        </strong>
                        <span
                          className="acq-admin-due"
                          data-urgency={item.urgency}
                        >
                          <Icon icon={ClockAlert} size={16} />
                          {formatDue(item)}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState
              description="Ändern Sie Status oder Suchbegriff. Die zugrunde liegenden Zuordnungen bleiben unverändert."
              title="Keine Zuordnung in dieser Ansicht"
            />
          )}
        </>
      )}
      <Modal
        footer={
          <Button onClick={() => openAssignment(null)} variant="secondary">
            Schließen
          </Button>
        }
        onClose={() => openAssignment(null)}
        open={Boolean(openItem)}
        size="lg"
        title={openItem?.partyDisplayName ?? ""}
      >
        {openItem ? (
          <AssignmentDetail
            actionId={actionId}
            client={client}
            contacts={(board.data?.activities ?? []).filter(
              (contact) => contact.assignmentId === openItem.assignmentId,
            )}
            contactsTruncated={
              (board.data?.activities.length ?? 0) >= CONTACT_LIMIT
            }
            identity={identity}
            item={openItem}
            key={openItem.assignmentId}
          />
        ) : null}
      </Modal>
    </div>
  );
}
