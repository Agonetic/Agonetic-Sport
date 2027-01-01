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
function mountTruth(t, group, rows, publicApiFetch = async () => history([])) {
  const page = openPage(t);
  const component = tree({
    ...tools,
    "hooks/useAccess.js": { useDepth: () => ({ depth: "full" }) },
    "i18n/domain.js": { localizeMetricLabel: same },
    "i18n/details-client.js": { formatDayMonthIso: same },
    "services/club-scout.js": { previousSeason: () => "2025/2026" },
    "components/ToolLink.jsx": { ToolLink: none },
    "services/public-api-fetch.js": { publicApiFetch, wasPublicApiThrottle: () => false },
    "data-url.js": { apiUrl: same },
  })("components/PlayerTruth.jsx").default;
  return page.mount(component, { id: "p_abc123", season: "2026/2027", profile: { role: { group }, rows } });
}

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

test("Signing gains retain the signed quarter-point grid labels", () => {
  const Signing = tree({
    ...tools,
    "next/link": none,
    "hooks/FootballContext.jsx": { useFootballData: () => ({ season: "2026/2027", href: same }) },
    "hooks/useToolState.js": () => [{ budget: 60, age: 33 }],
    "services/duel.js": { duelHref: same },
    "services/power-ranking.js": {
      useClubRanking: () => ({}),
      useWholeRanking: () => ({ value: { rows: [{ playerId: "in", name: "One" }] } }),
    },
    "services/player-swap.js": { usePlayerSwapRead: () => ({ value: [{ role: "M", in: { id: "in" },
      estimate: { pointsPerSeason: 1 }, model: { error: 1, eloPerUnit: 5 } }] }) },
    "services/resources.js": { useResource: key => ({ value: key.startsWith("tool-squad:")
      ? [{ id: "out", name: "Two" }]
      : { in: { value: 12, age: 23 } } }) },
    "components/SelectPill.jsx": none,
  })("components/tools/Signing.jsx").default;
  const html = renderToStaticMarkup(React.createElement(Signing, {club: "club"}));
  assert.match(html, />\+0,25<\/text>/);
  assert.match(html, />\+0,75<\/text>/);
  assert.match(html, />2,5 M€<\/text>/);
});

test("Both score dimensions distinguish pooled tails from exact scorelines", () => {
  const { Scores } = tree(tools)("components/analysis-kit.jsx");
  const html = renderToStaticMarkup(React.createElement(Scores, { goals: [3, 1], rho: 0 }));
  assert.match(html, /data-tip="5\+–0\n6,8 %/);
  assert.match(html, /data-tip="0–5\+\n/);
  assert.match(html, /data-tip="5\+–5\+\n/);
  assert.match(html, /data-tip="4–4\n/);
});
