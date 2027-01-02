import assert from "node:assert/strict";
import test from "node:test";
import { atLeastNext } from "../dashboard/frontend/src/services/true-level.js";
import { openPage } from "./support/drive-component.mjs";
import { React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const same = key => key, none = () => null;
const tools = {
  "components/analysis-styles.js": {},
  "components/truth-styles.js": {},
  "i18n/tools.js": { useTools: () => ({ ready: true, tl: same }) },
  "i18n/I18nProvider.jsx": { useI18n: () => ({ t: same, lang: "fr" }) },
  "hooks/useBoxWidth.js": () => [null, 640, 380],
  "components/UI.jsx": { Empty: ({ children }) => children, Skeleton: none, Media: none },
  "components/SeasonTip.jsx": ({ children }) => children,
};
const games = (n, stats) => Array.from({ length: n }, (_, i) => ({
  date: new Date(Date.UTC(2025, 0, i+1)).toISOString().slice(0,10), minutes: 90, ...stats,
}));
const history = appearances => Response.json({ data: { appearances } });
function truthReader(publicApiFetch) {
  return tree({
    ...tools,
    "hooks/useAccess.js": { useDepth: () => ({ depth: "full" }) },
    "i18n/domain.js": { localizeMetricLabel: same },
    "i18n/details-client.js": { formatDayMonthIso: same },
    "services/club-scout.js": { previousSeason: (season) => season.split("/").map(year => year - 1).join("/") },
    "components/ToolLink.jsx": { ToolLink: none },
    "services/public-api-fetch.js": { publicApiFetch, wasPublicApiThrottle: () => false },
    "data-url.js": { apiUrl: same },
  });
}
function mountTruth(t, group, rows, publicApiFetch = async () => history([])) {
  const page = openPage(t);
  const component = truthReader(publicApiFetch)("components/PlayerTruth.jsx").default;
  return page.mount(component, { id: "p_abc123", season: "2026/2027", profile: { role: { group }, rows } });
}

test("the duel uses each previous season and waits for a successful retry before naming the leader", async t => {
  const page = openPage(t);
  const samples = ["Ada", "Bea"].map((name, i) => ({
    name, id: "p_" + (i + 1), season: i ? "2025/2026" : "2026/2027",
    profile: { role: { group: "O" }, stats: { goals: { count: 6, sum: i, minutes: 540 } } },
  }));
  const calls = [];
  const component = truthReader(async url => {
    const query = new URL(url, "https://site.test").searchParams;
    const id = query.get("player");
    calls.push([id, query.get("season"), query.get("depth")]);
    if (id === "p_2") return history([]);
    if (calls.filter(([key]) => key === id).length === 1) return new Response(null, { status: 503 });
    return history([...games(12, { goals: 1 }), ...games(12, { goals: 0 })]);
  })("components/DuelTruth.jsx").default;
  const tab = await page.mount(component, { samples });
  assert.match(tab.html(), /errors\.retry/);
  assert.doesNotMatch(tab.html(), /duel\.chance/);
  await tab.fire(e => e.props.onRetry, "onRetry");
  assert.deepEqual(calls, [["p_1", "2025/2026", "full"], ["p_2", "2024/2025", "full"], ["p_1", "2025/2026", "full"]]);
  assert.match(tab.html(), /<output>0,31<\/output>.*data-side="a".*<output>0,27<\/output>/s);
});

test("the reliability graph uses the singular for a single appearance", async t => {
  const tab = await mountTruth(t, "D", games(1, { goals: 0 }));
  assert.match(tab.html(), />common\.match_one<\/text>/);
});

test("the duel can need exactly one more match for each player", async t => {
  const component = truthReader(async () => history([]))("components/DuelTruth.jsx").default;
  const samples = ["Ada", "Bea"].map((name, i) => ({
    name, id: "p_" + (i + 1), season: "2026/2027",
    profile: { role: { group: "O" }, stats: { goals: { count: 8, sum: i * 7, minutes: 720 } } },
  }));
  const tab = await openPage(t).mount(component, { samples });
  assert.match(tab.html(), /duel\.wait_one/);
});

test("An unsupported keeper has an explanation even while the history service is down", async (t) => {
  const read = t.mock.fn(async () => new Response(null, { status: 503 }));
  const tab = await mountTruth(t, "G", games(6, { goals: 0 }), read);
  assert.match(tab.html(), /truth\.keeper/);
  assert.equal(read.mock.callCount(), 0);
});

test("An unavailable season asks for a retry before judging a player's reliability", async (t) => {
  const last = games(32, { goals: 0 });
  for (const row of last.slice(0, 3)) row.goals = 1;
  const calls = [];
  const tab = await mountTruth(t, "D", games(6, { goals: 0 }), async (url, options) => {
    calls.push(url);
    assert.ok(options.signal instanceof AbortSignal);
    if (calls.length === 1) return new Response(null, { status: 503 });
    return calls.length === 2 ? Response.json({ data: {} }) : history(last);
  });
  for (const attempt of [1, 2]) {
    assert.match(tab.html(), /errors\.retry/);
    assert.doesNotMatch(tab.html(), /truth\.noLast|truth\.findValue/);
    assert.equal(calls.length, attempt);
    await tab.fire(e => e.props.onRetry, "onRetry");
  }
  assert.deepEqual(calls, [calls[0], calls[0], calls[0]]);
  assert.equal(new URL(calls[0], "https://site.test").searchParams.get("season"), "2025/2026");
  assert.match(tab.html(), /truth\.withLast/);
  assert.match(tab.html(), /0,00 → 0,05/);
});

test("An empty history uses this season alone and distinguishes hundredths on the goal scale", async t => {
  const tab = await mountTruth(t, "D", games(6, { goals: 0 }));
  const html = tab.html();
  assert.match(html, /truth\.noLast/);
  assert.match(html, /0,00 → 0,04/);
  assert.match(html, />0,02<\/text>/);
  assert.match(html, />0,04<\/text>/);
});

test("A midfielder's touch choices bracket the ten-match median", async t => {
  const tab = await mountTruth(t, "M", games(20, { touches: 70 }));
  await tab.fire(e => e.props["data-stat"] === "touches");
  const steps = tab.html().match(/class="tool-steps".*?<\/div>/)?.[0];
  const choices = [...steps.matchAll(/aria-pressed="(true|false)".*?<\/span>(\d+)<\/button>/g)];
  assert.deepEqual(choices.map(m => Number(m[2])), Array.from({ length: 13 }, (_, i) => 688+i));
  assert.deepEqual(choices.filter(m => m[1] === "true").map(m => m[2]), ["694"]);
});

test("Rare zero-count outcomes do not erase the middle of the forecast", () => {
  // Negative binomial survival at k-1 with shape 4225 and success probability 4225/5525.
  const odds = atLeastNext({ value: 130, sd: 2 }, 10);
  for (const [k, p] of [[1294, 0.56012134], [1300, 0.50223293], [1306, 0.44440669]])
    assert.ok(Math.abs(odds[k] - p) < 1e-8, String(odds[k]));
  assert.ok(odds.every((p, i) => p >= 0 && p <= (odds[i - 1] ?? 1)));
  assert.ok(odds.at(-1) < 0.001);
});

test("Both score dimensions distinguish pooled tails from exact scorelines", () => {
  const { Scores } = tree(tools)("components/analysis-kit.jsx");
  const html = renderToStaticMarkup(React.createElement(Scores, { goals: [3, 1], rho: 0 }));
  assert.match(html, /data-tip="5\+–0\n6,8 %/);
  assert.match(html, /data-tip="0–5\+\n/);
  assert.match(html, /data-tip="5\+–5\+\n/);
  assert.match(html, /data-tip="4–4\n/);
});
