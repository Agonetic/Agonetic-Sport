// « Pourquoi ce club encaisse autant ? » : its figures beside its championship's, the gap shared out, where and when.
import { test } from "node:test";
import assert from "node:assert/strict";
import { createKeyring } from "../../account/src/pass.mjs";
import { createApi } from "../src/tools/api.mjs";
import { runTool } from "../src/tools/index.mjs";
import { createCatalogue } from "../src/tools/scope.mjs";
import { fakeApi, json, PARIS } from "./fixtures/api.mjs";
import { championship, LEAGUE } from "./fixtures/league.mjs";

const keyring = createKeyring({ current: "k1", keys: { k1: Buffer.alloc(32, 7) } });
async function ask(input, { instead, isDrawn = false } = {}) {
  const { fetch, asked } = fakeApi({ instead });
  const api = createApi({ origin: "https://read.test", keyring, fetch, clock: () => 1_798_100_000 });
  const out = await runTool("analyser_club", input, { read: api.reader({ accountId: "acc-1", level: 2 }), catalogue: createCatalogue(), today: "2026-12-24" }, { isDrawn });
  return { ...out, asked };
}
const near = (got, wanted, what) => assert.ok(Math.abs(got - wanted) < 0.011, `${what}: ${got} for ${wanted}`);
const answer = (path, change) => (url) => (url.pathname === path ? json(change(url.searchParams)) : null);
const page = (matches, competitions = [LEAGUE]) => ({ data: { fixtures: matches.map(({ id }) => ({ id })), matches, teams: [], competitions, appearances: [] }, pagination: { page: 1, limit: 100, total: matches.length, pages: 1 } });

test("I1 each figure with the championship's average, the club's place and its season before", async () => {
  const { ok, value, asked } = await ask({ club: "Paris", sujet: "buts_encaisses" });
  assert.ok(ok, JSON.stringify(value));
  assert.deepEqual([value.id, value.competition, value.matchs, value.saison], [PARIS.id, "Ligue 1", 10, "2026/2027"]);
  assert.match(value.mesure, /6 clubs/);
  assert.deepEqual(value.chiffres.buts_encaisses, { club: 3, moyenne: 1.33, rang: 6, saison_d_avant: 3 });
  assert.deepEqual(value.chiffres.xg_concedes, { club: 2.4, moyenne: 1.4, rang: 6, saison_d_avant: 2.4 });
  assert.equal(value.chiffres.tirs_concedes.rang, 1, "as many shots as anyone: nobody is ahead");
  near(value.chiffres.xg_concedes_sur_penalty.club, 0.8, "penalties");
  // Not published in this championship: left out rather than zero.
  assert.equal(value.chiffres.corners_concedes, undefined);
  // The club's own read is the reserved one: the gate decides, whatever the rest is made of.
  const own = asked.filter((one) => one.path === "/api/read/club" && one.query.has("played"));
  assert.ok(own.length && own.every((one) => one.query.get("depth") === "full"));
  const league = asked.find((one) => one.path === "/api/read/league").query;
  assert.deepEqual([league.get("league"), league.get("detail"), league.has("leagues"), league.get("played")], [LEAGUE.id, "summary", false, "1"]);
});

test("I2 the gap to the average is shared out whole between its causes", async () => {
  const { value } = await ask({ club: "Paris", sujet: "buts_encaisses" });
  const { buts_par_match: gap, dont } = value.ecart_a_la_moyenne;
  near(gap, 1.67, "gap");
  near(Object.values(dont).reduce((a, b) => a + b, 0), gap, "sum");
  assert.deepEqual(dont, { nombre_de_tirs: 0, qualite_des_occasions: 1, precision_des_tireurs: -0.25, gardien: 0.83, buts_contre_leur_camp: 0.08 });
});

test("I3 where the goals come from and when, an own goal being its own team's", async () => {
  const { value } = await ask({ club: "Paris", sujet: "buts_encaisses" });
  assert.deepEqual(value.buts, { matchs: 10, buts: 30, par_situation: { contre_son_camp: 1, corner: 10, penalty: 10, jeu: 9 }, par_quart_d_heure: { "1-15": 0, "16-30": 10, "31-45": 0, "46-60": 0, "61-75": 0, "76-90": 20 } });
  const scored = (await ask({ club: "Paris", sujet: "buts_marques" })).value;
  assert.deepEqual(scored.buts.par_situation, { jeu: 10 });
  assert.equal(scored.chiffres.buts_marques.club, 1);
  // A match whose shots miss a goal is left out, and the count says so.
  const short = answer("/api/read/club", (q) => page(championship().filter((m) => [m.home.id, m.away.id].includes(q.get("team"))).map((m, i) => (i ? m : { ...m, shots: m.shots.slice(1) }))));
  assert.equal((await ask({ club: "t_aaaaa1", sujet: "buts_encaisses" }, { instead: short })).value.buts.matchs, 9);
});

test("I4 the other explanations: ground, last matches, coaches, opponents, the matches that weigh", async () => {
  const { value } = await ask({ club: "Paris", sujet: "buts_encaisses" });
  assert.deepEqual([value.domicile.matchs, value.domicile.buts_encaisses, value.domicile.moyenne_du_championnat.buts_encaisses], [5, 3, 1.33]);
  assert.deepEqual([value.cinq_derniers.matchs, value.avant_eux.matchs], [5, 5]);
  assert.deepEqual(value.entraineurs.map((one) => one.nom), ["Coach Paris", "Nouveau"]);
  assert.deepEqual(value.adversaires, { xg_habituels_contre_les_autres: 1.2, moyenne_du_championnat: 1.4 });
  assert.equal(value.matchs_qui_pesent_le_plus.length, 4);
  assert.match(value.matchs_qui_pesent_le_plus[0].page, /^\/matchs\/\?id=m_lea/);
  assert.equal(value.score.encaisse_en_premier.matchs + value.score.ouvre_le_score.matchs, 10);
});

test("I5 results: the points beside those its chances deserved", async () => {
  const { ok, value } = await ask({ club: "Paris", sujet: "resultats" });
  assert.ok(ok, JSON.stringify(value));
  const { points_par_match: gap, dont } = value.ecart_a_la_moyenne;
  near(dont.occasions_creees_et_concedees + dont.reussite, gap, "sum");
  assert.ok(value.chiffres.points_merites.club > value.chiffres.points.club);
  assert.equal(value.buts, undefined);
});

test("I6 the league phase of a European cup is compared with itself, without its first rounds", async () => {
  const cup = "l_1PRP2U";
  const { EUROPE_FOCUS } = await import("../../../dashboard/shared/competition-scope.js");
  const id = EUROPE_FOCUS.find((c) => c.country === "UEFA").id ?? cup;
  const inCup = championship().map((m, i) => ({ ...m, leagueId: id, roundName: i < 5 ? "Qualification" : String(i) }));
  const cupOf = { id, name: "Champions League", country: "INT" };
  const instead = (url) => {
    if (url.pathname === "/api/dashboard/manifest") return json({ defaultSeason: "2026/2027", seasons: [{ id: "2026/2027", chunks: [] }], competitions: [{ ...cupOf, seasons: ["2026/2027"] }] });
    if (url.pathname === "/api/read/league") return json(page(inCup, [cupOf]));
    if (url.pathname === "/api/read/club") return json(page(inCup.filter((m) => [m.home.id, m.away.id].includes(url.searchParams.get("team"))), [cupOf]));
    return null;
  };
  const { ok, value } = await ask({ club: "t_aaaaa1", sujet: "buts_encaisses", competition: "Ligue des champions" }, { instead });
  assert.ok(ok, JSON.stringify(value));
  // Paris is the home side of the first five matches.
  assert.equal(value.matchs, 5);
  // No championship at all: said, with nothing made up.
  assert.match((await ask({ club: "t_aaaaa1", sujet: "buts_encaisses" }, { instead })).value.erreur, /en championnat/);
});

test("I7 without statistics, or without the season before, what is known is still told", async () => {
  const bare = championship().map((m) => ({ ...m, stats: [] }));
  const instead = (url) => {
    if (url.pathname === "/api/read/league") return json(page(bare));
    if (url.pathname !== "/api/read/club") return null;
    if (url.searchParams.get("season") === "2025/2026") return json({ error: { code: "UNAVAILABLE" } }, 503);
    return json(page(bare.filter((m) => [m.home.id, m.away.id].includes(url.searchParams.get("team")))));
  };
  const { ok, value } = await ask({ club: "t_aaaaa1", sujet: "buts_encaisses" }, { instead, isDrawn: true });
  assert.ok(ok, JSON.stringify(value));
  assert.deepEqual(value.chiffres, { buts_encaisses: { club: 3, moyenne: 1.33, rang: 6 } });
  assert.deepEqual([value.ecart_a_la_moyenne, value.saison_d_avant, value.buts.buts], [undefined, undefined, 30]);
});

test("I8 the proof drawn: the club, its season before, then the average, with its place among the clubs", async () => {
  const { chart } = await ask({ club: "Paris", sujet: "buts_encaisses" }, { isDrawn: true });
  assert.deepEqual([chart.kind, chart.clubs, chart.scope], ["club", 6, ["Ligue 1", "2026/2027"]]);
  assert.deepEqual(chart.measures.map((one) => one.key), ["goalsAgainst", "xga", "shotsAgainst", "xgSetAgainst", "keeper"]);
  assert.deepEqual(chart.rows.map((row) => [row.name, row.team, row.isAverage]), [["Paris", "2026/2027", undefined], ["Paris", "2025/2026", undefined], ["Ligue 1", "2026/2027", true]]);
  assert.ok(chart.rows[0].ranks[0] < 20, "among the worst: a short bar");
  assert.ok(chart.rows[2].ranks.every((rank) => rank === null));
});
