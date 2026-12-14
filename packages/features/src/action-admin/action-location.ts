import { useEffect, useSyncExternalStore } from "react";

const actionChanged = "leonaid:action-changed";

function subscribe(listener: () => void) {
  window.addEventListener(actionChanged, listener);
  window.addEventListener("popstate", listener);
  return () => {
    window.removeEventListener(actionChanged, listener);
    window.removeEventListener("popstate", listener);
  };
}

export function useCurrentActionId() {
  return useSyncExternalStore(
    subscribe,
    () => new URLSearchParams(window.location.search).get("action") ?? "",
    () => "",
  );
}

/**
 * Puts `actionId` into `?action=` without a history entry and tells the
 * shell, as a page selector does.
 */
export function replaceActionInUrl(actionId: string): void {
  const url = new URL(window.location.href);
  if (!actionId || url.searchParams.get("action") === actionId) return;
  url.searchParams.set("action", actionId);
  window.history.replaceState(window.history.state, "", url);
  window.dispatchEvent(new Event(actionChanged));
}

// The page owns its validated selection; publish it to the existing URL and
// shell after both initial loading and selector changes, without adding history.
export function useActionInUrl(actionId: string) {
  useEffect(() => {
    replaceActionInUrl(actionId);
  }, [actionId]);
}

const ACTION_ID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * The `?action=` id when it is well formed, not one of `options` and the
 * account holds a role that reads every action (system admin, global
 * finance). Search links carry such ids for actions without a membership.
 * The server still authorizes every request for it.
 */
export function requestedUnlistedAction(
  options: readonly { readonly actionId: string }[],
  mayReadEveryAction: boolean,
  search: string = window.location.search,
): string | null {
  if (!mayReadEveryAction) return null;
  const requested = new URLSearchParams(search).get("action");
  if (!requested || !ACTION_ID.test(requested)) return null;
  return options.some((option) => option.actionId === requested)
    ? null
    : requested;
}

export interface ActionOption {
  readonly actionId: string;
  readonly actionName: string;
}

/**
 * The action picker of an admin page: the actions of the account's
 * memberships with one of `roles`, then the actions Core says it manages
 * (`managedActions`: every non-archived action for a system admin). Each
 * action once, membership order first.
 */
export function adminActionOptions(
  identity: {
    readonly actionMemberships: readonly {
      readonly actionId: string;
      readonly actionName: string;
      readonly role: string;
    }[];
    readonly managedActions?: readonly ActionOption[];
  },
  roles: readonly string[],
): ActionOption[] {
  const options = new Map<string, ActionOption>();
  for (const membership of identity.actionMemberships) {
    if (!roles.includes(membership.role) || options.has(membership.actionId)) {
      continue;
    }
    options.set(membership.actionId, {
      actionId: membership.actionId,
      actionName: membership.actionName,
    });
  }
  for (const action of identity.managedActions ?? []) {
    if (!options.has(action.actionId)) {
      options.set(action.actionId, {
        actionId: action.actionId,
        actionName: action.actionName,
      });
    }
  }
  return [...options.values()];
}
