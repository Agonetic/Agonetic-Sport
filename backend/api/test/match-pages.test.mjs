// The finished matches' pages kept ready (agg.match_pages, migration 302; docs/audits/2026-12-29/FAILURE_MODES_MATCH_PAGE.md,
// sections C and D): a kept page is the live answer byte for byte, in one statement, served while its match has not changed, and
// the read goes on live whatever happens to it. When the worker asks, and what a failure costs: backend/tests/test_match_pages.py.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import pg from "pg";
import { createHandler } from "../src/handler.mjs";
import { MATCH_PAGE_FORM } from "../src/routes/match-page.mjs";
import { context, skip } from "./context.mjs";

const KEY = "clé de test";
const BACKEND = fileURLToPath(new URL("../..", import.meta.url));
const DAY = 86_400_000;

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
from vega import match_pages as pages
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
/** What the worker does of the API's answer: the match's marks first, then the row. */
const keep = (ident, answer) => worker("out = pages.write(db, given[0], pages.stamps(db, [given[0]])[given[0]], given[1])", [ident, answer]);
const clear = () => sql("TRUNCATE agg.match_pages");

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
const matches = () => sql("SELECT match_id AS ident, id FROM api.match_detail_fixtures WHERE status='finished' ORDER BY match_id");
const pageOf = ({ id }) => `/api/matches/${id}/page`;
const opsOf = ({ id }) => `/api/ops/match-pages/${id}`;

test("the published result survives a missing timeline and the page follows a corrected decision", { skip }, async () => {
  const [match] = await sql("SELECT match_id AS ident,id FROM api.match_detail_fixtures WHERE id='m_aaaaa1'");
  const path = `/api/matches/${match.id}/summary`, ask = counted({ now: () => context.now + 30 * DAY });
  const change = (values) => sql(`UPDATE core.matches SET
    home_score=$2,away_score=$3,home_score_90=$4,away_score_90=$5,home_score_et=$6,away_score_et=$7,
    home_penalty_score=$8,away_penalty_score=$9,revision=revision+1 WHERE id=$1`, [match.ident, ...values]);
  const [{ original }] = await sql(`SELECT ARRAY[home_score,away_score,home_score_90,away_score_90,
    home_score_et,away_score_et,home_penalty_score,away_penalty_score] AS original FROM core.matches WHERE id=$1`, [match.ident]);
  await clear();
  try {
    // Two reported goals cannot explain this score. The probability timeline must remain unavailable.
    await change([3, 3, 3, 3, 3, 3, 0, 3]);
    const first = await ask(path), full = await ask(pageOf(match));
    const data = JSON.parse(first.text).data.match, parts = JSON.parse(full.text).data.parts;
    assert.equal(parts[`/api/forecasts/live?match=${match.id}`].status, 404);
    assert.deepEqual([data.regulation, data.extraTime, data.penalties], [[3, 3], true, [0, 3]]);
    assert.deepEqual(parts[path].body.data.match, data);
    assert.equal((await ask(path, { "if-none-match": first.etag })).status, 304);
    const [query] = first.statements.filter((s) => s.includes("AS fixture") && s.includes("match_detail_fixtures"));
    const [{ "QUERY PLAN": [{ Plan }] }] = await context.reader.read("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query, [match.id]);
    assert.equal(Plan["Temp Written Blocks"], 0);
    const pending = [Plan];
    while (pending.length) {
      const step = pending.pop();
      if (step["Relation Name"] === "team_elo") assert.equal(step["Actual Loops"], 0);
      if (step["Relation Name"] === "matches" && step["Actual Loops"]) assert.ok(step["Actual Rows"] <= 1);
      pending.push(...(step.Plans || []));
    }
    assert.equal(keep(match.ident, await toKeep(match)), true);
    const kept = await ask(pageOf(match));
    assert.equal(kept.line.kept, "kept");
    assert.equal(kept.text, full.text);
    await change([0, 0, 0, 0, null, null, 3, 0]);
    const next = await ask(path, { "if-none-match": first.etag });
    assert.equal(next.status, 200);
    const direct = JSON.parse(next.text).data.match;
    assert.deepEqual([direct.regulation, direct.extraTime, direct.penalties], [[0, 0], false, [3, 0]]);
    const updated = await ask(pageOf(match), { "if-none-match": kept.etag });
    assert.equal(updated.status, 200);
    assert.deepEqual(JSON.parse(updated.text).data.parts[path].body.data.match, direct);
    await change([3, 4, 3, 3, 3, 4, null, null]);
    const after = JSON.parse((await ask(path)).text).data.match;
    assert.deepEqual([after.regulation, after.extraTime, after.penalties], [[3, 3], true, null]);
    await sql("UPDATE core.matches SET status='in_play',revision=revision+1 WHERE id=$1", [match.ident]);
    for (const id of [match.id, "m_aaaaa6"]) {
      const m = JSON.parse((await ask(`/api/matches/${id}/summary`)).text).data.match;
      assert.deepEqual([m.regulation, m.extraTime, m.penalties], [undefined, undefined, undefined]);
    }
  } finally {
    await sql("UPDATE core.matches SET status='finished' WHERE id=$1", [match.ident]);
    await change(original);
    await clear();
  }
});

/** The page read for the worker, days after the match. */
async function toKeep(match, at = context.now + 30 * DAY) {
  const answer = await counted({ now: () => at })(opsOf(match), { "x-vega-ops-key": KEY });
  assert.equal(answer.status, 200, answer.text);
  return JSON.parse(answer.text);
}

test("MK-C1 behind the status page's key alone, never cached, and nothing is read without it", { skip }, async () => {
  const [match] = await matches(),
    ask = counted();
  for (const headers of [{}, { "x-vega-ops-key": "autre" }]) {
    const refused = await ask(opsOf(match), headers);
    assert.deepEqual([refused.status, refused.statements.length], [401, 0]);
  }
  assert.equal((await context.handle(new Request("https://api.test" + opsOf(match), { headers: { "x-vega-ops-key": KEY } }))).status, 404, "no key configured, no route");
  for (const path of ["/api/ops/match-pages", "/api/ops/match-pages/12", `${opsOf(match)}/1`, "/api/ops/match-pages/m_zzzzzz"])
    assert.equal((await ask(path, { "x-vega-ops-key": KEY })).status, 404, path);
  assert.match((await ask(opsOf(match), { "x-vega-ops-key": KEY })).cache, /no-store/);
});

test("MK-C2 a kept page is the live one byte for byte, in one statement, without its body on a 304", { skip }, async () => {
  await clear();
  const now = context.now + 30 * DAY,
    ask = counted({ now: () => now });
  for (const match of await matches()) {
    const live = await ask(pageOf(match));
    assert.ok(live.status === 200 && live.statements.length > 5 && live.line.kept === undefined);
    assert.equal(keep(match.ident, await toKeep(match)), true);
    const kept = await ask(pageOf(match));
    assert.deepEqual([kept.status, kept.text, kept.etag, kept.cache], [200, live.text, live.etag, live.cache]);
    assert.deepEqual([kept.statements.length, kept.line.kept], [1, "kept"]);
    const again = await ask(pageOf(match), { "if-none-match": `"autre", ${live.etag}` });
    assert.deepEqual([again.status, again.text, again.etag, again.statements.length], [304, "", live.etag, 1]);
    const invalid = await ask(pageOf(match), { "if-none-match": live.etag + ", invalid" });
    assert.deepEqual([invalid.status, invalid.etag, invalid.statements.length], [200, live.etag, 1]);
    assert.ok(invalid.text === live.text, "a malformed list must receive the entire page");
  }
});

test("MK-C3 a page is served while its match has not changed, and its shape is the API's; else the read is live", { skip }, async () => {
  const now = context.now + 30 * DAY,
    [match] = await matches();
  const kept = async (at = now) => (await counted({ now: () => at })(pageOf(match))).line.kept === "kept";
  const renewed = async () => {
    await clear();
    keep(match.ident, await toKeep(match));
    assert.equal(await kept(), true);
  };
  await renewed();
  assert.deepEqual([await kept(now + 44 * DAY), await kept(now + 46 * DAY)], [true, false], "a page nobody renews any more");
  for (const change of [
    "UPDATE core.matches SET revision=revision+1 WHERE id=$1",
    "INSERT INTO ops.resource_versions(resource_kind, resource_id) VALUES ('match', $1) ON CONFLICT (resource_kind, resource_id) DO UPDATE SET version=ops.resource_versions.version+1",
    "UPDATE agg.match_pages SET form='1' WHERE match_id=$1",
    "UPDATE agg.match_pages SET form='2' WHERE match_id=$1", // line-ups previously followed the provider's home flag
    "UPDATE agg.match_pages SET form='3' WHERE match_id=$1", // shoot-outs and long stoppages previously extended the curve to 120
    "UPDATE agg.match_pages SET form='4' WHERE match_id=$1", // stale duplicate scorers and missing curves
    "UPDATE agg.match_pages SET form='5' WHERE match_id=$1", // final decisions previously required a complete timeline
  ]) {
    await renewed();
    await sql(change, [match.ident]);
    assert.equal(await kept(), false, change);
  }
  // A score corrected afterwards: the visitor reads the new one at once.
  await renewed();
  const [{ home_score: before }] = await sql("SELECT home_score FROM core.matches WHERE id=$1", [match.ident]);
  await sql("UPDATE core.matches SET home_score=home_score+1, revision=revision+1 WHERE id=$1", [match.ident]);
  const read = JSON.parse((await counted({ now: () => now })(pageOf(match))).text).data.parts[`/api/matches/${match.id}/summary`].body.data.match;
  assert.equal(JSON.stringify(read).includes(`${before + 1}`), true);
  await sql("UPDATE core.matches SET home_score=home_score-1, revision=revision+1 WHERE id=$1", [match.ident]);
});

test("MK-C4 a base without the table, a row that cannot be opened: the read is live", { skip }, async () => {
  const [match] = await matches(),
    { error } = console;
  console.error = () => {};
  try {
    for (const code of ["42P01", "42501", "57014"]) {
      const ask = counted({ refuse: (text) => (text.includes("api.match_pages") ? Object.assign(new Error("refused"), { code }) : null) });
      const answer = await ask(pageOf(match));
      assert.deepEqual([answer.status, answer.line.kept], [200, undefined], code);
    }
    await clear();
    keep(match.ident, await toKeep(match));
    await sql("UPDATE agg.match_pages SET body='\\x1f8b00'");
    const answer = await counted({ now: () => context.now + 30 * DAY })(pageOf(match));
    assert.deepEqual([answer.status, answer.line.kept], [200, undefined]);
  } finally {
    console.error = error;
  }
});

test("MK-C5 a match whose data are still arriving, or whose page misses a part, is not kept", { skip }, async () => {
  const [match] = await matches(),
    [{ kickoff }] = await sql("SELECT kickoff_at AS kickoff FROM core.matches WHERE id=$1", [match.ident]),
    { error } = console;
  const answered = async (options) => JSON.parse((await counted(options)(opsOf(match), { "x-vega-ops-key": KEY })).text);
  assert.ok((await answered({ now: () => context.now + 30 * DAY })).body);
  const [state] = await sql("SELECT events::text, team_stats::text FROM core.match_coverage WHERE match_id=$1", [match.ident]);
  await sql("UPDATE core.match_coverage SET events='pending' WHERE match_id=$1", [match.ident]);
  const early = await answered({ now: () => kickoff.getTime() + 2 * 3_600_000 });
  assert.deepEqual(Object.keys(early).sort(), ["at", "form", "id"]);
  const between = await answered({ now: () => kickoff.getTime() + 10 * 3_600_000 });
  assert.equal(between.body, undefined, "a temporary coverage notice is not baked into a page for 45 days");
  await sql("UPDATE core.match_coverage SET events=$2::core.coverage_status WHERE match_id=$1", [match.ident, state.events]);
  console.error = () => {};
  try {
    const refuse = (text) => (text.includes("api.match_absences") ? Object.assign(new Error("slow"), { code: "57014" }) : null);
    assert.equal((await answered({ now: () => context.now + 30 * DAY, refuse })).body, undefined);
  } finally {
    console.error = error;
  }
});

/** The names a value holds, whatever its values: what the site reads of it. */
function shape(value, at = "", into = new Set()) {
  if (Array.isArray(value)) for (const one of value) shape(one, `${at}[]`, into);
  else if (value && typeof value === "object") for (const [name, one] of Object.entries(value)) shape(one, `${at}.${/^\d+$/.test(name) ? "0" : name}`, into);
  else into.add(at);
  return into;
}

test("MK-C6 a page of another shape has another form", { skip }, async () => {
  const names = new Set();
  for (const match of await matches()) {
    const { parts } = JSON.parse((await counted({ now: () => context.now + 30 * DAY })(pageOf(match))).text).data;
    for (const [address, part] of Object.entries(parts)) for (const name of shape(part)) names.add(address.replaceAll(match.id, "m") + name);
  }
  const digest = createHash("sha256").update([...names].sort().join("\n")).digest("hex").slice(0, 16);
  assert.deepEqual([MATCH_PAGE_FORM, digest], ["6", "5f6b5a91c9f89c1e"], "the answer's shape moved: raise MATCH_PAGE_FORM (match-page.mjs) and write both here");
});

// Exercise the keeper's actual stamp against reversible changes in a single transaction.
async function withStamps(check) {
  const statement = worker("out = pages.STAMPS").replaceAll("%(ids)s", "$1");
  await asOwner(async (db) => {
    await db.query("BEGIN");
    try {
      const row = async (text, args) => (await db.query(text, args)).rows[0];
      const stamp = async (id) => (await row(statement, [[id]]))?.stamp;
      await row("UPDATE core.matches SET kickoff_at=now()-interval '1 month' WHERE status='finished'");
      await check(row, stamp, statement);
    } finally {
      await db.query("ROLLBACK");
    }
  });
}

test("page stamps read only the requested season and match", { skip }, async () => {
  await withStamps(async (row, stamp, statement) => {
    const first = await stamp(1);
    assert.ok(first);
    assert.equal(await stamp(1), first);
    const result = await row("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, [[1]]);
    const { Plan } = result["QUERY PLAN"][0];
    assert.equal(Plan["Temp Written Blocks"], 0);
    assert.equal(Plan["Actual Rows"], 1);
    const partitions = new Set();
    const pending = [Plan];
    while (pending.length) {
      const step = pending.pop();
      const table = step["Relation Name"] || "";
      if (/^(lineup_players|player_match_stats)_s/.test(table) && step["Actual Loops"]) {
        partitions.add(table);
        assert.ok(step["Actual Rows"] <= 60, table);
        assert.match([step["Index Cond"], step.Filter, step["Recheck Cond"]].join(" "), /match_id/);
      }
      pending.push(...(step.Plans || []));
    }
    assert.deepEqual([...partitions].sort(), ["lineup_players_s2025", "player_match_stats_s2025"]);
  });
});

test("a removed match cannot return to a refresh queue after the last sweep", { skip }, async () => {
  await withStamps(async (row, stamp) => {
    const [{ ident }] = await matches();
    assert.ok(await stamp(ident));
    await row("UPDATE core.matches SET kickoff_at = now() - interval '3 years' WHERE id = $1", [ident]);
    assert.equal(await stamp(ident), undefined);
  });
});

test("players with statistics and no lineup still update their names on a saved page", { skip }, async () => {
  await withStamps(async (row, stamp) => {
    const { id, player } = await row(`SELECT s.match_id id, s.player_id player FROM core.player_match_stats s
      JOIN core.matches m ON m.season_id=s.season_id AND m.id=s.match_id WHERE m.status='finished' ORDER BY s.match_id, s.player_id LIMIT 1`);
    await row("DELETE FROM core.lineup_players WHERE match_id=$1 AND player_id=$2", [id, player]);
    const before = await stamp(id);
    assert.ok(before);
    await row("UPDATE core.players SET name = name || ' Jr' WHERE id = $1", [player]);
    assert.notEqual(await stamp(id), before);
  });
});

for (const [label, beforeZ, afterZ, minutes] of [
  ["4.8 to 4.9 even when both round to 48.5 on 100", -0.10495, -0.10357, 90],
  ["a short appearance becoming visible", 0.99999, 1, 19],
  ["two players tying for first", 1.00001, 1, 90],
]) {
  test("a saved page follows " + label, { skip }, async () => {
    await withStamps(async (row, stamp) => {
      const { id, player } = await row(`SELECT match_id id, min(player_id) player FROM agg.player_match_grades
        GROUP BY match_id HAVING count(*) >= 2 ORDER BY match_id LIMIT 1`);
      await row("UPDATE agg.player_match_grades SET z=$2, minutes=90 WHERE match_id=$1", [id, minutes === 19 ? 0 : 1]);
      const grade = (z) => row("UPDATE agg.player_match_grades SET z=$3, minutes=$4 WHERE match_id=$1 AND player_id=$2 RETURNING z", [id, player, z, minutes]);
      assert.ok(await grade(beforeZ));
      const before = await stamp(id);
      assert.ok(before);
      assert.ok(await grade(afterZ));
      assert.notEqual(await stamp(id), before);
    });
  });
}

test("a near tie compares the third player with the leader of the tie", { skip }, async () => {
  await withStamps(async (row, stamp) => {
    const { id, players } = await row(`SELECT match_id id, array_agg(player_id ORDER BY player_id) players
      FROM agg.player_match_grades GROUP BY match_id HAVING count(*) >= 3 ORDER BY match_id LIMIT 1`);
    await row(`UPDATE agg.player_match_grades SET minutes=90,
      z=CASE player_id WHEN $2 THEN 1.5e-9 WHEN $3 THEN 0.7e-9 ELSE 0 END WHERE match_id=$1`, [id, players[0], players[1]]);
    const before = await stamp(id);
    assert.ok(before);
    await row("UPDATE agg.player_match_grades SET z=0.9e-9 WHERE match_id=$1 AND player_id=$2", [id, players[0]]);
    assert.notEqual(await stamp(id), before);
  });
});

test("a small change of model xG can flip the displayed hundredth", { skip }, async () => {
  await withStamps(async (row, stamp) => {
    const model = await row(`INSERT INTO agg.xg_models(version, shots, goals, penalty, intercept, angle, distance, distance_sq, angle_distance,
       header, other_body, from_corner, set_piece, fast_break, free_kick, throw_in, individual_play, header_distance)
      VALUES ('xg-v2', 25000, 2500, 0.78, -1.5, 1, -0.1, 0, 0, -0.3, -0.2, 0, 0, 0.1, -0.2, 0, 0, 0) RETURNING id`);
    const shot = await row(`INSERT INTO agg.shot_xg(season_id, match_id, shot_no, xg, model_id, shot_version)
      SELECT season_id, match_id, shot_no, 0.7649, $1, shot_version FROM core.shots WHERE season_id=2025 AND match_id=1 AND shot_no=1
      ON CONFLICT (season_id, match_id, shot_no) DO UPDATE SET xg=excluded.xg, shot_version=excluded.shot_version RETURNING match_id`, [model.id]);
    const before = await stamp(shot.match_id);
    assert.ok(before);
    await row("UPDATE agg.shot_xg SET xg=0.7650909 WHERE season_id=2025 AND match_id=1 AND shot_no=1");
    assert.notEqual(await stamp(shot.match_id), before);
  });
});

test("MK-D1 a match is due without a page, then when its revision, its version or its shape moves, or with age", { skip }, async () => {
  await clear();
  const all = await matches(),
    [match] = all;
  // The seeds' matches, a month old whatever the day the suite runs.
  await sql("UPDATE core.matches SET kickoff_at = now() - interval '30 days' - id * interval '1 minute' WHERE status='finished'");
  const due = (aside = []) => worker(`out = pages.due(db, "${MATCH_PAGE_FORM}", given)`, aside);
  const first = due();
  assert.ok(first.length >= 3 && first.includes(match.ident));
  assert.deepEqual(first, [...first].sort((a, b) => a - b), "the latest kick-off first");
  assert.equal(due([match.ident]).includes(match.ident), false, "left aside");
  const answer = await toKeep(match, Date.now());
  const isDue = () => due().includes(match.ident);
  for (const change of [
    "UPDATE core.matches SET revision=revision+1 WHERE id=$1",
    "UPDATE ops.resource_versions SET version=version+1 WHERE resource_kind='match' AND resource_id=$1",
    "UPDATE agg.match_pages SET form='1' WHERE match_id=$1",
    "UPDATE agg.match_pages SET read_at=now()-interval '8 days' WHERE match_id=$1",
  ]) {
    await clear();
    keep(match.ident, answer);
    assert.equal(isDue(), false);
    await sql("UPDATE agg.match_pages SET read_at=now()-interval '7 days' WHERE match_id=$1", [match.ident]);
    assert.equal(isDue(), false, "a quarter of its match's age: seven days and a half");
    assert.equal((await sql(`WITH u AS (${change} RETURNING 1) SELECT count(*)::int AS n FROM u`, [match.ident]))[0].n, 1, change);
    assert.equal(isDue(), true, change);
  }
  // Too old, or not over after all: no page is made for it, and the one held goes.
  await clear();
  keep(match.ident, answer);
  assert.equal(worker("out = pages.prune(db)"), 0);
  await sql("UPDATE core.matches SET kickoff_at=now()-interval '3 years' WHERE id=$1", [match.ident]);
  assert.equal(isDue(), false);
  assert.equal(worker("out = pages.prune(db)"), 1);
  await sql("UPDATE core.matches SET kickoff_at=now()-interval '30 days' WHERE id=$1", [match.ident]);
});

test("MK-D2 what no revision counts makes a page due once it is seen on it, and only then", { skip }, async () => {
  await clear();
  const [match] = await sql(`SELECT f.match_id AS ident, f.id, f.season_id AS season, f.home_internal_id AS home FROM api.match_detail_fixtures f
    WHERE f.status='finished' AND EXISTS (SELECT 1 FROM agg.player_match_grades g WHERE g.season_id=f.season_id AND g.match_id=f.match_id)
      AND EXISTS (SELECT 1 FROM core.lineup_players l WHERE l.season_id=f.season_id AND l.match_id=f.match_id) ORDER BY f.match_id LIMIT 1`);
  assert.ok(match, "a graded match among the seeds");
  const answer = await toKeep(match, Date.now());
  const moved = () => worker("out = pages.moved(db)");
  const here = "season_id=$1 AND match_id=$2";
  const lowest = `ctid=(SELECT ctid FROM agg.player_match_grades WHERE ${here} ORDER BY player_id LIMIT 1)`;
  await sql(`UPDATE agg.player_match_grades SET z=0.1 WHERE ${lowest}`, [match.season, match.ident]);
  for (const [change, values, seen] of [
    // 51.44 becomes 51.42 on 100: the same grade on the page, then 52.9.
    [`UPDATE agg.player_match_grades SET z=0.0988 WHERE ${lowest}`, [match.season, match.ident], false],
    [`UPDATE agg.player_match_grades SET z=0.2 WHERE ${lowest}`, [match.season, match.ident], true],
    ["UPDATE core.teams SET name=name||' FC' WHERE id=$1", [match.home], true],
    [`UPDATE core.players SET name=name||' Jr' WHERE id=(SELECT player_id FROM core.lineup_players WHERE ${here} ORDER BY player_id LIMIT 1)`, [match.season, match.ident], true],
  ]) {
    await clear();
    keep(match.ident, answer);
    assert.deepEqual(moved(), [[], 0]);
    await sql(change, values);
    assert.deepEqual(moved(), [seen ? [match.ident] : [], 0], change);
  }
  // The turn goes on where it stopped, and starts again at its end.
  assert.deepEqual(worker("out = pages.moved(db, 0, 1)")[1], match.ident);
  assert.deepEqual(worker("out = pages.moved(db, given, 1)", match.ident)[1], 0);
});

test("MK-D3 a row never goes back in time, and an unchanged page keeps its body", { skip }, async () => {
  await clear();
  const [match] = await matches(),
    late = await toKeep(match, Date.now()),
    early = { ...late, at: new Date(Date.now() - 60_000).toISOString(), digest: "0".repeat(64) };
  assert.equal(keep(match.ident, late), true);
  assert.equal(keep(match.ident, early), false);
  assert.equal((await sql("SELECT digest FROM agg.match_pages"))[0].digest, late.digest);
  // The same answer read later: its date moves, its body is not written again.
  const later = { ...late, at: new Date(Date.now() + 60_000).toISOString() };
  await sql("UPDATE agg.match_pages SET body='\\x00'");
  assert.equal(keep(match.ident, later), true);
  assert.equal((await sql("SELECT octet_length(body) AS bytes FROM agg.match_pages"))[0].bytes, 1);
});
