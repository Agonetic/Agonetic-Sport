/**
 * The site's same-origin relay of the account API (VI-38): app/api/account/[[...path]]/route.js. The browser calls
 * /api/account/*; this reads the Neon session server-side, gets its JWT and forwards to ACCOUNT_API_ORIGIN with
 * X-Vega-Session. The JWT never reaches the browser. Doc: docs/COMPTES_SITE.md, section 2 (P1 to P11);
 * tests: tests/account-proxy.test.mjs. The error envelope is the account API's: { ok: false, error: { code,
 * message, retry } }.
 */

import { applyChanges, CHANGES_TYPE } from "../services/account-changes.js";
import { sessionTokenCoalescer } from "./session-jwt-cache.js";

/** The account routes: path under /api/account → methods. "" is /api/account itself. */
export const ACCOUNT_ROUTES = Object.freeze({
  session: ["POST"],
  onboarding: ["POST"],
  match: ["POST"],
  billing: ["GET", "POST"],
  checkout: ["POST"],
  portal: ["POST"],
  withdrawal: ["POST"],
  preferences: ["GET", "PUT"],
  export: ["GET"],
  assistant: ["GET"],
  conversations: ["GET"],
  "conversations/open": ["POST"],
  "conversations/delete": ["POST"],
  alerts: ["GET"],
  "alerts/delete": ["POST"],
  keys: ["GET", "POST"],
  "keys/revoke": ["POST"],
  apps: ["POST"],
  "apps/remove": ["POST"],
  "": ["DELETE"],
});
/** The POSTs that carry something to read: the others send an empty body. */
const WITH_BODY = new Set([
  "checkout",
  "portal",
  "match",
  "keys",
  "keys/revoke",
  "apps",
  "apps/remove",
  "conversations/open",
  "conversations/delete",
  "alerts/delete",
]);
/** What asks Stripe several times over before it answers: giving up early would say « failed » of a deletion that goes on. */
const isSlow = ({ method, path }) =>
  method === "DELETE" ||
  /\/(checkout|portal)$/.test(path) ||
  (method === "POST" && path === "/account/billing");
/**
 * A preview, beta.agonetic.com included, shares the real accounts and the real Stripe: what would charge a card, change a
 * plan or stop one never leaves it. Read at each call, so that no caller can forget it (P11).
 */
const isPaymentRefused = (path, env = process.env) =>
  env.VERCEL_ENV === "preview" &&
  /^\/account\/(checkout|portal|withdrawal)$/.test(path);
/** The account API's own bound on a body. */
export const MAX_BODY = 4 * 1024 * 1024;
const READ_ONLY_METHODS = new Set(["GET", "HEAD"]);
const WRITES = new Set(["POST", "PUT", "DELETE", "PATCH"]);
const JSON_TYPE = /^application\/json\s*(;.*)?$/i;
const REVISION = /^("?)[1-9][0-9]{0,15}\1$/;
const PREFIX = "/api/account";
const PASSED_HEADERS = ["content-type", "content-disposition", "retry-after"];

const CODES = {
  NOT_FOUND: [404, false, "Route inconnue."],
  METHOD_NOT_ALLOWED: [405, false, "Méthode non permise."],
  INVALID_REQUEST: [400, false, "Requête invalide."],
  ORIGIN_REFUSED: [403, false, "Origine non autorisée."],
  UNSUPPORTED_MEDIA_TYPE: [415, false, "Corps JSON attendu."],
  BODY_TOO_LARGE: [413, false, "Corps trop volumineux."],
  CHANGES_REFUSED: [422, false, "Listes entières attendues."],
  RATE_LIMITED: [429, true, "Trop de requêtes. Réessayez plus tard."],
  STALE: [409, false, "Les préférences ont changé depuis cette version."],
  SESSION_REQUIRED: [401, false, "Session requise."],
  AUTH_UNAVAILABLE: [503, true, "Connexion momentanément indisponible."],
  SYNC_UNAVAILABLE: [
    503,
    false,
    "La synchronisation n'est pas encore disponible.",
  ],
  PAYMENTS_UNAVAILABLE: [503, false, "Pas de paiement sur la version bêta."],
  ACCOUNT_UNREACHABLE: [502, true, "Le serveur des comptes ne répond pas."],
  COUNTRY_CLOSED: [451, false, "Agon n'est pas disponible dans ce pays."],
  ASSISTANT_UNREACHABLE: [502, true, "L'assistant ne répond pas."],
};
const BASE_HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
  "x-content-type-options": "nosniff",
};

export function failure(code, headers = {}, message, extra) {
  const [status, retry, text] = CODES[code];
  return new Response(
    JSON.stringify({
      ok: false,
      ...extra,
      error: { code, message: message ?? text, retry },
    }),
    {
      status,
      headers: { ...BASE_HEADERS, ...headers },
    },
  );
}

/**
 * The origin the browser addressed: Host (X-Forwarded-Host behind Vercel's proxy) and the protocol, else the URL's.
 * `next start` builds request.url on localhost whatever the Host; a browser cannot forge the Host of its requests.
 */
function ownOrigin(request, url) {
  const host = (
    request.headers.get("x-forwarded-host") ??
    request.headers.get("host") ??
    ""
  )
    .split(",")[0]
    .trim();
  if (!host) return url.origin;
  const proto = (
    request.headers.get("x-forwarded-proto") ?? url.protocol.replace(/:$/, "")
  )
    .split(",")[0]
    .trim();
  try {
    return new URL(`${proto}://${host}`).origin;
  } catch {
    return url.origin;
  }
}

/** A write comes from the site's own pages, with a JSON body: null, or the refusal (P4). */
export function refuseWrite(request, changes = false) {
  const { headers } = request;
  const site = headers.get("sec-fetch-site");
  const origin = headers.get("origin");
  const own = ownOrigin(request, new URL(request.url));
  const sameOrigin =
    site !== null
      ? site === "same-origin" && (origin === null || origin === own)
      : origin === own;
  if (!sameOrigin) return failure("ORIGIN_REFUSED");
  return changes || JSON_TYPE.test(headers.get("content-type") ?? "")
    ? null
    : failure("UNSUPPORTED_MEDIA_TYPE");
}

/** The route of a request, or a refusal (P1 to P4). No session read, no body read. */
export function decideAccountRequest(request) {
  const url = new URL(request.url);
  if (url.pathname !== PREFIX && !url.pathname.startsWith(`${PREFIX}/`))
    return { refuse: failure("NOT_FOUND") };
  const path =
    url.pathname === PREFIX ? "" : url.pathname.slice(PREFIX.length + 1);
  if (
    !Object.hasOwn(ACCOUNT_ROUTES, path) ||
    (path === "" && url.pathname !== PREFIX)
  )
    return { refuse: failure("NOT_FOUND") };
  const methods = ACCOUNT_ROUTES[path];
  if (!methods.includes(request.method))
    return {
      refuse: failure("METHOD_NOT_ALLOWED", { allow: methods.join(", ") }),
    };
  if (url.search) return { refuse: failure("INVALID_REQUEST") };
  const headers = request.headers;
  let changes = false;
  if (WRITES.has(request.method)) {
    changes =
      path === "preferences" && headers.get("content-type") === CHANGES_TYPE;
    const refuse = refuseWrite(request, changes);
    if (refuse) return { refuse };
  }
  let ifMatch;
  if (request.method === "PUT" && headers.get("if-match") !== null) {
    ifMatch = headers.get("if-match").trim();
    if (!REVISION.test(ifMatch))
      return {
        refuse: failure(
          "INVALID_REQUEST",
          {},
          "If-Match : une révision attendue.",
        ),
      };
  }
  const createOnly = request.method === "PUT" && headers.has("if-none-match");
  if (
    createOnly &&
    (headers.get("if-none-match") !== "*" || ifMatch !== undefined)
  )
    return { refuse: failure("INVALID_REQUEST") };
  if (changes && ifMatch === undefined)
    return { refuse: failure("CHANGES_REFUSED") };
  return {
    path: path ? `/account/${path}` : "/account",
    method: request.method,
    withBody:
      request.method === "PUT" ||
      (request.method === "POST" && WITH_BODY.has(path)),
    ifMatch,
    createOnly,
    changes,
  };
}

async function bodyOf(request) {
  const bytes = new Uint8Array(await request.arrayBuffer());
  return bytes.length > MAX_BODY ? null : new TextDecoder().decode(bytes);
}

async function fetchFreshToken(getToken) {
  try {
    return await getToken();
  } catch {
    return { error: "unavailable" };
  }
}

async function forwardUpstream({
  upstream,
  decision,
  token,
  body,
  fetchImpl,
  timeoutMs,
}) {
  const headers = { accept: "application/json", "x-vega-session": token };
  if (body) headers["content-type"] = "application/json";
  if (decision.ifMatch !== undefined) headers["if-match"] = decision.ifMatch;
  if (decision.createOnly) headers["if-none-match"] = "*";
  const controller = new AbortController();
  const timer = setTimeout(
    () => controller.abort(new Error("timeout")),
    timeoutMs,
  );
  let response, text;
  try {
    response = await fetchImpl(`${upstream}${decision.path}`, {
      method: decision.method,
      headers,
      body: body || undefined,
      cache: "no-store",
      redirect: "error",
      signal: controller.signal,
    });
    text = await response.text();
  } catch {
    return { error: failure("ACCOUNT_UNREACHABLE") };
  } finally {
    clearTimeout(timer);
  }
  // An upstream may throttle before the account service can produce JSON.
  // Never send its HTML through the account route.
  const unreadable = () => {
    if (response.status !== 429)
      return { error: failure("ACCOUNT_UNREACHABLE") };
    const after = response.headers.get("retry-after");
    return {
      error: failure("RATE_LIMITED", after ? { "retry-after": after } : {}),
    };
  };
  if (!/^application\/json/i.test(response.headers.get("content-type") ?? ""))
    return unreadable();
  try {
    JSON.parse(text);
  } catch {
    return unreadable();
  }
  return { response, text };
}

/** The account API's answer, as it is. */
function passed({ response, text }) {
  const out = { ...BASE_HEADERS };
  for (const name of PASSED_HEADERS) {
    const value = response.headers.get(name);
    if (value) out[name] = value;
  }
  return new Response(text, { status: response.status, headers: out });
}

/**
 * What changed in long lists (account-changes.js) → the whole document, from the one the account holds: { body }, or
 * { refuse }. The save that follows carries the same If-Match: a write that comes in between is still refused there.
 */
async function wholeBody(exchange) {
  const { decision, body } = exchange;
  const result = await forwardUpstream({
    ...exchange,
    decision: { path: decision.path, method: "GET" },
    body: undefined,
  });
  if (result.error) return { refuse: result.error };
  if (result.response.status !== 200) return { refuse: passed(result) };
  const { contract, revision } = JSON.parse(result.text) ?? {};
  if (revision !== Number(decision.ifMatch.replaceAll('"', "")))
    return {
      refuse: failure("STALE", {}, undefined, { revision: revision ?? null }),
    };
  const { validateContract } = await import("../services/user-preferences.js");
  let whole = null;
  try {
    // Cleaned as the browser cleaned it: the fingerprint is of that writing.
    whole = applyChanges(validateContract(contract).lists, JSON.parse(body));
  } catch {}
  return whole
    ? { body: JSON.stringify(whole) }
    : { refuse: failure("CHANGES_REFUSED") };
}

/**
 * The whole exchange. `features`: accountFeatures(); `upstream`: the account API's origin; `getToken()`:
 * { token } | { error: "missing" | "unavailable" } (rejecting counts as unavailable); `tokenCoalescer`:
 * zero-TTL singleflight coalescer for concurrent read-only GET/HEAD requests (defaults to
 * `sessionTokenCoalescer`, pass `null` to disable); `fetch`, `timeoutMs` for tests.
 */
export async function handleAccountRequest(
  request,
  {
    features,
    upstream,
    getToken,
    fetch: fetchImpl = globalThis.fetch,
    timeoutMs,
    tokenCoalescer = sessionTokenCoalescer,
  },
) {
  if (!features?.auth) return failure("NOT_FOUND");
  const decision = decideAccountRequest(request);
  if (decision.refuse) return decision.refuse;
  if (isPaymentRefused(decision.path)) return failure("PAYMENTS_UNAVAILABLE");
  if (!features.sync || !upstream) return failure("SYNC_UNAVAILABLE");
  let body;
  if (decision.withBody) {
    body = await bodyOf(request);
    if (body === null) return failure("BODY_TOO_LARGE");
  }

  const cookieHeader = request.headers.get("cookie");
  const coalesce = READ_ONLY_METHODS.has(decision.method);
  if (decision.method === "DELETE") tokenCoalescer?.evict(cookieHeader);

  const found = tokenCoalescer
    ? await tokenCoalescer.resolve(cookieHeader, getToken, { coalesce })
    : await fetchFreshToken(getToken);
  if (typeof found?.token !== "string" || !found.token) {
    return failure(
      found?.error === "missing" ? "SESSION_REQUIRED" : "AUTH_UNAVAILABLE",
    );
  }

  const exchange = {
    upstream,
    decision,
    token: found.token,
    body,
    fetchImpl,
    timeoutMs: timeoutMs ?? (isSlow(decision) ? 25_000 : 8000),
  };
  if (decision.changes) {
    const whole = await wholeBody(exchange);
    if (whole.refuse) return whole.refuse;
    exchange.body = whole.body;
  }
  const result = await forwardUpstream(exchange);
  if (decision.method === "DELETE") tokenCoalescer?.evict(cookieHeader);
  if (result.error) return result.error;
  if (result.response.status === 410) tokenCoalescer?.evict(cookieHeader);

  return passed(result);
}
