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

function replay(t, entries) {
  const dir = mkdtempSync(join(tmpdir(), "standings-check-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  writeFileSync(join(dir, "live.json"), JSON.stringify(entries));
  return execFileSync(process.execPath, [script, dir], { encoding: "utf8" });
}

test("the standings replay withholds unverified stages and empty tables while still checking scores and points", (t) => {
  const withPlayoff = rows.map((row) => ({ ...row, played: 2, draws: 1, points: row.points + 1 }));
  const game = { status: "finished", home_team: { id: 1 }, away_team: { id: 2 } };
  const entry = (id, tables, score = [2, 0]) => ({
    id, name: "Cup", current: { body: { tables, source: "SportScore", season: "2025" } },
    fixtures: { 2025: { body: { data: { matches: [
      { ...game, score_home: score[0], score_away: score[1] },
      { ...game, has_playoff: true, score_home: 0, score_away: 0 },
    ] } } } },
  });
  const out = replay(t, [
    entry("ok", [{ rows }]),
    entry("full", [{ rows: withPlayoff }]),
    entry("hybrid", [{ rows: [withPlayoff[0], rows[1]] }]),
    entry("reversed", [{ rows }], [0, 2]),
    entry("staged", [{ stage: "regular", rows }], [0, 2]),
    entry("mixed", [{ rows }, { stage: "playoffs", rows: [{ ...rows[0], points: 4 }] }]),
    entry("empty", []),
    entry("blank", [{ rows: [] }]),
    entry("unknown", [{ rows }], [2, null]),
  ]);
  assert.match(out, /^reversed .*Alpha: table .*Beta: table /m);
  assert.match(out, /^staged .*unverified.*regular/m);
  assert.match(out, /^mixed .*unverified.*playoffs.*4 pts for 3 computed/m);
  assert.match(out, /^empty .*unverified/m);
  assert.match(out, /^blank .*unverified/m);
  assert.match(out, /^unknown .*unverified/m);
  assert.match(out, /^hybrid .*unverified.*playoff/m);
  assert.match(out, /^2 SportScore /m);
});

const result = { id: "first", status: "finished", home_team: { id: 1 }, away_team: { id: 2 }, score_home: 2, score_away: 0 };
const season = (id, matches, ...tables) => ({
  id, name: "League", current: { body: { tables: tables.map((rows) => ({ rows })), source: "SportScore", season: "next" } },
  fixtures: { next: { body: { data: { matches } } } },
});

test("the replay counts awards, withholds undecided awards and ignores cancelled scores", (t) => {
  const award = { ...result, id: "ruling", status: "awarded", score_home: 3 };
  const decided = [
    { ...rows[0], wins: 2, played: 2, goalsFor: 5, points: 6 },
    { ...rows[1], losses: 2, played: 2, goalsAgainst: 5 },
  ];
  const out = replay(t, [
    season("decided", [result, award], decided),
    season("stale", [result, award], rows),
    season("undecided", [result, { ...award, score_home: null }], rows),
    season("void", [result, { ...award, status: "canceled" }], rows),
  ]);
  assert.doesNotMatch(out, /^(decided|void) /m);
  assert.match(out, /^stale .*Alpha: table .*Beta: table /m);
  assert.match(out, /^undecided .*unverified/m);
  assert.match(out, /^2 SportScore /m);
});

test("each settled club appears once across conferences, for the same choice of playoff coverage", (t) => {
  const playoff = { ...result, id: "playoff", has_playoff: true, away_team: { id: 3 } };
  const all = { ...rows[0], wins: 2, played: 2, goalsFor: 4, points: 6 };
  const out = replay(t, [
    season("conferences", [result], [rows[0]], [rows[1]]),
    season("partial", [result], [rows[0]]),
    season("overlap", [result], rows, [rows[0]]),
    season("regular", [result, playoff], rows),
    season("all", [result, playoff], [all, rows[1], { ...rows[1], id: 3, position: 3 }]),
    season("outsider", [result, playoff], [all, rows[1]]),
    season("repeated", [result, result], [all, { ...rows[1], losses: 2, played: 2, goalsAgainst: 4 }]),
  ]);
  assert.match(out, /^partial .*unverified.*missing/m);
  assert.match(out, /^overlap .*unverified.*duplicate/m);
  assert.match(out, /^outsider .*unverified.*missing/m);
  assert.match(out, /^repeated .*unverified.*duplicate/m);
  assert.doesNotMatch(out, /^(conferences|regular|all) /m);
  assert.match(out, /^3 SportScore /m);
});

test("a team cannot supply both sides even when its published totals add up", (t) => {
  const self = { ...result, away_team: result.home_team };
  const out = replay(t, [
    season("self", [self], [{ ...rows[0], played: 2, losses: 1, goalsAgainst: 2 }]),
  ]);
  assert.match(out, /^self .*unverified/m);
  assert.match(out, /^0 SportScore /m);
});

test("the replay respects a published deduction and never clears an incomplete table", (t) => {
  const penalty = { ...rows[0], points: 2, deducted: 1 };
  const partial = season("flagged", [result], rows);
  partial.current.body.tables[0].incomplete = true;
  const out = replay(t, [
    season("explicit", [result], [penalty, rows[1]]),
    season("unexplained", [result], [{ ...rows[0], points: 2 }, rows[1]]),
    season("wrong", [result], [{ ...penalty, points: 3 }, rows[1]]),
    season("bonus", [result], [{ ...rows[0], points: 4, deducted: -1 }, rows[1]]),
    partial,
  ]);
  assert.doesNotMatch(out, /^explicit /m);
  assert.match(out, /^unexplained .*2 pts for 3 computed/m);
  assert.match(out, /^wrong .*3 pts for 2 computed/m);
  assert.match(out, /^bonus .*unverified.*deduction/m);
  assert.match(out, /^flagged .*unverified.*incomplete/m);
  assert.match(out, /^1 SportScore /m);
});

test("the league can publish one full table alongside a complete partition of clubs", (t) => {
  const out = replay(t, [
    season("groups", [result], [rows[0]], rows, [rows[1]]),
    season("partialGroups", [result], rows, [rows[0]], [rows[0]]),
    season("twice", [result], rows, rows),
    season("conflict", [result], rows, [{ ...rows[0], wins: 3 }], [rows[1]]),
  ]);
  assert.doesNotMatch(out, /^groups /m);
  for (const id of ["partialGroups", "twice", "conflict"]) assert.match(out, new RegExp("^" + id + " ", "m"));
  assert.match(out, /^1 SportScore /m);
});

test("the same deduction must apply in a group and the overall table", (t) => {
  const alpha = { ...rows[0], points: 2, deducted: 1 };
  const out = replay(t, [
    season("consistent", [result], [alpha], [rows[1]], [alpha, rows[1]]),
    season("different", [result], [alpha], [rows[1]], rows),
  ]);
  assert.match(out, /^different .*unverified.*points/m);
  assert.match(out, /^1 SportScore /m);
});

test("an unflagged fractional round is a promotion tie, a numbered league round still counts", (t) => {
  const league = { ...result, round_name: "12" };
  const semifinal = { ...result, id: "semifinal", round_name: "1/2" };
  const out = replay(t, [
    season("league", [league, semifinal], rows),
    season("quarter", [league, { ...semifinal, round_name: " 1 / 4 " }], rows),
    season("normal", [league, { ...semifinal, round_name: "13" }], rows),
  ]);
  assert.doesNotMatch(out, /^(league|quarter) /m);
  assert.match(out, /^normal .*Alpha: table /m);
  assert.match(out, /^2 SportScore /m);
});

test("the first matchday needs every scheduled club and at least one result", (t) => {
  const scheduled = { id: "later", status: "not_started", home_team: { id: 3 }, away_team: { id: 4 } };
  const pending = [3, 4].map((id) => ({
    id, position: id, played: 0, wins: 0, draws: 0, losses: 0, goalsFor: 0, goalsAgainst: 0, points: 0,
  }));
  const out = replay(t, [
    season("complete", [result, scheduled], [...rows, ...pending]),
    season("omitted", [result, scheduled], rows),
    season("strangers", [result], [...rows, ...pending]),
    season("cancelled", [result, { ...scheduled, status: "canceled" }], rows),
    season("futureTie", [result, { ...scheduled, has_playoff: true }], rows),
    season("unplayed", [scheduled], pending),
    season("paused", [result, { ...scheduled, status: "suspended", score_home: 1, score_away: 2 }], [...rows, ...pending]),
    season("self", [result, { ...scheduled, away_team: scheduled.home_team }], [...rows, pending[0]]),
    season("missing", [result, { ...scheduled, away_team: null }], [...rows, pending[0]]),
  ]);
  assert.doesNotMatch(out, /^(complete|cancelled|futureTie|paused) /m);
  for (const id of ["omitted", "strangers", "unplayed", "self", "missing"]) assert.match(out, new RegExp("^" + id + " ", "m"));
  assert.match(out, /^4 SportScore /m);
});
