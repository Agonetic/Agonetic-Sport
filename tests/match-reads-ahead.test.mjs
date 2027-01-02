// The reads « Avant-match » waits for, asked by the page's HTML (server/match-reads-ahead.js, services/reads-ahead.js).
//
// Failure modes and expected outcomes:
//  U1 The addresses are those the page's code writes, to the byte: one that differs would be asked twice.
//  U2 Nothing is prepared for a match started, over, without an hour or a club, for a player or a club, nor for an API
//     that pages a club's season otherwise.
//  S1 The script asks each address once, and nothing when the HTML, kept since before the match, is opened after the
//     kick-off.
//  S4 On « back », the script asks nothing: while the page loads, the browser would answer with the last visit's copy,
//     however old, and the page's code would take it for a new answer.
//  S5 On a phone, the script asks nothing: on a slow line the five answers would delay the page's code.
//  S2 Nothing the page puts in the script can close it.
//  S3 An answer that is in outlives the script's time limit: a slow phone reads it later.
//  T1 An answer is taken once, without a second request; the next read of the same address is sent.
//  T2 A read that failed early, or that is a minute old, is sent again as if nothing had been asked.
//  T3 A reader that leaves leaves the answer for the next one.
//  T4 A HEAD, or an address nobody asked, goes as before.
import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";
import { compile, React } from "./support/render-component.mjs";
import { matchReadsAhead, readsAheadScript } from "../dashboard/frontend/src/server/match-reads-ahead.js";
import { headToHeadFixtures, loadClubSeasonDetail } from "../dashboard/frontend/src/services/scouting-history.js";
import { matchResourceKey } from "../dashboard/frontend/src/services/match-resources.js";
import { publicApiFetch } from "../dashboard/frontend/src/services/public-api-fetch.js";

const NOW = Date.parse("2026-12-27T12:00:00Z"), MIN = 60_000;
const manifest = {
  publicationVersion: "p1",
  capabilities: { actorSummary: true, clubPreview: true, playedClub: true, versionedReads: { club: true, player: true } },
};
const MATCH = {
  id: "m_up0001", status: "not_started", timeUtc: "2026-12-27T20:00:00Z", leagueId: "l_000001", season: "2026/2027",
  home: { id: "t_zzzzzz" }, away: { id: "t_aaaaaa" },
};
const boot = (match = {}, { kind = "match", capabilities } = {}) => {
  const held = capabilities ? { ...manifest, capabilities: { ...manifest.capabilities, ...capabilities } } : manifest;
  return {
    entityReady: { kind, id: MATCH.id },
    resources: { manifest: held, [matchResourceKey(held, "summary", MATCH.id)]: { ...MATCH, ...match } },
  };
};

test("U1 the addresses are those of the page's own reads", async () => {
  const asked = [], real = globalThis.fetch;
  globalThis.fetch = async (url) => {
    asked.push(url);
    return new Response("{}", { status: 404 });
  };
  try {
    const json = (url) => (asked.push(url), Promise.resolve({}));
    const useResource = (key, loader, enabled = true) => (enabled && loader({}), { loading: enabled });
    // The two hooks, their shared cache replaced by one that reads at once.
    const hooks = async (file, ...others) => {
      const stubs = { react: { ...React, useMemo: (make) => make() }, "./resources.js": { json, useResource } };
      stubs["../hooks/useHalves.js"] = await compile("hooks/useHalves.js", { react: stubs.react, "../services/resources.js": stubs["./resources.js"] });
      for (const name of ["./resource-cache.js", ...others])
        stubs[name] = await import(new URL(name, new URL("../dashboard/frontend/src/services/", import.meta.url)));
      return compile(`services/${file}`, stubs);
    };
    const forecasts = await hooks(
      "forecasts.js",
      "./public-half.js", "./fixtures.js", "../model.js", "../../../shared/inplay.js", "./cup-matches.js", "./match-clock.js", "./match-page-reads.js", "./match-live.js",
    );
    forecasts.useMatchForecast(MATCH.id);
    const insights = await hooks(
      "match-preview-insights.js", "./public-half.js", "./club-analysis.js", "./match-preview.js", "./format.js", "./grades.js",
    );
    insights.useMatchPreviewInsights(MATCH.id);
    await headToHeadFixtures(MATCH.home.id, MATCH.away.id).catch(() => {});
    for (const { id } of [MATCH.home, MATCH.away])
      await loadClubSeasonDetail(manifest, id, MATCH.season, { preview: true }).catch(() => {});
  } finally {
    globalThis.fetch = real;
  }
  const ahead = matchReadsAhead(boot(), NOW);
  assert.equal(ahead.kickoff, Date.parse(MATCH.timeUtc));
  assert.equal(ahead.reads.length, 5);
  assert.deepEqual(ahead.reads, asked);
});

test("U2 nothing is prepared for a page without « Avant-match »", () => {
  for (const [why, bootstrap] of Object.entries({
    "no data": null,
    "a club": boot({}, { kind: "club" }),
    over: boot({ status: "finished" }),
    postponed: boot({ status: "postponed" }),
    started: boot({ timeUtc: "2026-12-27T11:59:00Z" }),
    "no hour": boot({ timeUtc: null }),
    "no club": boot({ away: {} }),
    "no season": boot({ season: null }),
    "another API": boot({}, { capabilities: { clubPreview: false } }),
    "reads pinned to a publication": boot({}, { capabilities: { versionedReads: {} } }),
  }))
    assert.equal(matchReadsAhead(bootstrap, NOW), null, why);
});

/** Runs the inline script in a page of its own. */
function page({ now = NOW, kickoff = NOW + 60 * MIN, reads = ["/api/a", "/api/b"], fetcher, type = "navigate", width = 1280 } = {}) {
  const asked = [], window = {}, timers = [];
  vm.runInNewContext(readsAheadScript({ kickoff, reads }), {
    window, AbortController, Promise, Response, performance: { getEntriesByType: () => (type ? [{ type }] : []) },
    matchMedia: (query) => ({ matches: width <= Number(/^\(max-width: (\d+)px\)$/.exec(query)[1]) }),
    Date: { now: () => now }, setTimeout: (fn, ms) => timers.push([fn, ms]),
    fetch: (url, options) => (asked.push(url), fetcher ? fetcher(url, options) : Promise.resolve(new Response("early"))),
  });
  return { asked, window, timers };
}

test("S1 each address once, before the kick-off", () => {
  assert.deepEqual(page().asked, ["/api/a", "/api/b"]);
  assert.deepEqual(page({ now: NOW + 60 * MIN }).asked, [], "the HTML was kept");
});

test("S4 nothing on « back », where the browser answers from its copies", () => {
  assert.deepEqual(page({ type: "back_forward" }).asked, []);
  for (const type of ["navigate", "reload", null]) assert.equal(page({ type }).asked.length, 2, `${type}`);
});

test("S5 nothing on a phone, whose line the page's code needs", () => {
  assert.deepEqual(page({ width: 390 }).asked, []);
  assert.equal(page({ width: 768 }).asked.length, 2);
});

test("S2 an address cannot close the script", () => {
  assert.ok(!readsAheadScript({ kickoff: 1, reads: ["</script><b>"] }).includes("</script"));
});

test("S3 the time limit cuts the reads under way, not the answers that are in", async () => {
  const body = (signal, end) =>
    new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode("early"));
        if (end) controller.close();
        signal.addEventListener("abort", () => {
          try { controller.error(signal.reason); } catch {}
        });
      },
    });
  const { window, timers } = page({ fetcher: async (url, { signal }) => new Response(body(signal, url === "/api/a")) });
  const { reads } = window.__vegaReadsAhead;
  await reads["/api/a"];
  for (const [stop] of timers) stop();
  assert.equal(await (await reads["/api/a"]).text(), "early");
  assert.equal(await reads["/api/b"], null);
});

/** The page's own read, with what the script asked and the requests really sent. */
async function reading(held, run) {
  const sent = [], real = globalThis.fetch;
  globalThis.window = { __vegaReadsAhead: held };
  globalThis.fetch = async (url, options) => (sent.push([options?.method || "GET", url]), new Response("sent"));
  try {
    await run(async (url, options) => (await publicApiFetch(url, options)).text(), sent);
  } finally {
    globalThis.fetch = real;
    delete globalThis.window;
  }
}

test("T1 T4 an answer is taken once; what nobody asked, and a HEAD, are sent", async () => {
  await reading({ at: Date.now(), reads: { "/api/a": Promise.resolve(new Response("early")) } }, async (read, sent) => {
    assert.equal(await read("/api/b"), "sent");
    await publicApiFetch("/api/a", { method: "HEAD" });
    assert.equal(await read("/api/a"), "early");
    assert.equal(await read("/api/a"), "sent");
    assert.deepEqual(sent, [["GET", "/api/b"], ["HEAD", "/api/a"], ["GET", "/api/a"]]);
  });
});

test("T2 a failed or an old answer is asked again", async () => {
  await reading({ at: Date.now(), reads: { "/api/a": Promise.resolve(null) } }, async (read) => {
    assert.equal(await read("/api/a"), "sent");
  });
  await reading({ at: Date.now() - 61_000, reads: { "/api/a": Promise.resolve(new Response("early")) } }, async (read) => {
    assert.equal(await read("/api/a"), "sent");
  });
  const down = page({ fetcher: () => Promise.reject(new TypeError("Failed to fetch")) });
  assert.equal(await down.window.__vegaReadsAhead.reads["/api/a"], null);
});

test("T3 a reader that leaves leaves the answer for the next", async () => {
  let answer;
  await reading({ at: Date.now(), reads: { "/api/a": new Promise((resolve) => (answer = resolve)) } }, async (read, sent) => {
    const leaving = new AbortController();
    const first = read("/api/a", { signal: leaving.signal });
    await new Promise((resolve) => setImmediate(resolve));
    leaving.abort(new Error("left"));
    await assert.rejects(first);
    const second = read("/api/a");
    answer(new Response("early"));
    assert.equal(await second, "early");
    assert.deepEqual(sent, []);
  });
});

// Feed the actual inline script to the mounted hook. Only the HTTP service is replaced.
test("T5 a recovered preview is shown after a failed early GET, with no duplicate or throttle bypass", async (t) => {
  const { React } = await import("./support/render-component.mjs");
  const { mount, tree } = await import("./support/render-tree.mjs");
  const { apiUrl } = await import("../dashboard/frontend/src/data-url.js");
  const screen = await mount(t);
  const { useMatchPreviewInsights } = tree()("services/match-preview-insights.js");
  const healthy = () => Response.json({ data: { matchup: "ready" } });
  let calls = [], view;
  t.mock.method(globalThis, "fetch", async (url) => {
    calls.push(url);
    return healthy();
  });
  const cases = [
    ["none", {}, 1], ["offline", {}, 1], [200, {}, 0],
    [408, {}, 1], [500, {}, 1], [502, {}, 1], [503, {}, 1], [504, {}, 1],
    [404, {}, 0, null], [429, {"Retry-After": "120"}, 0, null],
    [503, {"Retry-After": "120"}, 0, null], [502, {"Retry-After": "120"}, 0, null],
  ];
  const actual = [];
  for (const [index, [status, headers]] of cases.entries()) {
    const id = "m_" + String(index).padStart(6, "0");
    const path = apiUrl("/api/matches/" + id + "/preview");
    if (status !== "none") {
      vm.runInNewContext(readsAheadScript({ kickoff: Date.now() + MIN, reads: [path] }), {
        window, AbortController, Response, matchMedia: () => ({ matches: false }),
        performance: { getEntriesByType: () => [] }, setTimeout() {},
        fetch: async () => {
          if (status === "offline") throw new TypeError("disconnected");
          return status === 200 ? healthy() : new Response("{}", { status, headers });
        },
      });
      await window.__vegaReadsAhead.reads[path];
    }
    function Panel() { view = useMatchPreviewInsights(id); return null; }
    await screen.render(React.createElement(Panel));
    for (let i = 0; i < 10 && view.loading; i++) await screen.act(() => new Promise(setImmediate));
    actual.push([status, calls.splice(0), view.loading, view.value?.matchup ?? null]);
  }
  assert.deepEqual(actual, cases.map(([status, , reads, matchup = "ready"], index) => [
    status, reads ? [apiUrl("/api/matches/m_" + String(index).padStart(6, "0") + "/preview")] : [], false, matchup,
  ]));
});

test("T6 only the speculative GET can be replaced, and rate limits keep the transport's delay", async (t) => {
  const { createPublicApiTransport } = await import("../dashboard/frontend/src/services/public-api-fetch.js");
  const { fetchAhead } = await import("../dashboard/frontend/src/services/reads-ahead.js");
  const waits = [], sent = [];
  const transport = createPublicApiTransport({ random: () => 0, sleep: async (ms) => waits.push(ms) });
  t.mock.method(globalThis, "fetch", async (path) => {
    sent.push(path);
    return new Response("still down", {status: 503});
  });
  const early = (status, headers) => Promise.resolve(new Response("early", {status, headers}));
  globalThis.window = { __vegaReadsAhead: { at: Date.now(), reads: {
    "/failed": early(502), "/throttle": early(429), "/delay": early(503, {"Retry-After": "1"}),
    "/aws": early(503, {"x-amzn-errortype": "ThrottlingException"}),
  } } };
  t.after(() => { delete globalThis.window; });
  for (const path of ["/failed", "/throttle", "/delay", "/aws"]) {
    assert.equal(await (await transport.read(path, {}, fetchAhead)).text(), "still down");
  }
  assert.deepEqual(sent, ["/failed", "/throttle", "/delay", "/aws"]);
  assert.deepEqual(waits, [400, 1000, 400]);
});
