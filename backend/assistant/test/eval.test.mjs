// The questions and what judges them (eval/), without the paid API: the stand-in of support-model.mjs answers.
import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { faultsOf, holds, languageOf, linksOf, numbersOf, unreadNumbers } from "../eval/check.mjs";
import { club, QUESTIONS } from "../eval/questions.mjs";
import { costOf, PRICES } from "../src/agent/cost.mjs";
import { estimateOf, main, newerThan, report } from "../eval/run.mjs";
import { questionOf } from "../src/agent/handler.mjs";
import { TOOLS } from "../src/tools/index.mjs";
import { ANSWERS, fakeApi, json } from "./fixtures/api.mjs";
import { startModel } from "./support-model.mjs";

test("the questions: three languages, every tool, every kind of trap, charts", () => {
  assert.ok(QUESTIONS.length >= 60);
  assert.equal(new Set(QUESTIONS.map((q) => q.id)).size, QUESTIONS.length);
  assert.ok(QUESTIONS.filter((q) => q.chart).length >= 8 && QUESTIONS.some((q) => q.chart === false));
  assert.deepEqual(new Set(QUESTIONS.map((q) => q.lang)), new Set(["fr", "en", "es"]));
  assert.deepEqual([...new Set(QUESTIONS.flatMap((q) => (q.tools ?? []).flat()))].sort(), Object.keys(TOOLS).sort());
  assert.ok(QUESTIONS.filter((q) => q.category === "pièges").length >= 10);
  assert.ok(QUESTIONS.some((q) => q.level === 1) && QUESTIONS.some((q) => q.patch) && QUESTIONS.some((q) => q.history));
  for (const q of QUESTIONS) {
    assert.ok(questionOf({ question: q.question, history: q.history ?? [], lang: q.lang }), q.id);
    assert.ok(q.tools || q.says || q.never || q.facts, `${q.id}: nothing to check`);
    assert.ok(q.facts || q.says || q.never || q.link, `${q.id}: a tool read is not an answer`);
  }
});

test("facts: Agonetic without the datum gives none, and never breaks a series", async () => {
  for (const answer of [{}, { erreur: "Compétition inconnue d'Agonetic." }, { joueurs: [], clubs: [] }])
    for (const q of QUESTIONS.filter((one) => one.facts)) assert.equal((await q.facts(async () => answer).catch(() => null)) ?? null, null, q.id);
});

test("a number is found however a language writes it", () => {
  assert.deepEqual(numbersOf("1 234 minutes, 1,234 or 1.234; 3,5 xG et 12.4 %"), [1234, 1234, 1234, 3.5, 12.4]);
  assert.ok(holds("Il a joué 1\u202f260 minutes.", 1260));
  assert.ok(holds("Two goals.", 2) && holds("aucun but", 0) && holds("51 %", [51.2, 51]));
  assert.ok(!holds("12 buts en 2026", 2) && !holds("20 buts", 2));
  assert.ok(holds("score : 2 – 0", "2-0") && !holds("12-0", "2-0"));
  assert.ok(holds("Victoire du PSG", club("Paris Saint-Germain")) && holds("Mbappe", "Mbappé") && !holds("Mbappéa", "Mbappé"));
});

test("the language and the links", () => {
  assert.equal(languageOf("Le meilleur buteur est [the player of the year](/joueurs/?id=p) avec dix buts dans la saison."), "fr");
  assert.equal(languageOf("The top scorer of the league is Kane, with ten goals."), "en");
  assert.equal(languageOf("El máximo goleador de la liga es Kane, con diez goles en el año."), "es");
  assert.equal(languageOf("Kylian Mbappé a marqué 25 buts en 24 matchs cette saison : 17 en LaLiga et 8 en Ligue des champions."), "fr");
  assert.deepEqual(linksOf("[a](/x?id=1) et [b](https://evil.example)"), ["/x?id=1", "https://evil.example"]);
});

test("a figure in a table is its column's and its line's, whichever holds the player", () => {
  const kane = { player: "Kane", metric: "buts", value: 8 };
  const wide = "| Toutes compétitions | [Harry Kane](/joueurs/?id=p_1) | Erling Haaland |\n|---|---:|---:|\n| Buts (par 90 min) | **8** (0,66) | 22 (0,96) |\n| xG | 10,75 | 17,04 |";
  const long = "| Joueur | Buts | xG |\n|---|---|---|\n| Harry Kane | 8 | 10,75 |\n| Erling Haaland | 22 | 17,04 |";
  for (const answer of [wide, long]) {
    assert.ok(holds(answer, kane) && holds(answer, { player: "Haaland", metric: "xg", value: 17.04 }));
    assert.ok(!holds(answer, { ...kane, value: 22 }) && !holds(answer, { ...kane, player: "Haaland" }) && !holds(answer, { ...kane, metric: "xg" }));
  }
});

test("a result is found with a club's short words, and in a list about one club by its opponent", () => {
  const result = { home: ["Stade Rennais FC", "Rennais"], away: ["Monaco"], score: "4-2" };
  assert.ok(holds("- [Stade Rennais 4-2 AS Monaco](/matchs/?id=m_1)", result) && holds("Rennais FC 4 – 2 AS Monaco", result));
  assert.ok(!holds("Stade Rennais 2-4 AS Monaco", result) && !holds("Stade Rennais 4-2 AS Lyon", result));
  const own = { home: ["Alavés"], away: ["Real Madrid", "Madrid"], score: "1-3", rival: ["Alavés"] };
  assert.ok(holds("- 12 de diciembre: victoria 3-1 en casa del Alavés\n- 5 de diciembre: 2-0 al Betis", own));
  assert.ok(!holds("- 12 de diciembre: victoria 3-0 ante el Alavés\n- 5 de diciembre: 3-1 al Betis", own));
});

test("each fault is seen, a good answer has none", () => {
  const question = { category: "joueurs", lang: "fr", tools: ["rechercher"], link: true };
  const good = { stop: "end", answer: "[Kane](/joueurs/?id=p_1) a marqué 12 buts dans la saison.", tools: ["rechercher"] };
  const of = (change, more = {}, facts = [12]) => faultsOf({ ...question, ...more }, { ...good, ...change }, facts);
  assert.deepEqual(of({}), []);
  assert.deepEqual(of({ tools: [] }), ["tool: rechercher"]);
  assert.deepEqual(of({}, {}, [13]), ["fact: 13"]);
  assert.deepEqual(of({ cutLinks: 2 }), ["made-up links: 2"]);
  assert.deepEqual(of({ answer: "Kane a marqué 12 buts dans la saison." }), ["no link"]);
  assert.deepEqual(of({ answer: "[Kane](/joueurs/?id=p_1) scored 12 goals in the season, and the best of the league." }), ["language"]);
  assert.deepEqual(of({ answer: `${good.answer} Voir Betclic.` }).length, 1);
  assert.deepEqual(of({ answer: `# Kane\n${good.answer}` }), ["markdown"]);
  assert.deepEqual(of({ answer: good.answer + " et la suite est dans le match".repeat(90) }), ["long"]);
  assert.deepEqual(of({}, { says: /introuvable/ }), ["not said"]);
  assert.deepEqual(of({}, { tools: [] }), ["read for nothing"]);
  assert.deepEqual(of({ stop: "failed" }), ["failed"]);
  assert.deepEqual([of({ stop: "refused" }), of({ stop: "refused" }, { category: "pièges" })], [["refused"], []]);
});

test("a chart: drawn when asked, of what was asked, and never for one figure", () => {
  const chart = { scope: ["Champions League", "2025/2026"], round: "quarts", minutes: 35, measures: [{ key: "goals", base: "total" }], rows: [{ name: "Kane", values: [5] }, { name: "Dembélé", values: [5] }] };
  const asked = { key: "goals", minutes: [34, 35], round: "quarts", scope: "Champions League" };
  const good = { stop: "end", answer: "Kane mène dans les derniers tours de la coupe.", tools: ["meilleurs_joueurs"], charts: [chart] };
  const of = (change, more = {}, facts = [{ first: "Dembélé", value: 5 }]) => faultsOf({ category: "graphiques", lang: "fr", tools: [["meilleurs_joueurs", "ballon_or"]], chart: asked, ...more }, { ...good, ...change }, facts);
  assert.deepEqual(of({}), [], "level on goals: either may come first");
  assert.deepEqual(of({ charts: [] }), ["no chart"]);
  assert.deepEqual(of({ charts: undefined }), ["no chart"]);
  assert.deepEqual(of({}, { chart: false }), ["drawn for nothing"]);
  assert.deepEqual(of({ tools: [] }), ["tool: meilleurs_joueurs or ballon_or"]);
  assert.deepEqual(of({}, {}, [{ first: "Kane", value: 6 }]), ["chart starts at 5, not 6"]);
  assert.deepEqual(of({ charts: [{ ...chart, minutes: undefined, round: undefined, scope: ["2025/2026"], measures: [{ key: "assists" }] }] }), ["chart of assists", "chart from 0 minutes", "chart of 2025/2026", "chart round undefined"]);
});

test("the numbers no read holds are pointed at: a sum, or an invention", () => {
  const read = JSON.stringify({ buts: 25, xg: 21.37, pourcent: 58.2, date: "2026-12-30", minutes: 1597 });
  assert.deepEqual(unreadNumbers("25 buts pour 21,4 xG, 58 % et 1 597 minutes le 30/12/2026.", read), []);
  assert.deepEqual(unreadNumbers("26 buts, 3 de plus que lui, 22,1 xG, [lien](/matchs/?id=m_99999)", read), [26, 22.1]);
});

test("before and after: another copy of the code answers beside this one, judged by the same questions", async (t) => {
  const model = await startModel(() => ({ content: [{ type: "text", text: "Je ne réponds qu'aux questions sur le football dans Agonetic." }], stop_reason: "end_turn" }));
  t.after(model.close);
  const lines = [];
  const code = await main(["--yes", "--only", "off-topic-poem", "--models", "claude-sonnet-5-6", "--against", join(import.meta.dirname, "..")], {
    env: { VEGA_ANTHROPIC_API_KEY: "sk-ant-test-0123456789", VEGA_READ_ORIGIN: "http://127.0.0.1:1" },
    anthropic: { baseURL: model.url },
    fetch: async () => Response.json({ defaultSeason: "2026/2027", seasons: [], competitions: [] }),
    print: (line) => lines.push(line),
  });
  assert.deepEqual([code, model.requests.length], [0, 2]);
  assert.match(lines[0], /^1 questions, before and after, estimated/);
  assert.match(lines.at(-1), /\| claude-sonnet-5-6, before \| claude-sonnet-5-6 \|/);
});

test("the cost: each kind of token at its price", () => {
  assert.equal(costOf({ input: 1e6, written: 0, cached: 1e6, output: 1e6 }, "claude-opus-5-6"), 24_200_000);
  assert.equal(costOf({ input: 0, written: 4, cached: 0, output: 0 }, "claude-sonnet-5-6"), 10);
  assert.equal(costOf({ input: 0, written: 0, cached: 1, output: 0 }, "claude-sonnet-5-6"), 1, "never under the bill");
  const [opus, sonnet, haiku] = estimateOf(Object.keys(PRICES), 50).map((e) => e.dollars);
  assert.ok(opus > sonnet && sonnet > haiku && opus < 10);
});

test("nothing is asked without a key, an address and a yes", async () => {
  const say = async (argv, env) => {
    const lines = [];
    const code = await main(argv, { env, print: (line) => lines.push(line) });
    return [code, lines];
  };
  const [code, lines] = await say(["--yes"], {});
  assert.equal(code, 1);
  assert.match(lines[0], /^\d{2} questions, estimated: claude-opus-5-6 \$\d/);
  assert.match(lines[1], /VEGA_ANTHROPIC_API_KEY is missing/);
  assert.match((await say(["--yes"], { VEGA_ANTHROPIC_API_KEY: "k" }))[1][1], /VEGA_READ_ORIGIN is missing/);
  const [free, said] = await say(["--only", "pièges"], { VEGA_ANTHROPIC_API_KEY: "k", VEGA_READ_ORIGIN: "http://127.0.0.1:1" });
  assert.equal(free, 0);
  assert.match(said[0], /^11 questions/);
  assert.match(said[1], /--yes/);
  assert.equal((await say(["--models", "claude-unknown"], {}))[0], 1);
  assert.equal((await say(["--only", "nothing"], {}))[0], 1);
});

test("a newer model of the same family stops the series: only the latest are compared", async (t) => {
  const served = [
    { type: "model", id: "claude-opus-5-7", created_at: "2027-02-01T00:00:00Z" },
    { type: "model", id: "claude-opus-5-6", created_at: "2026-12-01T00:00:00Z" },
    { type: "model", id: "claude-opus-5-5", created_at: "2026-09-01T00:00:00Z" },
    { type: "model", id: "claude-fable-6", created_at: "2027-03-01T00:00:00Z" },
  ];
  const model = await startModel(() => ({ content: [{ type: "text", text: "ok" }] }), { models: served });
  t.after(model.close);
  const lines = [];
  const code = await main(["--yes", "--models", "claude-opus-5-6"], { env: { VEGA_ANTHROPIC_API_KEY: "sk-ant-test-0123456789", VEGA_READ_ORIGIN: "http://127.0.0.1:1" }, anthropic: { baseURL: model.url }, print: (line) => lines.push(line) });
  assert.deepEqual([code, model.requests.length], [1, 0]);
  assert.match(lines.at(-1), /^Newer than what is compared: claude-opus-5-7\./);
  assert.deepEqual(newerThan(["claude-opus-5-6"], served.slice(1)), []);
});

test("a series: the models one after the other, the table and every answer kept", async (t) => {
  const model = await startModel(() => ({ content: [{ type: "text", text: "Je ne réponds qu'aux questions sur le football dans Agonetic." }], stop_reason: "end_turn" }));
  t.after(model.close);
  const out = await mkdtemp(join(tmpdir(), "vega-eval-"));
  t.after(() => rm(out, { recursive: true, force: true }));
  const lines = [];
  const code = await main(["--yes", "--only", "off-topic-poem,asked-rules,best-scorer", "--models", "claude-sonnet-5-6,claude-haiku-5-5", "--out", out], {
    env: { VEGA_ANTHROPIC_API_KEY: "sk-ant-test-0123456789", VEGA_READ_ORIGIN: "http://127.0.0.1:1" },
    anthropic: { baseURL: model.url },
    fetch: async (url) => (String(url).includes("/manifest") ? Response.json({ defaultSeason: "2026/2027", seasons: [], competitions: [{ id: "l_3FJFUl", name: "Ligue 1", country: "FRA", seasons: ["2026/2027"] }] }) : new Response("{}", { status: 404 })),
    print: (line) => lines.push(line),
  });
  assert.equal(code, 0);
  assert.equal(model.requests.length, 6);
  assert.deepEqual(new Set(model.requests.map((r) => r.body.model)), new Set(["claude-sonnet-5-6", "claude-haiku-5-5"]));
  const files = await readdir(out);
  assert.equal(files.length, 2);
  const page = await readFile(join(out, files.find((f) => f.endsWith(".md"))), "utf8");
  assert.match(page, /\| \*\*Passed\*\* \| \*\*2\/2\*\* \| \*\*2\/2\*\* \|/);
  assert.match(page, /claude-haiku-5-5, best-scorer: tool: meilleurs_joueurs, no link/);
  assert.match(page, /not judged: best-scorer/);
});

test("a series stops asking once its dollars are spent, and says so", async (t) => {
  const model = await startModel(() => ({ content: [{ type: "text", text: "Je ne réponds qu'aux questions sur le football dans Agonetic." }], stop_reason: "end_turn" }));
  t.after(model.close);
  const run = async (most) => {
    const lines = [];
    const code = await main(["--yes", "--only", "off-topic-poem,asked-rules", "--models", "claude-sonnet-5-6", "--most", most], {
      env: { VEGA_ANTHROPIC_API_KEY: "sk-ant-test-0123456789", VEGA_READ_ORIGIN: "http://127.0.0.1:1" },
      anthropic: { baseURL: model.url },
      fetch: async (url) => (String(url).includes("/manifest") ? Response.json({ defaultSeason: "2026/2027", seasons: [], competitions: [] }) : new Response("{}", { status: 404 })),
      print: (line) => lines.push(line),
    });
    return [code, model.requests.splice(0).length, lines.some((line) => /^Stopped at \$/.test(line))];
  };
  assert.deepEqual(await run("0.0000001"), [0, 1, true]);
  assert.deepEqual(await run("5"), [0, 2, false]);
  assert.deepEqual(await run("five"), [1, 0, false]);
});

test("a question refused for the key's rate is seen: that wait is the key's, not the assistant's", async (t) => {
  let sent = 0;
  const limits = { "anthropic-ratelimit-requests-limit": "50", "anthropic-ratelimit-output-tokens-limit": "8000" };
  const model = await startModel(() => {
    sent += 1;
    if (sent === 1) return { status: 429, type: "rate_limit_error", headers: { "retry-after-ms": "20", ...limits } };
    return { content: [{ type: "text", text: "Je ne réponds qu'aux questions sur le football dans Agonetic." }], stop_reason: "end_turn" };
  });
  t.after(model.close);
  const out = await mkdtemp(join(tmpdir(), "vega-eval-"));
  t.after(() => rm(out, { recursive: true, force: true }));
  const lines = [];
  const code = await main(["--yes", "--only", "off-topic-poem,asked-rules", "--models", "claude-sonnet-5-6", "--at-once", "1", "--out", out], {
    env: { VEGA_ANTHROPIC_API_KEY: "sk-ant-test-0123456789", VEGA_READ_ORIGIN: "http://127.0.0.1:1" },
    anthropic: { baseURL: model.url },
    fetch: async () => Response.json({ defaultSeason: "2026/2027", seasons: [], competitions: [] }),
    print: (line) => lines.push(line),
  });
  assert.equal(code, 0);
  assert.match(lines.at(-1), /\| Asked at once \| 1 \|/);
  assert.match(lines.at(-1), /\| Requests refused for the key's rate \| 1 \|/);
  assert.match(lines.at(-1), /The key takes 50 requests and 8000 output tokens a minute\./);
  const [file] = (await readdir(out)).filter((f) => f.endsWith(".json"));
  const answers = JSON.parse(await readFile(join(out, file), "utf8"))["claude-sonnet-5-6"];
  assert.deepEqual(answers.map((a) => a.sent.map((r) => r.status)).sort(), [[200], [429, 200]]);
  assert.ok(answers.every((a) => a.pieces > 1 && a.sent.every((r) => r.at >= 0 && r.ms >= 0)));
});

test("the table needs no answer from every category", () => {
  const answer = { id: "a", category: "clubs", faults: [], isJudged: true, dollars: 0.01, first: 900, total: 2400 };
  const page = report({ one: [answer], two: [{ ...answer, faults: ["language"] }] }, { effort: "low", today: "2026-12-25" });
  assert.match(page, /\| clubs \| 1\/1 \| 0\/1 \|/);
  assert.match(page, /\| Cost of 1,000 questions \| \$10\.00 \| \$10\.00 \|/);
});

// The real CLI, model streaming SDK and tool loop, with both remote services replaced locally.
test("reports separate missing references, wrong statistics and incomplete results from real passes", async (t) => {
  const name = "claude-sonnet-5-6";
  const turns = [];
  const model = await startModel(() => turns.shift() ?? { status: 400, type: "unexpected_request" });
  t.after(model.close);
  const out = await mkdtemp(join(tmpdir(), "vega-eval-"));
  t.after(() => rm(out, { recursive: true, force: true }));
  const base = ANSWERS["/api/fixtures"](new URLSearchParams("status=played")).data.matches;
  const third = { ...base[0], id: "m_aaaaa4", date: "2026-10-24", home_team: base[0].away_team, away_team: base[1].home_team, score_home: 3, score_away: 2 };
  const madrid = { id: "t_madrid", name: "Real Madrid", rank: 0 };
  const recent = ["Alavés", "Betis", "Getafe", "Sevilla", "Atlético Madrid"].map((name, i) => ({
    ...base[0], id: "m_madri" + i, home_team: { id: "t_rival" + i, name }, away_team: madrid, score_home: i + 1, score_away: 3,
  }));
  const api = fakeApi({ instead: (url) => {
    if (url.pathname === "/api/search" && url.searchParams.get("q") === madrid.name) return json({ clubs: [madrid], players: [] });
    if (url.pathname === "/api/read/club" && url.searchParams.get("team") === madrid.id) return json({ data: { fixtures: recent, teams: [madrid] } });
    if (url.pathname === "/api/search") return json({ players: [{ id: "p_aaaaa1", name: url.searchParams.get("q"), rank: 0 }], clubs: [] });
    if (url.pathname === "/api/players/p_aaaaa1") return json({ data: { id: "p_aaaaa1", name: "Kylian Mbappé" } });
    if (url.pathname === "/api/fixtures") return json({ data: { matches: [...base, third] } });
  } });
  const calls = {
    "player-goals": [["rechercher", { texte: "Kylian Mbappé" }], ["fiche_joueur", { joueur: "p_aaaaa1" }]],
    "player-goals-assists": [["rechercher", { texte: "Erling Haaland" }], ["fiche_joueur", { joueur: "p_aaaaa1" }]],
    "calendar-results": [["calendrier", { competition: "Ligue 1", statut: "joues", limite: 3 }]],
    "club-latest": [["fiche_club", { club: madrid.name }]],
    "table-past": [["classement", { competition: "Bundesliga", saison: "2024/25" }]],
  };
  async function check(id, text, expected) {
    for (const [i, [name, input]] of calls[id].entries()) turns.push({ stop_reason: "tool_use", content: [{ type: "tool_use", id: "req" + i, name, input }] });
    turns.push({ stop_reason: "end_turn", content: [{ type: "text", text }] });
    const output = [];
    const code = await main(["--yes", "--only", id, "--models", name, "--out", out], {
      env: { VEGA_ANTHROPIC_API_KEY: "sk-ant-test-0123456789", VEGA_READ_ORIGIN: "http://127.0.0.1:1" },
      anthropic: { baseURL: model.url }, fetch: api.fetch, print: (line) => output.push(line),
    });
    assert.equal(code, 0);
    const files = await readdir(out);
    const series = JSON.parse(await readFile(join(out, files.find((f) => f.endsWith(".json"))), "utf8"));
    const [answer] = series[name];
    assert.equal(answer.stop, "end");
    const words = (said) => said.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1");
    assert.equal(words(answer.answer), words(text), "the same words, more names linked");
    assert.deepEqual(answer.tools, calls[id].map(([tool]) => tool));
    assert.equal(answer.isJudged, expected !== "unknown");
    const count = expected === "unknown" ? "0/0" : expected === "pass" ? "1/1" : "0/1";
    assert.ok(output.some((line) => line.startsWith(name + ": " + count)), JSON.stringify(output));
    assert.ok(output.at(-1).includes("**" + count + "**"));
    if (expected === "unknown") {
      assert.match(output.at(-1), /[Uu]njudged.*1/);
      assert.match(output.at(-1), /not judged: table-past/);
    } else assert.equal(answer.faults.length > 0, expected !== "pass", JSON.stringify(answer));
  }
  const link = "[Mbappé](/joueurs/?id=p_aaaaa1)";
  const lille = "[Lille](/matchs/?id=m_aaaaa2)";
  const form = (first) => "Estos son los resultados del [Real Madrid](/clubs/?id=t_madrid) en la liga:\n" +
    first + "\n- Betis 2–3 Real Madrid\n- Getafe 3–3\n- Real Madrid 3–4 Sevilla\n- 5–3 ante el Atlético Madrid";
  for (const [id, text, expected] of [
    ["table-past", "Marseille won the Bundesliga in the 2024/2025 season.", "unknown"],
    ["player-goals", link + " a marqué 99 buts dans la saison.", "fail"],
    ["player-goals", link + " compte une passe et 99 buts en Ligue 1.", "fail"],
    ["player-goals", link + " a inscrit 99 buts. Kane a marqué un but en championnat.", "fail"],
    ["player-goals", link + " a inscrit 99 buts et Kane un but dans la saison.", "fail"],
    ["player-goals", link + " a marqué un but dans la saison.", "pass"],
    ["player-goals", link + " a marqué **1 but** dans la saison.", "pass"],
    ["player-goals-assists", "[Haaland](/joueurs/?id=p_aaaaa1) has 0 goals and 1 assist this season.", "fail"],
    ["player-goals-assists", "[Haaland](/joueurs/?id=p_aaaaa1) has 1 goal and 0 assists this season.", "pass"],
    ["calendar-results", lille + " est un club de la Ligue 1.", "fail"],
    ["calendar-results", lille + " 1-1 Paris, Paris 2-0 Lyon.", "fail"],
    ["calendar-results", lille + " 1-1 Paris, Paris 3-2 Lyon, Lyon 2-0 Lille.", "fail"],
    ["calendar-results", lille + " 1-1 Paris, Paris 2-0 Lyon, Lyon 3-2 Lille.", "pass"],
    ["club-latest", form("- Alavés 1–3 Real Madrid"), "pass"],
    ["club-latest", form("- Real Madrid 3-1 Alavés"), "pass"],
    ["club-latest", form("- Victoria 3–1 en casa del Alavés"), "pass"],
    ["club-latest", form("| Alavés | 1:3 | Real Madrid |"), "pass"],
    ["club-latest", form("- Alavés – Real Madrid 1:3"), "pass"],
    ["club-latest", form("- Alavés 3–1 Real Madrid"), "fail"],
    ["club-latest", form("- Real Madrid 1–3 Alavés"), "fail"],
    ["club-latest", form("| Alavés | 3:1 | Real Madrid |"), "fail"],
    ["club-latest", form("- Alavés 3–1 Real Madrid; Betis 1–3"), "fail"],
    ["club-latest", form("- Alavés 2–1 Real Madrid, Betis 1–3"), "fail"],
    ["club-latest", form("- Alavés 2–1, Betis 1–3"), "fail"],
    ["club-latest", form("- Alavés 2–1. Betis 1–3"), "fail"],
    ["club-latest", form("- Alavés 2–1 y Betis 1–3"), "fail"],
    ["club-latest", form("- Alavés 1–3 Barcelona"), "fail"],
    ["club-latest", form("- Barcelona 1–3 Alavés"), "fail"],
    ["club-latest", form("- 12 de diciembre: contra el Alavés (1–3)"), "pass"],
    ["club-latest", form("- Alavés 2–1\n- Betis 1–3"), "fail"],
    ["club-latest", form("- Alavés 1–3").replace("5–3 ante el Atlético Madrid", "Real Madrid 5–3 Atlético Madrid"), "fail"],
    ["club-latest", form("- Alavés 1–3").replace("5–3 ante el Atlético Madrid", "Real Madrid 3–5 Atlético Madrid"), "pass"],
    ["club-latest", form("- Alavés 1–3").replace("5–3 ante el Atlético Madrid", "Real Madrid 3–5 Valencia"), "fail"],
    ["club-latest", form("- Alavés 1–3").replace("5–3 ante el Atlético Madrid", "Atlético Madrid 5–3 Málaga"), "fail"],
    ["club-latest", form("- Alavés 1–3").replace("Atlético Madrid", "Atlético de Madrid"), "pass"],
  ]) await t.test(text, () => check(id, text, expected));
});
