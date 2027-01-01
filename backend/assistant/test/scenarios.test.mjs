// « Et si… ? » on an invented season (fixtures/season.mjs): what the two tools answer, what they refuse, and that they ask
// for nothing the plan keeps back. Failure modes: FAILURE_MODES.md, section 9. The replays themselves: replay.test.mjs.
import { test } from "node:test";
import assert from "node:assert/strict";
import { createKeyring } from "../../account/src/pass.mjs";
import { createApi } from "../src/tools/api.mjs";
import { runTool } from "../src/tools/index.mjs";
import { createCatalogue } from "../src/tools/scope.mjs";
import { fakeApi, json } from "./fixtures/api.mjs";
import { CLUBS, MATCHES, PROJECTION, projectionOf, SEASON_ANSWERS, withResults } from "./fixtures/season.mjs";

const keyring = createKeyring({ current: "k1", keys: { k1: Buffer.alloc(32, 7) } });
function setup({ level = 3, instead } = {}) {
  const server = fakeApi({ instead });
  const api = createApi({ origin: "https://read.test", keyring, fetch: server.fetch, clock: () => 1_798_100_000 });
  return { ...server, context: { read: api.reader({ accountId: "acc-1", level }), catalogue: createCatalogue(), today: "2026-12-24" } };
}
const run = (name, input, options) => runTool(name, input, setup(options).context, { isDrawn: true });
const season = (hypotheses, options, rest) => run("simuler_saison", { hypotheses, ...rest }, options);
const win = (club, rest) => ({ club, resultat: "victoire", ...rest });
const published = (id) => PROJECTION.teams.find((t) => t.id === id);
const [AUE, BONN, , , EMDEN] = CLUBS.map((c) => c.id);
const calendar = (rows, projection = PROJECTION) => ({
  instead: (url) => {
    if (url.pathname === "/api/fixtures") return json({ data: { matches: rows }, pagination: { nextCursor: null } });
    if (url.pathname === "/api/forecasts/season") return json(projection);
    return null;
  },
});

test("a club's next matches won: which ones, how likely, and the season before and after", async () => {
  const { ok, value, chart } = await season([win("Bonn", { prochains: 3 })]);
  assert.ok(ok, JSON.stringify(value));
  const own = MATCHES.filter((m) => m.status === "not_started" && [m.home_team.id, m.away_team.id].includes(BONN)).slice(0, 3);
  assert.deepEqual(value.matchs.map((m) => m.match), own.map((m) => m.id));
  assert.ok(value.matchs.every((m) => m.impose === "victoire : Bonn"));
  const chance = own.reduce((total, m) => total * m.forecast[m.home_team.id === BONN ? "home" : "away"], 1);
  assert.equal(value.chance_que_tout_arrive_pourcent, Math.round(chance * 1000) / 10);
  const [bonn] = value.clubs;
  assert.equal(bonn.id, BONN);
  // Before is the published projection, to the digit (X1).
  assert.equal(bonn.points_projetes.avant, Math.round(published(BONN).projectedPoints * 10) / 10);
  assert.equal(bonn.chances_pourcent.champion.avant, Math.round(published(BONN).places[0] * 1000) / 10);
  assert.ok(bonn.points_projetes.apres > bonn.points_projetes.avant && bonn.chances_pourcent.champion.apres > bonn.chances_pourcent.champion.avant);
  assert.equal(bonn.points_apres_ces_matchs, bonn.points + 9);
  // The chart holds the same figures, before beside after.
  assert.deepEqual([chart.rows[0].name, chart.rows[0].before.at(-1), chart.rows[0].values.at(-1)], ["Bonn", bonn.points_projetes.avant, bonn.points_projetes.apres]);
});

test("X3: after every result is imposed, the answer and chart give exactly the points earned", async () => {
  for (const [resultat, points] of [["victoire", 3], ["nul", 1], ["defaite", 0]]) {
    const { ok, value, chart } = await season([{ club: "Bonn", resultat, prochains: 60 }]);
    assert.ok(ok, JSON.stringify(value));
    const [bonn] = value.clubs;
    const final = bonn.points + points * value.matchs_imposes;
    assert.equal(bonn.points_projetes.avant, published(BONN).projectedPoints);
    assert.equal(bonn.points_apres_ces_matchs, final);
    assert.equal(bonn.points_projetes.apres, final, resultat);
    assert.equal(chart.rows[0].values.at(-1), final, resultat);
  }
});

test("X3: an opponent whose results were all imposed has no points left to gain", async () => {
  const { ok, value } = await season(CLUBS.filter((c) => c.id !== BONN).map((c) => win(c.name, { adversaire: "Bonn" })));
  assert.ok(ok, JSON.stringify(value));
  const bonn = value.clubs.find((c) => c.id === BONN);
  assert.equal(bonn.points_projetes.apres, bonn.points);
});

test("X3: a published offset cannot add or remove points beyond the remaining fixtures", async () => {
  for (const offset of [-3, 3]) {
    const teams = PROJECTION.teams.map((t) => t.id === BONN ? { ...t, projectedPoints: t.projectedPoints + offset } : t);
    const { value } = await season([win("Bonn", { prochains: 4 })], {
      instead: (url) => url.pathname === "/api/forecasts/season" ? json({ ...PROJECTION, teams }) : null,
    });
    const [bonn] = value.clubs;
    assert.equal(bonn.points_projetes.avant, published(BONN).projectedPoints + offset);
    assert.ok(bonn.points_projetes.apres >= bonn.points + 12 && bonn.points_projetes.apres <= bonn.points + 15);
  }
});

test("X4: one champion across the whole field, in the answer and the chart", async () => {
  const { value, chart } = await season([win("Bonn", { prochains: 60 })]);
  assert.equal(value.clubs.length, CLUBS.length);
  assert.equal(chart.measures[0].key, "champion");
  assert.equal(value.clubs.reduce((s, c) => s + (c.chances_pourcent.champion?.apres ?? 0), 0), 100);
  assert.equal(chart.rows.reduce((s, c) => s + c.values[0], 0), 100);
});

test("X1: a narrow title race still reflects the published odds after the results are imposed", async () => {
  const race = async (delta) => {
    // Exchange equal shares of first and second place to keep both columns and both clubs at 100%.
    const teams = PROJECTION.teams.map((team) => {
      const shift = team.id === BONN ? delta : team.id === AUE ? -delta : 0;
      const [first, second, ...rest] = team.places;
      return { ...team, places: [first + shift, second - shift, ...rest] };
    });
    const { value } = await season([win("Bonn", { prochains: 60 })], {
      instead: (url) => url.pathname === "/api/forecasts/season" ? json({ ...PROJECTION, teams }) : null,
    });
    return value.clubs[0].chances_pourcent.champion;
  };
  const low = await race(-0.02), high = await race(0.02);
  assert.ok(low.avant < high.avant && low.apres < high.apres, JSON.stringify({ low, high }));
});

test("X7: no title race is published when the projection omits a club from the calendar", async () => {
  const partial = { ...PROJECTION, teams: PROJECTION.teams.filter((team) => team.id !== EMDEN) };
  const { ok, value } = await season([win("Bonn")], { instead: (url) => url.pathname === "/api/forecasts/season" ? json(partial) : null });
  assert.equal(ok, false);
  assert.match(value.erreur, /ne peut pas être rejouée/);
});

test("X7: a missing match or score cannot be presented as a more recent table", async (t) => {
  const upcoming = MATCHES.find((m) => m.status === "not_started" && m.away_team.id === BONN);
  const won = MATCHES.find((m) => m.home_team.id === BONN && m.score_home > m.score_away);
  for (const [why, rows] of [
    ["missing upcoming match", MATCHES.filter((m) => m !== upcoming)],
    ["missing win", MATCHES.filter((m) => m !== won)],
    ["missing score", MATCHES.map((m) => m === won ? { ...m, score_away: null } : m)],
  ]) await t.test(why, async () => {
    const { ok, value, chart } = await season([win("Bonn", { prochains: 60 })], calendar(rows));
    assert.equal(ok, false, JSON.stringify(value.clubs?.[0]));
    assert.match(value.erreur, /calendrier.*incomplet/);
    assert.equal(chart, undefined);
  });
  const absence = await run("simuler_transfert", { joueur: "p_wtf1A0" }, calendar(MATCHES.filter((m) => m !== upcoming)));
  assert.equal(absence.ok, false);
  assert.match(absence.value.erreur, /calendrier.*incomplet/);
});

test("X7: another scheduled meeting is legitimate, and a playoff forecast is outside the replay", async () => {
  const next = MATCHES.find((m) => m.status === "not_started" && m.away_team.id === BONN);
  const repeated = [...MATCHES, { ...next, id: "m_repeat", date: "2027-01-03" }];
  const all = await season([win("Bonn", { prochains: 60 })], calendar(repeated, projectionOf(repeated)));
  assert.equal(all.value.matchs_imposes, 6);
  const regular = MATCHES.filter((m) => m !== next);
  const projection = projectionOf(regular);
  // The API's next five matches can include a knockout game in the same edition.
  for (const team of projection.teams) team.next.matches = 5;
  const phase = await season([win("Bonn", { prochains: 60 })], calendar([...regular, { ...next, has_playoff: true }], projection));
  assert.equal(phase.value.matchs_imposes, 4);
});

test("a last-day winner on goal difference ranks first on each plan", async () => {
  const rows = withResults(12);
  const schedule = calendar(rows, projectionOf(rows));
  for (const level of [3, 1]) {
    const { ok, value } = await season([win("Bonn")], { ...schedule, level });
    assert.ok(ok, JSON.stringify(value));
    const [bonn, aue] = [BONN, AUE].map((id) => value.clubs.find((c) => c.id === id));
    assert.deepEqual([bonn.points_projetes.apres, aue.points_projetes.apres], [25, 25]);
    if (level === 3) assert.deepEqual([bonn.chances_pourcent.champion.apres, aue.chances_pourcent.champion.apres], [100, 0]);
    else assert.equal(bonn.chances_pourcent, undefined);
    assert.deepEqual([bonn.rang_projete.apres, aue.rang_projete.apres], [1, 2]);
  }
});

test("X4: a result outside the title race leaves that entire race at its published chances", async () => {
  const rows = withResults(6), projection = projectionOf(rows, 0, 2);
  for (const delta of [0, -0.02, 0.02]) {
    const teams = projection.teams.map((team) => {
      const shift = team.id === BONN ? delta : team.id === AUE ? -delta : 0;
      const [first, second, ...rest] = team.places;
      return { ...team, places: [first + shift, second - shift, ...rest] };
    });
    const { ok, value } = await season([win("Celle", { adversaire: "Emden" })], calendar(rows, { ...projection, teams }));
    assert.ok(ok, JSON.stringify(value));
    for (const c of value.clubs.filter((c) => [AUE, BONN].includes(c.id))) {
      const title = c.chances_pourcent.champion;
      assert.equal(title.apres, title.avant, c.club);
    }
  }
});

test("X8: a corrected score at the same match count invalidates the old projection", async () => {
  const corrected = MATCHES.with(1, { ...MATCHES[1], score_home: 1 });
  const { ok, value } = await season([win("Bonn")], calendar(corrected));
  assert.ok(ok, JSON.stringify(value));
  assert.equal(value.clubs[0].points, 8);
  assert.ok(Math.abs(value.clubs[0].points_projetes.avant - 17.15) <= 0.051);
  assert.match(value.remarque, /recalculé/);
});

test("X8: a deduction already in the published points is not a newer result", async () => {
  const teams = PROJECTION.teams.map((team) => team.id === BONN ? { ...team, points: team.points - 2, projectedPoints: team.projectedPoints - 2 } : team);
  const rows = [{ id: BONN, wins: 3, draws: 1, losses: 1, played: 5, points: 8, deducted: 2 }];
  const { value } = await season([win("Bonn")], {
    instead: (url) => url.pathname === "/api/standings" ? json({ source: "Vega", tables: [{ rows }] }) : calendar(MATCHES, { ...PROJECTION, teams }).instead(url),
  });
  assert.equal(value.clubs[0].points, 8);
  assert.equal(value.clubs[0].points_projetes.avant, 17.3);
  assert.equal(value.remarque, undefined);
});

test("X5: wishes for one club follow each other, and one match cannot end in two ways", async () => {
  const { value } = await season([win("Aue", { prochains: 2 }), { club: "Aue", resultat: "nul" }, { club: "Fulda", resultat: "defaite", adversaire: "Bonn" }]);
  assert.equal(value.matchs_imposes, 4);
  assert.deepEqual(value.matchs.map((m) => m.date), value.matchs.map((m) => m.date).toSorted());
  assert.equal(value.clubs.find((c) => c.id === AUE).points_apres_ces_matchs - value.clubs.find((c) => c.id === AUE).points, 7);
  assert.equal(value.matchs.find((m) => m.rencontre.includes("Fulda") && m.rencontre.includes("Bonn")).impose, "victoire : Bonn");
  const both = await season([win("Aue", { adversaire: "Fulda" }), win("Fulda", { adversaire: "Aue" })]);
  assert.equal(both.ok, false);
  assert.match(both.value.erreur, /se contredisent/);
  // The same thing said from both sides is one wish.
  assert.equal((await season([win("Aue", { adversaire: "Fulda" }), { club: "Fulda", resultat: "defaite", adversaire: "Aue" }])).value.matchs_imposes, 1);
  // « Tous ses matchs »: those left, no more.
  assert.equal((await season([win("Aue", { prochains: 60 })])).value.matchs_imposes, 5);
  assert.match((await season([win("Aue", { prochains: 60 }), win("Aue")])).value.erreur, /déjà un résultat/);
});

test("X5: three wins with only two matches left is refused, while two or all are played", async () => {
  const first = { club: "Aue", resultat: "nul", prochains: 3 };
  const { ok, value, chart } = await season([first, win("Aue", { prochains: 3 })]);
  assert.equal(ok, false);
  assert.match(value.erreur, /Aue/);
  assert.match(value.erreur, /2 matchs/);
  assert.equal(chart, undefined);
  for (const prochains of [2, 60]) {
    const replay = await season([first, win("Aue", { prochains })]);
    assert.equal(replay.value.matchs_imposes, 5);
    assert.equal(replay.value.matchs.filter((m) => m.impose === "victoire : Aue").length, 2);
  }
});

test("X5: the count is limited to the named opponent", async () => {
  const { ok, value } = await season([win("Aue", { adversaire: "Fulda", prochains: 2 })]);
  assert.equal(ok, false);
  assert.match(value.erreur, /1 match/);
  assert.match(value.erreur, /Fulda/);
});

test("X5: once both clubs name their meeting, the next wish for either starts after it", async () => {
  const meeting = [win("Aue", { adversaire: "Fulda" }), { club: "Fulda", resultat: "defaite", adversaire: "Aue" }];
  for (const club of ["Aue", "Fulda"]) {
    const { ok, value } = await season([...meeting, { club, resultat: "nul", prochains: 4 }]);
    assert.ok(ok, JSON.stringify(value));
    assert.equal(value.matchs_imposes, 5);
    assert.equal(value.matchs.filter((m) => m.impose === "match nul").length, 4);
  }
});

test("what cannot be replayed is refused in words", async () => {
  assert.match((await season([win("Paris")], undefined, { competition: "Bundesliga" })).value.erreur, /ne joue pas Bundesliga/);
  const unknown = await season([win("Bonn")], { instead: (url) => (url.pathname === "/api/forecasts/season" ? json({ error: { code: "NOT_FOUND" } }, 404) : null) });
  assert.match(unknown.value.erreur, /ne projette pas/);
  const over = MATCHES.map((m) => (m.status === "finished" ? m : { ...m, status: "finished", score_home: 1, score_away: 0 }));
  const finished = await season([win("Bonn")], { instead: (url) => (url.pathname === "/api/fixtures" ? json({ data: { matches: over }, pagination: { nextCursor: null } }) : null) }, { competition: "Bundesliga" });
  assert.match(finished.value.erreur, /plus de match à jouer/);
  // Two stages under one name: the calendar and the projection do not count the same season (X7).
  const doubled = { ...PROJECTION, teams: PROJECTION.teams.map((t) => ({ ...t, projectedPoints: t.projectedPoints + 6 })) };
  const other = await season([win("Bonn")], { instead: (url) => (url.pathname === "/api/forecasts/season" ? json(doubled) : null) });
  assert.match(other.value.erreur, /ne peut pas être rejouée/);
  assert.equal((await run("simuler_saison", { hypotheses: [] })).ok, false);
});

test("X8: a result in since the projection: before is today's own replay, and the answer says so", async () => {
  const next = MATCHES.findIndex((m) => m.status === "not_started");
  const rows = MATCHES.map((m, i) => (i === next ? { ...m, status: "finished", score_home: 1, score_away: 0 } : m));
  const { value } = await season([win("Bonn")], { instead: (url) => (url.pathname === "/api/fixtures" ? json({ data: { matches: rows }, pagination: { nextCursor: null } }) : null) });
  assert.match(value.remarque, /recalculé/);
  assert.equal((await season([win("Bonn")])).value.remarque, undefined);
});

test("X9: a match put off keeps its place in the season, once", async () => {
  const next = MATCHES.findIndex((m) => m.status === "not_started");
  const { rates: _, forecast: __, ...late } = { ...MATCHES[next], status: "postponed" };
  const answer = (rows) => ({ instead: (url) => (url.pathname === "/api/fixtures" ? json({ data: { matches: rows }, pagination: { nextCursor: null } }) : null) });
  const club = late.home_team.name;
  // Without a date nor a forecast, it is still to be played.
  const alone = await season([win(club, { prochains: 60 })], answer(MATCHES.with(next, late)));
  assert.ok(alone.ok, JSON.stringify(alone.value));
  assert.equal(alone.value.matchs_imposes, 5);
  assert.equal(alone.value.chance_que_tout_arrive_pourcent, undefined);
  // Written again under a new number, the old row goes.
  const again = await season([win(club, { prochains: 60 })], answer([...MATCHES.with(next, late), { ...MATCHES[next], id: "m_newdat", date: "2027-05-30" }]));
  assert.equal(again.value.matchs_imposes, 5);
});

test("X9: two unsettled copies of the same fixture impose one result", async () => {
  const i = MATCHES.findIndex((m) => m.status === "not_started" && m.away_team.id === BONN);
  const late = { ...MATCHES[i], status: "postponed" };
  for (const status of ["postponed", "suspended", "in_play"]) {
    const rows = [...MATCHES.with(i, late), { ...late, id: "m_copy01", status }];
    const { ok, value } = await season([win("Bonn", { prochains: 60 })], calendar(rows));
    assert.ok(ok, JSON.stringify(value));
    assert.deepEqual([value.matchs_imposes, value.clubs[0].points_projetes.apres], [5, 25]);
  }
});
test("X10: what the plan keeps back is neither asked for nor shown", async () => {
  const { context, asked } = setup({ level: 1 });
  const { value, chart } = await runTool("simuler_saison", { hypotheses: [win("Bonn", { prochains: 3 })] }, context, { isDrawn: true });
  assert.ok(value.clubs.every((c) => !c.chances_pourcent && c.points_projetes));
  assert.match(value.reserve, /Plus/);
  assert.deepEqual(chart.measures.map((m) => m.key), ["projectedPoints"]);
  assert.equal(asked.some((a) => a.query.has("depth")), false);
});

// In March, the league has begun its calendar year. The European cup is still in the site's season.
function march() {
  const site = "2025/2026", own = "2026/2027", league = "l_bundes", cup = "l_europe";
  const manifest = {
    defaultSeason: site,
    clubsAhead: { season: own, clubs: CLUBS.map((c) => c.id) },
    seasons: [
      { id: site, chunks: [{ leagueId: cup, meta: { startDate: "2025-08-03" } }] },
      { id: own, chunks: [{ leagueId: league, meta: { startDate: "2026-03-01" } }, { leagueId: cup, meta: { startDate: "2026-08-01" } }] },
    ],
    competitions: [
      { id: league, name: "Eliteserien", country: "NOR", seasons: ["2025", "2026"] },
      { id: cup, name: "Champions League", country: "INT", seasons: [site, own] },
    ],
  };
  const { context, asked } = setup({ instead: ({ pathname, searchParams: q }) => {
    if (pathname === "/api/dashboard/manifest") return json(manifest);
    if (pathname === "/api/read/club" && q.get("season") !== own) return json({ data: { fixtures: [], competitions: [] } });
    if (pathname === "/api/read/player" && q.get("season") !== own) return json({ data: { fixtures: [], appearances: [] } });
    if (pathname === "/api/forecasts/season") {
      const expected = q.get("competition") === cup ? site : own;
      return q.get("season") === expected ? json({ ...PROJECTION, season: expected }) : json({}, 404);
    }
    if (pathname === "/api/fixtures") return json({ data: { matches: q.get("seasons") === (q.get("league") === cup ? site : "2026") ? MATCHES : [] }, pagination: {} });
  } });
  context.today = "2026-03-20";
  return { context, asked };
}

test("the league replay follows a club already playing next season, but its European cup stays put", async (t) => {
  for (const competition of [undefined, "Eliteserien", "Champions League"]) await t.test(competition ?? "inferred league", async () => {
    const { context } = march();
    const { ok, value } = await runTool("simuler_saison", { hypotheses: [win(BONN, { prochains: 60 })], competition }, context);
    assert.ok(ok, JSON.stringify(value));
    assert.equal(value.saison, competition === "Champions League" ? "2025/2026" : "2026/2027");
    assert.equal(value.matchs_imposes, 5);
  });
});

test("a transfer and an absence follow the player's calendar-year season", async () => {
  for (const club of [undefined, BONN]) {
    const { context, asked } = march();
    const { ok, value } = await runTool("simuler_transfert", { joueur: "p_wtf5A0", club }, context);
    assert.ok(ok, JSON.stringify(value));
    assert.equal(value.saison, "2026/2027");
    assert.equal(value.joueur.club, "Emden");
    for (const { path, query } of asked)
      if (["/api/read/players", "/api/read/club", "/api/forecasts/swap", "/api/forecasts/season"].includes(path)) assert.equal(query.get("season"), value.saison, path);
  }
});

test("a named replacement still reaches the swap when he falls beyond the first twenty", async () => {
  for (const count of [16, 17, 57]) {
    const { context, asked } = setup({ instead: ({ pathname, searchParams: q }) => {
      if (pathname !== "/api/read/players" || q.get("playedFor") !== BONN) return null;
      const { players } = SEASON_ANSWERS[pathname](q).data;
      const extra = Array.from({ length: count }, (_, i) => ({ id: `p_extra${i}`, name: `Extra ${i}`, profile: { minutes: 800 } }));
      const roster = [...players, ...extra].sort((a, b) => b.profile.minutes - a.profile.minutes);
      const limit = Number(q.get("limit")), page = Number(q.get("page"));
      return json({ data: { players: roster.slice((page - 1) * limit, page * limit) }, pagination: { page, limit, total: roster.length }, meta: { generation: "g1" } });
    } });
    const input = { joueur: "p_wtf5A0", club: BONN, a_la_place_de: "p_wtf2B0" };
    const { ok, value } = await runTool("simuler_transfert", input, context);
    assert.ok(ok, JSON.stringify(value));
    assert.equal(value.a_la_place_de.id, input.a_la_place_de);
    const lists = asked.filter((r) => r.query.has("candidates")).map((r) => r.query.get("candidates").split(","));
    assert.ok(lists.some((ids) => ids.includes(input.a_la_place_de)));
    assert.ok(lists.every((ids) => ids.length <= 20));
  }
});

test("a transfer: his chance to start, whose place he takes, and the season with him", async () => {
  const { ok, value, chart } = await run("simuler_transfert", { joueur: "p_wtf5A0", club: "Aue" });
  assert.ok(ok, JSON.stringify(value));
  assert.equal(value.joueur.club, "Emden");
  assert.ok(value.la_bas.chance_d_etre_titulaire_pourcent >= 3);
  assert.deepEqual(value.la_bas.par_90_minutes.buts, { aujourd_hui: 0.41, la_bas: 0.35, entre: [0.2, 0.5] });
  // The one who starts, not the second who plays little.
  assert.equal(value.a_la_place_de.nom, "A. Aue");
  assert.ok(value.ce_que_le_club_gagne.elo < 0, "a weaker striker costs points");
  const [aue, emden] = value.fin_de_saison.clubs;
  assert.deepEqual([aue.id, emden.id], [AUE, EMDEN]);
  assert.ok(aue.points_projetes.apres < aue.points_projetes.avant);
  // Both play this league: his own club goes on without him.
  assert.equal(value.son_club_sans_lui.remplace_par.nom, "B. Emden");
  assert.ok(emden.points_projetes.apres < emden.points_projetes.avant);
  assert.equal(chart.rows[0].name, "Aue");
  assert.ok(!/INTERDIT|37/.test(JSON.stringify([value.la_bas, value.joueur])), "his price stays out");
});

test("international appearances alone cannot supply a club for a transfer or an absence", async () => {
  const { context, asked } = setup({
    instead: (url) => {
      if (url.pathname !== "/api/read/player") return null;
      const { data } = SEASON_ANSWERS[url.pathname](url.searchParams);
      return json({ data: { ...data, appearances: data.appearances.filter((a) => a.teamId === "t_german") } });
    },
  });
  for (const club of [undefined, "Bonn"]) {
    const { ok, value } = await runTool("simuler_transfert", { joueur: "p_wtf5A0", club }, context);
    assert.equal(ok, false);
    assert.match(value.erreur, /Aucun match de ce joueur avec un club/);
  }
  assert.equal(asked.some((a) => a.path === "/api/read/players"), false);
});

test("a player gone or injured: his club without him, and whom he can be compared with", async () => {
  const { value } = await run("simuler_transfert", { joueur: "p_wtf1A0" });
  assert.equal(value.a_la_place_de, undefined);
  assert.equal(value.son_club_sans_lui.remplace_par.nom, "B. Aue");
  assert.ok(value.fin_de_saison.clubs[0].points_projetes.apres < value.fin_de_saison.clubs[0].points_projetes.avant);
  assert.match(value.fin_de_saison.hypothese, /ne joue plus/);
  // A keeper is compared with nobody here: said, and nothing invented.
  const keeper = await run("simuler_transfert", { joueur: "p_wtf6G0", club: "Bonn" });
  assert.ok(keeper.ok);
  assert.match(keeper.value.remarque, /non mesuré/);
  assert.equal(keeper.value.fin_de_saison, undefined);
  assert.equal(keeper.chart, undefined);
  assert.match((await run("simuler_transfert", { joueur: "p_wtf1A0", club: "Aue" })).value.erreur, /joue déjà/);
  const named = await run("simuler_transfert", { joueur: "p_wtf5A0", club: "Bonn", a_la_place_de: "p_wtf2B0" });
  assert.equal(named.value.a_la_place_de.nom, "B. Bonn");
  assert.match((await run("simuler_transfert", { joueur: "p_wtf5A0", club: "Bonn", a_la_place_de: "p_wtf2D0" })).value.erreur, /même poste/);
});

test("X10: a transfer is reserved: refused before anything else is read", async () => {
  const { context, asked } = setup({ level: 2, instead: (url) => (url.pathname.startsWith("/api/forecasts/s") && url.pathname !== "/api/forecasts/season" ? json({ error: { code: "PLAN", minimumLevel: 3 } }, 403) : null) });
  const { ok, value } = await runTool("simuler_transfert", { joueur: "p_wtf5A0", club: "Fulda" }, context);
  assert.deepEqual([ok, value.reserve], [false, true]);
  assert.match(value.erreur, /Pro/);
  assert.equal(asked.some((a) => a.path === "/api/read/players" || a.path === "/api/fixtures"), false);
});
