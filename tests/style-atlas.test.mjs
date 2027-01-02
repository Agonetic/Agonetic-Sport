// « Atlas » (docs/FAILURE_MODES_TOOLS.md, SA-1 to SA-5), written before the code.
import test from "node:test";
import assert from "node:assert/strict";
import { atlas } from "../dashboard/frontend/src/services/style-atlas.js";

const near = (a, b, by = 1e-6) => assert.ok(Math.abs(a - b) <= by, `${a} is not within ${by} of ${b}`);
const KEYS = ["possession", "directness", "crosses"];
let s = 99;
const next = () => (s = (s * 48271) % 2147483647) / 2147483647 - 0.5;
/** `ball`: how much a club has the ball, which its level follows. */
const league = (id, n, shift = 0) => Array.from({ length: n }, (_, i) => {
  const ball = i / n - 0.5;
  return { club: { id: `${id}_${i}`, name: `${id} ${i}`, league: { id }, values: { possession: 50 + shift + 20 * ball + next(), directness: 10 - 8 * ball + next(), crosses: 4 + 2 * next() } }, level: 2 * ball + 0.2 * next() };
});

test("SA-1 the same clubs give the same map, in any order", () => {
  const list = league("a", 18), one = atlas(list, KEYS), two = atlas([...list].reverse(), KEYS);
  for (const c of one.clubs) { const d = two.clubs.find((x) => x.club.id === c.club.id); near(c.x, d.x); near(c.y, d.y); }
  assert.ok(one.axes[0].weights.possession > 0);
});

test("SA-2 each league has its own scale", () => {
  const { clubs } = atlas([...league("a", 18), ...league("b", 18, 15)], KEYS);
  const mean = (id) => clubs.filter((c) => c.club.league.id === id).reduce((t, c) => t + c.style.possession, 0) / 18;
  near(mean("a"), 0);
  near(mean("b"), 0);
});

test("SA-3 the neighbours are the closest on every axis", () => {
  const { clubs, near: closest } = atlas(league("a", 18), KEYS), me = clubs[4];
  const far = (c) => Math.hypot(...KEYS.map((k) => c.style[k] - me.style[k]));
  const found = closest(me.club.id, 4);
  assert.equal(found.length, 4);
  assert.ok(!found.some((c) => c.club.id === me.club.id));
  const others = clubs.filter((c) => c !== me && !found.some((f) => f.club.id === c.club.id));
  assert.ok(Math.max(...found.map(far)) <= Math.min(...others.map(far)) + 1e-12);
});

test("SA-4 what a style is worth is estimated without the club", () => {
  const list = league("a", 40), base = atlas(list, KEYS), i = 7;
  const freak = list.map((c, k) => (k === i ? { ...c, level: 9 } : c)), after = atlas(freak, KEYS);
  const due = (r) => r.clubs.find((c) => c.club.id === `a_${i}`).due;
  near(due(base), due(after), 1e-6);
  assert.ok(base.explained > 0.6 && base.explained <= 1, String(base.explained));
  const random = atlas(list.map((c) => ({ ...c, level: next() })), KEYS);
  assert.ok(random.explained < 0.2);
});

test("SA-5 a club without an axis is left out; too few clubs make no map", () => {
  const list = league("a", 18);
  list[3].club.values.crosses = null;
  assert.equal(atlas(list, KEYS).clubs.length, 17);
  assert.equal(atlas(list.slice(0, 5), KEYS), null);
});

import { EUROPE_FOCUS } from "../dashboard/shared/competition-scope.js";
import { packStyles, unpackStyles, STYLE_KEYS } from "../dashboard/frontend/src/services/styles-list.js";
import { React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const five = EUROPE_FOCUS.slice(0, 5);
function cohorts() {
  return five.map((league, j) => {
    const clubs = Array.from({ length: 5 }, (_, i) => ({
      id: j + "-" + i, name: "Club " + j + i,
      values: Object.fromEntries(STYLE_KEYS.map((key, k) => [key, i * (k + 1) + j])),
    }));
    clubs.forEach((c, i) => {
      c.rows = [{ side: "home", opponent: clubs[(i + 1) % clubs.length], own: { xg: i }, opp: { xg: 1 } }];
    });
    return { league, clubs };
  });
}

test("seven measures varying together explain one direction exactly once", () => {
  const leagueRows = cohorts();
  const map = () => atlas(unpackStyles(JSON.parse(JSON.stringify(packStyles(leagueRows, five)))), STYLE_KEYS);
  const one = map();
  near(one.axes[0].share, 1);
  assert.equal(one.axes[1].share, 0);
  assert.ok(one.clubs.every((c) => c.y === 0));
  leagueRows[0].clubs[0].values.possession += 0.1;
  const two = map();
  assert.ok(two.axes[1].share > 0);
  near(two.axes[0].share + two.axes[1].share, 1);
  near(STYLE_KEYS.reduce((v, k) => v + two.axes[0].weights[k] * two.axes[1].weights[k], 0), 0);
});

test("when the site has no map, the browser requires all five leagues and retries only a failed read", () => {
  const show = ({ children }) => children;
  const leagueRows = cohorts();
  let reader = { status: "ready", value: leagueRows };
  const shared = { __esModule: true, default: show };
  const Atlas = tree({
    "hooks/FootballContext.jsx": { useFootballData: () => ({ season: "2031/2032", href: String }) },
    "hooks/useAccess.js": { useAccess: () => "open" },
    "hooks/useStaticRender.js": { useStaticHydration: () => false },
    "hooks/useToolState.js": () => [{ ligue: "all" }],
    "services/resources.js": { useResource: () => ({ error: Error("no kept list") }) },
    "services/finds-list.js": {},
    "services/club-scout.js": { STYLE_AXES: [], useReferential: () => reader },
    "i18n/I18nProvider.jsx": { useI18n: () => ({ t: String }) },
    "i18n/tools.js": { useTools: () => ({ tl: String }) },
    "components/UI.jsx": { Empty: show, Segments: () => null },
    "components/HomeCommon.jsx": { clubLabel: String },
    "components/analysis-kit.jsx": {
      Block: show, Findings: () => null, Chart: ({ label }) => label, Crest: () => null,
      GapBar: ({ gap, position }) => {
        assert.ok(Number.isFinite(gap));
        assert.equal(position, 50);
        return null;
      },
      percent: String, signed: String, toneOf: String, scale: () => () => 50,
    },
    "components/ToolView.jsx": { ...shared, ToolFailed: ({ onRetry }) => onRetry === reader.retry && "retry" },
    "components/PlanGate.jsx": shared, "components/SelectPill.jsx": () => null, "next/link": show,
  })("components/tools/StyleAtlas.jsx").default;
  const render = () => renderToStaticMarkup(React.createElement(Atlas));
  assert.match(render(), /atlas\.map/);
  assert.doesNotMatch(render(), /↑|↓/);
  for (const club of leagueRows[4].clubs) club.values.crosses = null;
  assert.equal(render(), "ui.noData");
  leagueRows[4].clubs = [];
  assert.throws(() => packStyles(leagueRows, five), { absent: true });
  assert.equal(render(), "ui.noData");
  reader = { status: "error", retry() {} };
  assert.equal(render(), "retry");
});

test("flat levels have no explained fraction", () => {
  const list = league("same", 11);
  assert.equal(atlas(list.map((c) => ({ ...c, level: 2 })), KEYS).explained, null);
});

test("identical styles cannot supply a map, even with varying levels", () => {
  const list = league("same", 11);
  const flat = list.map((c) => ({ ...c, club: { ...c.club, values: list[0].club.values } }));
  assert.equal(atlas(flat, KEYS), null);
});
