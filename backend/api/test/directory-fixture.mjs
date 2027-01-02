import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { PLANNER_SETTINGS } from "../src/db.mjs";
import { createHandler } from "../src/handler.mjs";

export const DIRECTORY_SEASON = encodeURIComponent("2025/2026");

export async function seedWide(owner) {
  for (const statement of readFileSync(new URL("./read-10x.sql", import.meta.url), "utf8").split(/;\s*\n/).filter((s) => s.trim()))
    await owner.query(statement);
}

export async function directoryPage(reader, context, query, label = query) {
  const statements = [];
  const read = (sql, values, options) => (statements.push({ sql, values, options }), reader.read(sql, values, options));
  const response = await createHandler({ read, clock: () => context.now, versions: { strict: true } })(new Request(`https://api.test/api/read/players?depth=full&season=${DIRECTORY_SEASON}&${query}`));
  const body = await response.json();
  assert.equal(response.status, 200, label + " " + JSON.stringify(body).slice(0, 300));
  return { players: body.data.players, teams: body.data.teams, total: body.pagination.total, statements };
}

export async function prepareFacts(owner, matches) {
  await owner.query("DELETE FROM agg.dated_player_state");
  for (let i = 0; i < matches.length; i += 128)
    await owner.query("SELECT agg.refresh_dated_player_facts(2025::smallint,$1::int[])", [matches.slice(i, i + 128)]);
}

export const planNodes = (node) => [node, ...(node.Plans || []).flatMap(planNodes)];

export async function directoryPlan(owner, { sql, values, options }, memory, before = "") {
  await owner.query("BEGIN; " + (before ? before + "; " : "") + "SET LOCAL ROLE vega_read; SET LOCAL search_path=api; SET LOCAL jit=off; SET LOCAL max_parallel_workers_per_gather=0; SET LOCAL enable_seqscan=off; SET LOCAL work_mem='" + memory + "'");
  try {
    for (const name of options?.plan ?? []) await owner.query(`SET LOCAL ${PLANNER_SETTINGS[name]}`);
    const root = (await owner.query("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, values)).rows[0]["QUERY PLAN"][0].Plan;
    return { nodes: planNodes(root), temp: (root["Temp Read Blocks"] ?? 0) + (root["Temp Written Blocks"] ?? 0) };
  } finally {
    await owner.query("ROLLBACK");
  }
}
