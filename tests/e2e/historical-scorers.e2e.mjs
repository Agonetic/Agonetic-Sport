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
  await check("m_v0817969", 1280, async (text, banner) => {
    assert.match(text, /Milan Pavkov\s*×2/);
    assert.match(text, /Igor Cvetojević\s+contre son camp/);
    assert.doesNotMatch(text, /′|incomplète|Seul le résultat/);
    const sides = await banner.locator(".ms-team").allInnerTexts();
    assert.match(sides[0], /Pavkov[\s\S]*Cvetojević/);
    assert.doesNotMatch(sides[1], /Pavkov|Cvetojević/);
    assert.equal(await page.locator("[data-event]").count(), 0);
  });
  const sheets = await page.request.get(
    new URL("/data/reviewed-score-sheets.json", origin).href,
  );
  assert.ok(sheets.ok());
  for (const sheet of Object.values((await sheets.json()).matches))
    assert.ok(!["l_v0000313", "l_v0000314"].includes(sheet.leagueId));
  await check("m_v0817568", 390, async (text) =>
    assert.match(text, /Seul le résultat/),
  );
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
