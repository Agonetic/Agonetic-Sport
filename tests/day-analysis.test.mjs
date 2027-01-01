// The « Analyse » view of a day (hooks/useDayAnalysis.js) reads up to fourteen leagues, then replays each one's season.
// Failure modes, written before the code:
//  1. The calculation holds the page: on a phone nothing answered for five seconds. It goes by slices, and the page
//     gets a turn between two.
//  2. A day left while it loads: its reads go on in front of the next day's, and its leagues are calculated for nobody.
//     Someone who taps through a week had seven days calculated, six thrown away.
//  3. The slices change what is shown: the same matches, the same figures as the calculation in one go.
//  4. A hidden tab's timers run once a second: someone who looks at another tab while the day is calculated came back to a
//     day that was not ready, three seconds away on a computer.
//  5. A calculation that fails, or a league that has no answer, leaves the others out.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";
import { compileSource } from "./support/compile.mjs";
import * as models from "../dashboard/frontend/src/services/analysis-models.js";
import * as resources from "../dashboard/frontend/src/services/resources.js";
import * as forecasts from "../dashboard/frontend/src/services/forecasts.js";
import * as pools from "../dashboard/frontend/src/services/pool.js";
import * as zones from "../dashboard/frontend/src/services/standings-zones.js";

const file = path.join(
  path.dirname(fileURLToPath(import.meta.url)),
  "../dashboard/frontend/src/hooks/useDayAnalysis.js",
);
const { inSlices } = pools;
const turn = () => new Promise((next) => setTimeout(next));

/** A league of six clubs, everyone twice, the first ten matches played. */
function leagueOf(id) {
  const clubs = Array.from({ length: 6 }, (_, i) => ({
      id: `${id}_${i}`,
      name: `Club ${i}`,
    })),
    matches = [];
  for (const home of clubs)
    for (const away of clubs) {
      if (home === away) continue;
      const k = matches.length;
      matches.push(
        k < 10
          ? {
              id: `${id}_m${k}`,
              date: "2026-10-01",
              status: "finished",
              home: { ...home, score: k % 3 },
              away: { ...away, score: 1 },
            }
          : {
              id: `${id}_m${k}`,
              date: "2027-01-03",
              status: "not_started",
              home,
              away,
              rates: { home: 1.2 + k / 40, away: 1 },
            },
      );
    }
  return {
    matches,
    teams: clubs.map((club, i) => ({
      id: club.id,
      points: 3 * i,
      places: Array(6).fill(1 / 6),
    })),
  };
}
/** The day the hook reads: three matches to come and one played in each of `leagues`. */
const dayOf = (leagues) =>
  Object.entries(leagues).map(([id, { matches }]) => ({
    id,
    entries: [matches[0], ...matches.slice(10, 13)].map((m) => ({
      kickoff: null,
      fixture: {
        ...m,
        season: "2026/2027",
        home_team: m.home,
        away_team: m.away,
      },
    })),
  }));

/** The hook's own code; React, the football context and the reads are stubs. Gives the loader it hands to useResource. */
function loaderOf(leagues, read = async (value) => value, groups, access = { open: true, depth: "" }) {
  const asked = [];
  let loader, cacheKey;
  const answer = (key, value) => [key, () => value];
  const stubs = {
    react: { useMemo: (make) => make() },
    "./useAccess.js": {
      useDepth(feature) {
        assert.equal(feature, "finalPlaces");
        return access;
      },
    },
    "./FootballContext.jsx": {
      useFootball: () => ({
        statusKnown: true,
        season: "2026/2027",
        manifest: { publicationVersion: "1" },
      }),
    },
    "../services/analysis-models.js": models,
    "../services/pool.js": pools,
    "../services/standings-zones.js": zones,
    "../services/forecasts.js": {
      seasonProjectionResource: (id, season, depth) =>
        answer(
          `projection:${id}${depth ? ":" + depth : ""}`,
          leagues[id].teams && {
            teams: access.depth && depth !== access.depth
              ? leagues[id].teams.map(({ places, ...team }) => team)
              : leagues[id].teams,
          },
        ),
      winProbabilityResource: (id) =>
        answer(`before:${id}`, {
          points: [{ minute: 0, home: 0.4, draw: 0.3, away: 0.3 }],
        }),
    },
    "../services/match-nav.js": {
      loadMatchNav: (f, { league }) => ({ matches: leagues[league].matches }),
    },
    "../services/resources.js": {
      primeResource: async (key, load, options = {}) => {
        asked.push(key);
        return read(load(options), key);
      },
      useResource: (key, load) => ((cacheKey = key), (loader = load), {}),
    },
  };
  const reads = stubs["../services/resources.js"];
  reads.primeHeldResource = reads.primeResource;
  reads.json = async () => ({ matches: {} });
  if (groups) {
    stubs["../services/resources.js"] = {
      ...resources,
      useResource: reads.useResource,
    };
    stubs["../services/forecasts.js"] = forecasts;
  }
  const module = { exports: {} };
  vm.runInThisContext(
    `(function(require,module,exports){${compileSource(fs.readFileSync(file, "utf8"), file)}})`,
    { filename: file },
  )(
    (name) => stubs[name] || assert.fail(`unexpected import ${name}`),
    module,
    module.exports,
  );
  module.exports.default(groups ?? dayOf(leagues));
  return { loader, asked, cacheKey };
}
const leaguesOf = (...ids) =>
  Object.fromEntries(ids.map((id) => [id, leagueOf(id)]));

test("daily stakes request available places and never share an open day's cache with a closed plan", async () => {
  const keys = new Set();
  for (const access of [{ open: true, depth: "full" }, { open: true, depth: "" }, { open: false, depth: "" }]) {
    const { loader, asked, cacheKey } = loaderOf(leaguesOf("l_a"), undefined, undefined, access);
    const day = await loader({ signal: new AbortController().signal });
    const samples = day.filter(m => !m.finished).map(m => m.stakes.length);
    assert.deepEqual(samples, access.open ? [2, 2, 2] : [0, 0, 0]);
    assert.deepEqual(asked.filter(key => key.startsWith("projection:")),
      access.open ? [access.depth ? "projection:l_a:full" : "projection:l_a"] : []);
    keys.add(cacheKey);
  }
  assert.equal(keys.size, 3);
});

test("the day's figures are those of each league calculated in one go", async () => {
  const leagues = leaguesOf("l_a", "l_b"),
    { loader } = loaderOf(leagues),
    day = await loader({ signal: new AbortController().signal });
  assert.equal(day.length, 8);
  assert.deepEqual(
    day.filter((m) => m.before).map((m) => m.id),
    ["l_a_m0", "l_b_m0"],
  );
  for (const id of Object.keys(leagues)) {
    const targets = leagues[id].matches.slice(10, 13).map((m) => m.id),
      goals = new Map(
        leagues[id].teams.map((team) => [
          team.id,
          models.stakeOf(
            team.places,
            zones.projectionZones(id, leagues[id].teams),
          ),
        ]),
      ),
      odds = models.leagueStakes(leagues[id].matches, {
        targets,
        reaches: (place, club) => goals.get(club).reaches(place),
        official: leagues[id].teams,
        runs: 2000,
      });
    for (const target of targets) {
      const { stakes } = day.find((m) => m.id === target);
      assert.equal(stakes.length, 2);
      for (const { club, odds: shown } of stakes)
        assert.deepEqual(
          shown,
          models.anchored(odds.get(target).get(club), goals.get(club).share),
        );
    }
  }
});

test("a league without an answer leaves the others in place", async () => {
  const leagues = leaguesOf("l_a", "l_b", "l_c");
  const { loader } = loaderOf(leagues, async (value, key) => {
    if (key === "projection:l_b" || key.startsWith("match-nav:l_c"))
      throw new Error("503");
    return value;
  });
  const day = await loader({ signal: new AbortController().signal }),
    weighed = (id) =>
      day.filter((m) => m.league === id && m.stakes.length).length;
  assert.deepEqual([weighed("l_a"), weighed("l_b"), weighed("l_c")], [3, 0, 0]);
  assert.equal(day.length, 12);
});

test("a day left while it reads asks for nothing more and calculates nothing", async (t) => {
  const leagues = leaguesOf(...Array.from({ length: 12 }, (_, i) => `l_${i}`)),
    held = [],
    left = new AbortController();
  const { loader, asked } = loaderOf(leagues, (value) =>
    left.signal.aborted
      ? value
      : new Promise((answer) => held.push(() => answer(value))),
  );
  const day = loader({ signal: left.signal });
  await turn();
  assert.equal(asked.length, 8, "eight reads at once");
  const replayed = t.mock.method(Math, "log");
  left.abort();
  for (const answer of held) answer();
  await assert.rejects(day, { name: "AbortError" });
  assert.equal(asked.length, 8);
  assert.equal(replayed.mock.callCount(), 0);
});

test("a day left while it calculates stops there", async (t) => {
  const leagues = leaguesOf(...Array.from({ length: 12 }, (_, i) => `l_${i}`)),
    left = new AbortController(),
    { loader } = loaderOf(leagues);
  // Two for each of a league's six clubs at each of its 2,000 replays: 288,000 calls for the twelve.
  const log = Math.log;
  let calls = 0;
  t.mock.method(Math, "log", (x) => (++calls === 6000 && left.abort(), log(x)));
  await assert.rejects(loader({ signal: left.signal }), { name: "AbortError" });
  assert.ok(calls >= 6000 && calls < 100_000, `${calls} calls`);
});

test("between two slices, the page gets a turn", async (t) => {
  let now = 0,
    turns = 0;
  t.mock.method(performance, "now", () => now);
  const steps = (function* () {
    for (let i = 0; i < 100; i++) {
      now += 5; // each step takes 5 ms
      yield;
    }
    return "done";
  })();
  const ticker = setInterval(() => turns++, 0);
  t.after(() => clearInterval(ticker));
  assert.equal(await inSlices(steps), "done");
  assert.ok(turns >= 5, `${turns} turns in 500 ms of calculation`);
});

test("a hidden tab does not wait for its timers", async (t) => {
  t.after(() => delete globalThis.document);
  globalThis.document = { hidden: true };
  const timer = t.mock.method(globalThis, "setTimeout");
  let now = 0,
    turns = 0;
  t.mock.method(performance, "now", () => now);
  const channel = new MessageChannel();
  t.after(() => channel.port1.close());
  channel.port1.onmessage = () => {
    turns++;
    channel.port2.postMessage(null);
  };
  channel.port2.postMessage(null);
  const steps = (function* () {
    for (let i = 0; i < 100; i++) {
      now += 5; // each step takes 5 ms
      yield;
    }
    return "done";
  })();
  assert.equal(await inSlices(steps), "done");
  assert.equal(timer.mock.callCount(), 0);
  assert.ok(turns >= 5, `${turns} turns of the page in 500 ms of calculation`);
  // Left while hidden, it stops all the same.
  const left = new AbortController();
  left.abort();
  await assert.rejects(inSlices(steps, left.signal), { name: "AbortError" });
});

test("a calculation that fails says so", async () => {
  const steps = (function* () {
    yield;
    throw new Error("no season");
  })();
  await assert.rejects(inSlices(steps), { message: "no season" });
});

// Use the site's real cache and transport. Only the season's navigation is already here.
const idsOf = (n) => Array.from({ length: n }, (_, i) => "m_d" + (41000 + i));
const keyOf = (id) => forecasts.winProbabilityResource(id)[0];
const curve = (match, last = 90) => ({
  match,
  status: "finished",
  model: { version: "inplay-v3" },
  inplay: { profile: [0.2, 0.2, 0.2, 0.1, 0.1, 0.1, 0.1] },
  rates: { home: 1.4, away: 1.1 },
  points: Array.from({ length: last + 1 }, (_, minute) => ({
    minute,
    home: Number(match.slice(-2)) / 100,
    score: [Number(minute >= 19), 0],
  })),
  events: [{ kind: "goal", side: "home", minute: 19 }],
});
function finishedDay(t, reply) {
  resources.rereadResources((key) => key.startsWith("match-win-probability:"));
  resources.updateResource("match-nav:l_day:2026/2027:1", { matches: [] });
  const calls = [];
  t.mock.method(globalThis, "fetch", async (input, { signal } = {}) => {
    const params = new URL(input, "https://api.test").searchParams;
    const ids = params.has("matches")
      ? params.get("matches").split(",")
      : [params.get("match")];
    calls.push({ ids, signal });
    const answer =
      ids.length === 1
        ? curve(ids[0])
        : { matches: Object.fromEntries(ids.map((id) => [id, curve(id)])) };
    return (await reply?.(ids, signal, answer)) ?? Response.json(answer);
  });
  const load = (ids, signal = new AbortController().signal) =>
    loaderOf({}, undefined, [
      {
        id: "l_day",
        entries: ids.map((id) => ({ fixture: { id, status: "finished" } })),
      },
    ]).loader({ signal });
  return { calls, load };
}

test("a full Saturday keeps 80 complete curves in day order for offline selection", async (t) => {
  const { calls, load } = finishedDay(t);
  const ids = idsOf(80);
  const day = await load(idsOf(130));
  assert.deepEqual(
    day.map((m) => m.id),
    ids,
  );
  assert.deepEqual(
    day.map((m) => m.before),
    ids.map((id) => curve(id).points[0]),
  );
  assert.deepEqual(
    calls.map((r) => r.ids.length),
    [16, 16, 16, 16, 16],
  );
  for (const id of ids)
    assert.deepEqual(
      await resources.primeResource(...forecasts.winProbabilityResource(id)),
      curve(id),
    );
  assert.equal(calls.length, 5);
});

test("only misses travel, including on an overlapping read and a one-match day", async (t) => {
  const { calls, load } = finishedDay(t);
  const [a, b, c, d, e] = idsOf(5);
  resources.updateResource(keyOf(a), curve(a));
  resources.updateResource(keyOf(b), null);
  const held = Promise.withResolvers();
  const reading = resources.primeResource(keyOf(c), () => held.promise);
  const pending = load([a, b, c, d, d, e]);
  await turn();
  held.resolve(curve(c));
  await reading;
  assert.deepEqual(
    (await pending).map((m) => m.before),
    [a, null, c, d, d, e].map((id) => id && curve(id).points[0]),
  );
  resources.rereadResources((key) => key === keyOf(d));
  await load([a, d]);
  assert.deepEqual(
    calls.map((r) => r.ids),
    [[d, e], [d]],
  );
});

test("a partial or old answer never puts someone else's curve under a match", async (t) => {
  const [a, b, c, d, e] = idsOf(5);
  const { load, calls } = finishedDay(t, (ids) => {
    if (ids.length > 1)
      return Response.json({
        matches: {
          [a]: curve(a),
          [b]: null,
          [c]: curve(d),
          [e]: { match: e, points: [] },
        },
      });
  });
  const day = await load([a, b, c, d, e]);
  assert.deepEqual(
    day.map((m) => m.before),
    [a, null, c, d, e].map((id) => id && curve(id).points[0]),
  );
  assert.deepEqual(
    calls.map((r) => r.ids),
    [[a, b, c], [d, e], [c], [d], [e]],
  );
});

test("a curve missing minutes is fetched again, a delayed status or extra time is kept", async (t) => {
  const ids = idsOf(6),
    [a, b, c, d, e, f] = ids;
  const delayed = { ...curve(d, 0), status: "not_started" },
    live = { ...curve(e), status: "in_play", points: [] },
    extra = { ...curve(f, 120), extraTime: true };
  const { calls, load } = finishedDay(t, (asked) => {
    if (asked.length > 1)
      return Response.json({
        matches: {
          [a]: { ...curve(a), points: curve(a).points.slice(1) },
          [b]: {
            ...curve(b),
            points: curve(b).points.filter((p) => p.minute !== 10),
          },
          [c]: { ...curve(c), status: null },
          [d]: delayed,
          [e]: live,
          [f]: extra,
        },
      });
  });
  await load(ids);
  assert.deepEqual(
    ids.map((id) => resources.cachedResource(keyOf(id))),
    [curve(a), curve(b), curve(c), delayed, live, extra],
  );
  assert.deepEqual(
    calls.map((r) => r.ids),
    [[a, b, c], [d, e, f], [a], [b], [c]],
  );
});

test("unsupported groups fall back, refusals and outages never multiply or seed false absences", async (t) => {
  const ids = idsOf(12);
  for (const status of [200, 400, 404, 401, 403, 409, 429, 500, 503]) {
    const { load, calls } = finishedDay(t, (asked) => {
      if (asked.length > 1)
        return Response.json(curve(asked[0]), {
          status,
          headers: { "Retry-After": "30" },
        });
    });
    const day = await load(ids);
    const old = [200, 400, 404].includes(status);
    assert.equal(
      day.filter((m) => m.before).length,
      old ? ids.length : 0,
      String(status),
    );
    // A server error is asked once more per group, a refusal or a throttle never.
    assert.equal(
      calls.length,
      old ? 2 + ids.length : status === 500 ? 4 : 2,
      String(status),
    );
    if (!old) {
      assert.equal(resources.cachedResource(keyOf(ids[0])), undefined);
      assert.deepEqual(
        await resources.primeResource(
          ...forecasts.winProbabilityResource(ids[0]),
        ),
        curve(ids[0]),
      );
    }
  }
});

test("a day left mid-read relinquishes both groups but a shared match continues", async (t) => {
  const pending = Promise.withResolvers(),
    left = new AbortController();
  const { load, calls } = finishedDay(t, () => pending.promise);
  const ids = idsOf(80);
  const started = load(ids, left.signal);
  await turn();
  assert.equal(calls.length, 2);
  const shared = resources.primeResource(
    ...forecasts.winProbabilityResource(ids[0]),
  );
  left.abort();
  await turn();
  assert.deepEqual(
    calls.map((r) => r.signal.aborted),
    [false, true],
  );
  // A new visit owns a newer answer. The first group's late response cannot replace it.
  const newer = { ...curve(ids[1]), status: "in_play" };
  resources.updateResource(keyOf(ids[1]), newer);
  pending.resolve();
  await assert.rejects(started, { name: "AbortError" });
  assert.deepEqual(await shared, curve(ids[0]));
  assert.deepEqual(resources.cachedResource(keyOf(ids[1])), newer);
  assert.equal(resources.cachedResource(keyOf(ids[2])), undefined);
  assert.equal(calls.length, 2);
});

test("an invalid fixture id stays out of the comma-separated request", async (t) => {
  const { calls, load } = finishedDay(t, (ids) =>
    ids.length === 1 ? Response.json({}, { status: 400 }) : undefined,
  );
  const [a, b, c, d] = idsOf(4);
  const bad = a + "," + c;
  const day = await load([a, bad, b, c, d]);
  assert.deepEqual(
    day.map((m) => m.before),
    [a, null, b, c, d].map((id) => id && curve(id).points[0]),
  );
  assert.deepEqual(
    calls.map((r) => r.ids),
    [[a, b], [c, d], [bad]],
  );
});

test("one refusal cannot take every forecast from a small day", async (t) => {
  for (const n of [2, 8]) {
    const ids = idsOf(n);
    const { calls, load } = finishedDay(t, (asked) =>
      asked.includes(ids[0]) ? Response.json({}, { status: 500 }) : undefined,
    );
    const day = await load(ids);
    assert.deepEqual(
      day.filter((m) => m.before).map((m) => m.id),
      ids.slice(n / 2),
    );
    assert.equal(calls.length, n === 2 ? 2 : 3);
  }
});

test("one isolated failure takes no forecast from the day", async (t) => {
  // 503 without Retry-After is the read API's word for any failure of its base.
  for (const status of [500, 502, 503, 504]) {
    const ids = idsOf(40);
    let failed = false;
    const { calls, load } = finishedDay(t, (asked) => {
      if (failed || !asked.includes(ids[0])) return;
      failed = true;
      return Response.json({}, { status });
    });
    const day = await load(ids);
    assert.deepEqual(
      day.map((m) => m.before),
      ids.map((id) => curve(id).points[0]),
    );
    assert.equal(calls.length, 4);
  }
});

test("an outage is not asked twice for every group", async (t) => {
  const { calls, load } = finishedDay(t, () =>
    Response.json({}, { status: 503 }),
  );
  const day = await load(idsOf(80));
  assert.equal(day.filter((m) => m.before).length, 0);
  // Five groups, two at a time: the first two alone are asked again.
  assert.equal(calls.length, 7);
});

test("the next day read retries only the failed group", async (t) => {
  const ids = idsOf(40);
  let failed = 0;
  const { calls, load } = finishedDay(t, (asked) => {
    if (failed < 2 && asked.includes(ids[0])) {
      failed++;
      return Response.json({}, { status: 500 });
    }
  });
  const first = await load(ids);
  assert.deepEqual(
    first.filter((m) => !m.before).map((m) => m.id),
    ids.slice(0, 16),
  );
  const next = await load(ids);
  assert.deepEqual(
    next.map((m) => m.before),
    ids.map((id) => curve(id).points[0]),
  );
  assert.equal(calls.length, 5);
  assert.deepEqual(calls.at(-1).ids, ids.slice(0, 16));
});

test("abandoning an old API's fallback stops the queue of single reads", async (t) => {
  const left = new AbortController(),
    pending = Promise.withResolvers();
  const { calls, load } = finishedDay(t, (asked) =>
    asked.length > 1 ? Response.json({}, { status: 400 }) : pending.promise,
  );
  const started = load(idsOf(80), left.signal);
  await turn();
  const singles = calls.filter((r) => r.ids.length === 1);
  assert.equal(singles.length, 8);
  assert.equal(calls.length, 10);
  left.abort();
  await turn();
  pending.resolve();
  await assert.rejects(started, { name: "AbortError" });
  assert.ok(singles.every((r) => r.signal.aborted));
  assert.equal(calls.length, 10);
});
