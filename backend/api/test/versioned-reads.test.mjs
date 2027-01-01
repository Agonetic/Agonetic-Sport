// The reads validated by the version of what they are made from when they name no
// publication: a league's season (/api/read/league) and a competition's pool matches
// (/api/clubs/europe/matches).
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { context, get, skip } from "./context.mjs";

const league = "/api/read/league?season=2025/2026&league=l_3FJFUl&detail=summary&limit=100";
const pool = "/api/clubs/europe/matches?season=2025/2026&league=l_3FJFUl";
const cup = "/api/clubs/europe/matches?season=2025/2026&league=l_0bfbkO";
const queries = (response) => Number(/desc="(\d+) quer/.exec(response.headers.get("server-timing"))[1]);

let owner;
before(async () => {
  if (skip) return;
  owner = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
});
after(() => owner?.end());

test("the same answer as the publication's, with its version and its own validator", { skip }, async () => {
  for (const [path, ttl] of [[league, 30], [pool, 300]]) {
    const pinned = await get(path + "&generation=7");
    const { response, body } = await get(path);
    assert.equal(response.status, 200, path);
    assert.deepEqual(body.data, pinned.body.data, path);
    assert.match(body.meta.version, /^[a-f0-9]{16}$/);
    assert.equal(pinned.body.meta.version, undefined);
    assert.match(response.headers.get("etag"), /^W\/"versioned-[a-f0-9]{64}"$/);
    assert.match(pinned.response.headers.get("etag"), /^W\/"compact-v2-/);
    // Asked again after 30 s; the publication's answer keeps its own time.
    assert.match(response.headers.get("cache-control"), /s-maxage=30\b/);
    assert.match(pinned.response.headers.get("cache-control"), new RegExp(`s-maxage=${ttl}\\b`));
  }
  assert.deepEqual((await get("/api/dashboard/manifest")).body.capabilities.versionedReads, {
    league: true,
    club: true,
    player: true,
    players: true,
    europeMatches: true,
    home: true,
    "home-local": true,
    clubs: true,
  });
});

test("whoever holds the answer is told it is unchanged in one statement", { skip }, async () => {
  for (const path of [league, pool]) {
    const etag = (await get(path)).response.headers.get("etag");
    const again = await get(path, { "if-none-match": etag });
    assert.equal(again.response.status, 304, path);
    assert.equal(queries(again.response), 1);
    assert.equal(again.response.headers.get("etag"), etag);
  }
  // Another page or another filter of the same league is another answer.
  const etag = (await get(league)).response.headers.get("etag");
  assert.equal((await get(league + "&played=1", { "if-none-match": etag })).response.status, 200);
});

test("the pages after the first are fenced by the version", { skip }, async () => {
  const paged = "/api/read/league?season=2025/2026&league=l_3FJFUl&detail=summary&limit=2";
  const first = (await get(paged)).body;
  assert.ok(first.pagination.pages > 1);
  const second = await get(paged + "&page=2&v=" + first.meta.version);
  assert.equal(second.response.status, 200);
  assert.equal(second.body.meta.version, first.meta.version);
  for (const path of [paged + "&page=2", pool]) {
    const stale = await get(path + "&v=" + "0".repeat(16));
    assert.equal(stale.response.status, 409, path);
    assert.equal(stale.body.error.code, "PUBLICATION_CHANGED");
    assert.equal((await get(path + "&v=xyz")).response.status, 400);
    assert.equal((await get(path + "&generation=7&v=" + first.meta.version)).response.status, 400);
  }
  // The pool's head carries the power ranking: it has no version to name.
  assert.equal((await get("/api/clubs/europe?season=2025/2026&v=" + first.meta.version)).response.status, 400);
});

test("the version changes with the scope's editions and with the day, not with a publication", { skip }, async () => {
  const versions = async () => Promise.all([league, pool, cup].map(async (path) => (await get(path)).body.meta.version));
  const start = await versions();
  // A version names a form and its editions: the league's is not its pool matches'.
  assert.notEqual(start[0], start[1]);
  // A publication that touches nothing of the scope.
  await owner.query("INSERT INTO ops.resource_versions(resource_kind,resource_id) VALUES ('home',1) ON CONFLICT(resource_kind,resource_id) DO UPDATE SET version=ops.resource_versions.version+1");
  await owner.query("UPDATE ops.publication SET generation=generation+1");
  try {
    assert.deepEqual(await versions(), start);
    // The publication's own answer changed its validator; this one did not.
    assert.equal((await get(league + "&generation=7")).response.status, 409);
  } finally {
    await owner.query("UPDATE ops.publication SET generation=generation-1");
  }
  // A match of the league written: the league, its pool matches, and a cup's (the pool's clubs are the leagues').
  const { rows: [edition] } = await owner.query("SELECT competition_season_id AS id FROM api.edition_keys WHERE season='2025/2026' AND league_id='l_3FJFUl'");
  await owner.query(
    "INSERT INTO ops.resource_versions(resource_kind,resource_id) VALUES ('competition_season',$1) ON CONFLICT(resource_kind,resource_id) DO UPDATE SET version=ops.resource_versions.version+1",
    [edition.id],
  );
  const written = await versions();
  for (let i = 0; i < 3; i++) assert.notEqual(written[i], start[i]);
  // The edition's published counts (a collection the version missed).
  await owner.query("UPDATE agg.editions SET collected_count=collected_count+1 WHERE competition_season_id=$1", [edition.id]);
  const counted = await versions();
  for (let i = 0; i < 3; i++) assert.notEqual(counted[i], written[i]);
  await owner.query("UPDATE agg.editions SET collected_count=collected_count-1 WHERE competition_season_id=$1", [edition.id]);
  // The next day.
  const saved = context.now;
  try {
    context.now += 86_400_000;
    const next = await versions();
    for (let i = 0; i < 3; i++) assert.notEqual(next[i], written[i]);
  } finally {
    context.now = saved;
  }
});

test("the club list follows the Elo run its power comes from", { skip }, async () => {
  const clubs = "/api/read/clubs?season=2025/2026&leagues=all";
  const europe = "/api/clubs/europe";
  const paths = [clubs, clubs + "&generation=7", ...["", "/summary"].flatMap(suffix =>
    ["", "&generation=7"].map(pin => europe + suffix + "?season=2025/2026" + pin))];
  const held = await Promise.all(paths.map(url => get(url)));
  const headers = i => ({ "if-none-match": held[i].response.headers.get("etag") });
  for (const [i, url] of paths.entries())
    assert.equal((await get(url, headers(i))).response.status, 304, url);
  // A new run (power.refresh_elo), without a match written.
  const { rows: before } = await owner.query("SELECT id FROM agg.power_runs WHERE kind='elo' AND status='published'");
  const { rows: ranked } = await owner.query("SELECT season_id,team_id,elo,run_id FROM agg.team_power");
  await owner.query("UPDATE agg.power_runs SET status='superseded' WHERE kind='elo'");
  const { rows: [run] } = await owner.query("INSERT INTO agg.power_runs(kind,method_version,status,finished_at) VALUES ('elo','test','published',now()) RETURNING id");
  await owner.query("UPDATE agg.team_power SET elo=elo+10,run_id=$1", [run.id]);
  try {
    const next = await Promise.all(paths.map((url, i) => get(url, headers(i))));
    assert.deepEqual(paths.filter((_, i) => next[i].response.status !== 200), []);
    for (const [i, url] of paths.entries()) {
      const elo = data => url.startsWith(clubs) ? data.clubs[0].power.elo : data.levels.t_aaaaa1;
      assert.ok(Math.abs(elo(next[i].body.data) - elo(held[i].body.data) - 10) < 0.001, url);
      if (held[i].body.meta.version) assert.notEqual(next[i].body.meta.version, held[i].body.meta.version, url);
      const tag = next[i].response.headers.get("etag");
      assert.notEqual(tag, headers(i)["if-none-match"], url);
      assert.equal((await get(url, { "if-none-match": tag })).response.status, 304, url);
    }
  } finally {
    for (const r of ranked) await owner.query("UPDATE agg.team_power SET elo=$3,run_id=$4 WHERE season_id=$1 AND team_id=$2", [r.season_id, r.team_id, r.elo, r.run_id]);
    await owner.query("DELETE FROM agg.power_runs WHERE id=$1", [run.id]);
    await owner.query("UPDATE agg.power_runs SET status='published' WHERE id=ANY($1)", [before.map((r) => r.id)]);
  }
});

const club = "/api/read/club?season=2025/2026&leagues=all&team=t_aaaaa1";
const player = "/api/read/player?season=2025/2026&leagues=all&player=p_aaaab1";
const OWN = [club + "&detail=summary&limit=100", club + "&include=shots", club + "&include=appearances", player + "&detail=summary&limit=100", player];

test("a club's and a player's own reads: the publication's answer, validated by their own editions", { skip }, async () => {
  for (const path of OWN) {
    const pinned = await get(path + "&generation=7");
    const { response, body } = await get(path);
    assert.equal(response.status, 200, path);
    assert.deepEqual(body.data, pinned.body.data, path);
    assert.deepEqual(body.pagination, pinned.body.pagination, path);
    assert.match(body.meta.version, /^[a-f0-9]{16}$/);
    assert.match(response.headers.get("etag"), /^W\/"versioned-[a-f0-9]{64}"$/);
    // Unchanged for whoever holds it: the version alone (actor ids cached for 60 s per #142).
    const again = await get(path, { "if-none-match": response.headers.get("etag") });
    assert.equal(again.response.status, 304, path);
    assert.equal(queries(again.response), 1);
  }
  // The pages after the first name the version the first gave.
  const first = (await get(club + "&include=appearances&limit=2")).body;
  assert.ok(first.pagination.pages > 1);
  assert.equal((await get(club + "&include=appearances&limit=2&page=2&v=" + first.meta.version)).response.status, 200);
  assert.equal((await get(club + "&include=appearances&limit=2&page=2&v=" + "0".repeat(16))).response.status, 409);
  assert.equal((await get(club + "&generation=7&v=" + first.meta.version)).response.status, 400);
  // An actor the base does not know: an empty answer, and a version all the same.
  const nobody = await get("/api/read/club?season=2025/2026&leagues=all&team=t_zzzzzz");
  assert.equal(nobody.response.status, 200);
  assert.match(nobody.body.meta.version, /^[a-f0-9]{16}$/);
});

test("an actor's version follows the editions of his own matches, no other", { skip }, async () => {
  const versions = async () => Promise.all(OWN.map(async (path) => (await get(path)).body.meta.version));
  const bump = (id) =>
    owner.query(
      "INSERT INTO ops.resource_versions(resource_kind,resource_id) VALUES ('competition_season',$1) ON CONFLICT(resource_kind,resource_id) DO UPDATE SET version=ops.resource_versions.version+1",
      [id],
    );
  const start = await versions();
  // A club's and a player's reads are two forms.
  assert.notEqual(start[0], start[3]);
  // An edition none of his matches is in, and the actor's own version (it advances with every season's match).
  const { rows: [edition] } = await owner.query("SELECT competition_season_id AS id FROM api.edition_keys WHERE season='2025/2026' AND league_id='l_3FJFUl'");
  const { rows: [other] } = await owner.query("SELECT max(id)+1000 AS id FROM core.competition_seasons");
  await bump(other.id);
  for (const [kind, id] of [["team", "t_aaaaa1"], ["player", "p_aaaab1"]])
    await owner.query(
      `INSERT INTO ops.resource_versions(resource_kind,resource_id) VALUES ('${kind}',api.internal_id('${kind}',$1)) ON CONFLICT(resource_kind,resource_id) DO UPDATE SET version=ops.resource_versions.version+1`,
      [id],
    );
  assert.deepEqual(await versions(), start);
  // A match of his league written.
  await bump(edition.id);
  const written = await versions();
  for (let i = 0; i < OWN.length; i++) assert.notEqual(written[i], start[i], OWN[i]);
  await owner.query("DELETE FROM ops.resource_versions WHERE resource_kind='competition_season' AND resource_id=$1", [other.id]);
});

// GH139 (FAILURE_MODES_OPTIMISATIONS.md, written before the change): forecast.refresh rewrites agg.match_forecasts without
// an edition's version or a publication. m_aaaaa6, t_aaaaa2 at home to t_aaaaa3, is the seed's match to come.
test("GH139-b–e: a club's validators follow its matches to come's forecasts, no other", { skip }, async () => {
  const M6 = "match_id=api.internal_id('match','m_aaaaa6')";
  const sides = ["t_aaaaa2", "t_aaaaa3"].map((team) => `/api/read/club?season=2025/2026&leagues=all&team=${team}`);
  const paths = [...sides, sides[0] + "&generation=7"];
  const read = async (path, headers) => {
    const { response, body } = await get(path, headers);
    return { status: response.status, etag: response.headers.get("etag"), version: body?.meta.version,
      forecast: body?.data.fixtures.find((f) => f.id === "m_aaaaa6")?.forecast };
  };
  const others = async () => Promise.all([club, league, player].map(async (path) => (await get(path)).body.meta.version));
  const start = await Promise.all(paths.map((path) => read(path))), kept = await others();
  assert.deepEqual(start.map((r) => r.forecast), Array(3).fill({ home: 0.5123, draw: 0.2501, away: 0.2376 }));
  // GH139-d: nothing changed: a 304, in one statement for the versioned reads (actor ids cached per #142).
  for (const [i, path] of paths.entries()) {
    const again = await get(path, { "if-none-match": start[i].etag });
    assert.equal(again.response.status, 304, path);
    if (i < 2) assert.equal(queries(again.response), 1, path);
  }
  await owner.query(`CREATE TEMP TABLE gh139 AS SELECT * FROM agg.match_forecasts WHERE ${M6}`);
  try {
    let held = start;
    // GH139-c and e: only the forecast changed, then (GH139-b) deleted: null, never left out.
    for (const [change, want] of [
      [`UPDATE agg.match_forecasts SET home_win=0.6,draw=0.25,away_win=0.15 WHERE ${M6}`, { home: 0.6, draw: 0.25, away: 0.15 }],
      [`DELETE FROM agg.match_forecasts WHERE ${M6}`, null],
    ]) {
      await owner.query(change);
      const now = await Promise.all(paths.map((path, i) => read(path, { "if-none-match": held[i].etag })));
      for (const [i, path] of paths.entries()) {
        assert.equal(now[i].status, 200, `${path}: the tag held before ${change}`);
        assert.deepEqual(now[i].forecast, want, path);
        if (i === 2) continue;
        assert.notEqual(now[i].version, held[i].version, path);
        assert.equal((await get(`${path}&limit=1&page=2&v=${held[i].version}`)).response.status, 409, path);
      }
      assert.deepEqual(await others(), kept, "t_aaaaa1, the league and the player");
      held = now;
    }
    assert.equal((await get(sides[0] + "&generation=6")).response.status, 409);
  } finally {
    await owner.query(`DELETE FROM agg.match_forecasts WHERE ${M6}`);
    await owner.query("INSERT INTO agg.match_forecasts SELECT * FROM gh139");
    await owner.query("DROP TABLE gh139");
  }
  // The same forecast again: the same versions.
  assert.deepEqual((await Promise.all(sides.map((path) => read(path)))).map((r) => r.version), start.slice(0, 2).map((r) => r.version));
});

// FAILURE_MODES_REDONE.md, WR-35g: the rates found with the line-ups are written without a version either.
test("WR-35g: a club's validators follow the rates its next match's line-ups give", { skip }, async () => {
  const M6 = "match_id=api.internal_id('match','m_aaaaa6')";
  const paths = ["t_aaaaa2", "t_aaaaa3"].map((team) => `/api/read/club?season=2025/2026&leagues=all&team=${team}`);
  const read = async (path, headers) => {
    const { response, body } = await get(path, headers);
    return { status: response.status, etag: response.headers.get("etag"), rates: body?.data.fixtures.find((f) => f.id === "m_aaaaa6")?.rates };
  };
  await owner.query(`CREATE TEMP TABLE wr35g AS SELECT * FROM agg.match_lineup_forecasts WHERE ${M6}`);
  try {
    await owner.query(`DELETE FROM agg.match_lineup_forecasts WHERE ${M6}`);
    let held = await Promise.all(paths.map((path) => read(path)));
    for (const [home, away] of [[1.7, 0.92], [1.45, 1.05]]) {
      await owner.query(
        `INSERT INTO agg.match_lineup_forecasts(match_id,season_id,home_win,draw,away_win,home_goals,away_goals,likely_home,likely_away,
           home_elo,away_elo,home_deviation,away_deviation,elo_per_unit)
         SELECT id,season_id,0.5,0.25,0.25,$1,$2,1,1,1700,1600,0.1,0.1,40 FROM core.matches WHERE id=api.internal_id('match','m_aaaaa6')
         ON CONFLICT(match_id) DO UPDATE SET home_goals=EXCLUDED.home_goals,away_goals=EXCLUDED.away_goals`, [home, away]);
      const now = await Promise.all(paths.map((path, i) => read(path, { "if-none-match": held[i].etag })));
      for (const [i, path] of paths.entries()) {
        assert.equal(now[i].status, 200, `${path}: the tag held before the line-ups`);
        assert.deepEqual(now[i].rates, { home, away }, path);
        assert.equal((await get(path, { "if-none-match": now[i].etag })).response.status, 304, path);
      }
      held = now;
    }
  } finally {
    await owner.query(`DELETE FROM agg.match_lineup_forecasts WHERE ${M6}`);
    await owner.query("INSERT INTO agg.match_lineup_forecasts SELECT * FROM wr35g");
    await owner.query("DROP TABLE wr35g");
  }
});

test("club validators cover the forecast actually shown before play, live and during a suspension", { skip }, async () => {
  const match = "api.internal_id('match','m_aaaaa6')";
  const where = " WHERE match_id=" + match;
  const club = "/api/read/club?season=2025/2026&leagues=all&team=";
  const paths = ["t_aaaaa2", "t_aaaaa3"].flatMap((t) => [club + t, club + t + "&generation=7"]);
  const controls = [club + "t_aaaaa1", paths[0] + "&played=1"];
  async function ask(path, etag) {
    const { response, body } = await get(path, etag ? { "if-none-match": etag } : {});
    const fixture = body?.data.fixtures.find((f) => f.id === "m_aaaaa6");
    return { status: response.status, tag: response.headers.get("etag"), rates: fixture?.rates, forecast: fixture?.forecast };
  }
  async function changed(sql) {
    const saved = await Promise.all([...paths, ...controls].map(async (path) => {
      const first = await ask(path);
      assert.equal(first.status, 200, path);
      assert.ok(first.tag);
      assert.equal((await ask(path, first.tag)).status, 304, path);
      return first;
    }));
    assert.equal((await owner.query(sql + where)).rowCount, 1);
    for (const [i, path] of [...paths, ...controls].entries()) {
      const { tag, rates, forecast } = saved[i];
      const fresh = await ask(path);
      const next = await ask(path, tag);
      if (controls.includes(path)) {
        assert.equal(next.status, 304, path);
      } else {
        assert.deepEqual(fresh.forecast, forecast);
        assert.notDeepEqual(fresh.rates, rates);
        assert.equal(next.status, 200, sql + " " + path);
        assert.deepEqual(next.rates, fresh.rates);
        assert.equal((await ask(path, next.tag)).status, 304, path);
      }
    }
  }

  const tables = ["match_forecasts", "match_lineup_forecasts", "match_forecast_log"];
  for (const table of tables) await owner.query("CREATE TEMP TABLE saved_" + table + " AS SELECT * FROM agg." + table + where);
  try {
    await owner.query("UPDATE core.matches SET status='in_play' WHERE id=" + match);
    await changed("UPDATE agg.match_lineup_forecasts SET home_goals=1.28,away_goals=.82");
    await owner.query("UPDATE core.matches SET status='suspended' WHERE id=" + match);
    await changed("UPDATE agg.match_lineup_forecasts SET home_goals=1.45,away_goals=1.05");
    await owner.query("DELETE FROM agg.match_forecasts" + where);
    await owner.query("DELETE FROM agg.match_forecast_log" + where);
    await changed("UPDATE agg.match_lineup_forecasts SET home_goals=1.7,away_goals=.92");
    await owner.query("DELETE FROM agg.match_lineup_forecasts" + where);
    await owner.query("INSERT INTO agg.match_forecast_log(match_id,season_id,home_win,draw,away_win,home_goals,away_goals,rho," +
      "home_elo,away_elo,home_form,away_form,model_version,kickoff_at,first_computed_at,computed_at) " +
      "SELECT id,season_id,.5,.3,.2,1.411,.7,0,1500,1500,0,0,'log',now()+interval '1 hour',now(),now() FROM core.matches WHERE id=" + match);
    await changed("UPDATE agg.match_forecast_log SET home_goals=1.02,away_goals=.45");
    await owner.query("UPDATE core.matches SET status='not_started' WHERE id=" + match);
    await owner.query("INSERT INTO agg.match_forecasts SELECT * FROM saved_match_forecasts");
    await changed("UPDATE agg.match_forecasts SET home_goals=1.416,away_goals=1.416");
  } finally {
    await owner.query("UPDATE core.matches SET status='not_started' WHERE id=" + match);
    for (const table of tables) {
      await owner.query("DELETE FROM agg." + table + where);
      await owner.query("INSERT INTO agg." + table + " SELECT * FROM saved_" + table);
      await owner.query("DROP TABLE saved_" + table);
    }
  }
});

test("a new player score reaches the pinned directory and both kinds of club page", { skip }, async () => {
  const directory = "/api/read/players?depth=full&season=2025/2026&leagues=all&generation=7";
  const appearances = club + "&include=appearances&generation=7";
  const paths = [directory, appearances, appearances + "&played=1"];
  const score = data => data.players ? data.players.find(p => p.id === "p_aaaab1").power.score : data.playerScores.p_aaaab1;
  const before = await Promise.all(paths.map(url => get(url)));
  const held = i => ({ "if-none-match": before[i].response.headers.get("etag") });
  for (const [i, url] of paths.entries()) {
    assert.equal(score(before[i].body.data), 79.7, url);
    assert.equal((await get(url, held(i))).response.status, 304, url);
  }

  const { rows: [old] } = await owner.query("UPDATE agg.level_runs SET status='superseded' WHERE season_id=2025 AND status='published' RETURNING id");
  const { rows: [run] } = await owner.query(`INSERT INTO agg.level_runs(season_id,version,status,finished_at,players,settings)
    VALUES (2025,'level-test','published',now(),3,'{}') RETURNING id`);
  try {
    await owner.query("UPDATE agg.player_level SET run_id=$1,score=score+4 WHERE season_id=2025", [run.id]);
    const current = await Promise.all(paths.map((url, i) => get(url, held(i))));
    assert.deepEqual(paths.filter((_, i) => current[i].response.status !== 200), []);
    for (const [i, url] of paths.entries()) {
      assert.equal(score(current[i].body.data), 83.7, url);
      assert.equal(current[i].body.meta.generation, "7");
      const tag = current[i].response.headers.get("etag");
      assert.notEqual(tag, held(i)["if-none-match"], url);
      assert.equal((await get(url, { "if-none-match": tag })).response.status, 304, url);
      assert.equal((await get(url.replace("generation=7", "generation=6"), held(i))).response.status, 409);
    }
  } finally {
    await owner.query("UPDATE agg.player_level SET run_id=$1,score=score-4 WHERE run_id=$2", [old.id, run.id]);
    await owner.query("DELETE FROM agg.level_runs WHERE id=$1", [run.id]);
    await owner.query("UPDATE agg.level_runs SET status='published' WHERE id=$1", [old.id]);
  }
});
