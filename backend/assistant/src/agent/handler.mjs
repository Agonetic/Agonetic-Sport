/**
 * The assistant's request: POST /assistant/ask (README.md, The assistant's request). The session is verified, the
 * question is opened on the account's week before anything is spent, the answer is streamed, and the question is
 * closed at its cost whatever happened, given back when nothing was answered. What was answered is kept in the
 * account's own conversations when the page names one. No question, no answer and no account in any log.
 * Beside it, GET /assistant/dossiers/<id>: a match dossier, for anyone who has its link (section 10).
 * Failure modes: FAILURE_MODES.md, sections 2, 4 and 8.
 */
import Anthropic from "@anthropic-ai/sdk";
import { QUESTION_HELD, QUESTION_MAX } from "../../../../dashboard/shared/assistant-plans.js";
import { dossierAt } from "../../../../dashboard/shared/dossiers.js";
import { isConversationId } from "../../../account/src/conversation-store.mjs";
import { createAddressSeal } from "../../../account/src/alert-address.mjs";
import { keyringOf } from "../../../account/src/front.mjs";
import { createSessionVerifier } from "../../../account/src/session.mjs";
import { createStoreClient, lambdaInvoker, StoreRefusal, StoreUnavailable } from "../../../account/src/store-client.mjs";
import { DOSSIERS_WRITTEN } from "../dossier/tool.mjs";
import { createApi } from "../tools/api.mjs";
import { runTool } from "../tools/index.mjs";
import { AGENT_TOOLS } from "./tools.mjs";
import { createCatalogue, ToolRefusal } from "../tools/scope.mjs";
import { pages } from "../tools/shape.mjs";
import { costOf, PRICES } from "./cost.mjs";
import { answerQuestion, LIMITS } from "./loop.mjs";
import { createNames } from "./names.mjs";
import { LANGS, systemOf } from "./prompt.mjs";
import { clockIn, inZone, zoneOf } from "./zone.mjs";

export const PATH = "/assistant/ask";
/** Where the site reads a match dossier for whoever has its link: BASE + its address on the site. */
export const BASE = "/assistant";
/** Chosen on the fifty questions of eval/: as right as Opus 5.6 there, for half its price (README.md). */
export const DEFAULT_MODEL = "claude-sonnet-5-6";
export const DEFAULT_EFFORT = "low";
/** The earlier turns a question may carry, and the characters read of each of their texts. */
export const HISTORY_MAX = 6;
export const TURN_MAX = 4000;
const MAX_BODY = 128 * 1024;
const KEEP_ALIVE_MS = 10_000;
const JSON_TYPE = /^application\/json\s*(;.*)?$/i;
const EFFORTS = ["low", "medium", "high", "xhigh", "max"];

/** status, retry, message, by code. */
const CODES = {
  INVALID_REQUEST: [400, false, "Requête invalide."],
  NOT_FOUND: [404, false, "Route inconnue."],
  METHOD_NOT_ALLOWED: [405, false, "Méthode non permise."],
  UNSUPPORTED_MEDIA_TYPE: [415, false, "Corps JSON attendu."],
  BODY_TOO_LARGE: [413, false, "Corps trop volumineux."],
  INVALID_JSON: [400, false, "JSON invalide."],
  DOSSIER_GONE: [404, false, "Ce dossier n'existe pas."],
  SESSION_REQUIRED: [401, false, "Session requise."],
  SESSION_EXPIRED: [401, true, "Session expirée."],
  SESSION_INVALID: [401, false, "Session invalide."],
  AUTH_UNAVAILABLE: [503, true, "Connexion momentanément indisponible."],
  QUOTA_REACHED: [429, false, "Limite de la semaine atteinte."],
  LEVEL_REQUIRED: [403, false, "L'assistant est compris dans les offres Plus et Pro."],
  ACCOUNT_ERASED: [410, false, "Ce compte a été supprimé."],
  STORE_UNAVAILABLE: [503, true, "Comptes momentanément indisponibles."],
  NOT_CONFIGURED: [503, false, "Assistant non configuré."],
  INTERNAL: [500, false, "Erreur interne."],
  // In the stream, once the answer has begun.
  ASSISTANT_BUSY: [503, true, "L'assistant est très demandé. Réessayez dans un instant."],
  ASSISTANT_UNAVAILABLE: [503, false, "L'assistant est momentanément fermé."],
  ASSISTANT_TIMEOUT: [504, true, "La réponse a pris trop de temps. Réessayez."],
  ASSISTANT_NO_ANSWER: [502, true, "L'assistant n'a pas pu répondre. Réessayez."],
};
const SESSION_CODES = { missing: "SESSION_REQUIRED", expired: "SESSION_EXPIRED", unavailable: "AUTH_UNAVAILABLE" };
const BASE_HEADERS = { "cache-control": "no-store", "x-content-type-options": "nosniff" };
const STREAM_HEADERS = { ...BASE_HEADERS, "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-store, no-transform", "x-accel-buffering": "no" };

const faultOf = (code, details = {}) => ({ code, message: CODES[code][2], retry: CODES[code][1], ...details });
const failure = (code, { headers = {}, details } = {}) => ({
  status: CODES[code][0],
  headers: { ...BASE_HEADERS, "content-type": "application/json; charset=utf-8", ...headers },
  body: JSON.stringify({ ok: false, error: faultOf(code, details) }),
});

const isText = (value) => typeof value === "string" && value.isWellFormed();
const isRecord = (value, keys) => value !== null && typeof value === "object" && !Array.isArray(value) && Object.keys(value).every((key) => keys.includes(key));
const cut = (text) => (text.length > TURN_MAX ? `${text.slice(0, TURN_MAX).toWellFormed()}…` : text);

/** The body's question, or null: { question, history, lang, conversation }. `conversation`: the page's name for it, or null: nothing is kept. */
export function questionOf(body) {
  if (!isRecord(body, ["question", "history", "lang", "conversation"])) return null;
  const { question, history = [], lang, conversation = null } = body;
  if (conversation !== null && !isConversationId(conversation)) return null;
  if (!isText(question) || !question.trim() || [...question.trim()].length > QUESTION_MAX || !LANGS.includes(lang)) return null;
  if (!Array.isArray(history) || history.length > HISTORY_MAX) return null;
  if (!history.every((turn) => isRecord(turn, ["question", "answer"]) && isText(turn.question) && isText(turn.answer))) return null;
  // A turn that was never answered says nothing, and the API refuses an empty text.
  const answered = history.map((turn) => ({ question: cut(turn.question.trim()), answer: cut(turn.answer.trim()) })).filter((turn) => turn.question && turn.answer);
  return { question: question.trim(), history: answered, lang, conversation };
}

/** The conversation as the API takes it. The earlier answers are the browser's word: they can only mislead their own reader. */
export const messagesOf = ({ question, history }) => [
  ...history.flatMap((turn) => [
    { role: "user", content: turn.question },
    { role: "assistant", content: turn.answer },
  ]),
  { role: "user", content: question },
];

/**
 * `verifier`: createSessionVerifier; `store`: createStoreClient; `api`: createApi; `client`: the Anthropic client;
 * `seal`: createAddressSeal, for the alerts, or null: Agon then says that it has none; `clock`: whole seconds; `limits`: the loop's, for tests. Gives `serve({ method, path, headers, body }, { signal })`,
 * with lower-case header names and the body's bytes: { status, headers, body } or { status, headers, stream(write) }.
 */
export function createAssistant({ verifier, store, api, client, model = DEFAULT_MODEL, effort = DEFAULT_EFFORT, catalogue = createCatalogue(), seal = null, clock = () => Math.floor(Date.now() / 1000), log = () => {}, limits, keepAliveMs = KEEP_ALIVE_MS }) {
  /** The question closed: { closed, refunded, used } as the base says it. Sent twice at most, since a lost one keeps what was to be given back. */
  async function close(accountId, asked, { isRefunded, usage, cost }) {
    const counted = { input: usage.input + usage.written, cached: usage.cached, output: usage.output };
    for (let i = 0; i < 2; i += 1) {
      try {
        return await store.call("closeQuestion", { accountId, attemptId: asked.attemptId, isRefunded, usage: counted, cost });
      } catch (error) {
        if (!(error instanceof StoreUnavailable)) break;
      }
    }
    return { closed: false, refunded: false, used: asked.used };
  }

  /**
   * The answered question put in its conversation: whether it is there. Never a reason to lose the answer, which the
   * reader has already. Sent twice at most: the store keeps a turn once.
   */
  async function keep(accountId, asked, { question, history, conversation }, { answer, steps, charts }, stop) {
    // The base's text holds no NUL, and a half of a character is no text.
    const clean = (text) => text.replaceAll("\0", "").toWellFormed();
    const turn = { conversationId: conversation, turnId: asked.attemptId, isFirst: !history.length, question: clean(question), answer: clean(answer), stop, steps, charts };
    for (let i = 0; i < 2; i += 1) {
      try {
        return (await store.call("keepTurn", { accountId, ...turn })).kept;
      } catch (error) {
        if (!(error instanceof StoreUnavailable)) break;
      }
    }
    return false;
  }

  /** The alerts of this reader alone, as the tools take them (tools/alerts.mjs): sent to the address of their session, and to no other. */
  function alertsOf(accountId, email, lang) {
    if (!seal) return null;
    const call = async (command, fields = {}) => {
      try {
        return await store.call(command, { accountId, ...fields });
      } catch (error) {
        if (error instanceof StoreUnavailable) throw new ToolRefusal("Alertes momentanément indisponibles : rien n'a changé, réessayer dans un instant.");
        if (error instanceof StoreRefusal && error.code === "ALERTS_LIMIT") throw new ToolRefusal(`Le lecteur a déjà ${error.details.max} alertes, le maximum de son offre : lui proposer d'en arrêter une.`);
        throw error;
      }
    };
    return {
      list: () => call("listAlerts"),
      stop: async (alertId) => (await call("deleteAlert", { alertId })).deleted,
      create({ title, rule, known }) {
        if (!email) throw new ToolRefusal("L'adresse e-mail de son compte n'est pas confirmée : aucune alerte ne peut partir.");
        return call("createAlert", { title, rule, known, lang, sealed: seal.seal(accountId, email) });
      },
    };
  }

  async function respond({ accountId, email, zone, asked, question, signal, note, started }, write) {
    const send = (event, data) => write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
    // What the reader was shown, as the page puts it together.
    const shown = { answer: "", steps: [], charts: [] };
    let first = null; // The wait before the first word or chart, for the log.
    const show = (event, data) => {
      if (event === "text" || event === "chart") first ??= Date.now() - started;
      if (event === "text") shown.answer += data.text;
      else if (event === "reset") shown.answer = "";
      else if (event === "step") shown.steps.push({ ...data });
      else if (event === "read") Object.assign(shown.steps.find((step) => step.id === data.id), data);
      else if (event === "chart") shown.charts.push(data);
      send(event, data);
    };
    // First bytes at once: what stands between the function and the reader sends nothing on before them.
    write(": vega\n\n");
    const beat = setInterval(() => write(": …\n\n"), keepAliveMs);
    let outcome;
    try {
      const deadline = AbortSignal.timeout(limits?.timeMs ?? LIMITS.timeMs);
      const names = createNames();
      const favorites = asked.favorites ?? [];
      names.learn(favorites.map(({ kind, id, name }) => ({ id, nom: name, ...(kind === "nations" && { page: pages.nation(id) }) })));
      const over = signal ? AbortSignal.any([signal, deadline]) : deadline;
      const read = api.reader({ accountId, level: asked.level, signal: over, onBody: names.hear });
      const now = clock() * 1000;
      const today = new Date(now).toISOString().slice(0, 10);
      // The current season helps, and its absence stops nothing.
      const season = (await catalogue(read).catch(() => null))?.defaultSeason ?? null;
      const context = {
        read, catalogue, today, redistributes: false, alerts: alertsOf(accountId, email, question.lang),
        writer: { client, model, effort, store, lang: question.lang, signal: over, left: DOSSIERS_WRITTEN },
      };
      outcome = await answerQuestion({
        client,
        model,
        effort,
        system: systemOf({ today, clock: zone && { ...clockIn(zone, now), zone }, season, lang: question.lang, level: asked.level, favorites }),
        messages: messagesOf(question),
        run: async (name, input, options) => {
          const given = await runTool(name, input, context, { ...options, tools: AGENT_TOOLS });
          return zone ? { ...given, value: inZone(given.value, zone) } : given;
        },
        emit: show,
        names,
        signal,
        deadline,
        ...(limits && { limits }),
      });
    } catch (error) {
      outcome = { stop: "failed", fault: "INTERNAL", reason: error?.name ?? "Error", hasText: true, usage: { input: 0, written: 0, cached: 0, output: 0 }, tools: [], turns: 0, models: [] };
    }
    const { stop, fault, reason, usage, tools, turns, models, faults, cutLinks } = outcome;
    // A reader who leaves pays for what was already asked of the model: otherwise asking and leaving would be free, for ever.
    const isFree = stop === "left" && !turns && !usage.output && !usage.input;
    const isRefunded = stop === "failed" || stop === "refused" || isFree;
    // The API tells what a turn wrote at its end alone: an answer the reader cuts counts as an ordinary one at least.
    const cost = Math.max(costOf(usage, model), stop === "left" && !isFree ? QUESTION_HELD : 0);
    // The base has the last word: it gives back so many a day of those that cost something.
    const { closed: isClosed, refunded, used } = await close(accountId, asked, { isRefunded, usage, cost });
    // What was answered, a cut answer too: not a failure, nor a refusal.
    const isAnswered = ["end", "length", "left"].includes(stop) && shown.answer.trim() !== "";
    const isKept = question.conversation && isAnswered ? await keep(accountId, asked, question, shown, stop === "left" ? "stopped" : stop) : null;
    clearInterval(beat);
    const week = { used, resetsOn: asked.resetsOn };
    if (stop === "failed") {
      if (fault === "INTERNAL") send("reset", {});
      send("error", faultOf(fault, { ...week, refunded }));
    } else if (stop !== "left") send("done", { ...week, stop, ...(isKept !== null && { kept: isKept }), ...(stop === "refused" && { refunded }) });
    log(JSON.stringify({ ...note, status: 200, ms: Date.now() - started, ...(first !== null && { first }), stop, ...(fault && { fault }), ...(reason && { reason }), ...(faults && { faults }), ...(cutLinks && { cutLinks }), ...(!isClosed && { closed: false }), ...(isKept === false && { kept: false }), level: asked.level, turns, tools, tokens: usage, cost, models }));
  }

  /** A match dossier for whoever has its link: no session, no plan, nothing of who asked for it. It never changes. */
  async function open(dossierId, method) {
    if (method !== "GET") return failure("METHOD_NOT_ALLOWED", { headers: { allow: "GET" } });
    try {
      const dossier = await store.call("openDossier", { dossierId });
      return { status: 200, headers: { ...BASE_HEADERS, "content-type": "application/json; charset=utf-8", "cache-control": "public, max-age=86400, immutable" }, body: JSON.stringify({ ok: true, data: dossier }) };
    } catch (error) {
      if (error instanceof StoreRefusal && error.code === "DOSSIER_GONE") return failure("DOSSIER_GONE");
      if (error instanceof StoreUnavailable) return failure("STORE_UNAVAILABLE", { headers: { "retry-after": "5" } });
      throw error;
    }
  }

  async function decide({ method, path, headers, body }, signal, note, started) {
    if (typeof method !== "string" || typeof path !== "string") return failure("INVALID_REQUEST");
    const dossierId = path.startsWith(BASE) ? dossierAt(path.slice(BASE.length)) : null;
    if (dossierId) {
      note.route = "/assistant/dossiers";
      return open(dossierId, method);
    }
    if (path !== PATH) return failure("NOT_FOUND");
    note.route = PATH;
    if (method !== "POST") return failure("METHOD_NOT_ALLOWED", { headers: { allow: "POST" } });
    if (!JSON_TYPE.test(headers["content-type"] ?? "")) return failure("UNSUPPORTED_MEDIA_TYPE");
    if (body.length > MAX_BODY) return failure("BODY_TOO_LARGE");

    const session = await verifier.verify(headers["x-vega-session"]);
    if (!session.ok) {
      note.reason = session.reason;
      return failure(SESSION_CODES[session.reason] ?? "SESSION_INVALID");
    }
    const { accountId, email } = session;
    let value;
    try {
      value = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(body));
    } catch {
      return failure("INVALID_JSON");
    }
    const question = questionOf(value);
    if (!question) return failure("INVALID_REQUEST");

    let asked;
    try {
      asked = await store.call("askQuestion", { accountId });
    } catch (error) {
      if (!(error instanceof StoreRefusal)) {
        if (error instanceof StoreUnavailable) return failure("STORE_UNAVAILABLE", { headers: { "retry-after": "5" } });
        throw error;
      }
      note.reason = error.code;
      if (error.code === "ACCOUNT_ERASED") return failure("ACCOUNT_ERASED");
      if (error.code === "LEVEL_REQUIRED") return failure("LEVEL_REQUIRED", { details: { minimumLevel: error.details.minimumLevel } });
      if (error.code !== "QUOTA_REACHED") return failure("INTERNAL");
      const { scope, level, resetsOn } = error.details;
      note.scope = scope;
      return failure("QUOTA_REACHED", { details: { scope, level, resetsOn } });
    }
    return { status: 200, headers: STREAM_HEADERS, stream: (write) => respond({ accountId, email, zone: zoneOf(headers["x-vega-zone"]), asked, question, signal, note, started }, write) };
  }

  return async function serve(request, { signal = null } = {}) {
    const started = Date.now();
    const note = { route: "unmatched" };
    let out;
    try {
      out = await decide(request, signal, note, started);
    } catch (error) {
      note.reason = error?.name ?? "Error";
      out = failure("INTERNAL");
    }
    if (!out.stream) log(JSON.stringify({ ...note, status: out.status, ms: Date.now() - started }));
    return out;
  };
}

/**
 * The client of the API, on this key and this address alone: the SDK would otherwise also read the environment's own
 * ANTHROPIC_ variables, and could send the key elsewhere. The key's value is never said. `more`: for tests.
 */
export function clientOf(apiKey, more = {}) {
  if (typeof apiKey !== "string" || !/^\S{20,}$/.test(apiKey)) throw new Error("a key is expected");
  return new Anthropic({ apiKey, authToken: null, baseURL: "https://api.anthropic.com", ...more });
}
const oneOf = (value, isValid, what) => {
  if (!isValid(value)) throw new Error(what);
  return value;
};

/**
 * The assistant from its environment (README.md, The settings). A missing or invalid setting makes every request
 * answer 503 NOT_CONFIGURED, and the cold start logs its name. `deps`: { invoke, fetchJwks, fetch, anthropic, clock, log, limits } for tests.
 */
export function createAssistantFromEnv(env, deps = {}) {
  const log = deps.log ?? (() => {});
  const problems = [];
  const attempt = (name, make) => {
    try {
      return make();
    } catch (error) {
      problems.push(`${name}: ${error.message}`);
      return null;
    }
  };
  const timed = deps.clock && { clock: deps.clock };
  const verifier = attempt("VEGA_NEON_AUTH_URL", () => createSessionVerifier({ authUrl: env.VEGA_NEON_AUTH_URL, ...(deps.fetchJwks && { fetchJwks: deps.fetchJwks }), ...timed }));
  const keyring = attempt("VEGA_PASS_KEYS", () => keyringOf(env));
  const api = attempt("VEGA_READ_ORIGIN", () => createApi({ origin: env.VEGA_READ_ORIGIN, keyring, ...(deps.fetch && { fetch: deps.fetch }), ...timed }));
  const invoke = attempt("VEGA_ACCOUNT_STORE_FUNCTION", () => {
    const invoker = lambdaInvoker({ functionName: env.VEGA_ACCOUNT_STORE_FUNCTION });
    return deps.invoke ?? invoker;
  });
  const client = attempt("VEGA_ANTHROPIC_API_KEY", () => clientOf(env.VEGA_ANTHROPIC_API_KEY, deps.anthropic));
  const model = attempt("VEGA_ASSISTANT_MODEL", () => oneOf(env.VEGA_ASSISTANT_MODEL || DEFAULT_MODEL, (id) => Object.hasOwn(PRICES, id), "a model with a price in cost.mjs is expected"));
  const effort = attempt("VEGA_ASSISTANT_EFFORT", () => oneOf(env.VEGA_ASSISTANT_EFFORT || DEFAULT_EFFORT, (level) => EFFORTS.includes(level), `one of ${EFFORTS.join(", ")}`));
  if (problems.length) {
    log(JSON.stringify({ configuration: "incomplete", problems }));
    return async () => failure("NOT_CONFIGURED");
  }
  return createAssistant({ verifier, store: createStoreClient(invoke), api, client, model, effort, seal: createAddressSeal(keyring), ...timed, log, ...(deps.limits && { limits: deps.limits }) });
}
