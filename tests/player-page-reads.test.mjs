// The one answer of a player's page (services/player-page-reads.js, services/player-prefetch.js, server/entity-bootstrap.js;
// the API's side: backend/api/test/player-pages.test.mjs, the worker's: backend/tests/test_player_pages.py).
//
// Failure modes and expected outcomes (docs/audits/2026-12-30/FAILURE_MODES_PLAYER_PAGE.md, section B):
//  PP-1 The site and the API name the same parts; no part is one that a plan reserves.
//  PP-2 The page's own reads, each by its own loader, are all parts: one request, and each block has what its address gives.
//  PP-3 Nothing is asked for a season that is over, nor of an API without this answer.
//  PP-4 A player with no kept page, a refusal: each address is asked once, as before.
//  PP-5 The HTML made from the parts is the HTML made from the addresses, and asks for nothing else of his.
//  PP-6 The answer late, refused, empty, or without a part: the HTML is the same, from the addresses.
//  PP-7 The HTML of a season that is over does not ask for it.
//  PP-8 The two reads that others tell, his club's calendar and his seasons with a national team, take their parts too, once, whoever
//       asks first; one that has no part is asked at its own address.
//  PP-9 A slow phone asks for the last blocks seconds after the answer has come, which no browser may keep (max-age=0): they take their
//       parts all the same, for thirty seconds; later, each is asked at its own address.
import test from "node:test";
import assert from "node:assert/strict";
import { NATIONAL_COMPETITIONS, playerPageMore as apiMore, playerPageParts as apiParts } from "../backend/api/src/routes/player-page.mjs";
import { levelOfRead } from "../dashboard/shared/plan-access.js";
import { prepareEntityBootstrap } from "../dashboard/frontend/src/server/entity-bootstrap.js";
import { actorReadParams } from "../dashboard/frontend/src/services/actor-reads.js";
import { readCompactPages } from "../dashboard/frontend/src/services/compact-reads.js";
import { expectPlayerPage, playerPageMore, playerPageParts, playerPagePath } from "../dashboard/frontend/src/services/player-page-reads.js";
import { prefetchPlayerPage } from "../dashboard/frontend/src/services/player-prefetch.js";
import { fetchAhead } from "../dashboard/frontend/src/services/reads-ahead.js";
import { isNationalTeamCompetition } from "../dashboard/frontend/src/services/player-team-seasons.js";
import { cachedResource } from "../dashboard/frontend/src/services/resources.js";
import { loadPlayerHistory } from "../dashboard/frontend/src/services/scouting-history.js";

const SEASON = "2026/2027", NOW = Date.parse("2026-12-20T12:00:00Z"), HOUR = 3600_000;
const MANIFEST = {
  storage: "aws-relational", publicationVersion: "42", defaultSeason: SEASON,
  seasons: [{ id: SEASON, chunks: [] }, { id: "2025/2026", chunks: [] }], competitions: [],
  capabilities: { compactReads: { player: true, club: true }, versionedReads: { player: true, club: true }, actorSummary: true, marketValues: true, playerPage: true },
};
/** What each address answers about `id`; no address about anyone else. */
const answers = (id, season = SEASON) => {
  const bodies = [
    {
      data: {
        appearances: [{ id: "a_1", playerId: id, name: "One", matchId: "m_cccc01", date: "2026-10-01", season, leagueId: "l_4WFCIZ", teamId: "t_bbbb01", team: "Club", minutes: 90, positionId: 33 }],
        teams: [{ id: "t_bbbb01", name: "Club" }], competitions: [], fixtures: [],
        matches: [{ id: "m_cccc01", date: "2026-10-01", status: "finished", season, leagueId: "l_4WFCIZ", home: {}, away: {} }],
      },
      meta: { generation: "41", version: "9" }, pagination: { page: 1, pages: 1, limit: 100, total: 1 },
    },
    { routes: { [id]: { [season]: ["l_4WFCIZ"] } }, clubRoutes: {} },
    { data: { id, name: "One", country: "FRA" } },
    { data: { injuries: [{ start: "2026-01-02", end: "2026-01-20" }] } },
    { available: true, displayGroups: [{ id: "cup" }] },
    { season, player: { id, rank: 3, score: 71, positionKey: "D" } },
    null,
  ];
  return new Map(playerPageParts(id, season).map((path, i) => [path, bodies[i]]));
};
const whole = (held, left = []) => ({
  data: { parts: Object.fromEntries([...held].filter(([path]) => !left.includes(path)).map(([path, body]) => [path, body ? { status: 200, body } : { status: 404, body: { error: { code: "NOT_FOUND" } } }])) },
});
const EMPTY = { data: { parts: {} } };

/** The browser's fetch replaced while `run` lasts: `page` answers for the one answer. */
async function browser(id, run, page = (held) => Response.json(whole(held), { headers: { "cache-control": "public, max-age=30" } }), season = SEASON) {
  const real = globalThis.fetch, asked = [], held = answers(id, season);
  globalThis.window = {};
  globalThis.fetch = async (url) => {
    asked.push(url);
    if (url.includes("/page?")) return page(held);
    assert.ok(held.has(url), `no part is written so: ${url}`);
    return held.get(url) ? Response.json(held.get(url)) : Response.json({ error: { code: "NOT_FOUND" } }, { status: 404 });
  };
  try {
    return await run(asked);
  } finally {
    globalThis.fetch = real;
    delete globalThis.window;
  }
}
/** The page of `id` opens: what each of its blocks has then, by name. */
async function opened(id, manifest = MANIFEST, season = SEASON) {
  const leave = prefetchPlayerPage({ manifest, season }, id);
  const { pages } = await readCompactPages("player", actorReadParams(manifest, "player", { id, season }), {});
  await new Promise((done) => setTimeout(done, 30));
  const has = Object.fromEntries(["player-record:", "player-injuries:", "player-honours:", `power-ranking:player:${season}:`].map((name) => [name, cachedResource(name + id)]));
  leave();
  return { ...has, season: pages[0].appearances };
}

test("PP-1 the site and the API name the same parts, all public", () => {
  assert.deepEqual(playerPageParts("p_aaaa01", SEASON), apiParts("p_aaaa01", SEASON));
  for (const part of playerPageParts("p_aaaa01", SEASON)) assert.equal(levelOfRead(part), 0, part);
  assert.ok(NATIONAL_COMPETITIONS.every(isNationalTeamCompetition));
});

test("PP-2 the page's own reads take their parts: one request for them all", async () => {
  const { has, asked } = await browser("p_aaaa02", async (asked) => ({ has: await opened("p_aaaa02"), asked }));
  assert.deepEqual(asked, [playerPagePath("p_aaaa02", SEASON)]);
  assert.equal(has["player-record:"].name, "One");
  assert.equal(has["player-injuries:"].length, 1);
  assert.deepEqual(has["player-honours:"], { groups: [{ id: "cup" }] });
  assert.equal(has[`power-ranking:player:${SEASON}:`].role, "D");
  assert.equal(has.season.length, 1);
});

test("PP-3 without the one answer, or for a season that is over, each address as before", async () => {
  const parts = (id, season) => playerPageParts(id, season).sort();
  const before = { ...MANIFEST, capabilities: { ...MANIFEST.capabilities, playerPage: undefined } };
  await browser("p_aaaa03", async (asked) => (await opened("p_aaaa03", before), assert.deepEqual([...asked].sort(), parts("p_aaaa03", SEASON))));
  await browser("p_aaaa04", async (asked) => (await opened("p_aaaa04", MANIFEST, "2025/2026"), assert.deepEqual([...asked].sort(), parts("p_aaaa04", "2025/2026"))), undefined, "2025/2026");
});

test("PP-4 nobody's page is kept, or it is refused: each address is asked once", async () => {
  let n = 5;
  for (const page of [() => Response.json(EMPTY), () => new Response("{}", { status: 429 }), () => new Response("{}", { status: 503 }), () => Promise.reject(new TypeError("cut"))]) {
    const id = `p_aaaa0${n++}`;
    await browser(id, async (asked) => {
      const has = await opened(id);
      assert.equal(has["player-record:"].name, "One");
      assert.deepEqual([...asked].sort(), [playerPagePath(id, SEASON), ...playerPageParts(id, SEASON)].sort());
    }, page);
  }
});

/** The HTML's data for `id`, and the addresses asked for it; the API's answers are `age` seconds old. */
async function html(page, { season, now = NOW, id = "p_aaaa10", age = 0 } = {}) {
  const held = answers(id, season), asked = [];
  // The server asks for the first page without naming it.
  held.set(playerPageParts(id, season || SEASON)[0].replace("&page=1", ""), [...held.values()][0]);
  const read = async (path, { onHeaders } = {}) => {
    asked.push(path);
    const answer = path === "/api/dashboard/manifest" ? MANIFEST : path.includes("/page?") ? await page(held) : held.get(path) || null;
    onHeaders?.(new Headers({ date: new Date(now).toUTCString(), age: String(age) }), now);
    return structuredClone(answer);
  };
  const bootstrap = await prepareEntityBootstrap("player", new URLSearchParams({ id, ...(season && { season }) }), read, now, { timeoutMs: 1800 });
  return { bootstrap, asked };
}

test("PP-5 the HTML from the parts is the one from the addresses", async () => {
  const from = await html((held) => whole(held), { age: 20 }), before = await html(() => null, { age: 20 });
  assert.deepEqual(from.bootstrap, before.bootstrap);
  assert.ok(Object.keys(from.bootstrap.resources).length >= 4);
  assert.deepEqual(Object.values(from.bootstrap.resourceTimes), [NOW - 20_000, NOW - 20_000, NOW - 20_000]);
  assert.deepEqual(from.asked.sort(), ["/api/dashboard/manifest", `${playerPagePath("p_aaaa10", SEASON)}&first=1`]);
  assert.equal(before.asked.length, 2 + 4, "his season, his record, his level, his seasons");
});

test("PP-6 the answer late, refused, empty or without a part: the same HTML, in time", async () => {
  const { bootstrap } = await html(() => null);
  const [season, , , , , level] = playerPageParts("p_aaaa10", SEASON);
  for (const page of [() => EMPTY, () => ({}), () => Promise.reject(new Error("503")), () => new Promise(() => {}), (held) => whole(held, [season]), (held) => whole(held, [level])]) {
    const started = performance.now(), made = await html(page);
    assert.deepEqual(made.bootstrap, bootstrap);
    assert.ok(performance.now() - started < 900);
  }
  // A part that is a 404 is his answer: nothing more is asked.
  const none = await html((held) => whole(new Map(held).set(level, null)));
  assert.equal(none.asked.length, 2);
  assert.ok(!Object.keys(none.bootstrap.resources).some((key) => key.startsWith("power-ranking:")));
});

test("PP-7 the HTML of a season that is over, and the one of July", async () => {
  const over = await html(() => assert.fail("asked"), { season: "2025/2026" });
  assert.ok(over.bootstrap && !over.asked.some((path) => path.includes("/page?")));
  const july = await html(() => assert.fail("asked"), { season: SEASON, now: Date.parse("2027-07-01T00:00:00Z") + HOUR });
  assert.ok(july.bootstrap && !july.asked.some((path) => path.includes("/page?")));
});

const [NATION] = NATIONAL_COMPETITIONS, BEFORE = "2025/2026";
test("PP-8 his club's calendar and his seasons with a national team take their parts, once", async () => {
  const id = "p_aaaa20", held = answers(id), [season, routes] = playerPageParts(id, SEASON);
  const known = { [id]: { [SEASON]: ["l_4WFCIZ"], [BEFORE]: ["l_4WFCIZ", NATION], "2024/2025": ["l_4WFCIZ"] } };
  held.set(routes, { routes: known, clubRoutes: {} });
  const more = apiMore(id, SEASON, held.get(season).data, held.get(routes));
  assert.equal(more.length, 2);
  for (const path of more) assert.equal(playerPageMore(id, SEASON).exec(`https://api.test${path}`)?.[0], path);
  for (const path of [`${more[0]}&played=1`, more[0].replace("?", "?depth=full&"), more[1].replace(id, "p_aaaa21"), more[1].replace("?", "?depth=full&")]) assert.equal(playerPageMore(id, SEASON).test(path), false, path);
  const [club, before] = more, empty = { data: { fixtures: [], matches: [], appearances: [], teams: [], competitions: [] }, meta: { generation: "41", version: "9" }, pagination: { page: 1, pages: 1, limit: 100, total: 0 } };
  const calendar = () => readCompactPages("club", { ...actorReadParams(MANIFEST, "club", { id: "t_bbbb01", season: SEASON }), detail: undefined, limit: 100 }, {});
  const real = globalThis.fetch;
  for (const [parts, asked] of [[[club, before], []], [[before], [club]], [[], [club, before]]]) {
    const got = [];
    globalThis.window = {};
    globalThis.fetch = async (url) => {
      got.push(url);
      return Response.json(url.includes("/page?") ? whole(new Map([...held, ...parts.map((path) => [path, empty])])) : empty);
    };
    try {
      expectPlayerPage(MANIFEST, id, SEASON);
      // Asked before the answer is there: they wait for it.
      await Promise.all([calendar(), loadPlayerHistory({ ...MANIFEST, publicationVersion: `${got.length}${parts.length}` }, id, { selectionOnly: true })]);
      assert.deepEqual(got.sort(), [playerPagePath(id, SEASON), ...asked].sort());
      await calendar();
      assert.deepEqual(got.filter((url) => url === club).length, asked.includes(club) ? 2 : 1, "read again: the answer of now");
    } finally {
      globalThis.fetch = real;
      delete globalThis.window;
    }
  }
});

test("PP-9 the last blocks of a slow phone take their parts, for thirty seconds", async () => {
  const id = "p_aaaa30", parts = playerPageParts(id, SEASON), page = playerPagePath(id, SEASON), now = Date.now;
  let clock = NOW;
  Date.now = () => clock;
  try {
    await browser(
      id,
      async (asked) => {
        expectPlayerPage(MANIFEST, id, SEASON);
        await fetchAhead(parts[0]);
        for (const [later, part] of [[4_000, parts[1]], [29_000, parts[2]]]) {
          clock = NOW + later;
          assert.equal((await fetchAhead(part)).status, 200);
        }
        assert.deepEqual(asked, [page]);
        clock = NOW + 31_000;
        await fetchAhead(parts[3]);
        assert.deepEqual(asked, [page, parts[3]]);
      },
      (held) => Response.json(whole(held), { headers: { "cache-control": "public, max-age=0, s-maxage=30, stale-while-revalidate=30", age: "12" } }),
    );
  } finally {
    Date.now = now;
  }
});
