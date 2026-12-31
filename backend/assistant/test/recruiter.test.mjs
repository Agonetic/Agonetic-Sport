// Agon as a scout: a search on several criteria, the players who look like another, and a comparison.
import { test } from "node:test";
import assert from "node:assert/strict";
import { EUROPE_FOCUS } from "../../../dashboard/shared/competition-scope.js";
import { SCOUT_KEYS } from "../../api/src/routes/scout.mjs";
import { createKeyring } from "../../account/src/pass.mjs";
import { createApi } from "../src/tools/api.mjs";
import { runTool } from "../src/tools/index.mjs";
import { CRITERIA } from "../src/tools/recruiter.mjs";
import { createCatalogue } from "../src/tools/scope.mjs";
import { fakeApi, json, PARIS } from "./fixtures/api.mjs";

const keyring = createKeyring({ current: "k1", keys: { k1: Buffer.alloc(32, 7) } });
const SCOUT = "/api/read/players/scout";
function setup({ level = 3, instead } = {}) {
  const { fetch, asked } = fakeApi({ instead });
  const api = createApi({ origin: "https://read.test", keyring, fetch, clock: () => 1_798_100_000 });
  return { asked, context: { read: api.reader({ accountId: "acc-1", level }), catalogue: createCatalogue(), today: "2026-12-24" } };
}
const ask = async (name, input, given = {}, options) => {
  const { asked, context } = setup(given);
  const out = await runTool(name, input, context, options);
  return { ...out, scouted: asked.filter((one) => one.path === SCOUT).map((one) => Object.fromEntries(one.query)), asked };
};

test("R1 every criterion is a statistic the search takes", () => {
  for (const [name, key] of Object.entries(CRITERIA)) assert.ok(SCOUT_KEYS.includes(key), name);
});

test("R2 a replacement: his position, without his club nor himself, beside his own figures", async () => {
  const { ok, value, scouted } = await ask("chercher_joueurs", { criteres: ["buts", "xg_hors_penalty"], a_la_place_de: "Élie Durand", age_maximum: 22 });
  assert.ok(ok, JSON.stringify(value));
  assert.deepEqual([scouted[0].among, scouted[0].metrics, scouted[0].depth], ["p_aaaaa1", "goals,npxg", "full"]);
  const search = scouted[1];
  assert.deepEqual([search.positions, search.maxAge, search.without, search.minutes, search.limit], ["centre_forward", "22", PARIS.id, "450", "6"]);
  assert.equal(search.leagues, EUROPE_FOCUS.map((c) => c.id).sort().join(","));
  assert.deepEqual([value.a_remplacer.nom, value.a_remplacer.valeurs], ["Élie Durand", { buts: 0.71, xg_hors_penalty: 0.5 }]);
  assert.equal(value.joueurs.length, 5);
  assert.deepEqual(value.joueurs[0], {
    id: "p_scout0", nom: "Recrue 0", age: 20, club: "Lyon", poste: "Avant-centre", score_agonetic: 70.5, matchs: 14, minutes: 1100,
    valeurs: { buts: 0.71, xg_hors_penalty: 0.5 }, mieux_que_pourcent: { buts: 95, xg_hors_penalty: 90 }, moyenne: 93, page: "/joueurs/?id=p_scout0",
  });
  assert.match(value.remarque, /3 joueur\(s\).*âge/);
});

test("R3 a search of its own: positions, club, competitions, everywhere", async () => {
  const one = await ask("chercher_joueurs", { criteres: ["tacles"], postes: ["lateral", "defenseur_central"], competitions: ["Ligue 1"], sans_club: "Paris", score_minimum: 60, minutes_minimum: 900, limite: 3 });
  const [search] = one.scouted;
  assert.deepEqual([search.positions, search.leagues, search.without, search.minScore, search.minutes, search.limit], ["full_back,centre_back", "l_3FJFUl", PARIS.id, "60", "900", "3"]);
  assert.deepEqual(one.value.competitions, ["Ligue 1"]);
  assert.equal((await ask("chercher_joueurs", { criteres: ["buts"], partout: true })).scouted[0].leagues, "all");
  assert.equal((await ask("chercher_joueurs", { criteres: ["buts"], age_minimum: 25, age_maximum: 20 })).ok, false);
});

test("R4 a player not measured in the big leagues is measured everywhere, and the search too", async () => {
  const instead = (url) => (url.pathname === SCOUT && url.searchParams.has("among") && url.searchParams.get("leagues") !== "all" ? json({ data: { season: "2026/2027", minutes: 450, metrics: ["goals"], total: 0, players: [] } }) : null);
  const { value, scouted } = await ask("chercher_joueurs", { criteres: ["buts"], a_la_place_de: "p_aaaaa1" }, { instead });
  assert.deepEqual(scouted.map((one) => one.leagues === "all"), [false, true, false]);
  assert.match(value.a_remplacer.remarque, /toutes les compétitions/);
  const nobody = (url) => (url.pathname === SCOUT && url.searchParams.has("among") ? json({ data: { players: [] } }) : null);
  const refused = await ask("chercher_joueurs", { criteres: ["buts"], a_la_place_de: "p_aaaaa1" }, { instead: nobody });
  assert.ok(!refused.ok && /poste/.test(refused.value.erreur), JSON.stringify(refused.value));
  assert.ok((await ask("chercher_joueurs", { criteres: ["buts"], a_la_place_de: "p_aaaaa1", postes: ["ailier"] }, { instead: nobody })).ok);
});

test("R5 nobody found: said with what to loosen", async () => {
  const instead = (url) => (url.pathname === SCOUT ? json({ data: { total: 0, unmeasured: 4, players: [] } }) : null);
  const { ok, value } = await ask("chercher_joueurs", { criteres: ["buts"], postes: ["ailier"] }, { instead });
  assert.ok(ok && value.joueurs_retenus === 0 && /minutes_minimum/.test(value.remarque), JSON.stringify(value));
});

test("R6 who looks like him: with the age and the fit for Pro, the twenty nearest for Plus, which says what it lacks", async () => {
  const pro = await ask("joueurs_ressemblants", { joueur: "Élie Durand", age_maximum: 22, limite: 5 });
  const asked = pro.asked.find((one) => one.path.endsWith("/similar")).query;
  assert.deepEqual([asked.get("maxAge"), asked.get("limit")], ["22", "5"]);
  assert.deepEqual(pro.value.joueurs[0], {
    id: "p_same00", nom: "Sosie 0", age: 21, club: "Lyon", poste: "Avant-centre", ressemblance: 88, compatibilite: 81, score_agonetic: 71.2, minutes: 900,
    profil: { construction: 40, creation: 52, percussion: 77, defense: 12, finition: 91 }, page: "/joueurs/?id=p_same00",
  });
  const plus = await ask("joueurs_ressemblants", { joueur: "Élie Durand", age_maximum: 22 }, { level: 2 });
  const plain = plus.asked.find((one) => one.path.endsWith("/similar")).query;
  assert.deepEqual([plain.get("maxAge"), plain.get("limit")], [null, null]);
  assert.match(plus.value.reserve, /âge.*Pro/);
  assert.ok(plus.value.joueurs.every((one) => one.compatibilite === undefined && one.age === undefined));
  assert.ok(!JSON.stringify([pro.value, plus.value]).includes("INTERDIT"));
});

test("R7 a comparison of two to six, in the order asked, whoever is not measured being named", async () => {
  const { ok, value, scouted } = await ask("comparer_joueurs", { joueurs: ["p_scout1", "Élie Durand"], criteres: ["buts", "precision_passes"] });
  assert.ok(ok, JSON.stringify(value));
  assert.deepEqual([scouted[0].among, scouted[0].metrics], ["p_scout1,p_aaaaa1", "goals,passAccuracy"]);
  assert.deepEqual(value.joueurs.map((one) => one.id), ["p_scout1", "p_aaaaa1"]);
  const instead = (url) => (url.pathname === SCOUT ? json({ data: { players: [] } }) : null);
  const none = await ask("comparer_joueurs", { joueurs: ["p_scout1", "Élie Durand"], criteres: ["buts"] }, { instead });
  assert.deepEqual(none.scouted.map((one) => one.leagues === "all"), [false, true]);
  assert.deepEqual(none.value.sans_mesure, ["p_scout1", "Élie Durand"]);
  const unknown = await ask("comparer_joueurs", { joueurs: ["p_scout1", "Personne Inconnue"], criteres: ["buts"] });
  assert.ok(!unknown.ok && unknown.value.erreur.startsWith("« Personne Inconnue »"), JSON.stringify(unknown.value));
  assert.equal((await ask("comparer_joueurs", { joueurs: ["p_scout1"], criteres: ["buts"] })).ok, false);
});

test("R8 what the page draws: every criterion with its place at the position, the player to replace first", async () => {
  const drawn = { isDrawn: true };
  const { chart } = await ask("chercher_joueurs", { criteres: ["buts", "precision_passes"], a_la_place_de: "Élie Durand" }, {}, drawn);
  assert.deepEqual([chart.scope, chart.position, chart.minutes, chart.isWhole], [["2026/2027"], "centre_forward", 450, false]);
  assert.deepEqual(chart.measures, [{ key: "goals", base: "per90" }, { key: "passAccuracy", unit: "percent" }]);
  assert.equal(chart.rows.length, 6);
  assert.deepEqual(chart.rows[0], { name: "Élie Durand", team: "Paris", page: "/joueurs/?id=p_aaaaa1", age: 25, minutes: 1100, matches: 14, values: [0.71, 0.5], ranks: [95, 90], isReference: true });
  const two = await ask("comparer_joueurs", { joueurs: ["p_scout1", "p_aaaaa1"], criteres: ["buts"] }, {}, drawn);
  assert.equal(two.chart.rows.length, 2);
  const under = (url) => {
    if (url.pathname !== SCOUT) return null;
    const row = (id, value) => ({ id, name: id, role: "winger", position: "Ailier", score: 50, matches: 9, minutes: 800, peers: 80, values: { finishingDelta: value }, ranks: { finishingDelta: 20 }, mean: 20 });
    return json({ data: { players: [row("p_scout1", -0.1), row("p_aaaaa1", 0.2)] } });
  };
  const below = await ask("comparer_joueurs", { joueurs: ["p_scout1", "p_aaaaa1"], criteres: ["reussite_devant_le_but"] }, { instead: under }, drawn);
  assert.deepEqual(below.chart.rows.map((row) => row.values), [[-0.1], [0.2]]);
});
