// The fantasy space (« Mon Fantasy ») and the fantasy part of /compte, on a real React root: answers that come late or
// not at all, and what the keyboard does on the season's curve.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import { SUPPORTED_LANGUAGES } from "../dashboard/frontend/src/i18n/config.js";
import { compile, defaultI18nStub, DotLoader, React, renderToStaticMarkup, root, src } from "./support/render-component.mjs";
import { lateReads, openPage, says } from "./support/drive-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const Nothing = () => null, Missing = () => null;
const byDefault = (value) => ({ __esModule: true, default: value });
const icons = new Proxy({}, { get: () => Nothing });
const word = (key, vars) => key === "account.fantasy.gameweekShort" ? `GW${vars.gw}` : (vars?.name ? `${key} ${vars.name}` : key);
const i18n = { useI18n: () => ({ lang: "fr", t: word }) };
const link = byDefault(({ children }) => children);
const [leagues, analytics, scoring, squads, format, live] = await Promise.all(
  ["fantasy-leagues", "fantasy-analytics", "fantasy-scoring", "fantasy-squads", "format", "live-client"].map((name) => src(`services/${name}.js`)),
);

// ── The mini-leagues ─────────────────────────────────────────────────────────

const league = (id, name) => ({ id, name, kind: "classic", scope: "private", rank: 1 });
const [A, B] = [league("11", "Bureau"), league("22", "Famille")];
const standings = (...teams) => ({ ok: true, rows: teams.map(([teamId, teamName], i) => ({ teamId, teamName, rank: i + 1 })) });
const RIVALS = standings(["901", "Les Bleus"], ["902", "Les Verts"]);
const team = (providerId, teamId, extra) => ({
  providerId,
  teamId,
  teamName: `Équipe ${teamId}`,
  gameweek: 14,
  leagues: [],
  players: [{ externalId: "1", name: "Bukayo Saka", position: "M", clubName: "Arsenal" }],
  ...extra,
});

async function leaguePane(tables, rivals) {
  const { default: Pane } = await compile("components/fantasy/FantasyLeaguePane.jsx", {
    "next/link": link,
    "lucide-react": icons,
    "../../services/fantasy-client.js": { fetchFantasyStandings: tables.read, fetchFantasyRival: rivals.read },
    "../../services/fantasy-analytics.js": analytics,
    "../../services/format.js": format,
    "../UI.jsx": { Media: Nothing },
  });
  return Pane;
}
const paneProps = (squad) => ({ provider: leagues.FANTASY_BY_ID.fpl, squad, rowsById: new Map(), season: "2026/2027", href: String, t: word });
const leagueButton = (name) => (element) => element.props.className === "fantasy-mini-league" && says(name)(element);
const rivalRow = (name) => (element) => element.type === "tr" && element.props.onClick && says(name)(element);
const drawer = (element) => element.type === "aside";

test("a mini-league's table that comes late does not take away the table of the league opened since", async (t) => {
  const tables = lateReads(), page = openPage(t);
  const pane = await page.mount(await leaguePane(tables, lateReads()), paneProps(team("fpl", "7", { leagues: [A, B] })));
  assert.deepEqual(tables.asked.map(({ params }) => params.leagueId), ["11"], "the first league opens by itself");
  await pane.fire(leagueButton("Famille"));
  await tables.answer(1, standings(["902", "Les Verts"]));
  await tables.answer(0, standings(["901", "Les Bleus"]));
  assert.match(pane.html(), /Les Verts/);
  assert.doesNotMatch(pane.html(), /Les Bleus/);
});

test("a rival's drawer closed while it loads stays closed", async (t) => {
  const tables = lateReads(), rivals = lateReads(), page = openPage(t);
  const pane = await page.mount(await leaguePane(tables, rivals), paneProps(team("fpl", "7", { leagues: [A] })));
  await tables.answer(0, RIVALS);
  await pane.fire(rivalRow("Les Bleus"));
  assert.ok(pane.has(drawer));
  await pane.fire((element) => element.props["aria-label"] === "ui.close");
  assert.equal(pane.has(drawer), false);
  await rivals.answer(0, { ok: true, teamName: "Les Bleus", players: [] });
  assert.equal(pane.has(drawer), false, "the answer does not open it again");
});

test("of two rivals opened in a row, the drawer shows the second, whichever answers last", async (t) => {
  const tables = lateReads(), rivals = lateReads(), page = openPage(t);
  const pane = await page.mount(await leaguePane(tables, rivals), paneProps(team("fpl", "7", { leagues: [A] })));
  await tables.answer(0, RIVALS);
  await pane.fire(rivalRow("Les Bleus"));
  await pane.fire(rivalRow("Les Verts"));
  await rivals.answer(1, { ok: true, teamName: "Les Verts", players: [] });
  await rivals.answer(0, { ok: true, teamName: "Les Bleus", players: [] });
  assert.match(pane.find(drawer).props["aria-label"], /Les Verts/);
});

test("a table or a rival that cannot be read says so", async (t) => {
  const tables = lateReads(), rivals = lateReads(), page = openPage(t);
  const pane = await page.mount(await leaguePane(tables, rivals), paneProps(team("fpl", "7", { leagues: [A, B] })));
  await tables.answer(0, { ok: false, rows: [] });
  assert.match(pane.html(), /fantasyClub\.rank\.tableUnavailable/);
  await pane.fire(leagueButton("Famille"));
  await tables.answer(1, RIVALS);
  await pane.fire(rivalRow("Les Bleus"));
  await rivals.answer(0, { ok: false, players: [] });
  assert.match(pane.html(), /fantasyClub\.rival\.unavailable/);
});

// ── The season's curve ───────────────────────────────────────────────────────

test("the arrow keys go along the season's curve, one round at a press", async (t) => {
  const { default: Pane } = await compile("components/fantasy/FantasyHistoryPane.jsx", {
    "lucide-react": icons,
    "../../services/format.js": format,
  });
  const summary = analytics.summarizeFantasyHistory({
    rounds: [5, 6, 7].map((gameweek) => ({ gameweek, points: 50, totalPoints: 50 * gameweek, overallRank: 1000 * gameweek, benchPoints: 4, transfersCost: 0 })),
    chips: [],
  });
  const pane = await openPage(t).mount(Pane, { summary, isPulselive: true, t: word });
  const isBar = (element) => element.props.className === "fc-chart__hit";
  // The browser's part: the bar that has the focus receives the key.
  let focused = 0;
  const focus = async (i) => {
    focused = i;
    await pane.fire((element) => element === pane.all(isBar)[i], "onFocus");
  };
  const press = async (key) => {
    let moved = null;
    const bars = pane.all(isBar).map((_, i) => ({ focus: () => (moved = i) }));
    const bar = pane.all(isBar)[focused];
    await pane.fire((element) => element === bar, "onKeyDown", {
      key,
      currentTarget: { ownerSVGElement: { querySelectorAll: () => bars } },
    });
    if (moved != null) await focus(moved);
  };
  const shown = () => pane.html().match(/<span class="fc-label">(GW\d+)<\/span>/)?.[1];
  await focus(0);
  const seen = [shown()];
  for (const key of ["ArrowRight", "ArrowRight", "ArrowRight", "ArrowLeft", "ArrowLeft", "ArrowLeft"]) {
    await press(key);
    seen.push(shown());
  }
  assert.deepEqual(seen, ["GW5", "GW6", "GW7", "GW7", "GW6", "GW5", "GW5"]);
});

// ── The dashboard ────────────────────────────────────────────────────────────

/** The dashboard with two linked games, on one of its tabs. */
const { Segments } = await compile("components/UI.jsx", {
  "./Icon.jsx": byDefault(Nothing),
  "./PhoneFold.jsx": { useCardFold: Nothing },
  "../hooks/useImageIntent.js": byDefault(Nothing),
  "./ApiImage.jsx": byDefault(Nothing),
  "./DirectMediaImage.jsx": byDefault(Nothing),
  "../services/resolved-media.js": await src("services/resolved-media.js"),
  "../services/dialog-opener.js": await src("services/dialog-opener.js"),
  "../services/grades.js": await src("services/grades.js"),
  "../services/format.js": format,
});
async function dashboard(t, { tab, client, tables = lateReads(), stubs = {} }) {
  const page = openPage(t), LivePane = () => null, PaneOfLeagues = await leaguePane(tables, lateReads());
  const saved = [];
  const { default: Dashboard } = await compile("components/FantasyClubDashboard.jsx", {
    "next/link": link,
    "next/navigation": { useSearchParams: () => new URLSearchParams({ fantasyTab: tab }) },
    "lucide-react": icons,
    "../hooks/FootballContext.jsx": { useFootballData: () => FOOTBALL },
    "../hooks/ResearchContext.jsx": { useResearch: () => RESEARCH },
    "../hooks/useFantasySquads.js": byDefault(() => ({ squads: SQUADS, saveSquad: (id) => saved.push(id) })),
    "../hooks/useCompactRead.js": byDefault(() => NO_READ),
    "../hooks/useAccess.js": { useDepth: () => ({ depth: "" }) },
    "../hooks/useLiveScores.js": byDefault(() => NO_READ),
    "../services/resources.js": { useResource: () => NO_READ, json: async () => null },
    "../services/power-ranking.js": { useClubRanking: () => NO_READ },
    "../services/compact-reads.js": { compactGeneration: () => "1" },
    "../services/player-directory.js": { playerAverage: () => null },
    "../services/fantasy-leagues.js": leagues,
    "../services/fantasy-client.js": { fetchFantasyMarket: async () => ({ ok: false }), ...client },
    "../services/fantasy-squads.js": squads,
    "../services/fantasy-scoring.js": scoring,
    "../services/fantasy-analytics.js": analytics,
    "../services/home-country.js": { countryFlag: () => "" },
    "../services/live-client.js": live,
    "../services/format.js": format,
    "../i18n/I18nProvider.jsx": i18n,
    "../i18n/extra-client.js": { useI18nExtra() {} },
    "./UI.jsx": { Empty: Nothing, Grade: Nothing, Media: Nothing, Missing, Skeleton: Nothing, Segments },
    "./NationalFlag.jsx": byDefault(Nothing),
    "./PageFeedback.jsx": byDefault(Nothing),
    "./fantasy/FantasyPlannerPane.jsx": byDefault(Nothing),
    "./fantasy/FantasyLivePane.jsx": byDefault(LivePane),
    "./fantasy/FantasyHistoryPane.jsx": byDefault(Nothing),
    "./fantasy/FantasyLeaguePane.jsx": byDefault(PaneOfLeagues),
    "./fantasy/FantasyUpgradeDrawer.jsx": byDefault(Nothing),
    ...stubs,
  });
  const view = await page.mount(Dashboard);
  return {
    page,
    view,
    saved,
    choose: (name) => view.fire((element) => element.props.className === "fantasy-club-pill" && says(name)(element)),
    live: () => view.find((element) => element.type === LivePane)?.props,
    leagues: () => view.find((element) => element.type === PaneOfLeagues),
  };
}
const [FPL, OTHER] = [leagues.FANTASY_BY_ID.fpl, Object.values(leagues.FANTASY_BY_ID).find((p) => p.engine === "pulselive" && p.id !== "fpl")];
const SQUADS = { fpl: team("fpl", "7", { leagues: [A] }), [OTHER.id]: team(OTHER.id, "8", { leagues: [B] }) };
const FOOTBALL = { season: "2026/2027", manifest: {}, data: {}, href: String };
const RESEARCH = { data: { lists: [] } }, NO_READ = {};

test("the MPG dashboard separates the Agonetic rating from the adjusted expectation", async (t) => {
  const { default: en } = await src("i18n/messages-extra/en.js");
  const mpg = team("mpg", "1", { players: [{ name: "Player", position: "M", vegaPlayerId: "p_1", vegaTeamId: "t_1" }] });
  const players = [{ playerId: "p_1", matches: 1, minutes: 90, grade: 40, goals: 1 }];
  const { view } = await dashboard(t, {
    tab: "squad",
    stubs: {
      "../hooks/useFantasySquads.js": byDefault(() => ({ squads: { mpg } })),
      "../hooks/FootballContext.jsx": { useFootballData: () => ({ ...FOOTBALL, compactMode: true }) },
      "../hooks/useCompactRead.js": byDefault(() => ({ value: { data: { players } } })),
      "../i18n/I18nProvider.jsx": { useI18n: () => ({ lang: "en", t: (key) => en[key] || key }) },
    },
  });
  const html = view.html();
  assert.match(html, /4[.,]00/);
  assert.match(html, /3[.,]55/);
  assert.doesNotMatch(html, /5\.0 floor|Real goal = \+1|Rotaldo/);
});

for (const lang of SUPPORTED_LANGUAGES) {
  test(lang + " MPG rules give the score's fallback and expected adjustments per match", async () => {
    const { default: texts } = await src("i18n/messages-extra/" + lang + ".js");
    const [grade, goal, assist, bounds] = scoring.rulesetForProvider("mpg").criteriaKeys.map(key => texts["fantasyClub.criteria." + key]);
    const score = (change) => scoring.scoreFantasyPlayer("mpg", {}, { matches: 1, minutes: 90, grade: 40, ...change });
    const number = (label) => Number(label.match(/\d+[.,]\d+/)?.[0].replace(",", "."));
    assert.equal(number(grade), score({ grade: null }).perMatch);
    for (const [label, event] of [[goal, "goals"], [assist, "assists"]]) {
      const { perMatch, expectedPerMatch } = score({ [event]: 1 });
      assert.equal(perMatch, score({}).perMatch);
      assert.equal(expectedPerMatch, perMatch - number(label));
    }
    assert.deepEqual(bounds.match(/\d+(?:[.,]\d+)?/g).map(v => Number(v.replace(",", "."))),
      [score({ goals: 30 }).expectedPerMatch, score({ xg: 30 }).expectedPerMatch]);
    assert.match(texts["fantasyClub.rank.privateNotice"], /\{league\}/);
  });
}

test("the live points of the team left behind do not come under the team shown", async (t) => {
  const points = lateReads();
  const board = await dashboard(t, { tab: "live", client: { fetchFantasyLive: points.read } });
  await board.choose(OTHER.shortName);
  assert.deepEqual(points.asked.map(({ params }) => params.teamId), ["7", "8"]);
  await points.answer(1, { ok: true, totalPoints: 88, players: [] });
  await points.answer(0, { ok: true, totalPoints: 77, players: [] });
  assert.equal(board.live().liveData?.totalPoints, 88);
  assert.equal(board.live().loading, false);
});

// A LaLiga matchday on a Sunday evening: one match over, one in its second half, one the next day. The shapes are those of
// /api/fixtures/season?detail=nav, /live/matches/{id}, /api/matches/{id}/events and /api/matches/{id}/players.
const club = (name) => ({ id: `t_${name}`, name, image_url: null });
const season = [
  ["m_over01", "1", "2026-12-13T20:00", "Real Madrid", "Sevilla", 0, 4],
  ["m_over02", "1", "2026-12-13T17:30", "Betis", "Getafe", 3, 0],
  ["m_over03", "1", "2026-12-13T15:15", "Girona", "Elche", 2, 0],
  ["m_done04", "2", "2026-12-20T15:15", "Betis", "Elche", 2, 0],
  ["m_live05", null, "2026-12-20T20:00", "Sevilla", "Real Madrid"],
  ["m_next06", null, "2026-12-21T20:00", "Getafe", "Girona"],
  ["m_next07", null, "2027-01-03T15:15", "Real Madrid", "Betis"],
  ["m_next08", null, "2027-01-03T17:30", "Sevilla", "Girona"],
  ["m_next09", null, "2027-01-03T20:00", "Elche", "Getafe"],
].map(([id, round_name, at, home, away, score_home = null, score_away = null]) => ({
  id, round_name, score_home, score_away, date: at.slice(0, 10), time_utc: `${at}:00Z`, has_playoff: round_name && false,
  status: score_home == null ? "not_started" : "finished", home_team: club(home), away_team: club(away),
}));
const liveEvent = (seq, type, player, more) => ({
  seq, revision: seq, type, minute: 10 * seq, minuteAdded: null, period: "first_half", teamId: "t_Betis", player, playerName: player,
  relatedPlayer: null, relatedPlayerName: null, cancelled: false, ...more,
});
const IN_PLAY = {
  match: "m_live05", revision: 9, status: "in_play", minute: 68, period: "second_half", score: { home: 0, away: 3 },
  events: [
    liveEvent(1, "penalty_goal", "p_mbappe", { teamId: "t_Real Madrid" }),
    liveEvent(2, "goal", "p_vini", { teamId: "t_Real Madrid", cancelled: true }),
    liveEvent(3, "own_goal", "p_salas", { teamId: "t_Real Madrid" }),
    liveEvent(4, "goal", "p_vini", { teamId: "t_Real Madrid", relatedPlayer: "p_mbappe" }),
    liveEvent(5, "yellow_card", "p_salas", { teamId: "t_Sevilla" }),
    liveEvent(6, "red_card", "p_salas", { teamId: "t_Sevilla" }),
  ],
};
const baseEvent = (event_type, id, more) => ({ event_type, team_id: id === "p_affengruber" ? "t_Elche" : "t_Betis", player: { id, name: id }, minute: 30, period: "FirstHalf", is_own_goal: false, is_penalty: false, ...more });
const measured = (id, figures) => ({
  player: { id, name: id }, team_id: "t_Betis",
  stats: [{ key: "top_stats", stats: Object.fromEntries(Object.entries(figures).map(([key, value]) => [key, { key, stat: { type: "integer", value } }])) }],
});
const ANSWERS = {
  "/api/fixtures/season": { matches: season },
  "/api/matches/m_done04/events": {
    match_id: "m_done04",
    events: [baseEvent("goal", "p_isco", { is_penalty: true }), baseEvent("goal", "p_affengruber", { is_own_goal: true }), baseEvent("secondyellow", "p_affengruber")],
  },
  "/api/matches/m_done04/players": [measured("p_isco", { minutes_played: 71, goals: 1, assists: 1 }), measured("p_affengruber", { minutes_played: 80, goals: 0, assists: 0 })],
};

/** The « Live » tab of LaLiga Fantasy at 21:10 that Sunday. `answers`: what each path gives; an Error is thrown. */
async function matchday(t, answers = ANSWERS, readLive = async () => null, { provider = "laliga_fantasy", cached = [], reserve = false, liveScores = LIVE } = {}) {
  t.mock.timers.enable({ apis: ["Date"], now: Date.parse("2026-12-20T21:10:00Z") });
  const asked = [], watched = {}, urls = [];
  const player = (name, position, clubName, more) => ({
    externalId: name, name, position, clubName, vegaPlayerId: `p_${name.toLowerCase()}`, vegaTeamId: `t_${clubName}`, ...more,
  });
  const squad = team(provider, "squad", {
    players: [
      player("Mbappe", "F", "Real Madrid", { isCaptain: true }),
      player("Courtois", "G", "Real Madrid"),
      player("Salas", "D", "Sevilla"),
      player("Isco", "M", "Betis"),
      player("Affengruber", "D", "Elche"),
      player("Stuani", "F", "Girona"),
      ...(reserve ? [player("Reserve", "D", "Unknown", { vegaTeamId: "", isBench: true })] : []),
    ],
  });
  const board = await dashboard(t, {
    tab: "live",
    client: {},
    stubs: {
      "../hooks/FootballContext.jsx": { useFootballData: () => ({ ...FOOTBALL, data: { fixtures: cached } }) },
      "../hooks/useFantasySquads.js": byDefault(() => ({ squads: { [provider]: squad } })),
      "../hooks/useLiveScores.js": byDefault((ids, enabled, eventIds) => (Object.assign(watched, { ids, eventIds }), liveScores)),
      "../services/live-client.js": { ...live, readLive },
      "../services/resources.js": {
        json: async (url) => {
          const path = url.split("?")[0], answer = answers[path];
          urls.push(url);
          asked.push(path);
          if (answer instanceof Error) throw answer;
          return { data: answer };
        },
        useResource(key, load, enabled) {
          const [state, set] = React.useState({ loading: true }), [turn, again] = React.useState(0);
          React.useEffect(() => {
            if (enabled) load({}).then((value) => set({ value, loading: false }), (error) => set({ error, loading: false }));
          }, [key, enabled, turn]);
          return { ...state, retry: () => again(turn + 1) };
        },
      },
    },
  });
  const settle = () => React.act(() => new Promise(setImmediate));
  await settle();
  return { board, asked, watched, settle, urls };
}
const LIVE = { m_live05: IN_PLAY };
const failed = (status) => Object.assign(new Error(`HTTP ${status}`), { status });
const pointsOf = (board) =>
  board.live().liveData.players.map((p) => [p.name, p.fixtureState, p.fixtureScore, p.goals, p.assists, p.cleanSheets, p.yellowCards, p.redCards, p.livePoints]);

test("the « Live » tab of an estimated game follows each club's match of the current matchday, with what its players did", async (t) => {
  const { board, asked, watched } = await matchday(t);
  assert.deepEqual(pointsOf(board), [
    ["Mbappe", "live", "0–3", 1, 1, 0, 0, 0, 9], // 2 for the hour, 4 for the penalty, 3 for the assist
    ["Courtois", "live", "0–3", 0, 0, 1, 0, 0, 6],
    ["Salas", "live", "0–3", 0, 0, 0, 1, 1, -2],
    ["Isco", "finished", "2–0", 1, 1, 1, 0, 0, 11],
    ["Affengruber", "finished", "2–0", 0, 0, 0, 0, 1, -1],
    ["Stuani", "upcoming", "", 0, 0, 0, 0, 0, 0],
  ]);
  assert.deepEqual([board.live().liveData.isLive, board.live().liveData.liveTotal], [true, 32]);
  assert.deepEqual(watched, { ids: ["m_live05"], eventIds: ["m_live05"] }, "only the matches under way of the squad's clubs");
  assert.deepEqual(asked, ["/api/fixtures/season", "/api/matches/m_done04/events", "/api/matches/m_done04/players"]);
});

test("a finished match not in the base yet keeps the live feed's events, and one that cannot be read can be tried again", async (t) => {
  const answers = { ...ANSWERS, "/api/matches/m_done04/events": failed(500) };
  const { board, settle } = await matchday(t, answers, async () => ({ ...IN_PLAY, match: "m_done04", events: [liveEvent(1, "goal", "p_isco")] }));
  const failure = () => board.view.find((element) => element.type === Missing);
  assert.ok(failure()?.props.read.error, "no points made up");
  assert.equal(board.live(), undefined);
  answers["/api/matches/m_done04/events"] = failed(404);
  await React.act(() => failure().props.read.retry());
  await settle();
  assert.deepEqual(pointsOf(board)[3], ["Isco", "finished", "2–0", 1, 1, 1, 0, 0, 11]);
  assert.equal(board.live().liveData.players[3].minutes, 71);
});

test("a team's refresh that fails says so, on that team only, until the next one", async (t) => {
  const answers = lateReads();
  const board = await dashboard(t, { tab: "squad", client: { syncFantasyProvider: answers.read } });
  const refresh = (element) => element.props.className === "fc-btn fc-btn--accent";
  const failure = () => board.view.has((element) => element.props.role === "alert");
  await board.view.fire(refresh);
  await answers.answer(0, { ok: false, code: "UPSTREAM_UNAVAILABLE" });
  assert.ok(failure(), "the visitor is told");
  assert.match(board.view.html(), /account\.fantasy\.syncFailed/);
  await board.choose(OTHER.shortName);
  assert.equal(failure(), false);
  await board.choose(FPL.shortName);
  await board.view.fire(refresh);
  assert.equal(failure(), false, "a new try takes the message away");
  await answers.answer(1, { ok: true, players: [] });
  assert.equal(failure(), false);
  assert.deepEqual(board.saved, ["fpl"]);
});

test("a dropped network is an answer that failed, not an error thrown at the page", async (t) => {
  const { resolveFantasyRoster, syncFantasyProvider } = await src("services/fantasy-client.js");
  t.mock.method(globalThis, "fetch", async () => {
    throw new TypeError("Failed to fetch");
  });
  for (const answer of [await syncFantasyProvider({ providerId: "fpl", teamId: "7" }), await resolveFantasyRoster({ providerId: "mpg", text: "Saka" })])
    assert.deepEqual([answer.ok, answer.code], [false, "UPSTREAM_UNAVAILABLE"]);
});

test("the first mini-league of a game opens by itself after a change of game", async (t) => {
  const tables = lateReads();
  const board = await dashboard(t, { tab: "league", client: {}, tables });
  // The pane as the dashboard places it: React keeps it, or starts a new one, from its key.
  const Quiet = (props) => (board.leagues().type(props), null), render = board.page.place();
  const put = () => render(React.createElement(Quiet, { ...board.leagues().props, key: board.leagues().key }));
  await put();
  await tables.answer(0, RIVALS);
  await board.choose(OTHER.shortName);
  await put();
  assert.deepEqual(tables.asked.map(({ params }) => [params.providerId, params.leagueId]), [["fpl", "11"], [OTHER.id, "22"]]);
});

// ── The calendar ─────────────────────────────────────────────────────────────

test("in the calendar, a squad's match under way keeps saying what its players did, poll after poll", async (t) => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout", "setInterval"], now: Date.parse("2026-12-20T21:10:00Z") });
  const match = (id, home, away) => ({
    id, date: "2026-12-20", time_utc: "2026-12-20T20:00:00Z", status: "in_play", round_name: null, league: { id: "l_0ErfuF", name: "LaLiga" },
    home_team: { id: home, name: home }, away_team: { id: away, name: away }, score_home: null, score_away: null,
  });
  const matches = [match("m_live05", "t_0sevil", "t_0madri"), match("m_live06", "t_0getaf", "t_0giron")];
  const player = { externalId: "9", name: "Kylian Mbappé", position: "F", clubName: "Real Madrid", vegaPlayerId: "p_mbappe", vegaTeamId: "t_0madri" };
  const week = { loading: false, value: { matches, complete: true, generation: 1, last: "2026-12-20" } };
  const football = { manifest: { seasons: [] }, season: "2026/2027", filters: { league: "all" }, competitions: [], preferences: {}, href: String };
  const settings = { enabled: true, origin: "https://api.example", http: "h", realtime: "r", key: "k" };
  const { events, ...score } = IN_PLAY, reads = [];
  let revision = 9, badge = null;
  const load = tree({
    "next/link": link,
    "next/navigation": { useSearchParams: () => new URLSearchParams({ day: "2026-12-20" }) },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/FootballContext.jsx": { useFootball: () => football, useFootballData: () => football },
    "hooks/ResearchContext.jsx": { useResearch: () => RESEARCH },
    "services/resources.js": { useResource: () => week },
    "services/live-client.js": {
      ...live,
      peekLiveConfig: () => settings,
      loadLiveConfig: async () => settings,
      readLiveScores: async () => ({ matches: { m_live05: { ...score, revision }, m_live06: { ...score, match: "m_live06" } } }),
      readLive: async (id) => (reads.push(id), { ...IN_PLAY, revision }),
      subscribeLive: () => () => {},
    },
    "components/FantasyBadge.jsx": { FixtureFantasyBadges: (props) => (props.badges && (badge = props), null) },
  });
  const { FixtureFantasyBadges } = tree()("components/FantasyBadge.jsx");
  const said = () => renderToStaticMarkup(React.createElement(FixtureFantasyBadges, badge)).match(/⚽[^<]*/)?.[0];
  const page = await mount(t);
  globalThis.window.localStorage = { getItem: (key) => (key === squads.FANTASY_SQUADS_KEY ? JSON.stringify({ laliga_fantasy: team("laliga_fantasy", "mine", { players: [player] }) }) : null) };
  await page.render(React.createElement(load("components/CalendarPage.jsx").default));
  const seen = [said()];
  for (let poll = 0; poll < 3; poll++) {
    if (poll === 1) revision = 12; // some messages never came
    await page.act(() => t.mock.timers.tick(30_000));
    seen.push(said());
  }
  assert.deepEqual(seen, Array(4).fill("⚽1 🅰1"));
  assert.deepEqual(reads, ["m_live05", "m_live05"], "one read when it opens, one after the messages missed, none for the other match");
});

// ── /compte, « Fantasy » ─────────────────────────────────────────────────────

/** The fantasy part of /compte, with the calls its services receive. */
async function accountPart(t, { season = "2026/2027", links = {}, query = "" } = {}) {
  const page = openPage(t), asked = { cartola: lateReads(), roster: lateReads(), players: [] }, saved = [];
  page.window.location = new URL(`https://site.example/compte${query}`);
  const { default: Section } = await compile("components/account/AccountFantasySection.jsx", {
    "next/link": link,
    "lucide-react": icons,
    "../UI.jsx": { Media: Nothing },
    "../NationalFlag.jsx": byDefault(Nothing),
    "../../i18n/engine.js": { pluralKey: (key) => key },
    "../../i18n/countries.js": { localizeCountry: String },
    "../../i18n/I18nProvider.jsx": i18n,
    "../../services/fantasy-leagues.js": leagues,
    "../../services/fantasy-squads.js": { ...squads, buildBookmarkletCode: () => "" },
    "../../services/fantasy-client.js": { searchCartolaTeams: asked.cartola.read, resolveFantasyRoster: asked.roster.read },
    "../../services/global-search-client.js": { searchIdentities: async (q, of) => (asked.players.push([q, of]), { players: [] }) },
    "../../services/home-country.js": { countryFlag: () => "" },
  });
  const f = { season, preferences: { homeCountry: "" }, href: String };
  const section = await page.mount(Section, { page: { f, fantasy: { links, squads: {}, syncing: new Set(), saveManualSquad: (id, name, players) => { saved.push([id, players.length]); return { ok: true }; } } } });
  const row = section.find((element) => element.props.provider?.id === (Object.keys(links)[0] || "fpl"));
  return { asked, saved, f, section, row: await page.mount(row.type, row.props), mount: page.mount };
}
const typed = (value) => ({ target: { value } });

test("the search of a Cartola team stops turning when its text is erased while it runs", async (t) => {
  const { asked, row } = await accountPart(t, { links: { cartola: "meu-time" } });
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const wait = () => React.act(() => t.mock.timers.tick(300));
  await row.fire((element) => element.props.className === "account-help-trigger");
  const field = (element) => element.type === "input" && element.props.type === "search";
  const turning = () => row.has((element) => element.type === DotLoader);
  await row.fire(field, "onChange", typed("fla"));
  await wait();
  assert.ok(turning(), "the search runs");
  await row.fire(field, "onChange", typed("f"));
  await asked.cartola.answer(0, { ok: true, teams: [] });
  assert.equal(turning(), false);
});

test("before the site's season is known, the account's fantasy part does not make one up", async (t) => {
  const { asked, f } = await accountPart(t, { season: "", query: "?fantasyImport=mpg&roster=Kylian%20Mbapp%C3%A9" });
  assert.deepEqual(asked.roster.asked.map(({ params }) => [params.text, params.season]), [["Kylian Mbappé", ""]]);
  assert.equal(f.season, "");
});

test("a team sent by the bookmarklet that cannot be read can be sent again, and one without a known player says so", async (t) => {
  const { asked, saved, section } = await accountPart(t, { query: "?fantasyImport=mpg&roster=Kylian%20Mbapp%C3%A9%0AOusmane%20Demb%C3%A9l%C3%A9" });
  const banner = () => section.find((element) => element.props.className === "fc-strip");
  const retry = (element) => element.type === "button" && says("errors.retry")(element);
  const said = () => [banner()?.props.role, renderToStaticMarkup(banner()).match(/account\.fantasy\.\w+/)?.[0], section.has(retry)];
  assert.deepEqual(said(), ["status", "account.fantasy.importBanner", false]);
  // What services/fantasy-client.js gives without a network, and for a 5xx.
  await asked.roster.answer(0, { ok: false, status: 0, code: "UPSTREAM_UNAVAILABLE", message: "" });
  assert.deepEqual(said(), ["alert", "account.fantasy.pasteFailed", true]);
  await section.fire(retry);
  assert.deepEqual(said(), ["status", "account.fantasy.importBanner", false]);
  assert.deepEqual(asked.roster.asked.map(({ params }) => params.text), Array(2).fill("Kylian Mbappé\nOusmane Dembélé"));
  await asked.roster.answer(1, { ok: true, players: [{ name: "Kylian Mbappé", matched: false }, { name: "Ousmane Dembélé", matched: false }] });
  assert.deepEqual([said(), saved], [["alert", "account.fantasy.noPlayersMatched", false], []]);
});

test("the squad builder searches a player in the season of the site, once it is known", async (t) => {
  const { asked, row, mount } = await accountPart(t, { season: "", links: { mpg: "mon-equipe" } });
  await row.fire((element) => element.type === "button" && says("account.fantasy.squadAction")(element));
  const { type, props } = row.find((element) => element.props.onSave);
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const builder = await mount(type, props), wait = () => React.act(() => t.mock.timers.tick(300));
  await builder.fire((element) => element.type === "input" && element.props.type === "search", "onChange", typed("mbappe"));
  await wait();
  await builder.render({ ...props, season: "2027/2028" });
  await wait();
  assert.deepEqual(asked.players.filter(([, season]) => season), [["mbappe", "2027/2028"]]);
});

// ── On a phone ───────────────────────────────────────────────────────────────

test("the fantasy space keeps to the width of a phone", async () => {
  // Measured in a browser: a grid without a column of its own took the width of its widest line (the five tabs, the
  // squad's sort buttons), so the page was 604 px wide on a screen of 390 and its header was cut.
  const css = (await fs.readFile(path.join(root, "dashboard/frontend/src/fantasy-club.css"), "utf8")).replace(/\s+/g, " ");
  for (const block of [".fc-root", ".fc-pane", ".fc-panel"]) {
    const [, rule] = css.match(new RegExp(`\\} (?:/\\*[^*]*\\*/ )?\\${block} \\{([^}]*display: grid[^}]*)\\}`)) || [];
    assert.match(rule || "", /grid-template-columns: minmax\(0, 1fr\);/, block);
  }
  // What a line cannot shrink goes to the next one, or keeps its words on two lines.
  assert.match(css, /\.fc-head > \.fc-cell \{ flex-wrap: wrap;/);
  assert.match(css, /\.fc-stat \.fc-pill \{[^}]*max-width: 100%;[^}]*white-space: normal;/);
  // The tables scroll sideways: their first column still has to say who.
  assert.match(css, /@media \(max-width: 640px\) \{.*\.fc-table--sticky \.fc-who \{ min-width: 104px;/);
});

const eventsPath = "/api/matches/m_done04/events";
const playersPath = "/api/matches/m_done04/players";
const missingRead = (board) => board.view.find((element) => element.type === Missing)?.props.read;
const isco = (board) => board.live()?.liveData?.players.find((p) => p.name === "Isco");

for (const [label, fallback] of [
  ["missing", async () => null],
  ["unavailable", async () => { throw failed(503); }],
  ["for another match", async () => IN_PLAY],
  ["empty for a match with two goals", async () => ({ ...IN_PLAY, match: "m_done04", events: [] })],
]) test("a finished match whose event fallback is " + label + " keeps known figures while waiting for retry", async (t) => {
  let tries = 0;
  const answers = { ...ANSWERS, [eventsPath]: failed(404) };
  const { board, asked, settle } = await matchday(t, answers, async (...args) => { tries++; return fallback(...args); });
  assert.equal(board.live().liveData.liveTotal, null);
  assert.equal(board.live().liveData.incomplete, true);
  assert.ok(missingRead(board)?.error);
  assert.deepEqual([isco(board).minutes, isco(board).assists, isco(board).goals, isco(board).livePoints], [71,1,1,null]);
  assert.equal(tries, 1);
  assert.deepEqual(asked, ["/api/fixtures/season", eventsPath, playersPath]);
  answers[eventsPath] = ANSWERS[eventsPath];
  await React.act(() => missingRead(board).retry());
  await settle();
  assert.equal(missingRead(board), undefined);
  assert.equal(board.live().liveData.liveTotal, 32);
  assert.equal(tries, 1);
  assert.equal(asked.length, 5);
});

test("a live assist repeated in the player's measured figures counts once", async (t) => {
  const { board } = await matchday(t, { ...ANSWERS, [eventsPath]: failed(404) }, async () => ({
    ...IN_PLAY, match: "m_done04", events: [liveEvent(1, "goal", "p_isco"), liveEvent(2, "goal", "p_other", { relatedPlayer: "p_isco" })],
  }));
  assert.deepEqual([isco(board).minutes, isco(board).goals, isco(board).assists, isco(board).livePoints], [71, 1, 1, 11]);
  assert.equal(missingRead(board), undefined);
});

for (const [label, response] of [["missing", failed(404)], ["empty", []],
  ["partial", ANSWERS[playersPath].slice(1)], ["missing minutes", [measured("p_isco", { goals: 1, assists: 1 })]]]) {
  test("a finished game with " + label + " player observations never infers 90 minutes", async (t) => {
    const answers = { ...ANSWERS, [playersPath]: response };
    const { board, settle } = await matchday(t, answers);
    assert.ok(missingRead(board)?.error);
    assert.equal(board.live().liveData.liveTotal, null);
    assert.deepEqual([isco(board).minutes, isco(board).goals, isco(board).livePoints], [null,1,null]);
    answers[playersPath] = ANSWERS[playersPath];
    await React.act(() => missingRead(board).retry());
    await settle();
    assert.equal(board.live().liveData.liveTotal, 32);
    assert.equal(missingRead(board), undefined);
  });
}

test("a failed fixture lookup without a calendar offers a retry instead of six upcoming players", async (t) => {
  const answers = { ...ANSWERS, "/api/fixtures/season": failed(500) };
  const { board, asked, settle } = await matchday(t, answers);
  assert.ok(missingRead(board)?.error);
  assert.equal(board.live(), undefined);
  assert.deepEqual(asked, ["/api/fixtures/season"]);
  answers["/api/fixtures/season"] = ANSWERS["/api/fixtures/season"];
  await React.act(() => missingRead(board).retry());
  await settle();
  assert.equal(board.live().liveData.liveTotal, 32);
  assert.deepEqual(asked, ["/api/fixtures/season", "/api/fixtures/season", eventsPath, playersPath]);
});

test("a failed calendar read may use the available fixtures", async (t) => {
  const { board } = await matchday(t, { ...ANSWERS, "/api/fixtures/season": failed(500) }, undefined, { cached: season });
  assert.equal(board.live().liveData.liveTotal, 32);
});

test("Fantrax uses the clubs' actual competitions, independent of the provider's country", async (t) => {
  const clubs = new Set(season.flatMap((m) => [m.home_team.id, m.away_team.id]));
  const clubRoutes = Object.fromEntries([...clubs].map((id) => [id, { [FOOTBALL.season]: ["l_abcdef"] }]));
  const { board, urls } = await matchday(t, { ...ANSWERS, "/api/scouting/routes": { clubRoutes } }, undefined, { provider: "fantrax" });
  assert.equal(urls.filter((url) => url.startsWith("/api/fixtures/season")).length, 1);
  assert.ok(urls.some((url) => url.includes("league=l_abcdef")));
  assert.ok(board.live().liveData.liveTotal > 0);
  assert.equal(isco(board).minutes, 71);
});

test("Fantrax without verified club routes withholds the calendar and retries", async (t) => {
  const { board, urls } = await matchday(t, { ...ANSWERS, "/api/scouting/routes": failed(503) }, undefined, { provider: "fantrax" });
  assert.ok(missingRead(board)?.error);
  assert.equal(board.live(), undefined);
  assert.equal(urls.length, 1);
});

test("the Fantasy pane marks unavailable player and team points without losing a measured assist", async () => {
  const { default: Pane } = await compile("components/fantasy/FantasyLivePane.jsx", {
    "next/link": link, "lucide-react": icons, "../UI.jsx": { Media: Nothing },
  });
  const html = renderToStaticMarkup(React.createElement(Pane, {
    t: word, href: String, liveData: { estimated: true, liveTotal: null, benchTotal: 0, captainPoints: null,
      players: [{ name: "Isco", fixtureState: "finished", minutes: 71, assists: 1, effectivePoints: null }] },
  }));
  assert.match(html, /71′/);
  assert.match(html, /class="fc-pts">—/);
  assert.match(html, /fantasyClub.live.kpiTotal<\/span><b>—/);
});

test("a missing assist field on a scorer cannot be filled with zero from events that omit assists", async (t) => {
  const { board } = await matchday(t, { ...ANSWERS, [playersPath]: [
    measured("p_isco", { minutes_played: 71, goals: 1 }), ANSWERS[playersPath][1],
  ] });
  assert.deepEqual([isco(board).minutes, isco(board).assists, isco(board).livePoints], [71, null, null]);
  assert.ok(missingRead(board)?.error);
});

test("a cards-only response cannot erase a measured goal when the game had goals", async (t) => {
  const { board } = await matchday(t, { ...ANSWERS,
    [eventsPath]: { match_id: "m_done04", events: [baseEvent("yellowcard", "p_other")] },
  });
  assert.deepEqual([isco(board).goals, isco(board).livePoints], [1, null]);
  assert.ok(missingRead(board)?.error);
});

test("a plausible but ambiguous Fantrax calendar does not select an arbitrary league", async (t) => {
  const { board, urls } = await matchday(t, { ...ANSWERS, "/api/scouting/routes": {
    clubRoutes: { t_Betis: { [FOOTBALL.season]: ["l_abcdef", "l_fedcba"] } },
  } }, undefined, { provider: "fantrax" });
  assert.equal(board.live(), undefined);
  assert.ok(missingRead(board)?.error);
  assert.equal(urls.length, 1);
});

for (const source of ["events", "live"]) test("a partial " + source + " scorer list cannot take away a measured goal", async (t) => {
  const answers = { ...ANSWERS, [eventsPath]: source === "events"
    ? { match_id: "m_done04", events: [baseEvent("goal", "p_other")] }
    : failed(404) };
  const { board, settle } = await matchday(t, answers, async () => ({
    ...IN_PLAY, match: "m_done04", events: [liveEvent(1, "goal", "p_other")],
  }));
  assert.deepEqual([isco(board).goals, isco(board).minutes, isco(board).assists, isco(board).livePoints], [1, 71, 1, null]);
  assert.equal(board.live().liveData.liveTotal, null);
  assert.ok(missingRead(board)?.error);
  answers[eventsPath] = ANSWERS[eventsPath];
  await React.act(() => missingRead(board).retry());
  await settle();
  assert.equal(board.live().liveData.liveTotal, 32);
});

test("a missing final score cannot certify the clean sheet or its points, and retry fetches that score", async (t) => {
  const calendar = "/api/fixtures/season";
  const answers = { ...ANSWERS, [calendar]: { matches: season.map((fx) => fx.id === "m_done04" ? { ...fx, score_away: null } : fx) } };
  const { board, asked, settle } = await matchday(t, answers);
  assert.deepEqual([isco(board).minutes, isco(board).cleanSheets, isco(board).livePoints], [71, null, null]);
  assert.ok(missingRead(board)?.error);
  answers[calendar] = ANSWERS[calendar];
  await React.act(() => missingRead(board).retry());
  await settle();
  assert.equal(asked.filter((path) => path === calendar).length, 2);
  assert.equal(board.live().liveData.liveTotal, 32);
});

test("conflicting live and measured assist counts keep the player totals provisional", async (t) => {
  const { board } = await matchday(t, { ...ANSWERS, [eventsPath]: failed(404), [playersPath]: [
    measured("p_isco", { minutes_played: 71, goals: 1, assists: 0 }), ANSWERS[playersPath][1],
  ] }, async () => ({ ...IN_PLAY, match: "m_done04", events: [
    liveEvent(1, "goal", "p_isco"), liveEvent(2, "goal", "p_other", { relatedPlayer: "p_isco" }),
  ] }));
  assert.deepEqual([isco(board).goals, isco(board).minutes, isco(board).livePoints], [1, 71, null]);
  assert.ok(missingRead(board)?.error);
});

for (const source of ["events", "live"]) test("a plausible " + source + " scorer still leaves a missing second goal", async (t) => {
  const answers = { ...ANSWERS, [eventsPath]: source === "events"
    ? { match_id: "m_done04", events: [baseEvent("goal", "p_isco")] }
    : failed(404) };
  const { board, settle } = await matchday(t, answers, async () => ({
    ...IN_PLAY, match: "m_done04", events: [liveEvent(1, "goal", "p_isco"), liveEvent(2, "goal", "p_other", { cancelled: true })],
  }));
  assert.equal(isco(board).goals, 1);
  assert.equal(board.live().liveData.liveTotal, null);
  assert.ok(missingRead(board)?.error);
  answers[eventsPath] = ANSWERS[eventsPath];
  await React.act(() => missingRead(board).retry());
  await settle();
  assert.equal(board.live().liveData.liveTotal, 32);
});

test("a late failure from the first visit to a league cannot remove its fresh table", async (t) => {
  const tables = lateReads(), page = openPage(t);
  const pane = await page.mount(await leaguePane(tables, lateReads()), paneProps(team("fpl", "7", { leagues: [A, B] })));
  await pane.fire(leagueButton("Famille"));
  await pane.fire(leagueButton("Bureau"));
  await tables.answer(2, RIVALS);
  await tables.answer(0, { ok: false, rows: [] });
  assert.match(pane.html(), /Les Verts/);
  assert.doesNotMatch(pane.html(), /tableUnavailable/);
});

test("reopening the same rival discards a late failure from before the drawer was closed", async (t) => {
  const tables = lateReads(), rivals = lateReads(), page = openPage(t);
  const pane = await page.mount(await leaguePane(tables, rivals), paneProps(team("fpl", "7", { leagues: [A] })));
  await tables.answer(0, RIVALS);
  await pane.fire(rivalRow("Les Bleus"));
  await pane.fire((element) => element.props["aria-label"] === "ui.close");
  await pane.fire(rivalRow("Les Bleus"));
  await rivals.answer(1, { ok: true, teamName: "Fresh", players: [] });
  assert.match(pane.html(), /Fresh/);
  await rivals.answer(0, { ok: false, players: [] });
  assert.match(pane.html(), /Fresh/);
  assert.doesNotMatch(pane.html(), /rival\.unavailable/);
});

test("Fantrax inline standings show the league as a summary without a selector", async (t) => {
  const tables = lateReads(), page = openPage(t);
  const props = { ...paneProps(team("fantrax", "7", { leagues: [A], standings: RIVALS.rows })), provider: leagues.FANTASY_BY_ID.fantrax };
  const pane = await page.mount(await leaguePane(tables, lateReads()), props);
  assert.match(pane.html(), /Les Verts/);
  const entry = pane.find(leagueButton("Bureau"));
  assert.notEqual(entry.type, "button");
  assert.equal(entry.props.onClick, undefined);
  assert.equal(entry.props["aria-pressed"], undefined);
  assert.equal(tables.asked.length, 0);
});

test("Bench Boost uses all scoring players for live counts while keeping separate roster groups", async () => {
  const { fetchFantasyLiveGameweek, clearFantasyCache } = await import("../dashboard/frontend/src/server/fantasy-sync.js");
  const { default: Pane } = await compile("components/fantasy/FantasyLivePane.jsx", {
    "next/link": link, "lucide-react": icons, "../UI.jsx": { Media: Nothing },
  });
  const picks = Array.from({ length: 15 }, (_, i) => ({ element: i + 1, position: i + 1 }));
  const elements = picks.map(({ element }) => ({ id: element, team: 1, web_name: "P" + element, stats: { total_points: 3 } }));
  for (const chip of ["", "bboost"]) {
    clearFantasyCache();
    const fetchImpl = async (url) => Response.json(url.includes("/picks/") ? { picks, active_chip: chip }
      : url.includes("fixtures") ? [{ team_h: 1, team_a: 2, started: true }] : { elements, teams: [{ id: 1 }, { id: 2 }] });
    const data = await fetchFantasyLiveGameweek({ providerId: "fpl", teamId: "7" }, { fetchImpl });
    const html = renderToStaticMarkup(React.createElement(Pane, { t: word, href: String, liveData: data })).replace(/<[^>]+>/g, "");
    assert.equal(data.playingCount, chip ? 15 : 11);
    assert.match(html, chip ? /15\s*\/\s*15/ : /11\s*\/\s*11/);
    assert.ok(html.includes("fantasyClub.filterStarters (11)"));
    assert.ok(html.includes("account.fantasy.benchShort (4)"));
    if (chip) assert.ok(html.includes("fantasyClub.filterAll"));
  }
});

test("the newest live request wins even for the same team and week", async (t) => {
  const calls = lateReads();
  const board = await dashboard(t, { tab: "live", client: { fetchFantasyLive: calls.read } });
  await React.act(() => { board.live().onRefresh(); });
  await calls.answer(1, { ok: true, liveTotal: 12, players: [{ externalId: "1", livePoints: 12 }] });
  await calls.answer(0, { ok: true, liveTotal: 8, players: [{ externalId: "1", livePoints: 8 }] });
  assert.equal(board.live().liveData.liveTotal, 12);
});

test("a failed official refresh preserves known points and retries that feed", async (t) => {
  const calls = lateReads();
  const board = await dashboard(t, { tab: "live", client: { fetchFantasyLive: calls.read } });
  await calls.answer(0, { ok: true, liveTotal: 10, players: [{ externalId: "1", livePoints: 10 }] });
  await React.act(() => { board.live().onRefresh(); });
  await calls.answer(1, { ok: false });
  assert.equal(board.live()?.liveData?.liveTotal, 10);
  assert.ok(missingRead(board)?.error);
  await React.act(() => { missingRead(board).retry(); });
  assert.deepEqual(calls.asked[2].params, calls.asked[0].params);
  await calls.answer(2, { ok: true, liveTotal: 14, players: [{ externalId: "1", livePoints: 14 }] });
  assert.equal(board.live().liveData.liveTotal, 14);
  assert.equal(missingRead(board), undefined);
});

const watchlistOnly = (id) => ({
  "../hooks/useFantasySquads.js": byDefault(() => ({ squads: {} })),
  "../hooks/ResearchContext.jsx": { useResearch: () => ({ data: { lists: [
    { id: squads.fantasyListId(id), name: "Team A", entries: [{ kind: "players", id: "p_saka", name: "Saka" }] },
  ] } }) },
});

test("a synced watchlist alone never sends its provider as a team identifier", async (t) => {
  const calls = lateReads();
  const board = await dashboard(t, {
    tab: "live", stubs: watchlistOnly("fpl"),
    client: { fetchFantasyLive: calls.read, fetchFantasyHistory: calls.read, syncFantasyProvider: calls.read },
  });
  await board.view.fire((e) => e.type === "button" && says("fantasyClub.tab.history")(e));
  assert.deepEqual(calls.asked.map((c) => c.params.teamId), []);
  assert.doesNotMatch(board.view.html(), /account\.fantasy\.refreshAction/);
  assert.match(board.view.html(), /Saka/);
});

test("a Fantrax watchlist can display a player when no league read applies", async (t) => {
  const board = await dashboard(t, { tab: "squad", client: {}, stubs: {
    ...watchlistOnly("fantrax"), "../hooks/useCompactRead.js": byDefault(() => ({ loading: true })),
  } });
  assert.match(board.view.html(), /Saka/);
});

test("a stats outage offers a retry without calling the team on par", async (t) => {
  let retries = 0;
  const board = await dashboard(t, { tab: "squad", client: {}, stubs: {
    "../hooks/FootballContext.jsx": { useFootballData: () => ({ ...FOOTBALL, compactMode: true }) },
    "../hooks/useCompactRead.js": byDefault(() => ({ error: failed(503), retry: () => retries++ })),
  } });
  assert.ok(missingRead(board)?.error);
  missingRead(board).retry();
  assert.equal(retries, 1);
  assert.doesNotMatch(board.view.html(), /fantasyClub\.deltaOnPar/);
});

test("a missing reserve mapping does not divert a played match retry to the calendar", async (t) => {
  const answers = { ...ANSWERS, [playersPath]: [] };
  const { board, asked, settle } = await matchday(t, answers, undefined, { reserve: true });
  assert.ok(missingRead(board)?.error);
  answers[playersPath] = ANSWERS[playersPath];
  await React.act(() => missingRead(board).retry());
  await settle();
  assert.equal(asked.filter((path) => path === playersPath).length, 2);
  assert.equal(isco(board).minutes, 71);
});

test("a finished live score can disprove an empty match report on a scoreless calendar", async (t) => {
  const liveResult = { match: "m_done04", status: "finished", score: { home: 2, away: 0 }, events: [
    liveEvent(1, "penalty_goal", "p_isco", { relatedPlayer: "p_isco" }),
    liveEvent(2, "own_goal", "p_affengruber"),
  ] };
  const answers = { ...ANSWERS, [eventsPath]: { match_id: "m_done04", events: [] },
    "/api/fixtures/season": { matches: season.map((fx) => fx.id === "m_done04" ? { ...fx, score_home: null, score_away: null } : fx) } };
  const { board } = await matchday(t, answers, async () => liveResult, { liveScores: { ...LIVE, m_done04: liveResult } });
  assert.equal(isco(board).goals, 1);
  assert.ok(isco(board).livePoints > 0);
});

test("the market never passes from one provider to another after a failed transfer read", async (t) => {
  const calls = lateReads();
  let market;
  const board = await dashboard(t, { tab: "planner", client: { fetchFantasyMarket: calls.read }, stubs: {
    "../services/fantasy-analytics.js": { ...analytics, buildGameweekPlanner(params) {
      market = params.marketPlayers;
      return analytics.buildGameweekPlanner(params);
    } },
  } });
  await calls.answer(0, { ok: true, players: [{ externalId: "1", name: "Bukayo Saka" }] });
  assert.equal(market.length, 1);
  await board.choose(OTHER.shortName);
  assert.deepEqual(market, []);
  await calls.answer(1, { ok: false });
  assert.deepEqual(market, []);
});

test("a history failure can be retried on the selected team", async (t) => {
  const calls = lateReads();
  const board = await dashboard(t, { tab: "history", client: { fetchFantasyHistory: calls.read } });
  await calls.answer(0, { ok: false });
  assert.ok(missingRead(board)?.error);
  await React.act(() => { missingRead(board).retry(); });
  assert.equal(calls.asked[1].params.teamId, "7");
  await calls.answer(1, { ok: true, rounds: [], chips: [] });
  assert.equal(missingRead(board), undefined);
});

const dashboardButton = (key) => (element) => element.type === "button" && says("fantasyClub." + key)(element);
const starter = (name, extra) => ({ name, vegaPlayerId: name, externalId: name, vegaTeamId: "club", position: "F", ...extra });
const captain = starter("Captain", { isCaptain: true, officialPoints: 2 });
const normal = starter("Striker", { officialPoints: 4 });
const lineupStats = [captain, normal].map(({ name }, i) => ({
  playerId: name, name, matches: 1, minutes: 90, totals: { goals: 1, xg: i ? 0.75 : 0.5 },
}));
function dashboardSquad(players, stubs = {}) {
  const teams = { ...SQUADS, fpl: team("fpl", "7", { players }) };
  return {
    "../hooks/useFantasySquads.js": byDefault(() => ({ squads: teams })),
    "../hooks/useCompactRead.js": byDefault(() => ({ value: { data: { players: lineupStats } } })),
    ...stubs,
  };
}

test("expected points sort by the displayed captain value and switching games resets an unavailable sort", async (t) => {
  const board = await dashboard(t, { tab: "squad", client: {}, stubs: dashboardSquad([normal, captain]) });
  const sort = (e) => e.type === Segments && e.props.label === "fantasyClub.sortAria";
  await board.view.fire(sort, "onChange", "xpts");
  const body = board.view.html().split("<tbody>")[1].split("</tbody>")[0];
  assert.ok(body.includes("Captain") && body.includes("Striker") && body.indexOf("Captain") < body.indexOf("Striker"));
  assert.ok(board.view.find(sort).props.items.some(([key]) => key === "official"));
  await board.view.fire(sort, "onChange", "official");
  await board.choose(OTHER.shortName);
  assert.equal(board.view.find(sort).props.value, "perf");
});

for (const isBench of [false, true]) {
  test((isBench ? "a bench alone" : "a single starter") + " cannot certify an XI", async (t) => {
    const board = await dashboard(t, { tab: "squad", client: {}, stubs: dashboardSquad([{ ...normal, isBench }]) });
    const text = board.view.html();
    assert.ok(!text.includes("fantasyClub.deadline.ready"));
    if (isBench) assert.ok(!text.includes("fantasyClub.startersBasis"));
    assert.ok(!text.includes("fantasyClub.kpiVegaScore"));
  });
}

test("the fantasy squad and the comparison pool request only the available stats depth", async (t) => {
  let depth = "full";
  const seen = new Map();
  const board = await dashboard(t, { tab: "planner", client: {}, stubs: dashboardSquad([normal], {
    "../hooks/FootballContext.jsx": { useFootballData: () => ({ ...FOOTBALL, compactMode: true }) },
    "../hooks/useAccess.js": { useDepth: (feature) => ({ depth: feature === "playerStats" ? depth : "" }) },
    "../hooks/useCompactRead.js": byDefault((name, params) => {
      if (name === "players") seen.set(params.teams ? "team" : "league", params.depth || "");
      return NO_READ;
    }),
  }) });
  assert.deepEqual(Object.fromEntries(seen), { team: "full", league: "full" });
  depth = "";
  await board.view.fire(dashboardButton("tab.overview"));
  assert.deepEqual(Object.fromEntries(seen), { team: "", league: "" });
});

test("the planner flag filter lists only starters and a new squad can clear the filter", async () => {
  const { default: Pane } = await compile("components/fantasy/FantasyPlannerPane.jsx", {
    "next/link": link, "lucide-react": icons, "../../services/format.js": format,
    "../UI.jsx": { Grade: Nothing, Media: Nothing },
  });
  const a = { name: "Starter", hasFlag: true, nextFixtures: [] };
  const b = { name: "Reserve", hasFlag: true, nextFixtures: [], isBench: true };
  const table = (rows, starterFlags) => renderToStaticMarkup(React.createElement(Pane, {
    planner: { starterFlags, rows, captainPicks: [], benchOrder: [], differentials: [], hasFixtures: true },
    flagsOnly: true, href: String, t: word, ruleset: scoring.rulesetForProvider("fpl"),
  }));
  assert.match(table([a, b], [a]), /Starter/);
  assert.doesNotMatch(table([a, b], [a]), /Reserve/);
  assert.match(table([{ ...a, hasFlag: false }], []), /Starter/);
});

test("a valid empty official history is distinct from an unsupported competition", async () => {
  const { default: Pane } = await compile("components/fantasy/FantasyHistoryPane.jsx", {
    "lucide-react": icons, "../../services/format.js": format,
  });
  const text = (isPulselive) => renderToStaticMarkup(React.createElement(Pane, { isPulselive, t: word, summary: { rounds: [] } }));
  assert.match(text(true), /fantasyClub\.history\.empty/);
  assert.match(text(false), /fantasyClub\.history\.unavailable/);
});

test("a confirmed final score and cached scorers survive a failed live reread", async (t) => {
  const final = { match: "m_done04", status: "finished", score: { home: 2, away: 0 }, events: [
    liveEvent(1, "goal", "p_isco"),
    liveEvent(2, "goal", "p_other", { relatedPlayer: "p_isco" }),
    liveEvent(3, "red_card", "p_affengruber"),
  ] };
  const answers = { ...ANSWERS, [eventsPath]: { match_id: "m_done04", events: [] } };
  const { board } = await matchday(t, answers, async () => { throw failed(503); }, { liveScores: { ...LIVE, m_done04: final } });
  assert.equal(isco(board).livePoints, 11);
  assert.equal(board.live().liveData.liveTotal, 32);
});

test("bench history puts negative points below zero and shows the bench average in the active locale", async (t) => {
  const { default: Pane } = await compile("components/fantasy/FantasyHistoryPane.jsx", {
    "lucide-react": icons, "../../services/format.js": format,
  });
  const summary = analytics.summarizeFantasyHistory({ rounds: [
    { gameweek: 5, points: 45, benchPoints: -3, overallRank: 10 },
    { gameweek: 6, points: 44, benchPoints: 1, overallRank: 20 },
  ] });
  const pane = await openPage(t).mount(Pane, { summary, isPulselive: true,
    t: (key, vars) => key === "account.fantasy.gameweekShort" ? "R" + vars.gw : key });
  await pane.fire((e) => e.type === "button" && says("fantasyClub.history.benchMode")(e));
  const rects = (style) => pane.all((e) => e.type === "rect" && e.props.className === style).map((e) => e.props);
  const pts = rects("fc-chart__bar"), bench = rects("fc-chart__bar--bench");
  assert.equal(bench.length, 2);
  assert.ok(pts[0].y >= 18 && bench[0].height > 0 && bench[0].y + bench[0].height <= 206.0001);
  assert.ok(Math.abs(pts[0].y + pts[0].height - bench[0].y) < 0.0001);
  assert.match(pane.html(), /fantasyClub\.history\.avgGw[^<]*-1/);
  assert.equal(rects("fc-chart__hit")[0]["aria-label"], "R5");
  assert.ok(pane.html().includes(">R5</text>"));
});

test("an estimated Fantasy match displays the break and added time on its own row", async () => {
  const { estimateLiveFantasyFromVega } = await import("../dashboard/frontend/src/services/fantasy-analytics.js");
  const { default: Pane } = await compile("components/fantasy/FantasyLivePane.jsx", {
    "next/link": link, "lucide-react": icons, "../UI.jsx": { Media: Nothing },
  });
  const match = season.find((fx) => fx.id === IN_PLAY.match);
  for (const [clock, label] of [
    [{ status: "half_time", minute: null, period: "half_time" }, "common.halfTime"],
    [{ status: "in_play", minute: 45, minuteAdded: 3, period: "first_half" }, "45+3′"],
  ]) {
    const liveData = estimateLiveFantasyFromVega({
      providerId: "laliga_fantasy",
      squad: { players: [{ name: "Salas", vegaPlayerId: "p_salas", vegaTeamId: "t_Sevilla" }] },
      clubFixtures: new Map([["t_Sevilla", match]]),
      liveScores: { [match.id]: { ...IN_PLAY, ...clock } },
    });
    const html = renderToStaticMarkup(React.createElement(Pane, { t: word, href: String, liveData }));
    assert.ok(html.includes(`${label} · 0–3`), label);
  }
});
