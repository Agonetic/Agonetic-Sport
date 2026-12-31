// The one answer of a finished match's page (services/match-page-reads.js, services/reads-ahead.js, server/match-reads-ahead.js;
// the API's side: backend/api/test/match-page.test.mjs).
//
// Failure modes and expected outcomes (docs/audits/2026-12-29/FAILURE_MODES_MATCH_PAGE.md, section B):
//  PR-1 The site and the API name the same parts; no part is one that a plan reserves.
//  PR-2 Nothing is asked for a match that is not over, whose details are pending, nor of an API without this answer.
//  PR-3 The HTML's script asks once; the page's reads take their parts without another request, each once.
//  PR-4 A match opened from another page: the first read asks for the one answer, the others share it.
//  PR-5 The answer refused, cut, or without a part: that read is sent to its own address.
//  PR-6 A part older than what a browser would keep is not used.
//  PR-7 A reader that leaves leaves its part for the next one.
//  PR-9 The HTML of a finished match is drawn with the parts, under the keys and in the shape the page's hooks keep them; a
//     part that is missing or a 404 is left to the hook.
//  PR-10 The HTML waits a second at most for the one answer, and is made without it when it is late, refused or cut.
//  PR-8 Nothing the page puts in the script can close it; on « back » the browser's copy is checked first.
import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";
import { matchPageParts as apiParts } from "../backend/api/src/routes/match-page.mjs";
import { levelOfRead } from "../dashboard/shared/plan-access.js";
import { matchPageAhead, matchPageScript } from "../dashboard/frontend/src/server/match-reads-ahead.js";
import { compile } from "./support/render-component.mjs";
import { prepareEntityBootstrap } from "../dashboard/frontend/src/server/entity-bootstrap.js";
import { askMatchPage, expectMatchPage, matchPageParts, matchPageUrl } from "../dashboard/frontend/src/services/match-page-reads.js";
import { matchResourceKey } from "../dashboard/frontend/src/services/match-resources.js";
import { fetchAhead } from "../dashboard/frontend/src/services/reads-ahead.js";

const manifest = { publicationVersion: "p1", capabilities: { matchPage: true } };
const MATCH = { id: "m_up0001", status: "finished" },
  PAGE = `/api/matches/${MATCH.id}/page`,
  parts = matchPageParts(MATCH.id);
const whole = (left = []) => ({
  data: { parts: Object.fromEntries(parts.filter((p) => !left.includes(p)).map((p) => [p, p.endsWith("/absences") ? { status: 404, body: { error: { code: "NOT_COLLECTED" } } } : { status: 200, body: { data: p } }])) },
});

/** The browser's fetch and clock replaced while `run` lasts; `asked` holds the addresses sent. */
async function browser(run, { page = () => Response.json(whole(), { headers: { "cache-control": "public, max-age=300" } }), type = "navigate" } = {}) {
  const real = { fetch: globalThis.fetch, now: Date.now, entries: performance.getEntriesByType };
  const asked = [], options = [], clock = { ms: 0 };
  globalThis.window = {};
  globalThis.fetch = async (url, how) => (asked.push(url), options.push(how), url.endsWith("/page") ? page(how) : Response.json({ data: "own" }));
  Date.now = () => real.now() + clock.ms;
  performance.getEntriesByType = () => [{ type }];
  try {
    await run({ asked, options, clock });
  } finally {
    Object.assign(globalThis, { fetch: real.fetch });
    Date.now = real.now;
    performance.getEntriesByType = real.entries;
    delete globalThis.window;
  }
}
const read = async (path, options) => {
  const response = await fetchAhead(path, options);
  return { status: response.status, body: await response.json() };
};

test("PR-1 the site and the API name the same parts, all public", () => {
  assert.deepEqual(parts, apiParts(MATCH.id));
  for (const part of parts) assert.equal(levelOfRead(part), 0, part);
});

test("PR-2 a page without the one answer", () => {
  assert.equal(matchPageUrl(manifest, MATCH), PAGE);
  for (const [why, held, match] of [
    ["not over", manifest, { ...MATCH, status: "in_play" }],
    ["to come", manifest, { ...MATCH, status: "not_started" }],
    ["details pending", manifest, { ...MATCH, summaryState: "pending" }],
    ["no match", manifest, null],
    ["another API", { capabilities: {} }, MATCH],
    ["no manifest", null, MATCH],
  ])
    assert.equal(matchPageUrl(held, match), null, why);
  const boot = (kind, match = MATCH) => ({ entityReady: { kind, id: MATCH.id }, resources: { manifest, [matchResourceKey(manifest, "summary", MATCH.id)]: match } });
  assert.equal(matchPageAhead(boot("match")), PAGE);
  assert.equal(matchPageAhead(boot("club")), null);
  assert.equal(matchPageAhead(boot("match", undefined)), PAGE);
  assert.equal(matchPageAhead({ entityReady: { kind: "match", id: "m_other1" }, resources: { manifest } }), null);
  assert.equal(matchPageAhead(null), null);
});

test("PR-3 the script asks once, and each read takes its part once", () =>
  browser(async ({ asked }) => {
    vm.runInNewContext(matchPageScript(PAGE), { window: globalThis.window, fetch: globalThis.fetch, performance, AbortController, Date, Math, setTimeout: () => 0, clearTimeout: () => {} });
    assert.deepEqual(asked, [PAGE]);
    expectMatchPage(manifest, MATCH);
    expectMatchPage(manifest, MATCH);
    const answers = await Promise.all(parts.map((part) => read(part)));
    assert.deepEqual(asked, [PAGE]);
    answers.forEach((answer, i) => assert.equal(answer.status, parts[i].endsWith("/absences") ? 404 : 200, parts[i]));
    assert.deepEqual(answers[0].body, { data: parts[0] });
    // Asked again (a correction, a try after an error): its own address, for the answer of now.
    assert.deepEqual((await read(parts[0])).body, { data: "own" });
    assert.deepEqual(asked, [PAGE, parts[0]]);
  }));

test("PR-4 opened from another page, the first read asks", () =>
  browser(async ({ asked }) => {
    expectMatchPage(manifest, MATCH);
    assert.deepEqual(asked, []);
    await read("/api/matches/m_up0001/h2h");
    assert.deepEqual(asked, ["/api/matches/m_up0001/h2h"], "an address that is no part goes as before");
    await Promise.all(parts.map((part) => read(part)));
    assert.deepEqual(asked.slice(1), [PAGE]);
    // Another match: its own answer.
    const other = matchPageParts("m_up0002")[3];
    expectMatchPage(manifest, { ...MATCH, id: "m_up0002" });
    assert.deepEqual((await read(other)).body, { data: "own" }, "never a part of the match before");
    assert.deepEqual(asked.slice(2), ["/api/matches/m_up0002/page", other]);
    // On the server, nothing.
    const { window } = globalThis;
    delete globalThis.window;
    expectMatchPage(manifest, MATCH);
    globalThis.window = window;
  }));

test("PR-5 without the answer or a part, the read goes to its own address", async () => {
  for (const page of [() => new Response("{}", { status: 429 }), () => new Response("{}", { status: 404 }), () => Promise.reject(new TypeError("cut")), () => new Response("<html>"), () => Response.json({ data: {} })])
    await browser(async ({ asked }) => {
      expectMatchPage(manifest, MATCH);
      assert.deepEqual((await read(parts[2])).body, { data: "own" });
      assert.deepEqual((await read(parts[3])).body, { data: "own" });
      assert.deepEqual(asked, [PAGE, parts[2], parts[3]]);
    }, { page });
  await browser(async ({ asked }) => {
    expectMatchPage(manifest, MATCH);
    assert.deepEqual((await read(parts[4])).body, { data: "own" });
    assert.deepEqual((await read(parts[5])).body, { data: parts[5] });
    assert.deepEqual(asked, [PAGE, parts[4]]);
    assert.equal((await fetchAhead(parts[6], { method: "HEAD" })).status, 200);
    assert.deepEqual(asked.slice(2), [parts[6]]);
  }, { page: () => Response.json(whole([parts[4]]), { headers: { "cache-control": "max-age=300" } }) });
});

test("PR-6 a part is used as long as a browser would keep it", () =>
  browser(async ({ asked, clock }) => {
    expectMatchPage(manifest, MATCH);
    await read(parts[1]);
    clock.ms = 299_000;
    assert.deepEqual((await read(parts[2])).body, { data: parts[2] });
    clock.ms = 301_000;
    assert.deepEqual((await read(parts[3])).body, { data: "own" });
    assert.deepEqual(asked, [PAGE, parts[3]]);
  }));

test("PR-7 a reader that leaves leaves its part", () => {
  const started = Promise.withResolvers(), answer = Promise.withResolvers();
  return browser(async ({ asked }) => {
    expectMatchPage(manifest, MATCH);
    const stop = new AbortController();
    const first = read(parts[1], { signal: stop.signal });
    stop.abort();
    await assert.rejects(first, { name: "AbortError" });
    assert.deepEqual(asked, [], "the reader left before the page request began");
    const second = read(parts[1]);
    await started.promise;
    answer.resolve(Response.json(whole()));
    assert.deepEqual((await second).body, { data: parts[1] });
    assert.deepEqual(asked, [PAGE]);
  }, { page: () => { started.resolve(); return answer.promise; } });
});

test("PR-6 settled parts respect max-age zero, Age and the shared-cache distinction", async () => {
  for (const [control, age, elapsed] of [["public, max-age=0, s-maxage=15", 0, 1], ["max-age=300", 289, 12_000], ["private, no-store", 0, 1], ["private, no-store", -30, 1]]) {
    await browser(async ({ asked, clock }) => {
      expectMatchPage(manifest, MATCH);
      const both = await Promise.all([read(parts[1]), read(parts[2])]);
      assert.deepEqual(both.map((answer) => answer.body.data), [parts[1], parts[2]]);
      clock.ms += elapsed;
      assert.deepEqual((await read(parts[3])).body, { data: "own" });
      assert.deepEqual(asked, [PAGE, parts[3]]);
    }, { page: () => Response.json(whole(), { headers: { "cache-control": control, age: String(age) } }) });
  }
});

for (const from of ["page", "early GET"])
  test("PR-7 leaving as the " + from + " resolves keeps the prepared answer", () =>
    browser(async ({ asked }) => {
      const stop = new AbortController();
      const part = parts[0];
      if (from === "page") {
        expectMatchPage(manifest, MATCH);
        window.__vegaMatchPage.answer = Promise.resolve({ parts: whole().data.parts, until: Infinity });
      } else {
        window.__vegaReadsAhead = { at: Date.now(), reads: { [part]: Promise.resolve(Response.json({ data: part })) } };
      }
      const leaving = read(part, { signal: stop.signal });
      // The response wins the race just before the cancelled reader would take its part.
      if (from === "page") await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      stop.abort();
      await assert.rejects(leaving, { name: "AbortError" });
      assert.deepEqual((await read(part)).body, { data: part });
      assert.deepEqual(asked, []);
    }));

test("PR-8 the script's own text", async () => {
  assert.ok(!matchPageScript("</script><b>").includes("</script"));
  for (const [type, cache] of [["back_forward", "no-cache"], ["navigate", "default"]])
    await browser(async ({ options }) => {
      await askMatchPage(PAGE, 1);
      assert.equal(options[0].cache, cache);
    }, { type });
});

const HELD = { ...manifest, storage: "aws-relational", defaultSeason: "2026/2027", seasons: [{ id: "2026/2027" }] };
const SUMMARY = { ...MATCH, season: "2026/2027", home: { id: "t_aaaaaa", name: "A", score: 1 }, away: { id: "t_bbbbbb", name: "B", score: 0 } };
const full = () => {
  const { data } = whole();
  data.parts[`/api/rankings/match?match=${MATCH.id}`] = { status: 200, body: { grades: [{ playerId: "p_1", grade: 71, rank: 1, minutes: 90 }, { playerId: "p_2", grade: null }] } };
  return { data };
};
const html = (page, match = SUMMARY, held = HELD) => {
  const asked = [];
  const made = prepareEntityBootstrap("match", new URLSearchParams({ id: MATCH.id }), async (path) => {
    asked.push(path);
    if (path === "/api/dashboard/manifest") return held;
    return path === PAGE ? page() : { data: { match } };
  });
  return made.then((bootstrap) => ({ asked, bootstrap }));
};

test("PR-9 the page's HTML is drawn with what its hooks would keep", async () => {
  const { bootstrap, asked } = await html(full);
  assert.equal(asked.at(-1), PAGE);
  // Each hook's own key, and its value where it is not the answer itself.
  const keys = {}, useResource = (key, loader) => ((keys[key] = loader), { loading: true });
  const football = { manifest: HELD, configured: false, statusKnown: true, client: { payloads: new Map(), ensureEndpoint: async (_match, section) => ({ data: `/api/matches/${MATCH.id}/${section}`, source: "api" }) } };
  const section = (await compile("hooks/useMatchSection.js", {
    "./FootballContext.jsx": { useFootball: () => football },
    "../services/resources.js": { useResource },
    "../services/match-resources.js": await import("../dashboard/frontend/src/services/match-resources.js"),
    react: { useEffect() {}, useRef: (current) => ({ current }) },
  })).default;
  const drawn = ["shots", "momentum", "events", "stats", "highlights", "heatmaps", "territory"];
  for (const name of drawn) section(SUMMARY, name);
  const { matchGradesKey, gradesOf } = await import("../dashboard/frontend/src/services/match-grades-of.js");
  const { winProbabilityResource } = await import("../dashboard/frontend/src/services/forecasts.js");
  const { resources } = bootstrap;
  assert.equal(Object.keys(keys).length, drawn.length);
  for (const [key, loader] of Object.entries(keys)) assert.deepEqual(resources[key], await loader({}), key);
  assert.deepEqual(resources[matchGradesKey(MATCH.id)], gradesOf({ grades: [{ playerId: "p_1", grade: 71, rank: 1, minutes: 90 }] }));
  assert.deepEqual(resources[winProbabilityResource(MATCH.id)[0]], { data: `/api/forecasts/live?match=${MATCH.id}` });
  assert.equal(Object.keys(resources).length, 2 + drawn.length + 2, "nothing else, not the parts too long for the HTML");
  // A part missing or that the match does not have.
  const some = await html(() => ({ data: { parts: { [parts[1]]: { status: 404, body: {} }, [parts[2]]: { status: 200, body: { data: 1 } } } } }));
  assert.equal(Object.keys(some.bootstrap.resources).length, 3);
});

test("PR-10 the HTML goes without a late or failed answer, and a match not over asks for none", async () => {
  for (const page of [() => null, () => Promise.reject(new Error("503")), () => ({}), () => new Promise(() => {})]) {
    const started = Date.now(), { bootstrap } = await html(page);
    assert.deepEqual(Object.keys(bootstrap.resources), ["manifest", matchResourceKey(HELD, "summary", MATCH.id)]);
    assert.ok(Date.now() - started < 1400);
  }
  for (const [match, held] of [[{ ...SUMMARY, status: "in_play" }], [SUMMARY, { ...HELD, capabilities: {} }]])
    assert.ok(!(await html(full, match, held)).asked.includes(PAGE));
});
