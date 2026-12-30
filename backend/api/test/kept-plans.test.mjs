// A statement whose plan its connection keeps (db.mjs, PLANNER_SETTINGS.keptPlan;
// docs/audits/2026-12-30/FAILURE_MODES_KEPT_PLANS.md, GP1 to GP7).
import { test } from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import pg from "pg";
import { context, skip } from "./context.mjs";
import { createReader } from "../src/db.mjs";
import { KEPT_PLAN } from "../src/publication.mjs";
import { createHandler } from "../src/handler.mjs";

/** A pool of new connections, each answering what it is sent with `answer(statement)`: rows, or an Error of the base. */
function connections(answer) {
  const seen = { sent: [], released: [] };
  class Pool {
    on() {}
    connect(callback) {
      const client = Object.assign(new EventEmitter(), {
        query(statement, values, done) {
          if (typeof values === "function") [values, done] = [undefined, values];
          const asked = typeof statement === "string" ? { text: statement, ...(values && { values }) } : statement;
          seen.sent.push(asked);
          const outcome = answer(asked);
          const answered = outcome instanceof Error ? Promise.reject(outcome) : Promise.resolve({ rows: outcome ?? [] });
          if (!done) return answered;
          answered.then((result) => done(null, result), done);
        },
        release: (error) => seen.released.push(error ?? null),
      });
      queueMicrotask(() => callback(undefined, client, client.release));
    }
    end() {}
  }
  return { reader: createReader("postgresql://reader@localhost/base", { Pool }), seen };
}
const refusal = (code, message) => Object.assign(new Error(message), { severity: "ERROR", code });

test("GP1: a kept statement goes under a name of its text's own, in a transaction that asks for its kept plan", async () => {
  const { reader, seen } = connections(({ text }) => (text.startsWith("SELECT") ? [{ n: 1 }] : []));
  assert.deepEqual(await reader.read("SELECT $1::int AS n", [1], KEPT_PLAN), [{ n: 1 }]);
  await reader.read("SELECT $1::int AS n", [2], KEPT_PLAN);
  await reader.read("SELECT $1::int + 1 AS n", [2], KEPT_PLAN);
  await reader.read("SELECT $1::int AS n", [3]);
  const [first, second, other] = seen.sent.filter(({ name }) => name);
  assert.deepEqual(seen.sent.slice(0, 4), [
    { text: "BEGIN" },
    { text: "SET LOCAL plan_cache_mode = force_generic_plan" },
    { name: first.name, text: "SELECT $1::int AS n", values: [1] },
    { text: "COMMIT" },
  ]);
  assert.match(first.name, /^kept_[a-f0-9]{32}$/);
  assert.equal(second.name, first.name);
  assert.notEqual(other.name, first.name);
  assert.deepEqual(seen.sent.at(-1), { text: "SELECT $1::int AS n", values: [3] }, "any other statement: as before");
  assert.deepEqual(seen.released, [null, null, null, null]);
});

test("GP2: a kept plan its views have outgrown is dropped with its connection, and the statement sent as any other", async () => {
  const outgrown = refusal("0A000", "cached plan must not change result type");
  const { reader, seen } = connections(({ name, text }) => (name ? outgrown : text.startsWith("SELECT") ? [{ n: 1 }] : []));
  assert.deepEqual(await reader.read("SELECT $1::int AS n", [1], KEPT_PLAN), [{ n: 1 }]);
  assert.deepEqual(seen.sent.at(-1), { text: "SELECT $1::int AS n", values: [1] });
  assert.deepEqual(seen.released, [outgrown, null]);
  // Its other planner settings stay with it.
  seen.sent.length = 0;
  assert.deepEqual(await reader.read("SELECT $1::int AS n", [1], { plan: ["keptPlan", "writtenJoins"] }), [{ n: 1 }]);
  assert.deepEqual(seen.sent.slice(-4).map(({ text }) => text), ["BEGIN", "SET LOCAL join_collapse_limit = 1", "SELECT $1::int AS n", "COMMIT"]);
});

test("GP3: any other refusal is the answer, once", async () => {
  for (const refused of [refusal("0A000", "cannot execute this in a read-only way"), refusal("57014", "canceling statement due to statement timeout")]) {
    const { reader, seen } = connections(({ name }) => (name ? refused : []));
    await assert.rejects(reader.read("SELECT 1", [], KEPT_PLAN), refused);
    assert.equal(seen.sent.length, 4);
    assert.deepEqual(seen.released, [null]);
  }
});

const own = (t, options) => {
  const reader = createReader(process.env.VEGA_V2_API_NODE_TEST_DSN, { max: 1, role: "vega_read", ...options });
  t.after(() => reader.end());
  return reader;
};
const KEPT = "SELECT statement, generic_plans::int AS kept, custom_plans::int AS made FROM pg_prepared_statements";

test("GP4: the plan is made once for the connection, whatever the values, and the setting leaves with the statement", { skip }, async (t) => {
  const reader = own(t);
  const text = "SELECT f.id FROM api.match_detail_fixtures f WHERE f.match_id=api.internal_id('match',$1)";
  for (const id of ["m_aaaaa1", "m_08LEIz", "m_aaaaa1"]) await reader.read(text, [id], KEPT_PLAN);
  assert.deepEqual(await reader.read(KEPT), [{ statement: text, kept: 3, made: 0 }]);
  assert.deepEqual(await reader.read("SELECT current_setting('plan_cache_mode') AS mode"), [{ mode: "auto" }]);
  await reader.read(text, ["m_aaaaa1"]);
  assert.deepEqual(await reader.read(KEPT), [{ statement: text, kept: 3, made: 0 }], "the same statement not asked to be kept: apart");
});

test("GP5: a refused kept statement leaves its connection and its plan to the next", { skip }, async (t) => {
  const reader = own(t, { timeoutMs: 400 });
  const [{ pid }] = await reader.read("SELECT pg_backend_pid() AS pid");
  const divided = "SELECT 6/$1::int AS n", slept = "SELECT pg_sleep($1)::text AS nap";
  await assert.rejects(reader.read(divided, [0], KEPT_PLAN), { code: "22012" });
  await assert.rejects(reader.read(slept, [5], KEPT_PLAN), { code: "57014" });
  assert.deepEqual(await Promise.all([reader.read(divided, [2], KEPT_PLAN), reader.read(slept, [0], KEPT_PLAN), reader.read(divided, [3], KEPT_PLAN)]), [[{ n: 3 }], [{ nap: "" }], [{ n: 2 }]]);
  assert.deepEqual(await reader.read("SELECT pg_backend_pid() AS pid"), [{ pid }]);
});

test("GP6: a migration that gives a view a column, moves its rows or makes it again is read at the next request", { skip }, async (t) => {
  const owner = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
  t.after(async () => {
    await owner.query("DROP VIEW IF EXISTS api.kept_plan_probe");
    await owner.end();
  });
  const make = async (columns) => owner.query(`CREATE OR REPLACE VIEW api.kept_plan_probe AS SELECT ${columns}; GRANT SELECT ON api.kept_plan_probe TO vega_read`);
  await make("1 AS a");
  const reader = own(t), read = () => reader.read("SELECT * FROM api.kept_plan_probe WHERE a=$1", [1], KEPT_PLAN);
  assert.deepEqual(await read(), [{ a: 1 }]);
  await make("1 AS a, 2 AS b");
  assert.deepEqual(await read(), [{ a: 1, b: 2 }], "asked again without its plan");
  assert.deepEqual(await read(), [{ a: 1, b: 2 }], "kept again");
  // The same columns, read elsewhere: the base makes the plan again by itself.
  await make("1 AS a, 3 AS b");
  assert.deepEqual(await read(), [{ a: 1, b: 3 }]);
  await owner.query("DROP VIEW api.kept_plan_probe");
  await assert.rejects(read(), { code: "42P01" });
  await make("1 AS a, 4 AS b");
  assert.deepEqual(await read(), [{ a: 1, b: 4 }]);
});

test("GP7: the match statements kept are few, never vary, and give every match the rows they gave", { skip }, async (t) => {
  const kept = own(t), plain = own(t), statements = new Map();
  const read = async (sql, values, options) => {
    if (!options?.plan?.includes("keptPlan")) return kept.read(sql, values, options);
    const [rows, asBefore] = await Promise.all([kept.read(sql, values, options), plain.read(sql, values)]);
    assert.deepEqual(rows, asBefore, `${values} ${sql.slice(0, 60)}`);
    statements.set(sql, (statements.get(sql) ?? 0) + 1);
    return rows;
  };
  const handle = createHandler({ read, clock: () => context.now });
  const ids = (await plain.read("SELECT id FROM api.match_detail_fixtures ORDER BY id")).map(({ id }) => id);
  assert.ok(ids.length > 5);
  for (const id of [...ids, "m_zzzzzz"])
    for (const path of ["", "/summary", "/events", "/stats", "/shots", "/lineups", "/players", "/players/display", "/absences", "/page"].map((family) => `/api/matches/${id}${family}`).concat(`/api/forecasts/live?match=${id}`)) {
      const { status } = await handle(new Request("https://api.test" + path));
      assert.ok(status === 200 || status === 404, `${path} ${status}`);
    }
  // Each is some megabytes of the base's memory for every open connection: a fifth is a choice to make, not a slip.
  assert.equal(statements.size, 4);
  for (const [sql, times] of statements) assert.ok(times >= ids.length, sql.slice(0, 80));
});
