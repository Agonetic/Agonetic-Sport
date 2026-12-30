// An xG the source never measured is missing, not 0 (docs/FAILURE_MODES_MATCH_XG.md, XG-10).
// Seen on 30 December 2026: 257 of the 740 finished European matches of the season came with 0 for both teams and every
// player, goals or not, and the site averaged those zeros with the matches that were measured.
//
// Failure modes (written before the code):
//  U1 a player's xG and xA per 90 divided by the minutes of such a match → over the matches that have one, on his page
//     and in his report. His goals there keep every minute: the source does name the scorers of such a match, and no
//     one else, so a player it gives no goal had none.
//  U2 a club's xG per match before a match                                → the same.
//  U3 « xG 0–0 » in the description and the share image of a 5–1          → nothing about the xG.
//  U4 the league's list, its table and the day's analysis: the model's [0, 1, 0] taken for a proof → no xG, no result
//     « against the chances ».
//  U5 shots counted, but only the goals, beside an xG of 0–0              → not measured either: in the match's record,
//     its statistics by period, its players' and the card of one of them, his 0 shot when he made a goal included.
//  U6 a real zero: a team without a shot, or a match whose shots were counted, at none → kept.
//  U7 the same answer read twice, or one without any match               → unchanged.
import test from "node:test";
import assert from "node:assert/strict";
import { AsyncLocalStorage } from "node:async_hooks";
import { React, defaultI18nStub, renderToStaticMarkup } from "./support/render-component.mjs";
import { alone, mount, tree } from "./support/render-tree.mjs";

// As Next's server does before anything else is loaded (page-read.test.mjs).
globalThis.AsyncLocalStorage ??= AsyncLocalStorage;
const src = (path) => import(`../dashboard/frontend/src/${path}`);
const { mergeActorPages, readCompact, readCompactPages } = await src("services/compact-reads.js");
const { aggregateSeason, seasonMetric } = await src("services/season-player.js");
const { clubMetric, clubSummary } = await src("services/club-analysis.js");
const { completeFixtures } = await src("services/fixture-pages.js");
const { leagueReview } = await src("services/league-review.js");
const { matchVerdict } = await src("services/day-review.js");
const { navMatch } = await src("services/match-nav.js");
const { json } = await src("services/resources.js");
const { measuredFamily } = await src("services/match-xg.js");
const { playerRows } = await src("services/match-tabs.js");
const { pageReader } = await src("server/page-read.js");
const { prepareEntityBootstrap } = await src("server/entity-bootstrap.js");
const { entityMetadata } = await src("server/seo.js");
const { apiGet, buildMatchReport, buildPlayerReport } = await src("server/report-data.js");

const answer = (body) => new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });
const near = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-9, `${actual} != ${expected}`);

const CLUB = "t_2pkWY0",
  PLAYER = "p_4GQXDe";
/** A match's record as /api/read and /summary give it: `xg` and `shots` of the club, at home, then of its opponent. */
const record = (id, date, score, xg, shots = [null, null]) => ({
  id,
  season: "2026/2027",
  leagueId: "l_2WZ2tt",
  league: "Conference League",
  date,
  status: "finished",
  home: { id: CLUB, name: "Hibernian FC", score: score[0], xg: xg[0], shots: shots[0] },
  away: { id: "t_3CeUfH", name: "KAA Gent", score: score[1], xg: xg[1], shots: shots[1] },
  shots: [],
  outcome: xg[0] || xg[1] ? [0.6, 0.2, 0.2] : [0, 1, 0],
  stats: [
    { key: "expected_goals", home: xg[0], away: xg[1], format: "double" },
    { key: "expected_goals_non_penalty", home: xg[0], away: xg[1], format: "double" },
    { key: "yellow_cards", home: 1, away: 5, format: "integer" },
  ],
  coverage: { teamStatsReliable: true, xg: true, xa: true },
});
const row = (matchId, date, minutes, more) => ({
  id: `${matchId}:${PLAYER}`, playerId: PLAYER, name: "Martin Boyle", teamId: CLUB, matchId, date, minutes, ...more,
});
/** Two matches measured, one that never was: the source gives its zeros to every player, and goals to the scorers alone. */
const read = () => ({
  meta: { generation: "g1" },
  pagination: { page: 1, pages: 1, limit: 100, total: 3, generation: "g1" },
  data: {
    matches: [
      record("m_v0762158", "2026-08-20", [0, 0], [0, 0]),
      record("m_000001", "2026-09-06", [1, 0], [1.5, 0.5], [12, 6]),
      record("m_000002", "2026-09-13", [0, 2], [0.9, 1.7], [9, 14]),
    ],
    fixtures: [],
    appearances: [
      row("m_v0762158", "2026-08-20", 90, { xg: 0, xa: 0 }),
      row("m_000001", "2026-09-06", 90, { xg: 0.5, xa: 0.2, shots: 3, goals: 1, assists: 0 }),
      // A measured match he did not shoot in: his zeros are his own.
      row("m_000002", "2026-09-13", 45, { xg: 0, xa: 0.1, shots: 0, goals: 0, assists: 0 }),
    ],
  },
});
const actor = async (kind) => {
  const result = await readCompactPages(kind, { season: "2026/2027", generation: "g1" }, { fetcher: async () => answer(read()) });
  return mergeActorPages(result, { storage: "aws-relational" }, "2026/2027");
};

test("U1 a player's xG per 90 minutes leaves out the matches without an xG", async () => {
  const data = await actor("player");
  const profile = aggregateSeason(data.appearances, PLAYER);
  assert.equal(profile.minutes, 225);
  near(seasonMetric(profile, "xg", "per90").value, (0.5 * 90) / 135);
  near(seasonMetric(profile, "xa", "per90").value, (0.3 * 90) / 135);
});

test("U1 his report leaves them out too, for his xG alone", async () => {
  const season = async (matches) => {
    const body = read(),
      kept = new Set(matches);
    body.data.appearances = body.data.appearances.filter((a) => kept.has(a.matchId));
    const given = await apiGet("/api/read/player", {}, { fetchImpl: async () => answer(body) });
    return buildPlayerReport({ id: PLAYER, season: "2026/2027", read: given }).seasonStats;
  };
  const all = await season(["m_v0762158", "m_000001", "m_000002"]);
  assert.deepEqual([all.matches, all.minutes], [3, 225]);
  assert.deepEqual([all.totals.xg, all.per90.xg, all.totals.xa, all.per90.xa], [0.5, 0.33, 0.3, 0.2]);
  assert.deepEqual([all.totals.goals, all.per90.goals], [1, 0.4], "one goal in 225 minutes, not in 135");
  const none = await season(["m_v0762158"]);
  assert.deepEqual([none.minutes, none.totals.xg, none.per90.xg, none.totals.xa], [90, null, null, null]);
  assert.deepEqual([none.totals.goals, none.per90.goals, none.totals.assists], [0, 0, 0]);
  const empty = await season([]);
  assert.deepEqual([empty.minutes, empty.totals.xg, empty.per90.xg, empty.totals.goals], [0, 0, null, 0]);
});

test("U2 a club's xG per match before a match leaves them out too", async () => {
  const club = clubSummary(await actor("club"), CLUB);
  assert.equal(club.matches, 3);
  near(clubMetric(club, "xgFor").value, (1.5 + 0.9) / 2);
  near(clubMetric(club, "xgAgainst").value, (0.5 + 1.7) / 2);
});

const MANIFEST = {
  storage: "aws-relational",
  publicationVersion: "g1",
  defaultSeason: "2026/2027",
  seasons: [{ id: "2026/2027", chunks: [] }],
  capabilities: { navSeasonFixtures: true, compactReads: {} },
};
/** What the site's server says of a match in the page's head and on its share image. */
async function shared(t, match) {
  t.mock.method(globalThis, "fetch", async (url) =>
    answer(String(url).includes("/manifest") ? MANIFEST : { data: { state: "ready", match } }),
  );
  const fetchJson = pageReader({ origin: "https://api.test", headers: () => ({}), budgetMs: 1000, revalidate: 60 });
  const made = await prepareEntityBootstrap("match", new URLSearchParams({ id: match.id }), fetchJson);
  return { seo: made.entityReady.seo, text: entityMetadata("match", match.id, made.entityReady, "fr").description };
}

test("U3 the description and the share image of a match say nothing of an xG nobody measured", async (t) => {
  const blind = await shared(t, record("m_v0799650", "2026-07-22", [5, 1], [0, 0]));
  assert.deepEqual([blind.seo.homeXg, blind.seo.awayXg], [null, null]);
  assert.match(blind.text, /5.1/);
  assert.doesNotMatch(blind.text, /xG/);
  const known = await shared(t, record("m_000001", "2026-09-06", [1, 0], [1.5, 0.5], [12, 6]));
  assert.match(known.text, /xG 1\.5–0\.5/);
});

test("U3 so does the page made from the last answer the site kept", async (t) => {
  t.mock.method(globalThis, "fetch", async () => answer({ data: { state: "ready", match: record("m_v0799650", "2026-07-22", [5, 1], [0, 0]) } }));
  const kept = new Map(),
    // A copy each time, as the hosting's store gives: what was cleared once is not cleared there.
    store = { get: async (key) => structuredClone(kept.get(key)), set: async (key, value) => void kept.set(key, structuredClone(value)) },
    path = "/api/matches/m_v0799650/summary",
    fetchJson = pageReader({ origin: "https://api.test", headers: () => ({}), budgetMs: 1000, revalidate: 60, store });
  const seen = [(await fetchJson(path, { last: true })).data.match, (await fetchJson(path, { last: true })).data.match, (await fetchJson.kept(path, 3600)).body.data.match];
  assert.deepEqual(seen.map((m) => [m.home.xg, m.away.xg]), [[null, null], [null, null], [null, null]]);
});

/** A row of /api/fixtures/season?detail=nav: no shots in it. */
const listed = (id, score, xg, outcome) => ({
  id, date: "2026-07-22", status: "finished", home_team: { id: "a", name: "A" }, away_team: { id: "b", name: "B" },
  score_home: score[0], score_away: score[1], xg_home: xg[0], xg_away: xg[1], outcome,
});
const season = async (t, league, rows) => {
  t.mock.method(globalThis, "fetch", async () => answer({ data: { matches: rows }, meta: { generation: "g1" } }));
  return completeFixtures({ league, season: "2026/2027" }, { manifest: MANIFEST, nav: true });
};

test("U4 two zeros and the draw the model makes of them are no measure in the list, the table and the day's analysis", async (t) => {
  const [five, none] = await season(t, "l_u4", [
    listed("m_v0799650", [5, 1], [0, 0], [0, 1, 0]),
    listed("m_v0762158", [0, 0], [0, 0], [0, 1, 0]),
  ]);
  for (const match of [five, none]) {
    assert.deepEqual([match.xg_home ?? null, match.xg_away ?? null], [null, null]);
    const verdict = matchVerdict(navMatch(match));
    assert.deepEqual([verdict.earned, verdict.contradicts], [null, null]);
  }
  for (const club of leagueReview([five])) assert.equal(club.log[0].xpts, null);
});

/** A match's statistics, as /stats gives them, and one of its players, as /players and /players/display do. */
const team = (home, away, shots, more = []) => ({
  match_id: "m_v0761877",
  periods: [{ period: "All", groups: [
    { group_name: "xG", items: [{ key: "expected_goals", home, away }, { key: "expected_goals_non_penalty", home, away }] },
    { group_name: "Shots", items: [{ key: "total_shots", home: shots[0], away: shots[1] }] },
  ] }, ...more],
});
const keys = (data) => data.periods.flatMap((p) => p.groups.flatMap((g) => g.items.map((i) => i.key)));
const player = (id, stats) => ({
  player: { id }, team_id: CLUB, stats: [{ stats: Object.fromEntries(Object.entries(stats).map(([key, value]) => [key, { key, stat: { value } }])) }],
});
// Noah 3-2 Olimpija: a shot counted for each scorer, none for who gave him the ball, and nothing of the others.
const eleven = () => [
  player("scorer", { expected_goals: 0, expected_assists: 0, goals: 1, total_shots: 1 }),
  player("passer", { expected_goals: 0, expected_assists: 0, total_shots: 0 }),
  player("other", { expected_goals: 0, expected_assists: 0, xg_and_xa: 0, minutes_played: 90 }),
];

test("U5 shots that are only the goals do not make a measure of an xG of 0-0", async (t) => {
  const given = team("0.00", "0.00", ["3", "2"], [{ period: "First", groups: [{ group_name: "xG", items: [{ key: "expected_goals", home: "0.00", away: "0.00" }] }] }]),
    kept = structuredClone(given);
  assert.deepEqual(keys(measuredFamily(given)), ["total_shots"]);
  assert.equal(measuredFamily(given).periods.length, 1, "a period with nothing left is no period");
  assert.deepEqual(given, kept, "the answer itself is left as it came");
  for (const list of [eleven(), eleven().slice(1)])
    assert.deepEqual(playerRows(list).map((r) => [r.xg, r.xa]), list.map(() => [null, null]));
  // « Toutes les statistiques » of a player's match lists what the source gives.
  assert.deepEqual(measuredFamily(eleven()).map((p) => Object.keys(p.stats[0].stats)), [["goals", "total_shots"], ["total_shots"], ["minutes_played"]]);

  t.mock.method(globalThis, "fetch", async () => answer({ data: { match: record("m_v0761877", "2025-08-28", [3, 2], [0, 0], [3, 2]) } }));
  const { match } = (await json("/api/matches/m_v0761877/summary")).data;
  assert.deepEqual([match.home.xg, match.away.xg, match.outcome ?? null], [null, null, null]);
  assert.deepEqual(match.stats.map((s) => s.key), ["yellow_cards"]);
  assert.deepEqual([match.home.shots, match.away.shots], [3, 2]);
});

test("U5 one side without a figure beside the other's zero is not measured either", async (t) => {
  // Three European matches of August 2021 (m_v0759626) have a zero on one side and nothing on the other.
  for (const xg of [[0, null], [null, 0], [undefined, 0]]) {
    t.mock.method(globalThis, "fetch", async () => answer({ data: { match: record("m_v0759626", "2021-08-05", [1, 1], xg) } }));
    const { match } = (await json("/api/matches/m_v0759626/summary")).data;
    assert.deepEqual([match.home.xg, match.away.xg], [null, null]);
  }
});

/** Draws what the hook of a match's sections gives (hooks/useMatchSection.js), whoever filled the visit's cache. */
const sectionOf = async (render, data) => {
  const load = tree({
    "hooks/FootballContext.jsx": { useFootball: () => ({ client: {}, statusKnown: true, manifest: MANIFEST }) },
    "services/resources.js": { ...(await src("services/resources.js")), useResource: () => ({ value: { data }, loading: false }) },
  });
  const useMatchSection = load("hooks/useMatchSection.js").default,
    seen = [];
  const Reader = () => (seen.push(useMatchSection({ id: "m_v0761877", status: "finished" }, "stats").data), null);
  await render(React.createElement(Reader));
  await render(React.createElement(Reader));
  return seen;
};
test("U5 the sections of a match read its statistics so, and the same answer stays the same object", async (t) => {
  const { render } = await mount(t);
  const blind = await sectionOf(render, team("0.00", "0.00", ["3", "2"]));
  assert.deepEqual(keys(blind[0]), ["total_shots"]);
  assert.equal(blind.length, 2);
  assert.equal(blind[0], blind[1]);
  const measured = team("1.10", "0.40", ["9", "4"]);
  assert.equal((await sectionOf(render, measured))[0], measured);
});

test("U5 so does the « Statistics » tab, which reads them by itself", async () => {
  const reads = new Map(),
    football = {
      client: { payloads: new Map(), ensureEndpoint: async (match, family) => ({ data: family === "stats" ? team("0.00", "0.00", ["3", "2"]) : null }) },
      statusKnown: true, manifest: MANIFEST, data: { appearances: [] }, allCompetitions: [], href: () => "/",
    };
  const { default: MatchDetail } = alone("components/MatchDetail.jsx", {
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "next/navigation": { useSearchParams: () => new URLSearchParams("view=stats") },
    "hooks/FootballContext.jsx": { useFootball: () => football, useFootballData: () => football },
    "services/resources.js": { ...(await src("services/resources.js")), useResource: (key, read) => (reads.set(key, read), { loading: true }) },
  });
  const match = { ...record("m_v0761877", "2025-08-28", [3, 2], [null, null], [3, 2]), timeUtc: "2025-08-28T19:00:00Z", summaryVersion: 1 };
  renderToStaticMarkup(React.createElement(MatchDetail, { match }));
  const tab = [...reads].filter(([key]) => /statistics/.test(key));
  assert.equal(tab.length, 1, [...reads.keys()].join("\n"));
  assert.deepEqual(keys(await tab[0][1]({ signal: new AbortController().signal })), ["total_shots"]);
});

test("U5 the report of such a match has no xG", () => {
  const report = (stats) => JSON.stringify(buildMatchReport({ id: "m_v0761877", match: { data: record("m_v0761877", "2025-08-28", [3, 2], [null, null]) }, stats: { data: stats } }));
  assert.doesNotMatch(report(team("0.00", "0.00", ["3", "2"])), /expected_goals|"0\.00"/);
  assert.match(report(team("1.10", "0.40", ["9", "4"])), /1\.10?/);
});

test("U5 a player's card of such a match gives neither his xG nor its place among the others'", async () => {
  const card = (xg, shots) => ({
    meta: { generation: "g1" },
    data: {
      row: row("m_v0762158", "2026-08-20", 26, { positionId: 105, statsReliable: true, xg: 0, npxg: 0, xa: 0, xgPlusXa: 0, shots: shots[0] && 0 }),
      match: record("m_v0762158", "2026-08-20", [0, 0], xg, shots),
      profile: { peers: 8124, line: { peers: "milieux offensifs et attaquants" }, sections: [
        { id: "finishing", title: "Finition", metrics: [{ key: "xg", label: "Buts attendus (xG)", decimals: 2, value: 0, percentile: 35 }] },
        { id: "passing", title: "Jeu de passes", metrics: [{ key: "touches", label: "Ballons touchés", decimals: 0, value: 30, percentile: 50 }] },
      ], missing: ["Tirs"] },
    },
  });
  const nothing = { __esModule: true, default: () => null };
  const drawn = async (body) => {
    const value = await readCompact("performance", {}, { fetcher: async () => answer(body) });
    const { PlayerDialog } = tree({
      "i18n/I18nProvider.jsx": defaultI18nStub, "components/PlayerData.jsx": nothing, "components/MessiGoats.jsx": nothing, "components/PlayerMatchSections.jsx": nothing,
      "components/Icon.jsx": nothing, "hooks/useLiveMatch.js": { __esModule: true, default: () => null },
      "components/UI.jsx": { Modal: ({ children }) => children, Media: () => null, Segments: () => null, Skeleton: () => null },
      "hooks/FootballContext.jsx": { useFootball: () => ({ performanceSummary: { value }, performanceData: { appearances: [], matches: [], competitions: [] }, compactMode: true, comparison: [], href: () => "/", setPlayer() {}, toggle() {}, player: "x" }) },
    })("components/PlayerDetails.jsx");
    const html = renderToStaticMarkup(React.createElement(PlayerDialog)),
      profile = html.slice(html.indexOf('class="pc-profile"'));
    return {
      row: value.data.row,
      figure: html.match(/<dt>xG<\/dt><dd class="([^"]*)">([^<]*)</)?.slice(1),
      ranked: [...profile.matchAll(/class="pc-metric-label">([^<]*)</g)].map((m) => m[1]),
      missing: profile.match(/class="pc-missing">([^<]*)</)[1],
    };
  };
  // Then with the goals for only shots: he made the pass of one, so he comes with 0 shot, and 1 touch in 90 minutes.
  for (const shots of [[null, null], [2, 0]]) {
    const blind = await drawn(card([0, 0], shots));
    assert.deepEqual(["xg", "npxg", "xa", "xgPlusXa"].filter((key) => key in blind.row), []);
    assert.deepEqual([blind.figure, blind.ranked], [["is-missing", "—"], ["Ballons touchés"]]);
    assert.match(blind.missing, /xG/i);
  }
  const known = await drawn(card([1.2, 0.4], [9, 4]));
  assert.deepEqual([known.figure[1], known.ranked.length], ["0,00", 2]);
  assert.doesNotMatch(known.missing, /xG/i);
});

test("U6 a real zero stays: a team without a shot, or a match whose shots were counted at none", async (t) => {
  const [one] = await season(t, "l_u6", [listed("m_000003", [1, 0], [1.25, 0], [0.7, 0.3, 0])]);
  assert.deepEqual([one.xg_home, one.xg_away, one.outcome], [1.25, 0, [0.7, 0.3, 0]]);
  assert.deepEqual(matchVerdict(navMatch(one)).earned, { home: 0.7, draw: 0.3, away: 0 });

  for (const [xg, shots] of [[[1.25, 0], [9, 0]], [[1.25, 0], [9, null]], [[0, 0], [0, 0]]]) {
    const given = record("m_000004", "2026-10-01", [0, 0], xg, shots);
    t.mock.method(globalThis, "fetch", async () => answer({ data: { match: given } }));
    assert.deepEqual((await json("/api/matches/m_000004/summary")).data.match, given);
  }
  for (const given of [team("0.00", "0.00", ["0", "0"]), team("1.10", "0.00", ["9", "0"]), team("0.00", "0.35", ["1", "4"])])
    assert.equal(measuredFamily(given), given);
  // Every player's shots counted, at none: his zeros are a measure.
  const quiet = [player("p", { expected_goals: 0, expected_assists: 0, total_shots: 0 })];
  assert.deepEqual(playerRows(quiet).map((r) => [r.xg, r.xa]), [[0, 0]]);
  assert.equal(measuredFamily(quiet), quiet);
  // A player who did not shoot in a measured match.
  const data = await actor("player");
  assert.deepEqual(data.appearances.filter((a) => a.matchId === "m_000002").map((a) => [a.xg, a.xa]), [[0, 0.1]]);
});

test("U7 an answer without a match, or already read once, is given as it came", async (t) => {
  for (const body of [{ data: null }, { data: [{ id: "x", xg: 0 }] }, { data: { matches: null, periods: "All" } }, { data: { match: "m_1", results: [null, { home: "A", away: "B" }], appearances: {} } },
    { error: { code: "NO" } }, { teams: [] }, null, []]) {
    t.mock.method(globalThis, "fetch", async () => answer(body));
    assert.deepEqual(await json("/api/anything"), body);
  }
  for (const data of [null, undefined, [], {}, { periods: "All" }, { periods: [null, "1H", { groups: null }] }, [null, 3, { stats: { xg: 0 } }, { stats: [null, { stats: null }] }]])
    assert.equal(measuredFamily(data), data);
  t.mock.method(globalThis, "fetch", async () => answer({ data: { match: record("m_v0799650", "2026-07-22", [5, 1], [0, 0]) } }));
  const once = await json("/api/matches/m_v0799650/summary");
  t.mock.method(globalThis, "fetch", async () => answer(once));
  assert.deepEqual(await json("/api/matches/m_v0799650/summary"), once);
});
