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
const reply = (body, status = 200, headers = {}) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", ...headers } });
const supported = { "x-vega-search-only": "clubs" };
const oldParameter = { ok: false, available: false, error: { code: "INVALID_PARAMETER", message: "Paramètres invalides.", retry: false } };

/** Every game with one team of the fifteen names; `search(query)` answers /api/search, null for the usual answer. */
function world(search = () => null, { lists = () => true, advertises = () => false } = {}) {
  const asked = [];
  const elements = NAMES.map((name, i) => ({ id: i + 1, first_name: name.split(" ")[0], second_name: name.split(" ")[1], web_name: name.split(" ")[1], team: 1, element_type: 3 }));
  const fetchImpl = async (url, { signal } = {}) => {
    const { pathname, searchParams } = new URL(url);
    if (pathname === "/api/search") {
      const q = searchParams.get("q");
      asked.push(q);
      const special = await search(q, signal, searchParams.get("only"));
      if (special) return special;
      const i = NAMES.findIndex((name) => q.includes(name.toLowerCase().split(" ")[1] + " ") || q.endsWith(name.toLowerCase().split(" ")[1]));
      return reply({
        players: i < 0 ? [] : [{ id: `p_${i}`, name: NAMES[i], meta: "Arsenal FC", outside: false, rank: 0 }],
        clubs: q === "arsenal fc" ? [{ id: "t_ars", name: "Arsenal FC" }] : [],
      }, 200, advertises(q) ? supported : {});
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

test("manual and provider rosters ask only for clubs after the search advertises it, with no discovery request", async () => {
  for (const run of Object.values(IMPORTS)) {
    let expected;
    for (const mode of ["old", "new", "mixed", "rollback"]) {
      clearFantasyCache();
      const reads = [];
      const { deps } = world((q, _signal, only) => {
        reads.push([q, only]);
        if (mode === "rollback" && only) return reply(oldParameter, 400);
      }, { advertises: (q) => mode !== "old" && (mode !== "mixed" || !q.includes("last0")) });
      const result = await run(deps);
      expected ??= result.players;
      assert.equal(result.matchedCount, 15);
      assert.deepEqual(result.players, expected, mode);
      assert.equal(result.players[0].vegaTeamId, "t_ars");
      const clubReads = mode === "rollback" ? ["clubs", null] : [mode === "new" ? "clubs" : null];
      assert.deepEqual(reads.slice(15), clubReads.map((only) => ["arsenal fc", only]), mode);
      assert.ok(reads.slice(0, 15).every(([, only]) => only === null));
      await run(deps);
      assert.equal(reads.length, 15 + clubReads.length);
    }
  }
});

test("club lookup keeps the match order, can reuse a full answer, and never silences a player of the same name", async () => {
  clearFantasyCache();
  const reads = [], names = ["Marie Silva", "Hugo Silva", "Jules Silva", "Alex Silva"];
  const teams = ["Étóile FC", "Man Utd", "Union Nord", "Marie Silva"];
  const deps = { apiOrigin: "https://api.test", fetchImpl: async (url) => {
    const params = new URL(url).searchParams, q = params.get("q"), only = params.get("only");
    reads.push([q, only]);
    const clubs = {
      "marie silva": ["Marie Silva"],
      "etoile fc": ["FC Etoile", "Etoile FC", "Etoile FC"],
      "man utd": ["Manchester City", "Manchester United"],
      "union nord": ["Ville", "Centre"],
    }[q] ?? [];
    const i = names.findIndex((name) => name.toLowerCase() === q);
    const players = only ? [] : [{ id: "p_" + q, name: q, meta: teams[i] }];
    return reply({ players, clubs: clubs.map((name, j) => ({ id: "t_" + q + j, name })) }, 200, supported);
  } };
  const run = (names) => resolveManualRoster({ providerId: "mpg", names, season: SEASON }, deps);
  assert.deepEqual((await run(names)).players.map((p) => p.vegaTeamId), ["t_etoile fc1", "t_man utd1", "t_union nord0", "t_marie silva0"]);
  assert.deepEqual(reads.slice(4), [["etoile fc", "clubs"], ["man utd", "clubs"], ["union nord", "clubs"]]);
  assert.equal((await run(["Etoile FC"])).players[0].vegaPlayerId, "p_etoile fc");
  assert.deepEqual(reads.slice(7), [["etoile fc", null]]);
});

test("a refusal, retry delay or broken club answer never triggers a second search", async () => {
  for (const answer of [
    () => reply({}, 400), () => reply({ ...oldParameter, error: { ...oldParameter.error, message: "Recherche invalide." } }, 400),
    () => reply(oldParameter, 400, { "retry-after": "5" }), () => reply({}, 429), down,
    () => new Response("{"), () => { throw new Error("offline"); },
  ]) {
    clearFantasyCache();
    const reads = [];
    const { deps } = world((q, _signal, only) => {
      if (q !== "arsenal fc") return null;
      reads.push(only);
      return answer();
    }, { advertises: () => true });
    const result = await IMPORTS.pasted(deps);
    assert.deepEqual([result.matchedCount, result.players[0].vegaTeamId, reads], [15, "", ["clubs"]]);
  }
});

test("a partial outage stops before clubs, then a malformed clubs-only result can be retried", async () => {
  clearFantasyCache();
  const reads = [];
  let broken = true;
  const { deps } = world((q, _signal, only) => {
    if (broken && /last(?:0|4)\b/.test(q)) return down();
    if (q !== "arsenal fc") return null;
    reads.push(only);
    if (reads.length === 1) return reply({ players: [], clubs: [{ id: "t_ars", name: " " }] });
  }, { advertises: () => true });
  assert.equal((await IMPORTS.pasted(deps)).code, "UPSTREAM_UNAVAILABLE");
  assert.deepEqual(reads, []);
  broken = false;
  assert.equal((await IMPORTS.pasted(deps)).players[0].vegaTeamId, "");
  assert.deepEqual(reads, ["clubs"]);
  assert.equal((await IMPORTS.pasted(deps)).players[0].vegaTeamId, "t_ars");
  assert.equal(reads.length, 2);
});

test("a rollback cannot reset the original club deadline", async (t) => {
  clearFantasyCache();
  const reads = [];
  const { deps } = world((q, signal, only) => {
    if (q !== "arsenal fc") return null;
    reads.push(only);
    if (only) {
      t.mock.timers.tick(9000);
      return reply(oldParameter, 400);
    }
    return new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
  }, { advertises: () => true });
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  const pending = IMPORTS.pasted(deps);
  for (let i = 0; i < 40 && reads.length < 2; i++) await new Promise(setImmediate);
  assert.deepEqual(reads, ["clubs", null]);
  t.mock.timers.tick(1000);
  assert.equal((await pending).players[0].vegaTeamId, "");
});

test("malformed club names that would also fail parameter validation never cause a downgrade", async () => {
  for (const meta of ["Club\u0000Sud", "x".repeat(2050)]) {
    clearFantasyCache();
    const { asked, deps } = world((q) => q === "marie silva"
      ? reply({ players: [{ id: "p_1", name: "Marie Silva", meta }], clubs: [] }, 200, supported)
      : reply(oldParameter, 400));
    const result = await resolveManualRoster({ providerId: "mpg", names: ["Marie Silva"], season: SEASON }, deps);
    assert.equal(result.players[0].vegaTeamId, "");
    assert.equal(asked.length, 2);
  }
});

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

for (const size of [1, 2, 3]) {
  test("a silent search times out only once for " + size + " pasted names", async (t) => {
    clearFantasyCache();
    const { deps } = world((_q, signal) =>
      new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason))));
    const { result, waited } = await onFastClock(t, () => resolveManualRoster({
      providerId: "mpg", names: NAMES.slice(0, size), season: SEASON,
    }, deps));
    assert.equal(result.code, "UPSTREAM_UNAVAILABLE");
    assert.equal(waited, 10_000);
  });
}
