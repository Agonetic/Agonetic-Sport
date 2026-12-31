// On a kept home, the match can start and the screen can rotate before the application loads.
// Run with a full week and with a short strip (three results, one kickoff).
// Also replay a match already in progress on the server, with no score in the HTML yet.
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

test("a narrower screen still shows the upcoming fixture when the page takes over", async (t) => {
  const page = await browser.newPage({
    viewport: { width: 1280, height: 900 },
  });
  let release;
  const scripts = new Promise((ok) => {
    release = ok;
  });
  t.after(() => {
    release();
    return page.close();
  });
  await page.route("**/*.js*", async (route) => {
    await scripts;
    return route.continue();
  });
  const loaded = page.goto(home);
  await page.waitForFunction(() =>
    Number.isFinite(document.querySelector(".home-ticker")?.__vegaTickerLeft),
  );
  await page.setViewportSize({ width: 390, height: 844 });
  release();
  await loaded;
  await page.locator(".home-ticker[data-watch]").waitFor();
  await page.evaluate(() => document.fonts.ready);
  const position = await page.evaluate(() => {
    const strip = document
      .querySelector(".home-ticker")
      .getBoundingClientRect();
    const card = document
      .querySelector("[data-ticker-anchor]")
      .getBoundingClientRect();
    return { start: card.left - strip.left, end: strip.right - card.right };
  });
  assert.ok(
    position.start >= -1 && position.end >= -1,
    JSON.stringify(position),
  );
});

for (const status of ["in_play", "finished"]) {
  test(`spoken and visible fixture labels agree before hydration (${status})`, async (t) => {
    const page = await browser.newPage({
      viewport: { width: 390, height: 844 },
    });
    t.after(() => page.close());
    const html = await (await page.request.get(home)).text();
    const kickoff = Number(html.match(/\[(\d{13})(?:,\d{13})*\],null,/)?.[1]);
    const id = html.match(
      /data-ticker-anchor=""[\s\S]*?data-live-first="([^"]+)"/,
    )?.[1];
    assert.ok(kickoff && id, "the week needs one upcoming or live fixture");
    const now = new Date(kickoff + 90_000);
    await page.clock.setFixedTime(now);
    await page.route("**/*.js*", (route) => route.abort());
    await page.route("**/live/config", (r) =>
      r.fulfill({ json: { enabled: true } }),
    );
    await page.route("**/live/scores", (r) =>
      r.fulfill({
        json: {
          matches: {
            [id]: {
              status,
              kickoffAt: new Date(kickoff).toISOString(),
              freshAt: now.toISOString(),
              score: { home: 1, away: 0 },
            },
          },
        },
      }),
    );
    await page.goto(home);
    const link = page.locator("[data-ticker-anchor] .home-tick-top");
    const scores = page.locator("[data-ticker-anchor] .home-tick-team [data-live-first]:not([hidden])");
    await scores.first().waitFor({ timeout: 5000 });
    const spoken = (await link.ariaSnapshot()).split("\n")[0];
    assert.ok(!spoken.includes("%"), spoken);
    const current = link.locator("[data-live-first]:not([hidden])");
    await current.waitFor({ timeout: 5000 });
    const text = await current.evaluate((label) => {
      const shown = label.cloneNode(true);
      for (const extra of shown.querySelectorAll(".sr-only")) extra.remove();
      return shown.textContent.trim();
    });
    assert.ok(text);
    assert.equal(await link.locator(".home-tick-draw:visible").count(), 0);
    const accessible = (await link.ariaSnapshot()).split("\n")[0];
    assert.ok(
      accessible.toLowerCase().includes(text.toLowerCase()),
      accessible,
    );
    assert.ok(!accessible.includes("%"), accessible);
  });
}

test("the strip follows a later rotation until the visitor scrolls it", async (t) => {
  const page = await browser.newPage({
    viewport: { width: 1280, height: 900 },
  });
  t.after(() => page.close());
  // Live scores can keep polling. Wait for the strip's observer and the fonts instead.
  await page.goto(home);
  await page.locator(".home-ticker[data-watch]").waitFor();
  await page.evaluate(() => document.fonts.ready);
  const resize = async (width) => {
    await page.setViewportSize({ width, height: 844 });
    await page.evaluate(
      () =>
        new Promise((done) =>
          requestAnimationFrame(() => requestAnimationFrame(done)),
        ),
    );
  };
  await resize(390);
  const strip = page.locator(".home-ticker");
  const fits = await strip.evaluate((nav) => {
    const card = nav
      .querySelector("[data-ticker-anchor]")
      .getBoundingClientRect();
    const bounds = nav.getBoundingClientRect();
    return card.left >= bounds.left - 1 && card.right <= bounds.right + 1;
  });
  assert.equal(fits, true, "the upcoming match is still fully visible");
  // When every card fits, the browser resets the offset to zero on its
  // own. Coming back to a phone should still reveal the kickoff.
  await resize(1280);
  await resize(390);
  assert.equal(await strip.evaluate((nav) => {
    const card = nav.querySelector("[data-ticker-anchor]").getBoundingClientRect();
    const bounds = nav.getBoundingClientRect();
    return card.left >= bounds.left - 1 && card.right <= bounds.right + 1;
  }), true, "the next kickoff survived a second rotation");
  await strip.evaluate((nav) => nav.scrollTo({ left: 0, behavior: "instant" }));
  await resize(600);
  assert.equal(
    await strip.evaluate((nav) => nav.scrollLeft),
    0,
    "the visitor owns the position after a scroll",
  );
  await resize(1280);
  await resize(390);
  assert.equal(
    await strip.evaluate((nav) => nav.scrollLeft),
    0,
    "returning from a width that fits every card respects a previous manual scroll",
  );
});
