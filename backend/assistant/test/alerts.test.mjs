// Agon's two alert tools (src/tools/alerts.mjs) on invented answers: the rule they make of a question, what they tell, what
// they refuse. The store and the hourly check: backend/account/test/alerts.test.mjs. Failure modes: backend/account/FAILURE_MODES.md, section 22.
import { test } from "node:test";
import assert from "node:assert/strict";
import { isRule } from "../../account/src/alert-rules.mjs";
import { createKeyring } from "../../account/src/pass.mjs";
import { AGENT_TOOLS } from "../src/agent/tools.mjs";
import { runTool } from "../src/tools/index.mjs";
import { createApi } from "../src/tools/api.mjs";
import { createCatalogue, ToolRefusal } from "../src/tools/scope.mjs";
import { fakeApi, json } from "./fixtures/api.mjs";

const LIGUE_1 = { id: "l_3FJFUl", name: "Ligue 1" };
const ALERT = "4350855c-dced-47a2-8980-99a5edb7e499";
/** The tools as the assistant runs them; `made`: what the store was asked to keep. */
function setup({ instead, create, ...more } = {}) {
  const made = [], stopped = [];
  const api = createApi({ origin: "https://read.test", keyring: createKeyring({ current: "k1", keys: { k1: Buffer.alloc(32, 7) } }), fetch: fakeApi({ instead }).fetch, clock: () => 1_795_000_000 });
  const alerts = {
    create: create ?? (async (asked) => (made.push(asked), { alert: { id: ALERT, title: asked.title }, isNew: made.length === 1, left: 4 })),
    list: async () => ({ level: 2, max: 5, alerts: stopped.length ? [] : [{ id: ALERT, title: "Un jeune explose", createdAt: "2026-11-01T10:00:00Z", found: 2, last: { at: "2026-11-15T10:00:00Z", names: ["Élie Durand"] } }] }),
    stop: async (id) => id === ALERT && Boolean(stopped.push(id)),
  };
  const context = { read: api.reader({ accountId: "acc-1", level: 2 }), catalogue: createCatalogue(), today: "2026-11-20", redistributes: false, alerts, ...more };
  return { made, stopped, ask: (name, input) => runTool(name, input, context, { tools: AGENT_TOOLS }) };
}

test("« un jeune explose en Ligue 1 »: the rule, who is there already, and never an e-mail for them", async () => {
  const { made, ask } = setup();
  const titre = "Un jeune explose en Ligue 1";
  const { ok, value } = await ask("creer_alerte", { quoi: "explose", titre, competitions: ["ligue 1"], age_max: 25 });
  assert.ok(ok, JSON.stringify(value));
  assert.deepEqual(made[0].rule, { kind: "rise", leagues: [LIGUE_1], ageMax: 25 });
  assert.deepEqual([made[0].title, made[0].known.map(({ mark }) => mark)], [titre, ["p_aaaaa1:2026/2027"]]);
  assert.deepEqual(value.deja_vrai.joueurs, [{ id: "p_aaaaa1", nom: "Élie Durand", age: 25, club: "Paris", chiffre: 71, avant: 52, page: "/joueurs/?id=p_aaaaa1" }]);
  assert.deepEqual([value.alerte, value.existait_deja, value.alertes_restantes], [{ id: ALERT, titre }, undefined, 4]);
  // One year younger, he is not there; asked again, the alert is said to be there already.
  const other = (await ask("creer_alerte", { quoi: "explose", titre, competitions: ["ligue 1"], age_max: 24 })).value;
  assert.deepEqual([other.deja_vrai.nombre, other.existait_deja], [0, true]);
});

test("every kind gives a rule the store takes", async () => {
  for (const [input, rule] of [
    [{ quoi: "s_impose", competitions: ["Ligue 1", "l_3FJFUl"], poste: "defenseur" }, { kind: "starter", leagues: [LIGUE_1], line: "D" }],
    [{ quoi: "statistique", statistique: "buts", seuil: 18, competitions: ["Ligue 1"], minutes_minimum: 450 }, { kind: "stat", stat: "goals", min: 18, leagues: [LIGUE_1], minutes: 450 }],
    [{ quoi: "statistique", statistique: "note_agonetic", seuil: 19 }, { kind: "stat", stat: "grade", min: 19 }],
    [{ quoi: "joueur", joueur: "Durand", evenement: "but" }, { kind: "player", player: { id: "p_aaaaa1", name: "Élie Durand" }, on: "goal" }],
    [{ quoi: "joueur", joueur: "p_aaaaa1" }, { kind: "player", player: { id: "p_aaaaa1", name: "Élie Durand" }, on: "match" }],
  ]) {
    const { made, ask } = setup();
    const { ok, value } = await ask("creer_alerte", { titre: "Une alerte", ...input });
    assert.ok(ok, `${JSON.stringify(input)}: ${JSON.stringify(value)}`);
    assert.deepEqual(made[0].rule, rule);
    assert.ok(isRule(made[0].rule), JSON.stringify(made[0].rule));
    assert.ok(JSON.stringify(value).length < 3000);
  }
});

test("what cannot be watched is refused with what is missing, and nothing is made", async () => {
  const { made, ask } = setup();
  for (const [input, says] of [
    [{ quoi: "explose" }, /compétitions/],
    [{ quoi: "explose", competitions: ["Ligue des nuages"] }, /inconnue/],
    [{ quoi: "explose", competitions: ["Super League"] }, /Plusieurs/],
    [{ quoi: "explose", competitions: ["Ligue 1"], seuil: 3 }, /ne prend pas : seuil/],
    [{ quoi: "explose", competitions: ["Ligue 1"], age_min: 30, age_max: 20 }, /âge/],
    [{ quoi: "statistique", statistique: "buts" }, /seuil/],
    [{ quoi: "statistique", statistique: "fautes_commises", seuil: 3 }, /invalides/],
    [{ quoi: "joueur" }, /joueur/],
    [{ quoi: "joueur", joueur: "Personne" }, /Aucun joueur/],
    [{ quoi: "transfert" }, /invalides/],
  ]) {
    const { ok, value } = await ask("creer_alerte", { titre: "Une alerte", ...input });
    assert.equal(ok, false, JSON.stringify(input));
    assert.match(value.erreur, says, JSON.stringify(input));
  }
  // More people than one read gives: an alert of everybody is of no use.
  const everybody = Array.from({ length: 100 }, (_, i) => ({ id: `p_rank${String(i).padStart(2, "0")}`, name: `Joueur ${i}`, team: "Paris", goals: 5 }));
  const wide = setup({ instead: (url) => (url.pathname === "/api/read/players" ? json({ data: { players: everybody } }) : null) });
  assert.match((await wide.ask("creer_alerte", { titre: "Une alerte", quoi: "statistique", statistique: "buts", seuil: 1 })).value.erreur, /Trop de joueurs/);
  assert.deepEqual([...made, ...wide.made], []);
});

test("a read that fails, a full list, no address: said, and no alert is announced", async () => {
  const down = setup({ instead: (url) => (url.pathname === "/api/player-form" ? json({}, 503) : null) });
  const asked = { titre: "Une alerte", quoi: "explose", competitions: ["Ligue 1"] };
  assert.match((await down.ask("creer_alerte", asked)).value.erreur, /indisponible/);
  assert.deepEqual(down.made, []);
  const full = setup({ create: async () => { throw new ToolRefusal("Le lecteur a déjà 5 alertes"); } });
  assert.deepEqual(await full.ask("creer_alerte", asked), { ok: false, value: { erreur: "Le lecteur a déjà 5 alertes" } });
  for (const [name, input] of [["creer_alerte", asked], ["mes_alertes", {}]]) assert.match((await setup({ alerts: null }).ask(name, input)).value.erreur, /pas disponibles/);
});

test("the reader's alerts: listed, and one stopped by its identifier alone", async () => {
  const { stopped, ask } = setup();
  assert.deepEqual((await ask("mes_alertes", {})).value, { nombre: 1, maximum: 5, alertes: [{ id: ALERT, titre: "Un jeune explose", creee_le: "2026-11-01", trouvailles: 2, dernieres: ["Élie Durand"], dernier_jour: "2026-11-15" }] });
  assert.equal((await ask("mes_alertes", { arreter: "4350855c-dced-47a2-8980-99a5edb7e400" })).ok, false);
  assert.equal((await ask("mes_alertes", { arreter: "la première" })).ok, false);
  assert.deepEqual(stopped, []);
  assert.deepEqual((await ask("mes_alertes", { arreter: ALERT })).value, { arretee: ALERT, nombre: 0, maximum: 5 });
});
