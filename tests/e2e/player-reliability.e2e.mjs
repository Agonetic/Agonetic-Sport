// « Fiabilité », in a player's « Analyse » tab (docs/FAILURE_MODES_RELIABILITY.md), on real data.
//   node tests/e2e/player-reliability.e2e.mjs [origin] [output] [engine-width-lang]
import assert from "node:assert/strict";
import { onToolScreens } from "./support/analysis-page.mjs";
const [root = "http://127.0.0.1:3314", out = "dashboard/outputs/player-reliability", only = ""] = process.argv.slice(2);
const Q = "season=2026%2F2027&focus=europe";

await onToolScreens(root, out, only, async ({ page, $, tap, open, name }) => {
  const whole = async (state) => {
    await page.waitForTimeout(300);
    const seen = await page.evaluate(() => { const m = document.querySelector("main"); return { wide: document.documentElement.scrollWidth - document.documentElement.clientWidth, text: m.innerText, labels: [...m.querySelectorAll("[data-tip],[aria-label]")].map((n) => `${n.dataset.tip || ""} ${n.getAttribute("aria-label") || ""}`).join(" ") }; });
    assert.ok(seen.wide <= 0, `${name} ${state}: scrolls sideways by ${seen.wide}`);
    for (const t of [seen.text, seen.labels]) assert.doesNotMatch(t, /\b(truth|analysis|player)\.[a-zA-Z]+|\{[a-z]+\}|\bNaN\b|\bundefined\b|Infinity/, `${name} ${state}`);
    await page.screenshot({ path: `${out}/${name}-${state}.png`, fullPage: true, animations: "disabled" });
  };
  // An outfield player: every measure, the road of one of them, the matches to come.
  await open(`/joueurs?${Q}&id=p_217YMB&playerView=analysis`, "[data-player-analysis] .an-finds");
  await tap("[data-view=reliability]");
  await $(".tool-truths .an-row").first().waitFor();
  assert.match(page.url(), /playerView=reliability/);
  assert.equal(await $(".tool-truths .an-row").count(), 19);
  await tap(".tool-truths [data-stat=shots]");
  assert.equal(await $(".tool-truths [data-stat=shots]").getAttribute("aria-pressed"), "true");
  const said = await $("#truth-next .an-big b").innerText();
  await tap(".tool-steps button >> nth=1");
  assert.notEqual(await $("#truth-next .an-big b").innerText(), said, `${name}: another number of shots, another chance`);
  await whole("player");
  await tap("[data-view=analysis]");
  await $("[data-player-analysis] .an-finds").waitFor();
  assert.match(page.url(), /playerView=analysis/);
  // A goalkeeper has no measure yet: the page says so, and the other view stays one tap away.
  await open(`/joueurs?${Q}&id=p_3w44Lo&playerView=reliability`, "[data-player-truth]");
  await $("[data-player-truth] .an-views").waitFor();
  await $("[data-player-truth] .chart-empty:not(.tool-failed)").waitFor();
  assert.equal(await $("[data-player-truth] .tool-failed").count(), 0);
  assert.equal(await $(".tool-truths .an-row").count(), 0);
  await whole("keeper");
});
