import test from "node:test";
import assert from "node:assert/strict";
import { tree } from "./support/render-tree.mjs";
import { React } from "./support/render-component.mjs";
import {
  createPublicApiTransport,
  wasPublicApiThrottle,
} from "../dashboard/frontend/src/services/public-api-fetch.js";
import { createResourceCache } from "../dashboard/frontend/src/services/resource-cache.js";

// Capture the same key and loader each hook gives useResource, then exercise the
// real cache, json and reconnect logic with a controlled cut before the HEAD.
const cache = createResourceCache();
let network;
const resources = tree({
  "services/resource-cache.js": { createResourceCache: () => cache },
  "services/public-api-fetch.js": {
    publicApiFetch: (...args) => network(...args),
    wasPublicApiThrottle,
  },
})("services/resources.js");
const reads = [];
const app = tree({
  react: {
    ...React,
    useMemo: (fn) => fn(),
    useReducer: (_, value) => [value, () => {}],
    useEffect() {},
  },
  "hooks/useAccess.js": { useDepth: () => ({ open: true, depth: "full" }) },
  "services/resources.js": {
    ...resources,
    useResource(key, loader, enabled = true) {
      if (enabled) reads.push({ key, loader });
      return { loading: true };
    },
  },
});
const site = (file) => app("services/" + file + ".js");
const season = "2026/2027",
  league = "l_4WFCIZ",
  match = "m_abcdef",
  team = "t_abcdef",
  player = "p_abcdef";

function capture(file, hook, ...args) {
  const start = reads.length;
  site(file)[hook](...args);
  const two = [
    "useSeasonProjection",
    "useMatchForecast",
    "useMatchPreviewInsights",
  ].includes(hook);
  assert.equal(reads.length - start, two ? 2 : 1, hook);
  if (two) {
    assert.notEqual(reads[start].key, reads[start + 1].key);
    reads[start + 1].depth = "full";
  }
  return reads[start];
}

capture("forecasts", "useSeasonProjection", league, season);
capture("forecasts", "useMatchForecast", match);
capture(
  "forecasts",
  "useMatchOdds",
  {
    id: match,
    leagueId: league,
    season,
    home: { id: team },
    away: { id: "t_ghijkl" },
    timeUtc: "2099-01-01T10:00:00Z",
  },
  true,
);
capture("forecasts", "useMatchWinProbability", match);
capture("league-history", "useLeagueHistory", league, "2019/2020");
const preview = capture(
  "match-preview-insights",
  "useMatchPreviewInsights",
  match,
);
capture("nations", "useNations", season);
capture("nations", "useNation", team, season);
capture("nations", "useNationLines", [team], season);
const form = capture("player-form", "usePlayerForm", season, "all", "up");
capture("player-replacements", "usePlayerReplacements", player, season, {});
capture("player-availability", "usePlayerReturn", player);
const swaps = capture("player-swap", "usePlayerSwapRead", season, player, [
  "p_ghijkl",
  "p_mnopqr",
]);
capture("power-ranking", "useWholeRanking", season);
capture("power-ranking", "useClubRanking", season);
capture("profile-blocks", "useClubSquad", team, season);
capture("profile-blocks", "usePlayerPhysical", player, season);
capture("profile-blocks", "usePlayerStyle", player, season);
capture("season-read", "useSeasonRead", "players", "halves", season, player);
capture("season-read", "useSeasonRead", "teams", "passing", season, team);
const absences = capture("team-absences", "useTeamAbsences", team);
capture("team-absences", "useMatchAbsences", match);
const cup = capture("worldcup-matches", "useWorldCupMatch", "M-2018-01");
const index = capture("worldcup-matches", "useWorldCupIndex", "2018");
capture("league-rounds", "useLeagueRounds", league, season);
const round = capture("league-rounds", "useLeagueRound", league, season, "r1");
capture("league-rounds", "useLeagueRace", league, season, "r1");
const grades = capture("match-grades", "useMatchGrades", match);

async function interrupted({ key, loader }, { keep, fallback = false } = {}) {
  const cut = Promise.withResolvers(),
    resume = Promise.withResolvers();
  const transport = createPublicApiTransport({
    patient: true,
    sleep() {
      cut.resolve();
      return resume.promise;
    },
  });
  const calls = [];
  let online = false;
  network = (url, options) =>
    transport.read(url, options, async (url, { method = "GET", signal }) => {
      calls.push({ url, method, signal });
      if (fallback && calls.length === 1)
        return new Response(null, { status: 400 });
      if (!online) throw new TypeError("cut");
      return Response.json({ data: { id: team } });
    });
  const leave = cache.subscribe(key, () => {});
  const pending = cache.load(key, loader, { force: true });
  await Promise.race([
    cut.promise,
    pending.then(() => assert.fail("expected reconnection")),
  ]);
  const release = keep?.(key);
  leave();
  await Promise.resolve();
  online = true;
  resume.resolve();
  await pending.catch((err) => assert.equal(err.name, "AbortError"));
  release?.();
  return calls;
}

for (const read of reads) {
  test("last observer leaves during reconnect — " + read.key, async () => {
    const calls = await interrupted(read);
    assert.deepEqual(
      calls.map((c) => c.method),
      read === swaps ? ["GET", "GET"] : ["GET"],
    );
    for (const call of calls) {
      assert.equal(call.signal?.aborted, true);
      const url = new URL(call.url, "https://example.test");
      assert.equal(url.searchParams.get("depth"), read.depth ?? null);
    }
    assert.equal(cache.value(read.key), undefined);
  });
}

test("the player form 400 fallback shares the list's cancellation", async () => {
  const calls = await interrupted(form, { fallback: true });
  assert.deepEqual(
    calls.map((c) => c.method),
    ["GET", "GET"],
  );
  assert.match(calls[0].url, /[?&]list=grades/);
  assert.doesNotMatch(calls[1].url, /[?&]list=/);
  assert.equal(calls[1].signal, calls[0].signal);
  assert.equal(calls[1].signal.aborted, true);
});

for (const [label, keep] of [
  ["a second observer", (key) => cache.subscribe(key, () => {})],
  ["an explicit preload", () => site("team-absences").primeTeamAbsences(team)],
]) {
  test(label + " keeps the shared read alive through the cut", async () => {
    const calls = await interrupted(absences, { keep });
    assert.deepEqual(
      calls.map((c) => c.method),
      ["GET", "HEAD", "GET"],
    );
    assert.equal(calls[0].signal.aborted, false);
    assert.equal(calls[2].signal, calls[0].signal);
    assert.deepEqual(cache.value(absences.key), { id: team });
  });
}

test("absent answers keep each endpoint's contract", async () => {
  network = async () => new Response(null, { status: 404 });
  assert.equal(await absences.loader(), null);
  assert.equal(await round.loader(), null);
  assert.deepEqual(await grades.loader(), new Map());
  assert.deepEqual(await swaps.loader(), [null, null]);
  assert.deepEqual(await index.loader(), []);
  await assert.rejects(cup.loader(), { status: 404 });
  network = async () => new Response(null, { status: 500 });
  await assert.rejects(absences.loader(), { status: 500 });
  await assert.rejects(form.loader(), { status: 500 });
  assert.equal(await preview.loader(), null);
  assert.deepEqual(await index.loader(), []);
});

test("failed connection probes leave optional match and cup reads eligible for reconnect", async () => {
  const local = createResourceCache();
  const domestic = capture(
    "cup-projection",
    "useCupProjectionState",
    { source: "open-matchday", folder: "cup-x" },
    season,
  );
  const nations = capture(
    "nations-projection",
    "useNationsProjection",
    "A",
    season,
  );
  const targets = [
    ...reads.filter((row) => row.key.startsWith("preview-insights:")),
    index,
    domestic,
    nations,
  ];
  assert.equal(targets.length, 5);
  const transport = createPublicApiTransport({
    patient: true,
    sleep: async () => {},
  });
  const calls = [];
  let online = false;
  network = (url, options) =>
    transport.read(url, options, async (path, { method = "GET" }) => {
      calls.push([path, method]);
      if (!online) throw new TypeError("disconnected");
      return Response.json({
        cups: [
          { key: "cup-x", format: "table-v1", id: "domestic" },
          { key: "nations-league", format: "rounds-v1", id: "nations" },
        ],
        data: { id: match, matches: [match] },
      });
    });
  const load = (row, extra) =>
    local.load(row.key, row.loader, { keepError: 300000, ...extra });
  const lost = await Promise.allSettled(targets.map((row) => load(row)));
  assert.deepEqual(
    lost.map((entry) => entry.reason?.final),
    Array(5).fill(true),
  );
  assert.ok(calls.some(([, method]) => method === "HEAD"));
  const count = calls.length;
  online = true;
  await Promise.allSettled(targets.map((row) => load(row)));
  assert.equal(calls.length, count);
  const values = await Promise.all(
    targets.map((row) => load(row, { reconnect: local.peek(row.key) })),
  );
  assert.deepEqual(values, [
    { id: match, matches: [match] },
    { id: match, matches: [match] },
    [match],
    "domestic",
    "nations",
  ]);
  assert.equal(
    calls.slice(count).filter(([url]) => url.endsWith("/api/cups/index"))
      .length,
    1,
  );
});
