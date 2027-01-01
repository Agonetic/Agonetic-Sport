/**
 * The MCP server: the twelve reading tools for the reader's own Claude, ChatGPT or other client, with questions ready to
 * pick (prompts.mjs) and the charts of the reads (charts.mjs), without any model on our side. Streamable HTTP without sessions: each request stands alone, whatever copy of the function takes it. The SDK
 * speaks the protocol, the revision of 2026-07-28 and those of 2025; this file holds what the SDK leaves to its host:
 * who asks (a personal key, or an OAuth token when an issuer is set), what the plan opens, what is counted.
 * Failure modes: FAILURE_MODES.md, section 5.
 */
import { createMcpHandler, getOAuthProtectedResourceMetadataUrl, isJsonContentType, McpServer, readRequestBody } from "@modelcontextprotocol/server";
import { readKey } from "../../../account/src/keys.mjs";
import { keyringOf } from "../../../account/src/front.mjs";
import { createStoreClient, lambdaInvoker, StoreRefusal, StoreUnavailable } from "../../../account/src/store-client.mjs";
import { createApi } from "../tools/api.mjs";
import { runTool, TOOLS } from "../tools/index.mjs";
import { createCatalogue } from "../tools/scope.mjs";
import { CHART_EXTENSION, drawnTool, registerChartView, withChart } from "./charts.mjs";
import { ICONS } from "./icon.mjs";
import { PROMPTS } from "./prompts.mjs";
import { marksOf } from "./records.mjs";
import { createTokenVerifier, isToken } from "./tokens.mjs";

/** A call is a few hundred bytes; no client has more to say. */
export const MAX_BODY = 64 * 1024;
/** A client of the first 2025 revision may send several messages at once: each call in it counts. */
export const MAX_BATCH = 10;
const METADATA = "/.well-known/oauth-protected-resource";
const LOCAL = new Set(["localhost", "127.0.0.1"]);
const BEARER = /^Bearer +(\S+)$/i;
/** What a log line may name of a request: the rest is the caller's own text. */
const METHODS = new Set(["initialize", "notifications/initialized", "notifications/cancelled", "ping", "server/discover", "tools/list", "tools/call", "prompts/list", "prompts/get", "resources/list", "resources/templates/list", "resources/read"]);

const INSTRUCTIONS = [
  "Données de football d'Agonetic Sport : joueurs, clubs, sélections, matchs, classements et prévisions statistiques.",
  "Un joueur ou un club se donne par son nom complet ; un match, par son identifiant ou par ses clubs. rechercher sert quand un nom est ambigu.",
  "Chaque résultat donne l'adresse de sa page sur Agonetic Sport (page), qui est sa source.",
  "Les prévisions sont des estimations d'un modèle. Ne jamais en tirer un conseil de pari.",
  "simuler_saison et simuler_transfert répondent aux questions « et si » : dire ce qui change d'avant à après, et que c'est une estimation.",
  "meilleurs_joueurs, prevision_saison et les deux simulations montrent aussi un graphique à la personne, dans les applications qui savent l'afficher (Claude, ChatGPT) : dire ce qui ressort, sans recopier toute la liste ni redessiner le graphique.",
  "Quand un outil ne trouve pas une donnée, le dire au lieu de la compléter de mémoire.",
  "Chaque compte reçoit ce que son offre ouvre. Quand un résultat dit une donnée hors de l'offre du compte, le dire sans l'estimer.",
].join("\n");

const number = new Intl.NumberFormat("fr-FR");
const spent = ({ scope, records, limit }) =>
  records ? `Limite de ${number.format(limit)} joueurs, clubs et matchs différents par ${records === "day" ? "jour" : "mois"} atteinte : elle protège les données d'Agonetic de la copie automatique. Elle repart ${records === "day" ? "à minuit (UTC)" : "le premier du mois"}.`
  : scope === "hour" ? `Limite de ${number.format(limit)} appels par heure atteinte. Réessayer à l'heure suivante.` : `Limite de ${number.format(limit)} appels par mois atteinte. Elle repart le premier du mois.`;
const parisDay = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Paris", dateStyle: "short" });

/** The value with the site's address in front of every page it names. */
export function withAddress(value, siteOrigin) {
  if (Array.isArray(value)) return value.map((item) => withAddress(item, siteOrigin));
  if (value === null || typeof value !== "object") return value;
  return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, key === "page" && typeof item === "string" && item.startsWith("/") ? siteOrigin + item : withAddress(item, siteOrigin)]));
}

function refuse(status, code, message, headers = {}) {
  return Response.json({ jsonrpc: "2.0", error: { code: -32000, message, data: { code } }, id: null }, { status, headers });
}

/**
 * The server: a web `Request` in, a `Response` out. `store`: the account store's client; `api`: createApi()'s;
 * `siteOrigin`: in front of the pages; `address`: the public address of this server, exactly as a client types it;
 * `tokens`: a verifier of access tokens, or null for personal keys alone. `clock` (whole seconds), `log`: for tests.
 */
export function createMcp({ store, api, siteOrigin, address, tokens = null, clock = () => Math.floor(Date.now() / 1000), log = () => {} }) {
  const served = new URL(address).pathname;
  const metadataUrl = tokens && getOAuthProtectedResourceMetadataUrl(new URL(address));
  const metadataPaths = tokens ? [METADATA, new URL(metadataUrl).pathname] : [];
  const catalogue = createCatalogue({ now: () => clock() * 1000 });

  /** One request's server. `extra` is what `open` below learnt of the caller. */
  function serverFor({ authInfo: { clientId: accountId, extra: { level, refusal, note } } }) {
    const server = new McpServer({ name: "agonetic-sport", title: "Agonetic Sport", version: "1.1.0", icons: ICONS }, { instructions: INSTRUCTIONS, capabilities: { tools: { listChanged: false }, prompts: { listChanged: false }, resources: { listChanged: false }, extensions: CHART_EXTENSION } });
    const context = { read: api.reader({ accountId, level, namesPlans: false }), catalogue, today: parisDay.format(clock() * 1000), redistributes: true };
    // One at a time: several calls in one message list would take the store's few copies from everybody's accounts.
    let last = Promise.resolve();
    const count = (marks) => (last = last.catch(() => {}).then(() => store.call("countRecords", { accountId, marks })));
    for (const [name, tool] of Object.entries(TOOLS)) {
      server.registerTool(name, { title: tool.title, description: tool.description, inputSchema: tool.input, annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false }, ...(tool.isDrawable && { _meta: drawnTool }) }, async (input) => {
        const say = (value, isError, chart) => ({ content: [{ type: "text", text: JSON.stringify(value) }], ...(isError && { isError }), ...(chart && { _meta: withChart(chart) }) });
        if (refusal) return say({ erreur: spent(refusal) }, true);
        try {
          const { ok, value, chart } = await runTool(name, input, context, { isDrawn: true });
          // Before the answer leaves: what is not counted is not given.
          const marks = marksOf(accountId, value, chart);
          if (marks.length) await count(marks);
          return say(withAddress(value, siteOrigin), !ok, withAddress(chart, siteOrigin));
        } catch (error) {
          if (error instanceof StoreRefusal && error.code === "RECORDS_REACHED") {
            // A line of its own, for the owners' alarm: to a client of 2025 the request's line is written before its tools end.
            log(JSON.stringify({ service: "mcp", tool: name, reason: error.code }));
            return say({ erreur: spent(error.details) }, true);
          }
          // A fault of ours: the SDK would hand its message to the client.
          note.reason = "exception";
          log(JSON.stringify({ service: "mcp", tool: name, fault: `${error?.name}: ${error?.message}`.slice(0, 200) }));
          return say({ erreur: "Agonetic n'a pas pu répondre. Réessayer dans un instant." }, true);
        }
      });
    }
    for (const [name, { title, description, input, ask }] of Object.entries(PROMPTS))
      server.registerPrompt(name, { title, description, argsSchema: input }, (given) => ({ messages: [{ role: "user", content: { type: "text", text: ask(given) } }] }));
    registerChartView(server, siteOrigin);
    return server;
  }
  // `subscriptions/listen` holds a connection open for changes that never come here: refused.
  const { fetch: speak } = createMcpHandler(serverFor, { responseMode: "json", keepAliveMs: 0, maxSubscriptions: 0, logger: {} });

  const challenge = (error) => `Bearer ${[...(error ? [`error="${error}"`] : ['realm="Agonetic Sport"']), ...(metadataUrl ? [`resource_metadata="${metadataUrl}"`] : [])].join(", ")}`;
  const unknown = (error) =>
    refuse(401, error ? "KEY_INVALID" : "KEY_REQUIRED", `${error ? "Clé refusée" : "Clé attendue"} : une clé personnelle se crée dans « Mon compte » et s'envoie dans l'en-tête Authorization, jamais dans l'adresse.`, { "www-authenticate": challenge(error) });

  /** The caller behind the bearer, with `calls` tool calls counted; or the answer that refuses them. */
  async function open(bearer, calls, note) {
    const key = readKey(bearer);
    const used = { command: key ? "useMcpKey" : "useMcp", fields: { ...key, calls } };
    if (!key) {
      const found = tokens && isToken(bearer) ? await tokens.verify(bearer) : { reason: "token" };
      note.reason = found.reason;
      if (found.reason === "unavailable") return refuse(503, "AUTH_UNAVAILABLE", "Connexion momentanément indisponible.", { "retry-after": "30" });
      if (found.reason) return unknown("invalid_token");
      Object.assign(used.fields, found);
    }
    try {
      const { accountId, level } = await store.call(used.command, used.fields);
      return { accountId, level, refusal: null };
    } catch (error) {
      if (error instanceof StoreUnavailable) {
        note.reason = "store";
        return refuse(503, "STORE_UNAVAILABLE", "Service momentanément indisponible.", { "retry-after": "5" });
      }
      if (!(error instanceof StoreRefusal)) throw error;
      note.reason = error.code;
      if (["KEY_INVALID", "APP_UNKNOWN", "ACCOUNT_ERASED"].includes(error.code)) return unknown("invalid_token");
      if (error.code === "LEVEL_REQUIRED") return refuse(403, "LEVEL_REQUIRED", "L'offre de ce compte n'ouvre pas le serveur MCP d'Agonetic Sport.");
      // The key is good and the plan opens the server: the model is told, in the call's own answer.
      if (["QUOTA_REACHED", "RECORDS_REACHED"].includes(error.code)) return { refusal: error.details };
      throw error;
    }
  }

  async function answer(request, note) {
    const path = new URL(request.url).pathname;
    if (metadataPaths.includes(path)) {
      note.route = METADATA;
      if (request.method !== "GET" && request.method !== "HEAD") return refuse(405, "METHOD_NOT_ALLOWED", "Méthode non permise.", { allow: "GET, HEAD" });
      // Who the person is, and nothing of theirs: without this list a client asks for their name and e-mail too. The right
      // to stay signed in is the issuer's to offer, and clients add it (the MCP specification keeps it out of here).
      const metadata = { resource: address, authorization_servers: [tokens.issuer], scopes_supported: ["openid"], bearer_methods_supported: ["header"], resource_name: "Agonetic Sport", resource_documentation: `${siteOrigin}/plugins` };
      return Response.json(metadata, { headers: { "access-control-allow-origin": "*" } });
    }
    if (path !== served) return refuse(404, "NOT_FOUND", "Adresse inconnue.");
    note.route = served;
    const origin = request.headers.get("origin");
    if (origin !== null && origin !== siteOrigin) return refuse(403, "ORIGIN_REFUSED", "Origine non autorisée.");
    const bearer = BEARER.exec(request.headers.get("authorization") ?? "")?.[1];
    if (!bearer) return unknown();
    if (request.method !== "POST") return refuse(405, "METHOD_NOT_ALLOWED", "Méthode non permise.", { allow: "POST" });
    if (!isJsonContentType(request.headers.get("content-type"))) return refuse(415, "UNSUPPORTED_MEDIA_TYPE", "Corps JSON attendu.");
    const { tooLarge, text } = await readRequestBody(request, MAX_BODY);
    if (tooLarge) return refuse(413, "BODY_TOO_LARGE", "Corps trop volumineux.");
    let body;
    try {
      body = JSON.parse(text);
    } catch {
      return Response.json({ jsonrpc: "2.0", error: { code: -32700, message: "Parse error" }, id: null }, { status: 400 });
    }
    const messages = Array.isArray(body) ? body : [body];
    if (messages.length > MAX_BATCH) return refuse(400, "BATCH_TOO_LARGE", `${MAX_BATCH} messages au plus par envoi.`);
    const calls = messages.filter((message) => message?.method === "tools/call");
    note.rpc = messages.length > 1 ? "batch" : METHODS.has(body?.method) ? body.method : "other";
    if (calls.length) note.tools = calls.map((call) => (Object.hasOwn(TOOLS, call.params?.name ?? "") ? call.params.name : "?"));

    const caller = await open(bearer, calls.length, note);
    if (caller instanceof Response) return caller;
    // The bearer stops here: nothing past this line holds it.
    const authInfo = { token: "", clientId: caller.accountId ?? "", scopes: [], extra: { level: caller.level, refusal: caller.refusal, note } };
    return speak(new Request(request.url, { method: "POST", headers: withoutBearer(request.headers), body: text }), { parsedBody: body, authInfo });
  }

  return async function serve(request) {
    const started = Date.now();
    const note = { route: "unmatched" };
    let out;
    try {
      out = await answer(request, note);
    } catch {
      note.reason = "exception";
      out = refuse(500, "INTERNAL", "Erreur interne.");
    }
    const headers = new Headers(out.headers);
    // The SDK answers a 2025 client as an event stream, complete here: the connection is the function's business.
    headers.delete("connection");
    headers.set("cache-control", "no-store");
    headers.set("x-content-type-options", "nosniff");
    // Never the key, the token, the account or what was asked (M13).
    log(JSON.stringify({ service: "mcp", method: request.method.slice(0, 10), ...note, status: out.status, ms: Date.now() - started }));
    return new Response(request.method === "HEAD" ? null : out.body, { status: out.status, headers });
  };
}

function withoutBearer(headers) {
  const kept = new Headers(headers);
  for (const name of ["authorization", "cookie", "content-length"]) kept.delete(name);
  return kept;
}

/** An address of ours: https (http on this machine only), nothing after its path. */
function addressOf(text, { isOrigin = false } = {}) {
  const url = new URL(text);
  if (!(url.protocol === "https:" || (url.protocol === "http:" && LOCAL.has(url.hostname)))) throw new Error("not an https address");
  if (text !== (isOrigin ? url.origin : url.origin + url.pathname) || (!isOrigin && text.endsWith("/"))) throw new Error("not an exact address");
  return text;
}

/**
 * The server from its environment (README.md, « The settings »). A missing or invalid one makes every request answer
 * 503 NOT_CONFIGURED, and the cold start logs its name, never its value. `deps`: { invoke, fetch, fetchJwks, clock, log }
 * for tests.
 */
export function createMcpFromEnv(env, deps = {}) {
  const log = deps.log ?? (() => {});
  const problems = [];
  const attempt = (name, make) => {
    try {
      return make();
    } catch {
      problems.push(name);
      return null;
    }
  };
  const clock = deps.clock && { clock: deps.clock };
  const keyring = attempt("VEGA_PASS_KEYS", () => keyringOf(env));
  const invoke = attempt("VEGA_ACCOUNT_STORE_FUNCTION", () => {
    const invoker = lambdaInvoker({ functionName: env.VEGA_ACCOUNT_STORE_FUNCTION });
    return deps.invoke ?? invoker;
  });
  const readOrigin = attempt("VEGA_READ_ORIGIN", () => addressOf(env.VEGA_READ_ORIGIN, { isOrigin: true }));
  const siteOrigin = attempt("VEGA_SITE_ORIGIN", () => addressOf(env.VEGA_SITE_ORIGIN, { isOrigin: true }));
  const address = attempt("VEGA_MCP_ADDRESS", () => addressOf(env.VEGA_MCP_ADDRESS));
  const issuer = env.VEGA_MCP_ISSUER ? attempt("VEGA_MCP_ISSUER", () => addressOf(env.VEGA_MCP_ISSUER.replace(/\/$/, "")) && env.VEGA_MCP_ISSUER) : null;
  if (problems.length) {
    log(JSON.stringify({ service: "mcp", configuration: "incomplete", problems }));
    return async () => refuse(503, "NOT_CONFIGURED", "Service non configuré.");
  }
  return createMcp({
    store: createStoreClient(invoke),
    api: createApi({ origin: readOrigin, keyring, ...(deps.fetch && { fetch: deps.fetch }), ...clock }),
    siteOrigin,
    address,
    tokens: issuer && createTokenVerifier({ issuer, address, fetch: deps.fetchJwks, ...clock }),
    ...clock,
    log,
  });
}
