// « Prévu et réel »: what a played match's forecast said, and what happened (docs/FAILURE_MODES_TOOLS.md section 13).
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { forecastCheck, odds10 } from "../dashboard/frontend/src/services/forecast-check.js";
import { marketReading, readOn } from "../dashboard/frontend/src/services/market.js";

/** A live answer whose chances move at each goal and go to the result at the 90th. */
function answer({ start = [0.64, 0.21, 0.15], goals = [], extra = false, last = 90 }) {
  const events = goals.map(([minute, side, added = 0]) => ({ minute, added, kind: "goal", side }));
  const points = [];
  for (let m = 0; m <= last; m++) {
    const score = [0, 0];
    for (const [minute, side] of goals) if (minute <= m) score[side === "home" ? 0 : 1]++;
    const lead = Math.sign(score[0] - score[1]);
    const [home, draw, away] = m === 90 ? [+(lead > 0), +(lead === 0), +(lead < 0)] : lead ? (lead > 0 ? [0.8, 0.15, 0.05] : [0.3, 0.25, 0.45]) : start;
    points.push({ minute: m, home, draw, away, score });
  }
  return { status: "finished", rates: { home: 2.3487, away: 1.0947 }, rho: -0.03, model: { version: "inplay-v3", fittedAt: "2026-12-28T02:15:42Z" }, points, events, ...(extra && { extraTime: true }) };
}
const match = (home, away) => ({ home: { name: "Verl", score: home }, away: { name: "Havelse", score: away } });
const verl = [[8, "away"], [12, "home"], [14, "away"], [23, "home"], [54, "home"], [62, "home"], [90, "away", 2]];

test("CK-1 the result is set beside its own chance, not the favourite's", () => {
  const won = forecastCheck(answer({ goals: verl }), match(4, 3));
  assert.deepEqual([won.actual, won.chance, won.rank], ["home", 0.64, "expected"]);
  const lost = forecastCheck(answer({ goals: [[30, "away"]] }), match(0, 1));
  assert.deepEqual([lost.actual, lost.chance, lost.rank], ["away", 0.15, "surprise"]);
  const level = forecastCheck(answer({}), match(0, 0));
  assert.deepEqual([level.actual, level.chance, level.rank], ["draw", 0.21, "against"]);
});

test("CK-2 « as expected » needs a real favourite", () => {
  const rank = (start, home, away) => forecastCheck(answer({ start, goals: [...Array(home).fill([10, "home"]), ...Array(away).fill([20, "away"])] }), match(home, away)).rank;
  assert.equal(rank([0.45, 0.3, 0.25], 1, 0), "expected");
  assert.equal(rank([0.38, 0.27, 0.35], 1, 0), "open");
  assert.equal(rank([0.38, 0.27, 0.35], 0, 1), "open");
  assert.equal(rank([0.55, 0.23, 0.22], 0, 1), "against");
  assert.equal(rank([0.62, 0.19, 0.19], 0, 1), "surprise");
});

test("CK-3 the goals' figures come from the forecast's rates and the final score", () => {
  const { over, both, likely, exact, final, rates } = forecastCheck(answer({ goals: verl }), match(4, 3));
  assert.deepEqual(final, [4, 3]);
  assert.deepEqual(rates, [2.3487, 1.0947]);
  assert.ok(Math.abs(over.p - 0.669) < 0.003 && over.hit, String(over.p));
  assert.ok(Math.abs(both.p - 0.604) < 0.003 && both.hit, String(both.p));
  assert.deepEqual(likely.score, [2, 1]);
  assert.ok(likely.p > 0.08 && likely.p < 0.11 && exact > 0.005 && exact < 0.02, `${likely.p} ${exact}`);
  const dull = forecastCheck(answer({ goals: [[9, "home"], [50, "home"]] }), match(2, 0));
  assert.deepEqual([dull.over.hit, dull.both.hit], [false, false]);
});

test("CK-4 each goal carries the scoring side's chances before and after it, the largest change marked", () => {
  const { goals, turning } = forecastCheck(answer({ goals: verl }), match(4, 3));
  assert.deepEqual(goals.map((g) => [g.at, g.side, g.label]), [[8, "away", "0–1"], [12, "home", "1–1"], [14, "away", "1–2"], [23, "home", "2–2"], [54, "home", "3–2"], [62, "home", "4–2"], ["90+2", "away", "4–3"]]);
  assert.deepEqual([goals[0].from, goals[0].to], [0.15, 0.45]);
  assert.deepEqual(goals[0].after, { home: 0.3, draw: 0.25, away: 0.45 });
  assert.equal(goals[turning].label, "1–1");
  // Two goals of one side in the same minute share one change, shown on the last.
  const twin = forecastCheck(answer({ goals: [[30, "home"], [30, "home"]] }), match(2, 0));
  assert.deepEqual(twin.goals.map((g) => g.from), [null, 0.64]);
  assert.equal(twin.turning, 1);
  assert.equal(forecastCheck(answer({}), match(0, 0)).turning, -1);
});

test("CK-5 after extra time the forecast is judged on the ninety minutes it spoke of", () => {
  const cup = forecastCheck(answer({ goals: [[20, "home"], [70, "away"], [105, "away"]], extra: true, last: 120 }), match(1, 2));
  assert.deepEqual([cup.actual, cup.final, cup.extra], ["draw", [1, 1], true]);
  assert.deepEqual(cup.goals.map((g) => g.label), ["1–0", "1–1"]);
});

test("CK-6 nothing is said without a forecast or a score", () => {
  assert.equal(forecastCheck(null, match(1, 0)), null);
  assert.equal(forecastCheck({ points: [] }, match(1, 0)), null);
  assert.equal(forecastCheck(answer({ start: [undefined, 0.2, 0.1] }), match(1, 0)), null);
  assert.equal(forecastCheck(answer({ goals: [[3, "home"]] }), { home: {}, away: {} }), null);
  // Rates missing: the chances stay, the goals' figures go.
  const bare = forecastCheck({ ...answer({ goals: [[3, "home"]] }), rates: null }, match(1, 0));
  assert.deepEqual([bare.rank, bare.over, bare.likely, bare.exact], ["expected", null, null, null]);
});

test("CK-7 a chance is told as so many times in so many, never as certain or impossible", () => {
  assert.deepEqual(odds10(0.6425), [6, 10]);
  assert.deepEqual(odds10(0.2), [2, 10]);
  assert.deepEqual(odds10(0.153), [1, 7]);
  assert.deepEqual(odds10(0.004), [1, 250]);
  assert.deepEqual(odds10(0.97), [19, 20]);
  assert.deepEqual(odds10(0.9999), [19, 20]);
});

test("CK-8 the bookmakers' sentence speaks of the favourite, and never says that there is none when both see one", () => {
  const odds = (home, away) => ({ home, draw: 1 - home - away, away });
  const read = (ours, theirs) => { const { kind, sides } = marketReading(odds(...ours), odds(...theirs)); return [kind, ...sides].join(" "); };
  assert.equal(read([0.58, 0.18], [0.6, 0.17]), "same home");
  assert.equal(read([0.55, 0.2], [0.45, 0.28]), "more home");
  // The away side gains six points here; the headline still speaks of the favourite, eight points down.
  assert.equal(read([0.4, 0.3], [0.48, 0.24]), "less home");
  assert.equal(read([0.2, 0.55], [0.18, 0.56]), "same away");
  assert.equal(read([0.42, 0.3], [0.33, 0.4]), "other home away");
  assert.equal(read([0.36, 0.35], [0.35, 0.36]), "even home");
  // A lead of ours that is noise does not make another favourite than theirs when it points the same way.
  assert.equal(read([0.37, 0.36], [0.39, 0.34]), "same home");
  assert.equal(marketReading(null, odds(0.5, 0.25)), null);
});

test("CK-9 the odds carry the date of the oldest reading on show, or none", () => {
  const at = (...times) => readOn(times.map((readAt) => ({ readAt })))?.toISOString();
  assert.equal(at("2026-12-29T01:06:00+00:00", "2026-12-27T02:00:00+00:00"), "2026-12-27T02:00:00.000Z");
  assert.equal(at("2026-12-29T01:06:00+00:00", null), undefined);
  assert.equal(at(), undefined);
});

import { React, renderToStaticMarkup, defaultI18nStub } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const block = ({ children }) => children;
const load = tree({
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "i18n/tools.js": { useTools: () => ({ tl: (key, vars) => key + (key === "check.chance" ? " " + vars.times + "/" + vars.of : "") }) },
  "components/HomeCommon.jsx": { clubLabel: String },
  "components/ToolView.jsx": { __esModule: true, default: block, Verdict: ({ title, children }) => React.createElement("section", null, title, children) },
  "components/UI.jsx": { Empty: block, Skeleton: () => null },
  "components/analysis-kit.jsx": { Block: block, Crest: () => null, fmt: String, percent: String },
});
const render = (tool, props) => renderToStaticMarkup(React.createElement(load("components/tools/" + tool + ".jsx").default, props));
const verdict = (past, result = match(0, 0)) => render("ForecastCheck", { past, match: result });

test("CK-2 a draw tied for the lead is marked as expected in the comparison too", () => {
  const past = answer({ start: [0.4531, 0.4531, 0.0938] });
  const draw = defaultI18nStub.useI18n().t("filters.result.draw");
  const html = verdict(past);
  assert.match(html, /check.expected.draw/);
  const row = html.match(/<tbody><tr>(.*?)<\/tr>/)[1];
  assert.match(row, /data-right="true".*check.right/);
  assert.ok(row.includes(`Verl / ${draw} · 0.4531`), row);
  const second = verdict(answer({ start: [0.5254, 0.2673, 0.2073] }));
  assert.match(second, /check.against.draw/);
  assert.match(second.match(/<tbody><tr>(.*?)<\/tr>/)[1], /data-right="false".*check.wrong/);
});

test("CK-3 the most likely exact score excludes the ten-or-more bucket", () => {
  const past = { ...answer({}), rates: { home: 7.0816, away: 0.2204 }, rho: 0 };
  const { likely, over, both } = forecastCheck(past, match(0, 0));
  assert.deepEqual(likely.score, [7, 0]);
  const total = 7.0816 + 0.2204;
  assert.ok(Math.abs(likely.p - Math.exp(-total) * 7.0816 ** 7 / 5040) < 1e-12);
  assert.ok(Math.abs(over.p - (1 - Math.exp(-total) * (1 + total + total ** 2 / 2))) < 1e-12);
  assert.ok(Math.abs(both.p - (1 - Math.exp(-7.0816)) * (1 - Math.exp(-0.2204))) < 1e-12);
  assert.match(verdict(past), /check.score<\/th><td>7–0/);
  const { exact } = forecastCheck(past, match(10, 0));
  assert.ok(Math.abs(exact - Math.exp(-total) * 7.0816 ** 10 / 3628800) < 1e-12);
});

test("CK-3 a mode beyond the usual grid still has an exact probability", () => {
  const past = { ...answer({}), rates: { home: 0.2, away: 11.4 }, rho: 0 };
  const { likely, exact } = forecastCheck(past, match(0, 11));
  assert.deepEqual(likely.score, [0, 11]);
  assert.ok(Math.abs(likely.p - Math.exp(-11.6) * 11.4 ** 11 / 39916800) < 1e-12);
  assert.equal(exact, likely.p);
});

test("CK-3 implausibly large counts cannot turn pooled scores into exact scores", () => {
  const past = { ...answer({}), rates: { home: 1e6, away: 1 }, rho: 0 };
  const { likely, exact } = forecastCheck(past, match(1e6, 0));
  assert.equal(likely, null);
  assert.equal(exact, null);
});

test("CK-6 a historical curve missing kickoff, or without valid chances, cannot stand for a forecast", () => {
  const late = answer({});
  late.points.shift();
  assert.match(verdict(late), /check.none/);
  assert.match(verdict(answer({ start: [0, 0, 0] })), /check.none/);
  assert.match(verdict(answer({ start: [0.3333, 0.3333, 0.3333] })), /check.chance/);
});

test("CK-6 a partial or invalid score cannot produce a verdict", () => {
  const cup = answer({ extra: true, last: 120 });
  cup.points[90].score = [1];
  assert.match(verdict(cup), /check.none/);
  assert.match(verdict(answer({}), match(-1, 0)), /check.none/);
});

test("CK-7 exactly ninety-five percent stays uncertain on screen", () => {
  assert.match(verdict(answer({ start: [0.02, 0.95, 0.03] })), /check.chance 19\/20/);
});

const prices = { home: 2, draw: 4, away: 4 };
const comparison = (vega) => render("Market", {
  match: match(null, null),
  odds: { vega, market: { home: 0.5, draw: 0.24, away: 0.26 }, best: prices, bookmakers: [{ key: "a", name: "One", ...prices, opening: prices }] },
});

test("CK-8 the three-point boundary is inclusive in decimal odds", () => {
  assert.match(comparison({ home: 0.53, draw: 0.24, away: 0.23 }), /market.more.win/);
  assert.match(comparison({ home: 0.5299, draw: 0.24, away: 0.2301 }), /market.same/);
});

test("CK-8 a favourite we believe in less is said so, and two favourites each get their figures", () => {
  const lower = comparison({ home: 0.45, draw: 0.265, away: 0.285 });
  assert.match(lower, /market.less/);
  assert.doesNotMatch(lower, /market.more/);
  assert.equal(comparison({ home: 0.3, draw: 0.25, away: 0.45 }).match(/market\.gap/g).length, 2);
});

test("CK-10 incomplete model chances leave the real prices and prevention text alone", () => {
  const html = comparison({ home: null, draw: 0.25, away: 0.75 });
  assert.match(html, /market.only/);
  assert.doesNotMatch(html, /tool-market|market.gap/);
  assert.match(html, /One/);
  assert.match(html, /market.warning/);
});

test("the French helpline has no premium surcharge without promising a free call", () => {
  for (const [lang, wording] of [["en", /no premium.rate surcharge/i], ["de", /ohne Aufpreis/]]) {
    const file = new URL(`../dashboard/frontend/public/i18n/tools/${lang}.json`, import.meta.url);
    const warning = JSON.parse(readFileSync(file, "utf8"))["market.warning"];
    assert.match(warning, /09 74 75 13 13/);
    assert.match(warning, wording);
    assert.doesNotMatch(warning, /toll.free|gebührenfrei/i);
  }
});
