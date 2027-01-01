// The tools on the real read API: its handler (backend/api) on the seeded base of its own suite, behind the real
// gate and paywall table. What fixtures/api.mjs invents, this holds to what the API answers.
//
//   VEGA_V2_API_NODE_TEST_DSN=postgresql://<owner>@127.0.0.1:5432/vega_v2_api_node_test node --test test/tools-contract.test.mjs
//
// Needs `npm ci` in backend/api too, and a python3 with backend/requirements.txt for the seed.
import { test } from "node:test";
import assert from "node:assert/strict";
import { ACCESS_RULES } from "../../account/src/access-rules.mjs";
import { compileRules, decide } from "../../account/src/gate.mjs";
import { createKeyring, verifyPass } from "../../account/src/pass.mjs";
import { createApi } from "../src/tools/api.mjs";
import { runTool, TOOLS } from "../src/tools/index.mjs";
import { createCatalogue } from "../src/tools/scope.mjs";

const skip = !process.env.VEGA_V2_API_NODE_TEST_DSN && "requires VEGA_V2_API_NODE_TEST_DSN (local vega_v2_api_node_test)";
// Its hooks seed the base before the first test: loaded only with a base, pg being backend/api's own.
const { context } = skip ? {} : await import("../../api/test/context.mjs");
const NOW = Date.parse("2025-09-04T12:00:00Z") / 1000;
const keyring = createKeyring({ current: "k1", keys: { k1: Buffer.alloc(32, 7) } });
const rules = compileRules(ACCESS_RULES);

function setup(level = 3) {
  const refused = [];
  const api = createApi({
    origin: "https://api.test",
    keyring,
    clock: () => NOW,
    async fetch(url, { headers }) {
      assert.equal(verifyPass(headers["x-vega-pass"], keyring, NOW).level, level);
      const { pathname, searchParams } = new URL(url);
      const gate = decide({ method: "GET", path: pathname, params: [...searchParams.keys()], headers }, { rules, keyring, now: NOW });
      const response = gate.action === "respond" ? new Response(gate.body, { status: gate.status }) : await context.handle(new Request(url, { headers }));
      if (!response.ok) refused.push(`${response.status} ${new URL(url).pathname}${new URL(url).search}`);
      return response;
    },
  });
  return { refused, context: { read: api.reader({ accountId: "acc-1", level }), catalogue: createCatalogue(), today: "2025-09-04", redistributes: true } };
}

/** Each tool, what it is asked, and a field its answer holds on the seeded base. */
const CALLS = [
  ["rechercher", { texte: "durand" }, (v) => v.joueurs[0].id === "p_aaaab1"],
  ["rechercher", { texte: "olympique" }, (v) => v.clubs[0].id === "t_aaaaa1" && v.clubs[0].competition === "Ligue 1"],
  ["fiche_joueur", { joueur: "p_aaaab1" }, (v) => v.saison_total.buts === 2 && v.derniers_matchs.length === 3 && v.score_agonetic.score > 0],
  ["fiche_club", { club: "t_aaaaa1" }, (v) => v.nom === "Olympique Été" && v.competitions[0].bilan.joues === 3 && v.derniers_matchs.length === 3],
  ["match", { match: "m_aaaaa1" }, (v) => v.score === "2-0" && v.evenements.length > 0],
  ["match", { match: "m_aaaaa6" }, (v) => v.statut === "à venir" && !v.score],
  ["calendrier", { competition: "Ligue 1" }, (v) => v.matchs[0].match === "m_aaaaa6"],
  ["calendrier", { club: "t_aaaaa1", statut: "joues" }, (v) => v.matchs.length === 3 && v.matchs[0].date > v.matchs[2].date],
  ["calendrier", { club: "t_aaaaa1", adversaire: "t_aaaaa2" }, (v) => v.matchs[0].score === "2-0"],
  ["classement", { competition: "Ligue 1" }, (v) => v.tableaux[0].clubs[0].rang === 1],
  ["classement_agonetic", { liste: "joueurs" }, (v) => v.lignes[0].score > 0],
  ["classement_agonetic", { liste: "clubs" }, (v) => v.lignes[0].elo > 0],
  ["classement_agonetic", { liste: "selections" }, (v) => v.selections_classees === 0],
  ["meilleurs_joueurs", { statistique: "buts", competitions: ["ligue 1"] }, (v) => v.joueurs[0].buts === 3 && v.joueurs[0].minutes > 0],
  ["meilleurs_joueurs", { statistique: "forme" }, (v) => v.saison === "2025/2026"],
  ["prevision_match", { match: "m_aaaaa6" }, (v) => Math.abs(v.chances_pourcent.domicile + v.chances_pourcent.nul + v.chances_pourcent.exterieur - 100) < 0.2],
  ["prevision_saison", { competition: "Ligue 1" }, (v) => v.clubs[0].points_projetes > 0],
  ["ballon_or", {}, (v) => v.lignes[0].note > 0],
  ["chercher_joueurs", { criteres: ["buts", "tirs"], minutes_minimum: 90, partout: true }, (v) => v.joueurs_retenus > 0 && v.joueurs[0].valeurs.buts >= 0 && v.joueurs[0].moyenne >= 0],
  ["analyser_club", { club: "t_aaaaa1", sujet: "buts_marques" }, (v) => v.matchs === 3 && v.chiffres.buts_marques.club > 0 && v.chiffres.buts_marques.rang >= 1],
  ["joueurs_ressemblants", { joueur: "p_aaaab1", limite: 5 }, (v) => Array.isArray(v.joueurs) && v.joueurs[0].ressemblance >= 0],
  ["comparer_joueurs", { joueurs: ["p_aaaab1", "p_aaaab3"], criteres: ["buts"], minutes_minimum: 90 }, (v) => v.joueurs.length === 2],
];
// « Et si… » (section 9): the seeded projection knows two clubs of the four, so the season is refused rather than replayed.
const WHAT_IF = [
  ["simuler_saison", { hypotheses: [{ club: "t_aaaaa2", resultat: "victoire" }] }],
  ["simuler_transfert", { joueur: "p_aaaab1", club: "t_aaaaa2" }],
];

test("every tool reads the real API without a refused request", { skip }, async () => {
  for (const [name, input, holds] of CALLS) {
    const { refused, context: asked } = setup();
    const { ok, value } = await runTool(name, input, asked);
    assert.ok(ok && holds(value), `${name} ${JSON.stringify(input)}: ${JSON.stringify(value)}`);
    // A 404 is an answer (no probable line-up, no grade); a 400 is a parameter the API does not know.
    assert.deepEqual(refused.filter((line) => !line.startsWith("404")), [], name);
    assert.ok(!/https?:|image|market|contract|odds|foot"/i.test(JSON.stringify(value)), `${name}: ${JSON.stringify(value)}`);
  }
});

test("« et si »: both simulations ask the real API only what it knows, and say what they cannot measure", { skip }, async () => {
  const answers = { 1: [], 2: [], 3: [] };
  for (const level of [1, 2, 3])
    for (const [name, input] of WHAT_IF) {
      const { refused, context: asked } = setup(level);
      const { ok, value } = await runTool(name, input, asked);
      answers[level].push(ok ? value : value.erreur);
      assert.deepEqual(refused.filter((line) => !/^(404|403)/.test(line)), [], name);
      assert.ok(!/https?:|image|market|contract|odds|foot"/i.test(JSON.stringify(value)), JSON.stringify(value));
    }
  for (const level of [1, 2, 3]) assert.match(answers[level][0], /^La saison de Ligue 1 ne peut pas être rejouée ici/);
  assert.deepEqual([answers[1][1], answers[2][1]], Array(2).fill("Donnée réservée à l'offre Pro."));
  const { joueur, club, son_club_sans_lui: left, remarque } = answers[3][1];
  assert.deepEqual([joueur.id, club.id, left.remplace_par.id], ["p_aaaab1", "t_aaaaa2", "p_aaaab2"]);
  assert.ok(left.ce_que_le_club_gagne.elo < 0);
  assert.match(remarque, /non mesuré/);
});

test("every statistic, base and position the schema offers is one the API ranks", { skip }, async () => {
  const { statistique, base, poste } = TOOLS.meilleurs_joueurs.input.shape;
  const asked = [...statistique.options.map((s) => ({ statistique: s })), ...base.unwrap().options.map((b) => ({ statistique: "buts", base: b, minutes_minimum: 90 })), ...poste.unwrap().options.map((p) => ({ statistique: "buts", poste: p, ordre: "croissant" }))];
  for (const input of asked) {
    const { refused, context: with_ } = setup();
    const { ok, value } = await runTool("meilleurs_joueurs", input, with_);
    assert.ok(ok, `${JSON.stringify(input)}: ${JSON.stringify(value)}`);
    assert.deepEqual(refused, [], JSON.stringify(input));
  }
  for (const position of TOOLS.classement_agonetic.input.shape.poste.unwrap().options) {
    const { refused, context: with_ } = setup();
    await runTool("classement_agonetic", { liste: "joueurs", poste: position }, with_);
    // 404: a position the API knows, held by nobody in the seeded base.
    assert.deepEqual(refused.filter((line) => !line.startsWith("404")), [], position);
  }
});

/** A scout's work and the inquiry on a club are Plus from the first line: no part of them answers a free account. */
const PLUS = new Set(["chercher_joueurs", "joueurs_ressemblants", "comparer_joueurs", "analyser_club"]);

test("a free account: every tool answers behind the real gate, and what a plan opens stays out", { skip }, async () => {
  for (const [name, input, holds] of CALLS) {
    const { refused, context: asked } = setup(1);
    const { ok, value } = await runTool(name, input, asked);
    if (PLUS.has(name)) {
      assert.deepEqual([ok, value], [false, { erreur: "Donnée réservée à l'offre Plus.", reserve: true }], name);
      assert.ok(refused.length && refused.every((line) => line.startsWith("403")), `${name}: refused by the gate itself`);
      continue;
    }
    assert.ok(ok && holds(value), `${name}: ${JSON.stringify(value)}`);
    assert.deepEqual(refused.filter((line) => !line.startsWith("404")), [], name);
    assert.ok(!/buts_attendus|scores_|chances_pourcent":\{"champion|recuperations/.test(JSON.stringify(value)), JSON.stringify(value));
  }
  const refusals = { 1: [], 2: [] };
  for (const level of [1, 2])
    for (const statistique of TOOLS.meilleurs_joueurs.input.shape.statistique.options) {
      const { ok, value } = await runTool("meilleurs_joueurs", { statistique }, setup(level).context);
      if (!ok) refusals[level].push(statistique);
      if (!ok) assert.deepEqual(value, { erreur: "Donnée réservée à l'offre Plus.", reserve: true });
    }
  assert.deepEqual(refusals, { 1: ["xg_hors_penalty", "grosses_occasions_creees", "ballons_surface", "passes_dernier_tiers", "recuperations", "degagements", "fautes_commises", "fautes_subies"], 2: [] });
});

// Both interfaces must agree with the site and with the raw, deliberately asymmetric fixture.
async function compareTools(name, input) {
  const values = [];
  for (const redistributes of [true, false]) {
    const { context: toolContext } = setup();
    const response = await runTool(name, input, { ...toolContext, redistributes });
    assert.ok(response.ok, JSON.stringify({ name, input, response }));
    values.push(response.value);
  }
  assert.deepEqual(values[0], values[1]);
  return values[0];
}

test("unmeasured saves and ineligible grades have neither a rank nor a page, but a measured zero counts", { skip }, async () => {
  const ranking = (statistique, page = 1, limite = 1) => compareTools("meilleurs_joueurs", { statistique, page, limite });
  const saves = await ranking("arrets");
  assert.deepEqual([saves.joueurs_retenus, saves.joueurs[0].nom, saves.joueurs[0].arrets], [1, "Hugo Sud", 8]);
  const next = await ranking("arrets", 2);
  assert.deepEqual([next.joueurs_retenus, next.joueurs ?? []], [1, []]);
  assert.equal((await ranking("note_agonetic")).joueurs_retenus, 0);
  // Ranked scorers follow the positive-goals rule. A measured zero still counts on a shots table.
  const goals = await ranking("buts", 1, 4);
  assert.equal(goals.joueurs_retenus, 2);
  assert.deepEqual(goals.joueurs.map((p) => [p.rang, p.buts]), [[1, 3], [2, 2]]);
  const shots = await ranking("tirs", 2, 2);
  assert.equal(shots.joueurs_retenus, 3);
  assert.deepEqual(shots.joueurs.map((p) => [p.rang, p.tirs]), [[3, 0]]);
});

test("a head-to-head can have results overall and none in the requested season", { skip }, async () => {
  const input = { club: "t_aaaaa1", adversaire: "t_aaaaa2", statut: "joues" };
  assert.ok((await compareTools("calendrier", input)).matchs.length);
  const saison = "2024/2025";
  const old = await compareTools("calendrier", { ...input, saison });
  assert.equal(old.saison, saison);
  assert.deepEqual(old.matchs ?? [], []);
  assert.match(old.remarque, /Aucun/);
});

test("a player's finished season, international appearances, transfer and long calendar", { skip }, async (t) => {
  const { createRequire } = await import("node:module");
  const { Client } = createRequire(new URL("../../api/package.json", import.meta.url))("pg");
  // The API suite has validated this disposable database and seeded three domestic appearances.
  const owner = new Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
  t.after(() => owner.end());
  const joueur = "p_aaaab1", club = "t_aaaaa1";
  async function checkTotals(matches, minutes, goals) {
    const profile = await compareTools("fiche_joueur", { joueur });
    const total = profile.saison_total;
    assert.deepEqual([total.matchs, total.minutes, total.buts], [matches, minutes, goals]);
    return profile;
  }
  const rank = async (team, competitions) => {
    const answer = await compareTools("meilleurs_joueurs", { statistique: "buts", club: team, competitions });
    const row = answer.joueurs.find((p) => p.id === joueur);
    assert.ok(row, JSON.stringify(answer));
    return row;
  };
  const domestic = await checkTotals(3, 260, 2);
  await t.test("one goal in progress remains live until the final whistle", async () => {
    await owner.query(`INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, home_score, away_score, match_date, kickoff_at)
      VALUES (99001, 1, 2025, 'pitchapi', 'in_play', 1, 2, 1, 0, '2025-09-06', '2025-09-06T11:30Z');
      INSERT INTO core.match_coverage(season_id, match_id, player_stats) VALUES (2025, 99001, 'ok');
      INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played, goals, xg)
      VALUES (2025, 99001, 1, 101, 30, 1, 0.7)`);
    try {
      const current = await checkTotals(3, 260, 2);
      assert.equal(current.derniers_matchs.length, 3);
      assert.deepEqual(current.en_cours.map((m) => [m.statut, m.buts]), [["en cours", 1]]);
      await owner.query("UPDATE core.matches SET status='finished' WHERE id=99001");
      const final = await checkTotals(4, 290, 3);
      assert.equal(final.en_cours, undefined);
      assert.equal(final.derniers_matchs.length, 4);
    } finally { await owner.query("UPDATE core.matches SET status='postponed' WHERE id=99001"); }
  });
  await owner.query(`INSERT INTO core.teams(id, name, is_national) VALUES (99101, 'France', true), (99102, 'Belgium', true);
    INSERT INTO core.competitions(id, name, kind) VALUES (99101, 'Nations League Test', 'international');
    INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label, is_current) VALUES (99101, 99101, 2025, '2025/2026', true);
    INSERT INTO core.team_seasons(team_id, competition_season_id) VALUES (99101, 99101), (99102, 99101);
    INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, home_score, away_score, match_date, kickoff_at)
      VALUES (99101, 99101, 2025, 'pitchapi', 'finished', 99101, 99102, 2, 0, '2025-09-10', '2025-09-10T18:30Z');
    INSERT INTO core.match_coverage(season_id, match_id, player_stats) VALUES (2025, 99101, 'ok');
    INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played, goals, xg)
      VALUES (2025, 99101, 99101, 101, 75, 2, 1.3);
    SELECT agg.refresh_player_list(99101)`);
  await t.test("search and profile keep the club after a national team match", async () => {
    const result = await compareTools("rechercher", { texte: "Durand" });
    assert.equal(result.joueurs[0].club, domestic.club);
    const profile = await checkTotals(4, 335, 4);
    assert.deepEqual([profile.club, profile.selection], ["Olympique Été", "France"]);
    assert.deepEqual(profile.par_equipe.map((r) => [r.equipe, r.buts]).sort(), [["France", 2], ["Olympique Été", 2]]);
  });
  await t.test("a transfer after international duty still starts from the player's club", async () => {
    const transfer = await compareTools("simuler_transfert", { joueur, club: "t_aaaaa2" });
    assert.equal(transfer.joueur.club, domestic.club);
  });
  await t.test("a club ranking counts only appearances for that club", async () => {
    for (const competitions of [undefined, ["Ligue 1"]]) {
      const row = await rank(club, competitions);
      assert.deepEqual([row.club, row.matchs, row.minutes, row.buts], [domestic.club, 3, 260, 2]);
    }
  });
  await owner.query(`INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date,kickoff_at)
      SELECT 99200+i, 1, 2025, 'pitchapi', 'finished', 1, 2, 1, 0, '2025-09-10'::date+i, '2025-09-10T18:30Z'::timestamptz+i*interval '1 day' FROM generate_series(1,100) i;
    INSERT INTO core.match_coverage(season_id, match_id, player_stats) SELECT 2025, 99200+i, 'ok' FROM generate_series(1,100) i;
    INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played, goals, xg)
      SELECT 2025, 99200+i, 1, 101, 20, 1, 0.3 FROM generate_series(1,100) i`);
  await t.test("season totals include the second page", () => checkTotals(104, 2335, 104));
  await t.test("the earliest club games still contribute to its record and calendar", async () => {
    const profile = await compareTools("fiche_club", { club });
    assert.equal(profile.competitions[0].bilan.joues, 103);
    const calendar = await compareTools("calendrier", { club, du: "2025-09-01", au: "2025-09-05" });
    assert.equal(calendar.matchs.length, 3);
  });
  await t.test("a transfer splits the player's goals and identifies the latest club", async () => {
    await owner.query(`UPDATE core.player_match_stats SET team_id=2 WHERE season_id=2025 AND match_id=99300 AND player_id=101;
      SELECT agg.refresh_player_list(1)`);
    const first = await rank(club, ["Ligue 1"]), last = await rank("t_aaaaa2", ["Ligue 1"]);
    assert.deepEqual([first.buts, first.minutes, last.buts, last.minutes], [101, 2240, 1, 20]);
    const search = await compareTools("rechercher", { texte: "Durand" });
    assert.equal(search.joueurs[0].club, last.club);
    assert.equal((await compareTools("fiche_joueur", { joueur })).club, last.club);
  });
});

test("the best players of a period are those of its matches alone, on the real API (G1)", { skip }, async () => {
  const input = { statistique: "buts", competitions: ["ligue 1"] };
  const all = await compareTools("meilleurs_joueurs", input);
  const { data } = await (async () => ({ data: (await runTool("calendrier", { competition: "Ligue 1", statut: "joues" }, setup().context)).value.matchs }))();
  const last = data[0].date;
  const since = await compareTools("meilleurs_joueurs", { ...input, du: last });
  const until = await compareTools("meilleurs_joueurs", { ...input, au: last });
  const goals = (value) => (value.joueurs ?? []).reduce((total, p) => total + p.buts, 0);
  assert.equal(since.du, last);
  assert.ok(goals(since) < goals(all), JSON.stringify([since, all]));
  assert.equal(goals(until), goals(all));
  assert.ok((since.joueurs ?? []).every((p) => p.matchs === 1), "one match a player in one day");
  // A period is the plans' own, as on the site.
  const { value } = await runTool("meilleurs_joueurs", { ...input, du: last }, setup(1).context);
  assert.deepEqual(value, { erreur: "Donnée réservée à l'offre Plus.", reserve: true });
});
