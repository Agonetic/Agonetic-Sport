// PLAYWRIGHT_CORE=/path/to/playwright-core node tests/e2e/home-shell-paint.e2e.mjs http://localhost:3000
// Against a production build. Check the first paint, a real drag between tabs, the
// desktop breakpoint, and a second visit with the user's reduced motion setting.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFile } from "node:fs/promises";
import test, { after } from "node:test";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const base = new URL(process.argv[2] || "http://127.0.0.1:3000/");
const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH,
});
after(() => browser.close());

async function open(t, reducedMotion = "no-preference") {
  const page = await browser.newPage({
    viewport: { width: 390, height: 844 },
    hasTouch: true,
    reducedMotion,
  });
  t.after(() => page.close());
  await page.addInitScript(() => {
    window.lensEvents = [];
    for (const type of ["transitionrun", "animationstart"]) {
      window.addEventListener(type, (e) => {
        if (e.target.matches?.(".tabbar-lens"))
          window.lensEvents.push(e.propertyName || e.animationName);
      });
    }
  });
  const reply = await page.goto(base.href);
  assert.equal(reply.status(), 200);
  await page.waitForFunction(
    () => document.querySelector(".tabbar-lens")?.offsetWidth > 0,
  );
  await page.evaluate(() => document.fonts.ready);
  return page;
}

async function current(page, key) {
  await page.waitForFunction((key) => {
    const link = document.querySelector('.tabbar-item[aria-current="page"]');
    const lens = document.querySelector(".tabbar-lens");
    if (link?.dataset.tab !== key || !lens || lens.getAnimations().length)
      return false;
    const a = link.getBoundingClientRect();
    const b = lens.getBoundingClientRect();
    return (
      a.width > 0 &&
      Math.abs(a.x - b.x) <= 1 &&
      Math.abs(a.width - b.width) <= 1
    );
  }, key);
  assert.equal(
    await page.locator('.tabbar-item[aria-current="page"]').count(),
    1,
  );
}

test("the phone's highlight stays on the selected link without an animation of its layout", async (t) => {
  const page = await open(t);
  await current(page, "overview");
  const tabs = page.locator(".tabbar-item");
  assert.equal(await tabs.count(), 5);
  const a = await tabs.first().boundingBox();
  const b = await page.locator('[data-tab="competitions"]').boundingBox();
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
  await page.mouse.down();
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: 6 });
  assert.equal(
    await page.locator(".is-under[data-tab=competitions]").count(),
    1,
  );
  await page.mouse.up();
  await current(page, "competitions");
  const events = await page.evaluate(() => window.lensEvents);
  assert.ok(events.includes("tabbar-squish"), JSON.stringify(events));
  assert.deepEqual(
    events.filter((e) => ["width", "height", "left", "top"].includes(e)),
    [],
  );
  await page.setViewportSize({ width: 1280, height: 900 });
  assert.equal(await page.locator(".tabbar").isVisible(), false);
  await page.setViewportSize({ width: 320, height: 844 });
  await current(page, "competitions");
});

test("reduced motion still puts the highlight under the correct link", async (t) => {
  const page = await open(t, "reduce");
  await current(page, "overview");
  assert.deepEqual(await page.evaluate(() => window.lensEvents), []);
});

test("the light and dark brand files have versioned cache keys and still match their originals", async (t) => {
  const page = await open(t);
  const addresses = new Set();
  for (const width of [390, 1280]) {
    await page.setViewportSize({ width, height: 844 });
    const urls = await page
      .locator(".statarena-logo img")
      .evaluateAll((images) => images.map((i) => i.src));
    for (const url of urls) addresses.add(url);
  }
  assert.ok(addresses.size >= 2);
  for (const url of addresses) {
    const image = new URL(url);
    const stem = image.pathname.match(
      /\/(logo|symbol)-(dark|light)(?:\.[\w-]+)?\.svg$/,
    )?.[0];
    assert.ok(stem, url);
    const asset = stem.slice(1).split(".")[0] + ".svg";
    const original = "/branding/agonetic/" + asset;
    const res = await page.request.get(url);
    assert.equal(res.status(), 200);
    assert.deepEqual(
      await res.body(),
      await readFile(
        new URL("../../dashboard/frontend/public" + original, import.meta.url),
      ),
    );
    assert.notEqual(
      image.pathname + image.search,
      original,
      "a changed drawing needs a new address",
    );
    const cache = res.headers()["cache-control"];
    assert.match(cache, /immutable/);
    assert.ok(Number(cache.match(/max-age=(\d+)/)?.[1]) >= 2592000, cache);
    const legacy = await page.request.get(new URL(original, base).href);
    assert.equal(legacy.status(), 200);
    assert.doesNotMatch(legacy.headers()["cache-control"], /immutable/);
  }
});

test("each full player table has a distinct accessible name that follows the chosen ranking", async (t) => {
  const page = await open(t);
  await page.setViewportSize({ width: 1280, height: 940 });
  const found = [];
  for (const [section, modes] of [
    [".home-finishing", ["clinical", "wasteful"]],
    [".home-season-scorers", ["goals", "assists"]],
  ]) {
    const card = page.locator(section);
    await card.waitFor();
    const link = card.locator("a.home-trend-more");
    for (const [i, mode] of modes.entries()) {
      const button = card.locator(".segmented-control button").nth(i);
      if (i) await button.press("Enter");
      await card
        .locator(".segmented-control button[aria-pressed=true]")
        .waitFor();
      assert.equal(await button.getAttribute("aria-pressed"), "true");
      assert.equal(
        new URL(await link.getAttribute("href"), base).searchParams.get(
          "ranking",
        ),
        mode,
      );
      const label = await link.ariaSnapshot();
      assert.ok(label.includes((await link.textContent()).trim()), label);
      found.push(label.split("\n")[0]);
    }
  }
  assert.equal(new Set(found).size, found.length, found.join(", "));
});

// Use a week with a featured league match and an official table. Its positions must
// already be present in the document (including when JavaScript has yet to run).
test("the two official positions arrive with the featured match and stay put", async (t) => {
  const noJS = await browser.newPage({ javaScriptEnabled: false });
  const live = await browser.newPage();
  t.after(async () => {
    await noJS.close();
    await live.close();
  });
  const ranks = ".home-motw .home-score-team .home-match-side small";
  await noJS.goto(base.href);
  const initial = await noJS.locator(ranks).allTextContents();
  const reads = [];
  live.on("request", (r) => {
    const u = new URL(r.url());
    if (u.pathname === "/api/standings")
      reads.push(u.searchParams.get("competition"));
  });
  await live.goto(base.href);
  await live.waitForFunction(
    (sel) => document.querySelectorAll(sel).length === 2,
    ranks,
  );
  await live.waitForFunction(() =>
    document.querySelector(".home-motw")?.style.getPropertyValue("--home"),
  );
  const final = await live.locator(ranks).allTextContents();
  assert.deepEqual(
    initial,
    final,
    "the rankings push the score down after loading",
  );
  assert.ok(initial.every((x) => x.trim().length > 0));
  assert.equal(
    new Set(reads).size,
    reads.length,
    "duplicate standings requests",
  );
});

test("reading the two crests does not synchronously read the screen and keeps the colours when the fast path is missing", async (t) => {
  const results = [];
  for (const fallback of [false, true]) {
    const page = await browser.newPage({
      viewport: { width: 390, height: 844 },
      isMobile: true,
      hasTouch: true,
    });
    t.after(() => page.close());
    await page.addInitScript((disable) => {
      window.copies = [];
      if (disable)
        Object.defineProperty(window, "OffscreenCanvas", { value: undefined });
      const read = CanvasRenderingContext2D.prototype.getImageData;
      CanvasRenderingContext2D.prototype.getImageData = function (...args) {
        if (this.canvas.width === this.canvas.height)
          window.copies.push(this.canvas.width);
        return read.apply(this, args);
      };
    }, fallback);
    await page.goto(base.href);
    await page.waitForFunction(() =>
      document.querySelector(".home-motw")?.style.getPropertyValue("--home"),
    );
    results.push(
      await page.evaluate(() => {
        const s = document.querySelector(".home-motw").style;
        return {
          copies: window.copies,
          colours: ["--home", "--away"].map((k) => s.getPropertyValue(k)),
        };
      }),
    );
  }
  assert.deepEqual(results[0].colours, results[1].colours);
  assert(results[1].copies.length >= 2);
  assert.deepEqual(results[0].copies, []);
});

test("the phone refraction map fallback uses a readback-friendly surface", async (t) => {
  const page = await browser.newPage({
    viewport: { width: 390, height: 844 },
    hasTouch: true,
    isMobile: true,
  });
  t.after(() => page.close());
  await page.addInitScript(() => {
    window.OffscreenCanvas = undefined;
    window.readbacks = [];
    const toDataURL = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function (...args) {
      if (this.width > this.height && this.width >= 100)
        window.readbacks.push(
          this.getContext("2d")?.getContextAttributes().willReadFrequently,
        );
      return toDataURL.apply(this, args);
    };
  });
  await page.goto(base.href);
  await page.waitForFunction(() => window.readbacks.length);
  const reads = await page.evaluate(() => window.readbacks);
  assert.ok(reads.every(Boolean), JSON.stringify(reads));
});

for (const width of [390, 1350]) {
  test(
    "visible scores, competition names and dates can be spoken to activate them at " +
      width,
    async (t) => {
      const page = await browser.newPage({
        viewport: { width, height: 844 },
        isMobile: width < 500,
      });
      t.after(() => page.close());
      await page.goto(base.href);
      await page.waitForFunction(() =>
        document.querySelector(".home-motw")?.style.getPropertyValue("--home"),
      );
      const controls = page.locator(
        "a.home-tick-top, .home-score-value, a.home-potw-bar, .home-tabs-scroll button",
      );
      const problems = [];
      for (const control of await controls.all()) {
        if (!(await control.isVisible())) continue;
        const text = (await control.innerText()).trim().replace(/\s+/gu, " ");
        if (!text) continue;
        const role = await control.evaluate((el) =>
          el.tagName === "A" ? "link" : "button",
        );
        if (!(await control.and(page.getByRole(role, { name: text })).count()))
          problems.push(text);
      }
      assert.ok((await controls.count()) > 3);
      assert.deepEqual(problems, []);
    },
  );
}

// The inline anchor runs before hydration. A read from the parser or a
// mutation callback forces layout while the rest of the document streams.
for (const fallback of [false, true]) {
  test(
    "the first unfinished match is in view before hydration" +
      (fallback
        ? " without resize observation"
        : " without forcing the layout"),
    async (t) => {
      const page = await browser.newPage({
        viewport: { width: 390, height: 844 },
        isMobile: true,
      });
      t.after(() => page.close());
      await page.route(/\/_next\/static\/.*\.js(?:\?|$)/, (r) => r.abort());
      await page.addInitScript((fallback) => {
        window.probes = [];
        if (fallback) {
          window.ResizeObserver = undefined;
          return;
        }
        let measured = false;
        const Observer = window.ResizeObserver;
        window.ResizeObserver = class extends Observer {
          constructor(callback) {
            super((entries, observer) => {
              if (
                entries.some(
                  (e) =>
                    e.target.matches(".home-ticker") && e.contentRect.width,
                )
              )
                measured = true;
              callback(entries, observer);
            });
          }
        };
        for (const [proto, field] of [
          [Element.prototype, "clientWidth"],
          [HTMLElement.prototype, "offsetLeft"],
        ]) {
          const desc = Object.getOwnPropertyDescriptor(proto, field);
          Object.defineProperty(proto, field, {
            ...desc,
            get() {
              if (!measured && this.matches(".home-ticker, .home-ticker > *"))
                window.probes.push(field);
              return desc.get.call(this);
            },
          });
        }
      }, fallback);
      await page.goto(base.href);
      await page.waitForFunction(
        () =>
          Number.isFinite(
            document.querySelector(".home-ticker")?.__vegaTickerLeft,
          ),
        null,
        { timeout: 5000 },
      );
      const result = await page.evaluate(() => {
        const nav = document.querySelector(".home-ticker"),
          box = nav.getBoundingClientRect();
        const card = nav
          .querySelector("[data-ticker-anchor]")
          .getBoundingClientRect();
        return {
          shown: card.left >= box.left - 1 && card.right <= box.right + 1,
          probes: window.probes,
        };
      });
      assert.equal(result.shown, true);
      assert.deepEqual(result.probes, []);
    },
  );
}

// Optionally pass a second home URL served without the featured competition's
// table (the server timed out but the browser can still read /api/standings).
test("an expired table can be replaced without moving the shot chart on a phone", (t) =>
  stableChart(t, base.href, true));
if (process.argv[3])
  test("a missing table can be loaded without moving the shot chart on a phone", (t) =>
    stableChart(t, process.argv[3], false));

async function stableChart(t, home, expired) {
  const page = await browser.newPage({
    viewport: { width: 412, height: 823 },
    isMobile: true,
  });
  t.after(() => page.close());
  // An old copy can be served during revalidation. Hold just the updated
  // standings until the rest of the weekly match is ready.
  if (expired)
    await page.addInitScript(() => {
      const now = Date.now.bind(Date);
      Date.now = () => now() + 90000;
    });
  let release;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  t.after(release);
  const waiting = page.waitForRequest(/\/api\/standings\?/, { timeout: 8000 });
  await page.route(/\/api\/standings\?/, async (route) => {
    await gate;
    await route.continue();
  });
  await Promise.all([
    page.goto(home, { waitUntil: "domcontentloaded" }),
    waiting,
  ]);
  await page.waitForFunction(() =>
    document.querySelector(".home-motw")?.style.getPropertyValue("--home"),
  );
  const chartTop = () =>
    page.evaluate(async () => {
      await document.fonts.ready;
      await new Promise((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(resolve)),
      );
      return document
        .querySelector(".home-motw-content")
        .getBoundingClientRect().top;
    });
  const during = await chartTop();
  const positions = () =>
    [
      ...document.querySelectorAll(".home-score-team .home-match-side small"),
    ].filter((e) => e.textContent.trim()).length;
  assert.equal(
    await page.evaluate(positions),
    0,
    "unavailable ranks must not be visible",
  );
  release();
  await page.waitForFunction(
    () =>
      [
        ...document.querySelectorAll(".home-score-team .home-match-side small"),
      ].filter((e) => e.textContent.trim()).length === 2,
    null,
    { timeout: 6000 },
  );
  const after = await chartTop();
  assert.ok(
    Math.abs(after - during) <= 1,
    "shot chart moved from " + during + " to " + after,
  );
}
