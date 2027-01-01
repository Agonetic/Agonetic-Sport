// Ultra-lightweight client registry for on-demand detail translations (#340 / VI-187).
// Zero static import of details-fr.js or details-client.js so root/home/directory JS bundles stay lean.
import { DEFAULT_LANGUAGE, normalizeLanguage, textOf } from "./config.js";
import { textFile } from "./text-file.js";

const cache = new Map();
const inflight = new Map();
const listeners = new Set();
/** Packs read ahead (readDetailsAhead) that no page has been told of. */
const untold = new Set();
let fallbackDetails = null;
let detailsActive = false;

function notify() {
  untold.clear();
  for (const listener of listeners) {
    try {
      listener();
    } catch {}
  }
}

export function subscribeDetails(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function hasDetailsConsumer() {
  return detailsActive || fallbackDetails !== null || cache.size > 0;
}

export function notifyDetailsListeners() {
  notify();
}

/** Called synchronously at module load by details-client.js on detail chunks. */
export function registerFallbackDetails(dict, { silent = false } = {}) {
  if (!dict || typeof dict !== "object") return;
  detailsActive = true;
  if (fallbackDetails === dict) return;
  fallbackDetails = dict;
  cache.set(DEFAULT_LANGUAGE, dict);
  if (!silent) notify();
}

export function getCachedDetails(lang) {
  const code = normalizeLanguage(lang) || DEFAULT_LANGUAGE;
  if (code === DEFAULT_LANGUAGE) return fallbackDetails;
  return cache.get(code) || null;
}

export function seedDetails(lang, data, { silent = false } = {}) {
  const code = normalizeLanguage(lang) || DEFAULT_LANGUAGE;
  if (!data || typeof data !== "object") return;
  detailsActive = true;
  if (code === DEFAULT_LANGUAGE) {
    registerFallbackDetails(data, { silent });
    return;
  }
  if (cache.get(code) === data) return;
  cache.set(code, data);
  if (!silent) notify();
}

export async function loadDetails(lang) {
  const code = normalizeLanguage(lang) || DEFAULT_LANGUAGE;
  detailsActive = true;
  if (code === DEFAULT_LANGUAGE && fallbackDetails) return fallbackDetails;
  if (cache.has(code)) {
    if (untold.has(code)) notify();
    return cache.get(code);
  }
  untold.delete(code);
  return readDetails(code);
}

/** A language's texts for the page being opened, together with its code instead of after it: that page was drawn in
 *  French until they came. The page being left is not told, and does not draw itself again for them. */
export function readDetailsAhead(lang) {
  const code = normalizeLanguage(lang) || DEFAULT_LANGUAGE;
  if (code === DEFAULT_LANGUAGE || cache.has(code) || inflight.has(code))
    return;
  untold.add(code);
  void readDetails(code);
}

/** Waits before a lost pack is asked again. */
const RETRY_MS = [1_000, 3_000, 9_000, 27_000];

/** The texts of a page already drawn without them. A lost file is asked again, a few times, then when the line is back:
 *  the page stayed in French for the rest of the visit. Returns what ends it. */
export function askDetails(lang, waits = RETRY_MS) {
  let timer,
    left = [...waits],
    pending = false,
    ended = false;
  const online = () => {
    left = [...waits];
    void ask();
  };
  const ask = async () => {
    if (pending || ended) return;
    clearTimeout(timer);
    pending = true;
    await loadDetails(lang);
    pending = false;
    if (ended || getCachedDetails(lang) || !left.length) return;
    timer = setTimeout(ask, left.shift());
  };
  globalThis.window?.addEventListener?.("online", online);
  void ask();
  return () => {
    ended = true;
    clearTimeout(timer);
    globalThis.window?.removeEventListener?.("online", online);
  };
}

async function readDetails(code) {
  if (typeof fetch !== "function" || typeof window === "undefined") {
    return fallbackDetails || {};
  }
  if (inflight.has(code)) return inflight.get(code);
  const promise = fetch(textFile("details", code), {
    credentials: "same-origin",
  })
    .then((res) => (res.ok ? res.json() : null))
    .then((data) => {
      if (data && typeof data === "object") {
        if (code === DEFAULT_LANGUAGE) registerFallbackDetails(data);
        else {
          cache.set(code, data);
          if (!untold.has(code)) notify();
        }
        return data;
      }
      return fallbackDetails || {};
    })
    .catch(() => fallbackDetails || {})
    .finally(() => {
      inflight.delete(code);
    });
  inflight.set(code, promise);
  return promise;
}

export function translateDetailFrom(details, key, vars) {
  const raw = textOf(details, key) ?? textOf(fallbackDetails, key) ?? key;
  if (!vars || typeof raw !== "string") return raw;
  return raw.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, name) =>
    vars[name] === undefined || vars[name] === null
      ? match
      : String(vars[name]),
  );
}
