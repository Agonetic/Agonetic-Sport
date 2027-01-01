// Real match shell and grouped HTTP response. A score at the break is useful
// even when neither action times nor lineups were supplied. No invented 0–0.
import { createRequire } from "node:module";
import assert from "node:assert/strict";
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
  const page = await browser.newPage({
    locale: "fr-FR",
    viewport: { width: 390, height: 900 },
  });
  page.on("pageerror", (e) => errors.push(e.message));
  const mid = "m_v0818564";
  const path = "/api/matches/" + mid;
  let half = [0, 0];
  let responses = 0;
  await page.route("**" + path + "/**", async (route) => {
    const name = new URL(route.request().url()).pathname;
    if (![path + "/summary", path + "/page"].includes(name))
      return route.continue();
    const response = await route.fetch();
    const json = await response.json();
    const match = (json.data.parts?.[path + "/summary"].body ?? json).data
      .match;
    if (half) match.halfTime = half;
    else delete match.halfTime;
    ++responses;
    await route.fulfill({ response, json });
  });
  for (const [width, value] of [
    [390, [0, 0]],
    [1280, [0, 1]],
    [390, null],
  ]) {
    half = value;
    await page.setViewportSize({ width, height: 900 });
    const prev = responses;
    await page.goto(new URL("/matchs?id=" + mid + "&v=1", origin).href, {
      waitUntil: "networkidle",
      timeout: 90000,
    });
    if (await page.locator(".consent button").last().isVisible())
      await page.locator(".consent button").last().click();
    await page.locator(".ms-score").waitFor({ timeout: 15000 });
    assert.ok(
      responses > prev,
      "the browser consumed the tested match response",
    );
    const text = await page.locator(".ms-score").innerText();
    const notice = await page.locator(".ms-coverage").innerText();
    proof.push({ width, value, text, notice });
    if (value && notice.startsWith("Seul le résultat"))
      errors.push("Result-only notice despite an interval score");
    if (!value && !notice.startsWith("Seul le résultat"))
      errors.push("Missing result-only notice");
    await page.screenshot({
      path: join(out, "match-" + width + "-" + String(!!value) + ".png"),
    });
    if (value) {
      if (!text.includes(value.join("–")))
        errors.push("Missing half time " + value.join("–"));
    } else if (await page.locator(".ms-ht").count())
      errors.push("Invented interval");
  }
  await page.goto(new URL("/conditions-utilisation#sources", origin).href, {
    waitUntil: "networkidle",
  });
  const link = page.locator('a[href="/data/league-goals-credits.txt"]');
  if (!(await link.isVisible())) errors.push("missing archive credits");
  else {
    const response = await page.request.get(
      new URL("/data/league-goals-credits.txt", origin).href,
    );
    assert.ok(response.ok());
    const credits = await response.text();
    for (const part of [
      "CC BY-SA 4.0",
      "https://creativecommons.org/licenses/by-sa/4.0/",
      "https://en.wikipedia.org/w/index.php?oldid=",
      "Wikipedia",
    ])
      assert.ok(credits.includes(part));
  }
  assert.deepEqual(errors, []);
} finally {
  await writeFile(
    join(out, "evidence.json"),
    JSON.stringify({ proof, errors }, null, 2),
  );
  await browser.close();
}
