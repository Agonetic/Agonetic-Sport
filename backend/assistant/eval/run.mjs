/**
 * The questions put to the models, to choose one on facts or to judge a change: what passes, what it costs, how long a reader waits.
 *
 *   VEGA_ANTHROPIC_API_KEY=… VEGA_READ_ORIGIN=… node backend/assistant/eval/run.mjs            what it would cost
 *   … node backend/assistant/eval/run.mjs --yes                                                 the series, paid
 *
 * --against folder: another copy of backend/assistant (a worktree of main) answers the same questions at the same moment,
 * so a change is judged before and after on one table. The questions, the facts and the checks stay these ones.
 * --most 2.5: no question is asked once the answers have cost that many dollars, those under way aside.
 * --models a,b   --effort low  --only category-or-id,…   --out folder (the table, and every answer to read)
 *
 * VEGA_READ_ORIGIN: the read API with the real season (CloudFront, or a replay). While its paywall is on, VEGA_PASS_KEYS
 * and VEGA_PASS_KEY_CURRENT too, or VEGA_EVAL_FREE=1: every question a free account's, what a plan opens not judged. No quota is counted: this never goes through the account store.
 */
import { mkdir, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { costOf, PRICES } from "../src/agent/cost.mjs";
import { answerQuestion } from "../src/agent/loop.mjs";
import { createLocalApi } from "../src/agent/local-api.mjs";
import { clientOf, DEFAULT_EFFORT, messagesOf } from "../src/agent/handler.mjs";
import { systemOf } from "../src/agent/prompt.mjs";
import { runTool } from "../src/tools/index.mjs";
import { createCatalogue } from "../src/tools/scope.mjs";
import { faultsOf, unreadNumbers } from "./check.mjs";
import { QUESTIONS } from "./questions.mjs";

/** What answers: this folder's code, or another copy's. */
const HERE = { answerQuestion, systemOf, runTool, createCatalogue };
async function codeOf(folder) {
  const from = (path) => import(pathToFileURL(resolve(folder, "src", path)).href);
  const [loop, prompt, tools, scope] = await Promise.all(["agent/loop.mjs", "agent/prompt.mjs", "tools/index.mjs", "tools/scope.mjs"].map(from));
  return { answerQuestion: loop.answerQuestion, systemOf: prompt.systemOf, runTool: tools.runTool, createCatalogue: scope.createCatalogue };
}

/** The tokens of an ordinary question, three turns and three reads: a guess, until a series has been paid. */
const GUESS = { input: 300, written: 6000, cached: 14_000, output: 1000 };
const AT_ONCE = 3;
const familyOf = (id) => /^claude-([a-z]+)-/.exec(id)?.[1];

/** Those of `served` (the API's list of models) that came out after ours of the same family: only the latest are compared. */
export function newerThan(ours, served) {
  const bornOn = (id) => Date.parse(served.find((m) => m.id === id)?.created_at ?? 0);
  return served.filter((m) => ours.some((id) => familyOf(id) === familyOf(m.id) && Date.parse(m.created_at) > bornOn(id))).map((m) => m.id);
}

export const estimateOf = (models, count) => models.map((model) => ({ model, dollars: (count * costOf(GUESS, model)) / 1e6 }));
const middle = (values, share = 0.5) => [...values].sort((a, b) => a - b)[Math.min(values.length - 1, Math.floor(values.length * share))] ?? 0;
const seconds = (ms) => (ms / 1000).toFixed(1);

/** One question to one model: its answer, its faults, its cost and its times. */
export async function ask(question, { client, model, effort, api, catalogue, today, code = HERE, held = catalogue, isFree = false }) {
  const level = isFree ? 1 : (question.level ?? 2);
  const read = api.reader({ accountId: "eval", level });
  const season = (await held(read)).defaultSeason;
  let answer = "",
    first = null,
    drawnAt = null;
  const reads = [], charts = [];
  // The part of the wait spent in our own reads, those made together counted once.
  let reading = 0,
    open = 0,
    since = 0;
  const started = Date.now();
  const outcome = await code.answerQuestion({
    client,
    model,
    effort,
    system: code.systemOf({ today, season, lang: question.lang, level }),
    messages: messagesOf({ question: question.question, history: question.history ?? [] }),
    run: async (name, input, options) => {
      if (!open++) since = Date.now();
      const out = await code.runTool(name, input, { read, catalogue: held, today, redistributes: false }, options).finally(() => {
        if (!--open) reading += Date.now() - since;
      });
      const value = question.patch && out.ok ? question.patch(name, out.value) : out.value;
      reads.push({ name, input, ok: out.ok, value });
      return { ...out, value };
    },
    emit: (event, data) => {
      if (event === "reset") answer = "";
      if (event === "chart") {
        drawnAt ??= Date.now() - started;
        charts.push(data);
      }
      if (event !== "text") return;
      first ??= Date.now() - started;
      answer += data.text;
    },
  });
  const ended = Date.now();
  // The facts after the answer, with the widest pass there is: a match may end in between, so a miss is worth a look.
  const whole = api.reader({ accountId: "eval", level: isFree ? 1 : 4 });
  const facts = await question.facts?.(async (name, input) => (await runTool(name, input, { read: whole, catalogue, today, redistributes: false })).value).catch(() => null);
  const said = { ...outcome, answer, charts };
  const sources = JSON.stringify([question.question, question.history ?? [], reads, charts, today, season]);
  return {
    id: question.id,
    category: question.category,
    question: question.question,
    answer,
    models: outcome.models,
    tools: outcome.tools,
    turns: outcome.turns,
    stop: outcome.stop,
    fault: outcome.fault,
    facts: facts ?? null,
    isJudged: !question.facts || Boolean(facts),
    faults: faultsOf(question, said, facts),
    unread: unreadNumbers(answer, sources),
    usage: outcome.usage,
    dollars: costOf(outcome.usage, model) / 1e6,
    // What the reader waits for first, words or a chart.
    first: Math.min(first ?? Infinity, drawnAt ?? Infinity, ended - started),
    total: ended - started,
    reading,
    charts,
    reads,
  };
}

/**
 * Every question to one model, a few at once, the first alone so the others find the prompt already kept. `purse`:
 * { spent, most } in dollars, shared by every series of a run; once it is spent the questions left are not asked.
 */
export async function series(questions, { purse = { spent: 0, most: Infinity }, ...setting }) {
  const answers = [];
  const left = [...questions];
  const one = async () => {
    const answer = await ask(left.shift(), setting);
    purse.spent += answer.dollars;
    answers.push(answer);
  };
  const next = async () => {
    while (left.length && purse.spent < purse.most) await one();
  };
  if (left.length && purse.spent < purse.most) await one();
  await Promise.all(Array.from({ length: AT_ONCE }, next));
  return answers.sort((a, b) => questions.findIndex((q) => q.id === a.id) - questions.findIndex((q) => q.id === b.id));
}

function passed(answers) {
  const judged = answers.filter((a) => a.isJudged);
  return `${judged.filter((a) => !a.faults.length).length}/${judged.length}`;
}
const unjudgedCount = (answers) => answers.filter((a) => !a.isJudged).length;
const row = (cells) => `| ${cells.join(" | ")} |`;
/** The comparison as a Markdown page: `runs` is { model: answers }. */
export function report(runs, { effort, today }) {
  const models = Object.keys(runs);
  const categories = [...new Set(Object.values(runs).flat().map((a) => a.category))];
  const lines = [
    `# The assistant's models, ${today}, effort ${effort}`,
    "",
    row(["", ...models]),
    row(["---", ...models.map(() => "---:")]),
    row(["**Passed**", ...models.map((m) => `**${passed(runs[m])}**`)]),
    row(["Unjudged", ...models.map((m) => unjudgedCount(runs[m]))]),
    ...categories.map((category) => row([category, ...models.map((m) => passed(runs[m].filter((a) => a.category === category)))])),
    row(["Cost of a question", ...models.map((m) => `$${(runs[m].reduce((sum, a) => sum + a.dollars, 0) / runs[m].length).toFixed(4)}`)]),
    row(["Cost of 1,000 questions", ...models.map((m) => `$${((1000 * runs[m].reduce((sum, a) => sum + a.dollars, 0)) / runs[m].length).toFixed(2)}`)]),
    row(["Turns with the model, mean", ...models.map((m) => (runs[m].reduce((sum, a) => sum + (a.turns ?? 0), 0) / runs[m].length).toFixed(1))]),
    row(["First word or chart, median", ...models.map((m) => `${seconds(middle(runs[m].map((a) => a.first)))} s`)]),
    row(["Whole answer, median", ...models.map((m) => `${seconds(middle(runs[m].map((a) => a.total)))} s`)]),
    row(["Whole answer, slowest tenth", ...models.map((m) => `${seconds(middle(runs[m].map((a) => a.total), 0.9))} s`)]),
    row(["Of which our reads, median", ...models.map((m) => `${seconds(middle(runs[m].map((a) => a.reading)))} s`)]),
    "",
    "## What did not pass",
    "",
  ];
  for (const model of models) for (const a of runs[model].filter((one) => one.faults.length)) lines.push(`- ${model}, ${a.id}: ${a.faults.join(", ")}`);
  lines.push("", "## Numbers no read holds, to look at", "");
  for (const model of models) for (const a of runs[model].filter((one) => one.unread?.length)) lines.push(`- ${model}, ${a.id}: ${a.unread.join(", ")}`);
  const unjudged = [...new Set(Object.values(runs).flat().filter((a) => !a.isJudged).map((a) => a.id))];
  if (unjudged.length) lines.push("", `Facts Agonetic did not have, so not judged: ${unjudged.join(", ")}.`);
  return `${lines.join("\n")}\n`;
}

/** The command. `print` and `env` for tests; gives the exit code. */
export async function main(argv, { env = process.env, print = console.log, anthropic = {}, fetch: ask_ } = {}) {
  const option = (name) => (argv.includes(name) ? argv[argv.indexOf(name) + 1] : null);
  const models = option("--models")?.split(",") ?? Object.keys(PRICES);
  const unknown = models.find((model) => !Object.hasOwn(PRICES, model));
  if (unknown) return print(`No price for ${unknown}: add it to PRICES.`), 1;
  const only = option("--only")?.split(",");
  const questions = QUESTIONS.filter((q) => !only || only.includes(q.id) || only.includes(q.category));
  if (!questions.length) return print("No such question."), 1;
  const against = option("--against");
  const before = against ? await codeOf(against) : null;
  const estimate = estimateOf(models, questions.length * (before ? 2 : 1));
  print(`${questions.length} questions${before ? ", before and after" : ""}, estimated: ${estimate.map((e) => `${e.model} $${e.dollars.toFixed(2)}`).join(", ")}, $${estimate.reduce((sum, e) => sum + e.dollars, 0).toFixed(2)} in all.`);
  if (!env.VEGA_ANTHROPIC_API_KEY) return print("VEGA_ANTHROPIC_API_KEY is missing: nothing was asked."), 1;
  if (!env.VEGA_READ_ORIGIN) return print("VEGA_READ_ORIGIN is missing: nothing was asked."), 1;
  if (!argv.includes("--yes")) return print("Nothing was asked. Add --yes to pay for it."), 0;

  const most = Number(option("--most") ?? Infinity);
  if (!(most > 0)) return print("--most takes dollars. Nothing was asked."), 1;
  const purse = { spent: 0, most };
  const effort = option("--effort") ?? DEFAULT_EFFORT;
  const today = new Date().toISOString().slice(0, 10);
  const client = clientOf(env.VEGA_ANTHROPIC_API_KEY, anthropic);
  const served = [];
  for await (const one of client.models.list()) served.push(one);
  const newer = newerThan(models, served);
  if (newer.length) return print(`Newer than what is compared: ${newer.join(", ")}. Put their price in PRICES in place of the older one's. Nothing was asked.`), 1;
  const api = createLocalApi(env.VEGA_READ_ORIGIN, { env, ...(ask_ && { fetch: ask_ }) });
  const runs = {};
  for (const model of models) {
    const setting = { client, model, effort, api, catalogue: createCatalogue(), today, purse, isFree: Boolean(env.VEGA_EVAL_FREE) };
    const arms = [...(before ? [[`${model}, before`, { ...setting, code: before, held: before.createCatalogue() }]] : []), [model, setting]];
    await Promise.all(arms.map(async ([name, one]) => (runs[name] = await series(questions, one))));
    for (const [name] of arms) print(`${name}: ${passed(runs[name])}, ${unjudgedCount(runs[name])} unjudged, $${runs[name].reduce((sum, a) => sum + a.dollars, 0).toFixed(2)}`);
  }
  if (purse.spent >= most) print(`Stopped at $${purse.spent.toFixed(2)}, for --most ${most}: the questions left were not asked.`);
  const page = report(runs, { effort, today });
  print(`\n${page}`);
  const out = option("--out");
  if (out) {
    await mkdir(out, { recursive: true });
    await writeFile(join(out, `${today}-models.md`), page);
    await writeFile(join(out, `${today}-answers.json`), `${JSON.stringify(runs, null, 2)}\n`);
  }
  return 0;
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) process.exitCode = await main(process.argv.slice(2));
