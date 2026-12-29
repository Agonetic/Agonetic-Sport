// A club profile ranks its club against its league: the league's matches come in one read
// (/api/read/league) where each club was read on its own, and the cohort is the same.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { summarizeEuropeMatches, buildEuropePoolFromSummary } from "../dashboard/shared/europe-pool.js";
import { compileSource } from "./support/compile.mjs";

const root = fileURLToPath(new URL("../", import.meta.url)),
  requireLocal = createRequire(path.join(root, "dashboard/package.json")),
  React = requireLocal("react");

const LIGUE_1 = { id: "l_3FJFUl", name: "Ligue 1", country: "FRA" };
const CUP = "l_0bfbkO";
const CLUBS = ["t_aaaaa1", "t_aaaaa2", "t_aaaaa3"].map((id) => ({ id, name: id, imageUrl: null, country: "FRA" }));
const match = (id, leagueId, home, away, hs, as, day, xg) => ({
  id, leagueId, date: day, timeUtc: "19:00", status: "finished",
  home: { id: home, name: home, imageUrl: null, score: hs },
  away: { id: away, name: away, imageUrl: null, score: as },
  coverage: { teamStatsReliable: true },
  stats: [{ key: "expected_goals", home: xg[0], away: xg[1] }, { key: "total_shots", home: 14, away: 9 }],
});
const MATCHES = [
  match("m_aaaaa1", LIGUE_1.id, "t_aaaaa1", "t_aaaaa2", 2, 0, "2025-08-16", [1.9, 0.4]),
  match("m_aaaaa2", LIGUE_1.id, "t_aaaaa2", "t_aaaaa3", 1, 1, "2025-08-23", [1.1, 0.9]),
  match("m_aaaaa3", LIGUE_1.id, "t_aaaaa3", "t_aaaaa1", 0, 3, "2025-08-30", [0.3, 2.6]),
  // A club's own read also carries its other competitions: they are not the league's.
  match("m_aaaaa4", CUP, "t_aaaaa1", "t_outsid", 1, 0, "2025-09-17", [1.2, 0.2]),
  { ...match("m_aaaaa5", LIGUE_1.id, "t_aaaaa1", "t_aaaaa3", null, null, "2026-02-01", [null, null]), status: "not_started" },
];
const page = (matches) => ({ pages: [{ matches, fixtures: [], appearances: [], teams: [], competitions: [] }] });

/** club-scout.js with its real code; React, the football context and the reads stubbed. */
function loadClubScout(reads, params_seen, standings = async () => ({ ok: false }), wait, teams = CLUBS, matches = MATCHES) {
  const stubs = {
    react: React,
    "../hooks/FootballContext.jsx": { useFootball: () => null },
    "../data-url.js": { apiUrl: (p) => p },
    // The league's official table, for the points it took from a club; every other read is a mistake.
    "./public-api-fetch.js": {
      publicApiFetch: async (url) =>
        url.startsWith("/api/standings?") ? standings(url) : assert.fail("no other read"),
    },
    "./compact-reads.js": {
      compactGeneration: (manifest) => manifest?.publicationVersion || "",
      compactScope: (ids) => ids.join(","),
      supportsCompactRead: (manifest, kind) => manifest?.capabilities?.compactReads?.[kind] === true,
      readCompact: async () => assert.fail("no single read"),
      readCompactPages: async (kind, params) => {
        reads.push([kind, params.team || params.league || params.leagues, params.detail || ""]);
        params_seen?.push([kind, params]);
        await wait?.(kind, params);
        // The league's clubs are read by name and crest alone: no analysis.
        if (kind === "clubs") return assert.equal(params.analysis, undefined), { pages: [{ clubs: teams }] };
        if (kind === "league")
          return page(matches.filter((m) => m.leagueId === params.league && (!params.played || m.status === "finished")));
        if (kind === "club") return page(MATCHES.filter((m) => m.home.id === params.team || m.away.id === params.team));
        return assert.fail("unexpected read " + kind);
      },
    },
  };
  const cache = new Map();
  const load = (file) => {
    if (cache.has(file)) return cache.get(file).exports;
    const mod = { exports: {} };
    cache.set(file, mod);
    const code = compileSource(fs.readFileSync(file, "utf8"), file);
    vm.runInThisContext("(function(require,module,exports,process){" + code + "\n})", { filename: file })(
      (name) => {
        if (name in stubs && (file.endsWith("club-scout.js") || name === "react")) return stubs[name];
        if (!name.startsWith(".")) return requireLocal(name);
        return load(path.resolve(path.dirname(file), name));
      },
      mod,
      mod.exports,
      process,
    );
    return mod.exports;
  };
  return load(path.join(root, "dashboard/frontend/src/services/club-scout.js"));
}

test("one read of the league's matches gives the cohort read club by club", async () => {
  const reads = [];
  const scout = loadClubScout(reads);
  const publication = { season: "2025/2026", generation: "7" };
  const byClub = await scout.leagueCohort(LIGUE_1, publication).promise;
  assert.deepEqual(reads, [
    ["clubs", LIGUE_1.id, ""],
    ["club", "t_aaaaa1", "summary"],
    ["club", "t_aaaaa2", "summary"],
    ["club", "t_aaaaa3", "summary"],
  ]);
  reads.length = 0;
  // Another publication: the cohort of a league is kept per publication.
  const whole = await scout.leagueCohort(LIGUE_1, { ...publication, generation: "8", whole: true }).promise;
  assert.deepEqual(reads, [
    ["clubs", LIGUE_1.id, ""],
    ["league", LIGUE_1.id, "summary"],
  ]);
  assert.deepEqual(JSON.parse(JSON.stringify(whole)), JSON.parse(JSON.stringify(byClub)));
  assert.deepEqual(
    whole.clubs.map((c) => [c.id, c.position, c.record.matches, c.record.points]),
    [["t_aaaaa1", 1, 2, 6], ["t_aaaaa2", 2, 2, 1], ["t_aaaaa3", 3, 2, 1]],
  );
  // The cup match and the match to come count for no club of the league.
  assert.ok(whole.clubs.every((c) => c.rows.every((row) => row.match.leagueId === LIGUE_1.id && row.match.status === "finished")));
});

test("the league's matches name no publication where the API validates them by their version", async () => {
  const reads = [],
    params = [];
  const scout = loadClubScout(reads, params);
  const publication = { season: "2025/2026", generation: "12", whole: true, played: true };
  const pinned = await scout.leagueCohort(LIGUE_1, publication).promise;
  const kept = await scout.leagueCohort(LIGUE_1, { ...publication, generation: "13", versioned: { league: true } }).promise;
  assert.deepEqual(JSON.parse(JSON.stringify(kept)), JSON.parse(JSON.stringify(pinned)));
  // The league's clubs are still the publication's; its matches name none.
  assert.deepEqual(
    params.map(([kind, p]) => [kind, p.generation]),
    [["clubs", "12"], ["league", "12"], ["clubs", "13"], ["league", undefined]],
  );
});

test("the same publication is read once, whoever asks", async () => {
  const reads = [];
  const scout = loadClubScout(reads);
  const publication = { season: "2025/2026", generation: "9", whole: true };
  const [a, b] = await Promise.all([scout.leagueCohort(LIGUE_1, publication).promise, scout.leagueCohort(LIGUE_1, publication).promise]);
  assert.equal(a, b);
  assert.equal(reads.length, 2);
});

test("a page left open keeps the last two publications' cohorts, not every one since it was opened", async () => {
  const reads = [];
  const scout = loadClubScout(reads);
  const cohort = (generation) => scout.leagueCohort(LIGUE_1, { season: "2025/2026", generation: String(generation), whole: true }).promise;
  for (let generation = 30; generation < 50; generation++) await cohort(generation);
  assert.equal(reads.length, 40);
  // The publication shown and the one before it are not read again.
  const [shown, before] = [await cohort(49), await cohort(48)];
  assert.equal(await cohort(49), shown);
  assert.equal(await cohort(48), before);
  assert.equal(reads.length, 40);
  // The older ones were let go: asked for, they are read again.
  await cohort(30);
  assert.equal(reads.length, 42);
});

test("two seasons and several leagues of one publication are all kept", async () => {
  const reads = [];
  const scout = loadClubScout(reads);
  const asked = [];
  for (const season of ["2024/2025", "2025/2026"])
    for (const id of ["l_3FJFUl", "l_aaaaa1", "l_aaaaa2"]) asked.push([{ ...LIGUE_1, id }, { season, generation: "60", whole: true }]);
  const first = await Promise.all(asked.map(([league, publication]) => scout.leagueCohort(league, publication).promise));
  const count = reads.length;
  const again = await Promise.all(asked.map(([league, publication]) => scout.leagueCohort(league, publication).promise));
  again.forEach((value, i) => assert.equal(value, first[i]));
  assert.equal(reads.length, count);
});

test("a read let go that fails later does not take away the one that replaced it", async () => {
  const reads = [];
  const held = [];
  // The first read of the league at publication 70 waits, then fails.
  const scout = loadClubScout(reads, undefined, undefined, (kind, { generation }) =>
    kind === "league" && generation === "70" && !held.length ? new Promise((_, reject) => held.push(reject)) : null);
  const at = (generation) => scout.leagueCohort(LIGUE_1, { season: "2025/2026", generation, whole: true }).promise;
  const failing = assert.rejects(at("70"), /network/);
  await at("71");
  await at("72");
  const again = at("70");
  assert.equal(reads.length, 8, "publication 70, let go, is read again");
  const replaced = await again;
  held[0](new Error("network"));
  await failing;
  const count = reads.length;
  assert.equal(await at("70"), replaced);
  assert.equal(reads.length, count);
});

test("the finished matches alone give the same cohort", async () => {
  const reads = [];
  const scout = loadClubScout(reads);
  const all = await scout.leagueCohort(LIGUE_1, { season: "2025/2026", generation: "10", whole: true }).promise;
  const played = await scout.leagueCohort(LIGUE_1, { season: "2025/2026", generation: "11", whole: true, played: true }).promise;
  assert.deepEqual(JSON.parse(JSON.stringify(played)), JSON.parse(JSON.stringify(all)));
});

test("a club's league is its domestic competition with most matches played", () => {
  const scout = loadClubScout([]);
  const competitions = [
    { id: LIGUE_1.id, name: "Ligue 1", country: "FRA", imageUrl: "https://img.example/l1.png" },
    { id: CUP, name: "Champions League", country: "UEFA", imageUrl: null },
  ];
  const data = { matches: MATCHES, fixtures: [], appearances: [], teams: [], competitions };
  const { league, competitions: played } = scout.clubLeagues(data, "t_aaaaa1");
  assert.deepEqual([league.id, league.country, league.imageUrl], [LIGUE_1.id, "FRA", "https://img.example/l1.png"]);
  assert.deepEqual(played.map((c) => c.id), [LIGUE_1.id, CUP]);
  // Without a domestic competition, its first one; without a match, none.
  const european = { ...data, matches: MATCHES.filter((m) => m.leagueId === CUP) };
  assert.equal(scout.clubLeagues(european, "t_aaaaa1").league.id, CUP);
  assert.equal(scout.clubLeagues(data, "t_nobody").league, undefined);
});

test("the page's read of a club is recognised before its comparisons start", () => {
  const scout = loadClubScout([]);
  const own = MATCHES.filter((m) => [m.home.id, m.away.id].includes("t_aaaaa1"));
  assert.equal(scout.isClubRead({ matches: own }, "t_aaaaa1"), true);
  // The league's matches, or another club's read still on the page: not this club's.
  assert.equal(scout.isClubRead({ matches: MATCHES }, "t_aaaaa1"), false);
  assert.equal(scout.isClubRead({ matches: own }, "t_aaaaa2"), false);
  // A club without match statistics is ranked against nothing.
  assert.equal(scout.isClubRead({ matches: own.map((m) => ({ ...m, stats: [] })) }, "t_aaaaa1"), false);
  for (const data of [null, {}, { matches: [] }]) assert.equal(scout.isClubRead(data, "t_aaaaa1"), false);
  assert.equal(scout.isClubRead({ matches: own }, null), false);
});

test("the points a league took from a club are off its total and its place, not off what each match gave", async () => {
  const row = (id, wins, draws, losses, points) => ({ id, wins, draws, losses, played: wins + draws + losses, points });
  const official = (first) => ({
    source: "SportScore",
    tables: [{ rows: [row("t_aaaaa2", 0, 1, 1, 1), row("t_aaaaa3", 0, 1, 1, 1), row("t_aaaaa1", 2, 0, 0, first)] }],
  });
  const answers = (body, urls = []) => async (url) => (urls.push(url), { ok: true, json: async () => body });
  const publication = { season: "2025/2026", generation: "20", whole: true };
  const cohort = async (standings) => {
    const { clubs } = await loadClubScout([], undefined, standings).leagueCohort(LIGUE_1, publication).promise;
    return clubs;
  };
  const urls = [];
  const clubs = await cohort(answers(official(0), urls));
  assert.deepEqual(urls, [`/api/standings?competition=${LIGUE_1.id}&season=2025%2F2026`]);
  assert.deepEqual(
    clubs.map((c) => [c.id, c.position, c.record.points, c.record.deducted ?? 0]),
    [["t_aaaaa2", 1, 1, 0], ["t_aaaaa3", 2, 1, 0], ["t_aaaaa1", 3, 0, 6]],
  );
  // What its matches gave, beside their xPts, is what it was: only the total and the place move.
  const [same] = (await cohort()).filter((c) => c.id === "t_aaaaa1"),
    last = clubs[2];
  assert.equal(same.record.points, 6);
  assert.deepEqual(
    [last.pairedActualPoints, last.pairedPointsDelta, last.values, last.xptsPosition],
    [6, same.pairedPointsDelta, same.values, same.xptsPosition],
  );
  // Nothing taken, a table worked out from the results, several tables, no answer: the results' points.
  for (const standings of [
    answers(official(6)),
    answers({ ...official(0), source: "Vega" }),
    answers({ ...official(0), tables: [...official(0).tables, ...official(0).tables] }),
    answers({}),
    async () => ({ ok: false }),
    async () => {
      throw new Error("offline");
    },
  ])
    assert.deepEqual(
      (await cohort(standings)).map((c) => [c.id, c.record.points]),
      [["t_aaaaa1", 6], ["t_aaaaa2", 1], ["t_aaaaa3", 1]],
    );
});

test("a league without an official table asks for none", async () => {
  const other = { id: "l_nowhere", name: "Elsewhere", country: "XXX" };
  await loadClubScout([], undefined, async () => assert.fail("no table to read")).leagueCohort(other, {
    season: "2025/2026",
    generation: "21",
    whole: true,
  }).promise;
});

test("expected positions on the club and European pages match preview with full and partial coverage", async () => {
  const teams = [...CLUBS, { ...CLUBS[0], id: "t_aaaaa4", name: "D" }];
  const games = [[1,2,.6,.4],[3,4,.1,.2],[1,3,.1,.5],[2,4,.8,.15],
    [1,4,.55,.1],[2,3,.7,.2],[2,1,.4,.6],[4,3,.3,.2]];
  const season = "2025/2026";
  for (const [mode, expected] of [["full", [2,1,3,4]], ["gap", [1,2,4,3]], ["tie", [1,2,3,4]],
    ["tie-gap", [1,2,3,4]], ["tie-goals", [1,3,2,4]], ["close", [1,4,2,3]], ["close-gap", [1,4,2,3]]]) {
    const matches = games.map(([a, b, x, y], i) => {
      const missing = (mode === "gap" && i === 2) || (mode === "close-gap" && (i === 2 || i === 3)) ||
        (mode === "tie-gap" && [3, 5, 6].includes(i)) ||
        (mode === "tie-goals" && ![0, 1, 5, 7].includes(i));
      if (mode === "tie-goals") [x,y] = [1, 3].includes(a) ? [.2,0] : [0,.2];
      if (mode === "tie-gap") x = y = .1;
      if (mode.startsWith("close")) [x,y] = [[.172,.095],[.187,.119]][i] ?? [.4,.4];
      if (mode === "tie") x = y = .4;
      const game = match("m_aaaaa" + i, LIGUE_1.id, teams[a-1].id, teams[b-1].id,
        0, mode === "tie" && b === 4 ? 1 : 0, season.slice(0, 4) + "-09-0" + (i + 1), missing ? [null, null] : [x,y]);
      game.stats[1].home = game.stats[1].away = 1;
      if (!missing) game.outcome = [x*(1-y), x*y+(1-x)*(1-y), y*(1-x)].map((n) => Number(n.toFixed(4)));
      return game;
    });
    const scout = loadClubScout([], undefined, undefined, undefined, teams, matches);
    const { clubs } = await scout.leagueCohort(LIGUE_1, { season, generation: "10", whole: true }).promise;
    const pool = buildEuropePoolFromSummary(summarizeEuropeMatches({
      season, leagues: [LIGUE_1], clubs: teams.map((team) => ({ ...team, leagueId: LIGUE_1.id })), matches,
    }));
    const byId = new Map(clubs.map((club) => [club.id, club]));
    if (mode === "gap") {
      const top = teams.slice(0, 2).map(({ id }) => byId.get(id));
      assert.deepEqual(top.map((club) => [club.pairedMatches, +club.pairedExpectedPoints.toFixed(3)]), [[3,5.065],[4,6.31]]);
    }
    assert.deepEqual(teams.map(({ id }) => byId.get(id).xptsPosition), expected, mode);
    assert.deepEqual(teams.map(({ id }) => pool.strength.get(id).xptsPosition), expected, mode);
  }
});
