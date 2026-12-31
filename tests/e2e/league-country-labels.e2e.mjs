// PLAYWRIGHT_CORE=... node tests/e2e/league-country-labels.e2e.mjs [local origin]
// Historical domestic fixtures whose archive had no country in the directory.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const origin = new URL(process.argv[2] || "http://127.0.0.1:39837");
assert.equal(origin.hostname, "127.0.0.1");
const fixtures = [
  ["m_v0816782", "Arménie", "Armenia"],
  ["m_v0751994", "Azerbaïdjan", "Azerbaijan"],
  ["m_v0754181", "Bosnie-Herzégovine", "Bosnia & Herzegovina"],
  ["m_v0755284", "Maroc", "Morocco"],
  ["m_v0816803", "Bulgarie", "Bulgaria"],
  ["m_v0765021", "Chypre", "Cyprus"],
  ["m_v0770793", "Gibraltar", "Gibraltar"],
  ["m_v0774729", "Kazakhstan", "Kazakhstan"],
  ["m_v0775459", "Kosovo", "Kosovo"],
  ["m_v0779403", "Macédoine du Nord", "North Macedonia"],
  ["m_v0781233", "Malte", "Malta"],
  ["m_v0784005", "Nouvelle-Zélande", "New Zealand"],
  ["m_v0797035", "Tunisie", "Tunisia"],
  // Comparisons with existing provider codes in domestic competition records.
  ["m_v0782433", "Hongrie", "Hungary"],
  ["m_v0748269", "Suède", "Sweden"],
  ["m_v0792303", "Slovénie", "Slovenia"],
  ["m_v0801826", "Angleterre", "England"],
];

for (const lang of ["fr", "en"]) {
  test(`Domestic league in the match standings title (${lang})`, async (t) => {
    const browser = await chromium.launch();
    t.after(() => browser.close());
    const page = await browser.newPage({
      locale: lang,
      viewport:
        lang === "fr"
          ? { width: 390, height: 844 }
          : { width: 1280, height: 900 },
    });
    await page
      .context()
      .addCookies([{ name: "vega.lang", value: lang, url: origin.href }]);
    for (const [id, fr, en] of fixtures) {
      await t.test(id, async () => {
        await page.goto(
          new URL(`/matchs?id=${id}&view=standings`, origin).href,
          { waitUntil: "domcontentloaded" },
        );
        const card = page.locator(".match-standings-card:visible").first();
        await card
          .locator(".chart-empty,.standings-table,.sb-table")
          .first()
          .waitFor({ timeout: 20000 });
        const title = (await card.innerText()).split("\n")[0].trim();
        assert.equal(title.split(" · ").at(-1), lang === "fr" ? fr : en, title);
      });
    }
  });
}

test("The home filter names a single domestic league in the selected language", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({
    locale: "en",
    viewport: { width: 1440, height: 940 },
  });
  await page
    .context()
    .addCookies([{ name: "vega.lang", value: "en", url: origin.href }]);
  await page.addInitScript(() =>
    localStorage.setItem(
      "orion.preferences.v1",
      JSON.stringify({
        focus: "all",
        favoriteLeagueIds: ["l_v0000268"],
        onboardingComplete: true,
      }),
    ),
  );
  await page.goto(origin.href, { waitUntil: "domcontentloaded" });
  const button = page
    .locator('.home-settings-segment[data-key="competitions"]:visible')
    .filter({ hasText: "Botola" })
    .first();
  await button.waitFor({ timeout: 15000 });
  assert.equal((await button.innerText()).trim(), "Botola Pro · Morocco");
});

// The same menu also lists domestic cups without a country in the archive.
test("Archived domestic cups and international competitions in the home picker", async (t) => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({
    locale: "fr",
    viewport: { width: 390, height: 844 },
  });
  await page
    .context()
    .addCookies([{ name: "vega.lang", value: "fr", url: origin.href }]);
  await page.addInitScript(() => {
    localStorage.setItem(
      "orion.preferences.v1",
      JSON.stringify({
        focus: "all",
        favoriteLeagueIds: ["l_v0000268"],
        onboardingComplete: true,
      }),
    );
    localStorage.setItem(
      "vega.consent.v1",
      JSON.stringify({ measurement: false, at: new Date().toISOString() }),
    );
  });
  await page.goto(origin.href, { waitUntil: "domcontentloaded" });
  await page
    .locator('.home-settings-segment[data-key="competitions"]:visible')
    .filter({ hasText: "Botola" })
    .first()
    .click();
  // Off-screen tiles are skipped by content-visibility until they enter view.
  for (const [id, label] of [
    ["l_v0000180", "France"],
    ["l_v0000305", "Angleterre"],
    ["l_v0000326", "Espagne"],
    ["l_v0000311", "Maroc"],
    ["l_v0000313", "Nouvelle-Zélande"],
    ["l_v0000306", "International"],
  ]) {
    await t.test(id, async () => {
      const tile = page
        .locator(`.home-settings-tile[data-league="${id}"]`)
        .first();
      await tile.scrollIntoViewIfNeeded();
      assert.equal(await tile.locator("small").textContent(), label);
    });
  }
});
