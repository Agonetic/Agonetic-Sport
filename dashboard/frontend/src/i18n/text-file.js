import { DEFAULT_LANGUAGE, normalizeLanguage } from "./config.js";

/**
 * The address of a language's text file (public/i18n), with the version of the texts (next.config.mjs). Without it a
 * browser that kept an older copy shows the names of the texts added since (« scout.gap ») instead of the texts.
 */
export function textFile(folder, code) {
  const version = process.env.NEXT_PUBLIC_TEXTS_VERSION;
  return `/i18n/${folder}/${code}.json${version ? `?v=${version}` : ""}`;
}

const language = (lang) => normalizeLanguage(lang) || DEFAULT_LANGUAGE;

// Instances share the rules, never the dictionaries, pending reads or subscriptions.
export function packRegistry(request, canRead) {
  const cache = new Map(),
    pending = new Map(),
    listeners = new Set();
  // Only details is read ahead. Its dictionary can be available before a consumer is active.
  const untold = new Set();
  let active = false;

  function subscribe(listener) {
    listeners.add(listener);
    return () => listeners.delete(listener);
  }

  function notify() {
    untold.clear();
    for (const listener of listeners) {
      try {
        listener();
      } catch {}
    }
  }

  function mark() {
    active = true;
  }

  function seed(lang, data, { silent = false } = {}) {
    const code = language(lang);
    if (!data || typeof data !== "object") return;
    active = true;
    if (cache.get(code) === data) return;
    cache.set(code, data);
    if (!silent) notify();
  }
  const register = (data, options = {}) =>
    seed(DEFAULT_LANGUAGE, data, options);
  const fallback = () => cache.get(DEFAULT_LANGUAGE) || {};

  function read(code) {
    if (pending.has(code)) return pending.get(code);
    const promise = Promise.resolve(request(code))
      .then((data) => {
        if (!data || typeof data !== "object") return fallback();
        if (code === DEFAULT_LANGUAGE) register(data);
        else {
          cache.set(code, data);
          if (!untold.has(code)) notify();
        }
        return data;
      })
      .catch(fallback)
      .finally(() => {
        pending.delete(code);
      });
    pending.set(code, promise);
    return promise;
  }

  // In Node, the details reader must see only the fallback, even if a browser read is pending.
  async function readInBrowser(code) {
    if (!canRead()) return fallback();
    return read(code);
  }

  async function load(lang) {
    const code = language(lang);
    active = true;
    if (cache.has(code)) {
      if (untold.has(code)) notify();
      return cache.get(code);
    }
    untold.delete(code);
    return canRead ? readInBrowser(code) : read(code);
  }

  function readAhead(lang) {
    const code = language(lang);
    if (code === DEFAULT_LANGUAGE || cache.has(code) || pending.has(code))
      return;
    untold.add(code);
    void readInBrowser(code);
  }

  return {
    subscribe,
    notify,
    mark,
    register,
    seed,
    load,
    readAhead,
    has: () => active || cache.size > 0,
    get: (lang) => cache.get(language(lang)) || null,
  };
}
