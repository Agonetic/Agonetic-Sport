// The match dossier: its figures (src/dossier/facts.mjs), its words through the real SDK (write.mjs), the tool that
// makes it (tool.mjs). FAILURE_MODES.md, section 10. Its public read is in assistant-handler.test.mjs.
import test from "node:test";
import assert from "node:assert/strict";
import Anthropic from "@anthropic-ai/sdk";
import { levelOfRead } from "../../../dashboard/shared/plan-access.js";
import { StoreUnavailable } from "../../account/src/store-client.mjs";
import { factsOf } from "../src/dossier/facts.mjs";
import { DOSSIERS_WRITTEN } from "../src/dossier/tool.mjs";
import { faultsOf, NotWritten, RULES, wordsOf } from "../src/dossier/write.mjs";
import { ReadRefusal } from "../src/tools/api.mjs";
import { AGENT_TOOLS } from "../src/agent/tools.mjs";
import { runTool, TOOLS } from "../src/tools/index.mjs";
import { answersOf, FORBIDDEN, MATCH, readerOf } from "./fixtures/dossier.mjs";
import { startModel } from "./support-model.mjs";

const missing = () => new ReadRefusal("not_found");
const factsWith = (over) => factsOf(MATCH, readerOf(missing, over));

test("D1: the figures of a match, for the page and for the model, are the same", async () => {
  const { content, told } = await factsWith();
  assert.deepEqual(content.chances, { home: 34, draw: 26, away: 40 });
  const { home } = content.sides;
  assert.deepEqual(home.table, { place: 9, deserved: 3, expectedPoints: 23.7, clubs: 18, points: 21, played: 14 });
  assert.equal(home.form.length, 6);
  assert.deepEqual([home.form[0].date, home.form.every((r) => r.result === "win" && r.for === 2 && r.against === 1 && r.xgFor === 1.4)], ["2026-12-06", true]);
  // Five matches: 20 shots of ours, 5 of them scored, 10 conceded. The shootout's fifteen are nowhere.
  assert.deepEqual([home.shots.matches.length, home.shots.perMatch, home.shots.goals, home.shots.xg, home.shots.taken.length, home.shots.players], [5, 4, 5, 4, 20, ["Buteur 29"]]);
  assert.deepEqual([home.shots.against.perMatch, home.shots.against.goals, home.shots.inBox], [2, 5, 75]);
  assert.deepEqual(content.meetings, { played: 1, home: 1, draws: 0, away: 0, last: [{ match: "m_met001", date: "2026-02-20", competition: "Ligue 1", homeId: "t_homeA1", homeName: "Stade Brestois 29", awayName: "Olympique de Marseille", home: 2, away: 0 }] });
  assert.deepEqual([told.domicile.nom, told.exterieur.nom], ["Brest", "Marseille"]);
  // A cup played on neutral ground is said by its name: nothing tells where a meeting was played.
  assert.deepEqual(told.confrontations, { matchs: 1, victoires: { Brest: 1, Marseille: 0 }, nuls: 0, dernieres: [{ date: "2026-02-20", competition: "Ligue 1", rencontre: "Brest 2-0 Marseille" }] });
  assert.deepEqual([told.domicile.tirs.tirs_par_match, told.domicile.forme.points, told.exterieur.forme.xg_total_de_ces_matchs], [4, 18, 13.2]);
});

test("D2: who is absent is in neither, and no absent player is a key player", async () => {
  const { content, told } = await factsWith();
  for (const side of ["home", "away"]) assert.deepEqual(content.sides[side].players.map((p) => [p.name.split(" ")[0], p.reason]), [["Buteur", "scorer"], ["Passeur", "creator"], ["Patron", "rated"]]);
  const text = JSON.stringify([content, told]);
  assert.doesNotMatch(text, new RegExp(`${FORBIDDEN}|Blessé|absen`, "i"));
  // Back before the match, he can be one.
  const back = answersOf()["/api/teams/t_homeA1/absences"];
  back.data.absences[0].expectedReturn = "2026-12-20";
  const { content: later } = await factsWith({ "/api/teams/t_homeA1/absences": back });
  assert.equal(later.sides.home.players[0].name, "Blessé 29");
});

test("D3: a dossier is made of what everybody can read, whatever the plan of whoever asks", async () => {
  const { read, asked } = readerOf(missing);
  await factsOf(MATCH, { read });
  assert.ok(asked.length > 15);
  assert.deepEqual(asked.filter((address) => levelOfRead(address) > 0 || /depth/.test(address)), []);
});

test("D4: a match already begun, or clubs without a season, is refused; a missing half only leaves its part out", async () => {
  const begun = answersOf()[`/api/matches/${MATCH}`];
  begun.data.status = "finished";
  await assert.rejects(factsWith({ [`/api/matches/${MATCH}`]: begun }), /avant le match/);
  await assert.rejects(factsWith({ "/api/read/club": null }), /trop peu de matchs/);
  const { content, told } = await factsWith({ "/api/forecasts/match": null, [`/api/matches/${MATCH}/preview`]: null, "/api/standings": null, "/api/fixtures": null, "/api/teams/t_homeA1/absences": null, "/api/teams/t_awayB2/absences": null });
  assert.deepEqual([content.chances, content.meetings, content.sides.home.table], [null, null, null]);
  assert.ok(!("prevision_agonetic" in told) && !("confrontations" in told) && !("classement" in told.domicile));
});

const TOLD = (await factsWith()).told;
const PART = (titre, texte) => ({ titre, texte });
const GOOD = {
  titre: "Marseille est deuxième, Brest mérite mieux que sa neuvième place",
  chapeau: "Brest est 9e avec 21 points, et serait 3e selon ses occasions. Marseille est 2e avec 26 points.",
  prevision: PART("Marseille part devant, de peu", "Marseille gagne dans 40 % des cas, Brest dans 34 %."),
  forme: PART("Deux séries parfaites", "Les deux équipes restent sur 6 victoires en 6 matchs."),
  tirs: PART("Brest tire de près", "Sur ses 5 derniers matchs, Brest prend 75 % de ses tirs dans la surface."),
  joueurs: PART("Deux buteurs à suivre", "Buteur 29 a 30 % de chances de marquer."),
};

test("D5: a figure that is not in the data, or is the other club's, is found", () => {
  const faults = (text) => faultsOf(text, TOLD, 420);
  for (const text of [GOOD.titre, GOOD.chapeau, GOOD.forme.texte, "Brest compte 23,7 points attendus.", "Le 20/12 au Stade Francis-Le Blé.", "Brest tire 4 fois par match, à 0,2 xG le tir."]) assert.deepEqual(faults(text), [], text);
  assert.deepEqual(faults("Brest a marqué 57 buts."), ["57 n'est pas dans les données"]);
  assert.deepEqual(faults("Brest a 26 points."), []); // 26 is also the draw's percentage: shared figures pass.
  assert.deepEqual(faults("Brest serait à 19,8 points."), ["19,8 n'est pas un chiffre de Brest"]);
  for (const text of ["", "Voir https://exemple.fr", "**Brest** gagne", "Brest gagne 🔥", "x".repeat(421)]) assert.equal(faults(text).length, 1, text);
});

/** `wordsOf` against scripted answers: the words, what was spent, what the API received. */
async function write(turns, more = {}) {
  const model = await startModel((_, i) => turns[i] ?? { status: 500, type: "api_error" });
  const spent = [];
  try {
    const words = await wordsOf(TOLD, { client: new Anthropic({ apiKey: "test", baseURL: model.url, maxRetries: 0 }), model: "claude-sonnet-5-6", effort: "low", lang: "en", spend: (usage) => spent.push(usage.output_tokens), ...more }).catch((error) => error);
    return { words, spent, requests: model.requests.map((r) => r.body) };
  } finally {
    await model.close();
  }
}
const said = (value, more = {}) => ({ content: [{ type: "thinking", signature: "s" }, { type: "text", text: typeof value === "string" ? value : JSON.stringify(value) }], stop_reason: "end_turn", ...more });

test("D6: the words are written from the figures alone, under a schema, in the language asked", async () => {
  const { words, spent, requests } = await write([said(GOOD)]);
  assert.deepEqual(words, { title: GOOD.titre, lead: GOOD.chapeau, forecast: { title: GOOD.prevision.titre, text: GOOD.prevision.texte }, form: { title: GOOD.forme.titre, text: GOOD.forme.texte }, shots: { title: GOOD.tirs.titre, text: GOOD.tirs.texte }, players: { title: GOOD.joueurs.titre, text: GOOD.joueurs.texte } });
  assert.deepEqual(spent, [120]);
  const [body] = requests;
  assert.equal(body.system, RULES);
  assert.equal(body.messages.length, 1);
  assert.match(body.messages[0].content, /^Langue : anglais\.\n/);
  assert.deepEqual(body.output_config.format.schema.required, ["titre", "chapeau", "prevision", "forme", "tirs", "joueurs"]);
  assert.ok(!("tools" in body) && !("tool_choice" in body));
});

test("D7: a wrong figure is sent back once with its reason; still there, its part alone is left out", async () => {
  const wrong = { ...GOOD, tirs: PART("Brest tire", "Brest tire 57 fois.") };
  const mended = await write([said(wrong), said({ tirs: GOOD.tirs })]);
  assert.deepEqual([mended.words.shots.text, mended.words.title, mended.words.players.text], [GOOD.tirs.texte, GOOD.titre, GOOD.joueurs.texte]);
  // Only what was refused is written again: a whole dossier twice is half its price.
  assert.deepEqual(mended.requests[1].output_config.format.schema.required, ["tirs"]);
  assert.deepEqual(mended.spent, [120, 120]);
  const [, , back] = mended.requests[1].messages;
  assert.match(back.content, /tirs\.texte : 57 n'est pas dans les données/);
  assert.equal(mended.requests[1].messages[1].content[0].type, "thinking"); // Sent back whole.
  const kept = await write([said(wrong), said({ tirs: wrong.tirs })]);
  assert.ok(!("shots" in kept.words) && kept.words.players);
  assert.equal(kept.requests.length, 2);
});

test("D8: refused, cut, broken or without a title: no dossier, and what it cost is told", async () => {
  const cases = [
    [[said("", { stop_reason: "refusal" })], 1],
    [[said("{", { stop_reason: "max_tokens" }), said("{", { stop_reason: "max_tokens" })], 2],
    [[said(GOOD, { stop_reason: "schema_enforcement_failed" }), said("pas du JSON")], 2],
    [[said({ ...GOOD, titre: "Brest vaut 57" }), said({ titre: "" })], 2],
  ];
  for (const [turns, calls] of cases) {
    const { words, spent } = await write(turns);
    assert.ok(words instanceof NotWritten, JSON.stringify(turns));
    assert.equal(spent.length, calls);
  }
  assert.ok((await write([])).words instanceof NotWritten); // The API is down.
  assert.equal((await write([said(GOOD, { stop_reason: "schema_enforcement_failed" }), said(GOOD)])).words.title, GOOD.titre);
});

/** The tool with a store in memory. */
async function prepare(input, { turns = [said(GOOD), said(GOOD)], fail = 0, left = DOSSIERS_WRITTEN, rows = new Map(), over, manifest = {} } = {}) {
  const model = await startModel((_, i) => turns[i]);
  const calls = [];
  const spent = [];
  const store = {
    async call(command, fields) {
      calls.push(command);
      if (calls.length <= fail) throw new StoreUnavailable("down");
      if (command === "keepDossier") rows.set(fields.dossierId, fields);
      const row = [...rows.values()].find((one) => one.madeFrom === fields.madeFrom && one.lang === fields.lang);
      return { id: row?.dossierId ?? null, content: row?.content ?? null };
    },
  };
  const { read } = readerOf(missing, over);
  const context = { read, catalogue: async () => manifest, today: "2026-12-10", redistributes: false, writer: { client: new Anthropic({ apiKey: "test", baseURL: model.url, maxRetries: 0 }), model: "claude-sonnet-5-6", effort: "low", store, lang: "fr", signal: null, left } };
  try {
    return { ...(await runTool("dossier_match", input, context, { tools: AGENT_TOOLS, spend: (usage) => spent.push(usage) })), calls, rows, spent, writer: context.writer };
  } finally {
    await model.close();
  }
}

test("D4: the clubs use the sporting season while the dossier and standings keep the match's own edition", async (t) => {
  for (const [native, label, name] of [
    ["2026", "2026/2027", "MLS"],
    ["2027", "2027/2028", "MLS Sprint Season"],
    ["2027-2028", "2027/2028", "MLS"],
    ["2026", "2025/2026", "World Cup"],
  ]) await t.test(`${name} ${native}`, async () => {
    const answers = answersOf(), path = `/api/matches/${MATCH}`;
    const league = { id: "l_test01", name };
    const manifest = {
      defaultSeason: "2025/2026",
      seasons: [{ id: label, chunks: [{ leagueId: league.id, meta: { startDate: `${native.slice(0, 4)}-03-01` } }] }],
      competitions: [{ ...league, seasons: [native] }],
    };
    const over = {
      [path]: { data: { ...answers[path].data, league, season: native } },
      "/api/standings": { ...answers["/api/standings"], season: native },
      "/api/read/club": (q) => q.season === label ? answers["/api/read/club"](q) : { data: { matches: [] } },
    };
    const { ok, value, rows } = await prepare({ match: MATCH }, { over, manifest });
    assert.ok(ok, JSON.stringify(value));
    const { match, sides } = rows.values().next().value.content;
    assert.equal(match.season, native);
    assert.deepEqual([sides.home.form.length, sides.away.form.length, sides.home.table.points], [6, 6, 21]);
  });
});

test("D9: a dossier is kept and its link given; the same figures again are read, for nothing", async () => {
  const first = await prepare({ match: MATCH });
  assert.ok(first.ok, JSON.stringify(first.value));
  const [[id, row]] = first.rows;
  assert.deepEqual(first.value, { page: `/dossiers/${id}`, titre: GOOD.titre, retient: GOOD.chapeau, rencontre: "Brest – Marseille", competition: "Ligue 1", date: "2026-12-20", heure_utc: "16:00" });
  assert.deepEqual([first.calls, first.spent.length], [["findDossier", "keepDossier"], 1]);
  assert.equal(row.content.words.title, GOOD.titre);
  // Nothing of who asked, nor of what they typed.
  assert.deepEqual(Object.keys(row).sort(), ["content", "dossierId", "lang", "madeFrom", "matchId"]);
  const again = await prepare({ match: MATCH }, { rows: first.rows, left: 0 });
  assert.deepEqual([again.value, again.spent, again.calls], [first.value, [], ["findDossier"]]);
  // A new figure makes a new dossier.
  const moved = await prepare({ match: MATCH }, { rows: first.rows, over: { "/api/forecasts/match": { forecast: { home: 0.5, draw: 0.25, away: 0.25 } } }, turns: [said({ ...GOOD, prevision: PART("Brest part devant", "Brest gagne dans 50 % des cas.") })] });
  assert.equal(moved.rows.size, 2);
});

test("D10: one new dossier a question; a store that does not answer gives none, and says so", async () => {
  assert.match((await prepare({ match: MATCH }, { left: 0 })).value.erreur, /Un seul dossier/);
  assert.equal((await prepare({ match: MATCH }, { fail: 1 })).ok, true);
  const down = await prepare({ match: MATCH }, { fail: 9 });
  assert.deepEqual([down.ok, down.spent.length], [false, 0]);
  assert.match(down.value.erreur, /pas pu être préparé/);
});

test("D11: the tool is Agon's own: the MCP server, which would pay for others, has none of it", async () => {
  assert.ok(!Object.hasOwn(TOOLS, "dossier_match") && Object.hasOwn(AGENT_TOOLS, "dossier_match"));
  assert.deepEqual((await runTool("dossier_match", { match: MATCH }, {})).value, { erreur: "Outil inconnu." });
});
