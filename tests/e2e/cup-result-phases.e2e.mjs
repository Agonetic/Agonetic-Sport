// PLAYWRIGHT_CORE=… node tests/e2e/cup-result-phases.e2e.mjs ORIGIN
import { createRequire } from "node:module";
import assert from "node:assert/strict";

const origin = process.argv[2];
const browser = await createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
).chromium.launch();
const competition = "l_v0000240";
const edition = {
  season: "2023",
  name: "Coupe d’Afrique des nations 2023",
  matches: [
    ["2024-02-11", "Ivory Coast", "Nigeria", [2, 1]],
    [
      "2024-02-10",
      "South Africa",
      "DR Congo",
      [0, 0],
      { ft: [0, 0], p: [6, 5] },
    ],
    [
      "2024-02-07",
      "Nigeria",
      "South Africa",
      [1, 1],
      { ft: [1, 1], et: [1, 1], p: [4, 2] },
    ],
    ["2024-02-03", "Ivory Coast", "Mali", [2, 1], { ft: [1, 1], et: [2, 1] }],
    // A cached phase cannot replace the final result or turn a walkover into extra time.
    ["2024-01-30", "A", "B", [1, 1], { ft: [1, 1], et: [2, 1] }],
    ["2024-01-29", "C", "D", [3, 0], { ft: [0, 0], et: [3, 0] }, "awarded"],
  ].map(([date, home, away, score, periods, status = "finished"]) => ({
    key: `afcon:${date}|${home}|${away}`,
    date,
    home,
    away,
    homeId: home,
    awayId: away,
    score,
    periods,
    penalties: periods?.p,
    status,
  })),
};
try {
  // The results table and the fixture table can arrive at different times.
  // A canceled or scheduled record with old scores isn't another played leg.
  const table = await browser.newPage({
    locale: "fr",
    viewport: { width: 390, height: 900 },
  });
  const results = ["finished", "awarded", "canceled", "scheduled"].map(
    (status, i) => ({
      status,
      home: "Home " + status,
      away: "Away " + status,
      date: "2026-03-0" + (8 - i),
      ft_home: "2",
      ft_away: "1",
      extra_time: [2, 1],
      regulation: [0, 0],
      gw: "5",
    }),
  );
  const respond = (route, json) =>
    route.fulfill({
      json,
      headers: {
        "access-control-allow-origin": "*",
        "access-control-allow-headers": "*",
      },
    });
  await table.route("**/api/cup-index*", (route) =>
    respond(route, {
      competitions: [
        {
          folder: "GER_CUP_dfb-pokal",
          season: "2025/2026",
          competition_id: "l_v0000091",
          tables: { results: { rows: results.length }, fixtures: { rows: 0 } },
        },
      ],
    }),
  );
  await table.route("**/api/cups/edition?*", (route) =>
    respond(route, { results, fixtures: [] }),
  );
  await table.route("**/api/cup-table?*", (route) => respond(route, results));
  await table.goto(
    origin +
      "/competitions/?id=open-matchday%3AGER_CUP_dfb-pokal&edition=2025-2026&view=matchs",
  );
  const list = table.locator(".cup-match");
  await list
    .filter({ hasText: "Home finished" })
    .first()
    .waitFor({ timeout: 8000 });
  const shown = (await list.allInnerTexts()).map((s) => s.replace(/\s+/g, " "));
  assert.match(
    shown.find((s) => s.includes("Home finished")),
    /90′ 0 – 0/,
  );
  assert.match(
    shown.find((s) => s.includes("Home awarded")),
    /2 – 1/,
  );
  assert.doesNotMatch(shown.join(" "), /Home canceled|Home scheduled/);
  assert.equal(shown.filter((s) => s.includes("90′")).length, 1);
  await table.close();
  for (const width of [320, 1280]) {
    const page = await browser.newPage({
      viewport: { width, height: 900 },
      locale: "fr",
    });
    await page
      .context()
      .addCookies([{ name: "vega.lang", value: "fr", url: origin }]);
    const send = (route, json) =>
      route.fulfill({
        json,
        headers: {
          "access-control-allow-origin": "*",
          "access-control-allow-headers": "*",
        },
      });
    await page.route("**/api/cups/index*", (route) =>
      send(route, {
        cups: [
          {
            id: competition,
            key: "afcon",
            format: "results-v1",
            seasons: ["2023"],
          },
        ],
      }),
    );
    await page.route("**/api/cup-snapshot?*", (route) => send(route, edition));
    await page.route("**/api/cups/edition?*", (route) => send(route, edition));
    await page.goto(
      origin +
        "/competitions/?id=nations-results%3Aafcon&edition=2023&view=matchs",
    );
    const games = page.locator(".cup-match");
    await games.nth(3).waitFor({ state: "visible" });
    assert.equal(await games.count(), 6);
    const [regular, direct, both, extra, stale, awarded] = (
      await games.allInnerTexts()
    ).map((s) => s.toLowerCase().replace(/\s+/g, " "));
    assert.doesNotMatch(regular, /tirs au but|prolongation|90′/);
    assert.match(direct, /0 – 0.*tirs au but 6 – 5/);
    assert.doesNotMatch(direct, /prolongation|90′/);
    assert.match(both, /1 – 1.*prolongation.*tirs au but 4 – 2/);
    assert.match(extra, /2 – 1.*prolongation/);
    assert.doesNotMatch(extra, /tirs au but/);
    assert.match(both, /90′ 1\s*–\s*1/);
    assert.match(extra, /90′ 1\s*–\s*1/);
    assert.match(stale, /1 – 1/);
    assert.match(awarded, /3 – 0/);
    assert.doesNotMatch(stale + awarded, /prolongation|90′/);
    await page.evaluate(() => document.fonts.ready);
    const lines = await games
      .nth(2)
      .locator(".cup-match-notes")
      .first()
      .evaluate((note) => {
        const text = document.createTreeWalker(note, NodeFilter.SHOW_TEXT);
        for (let node; (node = text.nextNode());) {
          const score = /90′\s*1\s*–\s*1/.exec(node.data);
          if (!score) continue;
          const range = document.createRange();
          range.setStart(node, score.index);
          range.setEnd(node, score.index + score[0].length);
          return new Set([...range.getClientRects()].map((rect) => rect.top))
            .size;
        }
        return 0;
      });
    assert.equal(lines, 1, `90-minute score split at ${width}px`);
    console.log("International score and decision", width, "OK");
    await page.close();
  }
} finally {
  await browser.close();
}
