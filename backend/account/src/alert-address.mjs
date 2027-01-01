/**
 * The address an account's alerts are sent to, sealed. Identity stays at Neon (FAILURE_MODES.md, S1), which gives no address
 * for an account's id: so the one of the verified session is kept while there is an alert, in a form that only the functions
 * holding the pass keys can read. The base and its copies name nobody.
 *
 * AES-256-GCM under a key drawn from the pass key; the account is part of what is checked, so a sealed address moved to
 * another account does not open. `<key name>.<iv>.<text>.<tag>`: after a rotation, an address sealed by the former key opens
 * as long as that key is kept, and is sealed again at the person's next visit.
 */
import { createCipheriv, createDecipheriv, hkdfSync, randomBytes } from "node:crypto";
import { EMAIL } from "./session.mjs";

const keyOf = (secret) => Buffer.from(hkdfSync("sha256", secret, "", "vega-alert-address", 32));

/** `keyring`: createKeyring's (pass.mjs). */
export function createAddressSeal(keyring) {
  return {
    seal(accountId, address) {
      if (!EMAIL.test(address ?? "")) throw new Error("not an address");
      const iv = randomBytes(12);
      const cipher = createCipheriv("aes-256-gcm", keyOf(keyring.keys.get(keyring.current)), iv).setAAD(Buffer.from(accountId));
      const text = Buffer.concat([cipher.update(address, "utf8"), cipher.final()]);
      return [keyring.current, ...[iv, text, cipher.getAuthTag()].map((part) => part.toString("base64url"))].join(".");
    },
    /** The address, or null: another account's, another key's, or altered. */
    open(accountId, sealed) {
      const [name, ...parts] = String(sealed).split(".");
      if (parts.length !== 3 || !keyring.keys.has(name)) return null;
      const [iv, text, tag] = parts.map((part) => Buffer.from(part, "base64url"));
      try {
        const decipher = createDecipheriv("aes-256-gcm", keyOf(keyring.keys.get(name)), iv, { authTagLength: 16 }).setAAD(Buffer.from(accountId)).setAuthTag(tag);
        const address = Buffer.concat([decipher.update(text), decipher.final()]).toString("utf8");
        return EMAIL.test(address) ? address : null;
      } catch {
        return null;
      }
    },
  };
}
