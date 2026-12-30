// The site's own search silent or down while a fantasy team is read. The cases and their numbers:
// docs/audits/2026-12-27/FAILURE_MODES_FANTASY_OUTAGE.md.
import test from "node:test";
import assert from "node:assert/strict";
import {
  clearFantasyCache,
  fetchFantasyRivalSquad,
  resolveManualRoster,
  syncFantasyTeam,
} from "../dashboard/frontend/src/server/fantasy-sync.js";

const SEASON = "2026/2027";
const NAMES = Array.from({ length: 15 }, (_, i) => `First${i} Last${i}`);
const reply = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

/** Every game with one team of the fifteen names; `search(query)` answers /api/search, null for the usual answer. */
function world(search = () => null, { lists = () => true } = {}) {
  const asked = [];
  const elements = NAMES.map((name, i) => ({ id: i + 1, first_name: name.split(" ")[0], second_name: name.split(" ")[1], web_name: name.split(" ")[1], team: 1, element_type: 3 }));
  const fetchImpl = async (url, { signal } = {}) => {
    const { pathname, searchParams } = new URL(url);
    if (pathname === "/api/search") {
      const q = searchParams.get("q");
      asked.push(q);
      const special = await search(q, signal);
      if (special) return special;
      const i = NAMES.findIndex((name) => q.includes(name.toLowerCase().split(" ")[1] + " ") || q.endsWith(name.toLowerCase().split(" ")[1]));
      return reply({
        players: i < 0 ? [] : [{ id: `p_${i}`, name: NAMES[i], meta: "Arsenal FC", outside: false, rank: 0 }],
        clubs: q === "arsenal fc" ? [{ id: "t_ars", name: "Arsenal FC" }] : [],
      });
    }
    if (pathname.endsWith("/bootstrap-static/")) return reply({ events: [{ id: 3, is_current: true }], teams: [{ id: 1, name: "Arsenal" }], elements });
    if (pathname.endsWith("/picks/")) return reply({ picks: elements.map((el, i) => ({ element: el.id, position: i + 1 })) });
    if (/^\/api\/entry\/\d+\/$/.test(pathname)) return reply({ id: 7, name: "Mine", current_event: 3 });
    if (pathname === "/mercado/status") return reply({ rodada_atual: 3, status_mercado: 1 });
    if (pathname === "/clubes") return reply({ 1: { id: 1, nome: "Arsenal" } });
    if (pathname.startsWith("/time/")) return reply({ time: { slug: "mine", nome: "Mine" }, atletas: elements.map((el) => ({ atleta_id: el.id, nome: `${el.first_name} ${el.second_name}`, apelido: el.web_name, clube_id: 1, posicao_id: 4 })) });
    if (pathname.endsWith("/getTeamRosters")) return reply({ rosters: { a: { teamName: "Mine", rosterItems: elements.map((el) => ({ id: `x${el.id}` })) } } });
    if (pathname.endsWith("/getPlayerIds")) {
      const sport = searchParams.get("sport");
      if (!lists(sport)) return reply({}, 503);
      return reply(sport === "EPL" ? Object.fromEntries(elements.map((el) => [`x${el.id}`, { name: `${el.second_name}, ${el.first_name}`, team: "Arsenal" }])) : { other: { name: "B, A" } });
    }
    return reply({});
  };
  return { asked, deps: { fetchImpl, apiOrigin: "https://api.test" } };
}

const IMPORTS = {
  fpl: (deps) => syncFantasyTeam({ providerId: "fpl", teamId: "7", season: SEASON }, deps),
  cartola: (deps) => syncFantasyTeam({ providerId: "cartola", teamId: "mine", season: SEASON }, deps),
  fantrax: (deps) => syncFantasyTeam({ providerId: "fantrax", teamId: "lg123456:a", season: SEASON }, deps),
  pasted: (deps) => resolveManualRoster({ providerId: "mpg", text: NAMES.join("\n"), season: SEASON }, deps),
};
const down = () => reply({ error: "DATA_UNAVAILABLE" }, 503);

/** Runs `work` on a clock that jumps ten seconds each time nothing moves any more; gives the time it took. */
async function onFastClock(t, work) {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  const from = Date.now();
  let result;
  work().then((value) => (result = value));
  for (let i = 0; !result && i < 60; i++) {
    for (let k = 0; k < 40; k++) await new Promise(setImmediate);
    if (!result) t.mock.timers.tick(10_000);
  }
  return { result, waited: Date.now() - from };
}

for (const [name, run] of Object.entries(IMPORTS)) {
  test(`1. ${name}: a search that never answers is waited for once, not once a name`, async (t) => {
    clearFantasyCache();
    const silent = (_q, signal) => new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
    const { asked, deps } = world(silent);
    const { result, waited } = await onFastClock(t, () => run(deps));
    assert.deepEqual([result.ok, result.code, result.status], [false, "UPSTREAM_UNAVAILABLE", 502]);
    assert.equal(waited, 10_000);
    assert.ok(asked.length < 8, `${asked.length} searches`);
    const well = await run(world().deps);
    assert.deepEqual([well.matchedCount, well.players[0].vegaTeamId], [15, "t_ars"]);
  });
}

test("2. a 503 from the search service cannot produce an empty squad", async () => {
  clearFantasyCache();
  const out = await IMPORTS.pasted(world(down).deps);
  assert.deepEqual([out.ok, out.code, out.status], [false, "UPSTREAM_UNAVAILABLE", 502]);
});

test("3. a search that goes down half way: what was found is not given as the whole team", async () => {
  clearFantasyCache();
  let left = 6;
  const { deps } = world(() => (left-- > 0 ? null : down()));
  assert.equal((await IMPORTS.fpl(deps)).code, "UPSTREAM_UNAVAILABLE");
});

test("4. one name that fails, or that the API refuses, leaves the others as before", async () => {
  for (const status of [503, 400]) {
    clearFantasyCache();
    const { deps } = world((q) => (q.includes("last14") ? reply({}, status) : null));
    const out = await IMPORTS.pasted(deps);
    assert.deepEqual([out.ok, out.matchedCount, out.players[14].matched], [true, 14, false]);
  }
});

test("4b. without the site's season, no name can be looked up: the same error", async () => {
  clearFantasyCache();
  const { deps } = world(() => reply({ error: "INVALID" }, 400));
  assert.equal((await resolveManualRoster({ providerId: "mpg", text: NAMES.join("\n") }, deps)).code, "UPSTREAM_UNAVAILABLE");
});

test("5. a club that could not be read is asked again by the next import", async () => {
  clearFantasyCache();
  let broken = true;
  const { deps } = world((q) => (broken && q === "arsenal fc" ? down() : null));
  assert.equal((await IMPORTS.fpl(deps)).players[0].vegaTeamId, "");
  broken = false;
  assert.equal((await IMPORTS.fpl(deps)).players[0].vegaTeamId, "t_ars");
});

test("6. a rival is still shown while the search is down, and read again once it is back", async () => {
  clearFantasyCache();
  let broken = true;
  const { deps } = world(() => (broken ? down() : null));
  const rival = () => fetchFantasyRivalSquad({ providerId: "fpl", rivalId: "9", season: SEASON }, deps);
  const first = await rival();
  assert.deepEqual([first.ok, first.players.length, first.players[0].matched], [true, 15, false]);
  broken = false;
  assert.equal((await rival()).players[0].vegaPlayerId, "p_0");
});

test("7. Fantrax: a list of players that cannot be read does not empty the team", async () => {
  clearFantasyCache();
  assert.equal((await IMPORTS.fantrax(world(undefined, { lists: () => false }).deps)).code, "UPSTREAM_UNAVAILABLE");
  assert.equal((await IMPORTS.fantrax(world(undefined, { lists: (sport) => sport !== "EPL" }).deps)).code, "UPSTREAM_UNAVAILABLE");
  assert.equal((await IMPORTS.fantrax(world(undefined, { lists: (sport) => sport !== "MLS" }).deps)).matchedCount, 15);
});

for (const [name, run] of Object.entries(IMPORTS)) {
  test(name + " preserves the squad when a fast partial outage ends with a healthy club or player", async () => {
    for (const fail of [
      (q) => !q.includes("last0") && q !== "arsenal fc",
      (q) => /last(?:0|4)\b/.test(q),
    ]) {
      clearFantasyCache();
      let broken = true;
      const { deps } = world((q) => broken && fail(q) ? down() : null);
      const result = await run(deps);
      assert.deepEqual([result.ok, result.code, result.status], [false, "UPSTREAM_UNAVAILABLE", 502]);
      broken = false;
      assert.equal((await run(deps)).matchedCount, NAMES.length);
    }
  });

  test(name + " distinguishes a malformed success from a valid empty result and retries", async () => {
    for (const body of [{}, { players: [], clubs: null }, { players: [null], clubs: [] }, { players: [{}], clubs: [] }]) {
      clearFantasyCache();
      let broken = true;
      const { deps } = world(() => broken ? reply(body) : null);
      const result = await run(deps);
      assert.deepEqual([result.ok, result.code], [false, "UPSTREAM_UNAVAILABLE"]);
      broken = false;
      assert.equal((await run(deps)).matchedCount, NAMES.length);
    }
    clearFantasyCache();
    const empty = await run(world(() => reply({ players: [], clubs: [] })).deps);
    assert.deepEqual([empty.ok, empty.matchedCount], [true, 0]);
  });
}
