// The table on the page of a match to come (FAILURE_MODES § 81.2, 80.6; Codex on #263): the rule of the Classement tab.
//  T1 the season in play is shown; another season's is not.
//  T2 a table computed from the results (source « Agonetic ») of a split or play-off league is withheld, as on Classement.
import test from "node:test";
import assert from "node:assert/strict";
import { previewTable } from "../dashboard/frontend/src/services/match-preview.js";

const rows = (n, played) => Array.from({ length: n }, (_, i) => ({ id: "t" + i, position: i + 1, played, points: 30 - i }));
const SPLIT = "l_2L6d1F"; // Belgium: a regular season, then play-offs.
const PREMIER = "l_4WFCIZ";

test("T1 the season in play only", () => {
  const value = { season: "2026/2027", tables: [{ rows: rows(20, 12) }] };
  assert.equal(previewTable(value, { leagueId: PREMIER, season: "2026/2027" }), value);
  assert.equal(previewTable(value, { leagueId: PREMIER, season: "2025/2026" }), null);
  assert.equal(previewTable({ tables: [] }, { leagueId: PREMIER, season: "2026/2027" }), null);
});

test("T2 a result-derived table of a split league is withheld", () => {
  const value = { source: "Vega", season: "2026/2027", tables: [{ rows: rows(16, 15) }] };
  assert.equal(previewTable(value, { leagueId: SPLIT, season: "2026/2027" }), null);
  // The provider's own table of that league is shown.
  const provider = { ...value, source: "PitchAPI" };
  assert.equal(previewTable(provider, { leagueId: SPLIT, season: "2026/2027" }), provider);
});

// A live page cannot be made to serve a future, partial or contradictory archive on demand.
test("Armenian results require one entire regular season, including after the change from four meetings to three", () => {
  const leagueId = "l_v0000260";
  const shown = (season, ...tables) => Boolean(previewTable({ source: "Vega", season, tables }, { leagueId, season }));
  const old = { rows: rows(9, 32) };
  const recent = { rows: rows(11, 30) };
  assert.ok(shown("2021-2022", old));
  assert.ok(shown("2024/2025", recent));
  assert.ok(shown("2031/2032", recent));
  assert.equal(shown("2031/2032", { ...recent, incomplete: true }), false);
  assert.equal(shown("2031/2032", { rows: [...recent.rows.slice(1), { ...recent.rows[0], played: 29 }] }), false);
  assert.equal(shown("2031/2032", { rows: rows(11, 20) }), false);
  assert.equal(shown("2031/2032", old), false);
  assert.equal(shown("2023/2024", recent), false);
  assert.equal(shown("2031/2032", recent, recent), false);
  assert.equal(shown("2031/2032", { rows: [] }), false);
  assert.equal(shown(null, recent), false);
  assert.equal(previewTable({ source: "Vega", tables: [recent] }, { leagueId: SPLIT }), null);
});
