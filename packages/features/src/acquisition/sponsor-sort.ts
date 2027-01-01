import type { AcquisitionActivityWorkItemResponse } from "@leonaid/api-client";

/**
 * Sort orders of the sponsor lists (admin acquisition table and the PWA's
 * sponsor list). "due" is the server's order (due date, then priority), so a
 * list without a choice looks as before. Every order is stable: equal keys
 * keep the server's order, and a missing value (no due date, no place, no
 * acquirer) sorts last in both directions.
 */
export const SPONSOR_SORT_KEYS = [
  "due",
  "name",
  "place",
  "status",
  "acquirer",
  "contact",
] as const;

export type SponsorSortKey = (typeof SPONSOR_SORT_KEYS)[number];
export type SortDirection = "asc" | "desc";

export interface SponsorSort {
  readonly key: SponsorSortKey;
  readonly direction: SortDirection;
}

export const DEFAULT_SPONSOR_SORT: SponsorSort = {
  key: "due",
  direction: "asc",
};

export const sponsorSortLabel: Readonly<Record<SponsorSortKey, string>> = {
  due: "Fälligkeit",
  name: "Name",
  place: "Ort",
  status: "Status",
  acquirer: "Akquisiteur",
  contact: "Letzter Kontakt",
};

// Pipeline order, as the status filters show it.
const STATUS_RANK: Readonly<
  Record<AcquisitionActivityWorkItemResponse["status"], number>
> = {
  open: 0,
  contacted: 1,
  committed: 2,
  declined: 3,
  handed_over: 4,
};

const collator = new Intl.Collator("de-DE", {
  numeric: true,
  sensitivity: "base",
});

type SortValue = string | number | null;

function sortValue(
  item: AcquisitionActivityWorkItemResponse,
  key: SponsorSortKey,
): SortValue {
  switch (key) {
    case "due":
      return item.dueAt ? Date.parse(item.dueAt) : null;
    case "name":
      return item.partyDisplayName;
    case "place":
      return (
        [item.postalCode, item.city].filter(Boolean).join(" ").trim() || null
      );
    case "status":
      return STATUS_RANK[item.status];
    case "contact":
      // Never contacted sorts as the longest silence, not as a missing value.
      return item.lastContactAt ? Date.parse(item.lastContactAt) : 0;
    case "acquirer":
      // The row's own acquirer; an older server only sends all of them.
      return (
        item.acquirerDisplayName ??
        item.assignedAcquirers
          .map((person) => person.displayName)
          .sort(collator.compare)[0] ??
        null
      );
  }
}

function compareValues(left: SortValue, right: SortValue): number {
  if (typeof left === "number" && typeof right === "number")
    return left - right;
  return collator.compare(String(left), String(right));
}

export function sortSponsors<T extends AcquisitionActivityWorkItemResponse>(
  items: readonly T[],
  sort: SponsorSort,
): T[] {
  const sign = sort.direction === "asc" ? 1 : -1;
  return items
    .map((item, index) => ({ item, index, value: sortValue(item, sort.key) }))
    .sort((left, right) => {
      if (left.value === null || right.value === null) {
        if (left.value === right.value) return left.index - right.index;
        return left.value === null ? 1 : -1;
      }
      return (
        sign * compareValues(left.value, right.value) ||
        left.index - right.index
      );
    })
    .map(({ item }) => item);
}

/** "name-desc" in the URL; anything unknown is the default order. */
export function parseSponsorSort(value: string | null): SponsorSort {
  const [key, direction] = (value ?? "").split("-");
  if (
    SPONSOR_SORT_KEYS.includes(key as SponsorSortKey) &&
    (direction === "asc" || direction === "desc")
  )
    return { key: key as SponsorSortKey, direction };
  return DEFAULT_SPONSOR_SORT;
}

/** null for the default order, so the URL stays clean. */
export function formatSponsorSort(sort: SponsorSort): string | null {
  return sort.key === DEFAULT_SPONSOR_SORT.key &&
    sort.direction === DEFAULT_SPONSOR_SORT.direction
    ? null
    : `${sort.key}-${sort.direction}`;
}

/** A click on the active column flips it; another column starts ascending. */
export function toggleSponsorSort(
  current: SponsorSort,
  key: SponsorSortKey,
): SponsorSort {
  return current.key === key
    ? { key, direction: current.direction === "asc" ? "desc" : "asc" }
    : { key, direction: "asc" };
}
