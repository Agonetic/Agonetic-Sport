// Ultra-lightweight client registry for on-demand detail translations (#340 / VI-187).
// Zero static import of details-fr.js or details-client.js so root/home/directory JS bundles stay lean.
import { DEFAULT_LANGUAGE, interpolate, textOf } from "./config.js";
import { packRegistry, textFile } from "./text-file.js";

export const {
  subscribe: subscribeDetails,
  has: hasDetailsConsumer,
  notify: notifyDetailsListeners,
  register: registerFallbackDetails,
  get: getCachedDetails,
  seed: seedDetails,
  load: loadDetails,
  readAhead: readDetailsAhead,
} = packRegistry(
  (code) =>
    fetch(textFile("details", code), { credentials: "same-origin" }).then(
      (res) => (res.ok ? res.json() : null),
    ),
  () => typeof fetch === "function" && typeof window !== "undefined",
);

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

export function translateDetailFrom(details, key, vars) {
  const raw =
    textOf(details, key) ??
    textOf(getCachedDetails(DEFAULT_LANGUAGE), key) ??
    key;
  if (!vars || typeof raw !== "string") return raw;
  return interpolate(raw, vars);
}
