// PLAYWRIGHT_CORE=... node tests/e2e/home-delivery.e2e.mjs PHONE_URL DESKTOP_URL [BASE_PHONE_URL BASE_DESKTOP_URL]
// Use a production build on a week with standings and a featured result.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after } from "node:test";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const [, , phone, desktop = phone, basePhone, baseDesktop = basePhone] =
  process.argv;
if (!phone) throw new Error("Provide the URL of the production home page");
const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH,
});
after(() => browser.close());

for (const [name, url, options] of [
  [
    "phone",
    phone,
    { viewport: { width: 412, height: 823 }, isMobile: true, hasTouch: true },
  ],
  ["desktop", desktop, { viewport: { width: 1350, height: 940 } }],
]) {
  test(`cold home page on ${name} only loads route-specific assets when needed`, async (t) => {
    const page = await browser.newPage(options);
    t.after(() => page.close());
    // Measure the unmodified build in a separate cold context when supplied.
    // The beta with accounts and the assistant loads 65 scripts and 6 sheets.
    const base = name === "phone" ? basePhone : baseDesktop;
    let maxScripts = 65;
    let maxStyles = 5;
    if (base) {
      const control = await browser.newPage(options);
      t.after(() => control.close());
      let scripts = 0;
      let styles = 0;
      control.on("response", (response) => {
        if (!new URL(response.url()).pathname.includes("/_next/static/"))
          return;
        if (response.request().resourceType() === "script") scripts++;
        if (response.request().resourceType() === "stylesheet") styles++;
      });
      await control.goto(base, { waitUntil: "networkidle" });
      await control.locator(".home-season-scorers").waitFor();
      assert.ok(scripts && styles, "expected a production control");
      maxScripts = Math.min(maxScripts, scripts);
      maxStyles = Math.min(maxStyles, styles - 1);
      t.diagnostic(`control: ${scripts} scripts, ${styles} stylesheets`);
    }
    const files = [];
    let sheets = 0;
    const collect = (response) => {
      if (!new URL(response.url()).pathname.includes("/_next/static/")) return;
      if (response.request().resourceType() === "script")
        files.push(response.text());
      if (response.request().resourceType() === "stylesheet") sheets++;
    };
    page.on("response", collect);
    await page.goto(url, { waitUntil: "networkidle" });
    t.diagnostic(`home: ${files.length} scripts, ${sheets} stylesheets`);
    assert.ok(
      files.length <= maxScripts,
      `cold home loaded ${files.length} scripts`,
    );
    assert.ok(
      sheets > 0 && sheets <= maxStyles,
      `cold home loaded ${sheets} stylesheets`,
    );
    await page.locator(".home-season-scorers").waitFor();
    const tab = page
      .locator(".home-race button[data-league][aria-pressed=false]")
      .first();
    const league = await tab.getAttribute("data-league");
    await tab.click();
    await page
      .locator(`.home-race button[data-league="${league}"][aria-pressed=true]`)
      .waitFor();
    const card = page.locator("a.home-number");
    const color = await card.evaluate((node) => getComputedStyle(node).color);
    const styles = await page.evaluate(() => {
      const rules = Array.from(document.styleSheets)
        .filter(
          (sheet) =>
            !sheet.href || new URL(sheet.href).origin === location.origin,
        )
        .flatMap((sheet) => Array.from(sheet.cssRules, (rule) => rule.cssText))
        .join("\n");
      return {
        home: rules.includes(".home-bento"),
        scoreboard: rules.includes(".match-workspace"),
        lineups: rules.includes("_pitchSvg"),
        scouting: rules.includes("_stripTile"),
        matchBoard: rules.includes("_tile > header h3"),
        tips: rules.includes("_bubbleLine"),
      };
    });
    page.off("response", collect);
    const scripts = await Promise.all(files);
    assert.ok(scripts.length > 0, "expected a production build");
    const filters = scripts.some((script) =>
      script.includes("players-filter-body"),
    );
    const grade = page.locator(".home-potw-bar").first();
    await grade.focus();
    const tip = page.getByRole("tooltip");
    await tip.waitFor();
    assert.ok(
      await tip.evaluate((box) => {
        const rect = box.getBoundingClientRect();
        return (
          getComputedStyle(box).position === "fixed" &&
          rect.left >= 0 &&
          rect.right <= innerWidth &&
          box.innerText.trim().length > 0
        );
      }),
    );
    await grade.blur();
    await tip.waitFor({ state: "hidden" });
    await card.click();
    const scoreboard = page.locator(".scoreboard-main").first();
    await scoreboard.waitFor();
    assert.ok(
      await scoreboard.evaluate(
        (node) => node.closest(".match-workspace") && node.clientWidth > 0,
      ),
    );
    // The pointer otherwise stays over the link when history restores the scroll position.
    if (!options.hasTouch) await page.mouse.move(0, 0);
    await page.goBack();
    await card.waitFor();
    const returnedColor = await card.evaluate(
      (node) => getComputedStyle(node).color,
    );
    await page.goto(new URL("/joueurs/", url).href);
    const advanced = page.locator(".players-bar .advanced-toggle").first();
    await advanced.click();
    await page
      .locator(".players-bar .advanced-toggle[aria-expanded=true]")
      .first()
      .waitFor();
    await page
      .locator(".advanced-panel .advanced-position-field button[aria-pressed]")
      .first()
      .waitFor();
    assert.deepEqual(
      { ...styles, filters, returnedColor },
      {
        home: true,
        scoreboard: false,
        lineups: false,
        scouting: false,
        matchBoard: false,
        tips: true,
        filters: false,
        returnedColor: color,
      },
    );
  });
}
