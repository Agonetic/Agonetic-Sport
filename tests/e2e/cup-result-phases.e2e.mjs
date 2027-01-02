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
  ].map(([date, home, away, score, periods]) => ({
    key: `afcon:${date}|${home}|${away}`,
    date,
    home,
    away,
    homeId: home,
    awayId: away,
    score,
    periods,
    penalties: periods?.p,
    status: "finished",
  })),
};
try {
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
    assert.equal(await games.count(), 4);
    const [regular, direct, both, extra] = (await games.allInnerTexts()).map(
      (s) => s.toLowerCase().replace(/\s+/g, " "),
    );
    assert.doesNotMatch(regular, /tirs au but|prolongation|90′/);
    assert.match(direct, /0 – 0.*tirs au but 6 – 5/);
    assert.doesNotMatch(direct, /prolongation|90′/);
    assert.match(both, /1 – 1.*prolongation.*tirs au but 4 – 2/);
    assert.match(extra, /2 – 1.*prolongation/);
    assert.doesNotMatch(extra, /tirs au but/);
    assert.match(both, /90′ 1\s*–\s*1/);
    assert.match(extra, /90′ 1\s*–\s*1/);
    console.log("International score and decision", width, "OK");
    await page.close();
  }
} finally {
  await browser.close();
}
