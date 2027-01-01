// Exercise the match as opened by a visitor, including the page title and
// the link to the club, which may have a different identity today.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const [, , origin, out] = process.argv;
await mkdir(out, { recursive: true });
const browser = await chromium.launch();
const errors = [],
  proof = [];
try {
  const page = await browser.newPage({ locale: "fr-FR" });
  page.on("pageerror", (e) => errors.push(e.message));
  async function check(id, width, test) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(new URL("/matchs?id=" + id, origin).href, {
      waitUntil: "networkidle",
    });
    if (await page.locator(".consent button").last().isVisible())
      await page.locator(".consent button").last().click();
    const banner = page.locator(".ms-banner");
    await banner.locator(".ms-score").waitFor();
    const text = await banner.innerText();
    proof.push({ id, text, title: await page.title() });
    try {
      await test(text, banner);
    } catch (error) {
      errors.push(id + " " + error.message.slice(0, 240));
    }
  }
  await check("m_v0817578", 390, async (text, banner) => {
    assert.match(text, /Boris Cmiljanić/);
    assert.match(text, /Liste des buteurs incomplète/);
    assert.doesNotMatch(text, /′|×|Seul le résultat/);
    assert.equal(await page.locator("[data-event]").count(), 0);
    assert.deepEqual(
      (await banner.locator(".ms-mobile-scorers small").allInnerTexts()).map(
        (v) => v.trim(),
      ),
      ["", "Boris Cmiljanić"],
    );
  });
  await check("m_v0817716", 1280, async (text, banner) => {
    assert.match(text, /Garbhan Coughlan\s*×3/);
    assert.match(text, /Timothy O'Farrell\s+contre son camp/);
    assert.doesNotMatch(text, /′|incomplète|Seul le résultat/);
    const sides = await banner.locator(".ms-team").allInnerTexts();
    assert.doesNotMatch(sides[0], /Coughlan|Farrell/);
    assert.match(sides[1], /Coughlan[\s\S]*Farrell/);
    assert.equal(await page.locator("[data-event]").count(), 0);
  });
  for (const [id, score, side] of [
    ["m_v0817704", "3–2", 0],
    ["m_v0818423", null, 1],
    ["m_v0818927", null, 0],
  ]) {
    await check(id, 1280, async (text, banner) => {
      if (score) assert.ok(text.includes(score));
      assert.match(text, /Seul le résultat/);
      assert.match(text, /Christchurch United/);
      assert.doesNotMatch(text, /South Island/);
      assert.match(await page.title(), /Christchurch United/);
      assert.match(
        await banner.locator(".ms-team").nth(side).getAttribute("href"),
        /id=t_v0015410/,
      );
      await page
        .getByRole("tab", { name: "Classement", exact: true })
        .first()
        .click();
      const tables = page.locator(".match-standings-card");
      await tables.locator("tbody tr").first().waitFor({ timeout: 10000 });
      assert.doesNotMatch(await tables.innerText(), /South Island/);
      // Only the South Central Series is in the 2021 national table.
      if (id !== "m_v0817704")
        assert.match(await tables.innerText(), /Christchurch/);
    });
  }
  await page.goto(
    new URL("/competitions?id=l_v0000314&view=classement&edition=2022", origin)
      .href,
    { waitUntil: "networkidle" },
  );
  const historical = page.locator(".standings-team", {
    hasText: "Christchurch United",
  });
  await page.locator(".standings-team").first().waitFor();
  if (
    (await historical.count()) !== 1 ||
    !(await historical.first().getAttribute("href")).includes("id=t_v0015410")
  )
    errors.push("The 2022 competition table must link to Christchurch United");
  await check("m_v0817568", 390, async (text) =>
    assert.match(text, /Seul le résultat/),
  );
  // The calendar and the scoreboard must link to the same current profile.
  await page.goto(
    new URL(
      "/matchs?season=2022%2F2023&day=2022-11-05&focus=all&league=l_v0000314",
      origin,
    ).href,
    { waitUntil: "networkidle" },
  );
  const link = page
    .locator('.calendar-club-link[title="Christchurch United FC"]')
    .first();
  if (
    !(await link.count()) ||
    !(await link.getAttribute("href")).includes("id=t_v0015410")
  )
    errors.push("The calendar must link to Christchurch United");
  // A stale or damaged extract must never attribute a goal to a placeholder
  // or put more goals on either side than appear in the official result.
  let invalid;
  await page.route("**/data/reviewed-score-sheets.json", async (route) => {
    const file = await (await route.fetch()).json();
    invalid(file.matches.m_v0817578);
    await route.fulfill({ json: file });
  });
  for (const change of [
    (sheet) => {
      sheet.goals[0].name = "TBD";
    },
    (sheet) => {
      sheet.goals[0].side = "home";
    },
    (sheet) => {
      delete sheet.partialGoals;
    },
  ]) {
    invalid = change;
    await check("m_v0817578", 390, async (text) =>
      assert.match(text, /Seul le résultat/),
    );
  }
  await writeFile(
    join(out, "result.json"),
    JSON.stringify({ proof, errors }, null, 2),
  );
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
