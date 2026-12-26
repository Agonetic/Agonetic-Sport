import { afterEach, test } from "node:test";
import assert from "node:assert/strict";
import { getEventListeners } from "node:events";
import {
  clearFantasyCache,
  fetchFantasyLiveGameweek,
  fetchFantasyMarket,
} from "../dashboard/frontend/src/server/fantasy-sync.js";

afterEach(clearFantasyCache);
const market = (fetchImpl, timeoutMs) => fetchFantasyMarket({ providerId: "fpl" }, { fetchImpl, timeoutMs });
const live = (fetchImpl, teamId, gameweek = 6, providerId = "fpl") =>
  fetchFantasyLiveGameweek({ providerId, teamId, gameweek }, { fetchImpl });

function bootstrap(name = "Player") {
  return Response.json({
    elements: [1, 2].map((id) => ({
      id,
      team: id,
      web_name: name + id,
      minutes: 90,
    })),
  });
}

function provider() {
  const calls = { boot: 0, live: 0, fixtures: 0, picks: 0 };
  const fetchImpl = async (url) => {
    if (url.endsWith("/bootstrap-static/")) {
      calls.boot++;
      return bootstrap();
    }
    if (url.endsWith("/live/")) {
      calls.live++;
      const points = Number(url.match(/event\/(\d+)/)[1]);
      return Response.json({
        elements: [1, 2].map((id) => ({
          id,
          stats: { total_points: points + id },
        })),
      });
    }
    if (url.includes("/fixtures/")) {
      calls.fixtures++;
      return Response.json([{ team_h: 1, team_a: 2, started: true }]);
    }
    calls.picks++;
    const element = Number(url.match(/entry\/(\d+)/)[1]);
    return Response.json({
      picks: [{ element, position: 1, is_captain: true }],
    });
  };
  return { calls, fetchImpl };
}

test("only overlapping public reads for the same provider and gameweek are shared", async () => {
  const { calls, fetchImpl } = provider();
  const [prices, ...teams] = await Promise.all([
    market(fetchImpl),
    live(fetchImpl, 1),
    live(fetchImpl, 2),
    live(fetchImpl, 2),
    live(fetchImpl, 2, 7),
    live(fetchImpl, 1, 6, "liga_portugal_fantasy"),
  ]);
  assert.equal(prices.players.length, 2);
  assert.deepEqual(
    teams.map((t) => [t.players[0].externalId, t.liveTotal, t.isLive]),
    [
      ["1", 14, true],
      ["2", 16, true],
      ["2", 16, true],
      ["2", 18, true],
      ["1", 14, true],
    ],
  );
  assert.deepEqual(calls, { boot: 2, live: 3, fixtures: 3, picks: 5 });
});

test("after expiry, one fresh read replaces each expired public file", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: Date.now() });
  const { calls, fetchImpl } = provider();
  const both = () => Promise.all([live(fetchImpl, 1), live(fetchImpl, 2)]);
  await both();
  t.mock.timers.tick(44_999);
  await both();
  assert.deepEqual(calls, { boot: 1, live: 1, fixtures: 1, picks: 2 });
  t.mock.timers.tick(1);
  await both();
  assert.deepEqual(calls, { boot: 1, live: 2, fixtures: 2, picks: 2 });
  t.mock.timers.tick(15 * 60_000 - 45_000);
  await both();
  assert.deepEqual(calls, { boot: 2, live: 3, fixtures: 3, picks: 4 });
});

test("expired waiters, HTTP errors and invalid JSON cause no retry or cached failure", async (t) => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: 1_000 });
  for (const fail of [
    () => new Response("", { status: 503 }),
    () => new Response("{"),
    (signal) => new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason))),
  ]) {
    clearFantasyCache();
    let attempts = 0,
      broken = true;
    const fetchImpl = async (_url, { signal }) => {
      attempts++;
      return broken ? fail(signal) : bootstrap();
    };
    const results = Promise.all([market(fetchImpl, 20), market(fetchImpl, 20)]);
    await new Promise((resolve) => setImmediate(resolve));
    t.mock.timers.tick(20);
    assert.deepEqual(
      (await results).map((r) => r.status),
      [502, 502],
    );
    broken = false;
    assert.equal((await market(fetchImpl, 20)).ok, true);
    assert.equal(attempts, 2);
  }
});

test("malformed scores are not cached, and failed fixtures remain optional", async () => {
  const upstream = provider();
  let scores = 0,
    fixtures = 0;
  const fetchImpl = async (url) => {
    if (url.endsWith("/live/") && !scores++) return Response.json({});
    if (url.includes("/fixtures/") && fixtures++ < 2) throw Error("offline");
    return upstream.fetchImpl(url);
  };
  assert.equal((await live(fetchImpl, 1)).status, 404);
  assert.equal((await live(fetchImpl, 1)).isLive, false);
  assert.equal((await live(fetchImpl, 1)).isLive, true);
  assert.equal(scores, 2);
});

test("different upstream clients or timeouts are independent", async () => {
  let n = 0;
  const fetchImpl = async () => bootstrap("A" + ++n);
  const responses = await Promise.all([
    market(fetchImpl, 60),
    market(fetchImpl, 70),
    market(async () => bootstrap("B"), 60),
  ]);
  assert.deepEqual(
    responses.map((r) => r.players[0].name),
    ["A11", "A21", "B1"],
  );
});

test("a late result after clearing the cache cannot replace a newer read", async () => {
  const first = Promise.withResolvers();
  let calls = 0;
  const fetchImpl = async () => (++calls === 1 ? first.promise : bootstrap("new"));
  const old = market(fetchImpl);
  clearFantasyCache();
  const current = await market(fetchImpl);
  first.resolve(bootstrap("old"));
  assert.equal((await old).players[0].name, "old1");
  assert.equal(current.players[0].name, "new1");
  assert.deepEqual(await market(fetchImpl), current);
  assert.equal(calls, 2);
});

test("one shared retry recovers an interrupted public file, without retrying private picks", async () => {
  for (const suffix of ["/bootstrap-static/", "/live/", "/fixtures/?event=6", "/entry/1/event/6/picks/"]) {
    const upstream = provider();
    let attempts = 0;
    const fetchImpl = async (url) => {
      if (url.endsWith(suffix) && ++attempts === 1) {
        return {
          ok: true,
          text: async () => {
            throw Error("socket reset mid-body");
          },
        };
      }
      return upstream.fetchImpl(url);
    };
    clearFantasyCache();
    const [one, two] = await Promise.all([live(fetchImpl, 1), live(fetchImpl, 2)]);
    const privatePick = suffix.endsWith("/picks/");
    assert.equal(one.ok, !privatePick);
    if (!privatePick) assert.equal(one.isLive, true);
    assert.equal(two.isLive, true);
    assert.equal(attempts, privatePick ? 1 : 2);
    assert.equal((await live(fetchImpl, 1)).isLive, true);
    assert.equal(attempts, 2);
  }
});

test("persistent transport failure stops after one extra attempt, only for shared calls", async () => {
  let calls = 0,
    retry;
  const fail = async (_, { signal }) => {
    if (++calls === 2) retry = signal;
    throw Error("offline");
  };
  const results = await Promise.all(Array.from({ length: 20 }, () => market(fail)));
  assert.ok(results.every((r) => r.status === 502));
  assert.equal(calls, 2);
  assert.equal(getEventListeners(retry, "abort").length, 0);
  assert.equal((await market(fail)).status, 502);
  assert.equal(calls, 3);
  assert.equal((await market(async () => bootstrap())).ok, true);
});

test("a second attempt shares the first attempt's timeout budget", async (t) => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: 1_000 });
  const first = Promise.withResolvers(),
    second = Promise.withResolvers();
  let calls = 0;
  const fetchImpl = async (_url, { signal }) => {
    if (++calls === 1) return first.promise;
    second.resolve(signal);
    return new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
  };
  const joined = Promise.all([market(fetchImpl, 100), market(fetchImpl, 100)]);
  t.mock.timers.tick(80);
  first.reject(Error("reset"));
  const signal = await Promise.race([second.promise, joined.then(() => null)]);
  assert.ok(signal);
  t.mock.timers.tick(20);
  assert.equal(signal.aborted, true);
  assert.deepEqual(
    (await joined).map((r) => r.status),
    [502, 502],
  );
  assert.equal(calls, 2);
});

test("clearing a pending shared read prevents its retry", async () => {
  const first = Promise.withResolvers();
  let calls = 0;
  const fetchImpl = async () => (++calls === 1 ? first.promise : bootstrap("new"));
  const old = Promise.all([market(fetchImpl), market(fetchImpl)]);
  clearFantasyCache();
  const current = await market(fetchImpl);
  first.reject(Error("reset"));
  assert.deepEqual(
    (await old).map((r) => r.status),
    [502, 502],
  );
  assert.deepEqual(await market(fetchImpl), current);
  assert.equal(calls, 2);
});

test("malformed rows in a public file cannot poison later reads", async () => {
  for (const suffix of ["/bootstrap-static/", "/live/", "/fixtures/?event=6"]) {
    clearFantasyCache();
    const upstream = provider();
    let attempts = 0;
    const fetchImpl = async (url) => {
      if (url.endsWith(suffix) && ++attempts === 1)
        return Response.json(suffix.includes("fixtures") ? [null] : { elements: [null] });
      return upstream.fetchImpl(url);
    };
    const first = await live(fetchImpl, 1);
    assert.ok(!first.ok || !first.isLive);
    assert.equal((await live(fetchImpl, 1)).isLive, true);
    assert.equal(attempts, 2);
  }
});

test("late visitors can share one follow-up, each within their own remaining time", async (t) => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: 1_000 });
  const reply = Promise.withResolvers();
  let calls = 0;
  const fetchImpl = async (_url, { signal }) => {
    if (++calls === 1)
      return new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
    return reply.promise;
  };
  const leader = market(fetchImpl, 300);
  t.mock.timers.tick(60);
  const early = market(fetchImpl, 300);
  t.mock.timers.tick(180);
  const late = Array.from({ length: 19 }, () => market(fetchImpl, 300));
  t.mock.timers.tick(60);
  assert.equal((await leader).status, 502);
  assert.equal(calls, 2);
  t.mock.timers.tick(60);
  assert.equal((await early).status, 502);
  const last = market(fetchImpl, 300);
  reply.resolve(bootstrap());
  for (const r of await Promise.all([...late, last])) assert.equal(r.ok, true);
  assert.equal((await market(fetchImpl, 300)).ok, true);
  assert.equal(calls, 2);
});

test("an outage with late arrivals still uses at most two attempts", async (t) => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: 1_000 });
  for (const resetFirst of [true, false]) {
    clearFantasyCache();
    let calls = 0;
    const reset = Promise.withResolvers();
    const fetchImpl = async (_url, { signal }) => {
      if (++calls === 1 && resetFirst) return reset.promise;
      return new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
    };
    const leader = market(fetchImpl, 100);
    t.mock.timers.tick(60);
    const later = market(fetchImpl, 100);
    if (resetFirst) {
      reset.reject(Error("reset"));
      await new Promise((resolve) => setImmediate(resolve));
    }
    t.mock.timers.tick(40);
    assert.equal((await leader).status, 502);
    t.mock.timers.tick(60);
    assert.equal((await later).status, 502);
    assert.equal(calls, 2);
  }
});

test("arrivals during a replacement keep their own budgets after an earlier visitor leaves", async (t) => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: 1000 });
  for (const reset of [false, true]) {
    clearFantasyCache();
    let calls = 0;
    const broken = Promise.withResolvers();
    const recovered = Promise.withResolvers();
    const fetchImpl = async (_, { signal }) => {
      if (++calls === 1) {
        signal.addEventListener("abort", () => broken.reject(Error("timeout")));
        return broken.promise;
      }
      signal.addEventListener("abort", () => recovered.reject(Error("timeout")));
      return recovered.promise;
    };
    const first = market(fetchImpl, 300);
    t.mock.timers.tick(20);
    const early = market(fetchImpl, 300);
    if (reset) {
      t.mock.timers.tick(270);
      broken.reject(Error("reset"));
      await new Promise((resolve) => setImmediate(resolve));
      t.mock.timers.tick(10);
    } else {
      t.mock.timers.tick(280);
    }
    assert.equal((await first).status, 502);
    assert.equal(calls, 2);
    t.mock.timers.tick(5);
    const later = Array.from({ length: 19 }, () => market(fetchImpl, 300));
    t.mock.timers.tick(15);
    assert.equal((await early).status, 502);
    t.mock.timers.tick(260);
    recovered.resolve(bootstrap());
    assert.ok((await Promise.all(later)).every((r) => r.ok));
    assert.equal((await market(fetchImpl, 300)).ok, true);
    assert.equal(calls, 2);
  }
});

test("an abandoned replacement cannot take a new visitor or release their request", async (t) => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: 1000 });
  const old = Promise.withResolvers(),
    fresh = Promise.withResolvers();
  let calls = 0,
    controller;
  const fetchImpl = async (_, { signal }) => {
    if (++calls === 1)
      return new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
    if (calls === 2) {
      controller = signal;
      return old.promise;
    }
    return fresh.promise;
  };
  const leader = market(fetchImpl, 100);
  t.mock.timers.tick(20);
  const second = market(fetchImpl, 100);
  t.mock.timers.tick(80);
  assert.equal((await leader).status, 502);
  t.mock.timers.tick(20);
  assert.equal((await second).status, 502);
  assert.equal(controller.aborted, true);
  const one = market(fetchImpl, 100);
  assert.equal(calls, 3);
  old.resolve(bootstrap("stale"));
  await new Promise((resolve) => setImmediate(resolve));
  const two = market(fetchImpl, 100);
  fresh.resolve(bootstrap("new"));
  assert.deepEqual(
    (await Promise.all([one, two])).map((r) => r.players[0].name),
    ["new1", "new1"],
  );
  assert.equal(calls, 3);
});

test("a Retry-After response with a dropped body does not trigger a shared retry", async () => {
  let calls = 0;
  const provider = async () => {
    calls++;
    return {
      ok: true,
      status: 200,
      headers: new Headers({ "retry-after": "3" }),
      async text() {
        throw Error("reset");
      },
    };
  };
  const reads = await Promise.all([market(provider), market(provider)]);
  assert.ok(reads.every((r) => !r.ok));
  assert.equal(calls, 1);
});
