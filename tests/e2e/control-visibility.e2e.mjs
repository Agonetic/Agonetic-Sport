// Offline: PLAYWRIGHT_CORE=... CHROME_PATH=... node --test tests/e2e/control-visibility.e2e.mjs
import test, { after, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { compile, React, renderToStaticMarkup } from "../support/render-component.mjs";

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || "playwright-core");
const css = ["brand-tokens", "theme", "styles", "analysis", "phone", "navigation", "app-shell",
  "phone-density", "filter-bar", "skeletons", "account", "fantasy-club", "player-performance", "reports"]
  .map(sheet => readFileSync(new URL("../../dashboard/frontend/src/" + sheet + ".css", import.meta.url), "utf8"))
  .join("\n");

let browser, page;
before(async () => {
  browser = await chromium.launch({ executablePath: process.env.CHROME_PATH });
  page = await browser.newPage({ offline: true });
});
after(() => browser?.close());

async function render(theme, body, width = 1280) {
  await page.setViewportSize({ width, height: 900 });
  await page.mouse.move(1, 899);
  await page.setContent(`<!doctype html><html data-theme="${theme}"><style>${css}
    * {transition:none!important}</style><main class="workspace">${body}</main></html>`);
}

const colors = locator => locator.evaluate(el => [getComputedStyle(el).color, getComputedStyle(el).backgroundColor]);
async function contrast(locator) {
  const luminance = (rgb) => {
    const [r, g, b] = rgb.match(/\d+/g).map(v => v / 255).map(v => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const pair = await colors(locator);
  const [a, b] = pair.map(luminance);
  assert.ok((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05) >= 4.5, pair.join(" on "));
}

for (const theme of ["light", "dark"]) {
  test(theme + " filter hover preserves selected and disabled states", async () => {
    await render(theme, `<div class="select-pill-options">
      <button class="select-pill-option" aria-pressed="false">Other</button>
      <button class="select-pill-option" disabled>Disabled</button>
      <button class="select-pill-option" aria-pressed="true">Current</button></div>`);
    for (const button of await page.locator("button").all()) {
      const idle = await colors(button);
      await button.hover();
      if (await button.getAttribute("aria-pressed") === "false") assert.notDeepEqual(await colors(button), idle);
      else assert.deepEqual(await colors(button), idle);
    }
  });

  test(theme + " fantasy actions stay readable under the pointer", async () => {
    await render(theme, `<div class="fc-root">
      <button class="fc-btn fc-btn--accent">Refresh</button>
      <a class="fc-btn fc-btn--accent" href="#connect">Connect</a></div>
      <div class="account"><div class="fs-root fs-import"><div class="fs-drag">
      <a class="fs-bm" draggable="true" href="#import">Import</a></div></div></div>`);
    const actions = await page.locator(".fc-btn, .fs-bm").all();
    const idle = await Promise.all(actions.map(colors));
    const hovered = [];
    for (const action of actions) {
      await action.hover();
      hovered.push(await colors(action));
    }
    assert.deepEqual(hovered, idle);
  });

  test(theme + " planner countdown follows selection without changing other warnings", async () => {
    const badge = '<span class="fc-pill fc-pill--mono" data-tone="warn">8h</span>';
    await render(theme, `<div class="fc-root"><div class="fc-tabs">
      <button class="fc-tab" aria-selected="false">Planner${badge}</button></div>${badge}</div>`);
    const tab = page.locator(".fc-tab");
    const countdown = tab.locator(".fc-pill");
    const warning = await colors(page.locator(".fc-root > .fc-pill"));
    assert.deepEqual(await colors(countdown), warning);
    await tab.evaluate(el => el.setAttribute("aria-selected", "true"));
    assert.equal((await colors(countdown))[0], (await colors(tab))[0]);
    assert.notEqual((await colors(countdown))[1], warning[1]);
    await contrast(tab);
  });

  test(theme + " small fantasy labels and player dialog actions contrast with their accent", async () => {
    await render(theme, `<span class="fantasy-badge" data-captain="true">C</span>
      <span class="fantasy-marker-pill">VC</span>
      <button class="fantasy-filter-pill" aria-pressed="true">All</button>
      <div class="player-performance"><a class="button button-primary" href="#profile">Profile</a></div>`);
    for (const label of await page.locator("main span, main button, main a").all()) await contrast(label);
    const link = page.locator("a");
    await link.hover();
    await contrast(link);
  });
}

for (const width of [640, 641, 1280]) {
  test(width + "px report back link is reachable only while visible", async () => {
    await render("dark", `<div class="report-head" data-secondary-nav="row">
      <a class="inline-link" href="#back">Back</a><div class="segmented-control"><button>Thread</button></div></div>`, width);
    const back = page.locator("a");
    const reachable = () => back.evaluate(el => {
      const r = el.getBoundingClientRect();
      return document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) === el;
    });
    assert.equal(await reachable(), true);
    await page.locator(".report-head").evaluate(el => el.dataset.stuck = "true");
    const clickable = await reachable();
    await page.keyboard.press("Tab");
    const focused = await page.evaluate(() => document.activeElement.tagName);
    assert.deepEqual([clickable, focused], width <= 640 ? [true, "A"] : [false, "BUTTON"]);
  });
}

test("the name waits below each crest on phones and beside it on wider match pages", async () => {
  const { default: Match } = await compile("components/MatchSkeleton.jsx", {
    "./skeleton-line.jsx": await compile("components/skeleton-line.jsx", {}),
  });
  await render("light", renderToStaticMarkup(React.createElement(Match)));
  for (const width of [641, 320, 390, 640]) {
    await page.setViewportSize({ width, height: 900 });
    const layout = await page.locator(".match-skeleton-team").evaluateAll(teams =>
      teams.map(team => {
        const crest = team.querySelector("[data-skeleton-part=crest]").getBoundingClientRect();
        const text = team.querySelector(".match-skeleton-team-text").getBoundingClientRect();
        if (text.top >= crest.bottom) return "below";
        if (text.bottom <= crest.top) return "above";
        return text.left < crest.left ? "left" : "right";
      }));
    assert.deepEqual(layout, width <= 640 ? ["below", "below"] : ["left", "right"], width + "px");
  }
});

test("replacement radar keeps its phone cap when the panel has room for more", async () => {
  await render("light", '<figure class="radar"><svg viewBox="0 0 340 300"></svg></figure>');
  await page.addStyleTag({ path: "dashboard/frontend/src/components/PlayerReplacements.module.css" });
  for (const width of [800, 641, 640, 400, 320]) {
    await page.setViewportSize({ width, height: 900 });
    const panel = await page.locator(".radar").boundingBox();
    const plot = await page.locator(".radar svg").boundingBox();
    assert.equal(plot.width, Math.min(panel.width, width <= 640 ? 320 : 380), width + "px");
  }
});

test("transfer record values on both bars inherit only the chart font family", async () => {
  await render("dark", '<section class="tr-record" style="font:400 16px/1.5 serif"><div><div><i>25</i><i>32</i></div></div></section>');
  await page.addStyleTag({ path: "dashboard/frontend/public/styles/transfer.css" });
  const values = await page.locator(".tr-record i").evaluateAll(bars => bars.map(el => {
    const { fontFamily, fontStyle, fontWeight, fontSize, lineHeight } = getComputedStyle(el);
    return [fontFamily, fontStyle, fontWeight, fontSize, lineHeight];
  }));
  assert.deepEqual(values, Array(2).fill(["serif", "normal", "600", "12px", "12px"]));
});
