/**
 * The account side of the preferences sync (VI-38): the client of the site's /api/account route, and the adapter
 * that setPreferencesSync({ load, save, report }) takes (user-preferences.js). Doc: docs/COMPTES_SITE.md, section 5;
 * tests: tests/account-sync.test.mjs.
 *
 * load()  the account's contract; at the first sign-in of this account on this browser, merged with the browser's
 *         (account-merge.js) and written back before it is returned; a marker per account id then says « merged »,
 *         and later loads return the account's contract as it is.
 * save()  PUT with If-Match; on 409 the three-way merge against the last contract loaded or saved, written with the
 *         new revision and returned (the seam re-applies it). One request at a time.
 * keep()  a change of this browser stays in its storage until the account holds it (UNSENT_KEY); rebase() puts back,
 *         on the contract just loaded, what an earlier visit or this page changed and never got through.
 * Errors carry the API's code and message only: never a token, an address or an account id.
 */
import { CHANGES_TYPE, changesOf, sameSnapshot } from "./account-changes.js";
import {
  mergeFirstSignIn,
  mergeThreeWay,
  withAdditions,
} from "./account-merge.js";
import { notifyFavoriteLimit } from "./research-storage.js";
import { LIMITS, validateContract } from "./user-preferences.js";

export const MERGED_KEY = "vega.account.merged.v1";
/**
 * { id, base, revision, mine, sent?, lost? }: the account as last known, this browser's contract, a save not answered
 * yet, the first of those before it that never were.
 */
export const UNSENT_KEY = "vega.account.unsent.v1";
const ROUNDS = 3;
/** A save under it outlives its page (browsers take up to 64 KB for that); over it, it goes as changes. */
const LONG = 20000;

/** A refusal or failure of /api/account: `status` (0 when unreachable), `code`, `message`, `retry`, `revision`. */
export class AccountApiError extends Error {
  constructor(status, body) {
    const error =
      body &&
      typeof body === "object" &&
      body.error &&
      typeof body.error === "object"
        ? body.error
        : {};
    super(
      typeof error.message === "string" && error.message
        ? error.message
        : "Le serveur des comptes ne répond pas.",
    );
    this.name = "AccountApiError";
    this.status = status;
    this.code =
      typeof error.code === "string" ? error.code : "ACCOUNT_UNREACHABLE";
    this.retry = error.retry === true || status === 0;
    this.revision = Number.isSafeInteger(body?.revision) ? body.revision : null;
  }
}

// A busy account service can specify either seconds or an HTTP date.
// Without a usable delay, wait before making one automatic retry.
function retryAt(header) {
  const now = Date.now();
  const raw = header?.trim() || "";
  const at = /^\d+(?:\.\d+)?$/.test(raw)
    ? now + Math.ceil(Number(raw) * 1000)
    : /^[A-Za-z]{3}/.test(raw)
      ? Date.parse(raw)
      : NaN;
  return Number.isSafeInteger(at) ? Math.max(at, now + 1000) : now + 5000;
}

/** The client of /api/account (same origin; the server adds the Neon session). */
export function createAccountApi({
  fetch: fetchImpl = (...args) => globalThis.fetch(...args),
  base = "/api/account",
} = {}) {
  // A conflict read, a regular save and the sign-out flush share the same pause.
  let blocked;
  async function call(
    method,
    path,
    {
      body,
      ifMatch,
      content = body === undefined ? undefined : JSON.stringify(body),
      type = "application/json",
    } = {},
  ) {
    const preferences = path === "/preferences";
    if (preferences && blocked?.retryAt > Date.now()) throw blocked;
    const headers = { accept: "application/json" };
    if (method !== "GET") headers["content-type"] = type;
    if (ifMatch !== undefined && ifMatch !== null)
      headers["if-match"] = String(ifMatch);
    else if (method === "PUT" && preferences) headers["if-none-match"] = "*";
    let response;
    try {
      response = await fetchImpl(`${base}${path}`, {
        method,
        headers,
        body: content,
        // A save sent while the page is being left still arrives; browsers take up to 64 KB for it.
        ...(method === "PUT" && content.length < LONG
          ? { keepalive: true }
          : {}),
        cache: "no-store",
        credentials: "same-origin",
      });
    } catch {
      throw new AccountApiError(0, null);
    }
    let data = null;
    try {
      data = await response.json();
    } catch {
      if (response.status !== 429)
        throw new AccountApiError(response.status || 0, null);
    }
    if (!response.ok) {
      const error = new AccountApiError(response.status, data);
      if (preferences && response.status === 429) {
        error.retryAt = retryAt(response.headers?.get?.("retry-after"));
        blocked = error;
      }
      throw error;
    }
    return data;
  }
  let takesChanges = true;
  /**
   * `from`: the contract the account holds at that revision, when it is known. Long lists then go as what changed in
   * them. Refused (another release answers, the lists are not the ones it holds), nothing was saved: they go whole.
   */
  async function putPreferences(contract, revision, from) {
    const content = JSON.stringify(contract);
    if (takesChanges && from && revision && content.length >= LONG)
      try {
        return await call("PUT", "/preferences", {
          body: changesOf(from, contract),
          type: CHANGES_TYPE,
          ifMatch: revision,
        });
      } catch (error) {
        // An older route cannot read changes. A different list at this
        // revision only requires this particular document to go whole.
        if (error.status === 415) takesChanges = false;
        else if (error.status !== 422 || error.code !== "CHANGES_REFUSED")
          throw error;
      }
    return call("PUT", "/preferences", { content, ifMatch: revision });
  }
  return {
    session: () => call("POST", "/session"),
    openMatch: (match) => call("POST", "/match", { body: { match } }),
    completeOnboarding: () => call("POST", "/onboarding"),
    /** `fresh`: read again at Stripe first; an account API that cannot yet answers as usual. */
    getBilling: (fresh) =>
      fresh
        ? call("POST", "/billing").catch(() => call("GET", "/billing"))
        : call("GET", "/billing"),
    checkout: (order) => call("POST", "/checkout", { body: order }),
    portal: (change) => call("POST", "/portal", { body: change }),
    getPreferences: () => call("GET", "/preferences"),
    putPreferences,
    exportData: () => call("GET", "/export"),
    erase: () => call("DELETE", ""),
    /** What one page alone asks for (the assistant's, the keys'): this file is in every page. */
    call,
  };
}

function markers(storage) {
  try {
    const list = JSON.parse(storage?.getItem(MERGED_KEY) || "[]");
    return Array.isArray(list)
      ? list.filter((id) => typeof id === "string")
      : [];
  } catch {
    return [];
  }
}
function writeMarkers(storage, list) {
  try {
    if (list.length)
      storage?.setItem(MERGED_KEY, JSON.stringify(list.slice(-20)));
    else storage?.removeItem(MERGED_KEY);
  } catch {}
}
/** Whether this browser already merged its data into that account. */
export const hasMerged = (storage, accountId) =>
  markers(storage).includes(accountId);
/** The account whose lists this browser holds, signed out without having asked to; null when several may be. */
export function onlyMerged(storage) {
  const list = markers(storage);
  return list.length === 1 ? list[0] : null;
}
export function markMerged(storage, accountId) {
  const list = markers(storage).filter((id) => id !== accountId);
  writeMarkers(storage, [...list, accountId]);
}
/** At sign-out, once the stores are emptied: the next sign-in merges what is added meanwhile. */
export function forgetMerged(storage, accountId) {
  writeMarkers(
    storage,
    markers(storage).filter((id) => id !== accountId),
  );
  writeUnsent(storage, null);
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
/** What a contract holds, one line each: every star, list, view and index, every other choice. */
function linesOf(contract) {
  const lines = new Map();
  for (const [key, value] of Object.entries(contract))
    if (!["lists", "views", "templates"].includes(key))
      lines.set(key, JSON.stringify(value));
    else
      for (const { entries = [], ...item } of value) {
        lines.set(`${key} ${item.id}`, JSON.stringify(item));
        for (const entry of entries)
          lines.set(
            `${key} ${item.id} ${entry.kind} ${entry.id}`,
            JSON.stringify(entry),
          );
      }
  return lines;
}
/** The one of `known` and the later `saves` that `theirs` is nearest to, over what those saves changed. */
function nearest(theirs, known, saves) {
  const now = linesOf(theirs);
  const all = [known, ...saves].map((one) => ({ one, lines: linesOf(one) }));
  const changed = [
    ...new Set(all.flatMap(({ lines }) => [...lines.keys()])),
  ].filter((key) =>
    all.some(({ lines }) => lines.get(key) !== all[0].lines.get(key)),
  );
  const [before, first, last] = all.map(({ one, lines }) => ({
    one,
    away: changed.filter((key) => lines.get(key) !== now.get(key)).length,
  }));
  const best = first.away <= before.away ? first : before;
  return (last?.away < best.away ? last : best).one;
}
// A star can leave several snapshots of the same large lists beside the browser's own copy.
// If they do not fit, keep the base whole. In later snapshots, a number points to an identical
// entry of the base list with the same id. New and changed entries stay whole.
function savedLists({ lists }) {
  const seen = new Set();
  if (!Array.isArray(lists) || !lists.length || lists.length > LIMITS.lists)
    throw new Error("Invalid saved lists");
  for (const { id, entries } of lists) {
    if (
      typeof id !== "string" ||
      !id ||
      seen.has(id) ||
      !Array.isArray(entries) ||
      entries.length > LIMITS.entries
    )
      throw new Error("Invalid saved list");
    seen.add(id);
  }
  return lists;
}
function mapLists(contract, mapEntries) {
  return {
    ...contract,
    lists: savedLists(contract).map((list) => ({
      ...list,
      entries: mapEntries(list.id, list.entries),
    })),
  };
}
function packUnsent({ id, revision, base, mine, sent, lost }) {
  const indexes = new Map();
  for (const list of base.lists) {
    const index = new Map();
    list.entries.forEach((entry, i) => {
      if (!index.has(entry.kind)) index.set(entry.kind, new Map());
      index.get(entry.kind).set(entry.id, { i, entry });
    });
    indexes.set(list.id, index);
  }
  const pack = (value) =>
    value &&
    mapLists(value, (listId, entries) => {
      const index = indexes.get(listId);
      if (!index) return entries;
      return entries.map((entry) => {
        const match = index.get(entry.kind)?.get(entry.id);
        return match && sameSnapshot(match.entry, entry) ? match.i : entry;
      });
    });
  const packed = { mine: pack(mine), lost: pack(lost) };
  packed.sent = sent === mine ? packed.mine : pack(sent);
  return { id, revision, base, packed };
}
function unpackUnsent({ id, revision, base, packed }) {
  const kept = { id, revision, base };
  const lists = new Map(
    savedLists(base).map((list) => [list.id, list.entries]),
  );
  for (const key of ["mine", "sent", "lost"]) {
    if (packed[key] == null) continue;
    kept[key] = mapLists(packed[key], (listId, entries) => {
      // Bound the expansion to one copy of each original entry per snapshot.
      const source = lists.get(listId),
        seen = new Set();
      return entries.map((entry) => {
        if (Number.isSafeInteger(entry)) {
          if (seen.has(entry)) throw new Error("Repeated saved entry");
          seen.add(entry);
          entry = source?.[entry];
        }
        if (!entry || typeof entry !== "object" || Array.isArray(entry))
          throw new Error("Invalid saved entry");
        return entry;
      });
    });
  }
  return kept;
}
function pendingRecord(storage) {
  try {
    return storage?.getItem(UNSENT_KEY) ?? null;
  } catch {
    return null;
  }
}
function readUnsent(record, accountId) {
  try {
    const saved = JSON.parse(record || "null");
    if (saved?.id !== accountId) return null;
    // A full record is authoritative, even if a page left an unrelated property on it.
    if (saved.mine !== undefined) delete saved.packed;
    // Positions refer to the original lists. Validation can drop an obsolete entry and shift them.
    const kept = saved.packed ? unpackUnsent(saved) : saved;
    for (const key of ["base", "mine", "sent", "lost"])
      if (kept[key] || key === "base" || key === "mine")
        kept[key] = validateContract(kept[key]);
    return kept;
  } catch {
    return null;
  }
}
/** A late answer may replace only the exact pending record this tab last saw. */
function writeUnsent(storage, kept, id, expected) {
  if (!storage) return null;
  const own = (record) => record?.startsWith(`{"id":${JSON.stringify(id)},`);
  if (kept) {
    try {
      // Older tabs can read every record that fit before.
      const full = JSON.stringify(kept);
      if (pendingRecord(storage) !== expected) return expected;
      storage.setItem(UNSENT_KEY, full);
      return full;
    } catch {}
    try {
      const compact = JSON.stringify(packUnsent(kept));
      // Another tab may have signed out or changed accounts while we were packing the lists.
      if (
        !hasMerged(storage, id) ||
        pendingRecord(storage) !== expected ||
        (expected && !own(expected))
      )
        return expected;
      storage.setItem(UNSENT_KEY, compact);
      return compact;
    } catch {}
  }
  // Also when it could not be written: an older one would bring back what was undone since.
  try {
    if (!id || (own(expected) && pendingRecord(storage) === expected)) {
      storage.removeItem(UNSENT_KEY);
      return null;
    }
  } catch {}
  return expected;
}

const browserStorage = () => {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
};
const readable = (value) => {
  try {
    validateContract(value);
    return true;
  } catch {
    return false;
  }
};
const reasonOf = (error) =>
  error instanceof AccountApiError
    ? error.message
    : "Le serveur des comptes ne répond pas.";
// A refusal that another try of the same document cannot fix: reported, the sync stopped for it.
const FINAL = new Set([
  "ACCOUNT_ERASED",
  "CONTRACT_INVALID",
  "CONTRACT_VERSION",
  "CONTRACT_LIMIT",
  "BODY_TOO_LARGE",
  "UNSUPPORTED_MEDIA_TYPE",
]);

/**
 * `api`: createAccountApi(); `readLocal()`: the browser's contract (toContract of the stores), null while they are
 * not loaded; `opened`: the same when the page opened, if a change may have come since; `onStatus({ state, reason? })`:
 * syncing | synced | failed | stopped; `onSessionLost()`: a 401.
 */
export function createAccountAdapter({
  api,
  accountId,
  readLocal,
  opened = readLocal(),
  storage = browserStorage(),
  onStatus = () => {},
  onSessionLost = () => {},
  onFull = notifyFavoriteLimit,
}) {
  const merge = (from, mine, theirs) =>
    mergeThreeWay(from, mine, theirs, onFull);
  let base = null,
    submitted = null,
    revision = null,
    loaded = false,
    queue = Promise.resolve();
  let pending = pendingRecord(storage),
    left = readUnsent(pending, accountId), // by an earlier page
    unsent = left ?? { base: opened };
  const keep = (patch, edit = false) => {
    unsent = { ...unsent, ...patch };
    // Not merged: the first sign-in unites everything, and after a sign-out nothing of the account stays here.
    const waits =
      hasMerged(storage, accountId) &&
      (unsent.sent || !sameSnapshot(unsent.mine, unsent.base));
    pending = writeUnsent(
      storage,
      waits ? { id: accountId, ...unsent } : null,
      accountId,
      // Applying a sync answer fires the same listener as a user edit.
      edit && waits ? pendingRecord(storage) : pending,
    );
  };
  /**
   * What this browser's contract and the account's both come from: a save nobody saw answered if it arrived, else the
   * account as last known. After other writes, the one the account is nearest to; back to what it was before them, the
   * save arrived and was undone elsewhere.
   */
  const shared = ({ base: known, revision: at, sent, lost }, theirs) => {
    const saves = [lost, sent].filter(Boolean);
    const exact = saves.find((one) => same(one, theirs));
    if (exact || !saves.length || revision <= at + 1) return exact ?? known;
    return same(known, theirs) ? saves[0] : nearest(theirs, known, saves);
  };
  const status = (state, reason) => {
    try {
      onStatus(reason === undefined ? { state } : { state, reason });
    } catch {}
  };
  // One request sequence at a time, in order.
  const serial = (work) => {
    const run = queue.then(work, work);
    queue = run.catch(() => {});
    return run;
  };
  const failed = (error) => {
    if (error instanceof AccountApiError && error.status === 401) {
      try {
        onSessionLost();
      } catch {}
    }
    if (error instanceof AccountApiError && FINAL.has(error.code))
      report(error);
    else status("failed", reasonOf(error));
    throw error;
  };
  function report(error) {
    status("stopped", error?.message || "La synchronisation s'est arrêtée.");
  }
  /** `over`: the contract the account holds at `ifMatch`. */
  const put = async (contract, ifMatch, over) => {
    const answer = await api.putPreferences(
      contract,
      ifMatch ?? undefined,
      over ?? undefined,
    );
    base = contract;
    revision = Number.isSafeInteger(answer?.revision) ? answer.revision : null;
  };
  /** Refused, and said so: any other failure may be an answer lost, the save having arrived. */
  const answered = (error) =>
    error instanceof AccountApiError &&
    error.status >= 400 &&
    error.status < 500;
  const stale = (error) =>
    error instanceof AccountApiError &&
    error.status === 409 &&
    error.code === "STALE";

  async function loadOnce() {
    const local = readLocal();
    if (!local)
      throw new Error("Préférences du navigateur pas encore chargées.");
    opened ??= local;
    for (let round = 0; ; round++) {
      const held = await api.getPreferences();
      const remote = held?.contract ?? null;
      revision = Number.isSafeInteger(held?.revision) ? held.revision : null;
      if (remote !== null && !readable(remote)) return remote;
      const theirs = remote === null ? null : validateContract(remote);
      if (theirs && round === 0 && hasMerged(storage, accountId)) {
        base = theirs;
        return theirs;
      }
      ((left = null), (opened = local));
      // Both devices may have read an empty account. The loser of the create
      // retries this same first-sign-in merge against the winning revision.
      let rejected;
      const { contract: merged, error } = theirs
        ? mergeFirstSignIn(theirs, local, {
            onFull: (kind) => {
              rejected = kind;
            },
          })
        : { contract: validateContract(local) };
      if (error) report(error);
      if (JSON.stringify(merged) === JSON.stringify(theirs)) {
        base = theirs;
        if (rejected) onFull(rejected);
        markMerged(storage, accountId);
        return theirs;
      }
      try {
        await put(merged, revision, theirs);
      } catch (failure) {
        if (stale(failure) && round < ROUNDS) continue;
        throw failure;
      }
      if (rejected) onFull(rejected);
      markMerged(storage, accountId);
      return merged;
    }
  }

  async function saveOnce(contract, flushOver) {
    if (!loaded) throw new Error("Synchronisation pas encore chargée.");
    // A final save can be queued before the stores have applied a sign-in or
    // conflict merge. Keep only the edits made since that request left.
    if (flushOver !== undefined && flushOver !== base && submitted)
      contract = merge(submitted, contract, base);
    let rejected;
    let sending = contract,
      from = base,
      over = base;
    const { sent, lost } = unsent,
      known = { base, revision, sent, lost },
      onItsWay = { sent: contract, lost: lost ?? sent };
    keep({ mine: contract, ...onItsWay });
    for (let round = 0; ; round++) {
      try {
        await put(sending, revision, over);
        submitted = contract;
        // Only report the merge that actually won the revision race.
        if (rejected) onFull(rejected);
        const mine =
          sending === contract
            ? unsent.mine
            : mergeThreeWay(contract, unsent.mine, sending);
        keep({ base, revision, mine, sent: undefined, lost: undefined });
        return sending === contract ? undefined : sending;
      } catch (failure) {
        if (answered(failure)) keep({ sent, lost }); // this one did not arrive
        if (!stale(failure) || round >= ROUNDS) throw failure;
      }
      const held = await api.getPreferences();
      revision = Number.isSafeInteger(held?.revision) ? held.revision : null;
      over = null;
      if (held?.contract == null) continue; // emptied there: written as it is
      if (!readable(held.contract))
        throw new Error(
          `Version de préférences non reconnue : ${held.contract?.v}.`,
        );
      over = validateContract(held.contract);
      if (round === 0) from = shared(known, over);
      rejected = undefined;
      sending = mergeThreeWay(from, contract, over, (kind) => {
        rejected = kind;
      });
      keep(onItsWay);
    }
  }

  const adapter = {
    load: () =>
      serial(async () => {
        status("syncing");
        try {
          const out = await loadOnce();
          loaded = true;
          if (readable(out)) {
            submitted = left ? shared(left, out) : opened;
            status("synced");
          }
          return out;
        } catch (error) {
          return failed(error);
        }
      }),
    save: (contract, flushOver) =>
      serial(async () => {
        status("syncing");
        const known = revision;
        try {
          const out = await saveOnce(contract, flushOver);
          status("synced");
          return out;
        } catch (error) {
          // With the revision read for a merge that was not written, the next save would replace the other device's.
          revision = known;
          // Refused for good: kept, it would be sent again at every page, and no later change would ever pass.
          const refused = FINAL.has(error?.code) && { mine: unsent.base };
          if (refused && loaded) keep(refused);
          return failed(error);
        }
      }),
    report,
    /** For the seam: what changed here while a save was under way, onto the contract that save gave back. */
    merge,
    /** The browser's contract changed: kept until it is saved. */
    keep() {
      const local = readLocal();
      if (local)
        keep(
          {
            mine:
              loaded || !left ? local : mergeThreeWay(opened, local, left.mine),
          },
          true,
        );
    },
    /** The contract just loaded, with this browser's changes that the account never received. */
    rebase(theirs) {
      const local = readLocal();
      if (!local) return theirs;
      let from = opened,
        mine = local;
      if (left) {
        from = shared(left, theirs);
        mine = merge(opened, local, left.mine);
      }
      // No write since: the save of the page that went may still be on its way.
      const { sent, lost } = left?.revision === revision ? left : {};
      left = null;
      const out = same(mine, from) ? theirs : merge(from, mine, theirs);
      keep({ base: theirs, revision, mine: out, sent, lost });
      return out;
    },
    /** The sign-out's last save: { ok, error }, never a throw. */
    async flush(contract) {
      try {
        await adapter.save(contract, base);
        return { ok: true, error: null };
      } catch (error) {
        return { ok: false, error };
      }
    },
  };
  return adapter;
}

/**
 * The same, signed out without having asked to: nothing is read nor saved, what changes is kept for this account's next
 * sign-in. `ended` (no session any more, whoever is there): only what is added, nothing is taken off the account.
 * `again()`: called when set, then at each change: the session may be back.
 */
export function createWaitingAdapter({
  accountId,
  readLocal,
  opened,
  storage,
  ended,
  again,
}) {
  const base = readUnsent(pendingRecord(storage), accountId)?.base ?? opened;
  // What the account had and the browser still showed when the page opened.
  const held = mergeThreeWay(withAdditions(base, opened), opened, base);
  const local = () => {
    const now = readLocal();
    return now && withAdditions(held, now);
  };
  const { keep } = createAccountAdapter({
    api: null,
    accountId,
    opened,
    storage,
    readLocal: ended ? local : readLocal,
  });
  const signedOut = async () => {
    await again();
    throw new Error("Signed out.");
  };
  return { keep, load: signedOut, save: signedOut };
}
