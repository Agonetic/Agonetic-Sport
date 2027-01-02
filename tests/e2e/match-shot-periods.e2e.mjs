// Rosario Central – River Plate went to extra time and a shootout.
// PLAYWRIGHT_CORE=... node tests/e2e/match-shot-periods.e2e.mjs ORIGIN [chromium|webkit] [fr|en|...]
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const [, , origin, engine = "chromium", lang = "fr"] = process.argv;
const engines = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);

// A browser can scroll a clipped control into view automatically on click.
// Check every label before clicking, including the last period and both clubs.
async function checkGroup(group, count) {
  const buttons = group.getByRole("button");
  assert.equal(await buttons.count(), count);
  const phone = group.page().viewportSize().width <= 640;
  const { clipped, tall } = await group.evaluate((track, phone) => {
    const bounds = track.getBoundingClientRect();
    const errors = [];
    let tall = 0;
    for (const button of track.querySelectorAll("button")) {
      if (phone && button.clientHeight >= 40) tall++;
      const box = button.getBoundingClientRect();
      const range = document.createRange();
      range.selectNodeContents(button);
      const text = range.getBoundingClientRect();
      if (
        !box.width ||
        !text.width ||
        box.left < Math.max(0, bounds.left) - 1 ||
        box.right > Math.min(innerWidth, bounds.right) + 1 ||
        text.left < box.left - 1 ||
        text.right > box.right + 1 ||
        text.top < box.top - 1 ||
        text.bottom > box.bottom + 1
      )
        errors.push(button.textContent);
    }
    return { clipped: errors, tall };
  }, phone);
  assert.deepEqual(clipped, [], "shot filters must be fully visible");
  if (phone) assert.equal(tall, count, "phone targets");
  return buttons;
}

const browser = await engines[engine].launch();
try {
  for (const width of [390, 320, 768, 1440]) {
    const page = await browser.newPage({
      locale: lang,
      viewport: { width, height: 844 },
      isMobile: width <= 640,
      hasTouch: width <= 640,
    });
    await page
      .context()
      .addCookies([{ name: "vega.lang", value: lang, url: origin }]);
    await page.addInitScript(() =>
      localStorage.setItem(
        "vega.consent.v1",
        JSON.stringify({ measurement: false, at: new Date().toISOString() }),
      ),
    );
    await page.goto(new URL("/matchs?id=m_26dxbr", origin).href);
    const card = page.locator(".match-shots-card");
    await card.locator("[data-kick]").nth(8).waitFor();
    await page.evaluate(() => document.fonts.ready);
    const periods = await checkGroup(
      card.locator(".card-actions [role=group]"),
      5,
    );
    for (const [index, shots] of [32, 16, 8, 8, 9].entries()) {
      const choice = periods.nth(index);
      await choice.click();
      assert.equal(await choice.getAttribute("aria-pressed"), "true");
      assert.equal(await card.locator(".shot-point").count(), shots);
    }
    const teams = await checkGroup(
      card.locator(".match-shot-shootout-head [role=group]"),
      3,
    );
    for (const [index, side] of [
      [1, "home"],
      [2, "away"],
    ]) {
      await teams.nth(index).click();
      assert.equal(
        await card.locator("[data-kick]").count(),
        index === 1 ? 4 : 5,
      );
      assert.equal(
        await card.locator(`[data-kick]:not([data-side="${side}"])`).count(),
        0,
      );
    }
    await teams.first().click();
    assert.equal(await card.locator("[data-kick]").count(), 9);
    await periods.first().click();
    assert.equal(
      await card.locator(".match-shot-pitch .shot-point").count(),
      32,
    );
    console.log(`ok ${engine} ${lang} ${width}px`);
    await page.close();
  }
} finally {
  await browser.close();
}
