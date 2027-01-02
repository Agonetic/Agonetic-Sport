import assert from "node:assert/strict";
import test from "node:test";
import { defaultI18nContext, React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { openPage } from "./support/drive-component.mjs";
import * as engine from "../dashboard/frontend/src/i18n/engine.js";
import { localeOf } from "../dashboard/frontend/src/i18n/config.js";
import { translateDetail } from "../dashboard/frontend/src/i18n/details-client.js";
import { loadServerDetails } from "../dashboard/frontend/src/i18n/details-server.js";
import { passingFacts } from "../dashboard/frontend/src/services/club-passing.js";

const match = { home: { id: "h", name: "Home" }, away: { id: "a", name: "Away" } };
const play = { actions: [{ name: "A. Cole", side: "home", seq: 0, at: 12, period: 1, chain: 1, kind: "pass",
  ok: true, complete: true, x: 45, y: 30, ex: 58, ey: 22 }] };
let language;
async function select(lang) {
  const details = await loadServerDetails(lang);
  engine.setActiveLocale(lang);
  language = { ...defaultI18nContext, lang, locale: localeOf(lang), td: (key, vars) => translateDetail(details, key, vars) };
}
test.afterEach(() => engine.setActiveLocale("fr"));
const load = tree({
  "i18n/I18nProvider.jsx": { useI18n: () => language },
  "i18n/engine.js": engine,
  "hooks/FootballContext.jsx": { useFootballData: () => ({ href: () => "#", data: { matches: [] } }), useFootball: () => ({}) },
  "hooks/useAccess.js": { useAccess: () => "open" },
  "hooks/useMatchSection.js": () => ({ data: play, read: { value: play } }),
  "services/club-passing.js": { passingFacts, useClubPassing: (_, value) => ({ value }) },
  "components/ClubScoutUI.jsx": { Card: ({ children }) => children },
  "next/link": ({ children }) => children,
});
const draw = (file, props, name = "default") =>
  renderToStaticMarkup(React.createElement(load("components/" + file + ".jsx")[name], props));

test("the Russian assist chance is distinct from passing accuracy and scoring", async () => {
  await select("ru");
  const rows = [{ id: "p", name: "Pat", side: "home", last5: [], toScorePct: 23, assistPct: 12 }];
  const html = draw("MatchKeyPlayers", { match, rows });
  assert.match(html, /Гол %<\/th><th scope="col">Ассист %<\/th>/);
  assert.match(html, />23 %<\/td><td[^>]*>12 %</);
});

test("the Russian shot caption describes increasing dots without claiming proportionality", async () => {
  await select("ru");
  const shots = [0.04, 0.16, null].map((xg, id) => ({
    id: String(id), matchId: "m", x: 94 - id, y: 51, xg, coordinateFrame: "acting_ltr",
  }));
  const html = draw("SeasonShots", { shots });
  const radii = Array.from(html.matchAll(/<circle class="dot"[^>]* r="([^"]+)"/g), (m) => Number(m[1]));
  assert.equal(radii.length, 3);
  assert.ok(radii[1] > radii[0] && (radii[1] / radii[0]) ** 2 < 4);
  assert.equal(radii[2], 0.76);
  assert.match(html, /Чем выше известный xG, тем крупнее точка/);
});

function network(forward, back) {
  const nodes = ["Alex", "Bo"].map((id, i) => ({ player: { id, name: id }, avg_x: 30 + 30 * i, avg_y: 35 }));
  const edges = [forward, back].map((passes, i) => ({ from: nodes[i].player, to: nodes[1 - i].player, passes }));
  return draw("MatchPassNetwork", { match, networks: [{ team: match.home, nodes, edges }] });
}

for (const [lang, one, many] of [["fr", "passe", "passes"], ["pt", "passe", "passes"]]) {
  test(`${lang} network controls say each direction's own count`, async () => {
    await select(lang);
    const graph = network(1, 2);
    const label = graph.match(/data-edge="[^"]+"[^>]*aria-label="([^"]+)"/)[1];
    assert.ok(label.includes("1 " + one + " · "), label);
    assert.ok(label.endsWith("2 " + many), label);
    assert.match(graph, /data-node="Alex"[^>]*aria-label="Alex[^"]*1 passe [^"]*2 passes"/);
    assert.match(graph, /data-node="Bo"[^>]*aria-label="Bo[^"]*2 passes [^"]*1 passe"/);
    const solo = network(1, 0);
    assert.match(solo, /· 1 passe</);
    assert.match(solo, /data-node="Bo"[^>]*aria-label="Bo[^"]*0 passe [^"]*1 passe"/);
  });
}

test("the two French activity counts are independent in the spoken grid label", async () => {
  await select("fr");
  const html = draw("MatchSummaryTrends", { match, cells: [{ home: 1, away: 2 }] }, "Activity");
  assert.match(html, /aria-label="Home 1 action · Away 2 actions"/);
});

test("the completed-pass caption agrees with the number displayed", async () => {
  await select("fr");
  const traces = [{ ...play.actions[0], player: "p" }];
  const html = draw("MatchPassNetwork", { match, measured: { traces } });
  assert.match(html, /1 passe réussie sur 1/);
});

test("Russian passes in a triangle and pair use singular, few and teen forms", async () => {
  await select("ru");
  const players = ["A", "B", "C"].map((name) => ({ name }));
  for (const [total, pair, expected] of [[73, 41, ["73 передачи", "41 передача"]], [114, 11, ["114 передач", "11 передач"]]]) {
    const id = { triangle: { passes: total, players }, pair: { passes: pair, players: players.slice(0, 2) } };
    const html = draw("ClubPassingTriangle", { id });
    assert.deepEqual(Array.from(html.matchAll(/<dd>(.*?)<\/dd>/g), (m) => m[1].replace(/<[^>]+>/g, "")), expected);
  }
});

test("the Russian sequence and pitch describe a single identified action and pass", async (t) => {
  await select("ru");
  const { default: Reading, PlayerPassOrigins } = load("components/PlayerMatchReading.jsx");
  const page = openPage(t);
  const row = { teamId: "h", matchId: "m", minutes: 90, positionId: 85, passesAccurate: 1 };
  const props = { row, rows: [row], profile: { rows: [row], name: "Alex Cole" }, match: { ...match, status: "finished" }, nameOf: String };
  const open = async (component, pick) => {
    const region = (await page.mount(component, props)).find(pick);
    const panel = await page.mount(region.type, region.props);
    await panel.fire(el => el.type === "details", "onToggle", { currentTarget: { open: true } });
    return panel.html();
  };
  const sequence = await open(Reading, el => el.props.player === props.profile.name);
  const map = await open(PlayerPassOrigins, el => el.props.row === row);
  assert.match(sequence, /1 распознанное действие/);
  assert.match(map, /1 \/ 1 передача на схеме/);
});

const charts = tree({
  "i18n/I18nProvider.jsx": { useI18n: () => language },
  "i18n/engine.js": engine,
  "i18n/tools.js": { useTools: () => ({ tl: String, ready: true }) },
  "hooks/FootballContext.jsx": { useFootballData: () => ({ season: "2025/2026", data: { matches: [] } }) },
  "hooks/useAgeCurves.js": () => new Map(),
  "hooks/useBoxWidth.js": () => [null, 640],
  "services/club-scout.js": { useEuropeLevels: () => ({}) },
  "services/power-ranking.js": { useWholeRanking: () => ({}) },
  "components/PlanGate.jsx": () => null,
  "components/analysis-boards.jsx": {},
  "components/analysis-styles.js": { analysisStyles: "" },
});

const goal = { isGoal: true, xg: 0.4, x: 8, y: 29, outcome: "goal" };
const miss = { ...goal, isGoal: false, outcome: "saved" };
const samples = [[goal], [miss], [goal, miss], [goal, goal]];

test("Portuguese team charts give each shot and goal total its own label", async () => {
  await select("pt");
  const { ShotPair } = charts("components/ClubScoutUI.jsx");
  for (const shots of samples) {
    const mapFor = shots.map((shot, id) => ({ ...shot, id }));
    const profile = { matches: 1, totalMatches: 1, mapFor, mapAgainst: [] };
    const html = renderToStaticMarkup(React.createElement(ShotPair, { profile, own: "Home" }));
    const label = html.match(/aria-label="(Home[^"]+)"/)[1];
    assert.ok(label.includes("Chutes: " + shots.length + " · "), label);
    assert.ok(label.endsWith("Gols: " + shots.filter(s => s.isGoal).length), label);
  }
});

test("Portuguese finishing chances state the goal threshold separately from the sample", async () => {
  await select("pt");
  const PlayerAnalysis = charts("components/PlayerAnalysis.jsx").default;
  for (const shots of samples) {
    const props = { shots, id: "p", name: "Alex", profile: { rows: [] }, view: "analysis" };
    const html = renderToStaticMarkup(React.createElement(PlayerAnalysis, props));
    const goals = shots.filter(s => s.isGoal).length;
    assert.ok(html.includes("essa marca de gols (" + goals + "). Finalizações na amostra: " + shots.length + "."));
    assert.ok(html.includes(">Gols: " + goals + "</text>"));
    if (shots.length === 1 && goals === 1) assert.match(html, /40\s*%/);
  }
});

test("the style comparison shows improvements only when the values change", async () => {
  await select("es");
  const row = { trait: "attack", matches: 4, xgFor: 1, xgAgainst: 1, ppg: 1 };
  const card = (xgForDelta, xgAgainstDelta) =>
    draw("MatchStyleSection", { match, similarSides: { home: [{ ...row, xgForDelta, xgAgainstDelta }] } }, "SimilarSidesCard");
  const arrows = html => Array.from(html.matchAll(/<span class="delta (dg|db)">([▲▼])/g), ([, tone, arrow]) => tone + arrow);
  assert.deepEqual(arrows(card(0.5, -0.5)), ["dg▲", "dg▲"]);
  assert.deepEqual(arrows(card(-0.5, 0.5)), ["db▼", "db▼"]);
  assert.deepEqual(arrows(card(0, -0)), []);
  assert.deepEqual(arrows(card(null, undefined)), []);
});
