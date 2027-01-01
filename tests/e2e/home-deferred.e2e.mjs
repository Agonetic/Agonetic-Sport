// Production build, European first visit, week with at least twelve club matches.
// See also consent.e2e.mjs for region, keyboard, storage and withdrawal.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after } from "node:test";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const home = process.argv[2] || "http://localhost:3000/";
const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH,
});
after(() => browser.close());

test("the first load and refusal do not transfer the optional measurement clients", async (t) => {
  const page = await browser.newPage();
  t.after(() => page.close());
  const scripts = [],
    measured = [];
  const collect = (response) => {
    if (response.request().resourceType() === "script" && response.ok())
      scripts.push(
        response
          .text()
          .then((text) => /@vercel\/(?:analytics|speed-insights)/.test(text)),
      );
  };
  page.on("response", collect);
  await page.route("**/_vercel/**", (r) => {
    measured.push(new URL(r.request().url()).pathname);
    return r.fulfill({ contentType: "application/javascript", body: "" });
  });
  await page.goto(home);
  const buttons = page.locator(".consent-button");
  await buttons.first().click();
  await buttons.first().waitFor({ state: "hidden" });
  assert.equal(
    await page.evaluate(
      () => JSON.parse(localStorage.getItem("vega.consent.v1")).measurement,
    ),
    false,
  );
  assert.deepEqual(measured, []);
  const initial = await Promise.all(scripts);
  assert.ok(initial.length > 0);
  await page.locator(".consent-settings-link").first().press("Enter");
  // The page can already be idle when these script elements are inserted.
  // Wait for both requests after consent, even if the responses arrive later.
  assert.deepEqual(measured, []);
  await Promise.all([
    ...["insights", "speed-insights"].map((client) =>
      page.waitForResponse(
        (response) =>
          response.ok() &&
          new URL(response.url()).pathname.startsWith(`/_vercel/${client}/`),
      ),
    ),
    buttons.last().press("Enter"),
  ]);
  await page.waitForFunction(
    () => document.querySelectorAll('script[src*="/_vercel/"]').length >= 2,
  );
  await page.waitForLoadState("networkidle");
  page.off("response", collect);
  assert.ok(measured.some((s) => s.startsWith("/_vercel/insights/")));
  assert.ok(measured.some((s) => s.startsWith("/_vercel/speed-insights/")));
  assert.ok((await Promise.all(scripts)).some(Boolean));
  assert.ok(
    !initial.some(Boolean),
    "measurement code downloaded before permission",
  );
});

for (const width of [390, 1280]) {
  test(
    "the ticker loads nearby crests and keeps both ends accessible at " + width,
    async (t) => {
      const page = await browser.newPage({
        viewport: { width, height: 844 },
        isMobile: width < 500,
      });
      t.after(() => page.close());
      await page.addInitScript(() => {
        const observe = IntersectionObserver.prototype.observe;
        window.crestWatches = 0;
        IntersectionObserver.prototype.observe = function (target) {
          if (target.closest(".home-tick-club") && target.matches(".crest"))
            window.crestWatches++;
          return observe.call(this, target);
        };
      });
      await page.goto(home);
      const ticker = page.locator(".home-ticker");
      await ticker.waitFor();
      await page.waitForFunction(() =>
        document.querySelector(".home-motw")?.style.getPropertyValue("--home"),
      );
      await page.waitForLoadState("networkidle");
      const start = await ticker.evaluate((el) => {
        const area = el.getBoundingClientRect();
        const other = new Set(
          [...document.images].filter((i) => !el.contains(i)).map((i) => i.src),
        );
        const far = [...el.querySelectorAll(".home-tick-club img")].filter(
          (i) => {
            const card = i.closest(".home-tick").getBoundingClientRect();
            // Leave room for an adjacent partially shown card. A phone
            // should not download another screen of matches on each side.
            const margin = area.width < 480 ? card.width / 2 : 440;
            const distant =
              card.right < area.left - margin ||
              card.left > area.right + margin;
            if (!distant) other.add(i.src);
            return distant;
          },
        );
        return {
          overflow: el.scrollWidth - el.clientWidth,
          watches: window.crestWatches,
          early: far.filter(
            (i) => !other.has(i.src) && i.complete && i.naturalWidth,
          ).length,
        };
      });
      assert.ok(start.overflow > 1200, "use a week with enough matches");
      for (const end of [0, 1]) {
        await ticker.evaluate(
          (el, n) =>
            el.scrollTo({ left: el.scrollWidth * n, behavior: "instant" }),
          end,
        );
        await page.waitForFunction(
          (end) => {
            const el = document.querySelector(".home-ticker");
            if (
              Math.abs(
                el.scrollLeft - end * (el.scrollWidth - el.clientWidth),
              ) > 2
            )
              return false;
            const area = el.getBoundingClientRect();
            const links = [...el.querySelectorAll(".home-tick-club")].filter(
              (a) => {
                const box = a.getBoundingClientRect();
                return box.left >= area.left && box.right <= area.right;
              },
            );
            return (
              links.length &&
              links.every((link) => {
                const img = link.querySelector("img");
                return (
                  img?.complete &&
                  img.naturalWidth &&
                  img.getBoundingClientRect().width
                );
              })
            );
          },
          end,
          { timeout: 8000 },
        );
      }
      if (width === 390) {
        await page.setViewportSize({ width: 1280, height: 844 });
        await page.waitForFunction(
          () => {
            const nav = document.querySelector(".home-ticker");
            const area = nav.getBoundingClientRect();
            const visible = [...nav.querySelectorAll(".home-tick-club")].filter(
              (link) => {
                const box = link.getBoundingClientRect();
                return box.left >= area.left && box.right <= area.right;
              },
            );
            return (
              visible.length > 4 &&
              visible.every((link) => {
                const img = link.querySelector("img");
                return img?.naturalWidth && img.getBoundingClientRect().width;
              })
            );
          },
          null,
          { timeout: 8000 },
        );
      }
      assert.equal(start.early, 0, "offscreen crests downloaded on first load");
      assert.equal(
        start.watches,
        0,
        "watch each match once instead of both of its crests",
      );
    },
  );
}

test("the two chart margins reach the first and last shot even when shots share a minute", async (t) => {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  t.after(() => page.close());
  await page.goto(home);
  const chart = page.locator(".home-xg-race");
  await chart.press("Home");
  const first = await chart.getAttribute("aria-valuetext");
  await chart.press("End");
  const last = await chart.getAttribute("aria-valuetext");
  const box = await chart.boundingBox();
  for (const [x, expected] of [
    [2, first],
    [box.width - 2, last],
  ]) {
    for (const y of [8, box.height - 8]) {
      await chart.click({ position: { x, y } });
      assert.equal(await chart.getAttribute("aria-valuetext"), expected);
    }
  }
});

// A visitor can use the footer before geolocation resolves. Neither a late
// exemption nor a failure may override an explicit choice, even without storage.
for (const answer of ["none", "required", "failed"]) {
  test(
    "a footer refusal wins over a late region answer: " + answer,
    async (t) => {
      const page = await browser.newPage();
      t.after(() => page.close());
      const measured = [],
        release = Promise.withResolvers();
      const waiting = page.waitForRequest(/\/api\/consent-region/);
      await page.route("**/_vercel/**", (r) => {
        measured.push(new URL(r.request().url()).pathname);
        return r.fulfill({ contentType: "application/javascript", body: "" });
      });
      await page.route("**/api/consent-region", async (r) => {
        await release.promise;
        if (answer === "failed") return r.abort();
        await r.fulfill({ json: { consent: answer } });
      });
      if (answer === "none")
        await page.addInitScript(() => {
          const save = Storage.prototype.setItem;
          Storage.prototype.setItem = function (k, v) {
            if (k === "vega.consent.v1") throw new Error("storage denied");
            return save.call(this, k, v);
          };
        });
      await page.goto(home);
      await waiting;
      await page.locator(".consent-settings-link").first().press("Enter");
      const refuse = page.locator(".consent-button").first();
      await refuse.press("Enter");
      await refuse.waitFor({ state: "hidden" });
      release.resolve();
      await page.waitForLoadState("networkidle");
      assert.equal(
        await refuse.count(),
        0,
        "banner reopened after explicit refusal",
      );
      assert.deepEqual(measured, []);
      await page.locator(".consent-settings-link").first().press("Enter");
      await refuse.waitFor();
      assert.equal(await refuse.getAttribute("aria-pressed"), "true");
    },
  );
}

test("the last crest remains visible after a correction of the match day, in the same order", async (t) => {
  const page = await browser.newPage({
    viewport: { width: 390, height: 844 },
    isMobile: true,
  });
  t.after(() => page.close());
  await page.addInitScript(() => {
    const interval = window.setInterval;
    window.refreshes = new Map();
    const clear = window.clearInterval;
    window.setInterval = (fn, delay, ...args) => {
      const key = interval(fn, delay, ...args);
      if (delay === 300_000) window.refreshes.set(key, fn);
      return key;
    };
    window.clearInterval = (key) => {
      window.refreshes.delete(key);
      clear(key);
    };
  });
  const manifest = await (
    await page.request.get(new URL("/api/dashboard/manifest", home).href)
  ).json();
  await page.goto(home);
  const club = await page
    .locator(".home-tick-top[href*='competition=']")
    .first()
    .getAttribute("href");
  const leagueId = new URL(club, home).searchParams.get("competition");
  const old = "https://cdn.pitchapi.dev/images/teams/test.webp";
  await page.route(/\/api\/assets\?/, (r) =>
    new URL(r.request().url()).searchParams.get("url") === old
      ? r.fulfill({
          contentType: "image/svg+xml",
          body: '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12"><circle cx="6" cy="6" r="6"/></svg>',
        })
      : r.continue(),
  );
  const day = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Europe/Paris",
  }).format(new Date());
  const noon = new Date(day + "T12:00:00Z");
  const weekday = (n) =>
    new Date(+noon + (n - ((noon.getUTCDay() + 6) % 7)) * 86400000)
      .toISOString()
      .slice(0, 10);
  let move = false;
  await page.route(/\/api\/read\/home\?/, (r) => {
    // Two days of six keep the last pair beyond the initial ten games.
    const results = Array.from({ length: 12 }, (_, i) => {
      const date =
        i < 6 ? weekday(2) : move && i === 11 ? weekday(0) : weekday(1);
      return {
        id: "m_same" + i,
        season: manifest.defaultSeason,
        leagueId,
        date,
        timeUtc: date + "T14:00:00Z",
        league: "Premier League",
        home: {
          id: "t_house" + i,
          name: "House " + i,
          score: 1,
          imageUrl: old,
        },
        away: {
          id: "t_away" + i,
          name: "Visitor " + i,
          score: 0,
          imageUrl: old,
        },
      };
    });
    return r.fulfill({
      json: {
        meta: { generation: manifest.publicationVersion },
        data: {
          period: { start: weekday(0), end: weekday(6), current: true },
          results,
          ranks: [],
          tables: [],
          leaders: { goals: [], assists: [], clinical: [], wasteful: [] },
        },
      },
    });
  });
  const refresh = () =>
    page.evaluate(() => {
      for (const f of [...window.refreshes.values()]) f();
    });
  await page.waitForFunction(() => window.refreshes.size);
  await refresh();
  const last = page
    .locator(".home-tick")
    .filter({ has: page.locator('[title="House 11"]') });
  await last.waitFor({ timeout: 6000 });
  await last.scrollIntoViewIfNeeded();
  const img = last.locator("img").first();
  await img.waitFor({ timeout: 5000 });
  await page.waitForFunction(
    () =>
      [...document.querySelectorAll(".home-tick")]
        .find((el) => el.querySelector('[title="House 11"]'))
        ?.querySelector("img")?.naturalWidth > 0,
    null,
    { timeout: 5000 },
  );
  const first = await page
    .locator(".home-tick-top")
    .evaluateAll((a) => a.map((t) => t.href));
  move = true;
  await refresh();
  await page.locator(".home-ticker-day").nth(2).waitFor({ timeout: 6000 });
  const next = await page
    .locator(".home-tick-top")
    .evaluateAll((a) => a.map((t) => t.href));
  assert.deepEqual(next, first);
  await last.scrollIntoViewIfNeeded();
  await img.waitFor({ timeout: 5000 });
  await page.waitForFunction(
    () =>
      [...document.querySelectorAll(".home-tick")]
        .find((el) => el.querySelector('[title="House 11"]'))
        ?.querySelector("img")?.naturalWidth > 0,
    null,
    { timeout: 5000 },
  );
});
