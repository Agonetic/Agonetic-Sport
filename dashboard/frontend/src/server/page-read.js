/**
 * The API reads of the pages the server draws (entity-, home- and directory-bootstrap.js), kept between two makings
 * of a page: a failure of the API gives back its last answer, where the page used to be made again without its data and
 * served empty to everyone, even after the API was back (docs/FAILURE_MODES_SITE_SPEED.md, KP-1 to KP-14).
 *
 * `unstable_cache` rather than `fetch`'s own cache: both renew an old answer while a static page is made, but only the
 * first falls back on the one it had when the renewal throws.
 */
import { createHash } from "node:crypto";
import { getCache } from "@vercel/functions";
import { unstable_cache } from "next/cache.js";
import { after } from "next/server.js";

/** What a page may still take, once its reads are cut, to be made with the answers kept (bootstrap-deadline.js). */
export const KEPT_GRACE_MS = 400;

/** Refusals that say nothing of the address: the door before the API or its key, asked too early, too often, too slowly. */
const REFUSED = new Set([401, 403, 408, 425, 429]);

/** One answer of the API. Throws when it gave none: an outage, a refusal to be asked again, a cut or late answer. */
async function ask(url, init) {
  const response = await fetch(url, { ...init, cache: "no-store" });
  const { status } = response;
  if (status >= 500 || REFUSED.has(status))
    throw new Error(`Initial data unavailable (${status})`);
  return {
    at: Date.now(),
    status,
    date: response.headers.get("date"),
    age: response.headers.get("age"),
    body: response.ok ? await response.json() : null,
  };
}

/**
 * Next puts the text of the function it keeps into the key, and the minifier names its variables anew: the same address
 * was kept under several keys in one build, and lost its last answer at the next. One text for all (KP-12).
 */
const named = (read) =>
  Object.defineProperty(read, "toString", { value: () => "page-read" });

/** Lets a read end once the page is sent: the hosting stops a function that has answered. */
export function finishAfterPage(read) {
  try {
    if (process.env.NEXT_RUNTIME) after(() => read);
  } catch {
    // A host that cannot wait: the read is made again with the next page.
  }
}

/** What `work` gives, or null when it fails or takes more than `ms`: it then ends behind the page, for its next making. */
export async function within(work, ms) {
  const quiet = work.catch(() => null);
  let timer;
  const late = new Promise((resolve) => {
    // A timer takes no longer delay, and fires at once instead.
    timer = setTimeout(resolve, Math.min(Math.max(0, ms), 60_000), null);
  });
  const value = await Promise.race([quiet, late]);
  clearTimeout(timer);
  if (value === null) finishAfterPage(quiet);
  return value;
}

/**
 * Reads `path` with `fetchJson` (pageReader) beside the page's own reads, `budgetMs` long at most. The page waits for it
 * `waitMs` at most, from now: the function returned gives the answer (null when the API has none for this address),
 * else the last one kept, else undefined. With none kept, it waits `bareMs` instead: the page would go without its
 * content, to everyone, until it is made again. Neither is ever older than `keptS` seconds, an outage included. A late
 * answer is kept for the next making of the page. `revalidate`: as pageReader. Given to the function returned, `now`:
 * what is kept is used without waiting for the API; `keptS`: another limit than the usual; `onAt(at, fallback)`:
 * the original read time, even on a fresh cache hit, and whether the answer is a fallback.
 *
 * `says(body)`, for an address that does not always tell what the page asks of it: whether this answer does. The last one
 * that did is kept, whatever comes after it. Given to the function returned, `sure`: only such an answer, else undefined.
 */
export function readBeside(
  fetchJson,
  path,
  {
    waitMs,
    bareMs = waitMs,
    budgetMs,
    keptS: usual,
    revalidate,
    says,
    onHeaders,
  },
) {
  let got,
    readAt,
    written,
    fallback = false;
  const read = fetchJson(path, {
    signal: AbortSignal.timeout(budgetMs),
    last: true,
    ...(revalidate && { revalidate }),
    ...(says && { says }),
    ...(onHeaders && { onHeaders }),
    onKept: (at, expired = true) => {
      readAt = at;
      fallback = expired;
    },
    onWrite: (write) => {
      written = write;
    },
  }).then(
    (body) => {
      got = { body: body ?? null, at: readAt, fallback };
    },
    () => {},
  );
  const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const late = delay(waitMs);
  const tooLate = delay(bareMs);
  return async ({ now = false, keptS = usual, onAt, sure = false } = {}) => {
    const tells = ({ body }) => !sure || says(body);
    const good = () =>
      got && !(Date.now() - got.at > keptS * 1000) && tells(got);
    const given = ({ body, at, fallback = true }) => {
      if (at != null) onAt?.(at, fallback);
      return body;
    };
    if (!now) await Promise.race([read, late]);
    if (good()) return given(got);
    let last = await fetchJson.kept?.(path, keptS);
    if (last && !tells(last)) last = undefined;
    if (last === undefined) await Promise.race([read, tooLate]);
    if (good()) return given(got);
    finishAfterPage(read.then(() => written));
    return last && given(last);
  };
}

/** Outside Next (the tests), nothing is kept. */
const nextKeep = (read, key, options) =>
  process.env.NEXT_RUNTIME ? unstable_cache(read, key, options) : read;

// The store's own hash has 32 bits: two addresses would share an answer now and then.
const keyHashFunction = (key) => createHash("sha256").update(key).digest("hex");
/** The hosting's store itself, where `unstable_cache` keeps its answers too; on a computer, the server's memory. */
const hostStore = {
  get: async (key) =>
    process.env.NEXT_RUNTIME ? getCache({ keyHashFunction }).get(key) : null,
  set: async (key, answer, options) =>
    process.env.NEXT_RUNTIME &&
    getCache({ keyHashFunction }).set(key, answer, options),
};
// No page takes an older answer (SEASON_READ in directory-bootstrap.js).
const LAST_S = 24 * 3600;

/**
 * Whether the site in service has made `page` (its name, one per language) before: it is then made again behind the one
 * it serves, and nobody waits for it. A site just published starts without its pages, and somebody does. False where
 * the hosting does not say which publication this is.
 */
export async function madeBefore(
  page,
  { site = process.env.VERCEL_DEPLOYMENT_ID, keep = nextKeep } = {},
) {
  if (!page || !site) return false;
  let first = false;
  await keep(
    named(async () => (first = true)),
    ["made-1", site, page],
    { revalidate: false },
  )().catch(() => (first = true));
  return !first;
}

/**
 * A page's reader: `(path, { revalidate, signal, onHeaders, onKept, last })` gives the answer's body, or null on a 404.
 * Another refusal, or a failure with nothing kept, throws.
 *
 * `onHeaders(headers, at)`: the original headers and the time they were fetched. `onKept(at, expired)`: on ordinary
 * pages only for expired answers. With `last`, even fresh answers need their original time for display limits.
 *
 * `onWrite(write)`: with `last`, the writing of a new answer: one that comes after the page is sent is waited for there.
 * `says(body)`: with `last`, as readBeside.
 *
 * `kept(path, maxAge)`: the `{ body, at }` of the last answer of a read with `last`, `maxAge` seconds old at most,
 * without asking the API; undefined without one.
 */
export function pageReader({
  origin,
  headers,
  budgetMs,
  revalidate: usual,
  keep = nextKeep,
  store = hostStore,
}) {
  // The key holds the format of what `ask` gives (another list of fields, another number) and the address, never the
  // server's own key to the API.
  const keyOf = (url) => ["page-1", url];
  // `unstable_cache` never gives an old answer without waiting for its renewal, and a second copy made for that was
  // written, and billed, as often as the first. These answers are kept once, in the store itself (KP-13, KP-14).
  const lastOf = (url) => `page-last-2 ${url}`;
  const lastAnswer = (url) => store.get(lastOf(url)).catch(() => null);
  async function askOrLast(url, init, revalidate, onWrite, says = () => true) {
    const last = await lastAnswer(url);
    const told = last && says(last.body);
    if (told && Date.now() - last.at <= revalidate * 1000) return last;
    try {
      const answer = await ask(url, init);
      if (told && !says(answer.body)) return answer;
      const write = store
        .set(lastOf(url), answer, { ttl: LAST_S })
        .catch(() => null);
      finishAfterPage(write);
      onWrite?.(write);
      return answer;
    } catch (error) {
      if (last) return last;
      throw error;
    }
  }
  async function read(
    path,
    { revalidate = usual, signal, onHeaders, onKept, last, onWrite, says } = {},
  ) {
    const init = {
      headers: { Accept: "application/json", ...headers() },
      signal: signal || AbortSignal.timeout(budgetMs),
    };
    const url = origin + path;
    const answer = last
      ? await askOrLast(url, init, revalidate, onWrite, says)
      : await keep(
          named(() => ask(url, init)),
          keyOf(url),
          { revalidate },
        )();
    const expired = Date.now() - answer.at > revalidate * 1000;
    if (last || expired) onKept?.(answer.at, expired);
    if (answer.status === 404) return null;
    if (answer.status >= 300)
      throw new Error(`Initial data refused (${answer.status})`);
    onHeaders?.(
      new Headers(
        ["date", "age"].flatMap((name) =>
          answer[name] == null ? [] : [[name, answer[name]]],
        ),
      ),
      answer.at,
    );
    return answer.body;
  }
  read.kept = async (path, maxAge) => {
    const answer = await lastAnswer(origin + path);
    if (answer?.status >= 300 && answer.status !== 404) return undefined;
    return answer && Date.now() - answer.at <= maxAge * 1000
      ? { body: answer.body, at: answer.at }
      : undefined;
  };
  return read;
}

/** Count the upstream response age from the original fetch, also on cache hits. */
export function responseTime(headers, at, now) {
  const date = Date.parse(headers.get("date"));
  const age = Number(headers.get("age")) * 1000;
  return Math.min(
    now,
    Number.isFinite(date) ? date : at,
    at - (Number.isFinite(age) && age > 0 ? age : 0),
  );
}

/**
 * The same reader for one page made at `now`, and that page's own time: `now`, or when the oldest kept answer it was
 * given was read. The browser counts the age of what it was sent from there, and reads it again at once.
 * A resource with its own deadline can also take the oldest timestamp via onReadAt.
 * Count an upstream cache's Age from the original fetch, even on a hit in Next.
 */
export function pageReads(fetchJson, now) {
  let madeAt = now;
  return {
    read(path, { onReadAt, onHeaders, ...options } = {}) {
      return fetchJson(path, {
        ...options,
        onKept(at) {
          madeAt = Math.min(madeAt, at);
          onReadAt?.(at);
        },
        onHeaders: !onReadAt
          ? onHeaders
          : (headers, at = now) => {
              onReadAt(responseTime(headers, at, now));
              onHeaders?.(headers, at);
            },
      });
    },
    madeAt: () => madeAt,
  };
}
