/**
 * The assistant on this computer, for the site in development: node backend/assistant/src/agent/local.mjs [--fake]
 *
 * `--fake`: a scripted model (test/support-model.mjs) in place of the API, with the real tools; no key, no cost.
 * Without it, VEGA_ANTHROPIC_API_KEY pays. VEGA_READ_ORIGIN: the read API (http://127.0.0.1:8765 by default).
 * PORT (8791), LOCAL_LEVEL (the plan of whoever asks, 2 by default), LOCAL_CLUB (their favourite club, « t_…=Its name »),
 * VEGA_ASSISTANT_MODEL, VEGA_ASSISTANT_EFFORT.
 *
 * Nobody is verified: any X-Vega-Session is one account of LOCAL_LEVEL, its week counted in memory. Never deployed
 * (lambda/assistant-index.mjs is), and it listens to this computer alone.
 */
import { createServer } from "node:http";
import { ASSISTANT_LEVEL, ASSISTANT_PLANS, QUESTION_HELD } from "../../../../dashboard/shared/assistant-plans.js";
import { StoreRefusal } from "../../../account/src/store-client.mjs";
import { createLocalApi } from "./local-api.mjs";
import { clientOf, createAssistant, PATH } from "./handler.mjs";
import { nodeListener } from "./http.mjs";

const level = Number(process.env.LOCAL_LEVEL ?? 2);
const port = Number(process.env.PORT ?? 8791);
const [clubId, clubName] = process.env.LOCAL_CLUB?.split("=") ?? [];
const favorites = clubName ? [{ kind: "clubs", id: clubId, name: clubName }] : [];
const isFake = process.argv.includes("--fake");

/** The store's commands, counted in memory: a restart empties the week, and the dossiers with it. */
function memoryStore() {
  const plan = ASSISTANT_PLANS[level];
  const dossiers = new Map();
  const matter = ({ matchId, lang, madeFrom }) => [matchId, lang, madeFrom].join();
  let spent = 0;
  const now = new Date();
  const day = now.toISOString().slice(0, 10);
  const resetsOn = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 7 - ((now.getUTCDay() + 6) % 7))).toISOString().slice(0, 10);
  const share = (cost) => Math.min(100, Math.floor((100 * cost) / plan.week));
  return {
    async call(command, { isRefunded, cost, ...given }) {
      if (command === "findDossier") return [...dossiers.values()].find((d) => d.matter === matter(given)) ?? { id: null, content: null };
      if (command === "keepDossier") {
        dossiers.set(given.dossierId, { id: given.dossierId, match: given.matchId, lang: given.lang, madeAt: new Date().toISOString(), content: given.content, matter: matter(given) });
        return { id: given.dossierId };
      }
      if (command === "openDossier") {
        if (!dossiers.has(given.dossierId)) throw new StoreRefusal("DOSSIER_GONE", "no such dossier");
        const { matter: _, ...dossier } = dossiers.get(given.dossierId);
        return dossier;
      }
      if (command === "closeQuestion") {
        if (!isRefunded) spent += cost;
        return { closed: true, refunded: isRefunded, used: share(spent) };
      }
      // Nothing is kept here: the page has its own tab for that.
      if (command === "keepTurn") return { kept: false };
      if (!plan) throw new StoreRefusal("LEVEL_REQUIRED", "the plan does not open the assistant", { minimumLevel: ASSISTANT_LEVEL });
      if (spent >= plan.week) throw new StoreRefusal("QUOTA_REACHED", "the week is used up", { scope: "week", level, resetsOn });
      return { level, day, used: share(spent + QUESTION_HELD), resetsOn, favorites };
    },
  };
}

let client;
if (isFake) {
  const { demo, startModel } = await import("../../test/support-model.mjs");
  const { url } = await startModel(demo, { delayMs: 25 });
  client = clientOf("no-key-is-needed-here", { baseURL: url });
} else {
  if (!process.env.VEGA_ANTHROPIC_API_KEY) throw new Error("VEGA_ANTHROPIC_API_KEY, or --fake");
  client = clientOf(process.env.VEGA_ANTHROPIC_API_KEY);
}

const serve = createAssistant({
  verifier: { verify: async (token) => (token ? { ok: true, accountId: "local" } : { ok: false, reason: "missing" }) },
  store: memoryStore(),
  api: createLocalApi(process.env.VEGA_READ_ORIGIN ?? "http://127.0.0.1:8765"),
  client,
  ...(process.env.VEGA_ASSISTANT_MODEL && { model: process.env.VEGA_ASSISTANT_MODEL }),
  ...(process.env.VEGA_ASSISTANT_EFFORT && { effort: process.env.VEGA_ASSISTANT_EFFORT }),
  log: console.log,
});
createServer(nodeListener(serve)).listen(port, "127.0.0.1", () => console.log(`http://127.0.0.1:${port}${PATH}, plan ${level}${isFake ? ", scripted model" : ""}`));
