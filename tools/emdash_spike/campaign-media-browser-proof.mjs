import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { chromium, firefox, webkit, expect } from "@playwright/test";
import { guardCsp } from "./csp-guard.mjs";
import { confirmPublish, unpublishButton } from "./editor-actions.mjs";
import { browserLogin, coreLogout } from "./browser-login.mjs";

const origin = "https://proxy:8443";
const root = "/_emdash/api/content/campaign_pages";
const editor = "/_emdash/admin/content/campaign_pages";
const action = "20000000-0000-4000-8000-000000000001";
const secondAction = "20000000-0000-4000-8000-000000000041";
const state = JSON.parse(
  await readFile("/proof/media-http-state.json", "utf8"),
);
for (const [name, engine] of Object.entries({ chromium, firefox, webkit })) {
  const browser = guardCsp(await engine.launch({ headless: true }));
  try {
    const context = await browser.newContext({
      ignoreHTTPSErrors: true,
      locale: "en-US",
      viewport: { width: 1440, height: 1000 },
    });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    await page.goto(origin + editor);
    await page.getByRole("heading", { name: "Bei LeonAid anmelden" }).waitFor();
    await browserLogin(
      context,
      page,
      editor,
      false,
      "klara.kern@leonaid.invalid",
    );
    const json = async (path) => {
      const response = await context.request.get(origin + path);
      assert.equal(response.status(), 200);
      return (await response.json()).data;
    };
    const list = await json(root);
    const entry = list.items.find((item) => item.data.action_id === action);
    assert.ok(entry);
    const apiPath = `${root}/${entry.id}`;
    await page.goto(`${origin}${editor}/${entry.id}`);
    if ((await json("/_emdash/api/auth/me")).isFirstLogin) {
      await page
        .getByRole("button", { name: "Get Started", exact: true })
        .click();
    }
    await expect(page.locator("#field-title")).toBeVisible();
    const field = page.locator("#field-hero_image");
    await expect(field).toBeVisible();
    const nativeSave = () =>
      page.waitForResponse(
        (response) =>
          new URL(response.url()).pathname === apiPath &&
          response.request().method() === "PUT",
      );
    if ((await json(apiPath)).item.data.hero_image) {
      const removed = nativeSave();
      await field
        .getByRole("button", { name: "Remove image", exact: true })
        .click();
      assert.equal((await removed).status(), 200);
      await expect(
        page.getByRole("button", { name: "Saved", exact: true }),
      ).toBeVisible();
    }
    const fetched = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/_emdash/api/media" &&
        response.request().method() === "GET",
    );
    await field
      .getByRole("button", { name: "Select image", exact: true })
      .click();
    const scoped = await fetched;
    assert.equal(
      scoped.status(),
      200,
      `native picker query keys=${[...new URL(scoped.url()).searchParams.keys()].join(",")} mimeType=${new URL(scoped.url()).searchParams.get("mimeType")}`,
    );
    assert.equal(new URL(scoped.url()).searchParams.get("campaign"), action);
    const items = (await scoped.json()).data.items;
    assert.ok(items.some((item) => item.id === state.ready.id));
    assert.ok(items.every((item) => item.id !== state.foreign.id));
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByText("From URL", { exact: true })).toHaveCount(0);
    await expect(
      dialog.locator('img[src*="/_emdash/api/media/file/"]').first(),
    ).toBeVisible();
    await expect
      .poll(() =>
        dialog
          .locator('img[src*="/_emdash/api/media/file/"]')
          .first()
          .evaluate((img) => img.complete && img.naturalWidth > 0),
      )
      .toBe(true);
    // The foreign file really exists (uploaded by Charity B in the HTTP proof).
    // Searching its exact name must look identical to a nonexistent filename,
    // without leaking a count, thumbnail or selectable item through the picker.
    const beforeSearch = (await json(apiPath)).item;
    assert.notEqual(state.foreignSearch.filename, state.ready.filename);
    for (const query of [
      state.foreignSearch.filename,
      `absent-${name}-image.png`,
    ]) {
      const searched = page.waitForResponse((response) => {
        const url = new URL(response.url());
        return (
          url.pathname === "/_emdash/api/media" &&
          url.searchParams.get("campaign") === action &&
          url.searchParams.get("q") === query &&
          response.request().method() === "GET"
        );
      });
      await dialog.getByRole("searchbox", { name: "Search media" }).fill(query);
      const result = await searched;
      assert.equal(result.status(), 200);
      const data = (await result.json()).data;
      assert.deepEqual(data.items, []);
      assert.equal(data.totalCount, 0);
      await expect(
        dialog.getByRole("heading", { name: "No media found", exact: true }),
      ).toBeVisible();
      await expect(
        dialog
          .getByRole("region", { name: "Media results" })
          .getByRole("button"),
      ).toHaveCount(0);
      await expect(
        dialog.locator('img[src*="/_emdash/api/media/file/"]'),
      ).toHaveCount(0);
      await expect(
        dialog.getByRole("button", { name: "Select", exact: true }),
      ).toBeDisabled();
      await expect(
        dialog.getByRole("navigation", { name: "Media pagination" }),
      ).toHaveCount(0);
      assert.deepEqual((await json(apiPath)).item, beforeSearch);
    }
    await dialog.getByRole("searchbox", { name: "Search media" }).fill("");
    await expect(
      dialog.getByRole("button", { name: state.ready.filename, exact: true }),
    ).toBeVisible();
    await expect(
      dialog.getByRole("heading", { name: "No media found", exact: true }),
    ).toHaveCount(0);
    assert.deepEqual((await json(apiPath)).item, beforeSearch);
    // Reuse actual private fixture bytes, then upload through the native file
    // input. No API writes, request interception or injected React state.
    const bytes = await context.request.get(
      `${origin}/_emdash/api/media/file/${state.ready.storageKey}`,
    );
    assert.equal(bytes.status(), 200);
    // The editor reloads a preview with its content hash as cache key.
    const preview = await context.request.get(
      `${origin}/_emdash/api/media/file/${state.ready.storageKey}?_emdash_media=${"0".repeat(64)}`,
    );
    assert.equal(preview.status(), 200);
    assert.equal(
      (
        await context.request.get(
          `${origin}/_emdash/api/media/file/${state.ready.storageKey}?w=480`,
        )
      ).status(),
      400,
    );
    const beforeFailure = (await json(apiPath)).item;
    const beforeMedia = await json(`/_emdash/api/media?campaign=${action}`);
    const rejectedUpload = page.waitForResponse(
      (response) =>
        /\/_emdash\/api\/media\/[0-9A-Z]+\/upload$/.test(
          new URL(response.url()).pathname,
        ) && response.request().method() === "PUT",
    );
    await dialog
      .getByLabel("Choose files to upload", { exact: true })
      .setInputFiles({
        name: `invalid-${name}.png`,
        mimeType: "image/png",
        buffer: Buffer.from("not a PNG image"),
      });
    assert.equal((await rejectedUpload).status(), 400);
    await expect(
      dialog.getByText("Upload failed", { exact: true }),
    ).toBeVisible();
    await expect(
      dialog.getByRole("button", { name: "Select", exact: true }),
    ).toBeDisabled();
    assert.deepEqual((await json(apiPath)).item, beforeFailure);
    assert.deepEqual(
      await json(`/_emdash/api/media?campaign=${action}`),
      beforeMedia,
    );
    // Recover in the same open native dialog, without resetting application
    // state or substituting a successful response for the rejected upload.
    // EmDash 1.x keeps the failed upload in the list until it is removed.
    await dialog
      .getByRole("button", { name: `Remove invalid-${name}.png`, exact: true })
      .click();
    await expect(
      dialog.getByText("Upload failed", { exact: true }),
    ).toHaveCount(0);
    const filename = `native-${name}-campaign.png`;
    const confirmed = page.waitForResponse(
      (response) =>
        /\/_emdash\/api\/media\/[0-9A-Z]+\/confirm$/.test(
          new URL(response.url()).pathname,
        ) && response.request().method() === "POST",
    );
    await dialog
      .getByLabel("Choose files to upload", { exact: true })
      .setInputFiles({
        name: filename,
        mimeType: "image/png",
        buffer: await bytes.body(),
      });
    const confirmation = await confirmed;
    assert.equal(confirmation.status(), 200);
    const uploaded = (await confirmation.json()).data.item;
    assert.ok(uploaded.storageKey.startsWith(`campaigns/${action}/`));
    await expect(
      dialog.getByText("Upload failed", { exact: true }),
    ).toHaveCount(0);
    const saved = nativeSave();
    await dialog.getByRole("button", { name: "Select", exact: true }).click();
    assert.equal((await saved).status(), 200);
    await expect(dialog).toHaveCount(0);
    await page.reload();
    await expect
      .poll(() =>
        field
          .locator("img")
          .evaluate((img) => img.complete && img.naturalWidth > 0),
      )
      .toBe(true);
    assert.equal((await json(apiPath)).item.data.hero_image.id, uploaded.id);
    const selectExisting = async (
      widget,
      targetFilename,
      targetPath,
      searchTerm = targetFilename,
    ) => {
      const change = widget.getByRole("button", {
        name: "Replace",
        exact: true,
      });
      if (await change.count()) {
        const removed = page.waitForResponse(
          (response) =>
            new URL(response.url()).pathname === targetPath &&
            response.request().method() === "PUT",
        );
        await widget
          .getByRole("button", { name: "Remove image", exact: true })
          .click();
        assert.equal((await removed).status(), 200);
        await expect(
          page.getByRole("button", { name: "Saved", exact: true }),
        ).toBeVisible();
      }
      await widget
        .getByRole("button", { name: "Select image", exact: true })
        .click();
      const picker = page.getByRole("dialog");
      const searched = page.waitForResponse((response) => {
        const url = new URL(response.url());
        return (
          url.pathname === "/_emdash/api/media" &&
          url.searchParams.get("q") === searchTerm &&
          response.request().method() === "GET"
        );
      });
      await picker
        .getByRole("searchbox", { name: "Search media" })
        .fill(searchTerm);
      const searchResponse = await searched;
      assert.equal(searchResponse.status(), 200);
      assert.equal(
        new URL(searchResponse.url()).searchParams.get("campaign"),
        targetPath === apiPath ? action : secondAction,
      );
      const searchItems = (await searchResponse.json()).data.items;
      assert.ok(searchItems.length > 0);
      assert.ok(searchItems.every((item) => item.filename === targetFilename));
      await picker
        .getByRole("button", { name: targetFilename, exact: true })
        .first()
        .click();
      const accepted = page.waitForResponse(
        (response) =>
          new URL(response.url()).pathname === targetPath &&
          response.request().method() === "PUT",
      );
      await picker.getByRole("button", { name: "Select", exact: true }).click();
      assert.equal((await accepted).status(), 200);
      await expect(picker).toHaveCount(0);
      await expect(
        page.getByRole("button", { name: "Saved", exact: true }),
      ).toBeVisible();
    };
    await selectExisting(
      page.locator("#field-social_image"),
      filename,
      apiPath,
    );
    await selectExisting(
      page.getByText("Partner logo", { exact: true }).locator(".."),
      filename,
      apiPath,
      filename.slice(0, -4),
    );
    const extendedDraft = (await json(apiPath)).item;
    assert.equal(extendedDraft.data.social_image.id, uploaded.id);
    assert.equal(extendedDraft.data.partners[0].logo.id, uploaded.id);
    await page.reload();
    await expect
      .poll(() =>
        page
          .locator("#field-social_image img")
          .evaluate((img) => img.complete && img.naturalWidth > 0),
      )
      .toBe(true);
    await expect
      .poll(() =>
        page
          .getByText("Partner logo", { exact: true })
          .locator("..")
          .locator("img")
          .evaluate((img) => img.complete && img.naturalWidth > 0),
      )
      .toBe(true);
    const published = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === `${apiPath}/publish` &&
        response.request().method() === "POST",
    );
    await confirmPublish(page);
    assert.equal((await published).status(), 200);
    await expect(unpublishButton(page)).toBeVisible();
    const live = (await json(apiPath)).item;
    assert.equal(live.status, "published");
    assert.equal(live.draftRevisionId, null);
    assert.ok(live.liveRevisionId);
    assert.equal(live.data.hero_image.id, uploaded.id);
    assert.equal(live.data.social_image.id, uploaded.id);
    assert.equal(live.data.partners[0].logo.id, uploaded.id);
    assert.equal(
      (await json(`/_emdash/api/revisions/${live.liveRevisionId}`)).item.data
        .hero_image.id,
      uploaded.id,
    );
    // Real native links retain this document and its React Query cache. Prove
    // campaign switching, not a hard navigation that would erase a stale cache.
    const documentTime = await page.evaluate(() => performance.timeOrigin);
    const second = list.items.find(
      (item) => item.data.action_id === secondAction,
    );
    assert.ok(second);
    const secondPath = `${root}/${second.id}`;
    const secondBefore = (await json(secondPath)).item;
    const secondMedia = (
      await json(`/_emdash/api/media?campaign=${secondAction}`)
    ).items;
    assert.equal(secondMedia.length, 1);
    await page.getByRole("link", { name: /^Back to .* list$/ }).click();
    await page.waitForURL((url) => url.pathname === editor);
    await page
      .locator(
        `a[href="${editor}/${second.id}"], a[href^="${editor}/${second.id}?"]`,
      )
      .first()
      .click();
    await page.waitForURL((url) => url.pathname === `${editor}/${second.id}`);
    await expect(page.locator("#field-title")).toHaveValue(
      secondBefore.data.title,
    );
    assert.equal(
      await page.evaluate(() => performance.timeOrigin),
      documentTime,
    );
    const changedList = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/_emdash/api/media" &&
        new URL(response.url()).searchParams.get("campaign") === secondAction,
    );
    await page
      .locator("#field-hero_image")
      .getByRole("button", { name: "Replace", exact: true })
      .click();
    assert.equal((await changedList).status(), 200);
    await expect(
      page
        .getByRole("dialog")
        .getByRole("button", { name: filename, exact: true }),
    ).toHaveCount(0);
    await expect(
      page
        .getByRole("dialog")
        .getByRole("button", { name: secondMedia[0].filename, exact: true }),
    ).toBeVisible();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Cancel", exact: true })
      .click();
    await selectExisting(
      page.locator("#field-social_image"),
      secondMedia[0].filename,
      secondPath,
    );
    assert.equal(
      (await json(secondPath)).item.data.social_image.id,
      secondMedia[0].id,
    );
    assert.deepEqual((await json(apiPath)).item, live);
    await page.getByRole("link", { name: /^Back to .* list$/ }).click();
    await page.waitForURL((url) => url.pathname === editor);
    await page
      .locator(
        `a[href="${editor}/${entry.id}"], a[href^="${editor}/${entry.id}?"]`,
      )
      .first()
      .click();
    await page.waitForURL((url) => url.pathname === `${editor}/${entry.id}`);
    await expect(page.locator("#field-title")).toHaveValue(live.data.title);
    assert.equal(
      await page.evaluate(() => performance.timeOrigin),
      documentTime,
    );
    await page
      .locator("#field-hero_image")
      .getByRole("button", { name: "Replace", exact: true })
      .click();
    await expect(
      page
        .getByRole("dialog")
        .getByRole("button", { name: filename, exact: true })
        .first(),
    ).toBeVisible();
    await expect(
      page
        .getByRole("dialog")
        .getByRole("button", { name: secondMedia[0].filename, exact: true }),
    ).toHaveCount(0);
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Cancel", exact: true })
      .click();
    await coreLogout(context, page, editor, root);
    assert.equal(
      (
        await context.request.get(
          `${origin}/_emdash/api/media/file/${encodeURIComponent(uploaded.storageKey)}`,
        )
      ).status(),
      401,
    );
    await context.close();
    console.log(
      `campaign-media-browser: ${name}: actual SMTP Core login; rejected invalid image with visible error and same-dialog upload recovery; scoped native filename search; hero, social and partner image save/reload/publication; same-document two-campaign picker switching with isolated cache and writes; private preview denied after logout`,
    );
  } finally {
    await browser.close();
  }
}
