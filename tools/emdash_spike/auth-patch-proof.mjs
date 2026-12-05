import assert from "node:assert/strict";
import "./editorial-contract-proof.mjs";
import { createRequire } from "node:module";
import { readFile } from "node:fs/promises";
import { patchAuthSource } from "../../apps/campaign-site/emdash-auth-patch.mjs";
import { patchEditorSource } from "../../apps/campaign-site/emdash-editor-patch.mjs";
import {
  campaignMediaFileKey,
  campaignMediaQueryAllowed,
  campaignMediaRoute,
} from "../../apps/campaign-site/src/auth/campaign-media-routes.mjs";
import {
  contentHandlerEntry,
  patchContentLogs,
} from "../../apps/campaign-site/emdash-content-log-patch.mjs";

const require = createRequire(import.meta.url);
const source = await readFile(
  require.resolve("emdash/internal/middleware/auth"),
  "utf8",
);
const patched = patchAuthSource(source);
assert.notEqual(patched, source);
// Exercise integrity against real installed source, not a replacement module.
for (const changed of [
  source + "\n",
  source.replace("getUserByEmail", "getUserById"),
  patched,
]) {
  assert.throws(() => patchAuthSource(changed), /EmDash auth source changed/);
}
console.log(
  "emdash-auth-patch: OK: exact installed source accepted; byte drift, semantic drift and double application rejected",
);
const editor = await readFile(require.resolve("@emdash-cms/admin"), "utf8");
const revisioned = patchEditorSource(editor);
assert.notEqual(revisioned, editor);
const header = revisioned.slice(
  revisioned.indexOf("function Header()"),
  revisioned.indexOf("//#region src/components/WelcomeModal.tsx"),
);
assert.ok(header.includes('href: "/admin/"'));
assert.ok(header.includes('jsx("a", { href: "/admin/"'));
assert.ok(header.includes('children: "Zurück zu LeonAid"'));
assert.ok(!header.includes("external: true"));
assert.ok(!header.includes('message: "View Site"'));
// The editor mounts only after the entry's draft revision has been merged.
assert.ok(
  revisioned.includes(
    "if (isLoading || (rawItem && leonaidDraftEntry.current !== id)) return /* @__PURE__ */ jsx(LoadingScreen, {});\n\tif (itemError && !rawItem) {",
  ),
);
// The 0.36 editor reset the form on every entry sync (publish refetch,
// autosave response) and lost input typed meanwhile (PR #56 merged around
// it). EmDash 1.4 skips that reset while the form is dirty, keeps the form
// during a publish and an autosave completion, and publishes the response
// directly instead of refetching. Assert the upstream guards this relies on.
assert.ok(
  revisioned.includes(
    "\t\t\tif (isDirtyRef.current && !itemReset && !autosaveJustCompleted && !restored) return;",
  ),
);
assert.ok(
  revisioned.includes(
    "\t\t\tif (restored || !isPublishingRef.current && !autosaveJustCompleted && !hasSaveConflictRef.current) {\n\t\t\t\tsetFormData(item.data);",
  ),
);
assert.ok(
  revisioned.includes(
    "\t\t\trecordWriteRevision(id, publishedItem);\n\t\t\tqueryClient.setQueriesData({ queryKey: [",
  ),
);
// 1.4 still resets the form after an editor save's refetch and can apply a
// stale refetch after an autosave. LeonAid keeps newer input in both cases.
assert.ok(
  revisioned.includes(
    'if (variables.source === "editor" && !isEditorDirtyRef.current) resetEditorItem(variables.targetId);',
  ),
);
assert.ok(
  revisioned.includes(
    '\t\tonSuccess: async (savedItem, variables, started) => {\n\t\t\tawait Promise.all([queryClient.cancelQueries({ queryKey: [\n\t\t\t\t"content",\n\t\t\t\tcollection,\n\t\t\t\tvariables.targetId\n\t\t\t] }), queryClient.cancelQueries({ queryKey: ["revision"] })]);',
  ),
);
// The handler marks the form dirty synchronously, before React re-renders.
assert.ok(
  revisioned.includes(
    "\tconst handleFieldChange = React$1.useCallback((name, value) => {\n\t\teditorGenerationRef.current++;\n\t\tmarkDirty();",
  ),
);
// EmDash 1.x guards unsaved edits itself (TanStack useBlocker, which also
// prompts on beforeunload). New forms count as unsaved only after an edit;
// the LeonAid campaign prefill is part of their initial state.
assert.ok(
  revisioned.includes(
    "jsx(UnsavedChangesGuard, {\n\t\t\t\twhen: isNew ? hasUnsavedNewEntry : isDirty,",
  ),
);
assert.ok(
  revisioned.includes(
    "const hasUnsavedNewEntry = Boolean(isNew) && (referencesDirty || currentData !== newEntryInitialState);",
  ),
);
assert.ok(
  revisioned.includes(
    "React$1.useState(() => item?.data ?? (isNew ? { ...defaultFieldValues(fields), ...(leonaidInitialAction ? { action_id: leonaidInitialAction } : {}) } : {}));",
  ),
);
assert.ok(!revisioned.includes('addEventListener("beforeunload"'));
const logout = revisioned.slice(
  revisioned.indexOf("async function handleLogout()"),
  revisioned.indexOf("function Header()"),
);
assert.ok(logout.includes('apiFetch("/api/v1/auth/logout"'));
assert.ok(logout.includes('redirect: "error"'));
assert.ok(logout.includes('if (!res.ok) throw new Error("logout_failed")'));
assert.ok(logout.includes('window.location.href = "/admin/"'));
assert.ok(logout.includes("window.alert("));
assert.ok(!logout.includes("/_emdash/api/auth/logout"));
const liveViewExpression = revisioned.match(
  /const liveViewUrl = (isLive \? leonaidContentUrl\([^]*?\) : null);/,
);
assert.ok(liveViewExpression);
const urlFunction = revisioned.match(/function leonaidContentUrl\([^]*?\n\}/);
assert.ok(urlFunction);
assert.ok(
  revisioned.includes(
    'item.status === "published" && leonaidContentUrl(collection, item, urlPattern)',
  ),
);
assert.ok(
  revisioned.includes(
    "href: leonaidContentUrl(collection, item, urlPattern, {",
  ),
);
const liveView = new Function(
  "collection",
  "isLive",
  "item",
  "contentUrl",
  "urlPattern",
  "i18n",
  `${urlFunction[0]}\nreturn ${liveViewExpression[1]};`,
);
// Absolute: the editor runs on the admin host, the page on the public host
// or on a campaign host (root or edition segment, specs/multi-domain §7.7.3).
for (const canonical of [
  "https://leonaid.invalid/campaigns/krapfentaxi-2026/",
  "https://localhost:8443/campaigns/krapfentaxi-2026/",
  "https://krapfentaxi.org/",
  "https://lionsopen.de/2025/",
]) {
  assert.equal(
    liveView("campaign_pages", true, { leonaidLiveUrl: canonical }),
    canonical,
  );
  assert.equal(
    liveView("campaign_pages", false, { leonaidLiveUrl: canonical }),
    null,
  );
}
for (const url of [
  undefined,
  "/campaigns/krapfentaxi-2026/",
  "https://evil.invalid/a/b/",
  "https://evil.invalid",
  "http://leonaid.invalid/campaigns/krapfentaxi-2026/",
  "javascript:alert(1)//leonaid.invalid/campaigns/a/",
  "//evil.invalid/campaigns/a/",
  "https://user@evil.invalid/campaigns/a/",
  "https://leonaid.invalid/campaigns/../admin/",
  "https://leonaid.invalid/campaigns/a/?preview=1",
  "https://leonaid.invalid/campaign_pages/binding-id",
]) {
  assert.equal(liveView("campaign_pages", true, { leonaidLiveUrl: url }), null);
}
const repeater = revisioned.slice(
  revisioned.indexOf("function RepeaterField("),
  revisioned.indexOf("function SubFieldInput("),
);
assert.ok(
  repeater.includes(
    "useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates })",
  ),
);
assert.ok(
  repeater.includes(
    "useSensor(PointerSensor, { activationConstraint: { distance: 6 } })",
  ),
);
assert.ok(repeater.includes("ref: setActivatorNodeRef"));
assert.ok(repeater.includes('"aria-expanded": !isCollapsed'));
assert.ok(repeater.includes('id: "2BPVq8", message: "Reorder {0}"'));
assert.ok(
  repeater.includes("emitChange(arrayMove(items, oldIndex, newIndex))"),
);
assert.ok(revisioned.includes("handleClick(view, _position, event)"));
assert.ok(revisioned.includes("resolved.parent.content.size !== 0"));
assert.ok(
  revisioned.includes(
    "event.shiftKey || event.ctrlKey || event.metaKey || event.altKey",
  ),
);
assert.ok(
  revisioned.includes("TextSelection.create(view.state.doc, position)"),
);
assert.ok(revisioned.includes("React$1.useContext(LeonAidMediaCampaign)"));
assert.ok(revisioned.includes('"media",\n\t\t"picker",\n\t\tcampaign,'));
assert.ok(
  revisioned.includes(
    "required: subField.required,\n\t\t\tallowedMimeTypes: subField.validation?.allowedMimeTypes",
  ),
);
const mediaKey =
  "campaigns/20000000-0000-4000-8000-000000000001/30000000-0000-4000-8000-000000000001.png";
for (const representation of [mediaKey, encodeURIComponent(mediaKey)]) {
  const path = `/_emdash/api/media/file/${representation}`;
  assert.equal(campaignMediaFileKey(path), mediaKey);
  assert.equal(campaignMediaRoute(path, "GET"), "file");
  assert.equal(campaignMediaRoute(path, "POST"), null);
}
for (const representation of [
  encodeURIComponent(encodeURIComponent(mediaKey)),
  encodeURIComponent(mediaKey).replaceAll("%2F", "%2f"),
  mediaKey.replace("/", "%2F"),
  "%",
  "../secret",
  `${mediaKey}/extra`,
  mediaKey.replace("campaigns", "%63ampaigns"),
]) {
  assert.equal(
    campaignMediaFileKey(`/_emdash/api/media/file/${representation}`),
    null,
  );
}
// The editor's preview cache key is the only query a single-media route takes.
const contentHash = "a".repeat(64);
const query = (search) => new URLSearchParams(search);
assert.equal(campaignMediaQueryAllowed("file", query("")), true);
assert.equal(campaignMediaQueryAllowed("get", query("")), true);
assert.equal(
  campaignMediaQueryAllowed("file", query(`_emdash_media=${contentHash}`)),
  true,
);
for (const [route, search] of [
  ["get", `_emdash_media=${contentHash}`],
  ["update", `_emdash_media=${contentHash}`],
  ["file", "_emdash_media=abc"],
  ["file", `_emdash_media=${contentHash.toUpperCase()}`],
  ["file", `_emdash_media=${contentHash}&_emdash_media=${contentHash}`],
  ["file", `_emdash_media=${contentHash}&w=480`],
  ["file", "key=campaigns/other.png"],
])
  assert.equal(campaignMediaQueryAllowed(route, query(search)), false, search);
for (const changed of [
  editor + "\n",
  editor.replace("skipRevision", "skipHistory"),
  revisioned,
]) {
  assert.throws(
    () => patchEditorSource(changed),
    /EmDash editor source changed/,
  );
}
console.log(
  "emdash-editor-patch: OK: exact published client accepted; drift and double application rejected",
);
const handlers = await readFile(contentHandlerEntry(), "utf8");
const sanitized = patchContentLogs(handlers);
assert.notEqual(sanitized, handlers);
// The bundle also holds plugin/registry handlers that LeonAid never enables
// (plugins: [], sandboxed: []). Their logs stay upstream; every content and
// revision signal is fixed and carries no exception object.
assert.equal(
  [...sanitized.matchAll(/console\.error\("[^"\n]+"\);/g)].length,
  22,
);
assert.doesNotMatch(
  sanitized,
  /console\.error\("(?:Content [^"]+|Scheduled policy rejection) error:", |\[revisions\] Failed to prune revisions for /,
);
for (const changed of [
  handlers + "\n",
  handlers.replace("Content create error", "Changed create error"),
  sanitized,
]) {
  assert.throws(
    () => patchContentLogs(changed),
    /EmDash content source changed/,
  );
}
console.log(
  "emdash-content-log-patch: OK: all 22 fixed signals retained without exception objects or item identifiers; source drift and double application denied",
);
