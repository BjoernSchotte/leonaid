import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from "@tanstack/react-query";
import {
  Clock,
  KeyRound,
  Lock,
  Mail,
  MailWarning,
  Plus,
  ShieldAlert,
  Trash2,
  UserCheck,
} from "lucide-react";
import { useEffect, useId, useState } from "react";

import {
  ApiError,
  type CurrentIdentityResponse,
  type LeonAidApiClient,
  type MemberDirectoryActionResponse,
  type MemberHistoryEntryResponse,
  type MemberHistoryResponse,
} from "@leonaid/api-client";
import {
  Badge,
  Button,
  ConfirmDialog,
  DetailProps,
  DetailSection,
  Field,
  Icon,
  Input,
  Modal,
  Select,
  StatusLabel,
  StatusMessage,
  useOptionalToast,
} from "@leonaid/ui";

import {
  needsFreshLogin,
  saveFreshLoginDraft,
  takeFreshLoginDraft,
} from "./fresh-login-draft";
import { formatDateTime, relativeDay } from "../shared/dates";
import { actionErrorMessage, type ActionErrorMessage } from "./errors";
import {
  isRevisionConflict,
  isScopeChange,
  useActionErrorMessage,
} from "./use-action-error";
import {
  EMAIL,
  GLOBAL_ROLES,
  INVALID_EMAIL,
  actionRoleLabels,
  globalRoleDescriptions,
  globalRoleLabels,
  memberStatusLabels,
  memberStatusShapes,
  membersPath,
  type ActionRole,
  type GlobalRole,
  type MemberRow,
} from "./member-model";

type AccessStatus = "active" | "suspended" | "archived";

type StatusReason = NonNullable<MemberHistoryEntryResponse["reason"]>;

const statusReasonLabels: Readonly<Record<StatusReason, string>> = {
  own_request: "Eigener Wunsch",
  left_club: "Nicht mehr im Club",
  device_lost: "Gerät verloren",
  misuse_suspected: "Verdacht auf Missbrauch",
  other: "Anderer Grund",
};

const originLabels: Readonly<
  Record<NonNullable<MemberHistoryEntryResponse["via"]>, string>
> = {
  action_admins: "in den Aktionseinstellungen",
  action_created: "beim Anlegen der Aktion",
  invitation: "per Einladung",
};

/** What happened, in the words of the member administration. */
function historyText(entry: MemberHistoryEntryResponse): string {
  const role = `${entry.roleLabel ?? "Rolle"}${
    entry.actionName ? ` in ${entry.actionName}` : ""
  }`;
  switch (entry.eventType) {
    case "identity.account.created":
      return "Zugang angelegt";
    case "identity.account.status_changed":
      if (entry.newStatus === "suspended") return "Zugang gesperrt";
      if (entry.newStatus === "archived") return "Zugang archiviert";
      return entry.previousStatus === "invited"
        ? "Einladung angenommen, Zugang aktiv"
        : "Zugang reaktiviert";
    case "identity.global_role.granted":
    case "identity.action_membership.granted":
      return `Rolle erhalten: ${role}`;
    case "identity.global_role.revoked":
    case "identity.action_membership.revoked":
      return `Rolle entzogen: ${role}`;
    case "identity.email_change.requested":
      return "Neue Anmeldeadresse angefragt";
    case "identity.email_change.confirmed":
      return "Neue Anmeldeadresse bestätigt";
  }
}

function MemberHistory({
  history,
}: {
  readonly history: UseQueryResult<MemberHistoryResponse>;
}) {
  if (history.isPending)
    return <p className="small subtle">Verlauf wird geladen …</p>;
  if (history.isError)
    return (
      <StatusMessage tone="error">
        <strong>Verlauf konnte nicht geladen werden</strong>
        <Button
          onClick={() => void history.refetch()}
          size="sm"
          variant="secondary"
        >
          Erneut laden
        </Button>
      </StatusMessage>
    );
  if (!history.data.items.length)
    return <p className="small subtle">Noch keine Änderungen.</p>;
  return (
    <ol className="timeline" data-testid="member-history">
      {history.data.items.map((entry) => (
        <li key={entry.id}>
          <span>
            <strong>{historyText(entry)}</strong>
            {entry.via ? ` · ${originLabels[entry.via]}` : ""}
            {entry.reason ? ` · ${statusReasonLabels[entry.reason]}` : ""}
            <time dateTime={entry.occurredAt}>
              {formatDateTime(entry.occurredAt)}
              {` · ${entry.actorDisplayName ?? "Auf dem Server"}`}
            </time>
          </span>
        </li>
      ))}
    </ol>
  );
}

type RoleCommand =
  | {
      readonly scope: "global";
      readonly role: GlobalRole;
      readonly enabled: boolean;
    }
  | {
      readonly scope: "action";
      readonly actionId: string;
      readonly actionName: string;
      readonly role: ActionRole;
      readonly enabled: boolean;
    };

function roleLabel(command: RoleCommand): string {
  return command.scope === "global"
    ? globalRoleLabels[command.role]
    : actionRoleLabels[command.role];
}

function sessionText(count: number): string {
  if (count === 0) return "Keine aktiven Sitzungen.";
  return count === 1 ? "1 aktive Sitzung" : `${count} aktive Sitzungen`;
}

/**
 * Error block; "Aktuellen Stand laden" only for a stale revision. Other
 * 409s (last charity admin, unchanged role) are refusals, not conflicts.
 */
function CommandError({
  error,
  onReload,
  title,
}: {
  readonly error: ActionErrorMessage;
  readonly onReload: () => void;
  readonly title: string;
}) {
  const conflict = isRevisionConflict(error);
  const scope = isScopeChange(error);
  const code = error.code ?? "";
  // The server's admin invariants (409): its message explains the refusal.
  const heading = conflict
    ? "Stand wurde zwischenzeitlich geändert"
    : scope
      ? "Ihre Berechtigung wurde zwischenzeitlich geändert"
      : code.startsWith("last_system_admin_")
        ? "Der letzte aktive System-Admin bleibt"
        : code.startsWith("last_charity_admin_")
          ? "Der letzte aktive Charity-Admin bleibt"
          : title;
  return (
    <StatusMessage tone="error">
      <strong>{heading}</strong>
      <p>{error.message}</p>
      {conflict || scope ? (
        <Button onClick={onReload} size="sm" variant="secondary">
          Aktuellen Stand laden
        </Button>
      ) : null}
    </StatusMessage>
  );
}

/**
 * Pane body of one member (prototype MemberDetail). Every change goes to the
 * server with the revision it was based on. Role and access changes need a
 * freshly confirmed sign-in: the server answers `fresh_login_required`, and
 * actionErrorMessage sends the person to /fresh-login, which returns to this
 * URL (`?open=<id>` reopens the pane). Nothing is applied without the server.
 */
export function MemberDetail({
  actions,
  allRows,
  client,
  identity,
  partial,
  row,
}: {
  /** Actions this account may manage, with the roles it may assign there. */
  readonly actions: readonly MemberDirectoryActionResponse[];
  readonly allRows: readonly MemberRow[];
  readonly client: LeonAidApiClient;
  readonly identity: CurrentIdentityResponse;
  readonly partial: boolean;
  readonly row: MemberRow;
}) {
  const queryClient = useQueryClient();
  const toast = useOptionalToast();
  const emailFormId = useId();
  const [pendingRole, setPendingRole] = useState<{
    readonly command: RoleCommand;
    readonly key: string;
  }>();
  const [roleError, setRoleError] = useState<ActionErrorMessage>();
  const [pendingStatus, setPendingStatus] = useState<{
    readonly status: AccessStatus;
    readonly key: string;
  }>();
  const [statusReason, setStatusReason] = useState<StatusReason | "">("");
  const [statusError, setStatusError] = useState<ActionErrorMessage>();
  const [emailOpen, setEmailOpen] = useState(false);
  const [newEmail, setNewEmail] = useState("");
  const [requestedEmail, setRequestedEmail] = useState("");
  const [emailInvalid, setEmailInvalid] = useState(false);
  const [addActionId, setAddActionId] = useState(
    () => actions[0]?.actionId ?? "",
  );
  const [addActionRole, setAddActionRole] = useState<ActionRole | "">("");
  const [addGlobalRole, setAddGlobalRole] = useState<GlobalRole | "">("");

  // The pane shows the row at once and refreshes it: commands need the
  // current revision.
  const detail = useQuery({
    placeholderData: row,
    queryFn: () => client.getMember(row.userId),
    queryKey: ["member-detail", row.userId],
    retry: (failureCount, error) =>
      !(error instanceof ApiError) && failureCount < 2,
    staleTime: 15_000,
  });

  // Account changes of a person are for system admins only.
  const mayReadHistory =
    identity.globalRoles.includes("system_admin") && !partial;
  const history = useQuery({
    enabled: mayReadHistory,
    queryFn: () => client.getMemberHistory(row.userId),
    queryKey: ["member-history", row.userId],
    retry: (failureCount, error) =>
      !(error instanceof ApiError) && failureCount < 2,
    staleTime: 15_000,
  });

  const refresh = async (userId: string) => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["members"] }),
      queryClient.invalidateQueries({ queryKey: ["member-detail", userId] }),
      queryClient.invalidateQueries({ queryKey: ["member-history", userId] }),
    ]);
  };

  const roleChange = useMutation({
    mutationFn: ({
      command,
      key,
      member,
    }: {
      readonly command: RoleCommand;
      readonly key: string;
      readonly member: MemberRow;
    }) => {
      const body = {
        enabled: command.enabled,
        expectedRevision: member.revision,
      };
      const options = { headers: { "Idempotency-Key": key } };
      return command.scope === "global"
        ? client.changeMemberGlobalRole(
            member.userId,
            command.role,
            body,
            options,
          )
        : client.changeMemberActionRole(
            member.userId,
            command.actionId,
            command.role,
            body,
            options,
          );
    },
    onSuccess: async (result) => {
      setPendingRole(undefined);
      setAddActionRole("");
      setAddGlobalRole("");
      toast?.show({
        title: `${result.roleLabel} wurde ${
          result.enabled ? "zugewiesen" : "entzogen"
        }${result.actionName ? ` · ${result.actionName}` : ""}.`,
        description: "Die Änderung wirkt ab der nächsten Anfrage.",
        tone: "success",
      });
      await Promise.all([
        refresh(result.userId),
        queryClient.invalidateQueries({ queryKey: ["identity"] }),
      ]);
    },
    onError: (error) => {
      setPendingRole(undefined);
      // Redirects to /fresh-login when the server asks for it.
      setRoleError(actionErrorMessage(error));
    },
  });

  const statusChange = useMutation({
    mutationFn: ({
      key,
      member,
      status,
    }: {
      readonly key: string;
      readonly member: MemberRow;
      readonly status: AccessStatus;
    }) =>
      client.changeMemberStatus(
        member.userId,
        {
          expectedRevision: member.revision,
          status,
          ...(status !== "active" && statusReason
            ? { reason: statusReason }
            : {}),
        },
        { headers: { "Idempotency-Key": key } },
      ),
    onSuccess: async (result) => {
      setPendingStatus(undefined);
      toast?.show({
        title:
          result.status === "suspended"
            ? `${result.displayName} ist gesperrt.`
            : result.status === "active"
              ? `${result.displayName} ist wieder aktiv.`
              : `${result.displayName} ist archiviert.`,
        description:
          result.status === "suspended"
            ? `${result.revokedSessionCount} ${
                result.revokedSessionCount === 1
                  ? "Sitzung wurde"
                  : "Sitzungen wurden"
              } sofort beendet.`
            : result.status === "active"
              ? "Für den nächsten Zugriff ist eine neue Anmeldung erforderlich."
              : "Historische Zuordnungen und Dokumente bleiben erhalten.",
        tone: "success",
      });
      await refresh(result.userId);
    },
    onError: (error) => {
      setPendingStatus(undefined);
      setStatusError(actionErrorMessage(error));
    },
  });

  const emailChange = useMutation({
    mutationFn: ({
      email,
      userId,
    }: {
      readonly email: string;
      readonly userId: string;
    }) => client.createMemberEmailChange(userId, { newEmail: email }),
    onError: (error, { email, userId }) => {
      // The fresh sign-in reloads the page: keep the typed address.
      if (needsFreshLogin(error)) {
        saveFreshLoginDraft(`member-email:${userId}`, identity.userId, email);
      }
    },
    onSuccess: (_result, { email }) => {
      setEmailOpen(false);
      setRequestedEmail(email);
      void queryClient.invalidateQueries({
        queryKey: ["member-history", row.userId],
      });
      toast?.show({
        title: "Bestätigung an die neue Adresse gesendet.",
        tone: "success",
      });
    },
  });

  // Back from the fresh sign-in: reopen the form with the typed address.
  useEffect(() => {
    const draft = takeFreshLoginDraft(
      `member-email:${row.userId}`,
      identity.userId,
    );
    if (draft === null) return;
    setNewEmail(draft);
    setEmailOpen(true);
  }, [row.userId, identity.userId]);

  const detailError = useActionErrorMessage(detail.error);
  const emailError = useActionErrorMessage(emailChange.error);

  if (detail.isError && !detail.data) {
    return (
      <div className="member-detail" data-testid="member-detail">
        <StatusMessage tone="error">
          <strong>Details nicht erreichbar</strong>
          <p>{detailError?.message}</p>
          <Button
            onClick={() => void detail.refetch()}
            size="sm"
            variant="secondary"
          >
            Erneut versuchen
          </Button>
        </StatusMessage>
      </div>
    );
  }

  const member = detail.data ?? row;
  const reload = () => {
    setRoleError(undefined);
    setStatusError(undefined);
    void refresh(member.userId);
  };
  const systemAdmin = identity.globalRoles.includes("system_admin");
  const self = member.userId === identity.userId;
  const archived = member.status === "archived";
  const manageable = new Map(
    actions.map((action) => [action.actionId, action]),
  );
  const busy = roleChange.isPending || statusChange.isPending;

  const activeHolders = (matches: (other: MemberRow) => boolean) =>
    allRows.filter(
      (other) =>
        other.userId !== member.userId &&
        other.status === "active" &&
        matches(other),
    ).length;
  const lastSystemAdmin =
    !partial &&
    member.status === "active" &&
    member.globalRoles.includes("system_admin") &&
    activeHolders((other) => other.globalRoles.includes("system_admin")) === 0;
  // Mirrors the server's admin invariant: open actions (`leadRequired`:
  // draft, scheduled, active) keep at least one active charity admin, and
  // only active accounts count, as on the server. A partial directory does
  // not show every lead, so the hint is left to the full scope; the server
  // decides either way (409 last_charity_admin_*).
  const isLastLead = (actionId: string) =>
    !partial &&
    Boolean(manageable.get(actionId)?.leadRequired) &&
    member.status === "active" &&
    activeHolders((other) =>
      other.actionMemberships.some(
        (item) => item.actionId === actionId && item.role === "charity_admin",
      ),
    ) === 0;

  // Suspending or archiving this account would leave these open actions
  // without an active lead (409 last_charity_admin_suspension/archival_*).
  const soleLeadActions = member.actionMemberships.filter(
    (item) => item.role === "charity_admin" && isLastLead(item.actionId),
  );
  const accessLocked = lastSystemAdmin || soleLeadActions.length > 0;

  function askRole(command: RoleCommand) {
    setRoleError(undefined);
    roleChange.reset();
    setPendingRole({
      command,
      key: `pilot012:member-role:${crypto.randomUUID()}`,
    });
  }

  function askStatus(status: AccessStatus) {
    setStatusError(undefined);
    setStatusReason("");
    statusChange.reset();
    setPendingStatus({
      status,
      key: `pilot011:member-status:${crypto.randomUUID()}`,
    });
  }

  function revokeActionRole(
    actionId: string,
    actionName: string,
    role: ActionRole,
  ) {
    if (role === "charity_admin" && isLastLead(actionId)) {
      toast?.show({
        title: `${member.displayName} ist der letzte Charity-Admin von ${actionName}.`,
        description:
          "Offene Aktionen behalten mindestens einen Charity-Admin. Bitte zuerst eine Vertretung ernennen.",
        tone: "error",
      });
      return;
    }
    askRole({ scope: "action", actionId, actionName, role, enabled: false });
  }

  const addAction = manageable.get(addActionId) ?? actions[0];
  const addActionRoles = (addAction?.availableRoles ?? []).filter(
    (role) =>
      !member.actionMemberships.some(
        (item) => item.actionId === addAction?.actionId && item.role === role,
      ),
  );
  const chosenActionRole =
    addActionRole && addActionRoles.includes(addActionRole)
      ? addActionRole
      : undefined;
  const addGlobalRoles = GLOBAL_ROLES.filter(
    (role) => !member.globalRoles.includes(role),
  );
  // No default: a preselected role reads like one the person has.
  const chosenGlobalRole =
    addGlobalRole && addGlobalRoles.includes(addGlobalRole)
      ? addGlobalRole
      : undefined;
  const lastStatusChange =
    member.status === "suspended" || member.status === "archived"
      ? history.data?.items.find(
          (entry) =>
            entry.eventType === "identity.account.status_changed" &&
            entry.newStatus === member.status,
        )
      : undefined;

  const pendingCommand = pendingRole?.command;
  const pendingLabel = pendingCommand ? roleLabel(pendingCommand) : "";
  const roleDialogDescription = pendingCommand
    ? `${member.displayName} erhält ${
        pendingCommand.enabled ? "die Rolle" : "nicht mehr die Rolle"
      } „${pendingLabel}“${
        pendingCommand.scope === "action"
          ? ` in ${pendingCommand.actionName}`
          : " im gesamten Club"
      }. Die Änderung wirkt ab der nächsten Anfrage. Historische Fachzuordnungen bleiben erhalten.`
    : "";

  const statusDialog =
    pendingStatus?.status === "suspended"
      ? {
          title: "Zugang wirklich sperren?",
          confirm: "Zugang sperren",
          description: `${member.displayName} verliert sofort den Zugriff. ${
            member.activeSessionCount === 1
              ? "Die aktive Sitzung wird"
              : `${member.activeSessionCount} aktive Sitzungen werden`
          } unwiderruflich beendet.`,
        }
      : pendingStatus?.status === "active"
        ? {
            title: "Zugang reaktivieren?",
            confirm: "Zugang reaktivieren",
            description: `${member.displayName} erhält wieder Zugriff. Alte Sitzungen bleiben beendet; die Person muss sich neu anmelden.`,
          }
        : {
            title: "Zugang dauerhaft archivieren?",
            confirm: "Zugang archivieren",
            description: `${member.displayName} wird dauerhaft archiviert. Aktionszuordnungen, Audit-Verlauf, Rechnungen und Dokumente bleiben historisch erhalten.`,
          };

  const canManageAccess = systemAdmin && !partial;
  const globalRolesEditable = canManageAccess && !archived;

  return (
    <div
      className="member-detail"
      data-member-id={member.userId}
      data-testid="member-detail"
    >
      {member.status === "invited" ? (
        <div className="callout">
          <Icon icon={MailWarning} size={16} />
          <div className="stack">
            <span>
              Eingeladen. Der Zugang wird mit der Annahme der Einladung aktiv.
            </span>
            <a className="member-link" href={membersPath("invitations")}>
              Einladungen ansehen
            </a>
          </div>
        </div>
      ) : null}

      {requestedEmail ? (
        <div className="callout" data-testid="member-email-change-success">
          <Icon icon={Clock} size={16} />
          <span>
            Neue Anmeldeadresse <strong>{requestedEmail}</strong> wartet auf
            Bestätigung. Bis dahin gilt die bisherige Adresse weiter.
          </span>
        </div>
      ) : null}

      <DetailSection title="Person">
        <DetailProps
          items={[
            { label: "Name", value: member.displayName },
            {
              label: "Anmeldeadresse",
              value: member.email,
            },
            {
              label: "Status",
              value: (
                <span data-testid="member-detail-status">
                  <StatusLabel
                    shape={memberStatusShapes[member.status]}
                    status={memberStatusLabels[member.status]}
                  />
                  {lastStatusChange ? (
                    <span className="small subtle member-status-since">
                      {`seit ${formatDateTime(lastStatusChange.occurredAt)} · ${
                        lastStatusChange.reason
                          ? statusReasonLabels[lastStatusChange.reason]
                          : "ohne Angabe eines Grundes"
                      }`}
                    </span>
                  ) : null}
                </span>
              ),
            },
            {
              label: "Zuletzt aktiv",
              value: member.lastLoginAt ? (
                <time
                  dateTime={member.lastLoginAt}
                  title={formatDateTime(member.lastLoginAt)}
                >
                  {relativeDay(member.lastLoginAt)}
                </time>
              ) : (
                "Noch nie angemeldet"
              ),
            },
            // System admins see and change them in "Systemrollen" below.
            ...(partial || globalRolesEditable
              ? []
              : [
                  {
                    label: "Systemrollen",
                    value: member.globalRoles.length ? (
                      <span className="cluster">
                        {member.globalRoles.map((role) => (
                          <Badge key={role} tone="accent">
                            {globalRoleLabels[role]}
                          </Badge>
                        ))}
                      </span>
                    ) : (
                      <span className="subtle">Keine</span>
                    ),
                  },
                ]),
          ]}
        />
      </DetailSection>

      <section
        aria-labelledby={`member-roles-${member.userId}`}
        className="pane-section"
        data-testid="member-role-admin"
      >
        <h3 id={`member-roles-${member.userId}`}>Rollen in Aktionen</h3>
        {!archived ? (
          <p className="small subtle member-hint">
            Änderungen brauchen eine frisch bestätigte Anmeldung und wirken ab
            der nächsten Anfrage.
          </p>
        ) : null}
        {roleError ? (
          <CommandError
            error={roleError}
            onReload={reload}
            title="Rolle konnte nicht geändert werden"
          />
        ) : null}
        {member.actionMemberships.length === 0 ? (
          <p className="small subtle">
            Derzeit keiner Charity-Aktion zugeordnet.
          </p>
        ) : (
          <ul className="role-list">
            {member.actionMemberships.map((item) => {
              const mayRevoke =
                !archived &&
                Boolean(
                  manageable
                    .get(item.actionId)
                    ?.availableRoles.includes(item.role),
                );
              return (
                <li
                  data-testid="member-membership"
                  key={`${item.actionId}:${item.role}`}
                >
                  <span className="role-name">
                    <strong>{item.roleLabel}</strong>
                    <span className="subtle">{item.actionName}</span>
                  </span>
                  {item.role === "charity_admin" &&
                  isLastLead(item.actionId) ? (
                    <Badge tone="warn">Letzter Charity-Admin</Badge>
                  ) : null}
                  {mayRevoke ? (
                    <Button
                      aria-label={`${item.roleLabel} in ${item.actionName} entziehen`}
                      data-testid={`member-revoke-action-${item.actionId}-${item.role}`}
                      disabled={busy}
                      onClick={() =>
                        revokeActionRole(
                          item.actionId,
                          item.actionName,
                          item.role,
                        )
                      }
                      size="sm"
                      variant="ghost"
                    >
                      Entziehen
                    </Button>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
        {!archived && actions.length > 0 ? (
          <form
            className="role-add"
            onSubmit={(event) => {
              event.preventDefault();
              if (!addAction || !chosenActionRole) return;
              askRole({
                scope: "action",
                actionId: addAction.actionId,
                actionName: addAction.actionName,
                role: chosenActionRole,
                enabled: true,
              });
            }}
          >
            <label
              className="sr-only"
              htmlFor={`role-add-action-${member.userId}`}
            >
              Aktion
            </label>
            <Select
              className="role-add-action"
              data-testid="member-role-add-action"
              id={`role-add-action-${member.userId}`}
              onChange={(event) => {
                setAddActionId(event.target.value);
                setAddActionRole("");
              }}
              value={addAction?.actionId ?? ""}
            >
              {actions.map((action) => (
                <option key={action.actionId} value={action.actionId}>
                  {action.actionName}
                </option>
              ))}
            </Select>
            <label
              className="sr-only"
              htmlFor={`role-add-role-${member.userId}`}
            >
              Rolle
            </label>
            <Select
              data-testid="member-role-add-role"
              disabled={addActionRoles.length === 0}
              id={`role-add-role-${member.userId}`}
              onChange={(event) =>
                setAddActionRole(event.target.value as ActionRole)
              }
              value={chosenActionRole ?? ""}
            >
              {addActionRoles.length === 0 ? (
                <option value="">Alle Rollen vergeben</option>
              ) : (
                <option value="">Rolle wählen</option>
              )}
              {addActionRoles.map((role) => (
                <option key={role} value={role}>
                  {actionRoleLabels[role]}
                </option>
              ))}
            </Select>
            <Button
              data-testid="member-role-add-submit"
              disabled={!chosenActionRole || busy}
              icon={Plus}
              size="sm"
              type="submit"
              variant="secondary"
            >
              Rolle vergeben
            </Button>
          </form>
        ) : null}
      </section>

      {globalRolesEditable ? (
        <DetailSection title="Systemrollen">
          {member.globalRoles.length === 0 ? (
            <p className="small subtle">Keine Systemrollen.</p>
          ) : (
            <ul className="role-list">
              {member.globalRoles.map((role) => (
                <li data-testid="member-global-role" key={role}>
                  <span className="role-name">
                    <strong>{globalRoleLabels[role]}</strong>
                    <span className="subtle">
                      {globalRoleDescriptions[role]}
                    </span>
                  </span>
                  <Button
                    aria-label={`${globalRoleLabels[role]} entziehen`}
                    data-testid={`member-revoke-global-${role}`}
                    disabled={
                      busy || (role === "system_admin" && lastSystemAdmin)
                    }
                    onClick={() =>
                      askRole({ scope: "global", role, enabled: false })
                    }
                    size="sm"
                    variant="ghost"
                  >
                    Entziehen
                  </Button>
                </li>
              ))}
            </ul>
          )}
          {lastSystemAdmin ? (
            <p className="member-guard small">
              <Icon icon={ShieldAlert} size={14} />
              Einziger aktiver System-Admin. Diese Rolle lässt sich erst
              entziehen, wenn eine zweite Person sie hat.
            </p>
          ) : null}
          {addGlobalRoles.length > 0 ? (
            <form
              className="role-add"
              onSubmit={(event) => {
                event.preventDefault();
                if (!chosenGlobalRole) return;
                askRole({
                  scope: "global",
                  role: chosenGlobalRole,
                  enabled: true,
                });
              }}
            >
              <label
                className="sr-only"
                htmlFor={`global-role-add-${member.userId}`}
              >
                Systemrolle
              </label>
              <Select
                data-testid="member-global-role-add"
                id={`global-role-add-${member.userId}`}
                onChange={(event) =>
                  setAddGlobalRole(event.target.value as GlobalRole)
                }
                value={chosenGlobalRole ?? ""}
              >
                <option value="">Systemrolle wählen</option>
                {addGlobalRoles.map((role) => (
                  <option key={role} value={role}>
                    {globalRoleLabels[role]}
                  </option>
                ))}
              </Select>
              <Button
                data-testid="member-global-role-add-submit"
                disabled={!chosenGlobalRole || busy}
                icon={Plus}
                size="sm"
                type="submit"
                variant="secondary"
              >
                Rolle vergeben
              </Button>
            </form>
          ) : null}
        </DetailSection>
      ) : null}

      <DetailSection title="Sitzungen">
        <p className="small subtle" data-testid="member-sessions">
          {sessionText(member.activeSessionCount)}
        </p>
        {canManageAccess && member.status === "active" ? (
          <Button
            data-testid="member-email-change-open"
            icon={KeyRound}
            onClick={() => {
              emailChange.reset();
              setNewEmail(member.email);
              setEmailOpen(true);
            }}
            size="sm"
            variant="secondary"
          >
            Anmeldeadresse ändern
          </Button>
        ) : null}
      </DetailSection>

      {canManageAccess ? (
        <DetailSection title="Zugang">
          {statusError ? (
            <CommandError
              error={statusError}
              onReload={reload}
              title="Status konnte nicht geändert werden"
            />
          ) : null}
          {self ? (
            <p className="small subtle" data-testid="member-status-self">
              Ihren eigenen Zugang können Sie nicht sperren oder archivieren.
            </p>
          ) : member.status === "invited" ? (
            <p className="small subtle">
              Dieser Zugang wird durch die Annahme seiner Einladung aktiviert.
            </p>
          ) : archived ? (
            <p className="small subtle">
              Archivierte Zugänge bleiben als historischer Datensatz erhalten
              und können nicht reaktiviert werden.
            </p>
          ) : (
            <>
              <p className="small subtle member-hint">
                Kritische Änderungen brauchen eine frisch bestätigte Anmeldung
                und werden vollständig protokolliert.
              </p>
              {accessLocked ? (
                <p
                  className="member-guard small"
                  data-testid="member-access-guard"
                >
                  <Icon icon={ShieldAlert} size={14} />
                  {lastSystemAdmin
                    ? "Einziger aktiver System-Admin. Sperren und Archivieren sind erst möglich, wenn eine zweite aktive Person die Rolle hat."
                    : `Letzter aktiver Charity-Admin von ${soleLeadActions
                        .map((item) => item.actionName)
                        .join(
                          ", ",
                        )}. Sperren und Archivieren sind erst möglich, wenn eine weitere aktive Person Charity-Admin ist.`}
                </p>
              ) : null}
              <div className="member-access-choice">
                <p className="small muted">
                  {member.status === "active"
                    ? "Sperren: Die Person wird sofort abgemeldet. Sie können den Zugang jederzeit reaktivieren."
                    : "Reaktivieren: Die Person kann sich wieder anmelden."}
                </p>
                {member.status === "active" ? (
                  <Button
                    data-testid="member-status-suspend"
                    disabled={busy || accessLocked}
                    icon={Lock}
                    onClick={() => askStatus("suspended")}
                    size="sm"
                    variant="secondary"
                  >
                    Zugang sperren
                  </Button>
                ) : (
                  <Button
                    data-testid="member-status-reactivate"
                    disabled={busy}
                    icon={UserCheck}
                    onClick={() => askStatus("active")}
                    size="sm"
                  >
                    Reaktivieren
                  </Button>
                )}
              </div>
              <div className="member-access-choice">
                <p className="small muted">
                  Archivieren: beendet den Zugang endgültig, er lässt sich nicht
                  reaktivieren. Rechnungen, Dokumente und Verlauf bleiben
                  erhalten.
                </p>
                <Button
                  data-testid="member-status-archive"
                  disabled={busy || accessLocked}
                  icon={Trash2}
                  onClick={() => askStatus("archived")}
                  size="sm"
                  variant="danger"
                >
                  Archivieren
                </Button>
              </div>
            </>
          )}
        </DetailSection>
      ) : null}

      {mayReadHistory ? (
        <DetailSection title="Änderungsverlauf">
          <MemberHistory history={history} />
        </DetailSection>
      ) : null}

      {partial ? (
        <p className="small subtle" data-testid="member-scope-pane-note">
          Sie sehen ausschließlich Rollen in Ihren verwalteten Aktionen. Globale
          Rollen bleiben ausgeblendet.
        </p>
      ) : null}

      <ConfirmDialog
        confirmLabel={
          pendingCommand?.enabled ? "Rolle zuweisen" : "Rolle entziehen"
        }
        description={roleDialogDescription}
        onConfirm={() => {
          if (!pendingRole) return;
          roleChange.mutate({
            command: pendingRole.command,
            key: pendingRole.key,
            member,
          });
        }}
        onOpenChange={(open) => {
          if (!open && !roleChange.isPending) setPendingRole(undefined);
        }}
        open={Boolean(pendingRole)}
        pending={roleChange.isPending}
        title={
          pendingCommand?.enabled
            ? `${pendingLabel} zuweisen?`
            : `${pendingLabel} entziehen?`
        }
        tone={pendingCommand?.enabled ? "primary" : "danger"}
      />
      <ConfirmDialog
        confirmDisabled={pendingStatus?.status !== "active" && !statusReason}
        confirmLabel={statusDialog.confirm}
        description={statusDialog.description}
        onConfirm={() => {
          if (!pendingStatus) return;
          statusChange.mutate({
            key: pendingStatus.key,
            member,
            status: pendingStatus.status,
          });
        }}
        onOpenChange={(open) => {
          if (!open && !statusChange.isPending) setPendingStatus(undefined);
        }}
        open={Boolean(pendingStatus)}
        pending={statusChange.isPending}
        title={statusDialog.title}
        tone={pendingStatus?.status === "active" ? "primary" : "danger"}
      >
        {pendingStatus && pendingStatus.status !== "active" ? (
          <Field
            hint="Steht im Änderungsverlauf. Nur System-Admins sehen ihn."
            label="Grund"
            required
          >
            <Select
              data-testid="member-status-reason"
              onChange={(event) =>
                setStatusReason(event.target.value as StatusReason | "")
              }
              value={statusReason}
            >
              <option value="">Grund wählen</option>
              {Object.entries(statusReasonLabels).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
          </Field>
        ) : null}
      </ConfirmDialog>
      <Modal
        description="Die neue Adresse wird erst nach eigener Bestätigung aktiv. Danach enden alle bisherigen Sitzungen."
        footer={
          <>
            <Button
              disabled={emailChange.isPending}
              onClick={() => setEmailOpen(false)}
              variant="ghost"
            >
              Abbrechen
            </Button>
            <Button
              data-testid="member-email-change-submit"
              form={emailFormId}
              icon={Mail}
              loading={emailChange.isPending}
              type="submit"
            >
              Bestätigung senden
            </Button>
          </>
        }
        onClose={() => {
          if (!emailChange.isPending) setEmailOpen(false);
        }}
        open={emailOpen}
        size="sm"
        title="Anmeldeadresse ändern"
      >
        <form
          id={emailFormId}
          // The Field shows the error; no native validation bubble.
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            if (!EMAIL.test(newEmail.trim())) {
              setEmailInvalid(true);
              return;
            }
            setEmailInvalid(false);
            emailChange.mutate({
              email: newEmail.trim(),
              userId: member.userId,
            });
          }}
        >
          <Field
            error={
              emailInvalid
                ? INVALID_EMAIL
                : emailError
                  ? `${
                      isRevisionConflict(emailError)
                        ? "E-Mail-Korrektur nicht möglich."
                        : "E-Mail-Korrektur fehlgeschlagen."
                    } ${emailError.message}`
                  : undefined
            }
            hint="Magic Link und Code gehen an diese Adresse. Die bisherige Adresse erhält einen Sicherheitshinweis."
            label="Neue Login-E-Mail"
            required
          >
            <Input
              autoComplete="email"
              autoFocus
              data-testid="member-email-change-input"
              onChange={(event) => setNewEmail(event.target.value)}
              type="email"
              value={newEmail}
            />
          </Field>
        </form>
      </Modal>
    </div>
  );
}
