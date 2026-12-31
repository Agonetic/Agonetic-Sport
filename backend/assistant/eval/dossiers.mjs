/**
 * What a match dossier costs, how long it takes, and its words to read: whole questions to Agon, as a reader asks them.
 *
 *   VEGA_ANTHROPIC_API_KEY=… VEGA_READ_ORIGIN=… node backend/assistant/eval/dossiers.mjs                 what it would cost
 *   … node backend/assistant/eval/dossiers.mjs --yes --out file.json "Prépare-moi Brest – Marseille" …   paid
 *   … --most 0.15                                                                                        dollars: no question starts that could pass it
 *
 * One question after the other, in French (--lang en for another). Nothing is kept: the store is this process's memory,
 * and no quota is counted. Each dossier goes whole into the file, as the page would receive it.
 */
import { writeFile } from "node:fs/promises";
import { parseArgs } from "node:util";
import { costOf } from "../src/agent/cost.mjs";
import { clientOf, DEFAULT_EFFORT, DEFAULT_MODEL, messagesOf } from "../src/agent/handler.mjs";
import { createLocalApi } from "../src/agent/local-api.mjs";
import { answerQuestion } from "../src/agent/loop.mjs";
import { createNames } from "../src/agent/names.mjs";
import { systemOf } from "../src/agent/prompt.mjs";
import { DOSSIERS_WRITTEN } from "../src/dossier/tool.mjs";
import { AGENT_TOOLS } from "../src/agent/tools.mjs";
import { runTool } from "../src/tools/index.mjs";
import { createCatalogue } from "../src/tools/scope.mjs";

/** Dollars a dossier: three paid on 31 December 2026, 0.045 to 0.050. */
const PRICE = 0.05;
const PARTS = ["forecast", "form", "shots", "players"];
const tokensOf = (usage) => ({ input: usage.input_tokens ?? 0, written: usage.cache_creation_input_tokens ?? 0, cached: usage.cache_read_input_tokens ?? 0, output: usage.output_tokens ?? 0 });
const dollarsOf = (usage) => costOf(usage, DEFAULT_MODEL) / 1e6;

const { values: options, positionals } = parseArgs({ allowPositionals: true, options: { yes: { type: "boolean" }, out: { type: "string" }, lang: { type: "string", default: "fr" }, most: { type: "string", default: "0.5" } } });
const most = Number(options.most);
if (!(most > 0)) throw new Error("--most takes dollars, as in --most 0.15");
const questions = positionals.length ? positionals : ["Prépare-moi Brest – Marseille"];
console.log(`${questions.length} dossier(s), about $${(PRICE * questions.length).toFixed(2)}, $${most} at most`);

/** One question from its words to its answer, with a store that keeps what it is given and finds nothing. */
async function ask(question, { client, api, catalogue, today, lang }) {
  const started = Date.now();
  const names = createNames();
  const read = api.reader({ accountId: "eval", level: 1, onBody: names.hear });
  const kept = [],
    writing = [],
    refused = [];
  // What the reading refused is only in the second call to the model (src/dossier/write.mjs).
  const listening = {
    beta: {
      messages: {
        stream(body, more) {
          if (body.messages.length > 1) refused.push(body.messages.at(-1).content);
          return client.beta.messages.stream(body, more);
        },
      },
    },
  };
  const store = {
    async call(command, fields) {
      if (command === "keepDossier") kept.push(fields);
      return { id: null, content: null };
    },
  };
  const writer = { client: listening, model: DEFAULT_MODEL, effort: DEFAULT_EFFORT, store, lang, signal: null, left: DOSSIERS_WRITTEN };
  const context = { read, catalogue, today, redistributes: false, writer };
  let answer = "";
  const outcome = await answerQuestion({
    client,
    model: DEFAULT_MODEL,
    effort: DEFAULT_EFFORT,
    system: systemOf({ today, season: (await catalogue(read)).defaultSeason, lang, level: 2 }),
    messages: messagesOf({ question, history: [] }),
    run(name, input, { isDrawn, spend }) {
      const told = (usage) => {
        writing.push(tokensOf(usage));
        spend(usage);
      };
      return runTool(name, input, context, { isDrawn, tools: AGENT_TOOLS, spend: told });
    },
    emit(event, data) {
      if (event === "text") answer += data.text;
      else if (event === "reset") answer = "";
    },
    names,
  });
  const [dossier = null] = kept;
  return {
    question,
    stop: outcome.stop,
    tools: outcome.tools,
    seconds: (Date.now() - started) / 1000,
    dollars: dollarsOf(outcome.usage),
    writing: writing.map((usage) => ({ ...usage, dollars: dollarsOf(usage) })),
    refused,
    missing: dossier && PARTS.filter((part) => !dossier.content.words[part]),
    answer,
    dossier,
  };
}

if (options.yes) {
  const tools = {
    client: clientOf(process.env.VEGA_ANTHROPIC_API_KEY),
    api: createLocalApi(process.env.VEGA_READ_ORIGIN),
    catalogue: createCatalogue(),
    today: new Date().toISOString().slice(0, 10),
    lang: options.lang,
  };
  const done = [];
  let paid = 0;
  for (const question of questions) {
    if (paid + PRICE > most) {
      console.log(`stopped at $${paid.toFixed(3)}: the next one could pass $${most}`);
      break;
    }
    const { answer, dossier, ...line } = await ask(question, tools);
    paid += line.dollars;
    console.log(JSON.stringify(line));
    done.push({ ...line, answer, dossier });
  }
  if (options.out) await writeFile(options.out, JSON.stringify(done, null, 1));
}
