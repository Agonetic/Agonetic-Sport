// « Et si… ? » on an invented season (fixtures/season.mjs): what the two tools answer, what they refuse, and that they ask
// for nothing the plan keeps back. Failure modes: FAILURE_MODES.md, section 9. The replays themselves: replay.test.mjs.
import { test } from "node:test";
import assert from "node:assert/strict";
import { createKeyring } from "../../account/src/pass.mjs";
import { createApi } from "../src/tools/api.mjs";
import { runTool } from "../src/tools/index.mjs";
import { createCatalogue } from "../src/tools/scope.mjs";
import { fakeApi, json } from "./fixtures/api.mjs";
import { CLUBS, MATCHES, PROJECTION } from "./fixtures/season.mjs";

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

test("X10: what the plan keeps back is neither asked for nor shown", async () => {
  const { context, asked } = setup({ level: 1 });
  const { value, chart } = await runTool("simuler_saison", { hypotheses: [win("Bonn", { prochains: 3 })] }, context, { isDrawn: true });
  assert.ok(value.clubs.every((c) => !c.chances_pourcent && c.points_projetes));
  assert.match(value.reserve, /Plus/);
  assert.deepEqual(chart.measures.map((m) => m.key), ["projectedPoints"]);
  assert.equal(asked.some((a) => a.query.has("depth")), false);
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
