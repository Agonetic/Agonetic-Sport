import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const script = fileURLToPath(new URL("../../../docs/audits/2026-12-24/preuves/standings-season-change/values.mjs", import.meta.url));
const rows = [
  { id: 1, name: "Alpha", played: 1, wins: 1, draws: 0, losses: 0, goalsFor: 2, goalsAgainst: 0, points: 3, position: 1 },
  { id: 2, name: "Beta", played: 1, wins: 0, draws: 0, losses: 1, goalsFor: 0, goalsAgainst: 2, points: 0, position: 2 },
];

test("the standings replay withholds unverified stages and empty tables while still checking scores and points", (t) => {
  const dir = mkdtempSync(join(tmpdir(), "standings-check-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const withPlayoff = rows.map((row) => ({ ...row, played: 2, draws: 1, points: row.points + 1 }));
  const game = { status: "finished", home_team: { id: 1 }, away_team: { id: 2 } };
  const entry = (id, tables, score = [2, 0]) => ({
    id, name: "Cup", current: { body: { tables, source: "SportScore", season: "2025" } },
    fixtures: { 2025: { body: { data: { matches: [
      { ...game, score_home: score[0], score_away: score[1] },
      { ...game, has_playoff: true, score_home: 0, score_away: 0 },
    ] } } } },
  });
  writeFileSync(join(dir, "live.json"), JSON.stringify([
    entry("ok", [{ rows }]),
    entry("full", [{ rows: withPlayoff }]),
    entry("hybrid", [{ rows: [withPlayoff[0], rows[1]] }]),
    entry("reversed", [{ rows }], [0, 2]),
    entry("staged", [{ stage: "regular", rows }], [0, 2]),
    entry("mixed", [{ rows }, { stage: "playoffs", rows: [{ ...rows[0], points: 4 }] }]),
    entry("empty", []),
    entry("blank", [{ rows: [] }]),
    entry("unknown", [{ rows }], [2, null]),
  ]));
  const out = execFileSync(process.execPath, [script, dir], { encoding: "utf8" });
  assert.match(out, /^reversed .*Alpha: table .*Beta: table /m);
  assert.match(out, /^staged .*unverified.*regular/m);
  assert.match(out, /^mixed .*unverified.*playoffs.*4 pts for 3 computed/m);
  assert.match(out, /^empty .*unverified/m);
  assert.match(out, /^blank .*unverified/m);
  assert.match(out, /^unknown .*unverified/m);
  assert.match(out, /^hybrid .*unverified.*playoff/m);
  assert.match(out, /^2 SportScore /m);
});
