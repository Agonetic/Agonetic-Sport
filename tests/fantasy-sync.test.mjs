import test from "node:test";
import assert from "node:assert/strict";
import { runFantasyAutoSync } from "../dashboard/frontend/src/services/fantasy-autosync.js";
import {
  clearFantasyCache,
  fetchFantasyLeagueStandings,
  fetchFantasyHistory,
  fetchFantasyLiveGameweek,
  fetchFantasyMarket,
  fetchFantasyRivalSquad,
  matchPlayersToVega,
  parseRosterText,
  resolveManualRoster,
  searchCartolaTeams,
  syncFantasyTeam,
} from "../dashboard/frontend/src/server/fantasy-sync.js";

function mockJsonResponse(body, status = 200) {
  return new Response(body === null ? "" : JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function searchResult(url, matches) {
  const query = new URL(String(url)).searchParams.get("q") || "";
  const result = Object.entries(matches).find(([fragment]) => query.includes(fragment));
  return mockJsonResponse({ players: [], clubs: [], ...result?.[1] });
}

test("Pulselive live sync (FPL & Liga Portugal) matches players and resolves Agonetic club IDs", async () => {
  clearFantasyCache();
  const news = "x".repeat(150);
  const fetcher = async (url) => {
    const u = String(url);
    if (u.includes("fantasy.premierleague.com/api/bootstrap-static/")) {
      return mockJsonResponse({
        events: [{ id: 14, is_current: true }, { id: 15, is_next: true, deadline_time: "2026-12-05T11:00:00Z" }],
        teams: [
          { id: 1, name: "Arsenal" },
          { id: 2, name: "Brighton" },
        ],
        elements: [
          { id: 10, web_name: "Saka", first_name: "Bukayo", second_name: "Saka", team: 1, element_type: 3, minutes: 45, status: "a", news },
          { id: 20, web_name: "Groß", first_name: "Pascal", second_name: "Groß", team: 2, element_type: 3 },
        ],
      });
    }
    if (u.includes("fantasy.premierleague.com/api/entry/21918/event/14/picks/")) {
      return mockJsonResponse({
        picks: [
          { element: 10, position: 1, is_captain: true, is_vice_captain: false },
          { element: 20, position: 12, is_captain: false, is_vice_captain: true },
        ],
      });
    }
    if (u.includes("fantasy.premierleague.com/api/entry/21918/")) {
      return mockJsonResponse({
        id: 21918,
        name: "North London XI",
        player_first_name: "Hugo",
        player_last_name: "L",
        current_event: 14,
        summary_overall_points: 912,
        summary_overall_rank: 42000,
      });
    }
    if (u.includes("/api/search?")) {
      return searchResult(u, {
        saka: { players: [{ id: "p_402hSM", name: "B. Saka", meta: "Arsenal FC", imageUrl: "https://cdn.test/saka.webp", outside: false, rank: 1 }] },
        groß: { players: [{ id: "p_2QcUKx", name: "P. Groß", meta: "Brighton & Hove Albion FC", imageUrl: "https://cdn.test/gross.webp", outside: false, rank: 1 }] },
        arsenal: { clubs: [{ id: "t_1gkhxH", name: "Arsenal FC" }] },
        brighton: { clubs: [{ id: "t_3eV7Ev", name: "Brighton & Hove Albion FC" }] },
      });
    }
    return mockJsonResponse({}, 404);
  };

  const out = await syncFantasyTeam(
    { providerId: "fpl", teamId: "https://fantasy.premierleague.com/entry/21918/event/14", season: "2026/2027" },
    { fetchImpl: fetcher, apiOrigin: "https://api.vega.test" },
  );
  assert.equal(out.ok, true);
  assert.equal(out.teamName, "North London XI");
  assert.equal(out.gameweek, 14);
  assert.deepEqual([out.nextGameweek, out.nextDeadline], [15, "2026-12-05T11:00:00Z"]);
  assert.equal(out.totalPoints, 912);
  assert.equal(out.matchedCount, 2);
  assert.equal(out.players[0].vegaPlayerId, "p_402hSM");
  assert.equal(out.players[0].vegaTeamId, "t_1gkhxH");
  assert.equal(out.players[0].isCaptain, true);
  assert.equal(out.players[1].vegaPlayerId, "p_2QcUKx");
  assert.equal(out.players[1].vegaTeamId, "t_3eV7Ev");
  assert.equal(out.players[1].isBench, true);
  const deps = { fetchImpl: fetcher, apiOrigin: "https://api.vega.test" };
  const rival = await fetchFantasyRivalSquad({ providerId: "fpl", rivalId: "21918", season: "2026/2027" }, deps);
  const market = await fetchFantasyMarket({ providerId: "fpl" }, deps);
  assert.equal(out.players[0].news, news.slice(0, 140));
  assert.equal(market.players[0].news, news.slice(0, 120));
  assert.equal(rival.players[0].externalId, out.players[0].externalId);
  for (const field of ["availability", "chanceOfPlaying", "news"]) {
    assert.equal(Object.hasOwn(rival.players[0], field), false);
  }
});

test("Cartola FC live sync filters coach, falls back to previous round, and supports team search", async () => {
  clearFantasyCache();
  const fetcher = async (url) => {
    const u = String(url);
    if (u.endsWith("/mercado/status")) return mockJsonResponse({ rodada_atual: 38, status_mercado: 1 });
    if (u.endsWith("/clubes")) return mockJsonResponse({ 262: { id: 262, nome: "Flamengo" } });
    if (u.includes("/time/slug/meu-time-fc/38")) return new Response(null, { status: 204 });
    if (u.includes("/time/slug/meu-time-fc/37")) {
      return mockJsonResponse({
        time: { time_id: 99, slug: "meu-time-fc", nome: "Meu Time FC", nome_cartola: "Carlos" },
        capitao_id: 501,
        pontos_campeonato: 2145.6,
        rodada_atual: 37,
        atletas: [
          { atleta_id: 501, apelido: "Pedro", nome: "Pedro Guilherme", posicao_id: 5, clube_id: 262 },
          { atleta_id: 999, apelido: "Filipe Luís", nome: "Filipe Luís", posicao_id: 6, clube_id: 262 }, // coach
        ],
      });
    }
    if (u.includes("/times?q=flamengo")) {
      return mockJsonResponse([{ time_id: 99, slug: "meu-time-fc", nome: "Meu Time FC", nome_cartola: "Carlos" }]);
    }
    if (u.includes("/api/search?")) {
      return searchResult(u, {
        pedro: { players: [{ id: "p_pedro1", name: "Pedro", meta: "CR Flamengo", imageUrl: "", outside: false, rank: 0 }] },
        flamengo: { clubs: [{ id: "t_fla01", name: "CR Flamengo" }] },
      });
    }
    return mockJsonResponse({}, 404);
  };

  const synced = await syncFantasyTeam(
    { providerId: "cartola", teamId: "https://cartola.globo.com/#/time/meu-time-fc", season: "2026/2027" },
    { fetchImpl: fetcher, apiOrigin: "https://api.vega.test" },
  );
  assert.equal(synced.ok, true);
  assert.equal(synced.teamName, "Meu Time FC");
  assert.equal(synced.gameweek, 37);
  assert.equal(synced.totalPoints, 2146);
  assert.equal(synced.players.length, 1); // coach excluded
  assert.equal(synced.players[0].isCaptain, true);
  assert.equal(synced.players[0].vegaPlayerId, "p_pedro1");
  assert.equal(synced.players[0].vegaTeamId, "t_fla01");

  const search = await searchCartolaTeams("flamengo", { fetchImpl: fetcher });
  assert.equal(search.ok, true);
  assert.equal(search.teams[0].slug, "meu-time-fc");
});

test("Cartola starts at round one and keeps unknown availability distinct from a confirmed starter", async () => {
  clearFantasyCache();
  const reads = [];
  const fetchImpl = async (url) => {
    const path = new URL(url).pathname;
    if (path === "/mercado/status") return mockJsonResponse({});
    if (path === "/api/search") return mockJsonResponse({ players: [], clubs: [] });
    if (!path.startsWith("/time/")) return mockJsonResponse({});
    reads.push(path);
    if (path !== "/time/id/45") return mockJsonResponse({}, 404);
    return mockJsonResponse({
      time: { time_id: 45 },
      atletas: [{ atleta_id: 1, nome: "João", status_id: "7" }],
      reservas: [{ atleta_id: 2, nome: "Paulo" }],
    });
  };
  const team = await syncFantasyTeam(
    { providerId: "cartola", teamId: "45", season: "2026/2027" },
    { fetchImpl, apiOrigin: "https://api.vega.test" },
  );
  assert.deepEqual(reads, ["/time/id/45/1", "/time/id/45"]);
  assert.deepEqual([team.nextGameweek, team.nextDeadline], [1, ""]);
  assert.deepEqual(team.players.map((p) => [p.isBench, p.availability, p.chanceOfPlaying]), [
    [false, "a", 100],
    [true, "a", null],
  ]);
});

async function assertFantraxTeamKept(rosters) {
  clearFantasyCache();
  const fetchImpl = async (url) => mockJsonResponse(String(url).includes("getTeamRosters")
    ? { rosters } : {});
  const syncFn = (params) => syncFantasyTeam({ ...params, season: "2026/2027" }, { fetchImpl });
  const writes = [];
  const saved = { teamId: "leagueABC123:tm2", subTeamId: "tm2", teamName: "Mine", players: [{ name: "Player" }] };
  const result = await runFantasyAutoSync({
    readLinks: () => ({ fantrax: saved.teamId }), readSquads: () => ({ fantrax: saved }),
    writeSquads: (value) => writes.push(value), getAttempts: () => ({}), setAttempt: () => {}, syncFn,
  });
  assert.deepEqual(writes, []);
  assert.deepEqual(result, { synced: [], skipped: ["fantrax"] });
  return { syncFn, saved };
}

test("a missing Fantrax selection never switches to the last team in a league", async () => {
  const { syncFn, saved } = await assertFantraxTeamKept({ tm3: { teamName: "Other", rosterItems: [] } });
  const first = await syncFn({ providerId: "fantrax", teamId: "leagueABC123" });
  assert.equal(first.teamId, "leagueABC123:tm3");
  const retry = await syncFn({ providerId: "fantrax", teamId: saved.teamId });
  assert.equal(retry.needsTeamSelection, true);
  assert.deepEqual(retry.teams.map((team) => team.id), ["tm3"]);
});

test("a missing Fantrax roster cannot empty a saved team on refresh", async () => {
  const { syncFn, saved } = await assertFantraxTeamKept({ tm2: { teamName: "Mine" } });
  const retry = await syncFn({ providerId: "fantrax", teamId: saved.teamId });
  assert.equal(retry.code, "UPSTREAM_UNAVAILABLE");
});

test("Fantrax checks the whole roster before accepting names or declaring the players unavailable", async () => {
  const rosterItems = Array.from({ length: 9 }, (_, i) => ({ id: "p" + i }));
  const teamId = "leagueABC123:tm2";
  const read = async (catalog) => {
    clearFantasyCache();
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("getTeamRosters")) return mockJsonResponse({ rosters: { tm2: { rosterItems } } });
      if (u.includes("getPlayerIds?sport=MLS")) return mockJsonResponse({ p0: { name: "" } });
      if (u.includes("getPlayerIds?sport=EPL")) return mockJsonResponse(catalog);
      if (u.includes("/api/search?")) return mockJsonResponse({ players: [], clubs: [] });
      return mockJsonResponse({});
    };
    return syncFantasyTeam({ providerId: "fantrax", teamId, season: "2026/2027" }, { fetchImpl });
  };
  const ninth = await read({ p8: { name: "Player, Ninth" } });
  assert.deepEqual(ninth.players.map((p) => p.name), ["Ninth Player"]);
  assert.equal((await read({})).code, "UPSTREAM_UNAVAILABLE");
});

test("Cartola verifies both provider responses and slug-to-ID lookups before replacing a team", async () => {
  clearFantasyCache();
  const other = { time_id: 99, slug: "different-team", nome: "Other" };
  const mine = { time_id: 45, slug: "my-team", nome: "Mine" };
  const fetchImpl = async (url) => {
    const u = String(url);
    if (u.endsWith("/mercado/status")) return mockJsonResponse({ rodada_atual: 2 });
    if (u.includes("/times?q=")) return mockJsonResponse([other, mine]);
    if (u.includes("/time/id/45")) return mockJsonResponse({ time: mine, atletas: [{ posicao_id: 6 }] });
    if (u.includes("/time/id/") || u.includes("/time/slug/wrong-team"))
      return mockJsonResponse({ time: other, atletas: [{ posicao_id: 6 }] });
    return mockJsonResponse({}, 404);
  };
  const read = (teamId) => syncFantasyTeam({ providerId: "cartola", teamId, season: "2026/2027" }, { fetchImpl });
  for (const teamId of ["missing-team", "wrong-team", "12"])
    assert.equal((await read(teamId)).code, "TEAM_NOT_FOUND", teamId);
  assert.equal((await read("my-team")).teamId, "my-team");
});

test("Fantrax live sync prompts for team selection when league has multiple teams, then resolves roster", async () => {
  clearFantasyCache();
  const fetcher = async (url) => {
    const u = String(url);
    if (u.includes("getLeagueInfo")) return mockJsonResponse({ leagueName: "US MLS Dynasty" });
    if (u.includes("getTeamRosters")) {
      return mockJsonResponse({
        period: 12,
        rosters: {
          tm1: { teamName: "Miami Stars", rosterItems: [{ id: "fx1", position: "F", status: "ACTIVE" }] },
          tm2: { teamName: "LA Galaxy XI", rosterItems: [{ id: "fx2", position: "M", status: "ACTIVE" }] },
        },
      });
    }
    if (u.includes("getPlayerIds?sport=MLS")) {
      return mockJsonResponse({ fx1: { name: "Messi, Lionel", team: "Inter Miami", position: "F" } });
    }
    if (u.includes("/api/search?")) {
      return searchResult(u, {
        messi: { players: [{ id: "p_1mZO3B", name: "Lionel Messi", meta: "Inter Miami CF", outside: false, rank: 0 }] },
        miami: { clubs: [{ id: "t_1rgPN4", name: "Inter Miami CF" }] },
      });
    }
    return mockJsonResponse({}, 404);
  };

  const step1 = await syncFantasyTeam(
    { providerId: "fantrax", teamId: "leagueABC123", season: "2026/2027" },
    { fetchImpl: fetcher, apiOrigin: "https://api.vega.test" },
  );
  assert.equal(step1.ok, true);
  assert.equal(step1.needsTeamSelection, true);
  assert.equal(step1.teams.length, 2);

  const step2 = await syncFantasyTeam(
    { providerId: "fantrax", teamId: "leagueABC123", subTeamId: "tm1", season: "2026/2027" },
    { fetchImpl: fetcher, apiOrigin: "https://api.vega.test" },
  );
  assert.equal(step2.ok, true);
  assert.equal(step2.teamId, "leagueABC123:tm1");
  assert.equal(step2.teamName, "Miami Stars");
  assert.equal(step2.players[0].vegaPlayerId, "p_1mZO3B");
  assert.equal(step2.players[0].vegaTeamId, "t_1rgPN4");
});

test("parseRosterText & resolveManualRoster import squads for USA MLS, France MPG, Spain LaLiga, etc.", async () => {
  clearFantasyCache();
  const parsed = parseRosterText("1. Kylian Mbappé (C) €25M\n2. Lamine Yamal [ATT], Lionel Messi");
  assert.equal(parsed.length, 3);
  assert.equal(parsed[0].name, "Kylian Mbappé");
  assert.equal(parsed[0].isCaptain, true);
  assert.equal(parsed[1].name, "Lamine Yamal");
  assert.equal(parsed[2].name, "Lionel Messi");

  const fetcher = async (url) =>
    searchResult(url, {
      mbappe: { players: [{ id: "p_217YMB", name: "Kylian Mbappé", meta: "Real Madrid CF", outside: false, rank: 0 }] },
      "real madrid": { clubs: [{ id: "t_4NZcri", name: "Real Madrid CF" }] },
    });

  const resolved = await resolveManualRoster(
    { providerId: "mpg", text: "1. Kylian Mbappé (C)\n2. Unknown Ghost", season: "2026/2027" },
    { fetchImpl: fetcher, apiOrigin: "https://api.vega.test" },
  );
  assert.equal(resolved.ok, true);
  assert.equal(resolved.matchedCount, 1);
  assert.equal(resolved.totalCount, 2);
  assert.equal(resolved.players[0].vegaPlayerId, "p_217YMB");
  assert.equal(resolved.players[0].vegaTeamId, "t_4NZcri");
  assert.equal(resolved.players[0].isCaptain, true);
  assert.equal(resolved.players[1].matched, false);

  // Validation guards
  assert.equal((await syncFantasyTeam({ providerId: "mpg", teamId: "team-fr" })).code, "MANUAL_IMPORT_PROVIDER");
  assert.equal((await syncFantasyTeam({ providerId: "nope", teamId: "1" })).code, "INVALID_PROVIDER");
  assert.equal((await resolveManualRoster({ providerId: "mls_fantasy", text: "   " })).code, "EMPTY_ROSTER");
});

test("fetchFantasyLeagueStandings retrieves live Pulselive mini-league standings and validates inputs", async () => {
  clearFantasyCache();
  const fetcher = async (url) => {
    const u = String(url);
    if (u.includes("fantasy.premierleague.com/api/leagues-classic/4010/standings/")) {
      return mockJsonResponse({
        league: { id: 4010, name: "Bro Talk" },
        standings: {
          has_next: false,
          results: [
            { rank: 1, last_rank: 2, entry: 99, entry_name: "MarkoReus", player_name: "Mark", total: 933, event_total: 60 },
            { rank: 2, last_rank: 1, entry: 21918, entry_name: "North London XI", player_name: "Hugo", total: 898, event_total: 39 },
          ],
        },
      });
    }
    return mockJsonResponse({}, 404);
  };

  const st = await fetchFantasyLeagueStandings(
    { providerId: "fpl", leagueId: "4010", kind: "classic" },
    { fetchImpl: fetcher },
  );
  assert.equal(st.ok, true);
  assert.equal(st.leagueName, "Bro Talk");
  assert.equal(st.rows.length, 2);
  assert.equal(st.rows[0].teamName, "MarkoReus");
  assert.equal(st.rows[1].teamId, "21918");
  assert.equal(st.rows[1].totalPoints, 898);

  assert.equal((await fetchFantasyLeagueStandings({ providerId: "mpg", leagueId: "1" })).code, "UNSUPPORTED_PROVIDER");
  assert.equal((await fetchFantasyLeagueStandings({ providerId: "fpl", leagueId: "abc" })).code, "INVALID_ID");
});

/** The Read API with a search that answers by query, and the manifest's season. */
function readApi(answers, asked = []) {
  return async (url) => {
    const u = new URL(String(url));
    if (u.pathname === "/api/dashboard/manifest") return mockJsonResponse({ defaultSeason: "2027/2028" });
    const { q, season } = Object.fromEntries(u.searchParams);
    asked.push([q, season]);
    return mockJsonResponse({ players: answers[q] || [], clubs: [] });
  };
}

test("a player missing from the first search is not replaced by a namesake whose club shares « United », « City » or « West »", async () => {
  const cand = (id, name, meta) => ({ id, name, meta, outside: false, rank: 0 });
  const player = (firstName, lastName, clubName) => ({ name: `${firstName} ${lastName}`, webName: lastName, firstName, lastName, clubName });
  const match = async (one, answers) => {
    clearFantasyCache();
    const [found] = await matchPlayersToVega([one], "2026/2027", { fetchImpl: readApi(answers), apiOrigin: "https://api.vega.test" });
    return found.vegaPlayerId;
  };
  for (const [one, meta] of [
    [player("Sam", "White", "West Ham"), "West Bromwich Albion FC"],
    [player("Sam", "White", "Man Utd"), "Manchester City FC"],
    [player("Sam", "White", "Leicester City"), "Hull City AFC"],
  ]) {
    const joe = cand("p_joe", "Joe White", meta);
    assert.equal(await match(one, { white: [joe] }), "", `${one.clubName} is not ${meta}`);
    // He is found by a later search, which the namesake used to stop.
    const first = `white ${one.clubName === "Man Utd" ? "manchester" : one.clubName.split(" ")[0].toLowerCase()}`;
    assert.equal(await match(one, { [first]: [joe], "sam white": [cand("p_sam", "Sam White", one.clubName)] }), "p_sam");
  }
  // One club written in two ways is still one club.
  for (const [short, long] of [["Man Utd", "Manchester United FC"], ["Newcastle", "Newcastle United FC"], ["Sheffield Utd", "Sheffield United FC"], ["Sporting KC", "Sporting Kansas City"]])
    assert.equal(await match(player("Sam", "White", short), { white: [cand("p_sam", "J. White", long)] }), "p_sam", short);
});

test("without a season, the players are looked for in the site's own, read from the manifest", async () => {
  for (const season of [undefined, "", "2027"]) {
    clearFantasyCache();
    const asked = [];
    await resolveManualRoster(
      { providerId: "mpg", text: "Kylian Mbappé", season },
      { fetchImpl: readApi({}, asked), apiOrigin: "https://api.vega.test" },
    );
    assert.ok(asked.length > 0);
    assert.deepEqual([...new Set(asked.map(([, of]) => of))], ["2027/2028"]);
  }
});

test("sync and manual rosters count JSON bytes, with separate limits and no cache", async () => {
  for (const [name, limit] of [["sync", 16 * 1024], ["resolve", 32 * 1024]]) {
    const { POST } = await import(`../dashboard/frontend/app/api/fantasy/${name}/route.js`);
    const valid = JSON.stringify({ providerId: "inconnu", text: "é" });
    const full = valid + " ".repeat(limit - Buffer.byteLength(valid));
    for (const [body, type, status, code] of [
      [full, "APPLICATION/JSON; charset=utf-8", 400, "INVALID_PROVIDER"],
      [full + " ", "application/json", 413, "BODY_TOO_LARGE"],
      ["{", "application/json", 400, "INVALID_JSON"],
      ["{}", "text/plain", 415, "UNSUPPORTED_MEDIA_TYPE"],
    ]) {
      const response = await POST(new Request(`https://site.test/api/fantasy/${name}`, {
        method: "POST", headers: { "content-type": type }, body,
      }));
      assert.deepEqual([response.status, (await response.json()).code], [status, code], name);
      assert.equal(response.headers.get("cache-control"), "no-store");
      assert.equal(response.headers.get("x-content-type-options"), "nosniff");
    }
  }
});

test("a market that cannot be read is not kept by the browser", async (t) => {
  const { GET } = await import("../dashboard/frontend/app/api/fantasy/market/route.js");
  const ask = () => GET(new Request("https://site.example/api/fantasy/market?providerId=fpl"));
  clearFantasyCache();
  t.after(clearFantasyCache);
  const read = t.mock.method(globalThis, "fetch", async () => mockJsonResponse({}, 503));
  const failed = await ask();
  assert.deepEqual([failed.status, failed.headers.get("cache-control")], [502, "no-store"]);
  read.mock.mockImplementation(async () => mockJsonResponse({ events: [], teams: [], elements: [] }));
  const kept = await ask();
  assert.deepEqual([kept.status, kept.headers.get("cache-control")], [200, "public, max-age=300, stale-while-revalidate=600"]);
});

test("decimal prices, line numbering and captain tags are not part of player names", () => {
  const pasted = "1. Sam White €5,5M, Joe Smith captain; Jane Green cap 9,5 pts\nCaptain Cook, Sally Brown £4.5";
  assert.deepEqual(parseRosterText(pasted).map((p) => [p.name, p.isCaptain]), [
    ["Sam White", false], ["Joe Smith", true], ["Jane Green", true], ["Captain Cook", false], ["Sally Brown", false],
  ]);
});

test("a full first name distinguishes a Milan player from six Inter namesakes", async () => {
  clearFantasyCache();
  const player = { firstName: "Sam", lastName: "White", name: "Sam White", webName: "White", clubName: "AC Milan" };
  const namesakes = Array.from({ length: 6 }, (_, id) => ({ id: "p_" + id, name: "Joe White", meta: "Inter Milan", outside: false }));
  const deps = { apiOrigin: "https://api.vega.test", fetchImpl: readApi({
    "white milan": namesakes,
    "sam white": [{ id: "p_sam", name: "Sam White", meta: "Milan" }],
  }) };
  const [found] = await matchPlayersToVega([player], "2026/2027", deps);
  assert.equal(found.vegaPlayerId, "p_sam");
  clearFantasyCache();
  deps.fetchImpl = readApi({ "white milan": namesakes });
  const [unresolved] = await matchPlayersToVega([player], "2026/2027", deps);
  assert.equal(unresolved.vegaPlayerId, "");
});

async function fantraxStandings(rows) {
  clearFantasyCache();
  const fetchImpl = async (url) => {
    if (url.includes("getLeagueInfo")) return mockJsonResponse({ leagueName: "Local cup" });
    if (url.includes("getStandings")) return mockJsonResponse(rows, rows ? 200 : 503);
    if (url.includes("getTeamRosters")) return mockJsonResponse({
      rosters: { myteam: { teamName: "Mine", rosterItems: [] }, rival: { teamName: "Rival" } },
    });
    return mockJsonResponse({});
  };
  return syncFantasyTeam({ providerId: "fantrax", teamId: "leagueABC123:myteam", season: "2026/2027" }, { fetchImpl });
}

test("unavailable Fantrax standings cannot confer first place", async () => {
  const missing = await fantraxStandings(null);
  assert.equal(missing.ok, true);
  assert.equal(missing.overallRank, null);
  assert.deepEqual(missing.leagues, []);
});

test("a Fantrax team beyond the standings display limit retains its rank and points", async () => {
  const rows = Array.from({ length: 30 }, (_, i) => ({ teamId: String(i), points: 100 - i }));
  rows.push({ teamId: "myteam", points: 7.9 });
  const team = await fantraxStandings(rows);
  assert.deepEqual([team.overallRank, team.totalPoints, team.totalManagers], [31, 7.9, 31]);
  assert.deepEqual([team.leagues[0].rank, team.leagues[0].totalEntries], [31, 31]);
  assert.equal(team.standings.length, 30);
});

test("Fantrax standings never copy points into the manager name", async () => {
  const team = await fantraxStandings([{ teamId: "myteam", points: 99 }]);
  assert.equal(team.standings[0].managerName, "");
});

function pulseliveWeek({ leagues, fixtures, published = () => true } = {}) {
  clearFantasyCache();
  return { apiOrigin: "https://api.vega.test", fetchImpl: async (url) => {
    if (url.includes("bootstrap-static")) return mockJsonResponse({
      teams: [1, 2, 6].map((id) => ({ id, short_name: "CL" + id })),
      elements: [{ id: 1, team: 1, web_name: "Sam" }], events: [{ id: 2, is_current: true }],
    });
    if (url.includes("fixtures")) return mockJsonResponse(fixtures);
    if (url.includes("/live/")) return mockJsonResponse({ elements: [{ id: 1, stats: { total_points: 5 } }] });
    if (url.includes("/picks/")) {
      if (url.includes("/event/2/") && !published()) return mockJsonResponse(null, 503);
      return mockJsonResponse({ picks: [{ element: 1, position: 1 }],
        entry_history: url.includes("/event/1/") ? { points: 30, rank: 7, total_points: 30, overall_rank: 8 } : {} });
    }
    if (url.includes("/entry/")) return mockJsonResponse({
      id: 12, current_event: 2, summary_event_points: 44, summary_event_rank: 88,
      summary_overall_points: 74, summary_overall_rank: 95, leagues,
    });
    return mockJsonResponse({ players: [], clubs: [] });
  } };
}

const fpl = { providerId: "fpl", teamId: "12", season: "2026/2027" };

test("overall FPL movement survives the limit on displayed mini-leagues", async () => {
  const classic = Array.from({ length: 25 }, (_, id) => ({
    id: id + 1, name: "League " + id, league_type: id < 20 ? "x" : "s", entry_rank: 20,
  }));
  classic.push({ id: 26, name: "Overall", entry_rank: 95, entry_last_rank: 130, rank_count: 1000 });
  const team = await syncFantasyTeam(fpl, pulseliveWeek({ leagues: { classic } }));
  assert.deepEqual([team.leagues.length, team.previousRank, team.totalManagers], [25, 130, 1000]);
});

test("old picks keep the metrics of their own week and leave the current rival cache free to retry", async () => {
  let published = false;
  const deps = pulseliveWeek({ published: () => published });
  const team = await syncFantasyTeam(fpl, deps);
  assert.deepEqual([team.gameweek, team.eventPoints, team.eventRank, team.totalPoints, team.overallRank], [1, 30, 7, 30, 8]);
  const rival = (gameweek) => fetchFantasyRivalSquad({ ...fpl, rivalId: "12", gameweek }, deps);
  for (const week of [1, 2, null]) {
    const row = await rival(week);
    assert.deepEqual([row.gameweek, row.eventPoints, row.totalPoints, row.overallRank], [1, 30, 30, 8]);
  }
  published = true;
  for (const week of [2, null]) {
    const row = await rival(week);
    assert.deepEqual([row.gameweek, row.eventPoints, row.totalPoints], [2, 44, 74]);
  }
});

test("a double gameweek uses one fixture for status, opponent, location and score", async () => {
  const finished = { team_h: 1, team_a: 2, started: true, finished: true, minutes: 90, team_h_score: 2, team_a_score: 0 };
  const upcoming = { team_h: 6, team_a: 1 };
  const live = { ...finished, finished: false, minutes: 54 };
  for (const [fixtures, expected] of [
    [[finished, upcoming], ["upcoming", "CL6", false, "", 0]],
    [[upcoming, live], ["live", "CL2", true, "2–0", 54]],
    [[finished], ["finished", "CL2", true, "2–0", 90]],
  ]) {
    const game = await fetchFantasyLiveGameweek(fpl, pulseliveWeek({ fixtures }));
    const [player] = game.players;
    assert.deepEqual([player.fixtureState, player.opponentShort, player.isHome, player.fixtureScore, player.fixtureMinute], expected);
  }
});

test("the 401st distinct history displaces the oldest cached history", async () => {
  clearFantasyCache();
  let requests = 0;
  const fetchImpl = async () => { requests++; return mockJsonResponse({ current: [] }); };
  const load = (id) => fetchFantasyHistory({ providerId: "fpl", teamId: String(id) }, { fetchImpl });
  for (let id = 1; id <= 401; id++) await load(id);
  await load(2);
  assert.equal(requests, 401);
  await load(1);
  assert.equal(requests, 402);
});

test("the supplier's club survives a player's later national appearance", async () => {
  const player = { firstName: "Miguel", lastName: "Duarte", name: "Miguel Duarte", webName: "Duarte", clubName: "Estrela" };
  for (const available of [true, false]) {
    clearFantasyCache();
    const [matched] = await matchPlayersToVega([player], "2031/2032", {
      apiOrigin: "https://api.test",
      fetchImpl: async (url) => {
        const q = new URL(url).searchParams.get("q").toLowerCase();
        if (q.includes("duarte")) return mockJsonResponse({ clubs: [], players: [{ name: player.name, id: "p_duarte", meta: "Portugal", rank: 0 }] });
        return mockJsonResponse({ players: [], clubs: [
          { id: "t_nation", name: "Portugal" },
          ...(available && q.includes("estrela") ? [{ id: "t_estrela", name: "Estrela FC" }] : []),
        ] });
      },
    });
    assert.equal(matched.vegaPlayerId, "p_duarte");
    assert.equal(matched.vegaTeamId, available ? "t_estrela" : "");
  }
});

test("a country name inside the provider club does not identify that club", async () => {
  clearFantasyCache();
  const player = { firstName: "Joe", lastName: "Blue", name: "Joe Blue", webName: "Blue", clubName: "New England Revolution" };
  const [matched] = await matchPlayersToVega([player], "2031/2032", {
    apiOrigin: "https://api.test",
    fetchImpl: async (url) => {
      const q = new URL(url).searchParams.get("q");
      if (q.includes("blue")) return mockJsonResponse({ players: [{ name: player.name, id: "p_player", meta: "England" }], clubs: [] });
      return mockJsonResponse({ players: [], clubs: [
        { id: "t_england", name: "England" },
        ...(q.includes("revolution") ? [{ id: "t_ne", name: player.clubName }] : []),
      ] });
    },
  });
  assert.equal(matched.vegaTeamId, "t_ne");
});
