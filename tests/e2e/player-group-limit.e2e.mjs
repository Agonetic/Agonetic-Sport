// Run on a seeded Plus player comparison (?plan=plus&playerView=compare) with whole profile groups.
// PLAYWRIGHT_CORE=... node tests/e2e/player-group-limit.e2e.mjs URL
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { after, test } from "node:test";

const url = new URL(process.argv[2]);
const { chromium, webkit } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const browser = await (
  process.env.ENGINE === "webkit" ? webkit : chromium
).launch();
after(() => browser.close());

for (const denied of [3, 2])
  for (const fixed of [true, false]) {
    for (const status of [429, 403]) {
      test(`parallel group respects ${status} on page ${denied} despite a ${fixed ? "publication" : "page version"} change`, async (t) => {
        const page = await browser.newPage({
          locale: "fr",
          viewport: { width: 390, height: 844 },
          isMobile: true,
          hasTouch: true,
        });
        t.after(() => page.close());
        const manifest = await page.request.get(
          new URL("/api/dashboard/manifest", url).href,
        );
        assert.ok(manifest.ok());
        const { publicationVersion } = await manifest.json();
        assert.ok(publicationVersion);
        const link = new URL(url);
        if (fixed) link.searchParams.set("v", publicationVersion);
        const pages = [];
        let first;
        await page.route("**/*", async (route) => {
          const target = new URL(route.request().url()),
            q = target.searchParams;
          if (target.hostname !== url.hostname) return route.abort();
          // An initial public view can be superseded by Plus as the plan loads.
          if (
            target.pathname !== "/api/read/players" ||
            !q.has("whole") ||
            q.get("depth") !== "full"
          )
            return route.continue();
          const number = Number(q.get("page") || 1);
          pages.push(number);
          if (pages.length > 3)
            return route.fulfill({
              status: 403,
              json: { error: { message: "Stop" } },
            });
          if (number === 1) {
            const response = await route.fetch();
            first = await response.json();
            first.data.players = first.data.players.slice(0, 1);
            first.pagination = {
              ...first.pagination,
              limit: 1,
              total: 3,
              pages: 3,
            };
            return route.fulfill({ response, json: first });
          }
          if (number !== denied && fixed) {
            const next = structuredClone(first);
            next.pagination.page = 2;
            next.pagination.generation = next.meta.generation = "other";
            return route.fulfill({ json: next });
          }
          if (number !== denied)
            return route.fulfill({
              status: 409,
              json: { error: { code: "PUBLICATION_CHANGED" } },
            });
          await route.fulfill({
            status,
            headers: status === 429 ? { "Retry-After": "90" } : {},
            json: { error: { message: "Wait" } },
          });
        });
        const limit = page.waitForResponse(
          (r) =>
            r.status() === status &&
            new URL(r.url()).pathname === "/api/read/players" &&
            new URL(r.url()).searchParams.get("depth") === "full" &&
            new URL(r.url()).searchParams.get("page") === String(denied),
          { timeout: 12000 },
        );
        await page.goto(link.href, { waitUntil: "domcontentloaded" });
        await limit;
        // Wait until the comparison itself has handled the whole pair.
        const notice = page.locator('p[role="alert"].notice-warning');
        await notice.waitFor({ timeout: 8000 });
        assert.deepEqual(pages.sort(), [1, 2, 3]);
        assert.match(await notice.textContent(), /Wait/);
      });
    }
  }
