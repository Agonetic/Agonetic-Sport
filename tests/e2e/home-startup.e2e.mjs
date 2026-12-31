// Run with the same production build and week as home-first-display.e2e.mjs.
// Check a desktop before hydration, a slow mobile scroll and an account whose
// favourites differ from the server's cookie while the summary is in flight.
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

test("every opponent crest survives the first paint and the phone scroll", async (t) => {
  const desktop = await browser.newPage();
  // Let the inline streaming markers reveal the document, but block hydration.
  await desktop.route("**/*", (route) =>
    route.request().resourceType() === "script"
      ? route.abort()
      : route.continue(),
  );
  const phone = await browser.newPage({
    viewport: { width: 390, height: 823 },
    isMobile: true,
    hasTouch: true,
  });
  t.after(() => Promise.all([desktop.close(), phone.close()]));
  const urls = (page) =>
    page
      .locator(".home-potw-bar time img")
      .evaluateAll((xs) => xs.map((e) => e.src).filter(Boolean));
  await desktop.goto(home);
  const served = await urls(desktop);
  // Only matches already linked in the document have an opponent. Older
  // appearances acquire their links and crests together after a summary read.
  const linked = await desktop.locator("a.home-potw-bar").count();
  await phone.goto(home);
  const row = phone.locator(".home-potw-form");
  await row.scrollIntoViewIfNeeded();
  await phone.waitForFunction(() => {
    const images = [...document.querySelectorAll(".home-potw-bar time img")];
    return (
      images.length &&
      images.length === document.querySelectorAll(".home-potw-bar").length &&
      images.every((el) => el.complete && el.naturalWidth)
    );
  });
  const seen = await urls(phone);
  assert.ok(seen.length, "need a week with an opponent crest");
  assert.ok(linked > 0);
  assert.equal(
    served.length,
    linked,
    "a crest is missing before scripts start",
  );
  for (const src of served) assert.ok(seen.includes(src));
  for (const img of await desktop.locator(".home-potw-bar time img").all())
    assert.ok(await img.isVisible(), "crest is hidden before hydration");
});

test("a missing club country is read once the chosen home is ready", async (t) => {
  const page = await browser.newPage();
  t.after(() => page.close());
  const manifest = await (
    await page.request.get(new URL("/api/dashboard/manifest", home).href)
  ).json();
  const id = Object.keys(manifest.clubCountries)[0];
  assert.ok(id);
  await page.addInitScript((id) => {
    localStorage.setItem(
      "orion.preferences.v1",
      JSON.stringify({
        focus: "all",
        favoriteLeagueIds: [],
        onboardingComplete: true,
      }),
    );
    localStorage.setItem(
      "statarena.research.v1",
      JSON.stringify({
        version: 1,
        lists: [{ id: "main", name: "Main", entries: [{ kind: "clubs", id }] }],
        activeList: "main",
      }),
    );
  }, id);
  const pending = Promise.withResolvers();
  let requests = 0;
  const full = Promise.withResolvers();
  await page.route(/\/api\/dashboard\/manifest(?:\?|$)/, async (route) => {
    requests++;
    await route.fulfill({ json: manifest });
    full.resolve();
  });
  const summary = page.waitForRequest(/\/api\/read\/home\?/);
  await page.route(/\/api\/read\/home\?/, async (route) => {
    await pending.promise;
    await route.fulfill({
      json: {
        meta: { generation: manifest.publicationVersion },
        data: { results: [], tables: [] },
      },
    });
  });
  await page.goto(home, { waitUntil: "domcontentloaded" });
  await summary;
  await page.locator("[data-page-loading]").first().waitFor();
  // Cross two idle periods, giving the page a chance to start its optional read.
  await page.evaluate(async () => {
    for (let i = 0; i < 2; i++)
      await new Promise((resolve) =>
        requestIdleCallback(resolve, { timeout: 2500 }),
      );
  });
  const early = requests;
  pending.resolve();
  await page
    .locator("[data-page-loading]")
    .first()
    .waitFor({ state: "hidden" });
  await Promise.race([
    full.promise,
    page.waitForEvent("close", { timeout: 7000 }),
  ]);
  assert.equal(early, 0, "manifest read while the home is still loading");
  assert.equal(requests, 1, "one full manifest for the selected club");
});

test("the largest crests join the two score requests, with no second download", async (t) => {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  t.after(() => page.close());
  // DevTools reports memory-cache hits as requests too. Count transfers,
  // including revalidations, rather than toolbar, image and canvas consumers.
  const network = await page.context().newCDPSession(page);
  await network.send("Network.enable");
  const urls = new Map(),
    downloads = [];
  network.on("Network.requestWillBeSent", ({ requestId, request }) =>
    urls.set(requestId, request.url),
  );
  network.on("Network.loadingFinished", ({ requestId, encodedDataLength }) => {
    if (encodedDataLength) downloads.push(urls.get(requestId));
  });
  await page.goto(home);
  await page.waitForFunction(() =>
    document.querySelector(".home-motw")?.style.getPropertyValue("--home"),
  );
  const large = await page
    .locator(".score-band .score-marks img")
    .evaluateAll((imgs) =>
      imgs.map((img) => [img.src, img.loading, img.fetchPriority]),
    );
  const small = await page
    .locator(".score-band .home-score-team img")
    .evaluateAll((imgs) => imgs.map((img) => img.src));
  assert.equal(large.length, 2);
  assert.deepEqual(
    large.map(([src]) => src),
    small,
  );
  for (const [src, loading, priority] of large) {
    assert.equal(downloads.filter((url) => url === src).length, 1);
    assert.deepEqual([loading, priority], ["eager", "high"]);
  }
});

test("inverting a filter's colours does not pass through unreadable grey", async (t) => {
  const page = await browser.newPage();
  t.after(() => page.close());
  await page.goto(home);
  await page.evaluate(() => {
    window.crossings = [];
    document.addEventListener("transitionrun", (e) => {
      if (
        e.target.matches(".home-settings-segment, .segmented-control button") &&
        ["background-color", "color"].includes(e.propertyName)
      )
        window.crossings.push(e.target.textContent.trim());
    });
  });
  await page.locator(".home-settings-segment").first().press("Enter");
  await page.locator(".home-settings-panel").waitFor();
  await page.keyboard.press("Escape");
  const button = page
    .locator(".home-season-scorers .segmented-control button")
    .last();
  await button.press("Enter");
  await page.waitForFunction(() =>
    document.querySelector(
      ".home-season-scorers .segmented-control button:last-child[aria-pressed=true]",
    ),
  );
  await page.evaluate(
    () =>
      new Promise((ok) =>
        requestAnimationFrame(() => requestAnimationFrame(() => ok(true))),
      ),
  );
  assert.deepEqual(await page.evaluate(() => window.crossings), []);
});
