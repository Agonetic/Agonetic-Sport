// The reads a crowd asks the most of the base for, kept ready (agg.kept_reads, migration 372; docs/audits/2027-01-01/
// FAILURE_MODES_KEPT_READS.md): what there is to keep, a kept answer against the live one, and when it is given. When the worker asks, and
// what a failure costs: backend/tests/test_kept_reads.py. That the site asks for these very addresses: tests/kept-addresses.test.mjs.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import pg from "pg";
import { createHandler } from "../src/handler.mjs";
import { clubRead, keptAddresses, KEPT_READ_FORM } from "../src/routes/kept-reads.mjs";
import { levelOfRead } from "../../../dashboard/shared/plan-access.js";
import { context, skip } from "./context.mjs";

const KEY = "clé de test", SEASON = "2025/2026", YEAR = 2025, QUERY = `season=${encodeURIComponent(SEASON)}`;
const BACKEND = fileURLToPath(new URL("../..", import.meta.url));

async function sql(text, values) {
  const client = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await client.connect();
  try {
    return (await client.query(text, values)).rows;
  } finally {
    await client.end();
  }
}
/** Lines of Python run as the calculator's role, `given` read from the test; `out` is what they give back. */
function worker(lines, given = null) {
  const script = `
import json, sys
sys.path[:0] = [sys.argv[1]]
from vega import kept_reads as kept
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
const keep = (read, answer) => worker(`out = kept.write(db, kept.mark(db, ${YEAR}, given[0]), given[1])`, [read, answer]);
const compare = (reads) => worker(`kept.compare(db, ${YEAR}, given); out = None`, reads);
const due = (keys) => worker(`out = kept.due(db, "${KEPT_READ_FORM}", given)`, keys);
const clear = () => sql("TRUNCATE agg.kept_reads, agg.kept_turns");

function asker({ now = () => context.now, refuse = () => null, log = true } = {}) {
  const statements = [], lines = [];
  const handle = createHandler({
    read: async (text, ...rest) => {
      statements.push(text);
      const error = refuse(text);
      if (error) throw error;
      return context.reader.read(text, ...rest);
    },
    clock: now, opsKey: KEY, mediaBase: "https://media.test/", log: log && ((line) => lines.push(JSON.parse(line))),
  });
  return async (path, headers = {}) => {
    statements.length = lines.length = 0;
    const response = await handle(new Request("https://api.test" + path, { headers }));
    return {
      status: response.status, etag: response.headers.get("etag"), cache: response.headers.get("cache-control"),
      text: await response.text(), statements: [...statements], line: lines.at(-1),
    };
  };
}
const ops = { "x-vega-ops-key": KEY };
async function listed() {
  const answer = await asker()(`/api/ops/kept-reads?${QUERY}`, ops);
  assert.equal(answer.status, 200, answer.text);
  return JSON.parse(answer.text).reads;
}
const toKeep = async (read, options) => JSON.parse((await asker(options)(`/api/ops/kept-reads/${read.key}?${QUERY}`, ops)).text);
/** The address of each kept read, by its key. */
async function addresses() {
  const ask = asker();
  return keptAddresses(JSON.parse((await ask("/api/dashboard/manifest")).text), JSON.parse((await ask(`/api/clubs/europe?${QUERY}`)).text).data, SEASON);
}
/** A club's answer names the publication it was read under: the site takes its own (compact-reads.js, heldPublication). */
const unnamed = (text) => {
  const body = JSON.parse(text);
  for (const name of ["generation", "publishedAt"]) delete body.meta?.[name];
  if (body.pagination) delete body.pagination.generation;
  return body;
};

test("KR-1 behind the status page's key alone, never cached; a season is asked for, and nothing else", { skip }, async () => {
  const ask = asker(), [read] = await listed();
  for (const path of ["/api/ops/kept-reads", `/api/ops/kept-reads/${read.key}`]) {
    for (const headers of [{}, { "x-vega-ops-key": "autre" }]) {
      const refused = await ask(`${path}?${QUERY}`, headers);
      assert.deepEqual([refused.status, refused.statements.length], [401, 0]);
    }
    assert.match((await ask(`${path}?${QUERY}`, ops)).cache, /no-store/);
    for (const query of ["", "?season=2025", `?${QUERY}&team=t_aaaaa1`]) assert.equal((await ask(path + query, ops)).status, 400, path + query);
    assert.equal((await context.handle(new Request(`https://api.test${path}?${QUERY}`, { headers: ops }))).status, 404, "no key configured, no route");
  }
  assert.equal((await ask(`/api/ops/kept-reads/${"0".repeat(64)}?${QUERY}`, ops)).status, 404, "an address that is none of them is never read");
});

test("KR-2 the clubs first, the strongest before, then their lists; none that a plan reserves", { skip }, async () => {
  const reads = await listed(), known = await addresses();
  assert.deepEqual(reads.map((read) => read.key), [...known.keys()]);
  const kinds = reads.map((read) => read.kind), clubs = kinds.filter((kind) => kind === "club").length;
  assert.ok(clubs > 0 && kinds.length > clubs);
  assert.ok(kinds.slice(clubs).every((kind) => kind === "peers"));
  for (const { address } of known.values()) assert.equal(levelOfRead(address), 0, address);
});

test("KR-3 a kept answer is its own address's, in one light statement, without its body on a 304", { skip }, async () => {
  await clear();
  const ask = asker(), known = await addresses();
  let full = 0;
  for (const [key, { kind, address, club }] of known) {
    const live = await ask(address);
    assert.deepEqual([live.status, live.line.kept], [200, undefined]);
    assert.equal(keep({ key, kind, club }, await toKeep({ key })), true);
    if (kind === "club") compare([{ key, kind, club }]);
    await sql("UPDATE ops.publication SET generation=generation+1, published_at=now()");
    const kept = await ask(address);
    assert.deepEqual([kept.status, kept.statements.length, kept.line.kept, kept.cache], [200, 1, "kept", live.cache], address);
    assert.deepEqual(unnamed(kept.text), unnamed(live.text), address);
    full += JSON.parse(kept.text).data.fixtures?.length || JSON.parse(kept.text).data.length || 0;
    const again = await ask(address, { "if-none-match": `"autre", ${kept.etag}` });
    assert.deepEqual([again.status, again.text, again.etag, again.statements.length], [304, "", kept.etag, 1]);
    // The same question in another order is the same address; another question is not.
    const [path, query] = address.split("?"), params = [...new URLSearchParams(query)];
    assert.equal((await ask(`${path}?${new URLSearchParams(params.reverse())}`)).line.kept, "kept");
    assert.equal((await ask(address.replace("&page=1", ""))).line.kept, "kept", "a page's HTML does not name the first page");
    for (const other of [`${address}&depth=full`, `${address}&page=1`, address.replace("page=1", "page=2"), address.replace("limit=100", "limit=50"), address.replace("2025%2F2026", "2024%2F2025")]) assert.equal((await ask(other)).line.kept, undefined, other);
    // The worker's own question is never answered from what is kept.
    await sql("UPDATE agg.kept_reads SET body='\\x00'");
    assert.deepEqual(unnamed((await toKeep({ key })).body), unnamed(live.text));
  }
  assert.ok(full > 0, "the seeds give some answer something");
  assert.equal((await ask(`/api/read/club?detail=summary&leagues=all&limit=100&page=1&${QUERY}&team=t_zzzzz9`)).line.kept, undefined, "nothing kept: its own route");
});

test("KR-4 a club whose season moved is read again first, and given in the meantime ten minutes at most", { skip }, async () => {
  const reads = (await listed()).filter((read) => read.kind === "club"), known = await addresses();
  const [{ id: match, club }] = await sql(`SELECT m.id, api.public_id('team', m.home_team_id) AS club FROM core.matches m
    WHERE m.season_id=${YEAR} AND api.public_id('team', m.home_team_id) = ANY($1) ORDER BY m.id LIMIT 1`, [reads.map((read) => read.club)]);
  const read = reads.find((one) => one.club === club), address = known.get(read.key).address;
  const kept = async () => (await asker()(address)).line.kept === "kept";
  const coming = `(SELECT id FROM core.matches WHERE season_id=${YEAR} AND status='not_started' AND kickoff_at='2026-05-30T19:00:00Z')`;
  for (const [change, values = []] of [
    ["UPDATE core.matches SET revision=revision+1 WHERE id=$1", [match]],
    ["INSERT INTO ops.resource_versions(resource_kind, resource_id) VALUES ('match', $1) ON CONFLICT (resource_kind, resource_id) DO UPDATE SET version=ops.resource_versions.version+1", [match]],
    ["UPDATE core.teams SET name=name||' II' WHERE id=(SELECT home_team_id FROM core.matches WHERE id=$1)", [match]],
    [`INSERT INTO core.matches(competition_season_id, season_id, status, source, home_team_id, away_team_id, kickoff_at)
      SELECT competition_season_id, season_id, 'not_started', source, away_team_id, home_team_id, '2026-05-30T19:00:00Z' FROM core.matches WHERE id=$1`, [match]],
    [`INSERT INTO agg.match_forecasts SELECT (jsonb_populate_record(NULL::agg.match_forecasts, to_jsonb(f) || jsonb_build_object('match_id', ${coming}, 'season_id', ${YEAR}))).* FROM
      (SELECT * FROM agg.match_forecasts LIMIT 1) f`],
    [`UPDATE agg.match_forecasts SET home_goals=home_goals+0.1 WHERE match_id=${coming}`],
  ]) {
    await clear();
    keep(read, { ...(await toKeep(read)), at: new Date().toISOString() });
    compare(reads);
    assert.deepEqual([await kept(), due([read.key])], [true, []], `before: ${change}`);
    const [{ n }] = await sql(`WITH u AS (${change} RETURNING 1) SELECT count(*)::int AS n FROM u`, values);
    assert.ok(n > 0, `nothing changed: ${change}`);
    compare(reads);
    const others = reads.filter((one) => one !== read).map((one) => one.key);
    assert.deepEqual(due([...others, read.key]), [read.key, ...others], `due, before those never read: ${change}`);
    assert.equal(await kept(), true, change);
    await sql("UPDATE agg.kept_reads SET moved_at=moved_at-interval '11 minutes'");
    assert.equal(await kept(), false, change);
  }
  // Of two that moved, the one that waits since longer, whatever its club's level.
  const first = reads[0].key, last = reads.at(-1).key;
  assert.notEqual(first, last);
  await sql("DELETE FROM agg.kept_reads");
  for (const [key, minutes] of [[first, 1], [last, 2]])
    await sql(`INSERT INTO agg.kept_reads(key, kind, form, marks, digest, read_at, moved_at, body) VALUES ($1, 'club', $2, '', repeat('a', 64), now(), now()-$3*interval '1 minute', '')`, [key, KEPT_READ_FORM, minutes]);
  assert.deepEqual(due([first, last]), [last, first]);
});

test("KR-5 too old, compared by nobody, a base without the table, a row that cannot be opened: the live answer; a base that does not answer is not asked for more", { skip }, async () => {
  const reads = await listed(), known = await addresses(), { error } = console;
  for (const kind of ["club", "peers"]) {
    await clear();
    const read = reads.find((one) => one.kind === kind), address = known.get(read.key).address;
    const hours = { club: [23, 25], peers: [11, 13] }[kind], renewed = { club: [5, 7], peers: [2, 4] }[kind];
    keep(read, await toKeep(read));
    assert.equal((await asker()(address)).line.kept, kind === "club" ? undefined : "kept", "a club's is given only once compared");
    compare(reads);
    const at = async (h) => (await asker({ now: () => context.now + h * 3_600_000 })(address)).line.kept;
    assert.deepEqual([await at(hours[0]), await at(hours[1])], ["kept", undefined]);
    await sql("UPDATE agg.kept_turns SET began_at=now()-interval '16 minutes'");
    assert.equal((await asker()(address)).line.kept, kind === "club" ? undefined : "kept");
    compare(reads);
    for (const [h, expected] of [[renewed[0], []], [renewed[1], [read.key]]]) {
      await sql("UPDATE agg.kept_reads SET read_at=now()-$1*interval '1 hour'", [h]);
      assert.deepEqual(due([read.key]), expected, `${kind} read ${h} h ago`);
    }
    await sql("UPDATE agg.kept_reads SET read_at=$1", [new Date(context.now).toISOString()]);
    assert.equal((await asker()(address)).line.kept, "kept");
    console.error = () => {};
    try {
      const gone = asker({ refuse: (text) => (text.includes("api.kept_reads") ? Object.assign(new Error("refused"), { code: "42P01" }) : null) });
      const answer = await gone(address);
      assert.deepEqual([answer.status, answer.line.kept], [200, undefined]);
      const late = await asker({ refuse: () => Object.assign(new Error("canceling statement due to statement timeout"), { code: "57014" }) })(address);
      assert.deepEqual([late.status, late.statements.length], [503, 1]);
      await sql("UPDATE agg.kept_reads SET body='\\x1f8b00'");
      const broken = await asker()(address);
      assert.deepEqual([broken.status, broken.line.kept], [200, undefined]);
    } finally {
      console.error = error;
    }
    await sql("UPDATE agg.kept_reads SET form='0'");
    assert.deepEqual([(await asker()(address)).line.kept, due([read.key])], [undefined, [read.key]], "another shape");
  }
});

test("KR-9 after a stop of the comparisons, an answer that moved meanwhile is not given again; nor one of a club no longer listed", { skip }, async () => {
  const reads = (await listed()).filter((read) => read.kind === "club"), [read, other] = reads, address = (await addresses()).get(read.key).address;
  const kept = async () => (await asker()(address)).line.kept;
  const stopped = async (change, resumed) => {
    await clear();
    keep(read, { ...(await toKeep(read)), at: new Date(Date.now() - 3 * 3_600_000).toISOString() });
    compare(reads);
    await sql("UPDATE agg.kept_turns SET began_at=now()-interval '2 hours'");
    await change();
    assert.equal(await kept(), undefined, "nobody compares");
    compare(resumed);
    return [await kept(), due([read.key])];
  };
  assert.deepEqual(await stopped(() => {}, reads), ["kept", []]);
  assert.deepEqual(await stopped(() => sql("UPDATE core.teams SET name=name||' II' WHERE id=api.internal_id('team', $1)", [read.club]), reads), [undefined, [read.key]]);
  assert.deepEqual(await stopped(() => {}, [other]), [undefined, [read.key]]);
});

test("KR-7 a row never goes back in time; those nobody asks for any more go a day later", { skip }, async () => {
  await clear();
  const [read] = await listed(), late = await toKeep(read, { now: () => Date.now() });
  assert.equal(keep(read, late), true);
  assert.equal(keep(read, { ...late, at: new Date(Date.now() - 60_000).toISOString(), digest: "0".repeat(64) }), false);
  assert.equal((await sql("SELECT digest FROM agg.kept_reads"))[0].digest, late.digest);
  const prune = (keys) => worker("out = kept.prune(db, given)", keys);
  assert.equal(prune([]), 0);
  await sql("UPDATE agg.kept_reads SET read_at=now()-interval '25 hours'");
  assert.equal(prune([read.key]), 0);
  assert.equal(prune(["0".repeat(64)]), 1);
});

/** Every field an answer names, whatever it holds. */
function* shape(value, path = "") {
  if (Array.isArray(value)) for (const item of value) yield* shape(item, `${path}[]`);
  else if (value && typeof value === "object") for (const [name, item] of Object.entries(value)) yield* shape(item, `${path}.${/^[mptl]_/.test(name) ? "id" : name}`);
  else yield path;
}
test("KR-6 an answer of another shape has another form", { skip }, async () => {
  const names = new Set();
  for (const [key, { kind }] of await addresses()) for (const name of shape(JSON.parse((await toKeep({ key })).body))) names.add(kind + name);
  const digest = createHash("sha256").update([...names].sort().join("\n")).digest("hex").slice(0, 16);
  assert.deepEqual([KEPT_READ_FORM, digest], ["1", "2675639894333824"], "the answers' shape moved: raise KEPT_READ_FORM (kept-reads.mjs) and write both here");
});
test("KR-8 the address of a club's season is written one way", () => {
  assert.equal(clubRead("t_abc123", SEASON), "/api/read/club?detail=summary&leagues=all&limit=100&page=1&season=2025%2F2026&team=t_abc123");
});
