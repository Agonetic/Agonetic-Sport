// PLAYWRIGHT_CORE=... node tests/e2e/historical-standings.e2e.mjs [site origin] [screenshots directory]
// Read the site as published. Compare every club against the independent season archives.
import assert from "node:assert/strict";
import { mkdir, readFile } from "node:fs/promises";
import { createRequire } from "node:module";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const [, , origin = "http://127.0.0.1:39837", dir] = process.argv;
const samples = JSON.parse(
  await readFile(
    new URL(
      "../../backend/api/test/fixtures/historical-ranks.json",
      import.meta.url,
    ),
    "utf8",
  ),
).filter((s) => s.league === "l_v0000260");
assert.ok(samples.length > 0);
if (dir) await mkdir(dir, { recursive: true });

const browser = await chromium.launch();
try {
  const english = await browser.newPage({ locale: "en-GB" });
  await english
    .context()
    .addCookies([{ name: "vega.lang", value: "en", url: origin }]);
  await english.goto(
    new URL("/matchs?id=m_v0816782&view=standings", origin).href,
  );
  await english.locator(".standings-table:visible").waitFor({ timeout: 15000 });
  assert.match(
    await english.locator(".match-standings-card").innerText(),
    /· Armenia\b/,
  );
  await english.close();
  // The neighbouring fixtures use the same common club names as the table.
  const strip = await browser.newPage({
    viewport: { width: 1280, height: 920 },
  });
  await strip.goto(
    new URL("/matchs?id=m_v0751214&view=standings", origin).href,
  );
  const tile = strip.locator('[data-match-tile="m_v0751220"]');
  await tile.waitFor({ state: "attached", timeout: 15000 });
  assert.match(await tile.innerText(), /BKMA/);
  assert.match(
    await tile.getAttribute("aria-label"),
    /Banaki Kentronakan Marzakan Akumb/,
  );
  await strip.close();
  // A truncated archive can still look like a perfect home-and-away season.
  // Intercept only the local browser's reads, never replace the public checks.
  if (new URL(origin).hostname === "127.0.0.1") {
    const { league, season, published } = samples[0];
    const page = await browser.newPage();
    await page.route("**/api/standings?**", (route) =>
      route.fulfill({ json: { source: "Vega", season, tables: [] } }),
    );
    let reduced = 0;
    await page.route("**/api/fixtures/season?**", async (route) => {
      const result = await route.fetch();
      const json = await result.json();
      const pairs = new Map();
      for (const m of json.data.matches) {
        if (m.status === "finished")
          pairs.set(m.home_team.id + "|" + m.away_team.id, m);
      }
      json.data.matches = [...pairs.values()];
      reduced = pairs.size;
      await route.fulfill({ json });
    });
    const target = new URL("/competitions", origin);
    target.search = new URLSearchParams({
      id: league,
      view: "classement",
      edition: season,
    });
    await page.goto(target.href);
    await page
      .locator(".standings-table:visible, .chart-empty:visible")
      .first()
      .waitFor({ timeout: 15000 });
    const count = published.regular.length;
    assert.equal(reduced, count * (count - 1));
    assert.equal(
      await page.locator(".standings-table:visible").count(),
      0,
      "an incomplete fallback must stay hidden",
    );
    await page.close();
  }
  for (const width of [390, 320, 1280]) {
    const page = await browser.newPage({
      locale: "fr-FR",
      viewport: { width, height: width < 600 ? 844 : 960 },
      colorScheme: width < 600 ? "light" : "dark",
    });
    await page
      .context()
      .addCookies([{ name: "vega.lang", value: "fr", url: origin }]);
    await page.addInitScript(() =>
      localStorage.setItem(
        "vega.consent.v1",
        JSON.stringify({ measurement: false, at: new Date().toISOString() }),
      ),
    );
    for (const { league, season, clubs, published } of samples) {
      const expected = published.regular.map(
        ([i, place, played, , , , , , points]) => [
          clubs[i][0],
          place,
          points,
          played,
        ],
      );
      const calendar = new URL("/api/fixtures/season", origin);
      calendar.search = new URLSearchParams({ league, season });
      const response = await page.request.get(calendar.href);
      assert.equal(response.status(), 200);
      const { matches } = (await response.json()).data;
      const game = matches.find((m) => m.status === "finished");
      assert.ok(game, season);
      const urls = [
        "/matchs?id=" + game.id + "&view=standings",
        "/competitions?id=" +
          league +
          "&view=classement&edition=" +
          encodeURIComponent(season),
      ];
      for (const path of urls) {
        const label = [
          path.split("?")[0].slice(1),
          season.slice(0, 4),
          width,
        ].join("-");
        await page.goto(new URL(path, origin).href);
        const table = page.locator(".standings-table:visible");
        await table
          .or(page.locator(".chart-empty:visible"))
          .first()
          .waitFor({ timeout: 15000 });
        if (dir)
          await page.screenshot({
            path: dir + "/" + label + ".png",
            fullPage: true,
          });
        assert.equal(await table.count(), 1, label + " " + path);
        const actual = await table
          .locator("tbody tr")
          .evaluateAll((rows) =>
            rows.map((row) => [
              new URL(
                row.querySelector(".standings-team").href,
              ).searchParams.get("id"),
              ...[0, 2, 3].map((n) => Number(row.cells[n].textContent)),
            ]),
          );
        const pointsVisible = await table
          .locator(".standings-points")
          .first()
          .evaluate(
            (cell) =>
              cell.getBoundingClientRect().right <=
              Math.min(
                innerWidth,
                cell.closest(".standings-scroll").getBoundingClientRect().right,
              ) +
                1,
          );
        assert.ok(
          pointsVisible,
          label + " points should be visible before scrolling",
        );
        assert.deepEqual(actual, expected, label);
        if (path.startsWith("/matchs"))
          assert.match(
            await page.locator(".match-standings-card").innerText(),
            /Arménie/,
            label,
          );
        const cut = await table
          .locator(".standings-team > span:last-child")
          .evaluateAll((names) =>
            names
              .filter((el) => el.scrollWidth > el.clientWidth + 1)
              .map((el) => el.textContent),
          );
        const broken = await table
          .locator(".standings-team > span:last-child")
          .evaluateAll((names) =>
            names
              .filter((el) => {
                const range = document.createRange();
                range.selectNodeContents(el);
                return range.getClientRects().length > 2;
              })
              .map((el) => el.textContent),
          );
        assert.deepEqual(
          broken,
          [],
          label + " club names broken across too many lines",
        );
        assert.deepEqual(cut, [], label + " truncated names");
        assert.equal(
          await page.evaluate(
            () => document.documentElement.scrollWidth > innerWidth,
          ),
          false,
          label,
        );
        console.log(label, game.id, actual.length, "ranks verified");
      }
    }
    await page.close();
  }
} finally {
  await browser.close();
}
