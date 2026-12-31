/**
 * The account API's front: a Lambda Function URL handler (payload 2.0), outside the VPC. It
 * verifies the Neon session, routes the request, asks the store through the seam
 * (store-client.mjs) and signs the Agonetic pass. Never cached, never behind the read API's gate.
 * Failure modes: FAILURE_MODES.md, sections 8 (H1 to H16), 9 and 13.
 *
 * Routes, all requiring a valid Neon session in X-Vega-Session but the preflight:
 *   POST   /account/session            the account ensured, its level and a fresh pass
 *   POST   /account/match              { match }: the one a free account opens this week; the session's answer, its new pass
 *   GET    /account/preferences        { contract, revision }: the document as sent, or nulls
 *   PUT    /account/preferences        stores the body's document; { revision }; optional If-Match or If-None-Match: *
 *   GET    /account/export             everything the AWS side holds about the account
 *   GET    /account/billing            the plan, its subscription, and whether one can be bought or managed
 *   POST   /account/billing            the same, read again at Stripe first
 *   POST   /account/checkout           { plan, interval } -> { url, hasTrial } of the payment page (section 13)
 *   POST   /account/portal             { url } of the customer portal; { plan, interval }: on that change
 *   POST   /account/withdrawal         the 14 days: refunds and stops (section 14)
 *   GET    /account/assistant          the share of its assistant's week used (section 18)
 *   GET    /account/conversations      its conversations with the assistant, the last one used first (section 19)
 *   POST   /account/conversations/open    { id } -> { id, title, updatedAt, turns }
 *   POST   /account/conversations/delete  { id }
 *   GET    /account/alerts             { level, max, alerts }: what it asked Agon to watch (section 22)
 *   POST   /account/alerts/delete      { id }
 *   GET    /account/keys               the personal keys of the MCP server, never their text, and the applications let in
 *   POST   /account/keys               { name } -> { key, ... }: its text, given this once
 *   POST   /account/keys/revoke        { id }
 *   POST   /account/apps               { clientId, name, host } -> { isNew }: an application let in on /autoriser (section 20)
 *   POST   /account/apps/remove        { clientId }: closed to it from its next request
 *   DELETE /account                    AWS rows, then the Neon user
 * Without a session, signed by their sender instead: POST /account/stripe (section 14), POST /account/auth-mail (section 15).
 */
import { createKeyring, MATCH_ID, passTimes, signPass } from "./pass.mjs";
import { checkContract, ContractError } from "./contract.mjs";
import { createSessionVerifier } from "./session.mjs";
import { createStoreClient, lambdaInvoker, StoreRefusal, StoreUnavailable } from "./store-client.mjs";
import { neonFromEnv } from "./neon.mjs";
import { BillingError, stripeFromEnv } from "./stripe.mjs";
import { LANGUAGES } from "./billing-texts.mjs";
import { mailerFromEnv, siteOf, TERMS } from "./mails.mjs";
import { createAuthMails } from "./auth-mails.mjs";
import { isKeyName } from "./assistant-store.mjs";
import { isConversationId } from "./conversation-store.mjs";
import { isAlertId } from "./alert-store.mjs";
import { createAddressSeal } from "./alert-address.mjs";
import { createAlertRun } from "./alert-run.mjs";
import { createKey } from "./keys.mjs";
import { isApp, isClientId } from "./apps.mjs";

/** The largest body of a PUT, decoded. A Function URL takes 6 MB; 4 MiB in base64 is 5.6 MB. */
export const MAX_BODY = 4 * 1024 * 1024;
/** The largest event read from Stripe or Neon: one holds one object. */
const MAX_EVENT = 512 * 1024;
const ROUTES = {
  "/account/session": { POST: "session" },
  "/account/onboarding": { POST: "completeOnboarding" },
  "/account/match": { POST: "openMatch" },
  "/account/billing": { GET: "getBilling", POST: "syncBilling" },
  "/account/checkout": { POST: "checkout" },
  "/account/portal": { POST: "portal" },
  "/account/withdrawal": { POST: "withdraw" },
  "/account/preferences": { GET: "getPreferences", PUT: "putPreferences" },
  "/account/assistant": { GET: "getAssistant" },
  "/account/conversations": { GET: "listConversations" },
  "/account/conversations/open": { POST: "openConversation" },
  "/account/conversations/delete": { POST: "deleteConversation" },
  "/account/alerts": { GET: "listAlerts" },
  "/account/alerts/delete": { POST: "deleteAlert" },
  "/account/keys": { GET: "listKeys", POST: "createKey" },
  "/account/keys/revoke": { POST: "revokeKey" },
  "/account/apps": { POST: "allowApp" },
  "/account/apps/remove": { POST: "removeApp" },
  "/account/export": { GET: "export" },
  "/account": { DELETE: "erase" },
};
const WITH_BODY = new Set(["putPreferences", "checkout", "openMatch", "createKey", "revokeKey", "allowApp", "removeApp", "openConversation", "deleteConversation", "deleteAlert"]);
/** Stripe's calls: no session, a signature on the body instead (stripe.mjs). */
export const WEBHOOK = "/account/stripe";
/** Neon Auth's calls: a code or a link to send (auth-mails.mjs). */
export const AUTH_MAIL = "/account/auth-mail";
/** A checkout's body: names only, never a price (B2). The language and the terms are those the buyer reads. */
const ORDER = { plan: ["plus", "pro"], interval: ["month", "year"], locale: LANGUAGES, terms: Object.keys(TERMS) };
const isOf = (keys, value) => value !== null && typeof value === "object" && !Array.isArray(value) && Object.keys(value).length === keys.length && keys.every((key) => ORDER[key].includes(value[key]));
const isOrder = (value) => isOf(["plan", "interval", "locale", "terms"], value);
/** The change a person asks the portal for. */
const isChange = (value) => isOf(["plan", "interval"], value);
const isMatch = (value) => value !== null && typeof value === "object" && Object.keys(value).join() === "match" && typeof value.match === "string" && MATCH_ID.test(value.match);
/** The one field of a key's request. */
const isOnly = (key, isValid) => (value) => value !== null && typeof value === "object" && Object.keys(value).length === 1 && isValid(value[key]);
const isNewKey = isOnly("name", isKeyName);
const isKeyId = isOnly("id", (id) => typeof id === "string" && /^[a-f0-9]{12}$/.test(id));
const isConversation = isOnly("id", isConversationId);
const isAlert = isOnly("id", isAlertId);
const isNewApp = (value) => value !== null && typeof value === "object" && Object.keys(value).length === 3 && isApp(value);
const isRemovedApp = isOnly("clientId", isClientId);
/** The bodies that are a handful of names, by command: the preference document is checked apart (contract.mjs). */
const SHAPES = { checkout: isOrder, portal: isChange, openMatch: isMatch, createKey: isNewKey, revokeKey: isKeyId, allowApp: isNewApp, removeApp: isRemovedApp, openConversation: isConversation, deleteConversation: isConversation, deleteAlert: isAlert };
// A revision as If-Match gives it: digits, or an entity tag's quotes around them.
const REVISION = /^("?)([1-9][0-9]{0,15})\1$/;
const JSON_TYPE = /^application\/json\s*(;.*)?$/i;
/** status, retry, message, by code. */
const CODES = {
  INVALID_REQUEST: [400, false, "Requête invalide."],
  NOT_FOUND: [404, false, "Route inconnue."],
  METHOD_NOT_ALLOWED: [405, false, "Méthode non permise."],
  ORIGIN_REFUSED: [403, false, "Origine non autorisée."],
  SESSION_REQUIRED: [401, false, "Session requise."],
  SESSION_EXPIRED: [401, true, "Session expirée."],
  SESSION_INVALID: [401, false, "Session invalide."],
  AUTH_UNAVAILABLE: [503, true, "Connexion momentanément indisponible."],
  UNSUPPORTED_MEDIA_TYPE: [415, false, "Corps JSON attendu."],
  BODY_TOO_LARGE: [413, false, "Corps trop volumineux."],
  INVALID_JSON: [400, false, "JSON invalide."],
  CONTRACT_INVALID: [400, false, "Préférences invalides."],
  CONTRACT_VERSION: [422, false, "Version des préférences inconnue."],
  CONTRACT_LIMIT: [413, false, "Préférences trop volumineuses."],
  STALE: [409, false, "Les préférences ont changé depuis cette version."],
  WEEKLY_USED: [409, false, "Une analyse a déjà été ouverte cette semaine."],
  ACCOUNT_ERASED: [410, false, "Ce compte a été supprimé."],
  SUBSCRIPTION_ACTIVE: [409, false, "Un abonnement est en cours : résiliez-le avant de supprimer le compte."],
  PAYMENTS_UNAVAILABLE: [503, false, "Les paiements ne sont pas encore ouverts."],
  CHECKOUT_SUPERSEDED: [409, true, "Une autre commande a remplacé celle-ci. Vérifiez votre choix."],
  ALREADY_SUBSCRIBED: [409, false, "Un abonnement est déjà en cours."],
  SIGNATURE_INVALID: [400, false, "Signature invalide."],
  NO_CUSTOMER: [409, false, "Aucun abonnement à gérer."],
  PAYMENTS_FAILED: [502, true, "Le service de paiement n'a pas répondu. Réessayez."],
  LEVEL_REQUIRED: [403, false, "Offre insuffisante."],
  KEYS_LIMIT: [409, false, "Nombre maximal de clés atteint : supprimez-en une."],
  APPS_LIMIT: [409, false, "Nombre maximal d'applications atteint : déconnectez-en une."],
  CONVERSATION_GONE: [404, false, "Conversation introuvable."],
  DELETION_UNAVAILABLE: [503, false, "La suppression du compte n'est pas encore disponible."],
  IDENTITY_DELETE_FAILED: [502, true, "Vos données Agonetic sont effacées ; la suppression de l'identifiant de connexion a échoué. Réessayez."],
  MAIL_UNAVAILABLE: [503, true, "L'e-mail n'est pas parti. Réessayez."],
  MAIL_REFUSED: [422, false, "L'e-mail ne peut pas partir."],
  STORE_UNAVAILABLE: [503, true, "Comptes momentanément indisponibles."],
  NOT_CONFIGURED: [503, false, "Comptes non configurés."],
  INTERNAL: [500, false, "Erreur interne."],
};
const SESSION_CODES = { missing: "SESSION_REQUIRED", expired: "SESSION_EXPIRED", unavailable: "AUTH_UNAVAILABLE" };
const RETRY_AFTER = new Set(["AUTH_UNAVAILABLE", "STORE_UNAVAILABLE"]);
const LOCAL = new Set(["localhost", "127.0.0.1", "[::1]"]);

// The operator can distinguish a refusal, a limit and an outage. Provider error
// codes and messages can contain customer data and never go into the request line.
function paymentReason(error, fallback = "PAYMENTS_FAILED") {
  if (error instanceof StoreUnavailable) return "STORE_UNAVAILABLE";
  if (error instanceof StoreRefusal) return Object.hasOwn(CODES, error.code) ? error.code : "STORE_REFUSED";
  if (error instanceof BillingError) {
    if (error.status === 429) return "PAYMENTS_RATE_LIMITED";
    if (error.status >= 500) return "PAYMENTS_PROVIDER_ERROR";
    if (error.status >= 400) return "PAYMENTS_REJECTED";
  }
  return fallback;
}

function reply(status, body, headers = {}) {
  return {
    statusCode: status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "x-content-type-options": "nosniff", vary: "Origin", ...headers },
    body: body === undefined ? "" : JSON.stringify(body),
    isBase64Encoded: false,
  };
}
function failure(code, headers = {}, { message, path, retry, extra } = {}) {
  const [status, retryDefault, text] = CODES[code];
  const error = { code, message: message ?? text, retry: retry ?? retryDefault, ...(path !== undefined && { path }) };
  return reply(status, { ok: false, ...extra, error }, { ...(RETRY_AFTER.has(code) && { "retry-after": "5" }), ...headers });
}

/**
 * `verifier`: createSessionVerifier; `origins`: the site origins allowed by CORS; `keyring`: the
 * pass keys (pass.mjs); `store`: createStoreClient; `neon`: { deleteUser } or null (deletion
 * then fails closed); `runAlerts`: createAlertRun, or null (the hourly check then does nothing); `billing`: the payment provider (stripe.mjs) or null (payments not open: section 13); `authMails`: createAuthMails, or null (no such route); `clock`: whole seconds; `log`: one line per request.
 */
export function createFront({ verifier, origins, keyring, store, neon = null, billing = null, authMails = null, runAlerts = null, clock = () => Math.floor(Date.now() / 1000), log = () => {} }) {
  const allowed = new Set(origins);
  const seal = createAddressSeal(keyring);

  /** The provider's page, or a refusal that says nothing of its error (B5). */
  async function paymentPage(ask, note) {
    let url, hasTrial;
    try {
      const page = await ask();
      ({ hasTrial } = page);
      url = new URL(page.url);
    } catch (error) {
      if (["ALREADY_SUBSCRIBED", "CHECKOUT_SUPERSEDED"].includes(error?.code)) return failure(error.code);
      note.reason = paymentReason(error);
      return failure("PAYMENTS_FAILED");
    }
    return url.protocol === "https:" ? reply(200, { url: url.href, ...(typeof hasTrial === "boolean" && { hasTrial }) }) : failure("PAYMENTS_FAILED");
  }

  /** What a level holds: its pass, and the match a free account opened this week, which its pass names (a plan needs none). */
  function holding(accountId, level, weekly) {
    const times = passTimes(clock()),
      own = level === 1 && weekly ? weekly : null;
    // Never past the week: the choice ends when it says so.
    const lifetime = own ? Math.min(times.lifetime, Math.max(1, Math.floor(Date.parse(own.until) / 1000) - times.now)) : times.lifetime;
    return { accountId, level, weekly: own, pass: signPass({ accountId, level, match: own?.match, ...times, lifetime }, keyring), passExpiresAt: times.now + lifetime };
  }

  /** The work of one route for a verified account: a reply. */
  const work = {
    async session(accountId) {
      const { created, level, isOnboarded, weekly } = await store.call("session", { accountId });
      return reply(200, { created, isOnboarded, ...holding(accountId, level, weekly) });
    },
    openMatch: async (accountId, { match }) => {
      const { level, weekly } = await store.call("openMatch", { accountId, match });
      return reply(200, holding(accountId, level, weekly));
    },
    completeOnboarding: async (accountId) => reply(200, await store.call("completeOnboarding", { accountId })),
    getBilling: async (accountId) => {
      const held = await store.call("getBilling", { accountId });
      return reply(200, { ...held, portalAvailable: Boolean(billing) && held.hasStripeCustomer, checkoutAvailable: Boolean(billing) });
    },
    /** The snapshot, after Stripe was asked again: its news may be late. Stripe silent, the base's word stands. */
    async syncBilling(accountId, _input, _session, note) {
      try {
        await billing?.sync({ accountId });
      } catch (error) {
        if (error instanceof StoreUnavailable || error instanceof StoreRefusal) throw error;
        note.reason = paymentReason(error, "BILLING_SYNC_FAILED");
      }
      return work.getBilling(accountId);
    },
    async checkout(accountId, order, { email }, note) {
      if (!billing) return failure("PAYMENTS_UNAVAILABLE");
      const { hasActiveSubscription } = await store.call("getBilling", { accountId });
      if (hasActiveSubscription) return failure("ALREADY_SUBSCRIBED");
      return paymentPage(() => billing.checkout({ accountId, email, ...order }), note);
    },
    async portal(accountId, order, _session, note) {
      if (!billing) return failure("PAYMENTS_UNAVAILABLE");
      const { hasStripeCustomer } = await store.call("getBilling", { accountId });
      if (!hasStripeCustomer) return failure("NO_CUSTOMER");
      return paymentPage(() => billing.portal({ accountId, ...(order && { order }) }), note);
    },
    // With the address of the session: the site tells our team by it whether the statement comes from the subscriber.
    async withdraw(accountId, _, { email }, note) {
      if (!billing) return failure("PAYMENTS_UNAVAILABLE");
      try {
        return reply(200, { ...(await billing.withdraw({ accountId })), email });
      } catch (error) {
        if (error instanceof StoreUnavailable || error instanceof StoreRefusal) throw error;
        note.reason = paymentReason(error);
        return failure("PAYMENTS_FAILED");
      }
    },
    getPreferences: async (accountId) => reply(200, await store.call("getPreferences", { accountId })),
    putPreferences: async (accountId, input) => reply(200, await store.call("putPreferences", { accountId, ...input })),
    getAssistant: async (accountId) => reply(200, await store.call("getAssistant", { accountId })),
    listConversations: async (accountId) => reply(200, await store.call("listConversations", { accountId })),
    openConversation: async (accountId, { id }) => reply(200, await store.call("openConversation", { accountId, conversationId: id })),
    deleteConversation: async (accountId, { id }) => reply(200, await store.call("deleteConversation", { accountId, conversationId: id })),
    async listAlerts(accountId, _input, { email }) {
      const held = await store.call("listAlerts", { accountId });
      // The address may have changed since, or have been sealed by a key about to go: the session's takes its place.
      if (held.alerts.length && email) await store.call("moveAlerts", { accountId, sealed: seal.seal(accountId, email) });
      return reply(200, held);
    },
    deleteAlert: async (accountId, { id }) => reply(200, await store.call("deleteAlert", { accountId, alertId: id })),
    listKeys: async (accountId) => reply(200, await store.call("listMcpKeys", { accountId })),
    async createKey(accountId, { name }) {
      const { text, keyId, secretHash } = createKey();
      return reply(201, { ...(await store.call("createMcpKey", { accountId, keyId, secretHash, name })), key: text });
    },
    revokeKey: async (accountId, { id }) => reply(200, await store.call("revokeMcpKey", { accountId, keyId: id })),
    allowApp: async (accountId, app) => reply(200, await store.call("allowApp", { accountId, ...app })),
    removeApp: async (accountId, { clientId }) => reply(200, await store.call("removeApp", { accountId, clientId })),
    async export(accountId) {
      const { alerts: { sealed, ...alerts }, ...held } = await store.call("export", { accountId });
      const body = {
        format: "vega-account-export",
        v: 1,
        exportedAt: new Date(clock() * 1000).toISOString(),
        identity: "Your e-mail address, name and sign-in methods are held by Neon Auth, not by Agonetic's servers, which keep your address only while you have an alert; this export holds everything Agonetic's servers keep about your account.",
        ...held,
        alerts: { ...(sealed && { address: seal.open(accountId, sealed) }), ...alerts },
      };
      return reply(200, body, { "content-disposition": 'attachment; filename="agonetic-account-export.json"' });
    },
    // Then AWS (one transaction), and Neon last: the other order would leave rows no one can erase
    // once the person can no longer sign in (X4).
    async erase(accountId, _input, _session, note) {
      if (!neon) return failure("DELETION_UNAVAILABLE");
      // Stripe first: the base may not know yet of a subscription that would go on being paid.
      if (billing) {
        try {
          if ((await billing.leave({ accountId })).isPaying) return failure("SUBSCRIPTION_ACTIVE");
        } catch (error) {
          if (error instanceof StoreUnavailable) throw error;
          // Erased by an earlier try whose second half failed: on to that half.
          if (!(error instanceof StoreRefusal)) {
            note.reason = paymentReason(error);
            return failure("PAYMENTS_FAILED");
          }
          if (error.code !== "ACCOUNT_ERASED") throw error;
        }
      }
      await store.call("erase", { accountId });
      let outcome;
      try {
        outcome = await neon.deleteUser(accountId);
      } catch {
        outcome = { ok: false, status: 0, retry: true };
      }
      if (outcome?.ok) return reply(200, { erased: true, identityDeleted: true });
      return failure("IDENTITY_DELETE_FAILED", {}, { retry: outcome?.retry === true, extra: { erased: true } });
    },
  };

  const bytesOf = (event) => (typeof event.body === "string" ? Buffer.from(event.body, event.isBase64Encoded ? "base64" : "utf8") : Buffer.alloc(0));

  /** Stripe's call: anything but a 200 has it sent again, for three days. */
  async function webhook(event, headers, note) {
    if (!billing) return failure("PAYMENTS_UNAVAILABLE");
    const raw = bytesOf(event);
    if (raw.length > MAX_EVENT) return failure("BODY_TOO_LARGE");
    try {
      const { ok } = await billing.webhook({ raw, signature: headers["stripe-signature"] });
      return ok ? reply(200, { received: true }) : failure("SIGNATURE_INVALID");
    } catch (error) {
      note.reason = paymentReason(error, "WEBHOOK_FAILED");
      return failure(error instanceof StoreUnavailable ? "STORE_UNAVAILABLE" : "INTERNAL");
    }
  }

  /** Neon's call: a 5xx has it sent again at once, twice at most. */
  async function authMail(event, headers, note) {
    const raw = bytesOf(event);
    if (raw.length > MAX_EVENT) return failure("BODY_TOO_LARGE");
    const { code, reason } = await authMails({ raw, headers });
    note.reason = reason;
    return code ? failure(code) : reply(200, { received: true });
  }

  async function serve(event, note) {
    const method = event?.requestContext?.http?.method,
      path = event?.rawPath;
    if (event?.version !== "2.0" || typeof method !== "string" || typeof path !== "string") return failure("INVALID_REQUEST");
    const headers = {};
    for (const [name, value] of Object.entries(event.headers ?? {})) if (typeof value === "string") headers[name.toLowerCase()] = value;
    if (path === WEBHOOK && method === "POST") {
      note.route = path;
      return webhook(event, headers, note);
    }
    if (path === AUTH_MAIL && method === "POST" && authMails) {
      note.route = path;
      return authMail(event, headers, note);
    }
    if (!Object.hasOwn(ROUTES, path)) return failure("NOT_FOUND");
    note.route = path;
    const origin = headers.origin;
    if (origin !== undefined && !allowed.has(origin)) return failure("ORIGIN_REFUSED");
    const cors = origin ? { "access-control-allow-origin": origin } : {};
    const methods = ROUTES[path];
    if (method === "OPTIONS") {
      if (!origin) return failure("ORIGIN_REFUSED");
      return reply(204, undefined, {
        ...cors,
        "access-control-allow-methods": "GET, PUT, POST, DELETE",
        "access-control-allow-headers": "X-Vega-Session, Content-Type",
        "access-control-max-age": "600",
      });
    }
    const command = Object.hasOwn(methods, method) ? methods[method] : null;
    if (!command) return failure("METHOD_NOT_ALLOWED", { ...cors, allow: [...Object.keys(methods), "OPTIONS"].join(", ") });
    if (event.rawQueryString) return failure("INVALID_REQUEST", cors);
    note.command = command;

    const session = await verifier.verify(headers["x-vega-session"]);
    if (!session.ok) {
      note.reason = session.reason;
      return failure(SESSION_CODES[session.reason] ?? "SESSION_INVALID", cors);
    }

    let input;
    // The portal's order is optional: without a body, its first page.
    if (WITH_BODY.has(command) || (command === "portal" && bytesOf(event).length)) {
      let ifMatch;
      if (headers["if-match"] !== undefined) {
        const found = REVISION.exec(headers["if-match"].trim());
        if (!found || !Number.isSafeInteger(Number(found[2]))) return failure("INVALID_REQUEST", cors, { message: "If-Match : une révision attendue." });
        ifMatch = Number(found[2]);
      }
      if (!JSON_TYPE.test(headers["content-type"] ?? "")) return failure("UNSUPPORTED_MEDIA_TYPE", cors);
      const raw = bytesOf(event);
      if (raw.length > MAX_BODY) return failure("BODY_TOO_LARGE", cors);
      let value;
      try {
        value = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(raw));
      } catch {
        return failure("INVALID_JSON", cors);
      }
      if (Object.hasOwn(SHAPES, command)) {
        if (!SHAPES[command](value)) return failure("INVALID_REQUEST", cors);
        input = value;
      } else {
        try {
          checkContract(value);
        } catch (error) {
          if (!(error instanceof ContractError)) throw error;
          note.reason = error.code;
          return failure(error.code, cors, { message: error.message });
        }
        const createOnly = headers["if-none-match"] !== undefined;
        if (createOnly && (headers["if-none-match"].trim() !== "*" || ifMatch !== undefined))
          return failure("INVALID_REQUEST", cors);
        input = { preferences: value, ...(ifMatch !== undefined && { ifMatch }), ...(createOnly && { createOnly }) };
      }
    }

    try {
      const out = await work[command](session.accountId, input, session, note);
      out.headers = { ...out.headers, ...cors };
      return out;
    } catch (error) {
      if (error instanceof StoreUnavailable) return failure("STORE_UNAVAILABLE", cors);
      if (error instanceof StoreRefusal) {
        note.reason = Object.hasOwn(CODES, error.code) ? error.code : "STORE_REFUSED";
        if (["ACCOUNT_ERASED", "SUBSCRIPTION_ACTIVE", "LEVEL_REQUIRED", "KEYS_LIMIT", "APPS_LIMIT", "CONVERSATION_GONE"].includes(error.code)) return failure(error.code, cors);
        if (error.code === "WEEKLY_USED") return failure("WEEKLY_USED", cors, { extra: { until: error.details.until ?? null } });
        if (error.code === "STALE") return failure("STALE", cors, { extra: { revision: error.details.revision ?? null } });
        if (error.code.startsWith("CONTRACT_") && CODES[error.code]) return failure(error.code, cors, { message: error.message });
        return failure("INTERNAL", cors);
      }
      note.reason = "INTERNAL";
      return failure("INTERNAL", cors);
    }
  }

  return async function handler(event) {
    const started = Date.now();
    // The two rules of the stack: AWS alone can send an event without a request (a Function URL always adds one).
    if (event?.source === "aws.events" && !event.requestContext) {
      if (event.run === "alerts") return runAlerts ? runAlerts() : null;
      return billing ? billing.daily() : null;
    }
    const note = { route: "unmatched" };
    const out = await serve(event, note);
    // Only failure() constructs error responses. Its public code is safe when
    // the provider did not supply a more precise category.
    if (out.statusCode >= 400) note.reason ??= JSON.parse(out.body).error.code;
    // Never the token, the account id, an address or a body (H14).
    log(JSON.stringify({ method: typeof event?.requestContext?.http?.method === "string" ? event.requestContext.http.method.slice(0, 10) : "?", route: note.route, ...(note.command && { command: note.command }), status: out.statusCode, ms: Date.now() - started, ...(note.reason && { reason: note.reason }) }));
    return out;
  };
}

/** The allowed site origins of VEGA_SITE_ORIGINS: exact origins, https (http for a local site only), never `*`. */
function originsOf(text) {
  const list = (text ?? "").split(",").map((s) => s.trim()).filter(Boolean);
  if (!list.length) throw new Error("no origin");
  for (const origin of list) {
    let url;
    try {
      url = new URL(origin);
    } catch {
      throw new Error(`not an origin: ${origin}`);
    }
    if (url.origin !== origin || !(url.protocol === "https:" || (url.protocol === "http:" && LOCAL.has(url.hostname)))) throw new Error(`not an exact https origin: ${origin}`);
  }
  return list;
}

/** VEGA_PASS_KEYS: `name:base64url,name:base64url`; VEGA_PASS_KEY_CURRENT: the name that signs. */
export function keyringOf(env) {
  const keys = {};
  for (const pair of (env.VEGA_PASS_KEYS ?? "").split(",").filter(Boolean)) {
    const [name, value, ...rest] = pair.trim().split(":");
    if (!name || !value || rest.length) throw new Error("expected name:base64url pairs");
    keys[name] = value;
  }
  return createKeyring({ current: env.VEGA_PASS_KEY_CURRENT, keys });
}

/**
 * The front from its environment (the Lambda entry). A missing or invalid setting makes every
 * request answer 503 NOT_CONFIGURED, and the cold start logs the names of the faulty settings
 * (never their values). `deps`: { invoke, fetchJwks, neon, neonFetch, billing, stripeFetch, mailFetch, readFetch, clock, log } for tests.
 */
export function createFrontFromEnv(env, deps = {}) {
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
  const verifier = attempt("VEGA_NEON_AUTH_URL", () => createSessionVerifier({ authUrl: env.VEGA_NEON_AUTH_URL, ...(deps.fetchJwks && { fetchJwks: deps.fetchJwks }), ...(deps.clock && { clock: deps.clock }) }));
  const origins = attempt("VEGA_SITE_ORIGINS", () => originsOf(env.VEGA_SITE_ORIGINS));
  const keyring = attempt("VEGA_PASS_KEYS", () => keyringOf(env));
  const invoke = attempt("VEGA_ACCOUNT_STORE_FUNCTION", () => {
    const invoker = lambdaInvoker({ functionName: env.VEGA_ACCOUNT_STORE_FUNCTION });
    return deps.invoke ?? invoker;
  });
  const neon = attempt("VEGA_NEON_API_KEY", () => (deps.neon !== undefined ? deps.neon : neonFromEnv(env, { fetch: deps.neonFetch })));
  if (problems.length) {
    log(JSON.stringify({ configuration: "incomplete", problems }));
    return async () => failure("NOT_CONFIGURED");
  }
  const store = createStoreClient(invoke);
  // Payments alone close when their settings are wrong: sign-in and the plans already paid go on.
  let billing = deps.billing ?? null;
  try {
    billing ??= stripeFromEnv(env, { store, log, ...(deps.stripeFetch && { fetch: deps.stripeFetch }), ...(deps.clock && { clock: deps.clock }) });
    if (!billing) log(JSON.stringify({ configuration: "no Stripe key: payments answer 503 PAYMENTS_UNAVAILABLE" }));
  } catch (error) {
    log(JSON.stringify({ configuration: "payments closed", problem: error.message }));
  }
  // The sign-in e-mails close alone too, and without them each call of Neon's is a loss.
  let mailer = null;
  try {
    mailer = mailerFromEnv(env, { log, ...(deps.mailFetch && { fetch: deps.mailFetch }) });
    if (!mailer) log(JSON.stringify({ configuration: "no Resend key: POST /account/auth-mail answers 503 MAIL_UNAVAILABLE" }));
  } catch (error) {
    log(JSON.stringify({ configuration: "sign-in e-mails closed", problem: error.message }));
  }
  const clock = deps.clock ?? (() => Math.floor(Date.now() / 1000));
  const authMails = createAuthMails({ verifier, mailer, site: siteOf(env), clock, log });
  // The hourly check closes alone too: the alerts stay listed, and what they find waits.
  let runAlerts = null;
  if (env.VEGA_READ_ORIGIN) {
    try {
      runAlerts = createAlertRun({ store, origin: env.VEGA_READ_ORIGIN, keyring, seal: createAddressSeal(keyring), mailer, site: siteOf(env), now: () => clock() * 1000, log, ...(deps.readFetch && { fetch: deps.readFetch }) });
    } catch (error) {
      log(JSON.stringify({ configuration: "alerts closed", problem: error.message }));
    }
  }
  if (!neon) log(JSON.stringify({ configuration: "no Neon API key: DELETE /account answers 503 DELETION_UNAVAILABLE" }));
  return createFront({ verifier, origins, keyring, store, neon, billing, authMails, runAlerts, clock, log });
}
