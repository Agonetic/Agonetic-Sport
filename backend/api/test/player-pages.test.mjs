// The players' pages kept ready (agg.player_pages, migration 316; docs/audits/2026-12-30/FAILURE_MODES_PLAYER_PAGE.md): a kept
// page holds what the seven addresses answer, in one statement, served while nothing it is made from has moved. When the worker
// asks, and what a failure costs: backend/tests/test_player_pages.py.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import pg from "pg";
import { createHandler } from "../src/handler.mjs";
import { createPlayerPageRoute, PLAYER_PAGE_FORM, playerPageMore, playerPageParts } from "../src/routes/player-page.mjs";
import { levelOfRead } from "../../../dashboard/shared/plan-access.js";
import { context, skip } from "./context.mjs";

const KEY = "clé de test",
  SEASON = "2025/2026",
  YEAR = 2025;
const BACKEND = fileURLToPath(new URL("../..", import.meta.url));

async function asOwner(run) {
  const client = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await client.connect();
  try {
    return await run(client);
  } finally {
    await client.end();
  }
}
const sql = (text, values) => asOwner(async (client) => (await client.query(text, values)).rows);
/** Lines of Python run as the calculator's role, `given` read from the test; `out` is what they give back. */
function worker(lines, given = null) {
  const script = `
import json, sys
sys.path[:0] = [sys.argv[1]]
from vega import player_pages as pages
from vega.store import connect_local
db = connect_local(sys.argv[2])
db.autocommit = True
db.execute("SET ROLE vega_calc")
given = json.load(sys.stdin)
${lines}
print(json.dumps(out))
`;
  const done = spawnSync("python3", ["-c", script, BACKEND, process.env.VEGA_V2_API_NODE_TEST_DSN], { encoding: "utf8", input: JSON.stringify(given) });
  assert.equal(done.status, 0, done.stderr);
  return JSON.parse(done.stdout);
}
/** What the worker does of the API's answer: the player's marks first, then the row. */
const keep = (ident, answer) => worker(`out = pages.write(db, ${YEAR}, given[0], pages.mark(db, ${YEAR}, given[0]), given[1])`, [ident, answer]);
const clear = () => sql("TRUNCATE agg.player_pages, agg.player_pages_moved, agg.kept_turns");
/** What the worker does in turns: whose page moved, and that all were compared. */
const compared = (ids) => worker(`pages.turned(db, pages.compare(db, ${YEAR}, given)); out = None`, ids);

function counted({ now = () => context.now, refuse = () => null } = {}) {
  const statements = [],
    lines = [];
  const handle = createHandler({
    read: async (text, ...rest) => {
      statements.push(text);
      const error = refuse(text);
      if (error) throw error;
      return context.reader.read(text, ...rest);
    },
    clock: now, opsKey: KEY, mediaBase: "https://media.test/", log: (line) => lines.push(JSON.parse(line)),
  });
  return async (path, headers = {}, method = "GET") => {
    statements.length = lines.length = 0;
    const response = await handle(new Request("https://api.test" + path, { headers, method }));
    return {
      status: response.status, etag: response.headers.get("etag"), cache: response.headers.get("cache-control"),
      text: await response.text(), statements: [...statements], line: lines.at(-1),
    };
  };
}
const players = () => sql("SELECT id AS ident, api.public_id('player', id) AS id FROM core.players WHERE merged_into IS NULL ORDER BY id");
const query = `season=${encodeURIComponent(SEASON)}`;
const pageOf = ({ id }) => `/api/players/${id}/page?${query}`;
const opsOf = ({ id }) => `/api/ops/player-pages/${id}?${query}`;
/** The page read for the worker. */
async function toKeep(player, options) {
  const answer = await counted(options)(opsOf(player), { "x-vega-ops-key": KEY });
  assert.equal(answer.status, 200, answer.text);
  return JSON.parse(answer.text);
}
const NONE = { data: { parts: {} } };
/** A season and its competitions: a club, his nation (more minutes), a match under way; one season before with his nation. */
const NATION = "l_1XLtP0", BEFORE = "2024/2025";
const KNOWN = [
  {
    fixtures: ["m_a", "m_b", "m_c"].map((id) => ({ id, status: "finished" })).concat({ id: "m_d", status: "in_play" }),
    appearances: [["m_a", "t_club01", 90, "l_4WFCIZ"], ["m_b", "t_nation", 120, NATION], ["m_c", "t_nation", 90, NATION], ["m_d", "t_club02", 100, "l_4WFCIZ"]]
      .map(([matchId, teamId, minutes, leagueId]) => ({ matchId, teamId, minutes, leagueId })),
  },
  { routes: { p_abc123: { [SEASON]: [NATION, "l_4WFCIZ"], [BEFORE]: ["l_4WFCIZ", NATION], "2023/2024": ["l_4WFCIZ"] } } },
];
const CLUB = `/api/read/club?leagues=all&limit=100&page=1&season=2025%2F2026&team=t_club01`;
const CAPS = `/api/read/player?detail=summary&leagues=l_1XLtP0%2Cl_4WFCIZ&limit=100&page=1&player=p_abc123&season=2024%2F2025`;

test("PK-1 behind the status page's key alone, never cached; a season is asked for, and nothing else", { skip }, async () => {
  const [player] = await players(),
    ask = counted();
  for (const headers of [{}, { "x-vega-ops-key": "autre" }]) {
    const refused = await ask(opsOf(player), headers);
    assert.deepEqual([refused.status, refused.statements.length], [401, 0]);
  }
  assert.equal((await context.handle(new Request("https://api.test" + opsOf(player), { headers: { "x-vega-ops-key": KEY } }))).status, 404, "no key configured, no route");
  assert.match((await ask(opsOf(player), { "x-vega-ops-key": KEY })).cache, /no-store/);
  for (const path of [`/api/players/${player.id}/page`, `/api/players/${player.id}/page?season=2025`, `${pageOf(player)}&depth=full`, `${pageOf(player)}&first=2`])
    assert.deepEqual([(await ask(path)).status, (await ask(path)).statements.length], [400, 0], path);
  assert.equal((await ask(`/api/players/12/page?${query}`)).status, 404);
  const { capabilities } = JSON.parse((await ask("/api/dashboard/manifest")).text);
  assert.equal(capabilities.playerPage, true);
});

test("PK-2 no part is one that a plan reserves", () => {
  const parts = playerPageParts("p_abc123", SEASON);
  assert.equal(new Set(parts).size, 7);
  const more = playerPageMore("p_abc123", SEASON, ...KNOWN);
  assert.equal(more.length, 2);
  for (const address of [...parts, ...more]) assert.equal(levelOfRead(address), 0, address);
});

test("PK-3 a kept page holds what each address answers, in one statement when the worker compared it, without its body on a 304", { skip }, async () => {
  await clear();
  const ask = counted();
  let clubs = 0;
  /** The season's matches name the publication they were read under: the site takes its own (compact-reads.js, `versioned`). */
  const unnamed = (body) => {
    if (body.meta) for (const name of ["generation", "publishedAt"]) delete body.meta[name];
    if (body.pagination) delete body.pagination.generation;
    return body;
  };
  for (const player of await players()) {
    const none = await ask(pageOf(player));
    assert.deepEqual([none.status, JSON.parse(none.text), none.statements.length, none.line.kept, none.etag], [200, NONE, 1, undefined, null]);
    assert.match(none.cache, /s-maxage=30\b/);
    assert.equal(keep(player.ident, await toKeep(player)), true);
    await sql("UPDATE ops.publication SET generation=generation+1, published_at=now()");
    await sql("TRUNCATE agg.kept_turns");
    const alone = await ask(pageOf(player));
    assert.deepEqual([alone.statements.length, alone.line.kept], [2, "kept"], "nobody compared it: this read does");
    compared([player.ident]);
    const kept = await ask(pageOf(player));
    assert.deepEqual([kept.text, kept.etag], [alone.text, alone.etag]);
    assert.ok(!kept.statements[0].includes("api.player_pages "), "nothing is compared here");
    assert.deepEqual([kept.status, kept.statements.length, kept.line.kept], [200, 1, "kept"]);
    assert.match(kept.cache, /max-age=0, s-maxage=30\b/);
    const { parts } = JSON.parse(kept.text).data;
    const listed = playerPageParts(player.id, SEASON), body = (address) => parts[address].body;
    assert.deepEqual(Object.keys(parts), [...listed, ...playerPageMore(player.id, SEASON, body(listed[0]).data, body(listed[1]))]);
    clubs += Object.keys(parts).length - listed.length;
    const first = await ask(`${pageOf(player)}&first=1`);
    assert.deepEqual([first.statements.length, first.line.kept, first.etag], [1, "kept", kept.etag]);
    assert.deepEqual(JSON.parse(first.text), { data: { parts: Object.fromEntries(listed.map((address) => [address, parts[address]])) } }, "for the HTML: without the club's calendar");
    for (const [address, part] of Object.entries(parts)) {
      const own = await ask(address);
      assert.equal(part.status, own.status, address);
      assert.deepEqual(unnamed(part.body), unnamed(JSON.parse(own.text)), address);
    }
    const again = await ask(pageOf(player), { "if-none-match": `"autre", ${kept.etag}` });
    assert.deepEqual([again.status, again.text, again.etag, again.statements.length], [304, "", kept.etag, 1]);
    assert.equal((await ask(pageOf({ id: player.id }).replace("2025%2F2026", "2024%2F2025"))).line.kept, undefined, "another season");
  }
  assert.ok(clubs > 0, "a player of the seeds has a club");
});

test("PK-4 whatever the page is made from moves: it is made again, and given in the meantime only if the worker knows, half an hour at most", { skip }, async () => {
  const [{ ident, id }] = await sql(`SELECT p.id AS ident, api.public_id('player', p.id) AS id FROM core.players p
    WHERE EXISTS (SELECT 1 FROM agg.player_level l WHERE l.player_id=p.id AND l.season_id=${YEAR})
      AND EXISTS (SELECT 1 FROM agg.player_match_grades g WHERE g.player_id=p.id AND g.season_id=${YEAR}) ORDER BY p.id LIMIT 1`);
  const player = { ident, id };
  const [{ match }] = await sql(`SELECT match_id AS match FROM core.player_match_stats WHERE player_id=$1 AND season_id=${YEAR} ORDER BY match_id LIMIT 1`, [ident]);
  // What the reads of his absences and values need to be known.
  const [{ asset }] = await sql("INSERT INTO core.assets(kind, source_url) VALUES ('photo', 'https://cdn.pitchapi.dev/images/players/avant.webp') RETURNING id AS asset");
  await sql("UPDATE core.players SET photo_asset_id=$2 WHERE id=$1", [ident, asset]);
  await sql(`INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('player','transfermarkt','990001',$1,true)`, [ident]);
  const kept = async () => (await counted()(pageOf(player))).line.kept === "kept";
  const here = `season_id=${YEAR} AND player_id=$1`, COMING = "status='not_started' AND kickoff_at BETWEEN '2026-05-30T19:00:00Z' AND '2026-05-30T20:00:00Z'";
  const [level] = await sql(`SELECT * FROM agg.player_level_positions WHERE ${here} LIMIT 1`, [ident]);
  assert.ok(level, "a player with a level by position among the seeds");
  for (const [change, values = [ident]] of [
    ["UPDATE core.players SET name=name||' II' WHERE id=$1"],
    ["UPDATE core.players SET shirt_number=coalesce(shirt_number,0)+1 WHERE id=$1"],
    ["UPDATE core.assets SET source_url=source_url||'?2' WHERE id=$1", [asset]],
    ["INSERT INTO core.player_market_values(player_id, valued_at, value_eur, source, as_of) VALUES ($1,'2025-08-01',1000000,'transfermarkt','2025-08-01')"],
    ["UPDATE core.player_market_values SET value_eur=2000000 WHERE player_id=$1"],
    ["INSERT INTO ops.transfermarkt_reads(kind, provider_key, priority, next_due_at, read_at) VALUES ('injuries','990001',1,now(),now())", []],
    ["INSERT INTO core.player_injuries(player_id, kind, label, start_date, source, as_of) VALUES ($1,'injury','Entorse','2025-08-20','transfermarkt','2025-08-21')"],
    ["UPDATE core.player_injuries SET end_date='2025-09-01' WHERE player_id=$1"],
    ["INSERT INTO core.player_suspensions(player_id, label, start_date, source, as_of) VALUES ($1,'Carton rouge','2025-08-20','transfermarkt','2025-08-21')"],
    ["UPDATE core.players SET honours_revision=coalesce(honours_revision,0)+1, honours_fetched_at=now(), honours_source_url=coalesce(honours_source_url,'https://www.wikidata.org/wiki/Q1') WHERE id=$1"],
    [`UPDATE agg.player_level SET rank=rank+1000 WHERE ${here}`],
    [`UPDATE agg.player_level_positions SET share=share/2 WHERE ${here}`],
    [`UPDATE agg.breakout_runs SET computed_at=computed_at+interval '1 day' WHERE season_id=${YEAR}`, []],
    [`UPDATE agg.player_match_grades SET z=z+0.01 WHERE ${here} AND match_id=$2`, [ident, match]],
    ["UPDATE core.matches SET revision=revision+1 WHERE id=$1", [match]],
    // Which of the match's blanks are zeros.
    [`INSERT INTO agg.match_zeros SELECT (jsonb_populate_record(NULL::agg.match_zeros, (SELECT jsonb_object_agg(attname, true) FROM pg_attribute
      WHERE attrelid='agg.match_zeros'::regclass AND atttypid='boolean'::regtype AND NOT attisdropped)
      || jsonb_build_object('season_id', m.season_id, 'match_id', m.id, 'competition_season_id', m.competition_season_id))).* FROM core.matches m WHERE m.id=$1`, [match]],
    ["INSERT INTO ops.resource_versions(resource_kind, resource_id) VALUES ('match', $1) ON CONFLICT (resource_kind, resource_id) DO UPDATE SET version=ops.resource_versions.version+1", [match]],
    ["INSERT INTO ops.resource_versions(resource_kind, resource_id) VALUES ('player', $1) ON CONFLICT (resource_kind, resource_id) DO UPDATE SET version=ops.resource_versions.version+1"],
    // His club's, that he does not play: one to come is fixed, moved, then given its data.
    [`INSERT INTO core.matches(competition_season_id, season_id, status, source, home_team_id, away_team_id, kickoff_at)
      SELECT m.competition_season_id, m.season_id, 'not_started', m.source, a.team_id, CASE a.team_id WHEN m.home_team_id THEN m.away_team_id ELSE m.home_team_id END, '2026-05-30T19:00:00Z'
      FROM core.player_match_stats a JOIN core.matches m ON m.id=a.match_id WHERE a.player_id=$1 AND m.id=$2`, [ident, match]],
    [`UPDATE core.matches SET kickoff_at=kickoff_at+interval '1 hour', revision=revision+1 WHERE ${COMING}`, []],
    [`INSERT INTO ops.resource_versions(resource_kind, resource_id) SELECT 'match', id FROM core.matches WHERE ${COMING}`, []],
    [`DELETE FROM core.player_match_stats WHERE ${here} AND match_id=$2`, [ident, match]],
    ["UPDATE agg.player_pages SET form='1' WHERE player_id=$1"],
  ]) {
    await clear();
    keep(ident, await toKeep(player));
    compared([ident]);
    assert.equal(await kept(), true, `before: ${change}`);
    const [{ n }] = await sql(`WITH u AS (${change} RETURNING 1) SELECT count(*)::int AS n FROM u`, values);
    assert.ok(n > 0, `nothing changed: ${change}`);
    // The worker compares: the page is due, and still given while it is made again.
    compared([ident]);
    assert.deepEqual(worker(`out = pages.due(db, ${YEAR}, "${PLAYER_PAGE_FORM}", given)`, [ident]), [ident], `due: ${change}`);
    const form = change.includes("form='1'");
    assert.equal(await kept(), !form, `given while it is made again: ${change}`);
    if (form) continue;
    await sql("UPDATE agg.player_pages_moved SET moved_at=moved_at-interval '29 minutes'");
    assert.equal(await kept(), true, `half an hour: ${change}`);
    await sql("UPDATE agg.player_pages_moved SET moved_at=moved_at-interval '2 minutes'");
    assert.equal(await kept(), false, `no longer: ${change}`);
  }
});

test("PK-8 a page is given without being compared only while the worker compares them all, and for who he still is", { skip }, async () => {
  const [player, other] = await players();
  const ask = async () => { const answer = await counted()(pageOf(player)); return [answer.line.kept, answer.statements.length]; };
  await clear();
  keep(player.ident, await toKeep(player));
  compared([player.ident]);
  assert.deepEqual(await ask(), ["kept", 1]);
  await sql("UPDATE agg.kept_turns SET began_at=now()-interval '16 minutes'");
  assert.deepEqual(await ask(), ["kept", 2], "the worker stopped comparing: the read does");
  await sql("UPDATE core.players SET shirt_number=coalesce(shirt_number,0)+1 WHERE id=$1", [player.ident]);
  assert.deepEqual(await ask(), [undefined, 2], "and sees that he moved");
  // The comparisons go on: the page moved since the last one, not since now, and is not given again.
  await sql("UPDATE agg.kept_turns SET began_at=now()-interval '2 hours'");
  await sql("UPDATE agg.player_pages SET read_at=now()-interval '3 hours'");
  compared([player.ident]);
  assert.deepEqual(await ask(), [undefined, 2], "an old page does not come back");
  // Made again, he is no longer one that moved.
  compared([player.ident]);
  assert.equal(keep(player.ident, { ...(await toKeep(player)), at: new Date(Date.now() + 1000).toISOString() }), true);
  assert.deepEqual(await sql("SELECT moved_at FROM agg.player_pages_moved"), []);
  compared([player.ident]);
  assert.deepEqual(await sql("SELECT moved_at FROM agg.player_pages_moved"), []);
  // A turn that began before the last one says nothing.
  const [{ began_at: last }] = await sql("SELECT began_at FROM agg.kept_turns WHERE kind='player'");
  worker("pages.turned(db, given); out = None", "2020-01-01T00:00:00Z");
  assert.deepEqual((await sql("SELECT began_at FROM agg.kept_turns WHERE kind='player'"))[0].began_at, last);
  // Merged into another: his page moved too.
  await sql("UPDATE core.players SET merged_into=$2 WHERE id=$1", [player.ident, other.ident]);
  try {
    compared([player.ident]);
    assert.equal((await sql("SELECT moved_at FROM agg.player_pages_moved")).length, 1);
  } finally {
    await sql("UPDATE core.players SET merged_into=NULL WHERE id=$1", [player.ident]);
  }
});

test("PK-5 one nobody renews any more, a base without the table, a row that cannot be opened: no part, never an error", { skip }, async () => {
  const [player] = await players(),
    { error } = console;
  await clear();
  keep(player.ident, await toKeep(player));
  const at = (hours) => counted({ now: () => context.now + hours * 3_600_000 })(pageOf(player));
  assert.deepEqual([(await at(47)).line.kept, (await at(49)).line.kept], ["kept", undefined]);
  console.error = () => {};
  try {
    for (const code of ["42P01", "42501", "57014"]) {
      const ask = counted({ refuse: (text) => (text.includes("api.player_pages") ? Object.assign(new Error("refused"), { code }) : null) });
      const answer = await ask(pageOf(player));
      assert.deepEqual([answer.status, JSON.parse(answer.text)], [200, NONE], code);
    }
    await sql("UPDATE agg.player_pages SET body='\\x1f8b00'");
    assert.deepEqual(JSON.parse((await counted()(pageOf(player))).text), NONE);
  } finally {
    console.error = error;
  }
});

test("PK-5b a part that fails, or a season of more than one page: it cannot be kept, and the worker is told so", async () => {
  const [ID, headers] = ["p_abc123", { "x-vega-ops-key": KEY }];
  const asked = async (answers) => {
    const route = createPlayerPageRoute(async (req) => {
      const url = new URL(req.url),
        address = url.pathname + url.search;
      return answers[address]?.() ?? Response.json({ data: {}, pagination: { pages: 1 } });
    }, async () => [], { key: KEY });
    const url = new URL(`https://api.test/api/ops/player-pages/${ID}?${query}`);
    return route(new Request(url, { headers }), url.pathname, url.searchParams);
  };
  const [first, ...others] = playerPageParts(ID, SEASON);
  assert.ok((await (await asked({})).json()).body);
  assert.ok((await (await asked(Object.fromEntries(others.map((address) => [address, () => new Response("{}", { status: 404 })])))).json()).body, "what he does not have is an answer");
  for (const [address, answer] of [...others.map((address) => [address, () => new Response("{}", { status: 503 })]), [first, () => Response.json({ data: {}, pagination: { pages: 2 } })]]) {
    const held = await (await asked({ [address]: answer })).json();
    assert.deepEqual(Object.keys(held).sort(), ["at", "form", "id", "season"], address);
  }
  for (const status of [404, 503]) assert.equal((await asked({ [first]: () => new Response("{}", { status }) })).status, status);
});

test("PK-5c his club's calendar and his seasons with a national team are in it, once nothing of theirs is still to be corrected", async () => {
  const headers = { "x-vega-ops-key": KEY }, at = Date.parse("2025-08-01T12:00:00Z");
  assert.deepEqual(playerPageMore("p_abc123", SEASON, ...KNOWN), [CLUB, CAPS]);
  assert.deepEqual(playerPageMore("p_abc123", SEASON, {}, {}), [], "nothing played, nothing known");
  const kept = async (answers) => {
    const [season, routes] = playerPageParts("p_abc123", SEASON);
    const known = { [season]: { data: KNOWN[0], pagination: { pages: 1 } }, [routes]: KNOWN[1], ...answers };
    const route = createPlayerPageRoute(async (req) => {
      const url = new URL(req.url), answer = known[url.pathname + url.search];
      return answer instanceof Response ? answer : Response.json(answer ?? { data: {}, pagination: { pages: 1 } });
    }, async () => [], { key: KEY, clock: () => at });
    const url = new URL(`https://api.test/api/ops/player-pages/p_abc123?${query}`);
    const { body } = await (await route(new Request(url, { headers }), url.pathname, url.searchParams)).json();
    return body && Object.keys(JSON.parse(body).data.parts).slice(7);
  };
  const season = (date, pages = 1) => ({ data: { fixtures: [{ id: "m_e", date }] }, pagination: { pages } });
  assert.deepEqual(await kept({ [CAPS]: season("2025-07-13") }), [CLUB, CAPS]);
  for (const [why, answers, left] of [
    ["a match of last week", { [CAPS]: season("2025-07-25") }, [CLUB]],
    ["a match without a date", { [CAPS]: season(null) }, [CLUB]],
    ["a season of two pages", { [CAPS]: season("2025-07-13", 2) }, [CLUB]],
    ["a calendar of two pages", { [CLUB]: { data: {}, pagination: { pages: 2 } }, [CAPS]: season("2025-07-13") }, [CAPS]],
    ["a calendar that failed", { [CLUB]: new Response("{}", { status: 503 }) }, undefined],
  ]) assert.deepEqual(await kept(answers), left, why);
});

/** The names a value holds, whatever its values: what the site reads of it. */
function shape(value, at = "", into = new Set()) {
  if (Array.isArray(value)) for (const one of value) shape(one, `${at}[]`, into);
  else if (value && typeof value === "object") for (const [name, one] of Object.entries(value)) shape(one, `${at}.${/^([mptl]_.*|\d{4}\/\d{4})$/.test(name) ? "0" : name}`, into);
  else into.add(at);
  return into;
}

test("PK-6 a page of another shape has another form", { skip }, async () => {
  const names = new Set();
  for (const player of await players()) {
    const { parts } = JSON.parse((await toKeep(player)).body).data;
    for (const [address, part] of Object.entries(parts)) for (const name of shape(part)) names.add(address.replaceAll(player.id, "p").replace(/t_\w+$/, "t") + name);
  }
  const digest = createHash("sha256").update([...names].sort().join("\n")).digest("hex").slice(0, 16);
  assert.deepEqual([PLAYER_PAGE_FORM, digest], ["3", "e85d9c05c1b730e8"], "the answer's shape moved: raise PLAYER_PAGE_FORM (player-page.mjs) and write both here");
});

test("PK-7 who is kept, in which order; whose page is due; a row never goes back in time", { skip }, async () => {
  await clear();
  const all = (await players()).map(({ ident }) => ident);
  const due = (ids) => worker(`pages.compare(db, ${YEAR}, given); out = pages.due(db, ${YEAR}, "${PLAYER_PAGE_FORM}", given)`, ids);
  assert.deepEqual(due([...all].reverse()), [...all].reverse(), "in the order given");
  const order = worker(`out = pages.players(db, ${YEAR})`);
  const scores = Object.fromEntries((await sql(`SELECT player_id, score FROM agg.player_level WHERE season_id=${YEAR}`)).map((r) => [r.player_id, Number(r.score)]));
  assert.ok(order.length > 0);
  assert.deepEqual(order, [...order].sort((a, b) => (scores[b] ?? -Infinity) - (scores[a] ?? -Infinity) || a - b));
  assert.deepEqual(worker("out = pages.players(db, 2015)"), []);
  const [player] = await players(),
    late = await toKeep(player, { now: () => Date.now() }),
    early = { ...late, at: new Date(Date.now() - 60_000).toISOString(), digest: "0".repeat(64) };
  assert.equal(keep(player.ident, late), true);
  assert.deepEqual(due([player.ident]), []);
  assert.equal(keep(player.ident, early), false);
  assert.equal((await sql("SELECT digest FROM agg.player_pages"))[0].digest, late.digest);
  // The same answer read later: its date moves, its body is not written again.
  await sql("UPDATE agg.player_pages SET body='\\x00'");
  assert.equal(keep(player.ident, { ...late, at: new Date(Date.now() + 60_000).toISOString() }), true);
  assert.equal((await sql("SELECT octet_length(body) AS bytes FROM agg.player_pages"))[0].bytes, 1);
  await sql("UPDATE agg.player_pages SET read_at=now()-interval '23 hours'");
  assert.deepEqual(due([player.ident]), []);
  await sql("UPDATE agg.player_pages SET read_at=now()-interval '25 hours'");
  assert.deepEqual(due([player.ident]), [player.ident], "a day old");
  // Those no longer kept go, and those of another season.
  await sql("INSERT INTO agg.player_pages_moved SELECT season_id, player_id, now() FROM agg.player_pages");
  assert.equal(worker(`out = pages.prune(db, ${YEAR}, given)`, [player.ident]), 0);
  assert.equal((await sql("SELECT FROM agg.player_pages_moved")).length, 1);
  assert.equal(worker(`out = pages.prune(db, ${YEAR}, given)`, []), 1);
  assert.equal((await sql("SELECT FROM agg.player_pages_moved")).length, 0);
  keep(player.ident, late);
  assert.equal(worker(`out = pages.prune(db, ${YEAR + 1}, given)`, [player.ident]), 1);
});
