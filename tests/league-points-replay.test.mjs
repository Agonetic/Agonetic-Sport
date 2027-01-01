import test from "node:test";
import assert from "node:assert/strict";
import { openPage } from "./support/drive-component.mjs";
import {
  defaultI18nStub,
  React,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import {
  seasonBoard,
  seasonPath,
} from "../dashboard/frontend/src/services/season-board.js";
import {
  leagueStakes,
  outlook,
} from "../dashboard/frontend/src/services/analysis-models.js";

const home = { id: "t_home", name: "Team" };
const away = { id: "t_away", name: "Rivals" };

test("a scored ruling earns points on its own date for both clubs", () => {
  const match = (n, status, gf, ga) => ({
    id: "m" + n,
    date: "2026-10-0" + n,
    status,
    score_home: gf,
    score_away: ga,
    home_team: home,
    away_team: away,
  });
  const matches = [
    match(2, "finished", 1, 1),
    match(1, "awarded", 3, 0),
    match(3, "awarded", null, null),
  ];
  const [winner, other] = seasonBoard({ matches });
  assert.equal(winner.id, home.id);
  assert.deepEqual(
    winner.log.map((m) => m.points),
    [3, 1],
  );
  assert.deepEqual(
    other.log.map((m) => m.points),
    [0, 1],
  );
  assert.deepEqual(
    seasonPath(winner).map((p) => p.points),
    [0, 3, 4],
  );
  assert.equal(winner.xpts, null);
});

test("a decided match needs no future rates in either season replay", () => {
  const fixture = {
    id: "return",
    status: "not_started",
    home: away,
    away: home,
    rates: { home: 1.6, away: 1.1 },
  };
  const prior = {
    id: "first",
    status: "finished",
    home: { ...home, score: 0 },
    away: { ...away, score: 3 },
  };
  const options = {
    targets: [fixture.id],
    reaches: (place) => place === 0,
    club: home.id,
    runs: 50,
  };
  for (const simulate of [outlook, leagueStakes]) {
    const played = simulate([prior, fixture], options);
    assert.ok(played);
    assert.deepEqual(
      simulate([{ ...prior, status: "awarded" }, fixture], options),
      played,
    );
    assert.equal(simulate([prior, { ...fixture, rates: null }], options), null);
  }
});

const row = (index, xpts) => ({
  match: { id: "m" + index, date: "2026-10-0" + index },
  side: "home",
  opponent: away,
  gf: 0,
  ga: 1,
  points: 0,
  xpts,
  own: { xg: 2 },
  opp: { xg: 0.1 },
  chances: { win: 0.8, draw: 0.1, loss: 0.1, xpts },
});

function race(rows) {
  const { PointsRaceLines } = tree({
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/useBoxWidth.js": () => [null, 390],
    "components/ClubScoutUI.jsx": { fmtNum: String },
  })("components/PointsRace.jsx");
  return renderToStaticMarkup(React.createElement(PointsRaceLines, { rows }));
}

test("zero expected points and zero earned points keep both paths finite", () => {
  const html = race([row(1, 0), row(2, 0)]);
  assert.match(html, /viewBox="0 0 390 240"/);
  assert.ok((html.match(/<path /g) || []).length >= 2);
  assert.doesNotMatch(html, /NaN|Infinity/);
});

test("close finishes keep points, xPts and their gap legible in order at both edges", () => {
  for (const xpts of [1, 0, 1.01, 0.99, 2.1]) {
    const html = race(
      Array.from({ length: 6 }, (_, i) => ({
        ...row(i + 1, xpts),
        points: xpts ? 1 : 0,
      })),
    );
    const labels = [
      ...html.matchAll(
        /<text[^>]+ y="([^"]+)" class="end(?:Points|Xpts|GapUp|GapDown)"/g,
      ),
    ].map(([, y]) => Number(y));
    assert.equal(labels.length, 3);
    const [points, expected, gap] = labels;
    const [top, bottom] = xpts > 1 ? [expected, points] : [points, expected];
    assert.ok(
      top >= 14 && bottom <= 216 && gap - top >= 18 && bottom - gap >= 18,
      labels.join(" / "),
    );
  }
});

test("the observed points line and its label stay inside even a remote tail of the replay", async (t) => {
  const page = openPage(t);
  const load = tree({
    "hooks/FootballContext.jsx": {
      useFootballData: () => ({ href: () => "/" }),
    },
    "hooks/useAccess.js": { useAccess: () => "open" },
    "hooks/useBoxWidth.js": () => [null, 1200],
    "hooks/useLeagueSeason.js": () => ({}),
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "components/PlanGate.jsx": { LockMark: () => null },
    "components/analysis-boards.jsx": {},
    "components/SelectPill.jsx": () => null,
    "components/ToolLink.jsx": {},
    "components/UI.jsx": {},
    "services/ballon-dor.js": {},
    "services/forecasts.js": {},
  });
  const analysis = await page.mount(
    load("components/ClubAnalysis.jsx").default,
    {
      view: "analysis",
      dossier: { ...home, leagueRows: [1, 2, 3, 4, 5].map((i) => row(i, 2.5)) },
    },
  );
  const tab = analysis.find((e) => e.type.name === "Deserved");
  const view = await page.mount(tab.type, tab.props);
  const graphic = renderToStaticMarkup(
    view.find((e) => e.type.name === "Replays"),
  );
  const marker = Number(
    graphic.match(/<line x1="([^"]+)"[^>]+stroke="var\(--ink-strong\)"/)[1],
  );
  assert.equal(
    Number(graphic.match(/<text data-strong="" x="([^"]+)"/)[1]),
    marker,
  );
  assert.ok(marker >= 0 && marker <= 1200, "observed marker at " + marker);
});
