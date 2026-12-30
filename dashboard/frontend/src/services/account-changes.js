/**
 * A save of long lists, sent as what changed in them (docs/COMPTES_SITE.md, C1 to C8). One star in 4,900 favourites sent
 * the 4,900 again. Pure: the browser writes the changes (account-sync.js); the site's account route puts the whole
 * document back together from the one the account holds (server/account-proxy.js), then saves it as before.
 *
 * { contract, check }: the contract as it is saved, but in each list a run of entries that the account's list of the
 * same id already holds is [first, count]; `check` is the fingerprint of the whole lists. Lists put back together that
 * do not give it are not saved: the browser is asked for all of them.
 */
export const CHANGES_TYPE = "application/vnd.vega.changes+json";

/** 64 bits of a text, at once (cyrb53's two halves): the page may be closing, crypto.subtle would answer too late. */
export function fingerprint(text) {
  let a = 0xdeadbeef,
    b = 0x41c6ce57;
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i);
    a = Math.imul(a ^ code, 2654435761);
    b = Math.imul(b ^ code, 1597334677);
  }
  a =
    Math.imul(a ^ (a >>> 16), 2246822507) ^
    Math.imul(b ^ (b >>> 13), 3266489909);
  b =
    Math.imul(b ^ (b >>> 16), 2246822507) ^
    Math.imul(a ^ (a >>> 13), 3266489909);
  return `${text.length}-${(a >>> 0).toString(36)}-${(b >>> 0).toString(36)}`;
}
const checkOf = (lists) => fingerprint(JSON.stringify(lists));
const keyOf = (entry) => `${entry.kind}:${entry.id}`;

// Canonical preferences are plain data. Compare keys in JSON order, down to
// each player's scope and ordered leagues. An uncertain result (undefined)
// defers to the original serialization of the complete entry or document.
const scalar = (value) =>
  value === null || typeof value === "string" || typeof value === "boolean";
function sameFields(a, b) {
  if (a === b) return true;
  if (scalar(a) && scalar(b)) return false;
  if (
    !a ||
    !b ||
    typeof a !== "object" ||
    typeof b !== "object" ||
    a.toJSON ||
    b.toJSON
  )
    return undefined;
  if (Array.isArray(a)) {
    if (!Array.isArray(b)) return undefined;
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) {
      const match = sameFields(a[i], b[i]);
      if (match !== true) return match;
    }
    return true;
  }
  if (
    Object.getPrototypeOf(a) !== Object.prototype ||
    Object.getPrototypeOf(b) !== Object.prototype
  )
    return undefined;
  const keys = Object.keys(a),
    other = Object.keys(b);
  if (keys.length !== other.length) return undefined;
  for (let i = 0; i < keys.length; i++) {
    const key = keys[i];
    if (key !== other[i]) return undefined;
    const match = sameFields(a[key], b[key]);
    if (match !== true) return match;
  }
  return true;
}

export const sameSnapshot = (a, b) =>
  sameFields(a, b) ?? JSON.stringify(a) === JSON.stringify(b);

/** From the contract the account holds to the one to save, both as validateContract gives them. */
export function changesOf(from, to) {
  const known = new Map(from.lists.map((list) => [list.id, list.entries]));
  const lists = to.lists.map((list) => {
    const held = known.get(list.id) ?? [];
    const places = new Map(held.map((entry, i) => [keyOf(entry), i]));
    const entries = [];
    for (const entry of list.entries) {
      const i = places.get(keyOf(entry));
      const run = entries.at(-1);
      if (i === undefined || !sameSnapshot(held[i], entry)) entries.push(entry);
      else if (Array.isArray(run) && run[0] + run[1] === i) run[1]++;
      else entries.push([i, 1]);
    }
    return { ...list, entries };
  });
  return { contract: { ...to, lists }, check: checkOf(to.lists) };
}

/** The whole contract again, from the lists the account holds; null when it is not the one the browser meant. */
export function applyChanges(heldLists, changes) {
  try {
    const known = new Map(heldLists.map((list) => [list.id, list.entries]));
    // Each held entry serves once at most: a short request never makes a document longer than what it was made from.
    let left = heldLists.reduce((sum, list) => sum + list.entries.length, 0);
    const lists = changes.contract.lists.map((list) => {
      const held = known.get(list.id) ?? [];
      const entries = [];
      for (const item of list.entries) {
        if (!Array.isArray(item)) {
          entries.push(item);
          continue;
        }
        const [first, count] = item;
        left -= count;
        if (!(
          first >= 0 &&
          count > 0 &&
          first + count <= held.length &&
          left >= 0
        ))
          return null;
        entries.push(...held.slice(first, first + count));
      }
      return { ...list, entries };
    });
    return checkOf(lists) === changes.check
      ? { ...changes.contract, lists }
      : null;
  } catch {
    return null;
  }
}
