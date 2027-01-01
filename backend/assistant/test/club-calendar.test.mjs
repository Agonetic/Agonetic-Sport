// Exercise the calendar-year fixture of the Read API with both tool clients in March.
import { test } from "node:test";
import assert from "node:assert/strict";
import { pageSeason } from "../../../dashboard/frontend/src/services/club-season.js";
import { createKeyring } from "../../account/src/pass.mjs";
import { factsOf } from "../src/dossier/facts.mjs";
import { createApi } from "../src/tools/api.mjs";
import { runTool } from "../src/tools/index.mjs";
import { createCatalogue } from "../src/tools/scope.mjs";

const skip = !process.env.VEGA_V2_API_NODE_TEST_DSN && "requires the local API database";
const { context } = skip ? {} : await import("../../api/test/context.mjs");
if (!skip) await import("../../api/test/club-calendar-year.test.mjs");

const today = "2026-03-20";
function reader() {
  context.now = Date.parse(today + "T12:00Z");
  return createApi({
    origin: "https://api.test",
    keyring: createKeyring({ current: "k1", keys: { k1: Buffer.alloc(32, 7) } }),
    fetch: (url, { headers }) => context.handle(new Request(url, { headers })),
    clock: () => context.now / 1000,
  }).reader({ accountId: "test", level: 3 });
}

test("Brazil and Mexico each open on the same season as the club page", { skip }, async () => {
  const read = reader();
  const catalogue = createCatalogue(), manifest = await read("/api/dashboard/manifest");
  for (const [club, date] of [["t_cal00A", "2026-11-20"], ["t_cal00B", "2026-04-02"], ["t_cal00H", "2026-05-03"]]) {
    const current = pageSeason(manifest, { club });
    for (const saison of [undefined, current, manifest.defaultSeason]) {
      for (const redistributes of [false, true]) {
        for (const name of ["calendrier", "fiche_club"]) {
          const { ok, value } = await runTool(name, { club, saison }, { read, catalogue, today, redistributes });
          assert.ok(ok, JSON.stringify(value));
          assert.equal(value.saison, saison ?? current);
          const fixtures = value.prochains_matchs ?? value.matchs ?? [];
          assert.equal(fixtures.some((m) => m.date === date), !saison || saison === current);
        }
      }
    }
  }
});

test("the dossier sees both clubs' form for a calendar-year match on the real API", { skip }, async (t) => {
  const { createRequire } = await import("node:module");
  const { Client } = createRequire(new URL("../../api/package.json", import.meta.url))("pg");
  const owner = new Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
  t.after(() => owner.end());
  // Give clubs B and C six results in the Brazilian edition of the API fixture before their April meeting.
  await owner.query(`INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, home_score, away_score, match_date, kickoff_at)
    SELECT 99800+i, 9812, 2026, 'pitchapi', 'finished', 9802, 9803, 1, 0, '2026-01-01'::date+i*7, '2026-01-01T19:00Z'::timestamptz+i*interval '7 days'
    FROM generate_series(1,6) i`);
  const read = reader();
  const { data } = await read("/api/fixtures", { league: "l_BraYea", seasons: "2026", status: "upcoming", order: "asc" });
  const match = data.matches.find((m) => m.date === "2026-04-02");
  assert.ok(match);
  const { content } = await factsOf(match.id, { read, catalogue: createCatalogue() });
  assert.equal(content.match.season, "2026");
  assert.deepEqual([content.sides.home.form.length, content.sides.away.form.length], [6, 6]);
});
