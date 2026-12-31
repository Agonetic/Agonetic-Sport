// PLAYWRIGHT_CORE=/path/to/playwright-core node tests/e2e/home-served-cards.e2e.mjs http://localhost:3000/
// Against a production build, on a week with league tables and season leaders. The title race and the season's
// tables come drawn in the document: the page's start must take them over, never blank them and draw them again.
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

const CARDS = [".home-race", ".home-season-scorers"];

for (const [name, options, slowdown] of [
  [
    "a phone",
    { viewport: { width: 412, height: 823 }, isMobile: true, hasTouch: true },
    4,
  ],
  ["a desktop", { viewport: { width: 1440, height: 900 } }, 1],
])
  test(`the served season cards stay in place while ${name} starts`, async (t) => {
    const context = await browser.newContext(options);
    t.after(() => context.close());
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const devtools = await context.newCDPSession(page);
    await devtools.send("Emulation.setCPUThrottlingRate", { rate: slowdown });
    await page.addInitScript((cards) => {
      window.served = {};
      window.blanked = [];
      new MutationObserver((changes) => {
        // A streamed card is first parsed in a hidden block, then moved to its place: it counts from there.
        for (const card of cards) {
          const node = document.querySelector(`.home-bento ${card}`);
          if (node && !node.closest("[hidden]")) window.served[card] ??= node;
          if (window.served[card] && !window.served[card].isConnected)
            if (!window.blanked.includes(card)) window.blanked.push(card);
        }
        for (const change of changes)
          for (const node of change.addedNodes)
            if (
              window.served[".home-race"] &&
              node.nodeType === 1 &&
              node.matches(".home-skeleton-race")
            )
              window.blanked.push("placeholder");
      }).observe(document, { childList: true, subtree: true });
    }, CARDS);
    await page.goto(home, { waitUntil: "networkidle" });

    // Both cards answer a gesture: their code did take them over.
    const league = page
      .locator(".home-race .home-tabs-scroll button[aria-pressed=false]")
      .first();
    const chosen = await league.getAttribute("data-league");
    await league.click();
    await page
      .locator(`.home-race button[data-league="${chosen}"][aria-pressed=true]`)
      .waitFor();
    const list = page
      .locator(".home-season-scorers .segmented-control button")
      .last();
    await list.click();
    await page
      .locator(
        ".home-season-scorers .segmented-control button:last-child[aria-pressed=true]",
      )
      .waitFor();

    const { served, blanked } = await page.evaluate(() => ({
      served: Object.keys(window.served),
      blanked: window.blanked,
    }));
    assert.deepEqual(served, CARDS, "need a week with both cards");
    assert.deepEqual(blanked, [], "a served card left the page");
    assert.deepEqual(errors, []);
  });

test("a phone starts without measuring the page it has just written", async (t) => {
  const context = await browser.newContext({
    viewport: { width: 412, height: 823 },
    isMobile: true,
    hasTouch: true,
  });
  t.after(() => context.close());
  const page = await context.newPage();
  const devtools = await context.newCDPSession(page);
  const events = [];
  devtools.on("Tracing.dataCollected", ({ value }) => events.push(...value));
  await devtools.send("Tracing.start", {
    transferMode: "ReportEvents",
    traceConfig: {
      includedCategories: [
        "devtools.timeline",
        "disabled-by-default-devtools.timeline",
        "disabled-by-default-devtools.timeline.stack",
      ],
    },
  });
  await page.goto(home, { waitUntil: "networkidle" });
  const lens = page.locator(".tabbar-lens");
  const current = page.locator(".tabbar-item[aria-current=page]");
  await page.waitForFunction(
    () => document.querySelector(".tabbar-lens")?.style.width,
  );
  const complete = new Promise((ok) =>
    devtools.once("Tracing.tracingComplete", ok),
  );
  await devtools.send("Tracing.end");
  await complete;

  // React takes the page over in its longest task: a size read there lays out the whole page once more.
  const tasks = events.filter((e) => e.name === "RunTask" && e.dur);
  const within = (task, e) =>
    e.pid === task.pid &&
    e.tid === task.tid &&
    e.ts >= task.ts &&
    e.ts <= task.ts + task.dur;
  const scripts = events.filter(
    (e) => e.name === "FunctionCall" && e.args.data?.url?.includes("/_next/"),
  );
  const start = tasks
    .filter((task) => scripts.some((e) => within(task, e)))
    .sort((a, b) => b.dur - a.dur)[0];
  assert.ok(start, "the start of the page is in the trace");
  const forced = events.filter(
    (e) =>
      e.name === "Layout" &&
      e.args.beginData?.stackTrace?.length &&
      within(start, e),
  );
  assert.deepEqual(
    forced.map((e) => e.args.beginData.stackTrace[0].url.split("/").pop()),
    [],
  );

  // The lens is on the current tab all the same.
  const [glass, tab] = await Promise.all([
    lens.evaluate((e) => [e.style.width, e.style.transform]),
    current.evaluate((e) => [e.offsetWidth, e.offsetLeft]),
  ]);
  assert.deepEqual(glass, [`${tab[0]}px`, `translateX(${tab[1]}px)`]);
});
