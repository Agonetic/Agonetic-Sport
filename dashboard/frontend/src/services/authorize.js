/**
 * An application asks for a person's agreement (/autoriser): the request Neon Auth hands to the page, in the page's own
 * query, signed and good for ten minutes. It goes back to Neon unchanged. While the person signs in, on /connexion, it
 * waits in this tab: a return path is too short for it. Tests: tests/authorize.test.mjs; docs/COMPTES_SITE.md section 18.
 */
import { APP_NAME_MAX } from "../../../shared/assistant-plans.js";

export const AUTHORIZE_PATH = "/autoriser";
/** Where Neon sends somebody it does not know: they sign in, then the request goes on. */
export const ENTER_PATH = "/autoriser/connexion";
const KEY = "vega.authorize";

/** What a request says, or null when it is not one or its time is over. */
export function requestOf(search, now = Date.now()) {
  const query = String(search ?? "").replace(/^\?/, "");
  const params = new URLSearchParams(query);
  const until = Number(params.get("exp")) * 1000;
  if (!params.get("sig") || !params.get("client_id") || !(until > now))
    return null;
  return {
    query,
    clientId: params.get("client_id"),
    scopes: new Set((params.get("scope") ?? "").split(/\s+/).filter(Boolean)),
    returns: returnOf(params.get("redirect_uri")),
  };
}

/** Where the person goes back to: a site's host, « local » for an application of the device, or null. */
export function returnOf(address) {
  try {
    const { protocol, hostname, host } = new URL(address);
    if (["localhost", "127.0.0.1", "[::1]"].includes(hostname)) return "local";
    return /^https?:$/.test(protocol) ? host : "local";
  } catch {
    return null;
  }
}

const storage = () => {
  try {
    return globalThis.sessionStorage ?? null;
  } catch {
    return null;
  }
};
export function keepRequest(query) {
  try {
    storage()?.setItem(KEY, query);
  } catch {}
}
/** The request kept: the page can be reloaded until its time is over (`requestOf`). */
export function keptRequest() {
  try {
    return storage()?.getItem(KEY) ?? "";
  } catch {
    return "";
  }
}

/** The name an application gives itself, as the account keeps it: on one line, nothing hidden in it. */
export const nameOf = (text) =>
  typeof text === "string"
    ? [...text.replace(/\s+/g, " ").replace(/\p{C}/gu, "").trim()]
        .slice(0, APP_NAME_MAX)
        .join("")
        .trim()
    : "";

/**
 * « Autoriser »: the account lets the application in, then Neon gives it its tokens. Without the first the MCP server
 * refuses them (backend/account/src/apps.mjs). `call`: the account API's; `consent`: Neon's answer to the request.
 */
export async function letIn({ clientId, returns }, name, { call, consent }) {
  const host = returns === "local" ? null : returns;
  const { isNew } = await call("POST", "/apps", {
    body: { clientId, name, host },
  });
  try {
    await consent();
  } catch (error) {
    if (isNew)
      await call("POST", "/apps/remove", { body: { clientId } }).catch(
        () => {},
      );
    throw error;
  }
}

/**
 * Erases the agreements Neon keeps of applications that are not in `apps`, the account's list: with one left there, an
 * application taken out would come back without asking. The list alone opens the server, so a failure here opens nothing;
 * the settings try again when they are read.
 */
export async function forgetOthers(client, apps) {
  try {
    const { oauth2 } = await client();
    const { data } = await oauth2.getConsents();
    const kept = new Set(apps.map((app) => app.clientId));
    for (const { id, clientId } of data ?? [])
      if (!kept.has(clientId)) await oauth2.deleteConsent({ id });
  } catch {}
}
