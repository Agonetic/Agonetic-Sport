// One xG per match (docs/FAILURE_MODES_MATCH_XG.md), written before the code.
import test from "node:test";
import assert from "node:assert/strict";
import * as summary from "../dashboard/frontend/src/services/match-summary.js";
import { openPage } from "./support/drive-component.mjs";
import { React, compile, defaultI18nStub, renderToStaticMarkup, src } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const shot = (teamId, minute, xg, vegaXg, more = {}) => ({ id: `${teamId}${minute}`, teamId, playerId: "p", playerName: "P", minute, period: minute > 45 ? "SecondHalf" : "FirstHalf", type: "Miss", isGoal: false, isOnTarget: false, situation: "RegularPlay", x: 95, y: 34, xg, vegaXg, ...more });
const SHOTS = [shot("a", 10, 0.5, 0.2), shot("a", 60, 0.4, 0.3, { isGoal: true, type: "Goal", isOnTarget: true }), shot("b", 20, 0.1, 0.4), shot("b", 70, 0.1, 0.4), shot("b", 80, 0.1, 0.1)];
const match = (shots = SHOTS, more = {}) => ({ id: "m", home: { id: "a", name: "A", score: 1, xg: 0.62 }, away: { id: "b", name: "B", score: 0, xg: 0.31 }, shots, coverage: { shots: true, teamStatsReliable: true }, ...more });
const same = (key) => key;
const read = (m) => summary.reviewShots(m, same, same);

test("XG-2 the source's figure for every shot, or Agonetic's for every shot", () => {
  const td = (key) => (key === "match.xgVega" ? "xG Agonetic" : key);
  const full = read(match());
  assert.equal(summary.xgName(full, td), "xG");
  assert.equal(full.xgModel, "xg");
  assert.deepEqual(full.rows.map((r) => r.shotXg).sort(), [0.1, 0.1, 0.1, 0.4, 0.5]);
  const holed = read(match(SHOTS.map((s, i) => (i === 2 ? { ...s, xg: null } : s))));
  assert.equal(holed.xgModel, "vega");
  assert.deepEqual(holed.rows.map((r) => r.shotXg).sort(), [0.1, 0.2, 0.3, 0.4, 0.4]);
  const withoutSource = read(match(SHOTS.map((s) => ({ ...s, xg: null }))));
  assert.equal(summary.xgName(withoutSource, td), "xG Agonetic");
  const total = summary.matchXg(withoutSource, summary.replayShots(withoutSource, { home: 2, away: 3 }));
  assert.deepEqual(total, { home: 0.62, away: 0.31 }, "reliable team totals still take priority");

  const none = read(match(SHOTS.map((s, i) => ({ ...s, xg: i ? s.xg : null, vegaXg: i === 1 ? null : s.vegaXg }))));
  assert.equal(none.xgModel, null);
  assert.ok(none.rows.every((r) => r.shotXg === null));
});

test("XG-1 and XG-4 a match's total is the team figure, or the shots' without one", () => {
  const review = read(match()), counts = { home: 2, away: 3 }, replay = summary.replayShots(review, counts);
  assert.deepEqual(summary.matchXg(review, replay), { home: 0.62, away: 0.31 });
  const near = (total, home, away) => { assert.ok(Math.abs(total.home - home) < 1e-9 && Math.abs(total.away - away) < 1e-9, JSON.stringify(total)); };
  for (const more of [{ coverage: { shots: true, teamStatsReliable: false } }, { home: { ...match().home, xg: null } }]) {
    const other = read(match(SHOTS, more));
    near(summary.matchXg(other, summary.replayShots(other, counts)), 0.9, 0.3);
  }
  assert.equal(summary.matchXg(read(match([], { home: { id: "a", score: 0 }, away: { id: "b", score: 0 } })), null), null);
});

test("XG-6 the headline compares the totals on show", () => {
  const replay = { total: { home: 0.9, away: 1.2 }, counts: { home: 5, away: 9 } };
  assert.equal(summary.creationComparison(replay), null);
  const said = summary.creationComparison(replay, { home: 1.5, away: 1.2 });
  assert.deepEqual([said.side, said.gap.toFixed(2), said.fewer], ["home", "0.30", 4]);
});

test("XG-7 an own goal has no xG and leaves the match whole", () => {
  const review = read(match([...SHOTS, shot("b", 88, null, null, { isOwnGoal: true, isGoal: true, type: "OwnGoal" })], { home: { id: "a", name: "A", score: 2, xg: 0.62 } }));
  assert.equal(review.xgModel, "xg");
  assert.equal(review.rows.find((r) => r.ownGoal).shotXg, null);
});

// The « Menace » view as the « Analyses » tab draws it, on what the address asks.
async function threatXg(address) {
  const quiet = new Proxy({}, { get: (_, name) => (name === "__esModule" ? true : () => null) });
  const modules = async (...files) => Object.fromEntries(await Promise.all(files.map(async (f) => [`../services/${f}.js`, await src(`services/${f}.js`)])));
  const MatchThreat = (await compile("components/MatchThreat.jsx", {
    ...(await modules("analysis-models", "match-lens", "threat-map", "match-xg")),
    "./HomeCommon.jsx": { clubLabel: (name) => name },
    "./UI.jsx": quiet,
    "./analysis-kit.jsx": {
      Analysis: ({ children }) => children,
      Block: ({ id, children }) => (id === "threat-goal" ? children : null),
      Ratio: ({ label, home, away }) => (label === "xG" ? `${home.toFixed(2)} – ${away.toFixed(2)}` : null),
      Findings: () => null, Legend: () => null, Chart: () => null, Face: () => null, fmt: String, percent: String,
    },
  })).default;
  const review = read(match());
  const actions = [{ id: "p", kind: "pass", side: "home", period: 1, at: 60, x: 50, y: 50, ex: 80, ey: 50, complete: true, ok: true, chain: 0, seq: 0, name: "P" }];
  review.rows.forEach((row, i) => actions.push({ id: row.id, kind: "shot", side: row.side, period: row.minute > 45 ? 2 : 1, at: row.minute * 60, x: 90, y: 50, chain: i + 1, seq: i + 1, name: "P" }));
  const data = { actions, markers: [], surface: Array.from({ length: 96 }, (_, i) => (i % 12) / 100), finishes: review.rows.map((row) => { const end = actions.find((a) => a.id === row.id); return { id: row.id, row, end, steps: [end] }; }) };
  const { default: MatchAnalyses } = await compile("components/MatchAnalyses.jsx", {
    // The view asked by the address, which the page reads once shown, and the views it loads apart.
    react: { ...React, useState: (first) => React.useState(first ?? "threat"), lazy: () => MatchThreat },
    ...(await modules("match-lens", "match-summary", "match-turns", "match-tabs", "forecasts", "format")),
    "../services/resources.js": { useResource: () => ({ loading: false, value: null }) },
    "../hooks/FootballContext.jsx": { useFootballData: () => ({}) },
    "../hooks/useMatchSection.js": { __esModule: true, default: () => ({ loading: false, data: null }) },
    "../hooks/useMatchAnalysis.js": { __esModule: true, RESERVED: { threat: "network" }, topics: { threat: "analysis.threat.tab" }, default: () => ({ locked: false, sold: true, reads: {}, available: {}, pending: {} }) },
    "next/navigation": { useSearchParams: () => new URLSearchParams(address) },
    "lucide-react": quiet,
    "./MatchPhases.jsx": { __esModule: true, default: () => null, useEventWindows: () => ({ data, loading: false, read: {} }) },
    "./MatchStudio.jsx": { ...quiet, impactPoints: () => [] },
    ...Object.fromEntries(["./UI.jsx", "./Hint.jsx", "./SelectPill.jsx", "./PlanGate.jsx", "./HoverCard.jsx", "./HomeCommon.jsx", "./MatchLens.jsx", "./ShotZones.jsx", "./MatchRewind.jsx", "./MatchPassNetwork.jsx", "./MatchInterpretation.jsx"].map((name) => [name, quiet])),
    "./match-lens-styles.js": { lensStyles: "" },
    "./match-studio-styles.js": { studioStyles: "" },
  });
  return renderToStaticMarkup(React.createElement(MatchAnalyses, { match: review.match, review })).match(/\d\.\d\d – \d\.\d\d/)?.[0];
}

test("XG-1 and XG-5 « Menace » gives the team figure over the whole match, the shots' sum over a part of it", async () => {
  assert.equal(await threatXg(""), "0.62 – 0.31");
  assert.equal(await threatXg("period=second"), "0.40 – 0.20");
});

// Tottenham – Bournemouth, 2026/2027: 1.10 – 1.22 for the teams, 1.59 – 0.62 for their shots, four of them at 11'.
const spurs = (more = {}) => match(
  [...[0.5, 0.2, 0.12, 0.08].map((xg, i) => shot("a", 11, xg, xg, { id: `corner${i}` })), shot("a", 30, 0.3, 0.3), shot("a", 60, 0.39, 0.39), shot("b", 70, 0.31, 0.31), shot("b", 80, 0.31, 0.31)],
  { home: { id: "a", name: "A", score: 0, xg: 1.1 }, away: { id: "b", name: "B", score: 0, xg: 1.22 }, status: "finished", ...more },
);

test("XG-3 the summary's shots and same-minute chances name the measure they give", async () => {
  const [clock, shots, forecasts] = await Promise.all(["match-clock", "match-shots", "forecasts"].map((file) => src(`services/${file}.js`)));
  const text = { "../services/match-summary.js": summary, "../services/match-clock.js": clock, "../services/match-shots.js": shots, "../services/forecasts.js": forecasts, "../services/format.js": { number: (n, digits) => n.toFixed(digits) } };
  const parts = { "./HomeCommon.jsx": { clubLabel: (name) => name, shotMinute: (row) => `${row.minute}′` }, "./UI.jsx": { Media: () => null, Modal: () => null }, "./Icon.jsx": () => null };
  const Shots = await compile("components/MatchSummaryShots.jsx", { ...text, ...parts });
  const { MatchStory } = await compile("components/MatchSummaryTrends.jsx", {
    ...text, ...parts, "./MatchSummaryShots.jsx": Shots, "./Hint.jsx": { Hint: () => null }, "./MatchMomentum.jsx": () => null, "../hooks/useBoxWidth.js": () => [null, 710],
    "./MatchWinProbability.jsx": { __esModule: true, default: () => null, spreadChips: (at) => at }, "../hooks/useMatchSection.js": () => ({ data: null }), "../services/match-momentum.js": { momentumPanels: () => null },
  });
  const names = (xg) => {
    const review = read(match([...SHOTS, shot("a", 10, xg, 0.15, { id: "again" })]));
    const windowed = summary.shotWindow(review, "all", review.xgModel), active = windowed.rows[0], draw = (part, props) => renderToStaticMarkup(React.createElement(part, { match: review.match, review, windowed, active, period: "all", pick: () => {}, ...props }));
    const story = draw(MatchStory, { periods: [], hasVega: review.xgModel === "vega", hasRaw: true, mode: review.xgModel, goalChanges: new Map() });
    const burst = draw(Shots.Moment, { changes: new Map() }).match(/ms-burst.*?· (.*?) ?<(?:span|\/div)>/)[1];
    return [story.match(/data-shot="again".*?<title>.*? · ([^·]*?)<\/title>/)[1], burst];
  };
  assert.deepEqual(names(null), ["0.150 xG Agonetic", "0.35 xG Agonetic"]);
  assert.deepEqual(names(0.25), ["0.250 xG", "0.75 xG"]);
  // XG-1: what the four shots of 11' are of the team's 1.10, and nothing of a team figure they reach by themselves.
  const words = (xg) => {
    const review = read(spurs({ home: { id: "a", name: "A", score: 0, xg } })), windowed = summary.shotWindow(review, "all", "xg");
    return renderToStaticMarkup(React.createElement(Shots.Moment, { period: "all", review, windowed, active: windowed.rows[0], pick() {}, changes: new Map() })).match(/class="ms-burst".*?<\/div>/)[0].replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
  };
  assert.match(words(1.1), /0\.90 xG .*82 % des xG/);
  assert.match(words(0.85), /0\.90 xG/);
  assert.doesNotMatch(words(0.85), /%|null/);
});

test("XG-1 and XG-5 a minute's shots are a part of the total on show: the team figure, or their own sum over a half", () => {
  const share = (game, period = "all", model) => { const review = read(game), windowed = summary.shotWindow(review, period, model ?? review.xgModel); return summary.chanceMinute(windowed, windowed.rows[0]).share; };
  assert.equal(share(spurs()), 82, "0.90 of 1.10, not of the 1.59 its shots add up to");
  assert.equal(share(spurs(), "FirstHalf"), 75, "0.90 of the half's 1.20");
  assert.equal(share(spurs({ coverage: { shots: true, teamStatsReliable: false } })), 57, "no team figure: 0.90 of 1.59");
  const own = spurs();
  assert.equal(share({ ...own, shots: own.shots.map((s) => ({ ...s, xg: null })) }), 57, "Agonetic's figures are not a part of the source's");
  assert.equal(share(spurs({ home: { id: "a", name: "A", score: 0, xg: 0.85 } })), null, "a part cannot be more than the whole");
});

// « Analyses », « Occasions »: « Part de la meilleure séquence 56,5 » stood above « 82 % des xG de l'équipe » for the same
// four shots, and « xG hors penalty 1,59 » under an xG of 1.10. Everything there is a part of the total it opens with.
test("XG-1 and XG-5 « chance quality » gives each part of the total it shows", () => {
  const load = tree({
    "i18n/I18nProvider.jsx": defaultI18nStub, "components/SettingsPicker.jsx": { __esModule: true, default: () => null },
    "components/UI.jsx": { Media: () => null }, "components/Hint.jsx": { Hint: () => null, Term: ({ children }) => children },
  });
  const Interpretation = load("components/MatchInterpretation.jsx").default;
  const draw = (game, { partial = false, vega = false } = {}) => {
    const shots = game.shots.map((s) => ({ ...s, ...(vega && { xg: null }) })), review = read({ ...game, shots });
    // The possession of each shot, as match-lens.js reads it: here, one for each side and minute.
    review.rows.forEach((row) => { row.chain = row.minute; });
    const full = summary.replayShots(review, { home: 6, away: 2 }, [], true);
    const html = renderToStaticMarkup(React.createElement(Interpretation, { match: review.match, teams: [], review, full, corrected: true, partial }));
    const pair = (stat) => html.match(new RegExp(`data-stat="${stat}"><b>(.*?)</b><span>.*?</span><b>(.*?)</b>`))?.slice(1).map((n) => n.replace(",", "."));
    return { pair, share: html.match(/ma-highlight.*?<small>(\d+) % des xG/)?.[1] ?? null, name: html.match(/data-stat="xg"><b>.*?<span>(.*?)<\/span>/)[1] };
  };
  // Six shots of A in three possessions, the one of the four corners at 0.90, and a penalty of 0.30 at 30'.
  const game = spurs(), shots = game.shots.map((s) => (s.minute === 30 ? { ...s, situation: "Penalty" } : s));
  const whole = draw({ ...game, shots });
  assert.deepEqual([whole.pair("xg"), whole.pair("sum"), whole.share], [["1.10", "1.22"], ["1.59", "0.62"], "82"]);
  assert.deepEqual([whole.pair("possessions"), whole.pair("average")], [["3", "2"], ["0.37", "0.61"]], "1.10 over three possessions");
  assert.deepEqual(whole.pair("peak"), ["81.8", "25.4"], "the share of the sentence under it");
  assert.deepEqual(whole.pair("npxg"), ["0.80", "1.22"], "1.10 less the penalty's 0.30");

  const part = draw({ ...game, shots }, { partial: true });
  assert.deepEqual([part.pair("xg"), part.pair("sum"), part.share], [["1.59", "0.62"], undefined, "57"], "a part of the match: its own shots");
  assert.deepEqual([part.pair("average"), part.pair("peak"), part.pair("npxg")], [["0.53", "0.31"], ["56.6", "50.0"], ["1.29", "0.62"]]);

  const own = draw({ ...game, shots }, { vega: true });
  assert.deepEqual([own.pair("xg"), own.name, own.share], [["1.10", "1.22"], "xG", "57"], "Agonetic's shots are not a part of the source's figure");
  assert.equal(own.pair("peak")[0], "56.6");

  const more = draw({ ...game, home: { ...game.home, xg: 0.85 } });
  assert.deepEqual([more.share, more.pair("peak")], [null, ["—", "25.4"]], "shots that alone reach the team's figure are given no part of it");
});

test("XG-9 the board adds the shots up while it plays, and ends on the match's xG", async (t) => {
  const page = openPage(t), none = { __esModule: true, default: () => ({ data: null, loading: false, read: {} }) };
  const load = tree({
    "i18n/I18nProvider.jsx": defaultI18nStub, "i18n/tools.js": { useTools: () => ({ ready: true, tl: (key) => key }) },
    "hooks/FootballContext.jsx": { useFootballData: () => ({}) }, "hooks/useAccess.js": { useAccess: () => "locked" },
    "hooks/useMatchSection.js": none, "hooks/useMatchPlayerStats.js": none, "hooks/useWidth.js": { __esModule: true, default: () => [null, 640] },
    "services/match-grades.js": { useMatchGrades: () => new Map() }, "components/HomeCommon.jsx": { lastName: String },
    "components/UI.jsx": { Segments: () => null, Missing: () => null, Media: () => null, Grade: () => null, Skeleton: () => null },
    "components/PlanGate.jsx": { __esModule: true, default: () => null, LockMark: () => null },
  });
  const Board = load("components/MatchBoard.jsx").default;
  const open = async (game) => {
    const board = await page.mount(Board, { match: game, review: read(game) });
    const tile = (name) => renderToStaticMarkup(board.find((node) => node.type?.name === name));
    return {
      go: (minute) => React.act(async () => board.find((node) => node.type?.name === "Controls").props.head.go(minute)),
      total: () => tile("Xg").match(/\d[.,]\d\d(?=<\/b><small)/g).map((n) => n.replace(",", ".")),
      name: () => tile("Xg").match(/<h3>(.*?)<\/h3>/)[1],
      beside: () => tile("Xg").match(/<\/h3>(.*?)<\/header>/)[1].replace(/<[^>]*>/g, "").replaceAll(",", "."),
      soFar: () => tile("SoFar").match(/<b>([^<]*)<\/b><span>(xG[^<]*|board\.xg[^<]*)<\/span><b>([^<]*)<\/b>/).slice(1).map((n) => n.replace(",", ".")),
    };
  };
  const board = await open(spurs());
  assert.deepEqual([board.total(), board.soFar()], [["1.10", "1.22"], ["1.10", "board.xg", "1.22"]], "full time: the figure of every other tab");
  assert.equal(board.beside(), "Somme des tirs 1.59 – 0.62", "what the curve reaches has its own name");
  await board.go(45);
  assert.deepEqual([board.total(), board.soFar()], [["1.20", "0.00"], ["1.20", "board.xg · Somme des tirs", "0.00"]], "at 45': the shots so far");
  assert.equal(board.beside(), "Somme des tirs");
  // Added time is still the match: the team figure waits for the end of its clock.
  const late = await open(spurs({ shots: [...spurs().shots, shot("b", 90, 0.2, 0.2, { minuteAdded: 4 })] }));
  await late.go(90);
  assert.deepEqual([late.total(), late.beside()], [["1.59", "0.62"], "Somme des tirs"], "at 90', with four minutes to play");

  const close = await open(spurs({ home: { id: "a", name: "A", score: 0, xg: 1.6 }, away: { id: "b", name: "B", score: 0, xg: 0.61 } }));
  assert.deepEqual([close.total(), close.beside(), close.soFar()[1]], [["1.60", "0.61"], "", "board.xg"], "the two agree: one total, one name");
  const alone = await open(spurs({ home: { id: "a", name: "A", score: 0 }, away: { id: "b", name: "B", score: 0 } }));
  assert.deepEqual([alone.total(), alone.beside()], [["1.59", "0.62"], ""], "XG-4: no team figure, the shots' sum");
  const blind = await open(spurs({ shots: spurs().shots.map((s) => ({ ...s, xg: null, vegaXg: null })) }));
  assert.deepEqual([blind.total(), blind.beside()], [["1.10", "1.22"], ""], "no shot has an xG: no sum to name");

  // XG-3: on Agonetic's figures, the sum has their name while it plays, and the match's own is the source's.
  const own = await open(spurs({ shots: spurs().shots.map((s) => ({ ...s, xg: null })) }));
  assert.deepEqual([own.name(), own.total(), own.beside()], ["board.xg", ["1.10", "1.22"], "xG Agonetic 1.59 – 0.62"]);
  await own.go(45);
  assert.deepEqual([own.name(), own.soFar(), own.beside()], ["xG Agonetic", ["1.20", "xG Agonetic", "0.00"], ""]);
  const without = await open(spurs({ home: { id: "a", name: "A", score: 0 }, away: { id: "b", name: "B", score: 0 }, shots: spurs().shots.map((s) => ({ ...s, xg: null })) }));
  assert.deepEqual([without.name(), without.total(), without.soFar()[1]], ["xG Agonetic", ["1.59", "0.62"], "xG Agonetic"]);
});
