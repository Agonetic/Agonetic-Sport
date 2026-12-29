// Exercise the calendar-year fixture of the Read API with both tool clients in March.
import { test } from "node:test";
import assert from "node:assert/strict";
import { pageSeason } from "../../../dashboard/frontend/src/services/club-season.js";
import { createKeyring } from "../../account/src/pass.mjs";
import { createApi } from "../src/tools/api.mjs";
import { runTool } from "../src/tools/index.mjs";
import { createCatalogue } from "../src/tools/scope.mjs";

const skip = !process.env.VEGA_V2_API_NODE_TEST_DSN && "requires the local API database";
const { context } = skip ? {} : await import("../../api/test/context.mjs");
if (!skip) await import("../../api/test/club-calendar-year.test.mjs");

test("Brazil and Mexico each open on the same season as the club page", { skip }, async () => {
  const today = "2026-03-20";
  context.now = Date.parse(today + "T12:00Z");
  const read = createApi({
    origin: "https://api.test",
    keyring: createKeyring({ current: "k1", keys: { k1: Buffer.alloc(32, 7) } }),
    fetch: (url, { headers }) => context.handle(new Request(url, { headers })),
    clock: () => context.now / 1000,
  }).reader({ accountId: "test", level: 3 });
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
