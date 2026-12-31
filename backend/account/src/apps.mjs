/**
 * The applications an account let in (sql/012): written when a person accepts on /autoriser, read by the MCP server at
 * every request, erased by « Déconnecter ». A token opens the server for the applications of this list alone: Neon Auth
 * goes on renewing the tokens of one it was told to forget. Failure modes: FAILURE_MODES.md, section 20.
 */
import { APP_NAME_MAX, MCP_APPS_MAX } from "../../../dashboard/shared/assistant-plans.js";

const CLIENT_ID = /^[\x21-\x7e]{1,500}$/;
/** A host as an address holds it, its port with it. */
const HOST = /^[A-Za-z0-9.:[\]-]{1,255}$/;
/** A name as a person reads one: nothing hidden in it, `most` characters at most. */
export const isName = (value, most) => typeof value === "string" && value === value.trim() && value.length >= 1 && [...value].length <= most && !/\p{C}/u.test(value);
export const isClientId = (value) => typeof value === "string" && CLIENT_ID.test(value);
/** What the site sends of an application: `host` is null for one of the person's device. */
export const isApp = ({ clientId, name, host }) => isClientId(clientId) && isName(name, APP_NAME_MAX) && (host === null || (typeof host === "string" && HOST.test(host)));

export const APP_COMMANDS = {
  allowApp: { required: ["clientId", "name", "host"], optional: [], isValid: isApp },
  removeApp: { required: ["clientId"], optional: [], isValid: (c) => isClientId(c.clientId) },
};

const LIST_SQL = "SELECT client_id, name, host, allowed_at, last_used_on::text AS last_used_on FROM account.mcp_apps WHERE account_id = $1 ORDER BY allowed_at DESC, client_id";
export const appsOf = async (client, id) => (await client.query(LIST_SQL, [id])).rows.map((row) => ({ clientId: row.client_id, name: row.name, host: row.host, allowedAt: row.allowed_at.toISOString(), lastUsedOn: row.last_used_on }));

/** `transaction` and `Refusal` are the store's own (store.mjs), `ensure` the account's row (assistant-store.mjs). */
export function appCommands({ transaction, Refusal, ensure }) {
  return {
    /** Let in, or again under the name it has now: { isNew }. */
    allowApp: (id, { clientId, name, host }) =>
      transaction(id, async (client) => {
        const { rows: [held] } = await client.query("SELECT count(*)::int AS n, coalesce(bool_or(client_id = $2), false) AS known FROM account.mcp_apps WHERE account_id = $1", [id, clientId]);
        if (!held.known && held.n >= MCP_APPS_MAX) throw new Refusal("APPS_LIMIT", "too many applications", { max: MCP_APPS_MAX });
        await ensure(client, id);
        await client.query("INSERT INTO account.mcp_apps (account_id, client_id, name, host) VALUES ($1, $2, $3, $4) ON CONFLICT (account_id, client_id) DO UPDATE SET name = EXCLUDED.name, host = EXCLUDED.host", [id, clientId, name, host]);
        return { isNew: !held.known };
      }, { write: true }),
    removeApp: (id, { clientId }) =>
      transaction(id, async (client) => ({ removed: (await client.query("DELETE FROM account.mcp_apps WHERE account_id = $1 AND client_id = $2", [id, clientId])).rowCount === 1 }), { write: true }),
  };
}
