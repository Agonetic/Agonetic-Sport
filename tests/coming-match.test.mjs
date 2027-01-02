// What « Avant-match » shows first, in the HTML of a match to come (server/coming-match.js).
//
// Failure modes and expected outcomes (docs/audits/2026-12-29/FAILURE_MODES_COMING_MATCH.md):
//  CM-1 Each value is under its hook's key and is what the hook's own read would keep, a 404 included.
//  CM-2 Nothing is read for a match started, over, postponed, without an hour, a club or a season, nor for an API that
//     pages a club's season otherwise.
//  CM-3 A read refused, cut or late is left out, and its hook asks it; the others stay.
//  CM-4 The page is made within its time, its own reads slow or not.
//  CM-5 From the kick-off, the HTML no longer stands for the answers.
//  CM-6 The browser's script asks only for what the HTML does not hold.
import test from "node:test";
import assert from "node:assert/strict";
import { compile, React } from "./support/render-component.mjs";
import { prepareEntityBootstrap } from "../dashboard/frontend/src/server/entity-bootstrap.js";
import { matchReadsAhead } from "../dashboard/frontend/src/server/match-reads-ahead.js";
import { matchResourceKey } from "../dashboard/frontend/src/services/match-resources.js";
import { winProbabilityResource } from "../dashboard/frontend/src/services/forecasts.js";

const NOW = Date.parse("2026-12-27T12:00:00Z"), KICKOFF = NOW + 8 * 3600_000;
const MANIFEST = {
  storage: "aws-relational", publicationVersion: "p1", defaultSeason: "2026/2027", seasons: [{ id: "2026/2027" }],
  capabilities: { actorSummary: true, clubPreview: true, playedClub: true, versionedReads: { club: true, player: true } },
};
const MATCH = {
  id: "m_up0001", status: "not_started", timeUtc: new Date(KICKOFF).toISOString(), date: "2026-12-27", leagueId: "l_000001", season: "2026/2027",
  home: { id: "t_zzzzzz", name: "Z" }, away: { id: "t_aaaaaa", name: "A" },
};
const MEETING = { ...MATCH, id: "m_past01", status: "finished", timeUtc: "2026-08-20T19:00:00Z", date: "2026-08-20" };
const HEAD = ["/api/dashboard/manifest", `/api/matches/${MATCH.id}/summary`];
const club = (id) => ({ data: { teams: [{ id }], matches: [], fixtures: [], appearances: [], players: [], competitions: [] }, meta: { version: "p1" }, pagination: { page: 1, pages: 1, total: 0, limit: 100 } });
/** The API's answers; `other(path)` replaces one: undefined leaves it. */
const api = (match, manifest, other = () => undefined) => {
  const asked = [];
  const read = async (path) => {
    asked.push(path);
    const own = await other(path);
    if (own !== undefined) return own;
    const { pathname, searchParams } = new URL(path, "http://api");
    if (pathname === HEAD[0]) return manifest;
    if (pathname === HEAD[1]) return { data: { match } };
    if (pathname === "/api/read/club") return club(searchParams.get("team"));
    if (pathname === "/api/fixtures") return { data: { matches: [MEETING] }, pagination: { generation: "p1", nextCursor: null } };
    return { data: path };
  };
  return { asked, read };
};
const html = async ({ match = {}, manifest = MANIFEST, other, options } = {}) => {
  const { asked, read } = api({ ...MATCH, ...match }, manifest, other);
  const bootstrap = await prepareEntityBootstrap("match", new URLSearchParams({ id: MATCH.id }), read, NOW, options);
  return { asked, bootstrap };
};
const CONTEXT = matchResourceKey(MANIFEST, "context", MATCH, MATCH.leagueId, MATCH.season);
const KEYS = [
  CONTEXT, `match-forecast:${MATCH.id}`, `preview-insights:${MATCH.id}`, winProbabilityResource(MATCH.id)[0],
  `preview-table:${MATCH.leagueId}`, `team-absences:${MATCH.home.id}`, `team-absences:${MATCH.away.id}`,
];
const coming = ({ resources }) => Object.keys(resources).filter((key) => KEYS.includes(key)).sort();
const refused = () => Promise.reject(new Error("Données indisponibles (HTTP 503)"));

/** What the page's own hooks ask, and the loader of each key. */
async function hooks(answer, responses) {
  const loaders = {};
  const stubs = {
    react: { ...React, useMemo: (make) => make() },
    "./resources.js": {
      json: answer,
      useResource(key, loader, enabled = true) {
        if (enabled) loaders[key] = loader;
        return responses?.[key.endsWith(":full") ? "full" : "plain"] ?? { loading: enabled };
      },
    },
  };
  stubs["../hooks/useHalves.js"] = await compile("hooks/useHalves.js", {
    react: stubs.react,
    "../services/resources.js": stubs["./resources.js"],
    "./useAccess.js": { useDepth: () => ({ open: true, depth: responses ? "full" : "" }) },
  });
  const from = async (file, ...others) => {
    const own = { ...stubs };
    for (const name of ["./resource-cache.js", ...others]) own[name] = await import(new URL(name, new URL("../dashboard/frontend/src/services/", import.meta.url)));
    return compile(`services/${file}`, own);
  };
  const forecasts = await from("forecasts.js", "./public-half.js", "./fixtures.js", "../model.js", "../../../shared/inplay.js", "./cup-matches.js", "./match-clock.js", "./match-page-reads.js", "./match-live.js");
  forecasts.useMatchForecast(MATCH.id);
  (await from("match-preview-insights.js", "./public-half.js", "./club-analysis.js", "./match-preview.js", "./format.js", "./grades.js")).useMatchPreviewInsights(MATCH.id);
  return { loaders, from, forecasts };
}

test("the selected forecast owns its loading and error state when either request fails", async () => {
  const waiting = { loading: true };
  const failed = { loading: false, error: new Error("HTTP 503") };
  const publicValue = { teams: [{ id: "h" }] };
  const fullValue = { teams: [{ id: "h", places: [0.6, 0.4] }] };
  const state = { plain: waiting, full: { value: fullValue, loading: false } };
  const { forecasts } = await hooks(refused, state);
  const season = () => forecasts.useSeasonProjectionState(MATCH.leagueId, MATCH.season);
  const check = (value, settled) => {
    assert.equal(forecasts.useMatchForecast(MATCH.id), value);
    assert.deepEqual(season(), { value, settled });
  };
  check(fullValue, true);
  state.plain = failed;
  check(fullValue, true);
  state.full = waiting;
  check(null, false);
  state.plain = { value: publicValue, loading: false };
  check(publicValue, true);
  state.full = failed;
  check(publicValue, true);
  state.plain = failed;
  check(null, true);
});

test("CM-1 the values are those the page's own reads keep, under the same keys", async () => {
  const { bootstrap } = await html();
  assert.deepEqual(coming(bootstrap), [...KEYS].sort());
  const { resources } = bootstrap;
  assert.deepEqual(resources[CONTEXT].fixtures.map(({ id }) => id), [MEETING.id]);
  assert.equal(resources[CONTEXT].season, MATCH.season);
  assert.deepEqual(resources[CONTEXT].data.teams.map((t) => t.id).sort(), [MATCH.away.id, MATCH.home.id]);
  const { read } = api(MATCH, MANIFEST);
  const { loaders } = await hooks(read);
  assert.equal(Object.keys(loaders).length, 2);
  for (const [key, load] of Object.entries(loaders)) assert.deepEqual(resources[key], await load({}), key);
  assert.deepEqual(resources[`preview-table:${MATCH.leagueId}`], await read(`/api/standings?competition=${MATCH.leagueId}`));
  assert.equal(resources[`team-absences:${MATCH.home.id}`], `/api/teams/${MATCH.home.id}/absences`);
  // The API has none: a fact, that the hook would keep as null.
  const none = await html({ other: (path) => (/absences|preview/.test(path) && !path.includes("read/club") ? null : undefined) });
  for (const key of [KEYS[2], KEYS[5], KEYS[6]]) assert.equal(none.bootstrap.resources[key], null, key);
});

test("CM-2 nothing more is read for another match, or from another API", async () => {
  for (const [why, given] of Object.entries({
    started: { match: { timeUtc: new Date(NOW - 60_000).toISOString() } },
    playing: { match: { status: "in_play" } },
    over: { match: { status: "finished" } },
    postponed: { match: { status: "postponed" } },
    "no hour": { match: { timeUtc: null } },
    "no club": { match: { away: { name: "A" } } },
    "no season": { match: { season: null } },
    "another API": { manifest: { ...MANIFEST, capabilities: { ...MANIFEST.capabilities, clubPreview: false } } },
  })) {
    const { asked, bootstrap } = await html(given);
    assert.deepEqual(asked, HEAD, why);
    assert.deepEqual(coming(bootstrap), [], why);
  }
});

test("CM-3 a read refused, cut or late is left to the page, and the others stay", async () => {
  const late = () => new Promise(() => {});
  for (const [part, key] of [["/api/forecasts/match", KEYS[1]], ["/api/fixtures", CONTEXT], ["/api/read/club", CONTEXT], ["/api/standings", KEYS[4]]])
    for (const answer of [refused, late]) {
      const { bootstrap } = await html({ other: (path) => (path.startsWith(part) ? answer() : undefined) });
      assert.deepEqual(coming(bootstrap), KEYS.filter((other) => other !== key).sort(), part);
    }
});

test("CM-4 the page is made in its time, whatever is late", async () => {
  const slow = (ms) => new Promise((resolve) => setTimeout(resolve, ms, undefined));
  const started = performance.now();
  // Its own reads take most of it: what is left does not suffice for the others.
  const { bootstrap } = await html({ other: (path) => slow(HEAD.includes(path) ? 500 : 5000), options: { timeoutMs: 1000 } });
  assert.ok(performance.now() - started < 1000);
  assert.ok(bootstrap, "the page keeps its match");
  assert.deepEqual(coming(bootstrap), []);
});

test("CM-5 the HTML stands for the answers until the kick-off", async () => {
  const { resourceUntil } = (await html()).bootstrap;
  assert.deepEqual(resourceUntil, Object.fromEntries(KEYS.map((key) => [key, KICKOFF])));
  assert.equal((await html({ match: { status: "finished" } })).bootstrap.resourceUntil, undefined);
});

test("CM-6 the script asks what the HTML lacks, and nothing when it has all", async () => {
  const whole = (await html()).bootstrap;
  assert.equal(matchReadsAhead(whole, NOW), null);
  const missing = async (part) => matchReadsAhead((await html({ other: (path) => (path.startsWith(part) ? refused() : undefined) })).bootstrap, NOW).reads;
  assert.deepEqual((await missing("/api/forecasts/match")).map((url) => new URL(url, "http://api").pathname), ["/api/forecasts/match"]);
  assert.deepEqual((await missing("/api/fixtures")).map((url) => new URL(url, "http://api").pathname), ["/api/fixtures", "/api/read/club", "/api/read/club"]);
});
