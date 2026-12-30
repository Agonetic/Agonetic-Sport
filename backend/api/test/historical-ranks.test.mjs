// Public fixture rows of 30 Dec 2026 plus the reviewed results. Each published table
// is an independent reference, indexed by club, not a result of the code under test.
// A game is [day, home, away, home score, away score, status?, round?, playoff?].
// A published line is [club, rank, played, won, drawn, lost, for, against, points].
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { createReferenceRoute } from "../src/routes/reference.mjs";

const samples = JSON.parse(readFileSync(new URL("./fixtures/historical-ranks.json", import.meta.url)));
const ARMENIA = "l_v0000260", BULGARIA = "l_v0000270", SEGUNDA = "l_3kyHLd";
const groups = { championship: "Championship Round", europe: "Europe Play-offs", relegation: "Relegation Round" };
const find = (league, year) => samples.find((s) => s.league === league && s.season.startsWith(String(year)));

// The historical query's aggregate order before applying a competition's tiebreakers.
// Grouped leagues only use the set of clubs from these rows.
function edition({ league, season, clubs, games, published }) {
  const fixtures = games.map(([day, h, a, score_home, score_away, status = "finished", round_name, has_playoff = false], i) => ({
    id: "m_" + String(i).padStart(6, "0"), day, season, league_name: league, status, round_name, has_playoff,
    home_team_id: clubs[h][0], home_name: clubs[h][1], away_team_id: clubs[a][0], away_name: clubs[a][1], score_home, score_away,
  }));
  const records = published.regular.map(([i, , played, wins, draws, losses, goals_for, goals_against, points]) => ({
    league_name: league, is_current: false, season, source: "vega", id: clubs[i][0], name: clubs[i][1],
    image_url: "image-" + i, uefa_id: 500 + i, played, wins, draws, losses, goals_for, goals_against, points, difference: goals_for - goals_against,
  })).sort((a, b) => b.points - a.points || b.difference - a.difference || b.goals_for - a.goals_for || a.name.localeCompare(b.name))
    .map((row, i) => ({ ...row, position: i + 1 }));
  return { league, season, fixtures, records };
}

async function get({ league, season, fixtures, records }) {
  const route = createReferenceRoute(async (sql) => sql.includes("api.standing_rows") ? records : fixtures);
  const url = new URL("https://example.test/api/standings");
  url.search = new URLSearchParams({ competition: league, season });
  const result = await route(new Request(url), url.pathname, url.searchParams);
  assert.equal(result.status, 200);
  return result.json();
}

for (const sample of samples) {
  const { league, season, clubs, published, reference } = sample;
  test(`${league} ${season} — every place and total agrees with ${reference}`, async () => {
    const data = edition(sample);
    const grouped = league === BULGARIA;
    const body = await get({ ...data, fixtures: data.fixtures.toReversed() });
    assert.equal(body.format, grouped ? "split" : undefined);
    const stages = grouped ? [...Object.keys(groups), "regular"] : ["regular"];
    assert.equal(body.tables.length, stages.length);
    for (const [n, key] of stages.entries()) {
      const table = body.tables[n];
      assert.ok(!table.incomplete, key);
      if (grouped) {
        assert.equal(table.stage, key === "regular" ? "regular" : "playoffs");
        assert.equal(table.name, groups[key] ?? "");
        const count = key === "regular" ? clubs.length * (clubs.length - 1) : data.fixtures.length - 1;
        assert.equal(table.matchesCounted, count);
      }
      assert.equal(table.rows.length, published[key].length, key);
      for (const [i, expected] of published[key].entries()) {
        const [index, ...totals] = expected;
        const row = table.rows[i];
        assert.deepEqual([row.id, row.name], clubs[index], key + " place " + (i + 1));
        assert.deepEqual([row.position, row.played, row.wins, row.draws, row.losses, row.goalsFor, row.goalsAgainst, row.points], totals, row.name);
        assert.equal(row.difference, totals[5] - totals[6]);
        if (!grouped) assert.deepEqual([row.imageUrl, row.uefaId], ["image-" + index, 500 + index]);
      }
    }
  });
}

test("Bulgaria recognizes the calendar, not the season label, and never needs the European decider to fill a group", async () => {
  for (const sample of samples.filter((s) => s.league === BULGARIA)) {
    const data = edition({ ...sample, season: "2031/2032" });
    const all = await get(data);
    assert.equal(all.format, "split", sample.season);
    const regular = data.records.length * (data.records.length - 1);
    const fixtures = data.fixtures.slice(0, -1);
    assert.deepEqual((await get({ ...data, fixtures })).tables, all.tables);
    for (const i of [0, regular - 1, regular, fixtures.length - 1]) {
      const hole = data.fixtures.filter((_, n) => n !== i);
      const partial = await get({ ...data, fixtures: hole });
      assert.ok(!partial.format && partial.tables[0].incomplete, sample.season + " missing " + i);
    }
    const extra = await get({ ...data, fixtures: [...fixtures, { ...fixtures.at(-1), id: "m_repeat" }] });
    assert.ok(!extra.format && extra.tables[0].incomplete, sample.season + " duplicate");
    const unknownClub = await get({ ...data, records: data.records.slice(1) });
    assert.ok(!unknownClub.format && unknownClub.tables[0].incomplete, sample.season + " missing club");
  }
});

test("Armenian annulments and awards, unequal totals and unproved results stay distinct", async () => {
  for (const sample of samples.filter((s) => s.league === ARMENIA)) {
    const data = edition(sample);
    const [first, ...rest] = data.fixtures.filter((m) => m.status !== "canceled");
    for (const fixtures of [rest, [...rest, { ...rest[0], id: first.id }], [...rest, { ...first, status: "postponed" }]]) {
      const result = await get({ ...data, fixtures });
      assert.ok(result.tables[0].incomplete, sample.season);
      assert.deepEqual(result.tables[0].rows.map((r) => r.id), data.records.map((r) => r.id));
    }
    const changed = data.records.map((r, i) => i ? r : { ...r, goals_for: r.goals_for + 1 });
    assert.ok((await get({ ...data, records: changed })).tables[0].incomplete);
  }
  const future = edition({ ...find(ARMENIA, 2025), season: "2031/2032" });
  assert.equal((await get(future)).tables[0].rows[8].name, "FC Ararat");
});

test("Spain never substitutes a semifinal for an identical missing league fixture, even without the playoff flag", async () => {
  const data = edition(find(SEGUNDA, 2025));
  const regular = data.fixtures.filter((f) => /^\d+$/.test(f.round_name));
  const finalDay = regular.at(-1);
  const playoff = { ...finalDay, day: "2026-06-05", id: "m_playoff", round_name: "1/2", has_playoff: false };
  assert.ok((await get({ ...data, fixtures: [...regular.slice(0, -1), playoff] })).tables[0].incomplete);
  const renamed = regular.map((f) => ({ ...f, round_name: "Regular Season - " + f.round_name }));
  assert.deepEqual((await get({ ...data, fixtures: renamed })).tables, (await get(data)).tables);
  const numeric = regular.map((f) => ({ ...f, round_name: Number(f.round_name) }));
  assert.deepEqual((await get({ ...data, fixtures: numeric })).tables, (await get(data)).tables);
  assert.ok((await get({ ...data, fixtures: [...regular.slice(0, -1), { ...playoff, round_name: "43" }] })).tables[0].incomplete);
});

test("the Bulgarian European group uses away goals in a two-club tie before overall goal difference", async () => {
  const sample = find(BULGARIA, 2025);
  const data = edition({ ...sample, season: "2031/2032" });
  const [arda, cherno] = sample.published.europe.slice(1, 3).map(([i]) => sample.clubs[i][0]);
  // Keep the 54-point tie and the four direct scores, but give Cherno More
  // the greater overall GD by making a win over another club more emphatic.
  const win = data.fixtures.find((g) => g.home_team_id === cherno && g.away_team_id !== arda && g.score_home > g.score_away);
  win.score_home += 10;
  const { tables } = await get(data);
  const [, sixth, seventh] = tables[1].rows;
  assert.ok(sixth.difference < seventh.difference);
  assert.deepEqual([sixth.id, seventh.id], [arda, cherno]);
});

test("current and supplied official tables keep their original order in all three competitions", async () => {
  for (const league of [ARMENIA, BULGARIA, SEGUNDA]) {
    const data = edition(find(league, 2025));
    for (const change of [{ is_current: true }, { source: "sportscore" }]) {
      const result = await get({ ...data, records: data.records.map((r) => ({ ...r, ...change })) });
      assert.ok(!result.format && !result.tables[0].incomplete);
      assert.deepEqual(result.tables[0].rows.map((r) => r.id), data.records.map((r) => r.id));
    }
  }
});


test("a surplus result, an inconsistent points total or a missing leg cannot certify a plain league", async () => {
  for (const league of [ARMENIA, SEGUNDA]) {
    const data = edition(find(league, 2025));
    const extra = { ...data.fixtures[0], id: "m_repeat", day: "2026-07-01" };
    assert.ok((await get({ ...data, fixtures: [...data.fixtures, extra] })).tables[0].incomplete);
    const changed = data.records.map((r, i) => i ? r : { ...r, points: r.points - 1 });
    assert.ok((await get({ ...data, records: changed })).tables[0].incomplete);
  }
  // An entire missing leg would leave every club with the same count.
  const short = edition({ ...find(ARMENIA, 2025), season: "2023/2024" });
  assert.ok((await get(short)).tables[0].incomplete);
});

test("Spain uses overall goal difference after tied direct points and goal difference, before direct goals scored", async () => {
  // A, B and C each have six points against one another and zero direct goal
  // difference. B and C scored more in those games, but A beat D by more.
  const sample = find(SEGUNDA, 2025);
  const games = [], totals = Array.from({ length: 4 }, (_, n) => [n, n + 1, 6, n === 3 ? 0 : 4, 0, n === 3 ? 6 : 2, 0, 0, n === 3 ? 0 : 12]);
  for (const [h, a, x, y] of [[0, 1, 1, 0], [0, 2, 1, 0], [1, 2, 4, 3], [0, 3, 5, 0], [1, 3, 3, 0], [2, 3, 1, 0]]) {
    games.push(["2032-01-01", h, a, x, y], ["2032-01-08", a, h, a === 3 ? y : x, a === 3 ? x : y]);
  }
  for (const [, h, a, x, y] of games) {
    totals[h][6] += x;
    totals[h][7] += y;
    totals[a][6] += y;
    totals[a][7] += x;
  }
  const data = edition({ ...sample, games, season: "2031/2032", published: { regular: totals } });
  const result = await get(data);
  assert.ok(!result.tables[0].incomplete);
  assert.deepEqual(result.tables[0].rows.map((r) => r.id), sample.clubs.slice(0, 4).map(([id]) => id));
});
