import test from "node:test";
import assert from "node:assert/strict";
import { openPage } from "./support/drive-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { React, defaultI18nStub, renderToStaticMarkup } from "./support/render-component.mjs";
import { reviewShots } from "../dashboard/frontend/src/services/match-summary.js";
import { matchTurns } from "../dashboard/frontend/src/services/match-turns.js";
import { probabilityLines } from "../dashboard/frontend/src/services/forecasts.js";

const charts = (width) => tree({
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "hooks/useBoxWidth.js": () => [null, width, 0],
  "components/HomeCommon.jsx": { clubLabel: String },
  "components/Hint.jsx": {}, "components/UI.jsx": {}, "components/SeasonTip.jsx": () => null,
});
const teams = { home: { id: "h", name: "Home", score: 2 }, away: { id: "a", name: "Away", score: 0 } };

test("Keyboard navigation stays on the plotted shots, while the panel still steps through own goals", async (t) => {
  const page = openPage(t);
  const old = globalThis.requestAnimationFrame;
  globalThis.requestAnimationFrame = (fn) => fn();
  t.after(() => { globalThis.requestAnimationFrame = old; });
  const { default: Turns } = charts(320)("components/MatchTurns.jsx");
  const shots = [
    { id: "s1", teamId: "h", isGoal: true, type: "Goal", minute: 10, xg: 0.2 },
    { id: "s2", teamId: "a", isGoal: true, type: "OwnGoal", isOwnGoal: true, minute: 12, xg: null },
    { id: "s3", teamId: "a", isGoal: false, type: "Miss", minute: 40, xg: 0.25 },
  ].map((shot) => ({ period: "FirstHalf", playerName: shot.id, ...shot }));
  const match = { ...teams, shots };
  const game = matchTurns(reviewShots(match), {
    model: { version: "inplay-v3" }, rates: { home: 1.48, away: 1.32 },
    inplay: { profile: [0.135, 0.141, 0.156, 0.183, 0.16, 0.165, 0.06], down: 0.55, up: 1.6, ahead: 1, behind: 1 },
    events: [10, 12].map((minute) => ({ kind: "goal", side: "home", minute })),
  });
  const app = await page.mount(Turns, { match, game, players: [], images: new Map() });
  const part = (name) => app.find((el) => el.type?.name === name);
  const panel = () => part("ShotPanel").props;
  async function plot() {
    const { type, props } = part("Lab");
    const lab = await page.mount(type, props);
    const marks = lab.find((e) => e.type?.type?.name === "Plot");
    const view = await page.mount(marks.type.type, marks.props);
    assert.deepEqual(view.all((e) => e.props["data-shot"]).map((e) => e.key), ["s1", "s3"]);
    assert.equal(view.all((e) => e.props.tabIndex === 0).length, 1);
    return view;
  }
  async function arrow(key) {
    await (await plot()).fire((e) => e.props.tabIndex === 0, "onKeyDown", { key, preventDefault() {} });
  }
  assert.equal(panel().e.id, "s1");
  await arrow("ArrowRight");
  assert.equal(panel().e.id, "s3");
  await arrow("ArrowLeft");
  assert.equal(panel().e.id, "s1");
  await React.act(() => panel().on.step(1));
  assert.equal(panel().e.id, "s2");
  assert.ok(panel().e.own);
  await arrow("ArrowRight");
  assert.equal(panel().e.id, "s3");
});

test("Score labels stay inside the plot or give way to the goal marks and complete list", () => {
  const chart = probabilityLines({
    points: Array.from({ length: 91 }, (_, minute) => ({ minute, home: 0.4, away: 0.3, draw: 0.3 })),
    events: Array.from({ length: 8 }, (_, i) => ({ minute: i * 10 + 5, kind: "goal", side: i % 2 ? "home" : "away" })),
  });
  const match = { home: { ...teams.home, score: 4 }, away: { ...teams.away, score: 4 } };
  for (const width of [320, 386, 900]) {
    const { default: Chart } = charts(width)("components/MatchWinProbability.jsx");
    const html = renderToStaticMarkup(React.createElement(Chart, { match, chart, bare: true }));
    assert.equal(html.match(/data-goal-line=/g).length, 8);
    assert.equal(html.match(/<li>/g).length, 8);
    assert.match(html, /75′ 4–4/);
    const marks = [...html.matchAll(/<g data-chip[^>]*><rect x="([^"]+)" y="4" width="([^"]+)"/g)];
    assert.equal(marks.length, width === 320 ? 0 : 8);
    assert.equal((html.match(/data-leader=/g) || []).length, marks.length);
    let next = 0;
    for (const [, left, size] of marks) {
      assert.ok(+left >= next && +left + +size <= width);
      next = +left + +size + 6;
    }
  }
});
