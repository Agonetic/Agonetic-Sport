import { publicApiFetch, wasPublicApiThrottle } from "./public-api-fetch.js";
import { apiUrl } from "../data-url.js";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useSyncExternalStore,
} from "react";
import { isExplicitPublication } from "./publication-change.js";
import { createResourceCache } from "./resource-cache.js";
import { useResourceBootstrap } from "./resource-bootstrap.js";
import {
  compactCatalogueSeedKey,
  resolveBootstrapResource,
} from "./bootstrap-manifest.js";
const cache = createResourceCache();
const unavailable = Object.freeze({ loading: true });
const COMPACT_COHORT_LIMIT = 4;
/**
 * How long (ms) a component's failed read stands for the components mounted after it. A block kept back while its
 * read runs is mounted by the read's end, and asks for the same read: after a failure, each asked again at once,
 * which took the block away, and so on, some forty times a second (FAILURE_MODES.md § 95).
 */
const FAILURE_STANDS_MS = 2000;
export async function json(url, options) {
  const response = await publicApiFetch(apiUrl(url), options);
  if (!response.ok) {
    const error = new Error(`Données indisponibles (HTTP ${response.status})`);
    error.status = response.status;
    error.throttled = wasPublicApiThrottle(response);
    throw error;
  }
  return response.json();
}
/** Whether the page's HTML is too old to stand for this read's answer (`resourceUntil`, server/shown-until.js). */
const outOfDate = (bootstrap, key) =>
  Date.now() > (bootstrap?.resourceUntil?.[key] ?? Infinity);
/** Seeds a request's SSR bootstrap map into the shared client resource cache. */
export function seedBootstrapResources(bootstrap) {
  if (!bootstrap?.resources) return;
  const updatedAt = bootstrap.createdAt || Date.now();
  for (const [key, value] of Object.entries(bootstrap.resources)) {
    if (value === undefined || outOfDate(bootstrap, key)) continue;
    cache.seed(key, value, {
      updatedAt: bootstrap.resourceTimes?.[key] ?? updatedAt,
    });
  }
  const catKey = compactCatalogueSeedKey(bootstrap.compactCatalogueSeed);
  if (catKey && !Object.hasOwn(bootstrap.resources, catKey)) {
    const derived = resolveBootstrapResource(bootstrap, catKey);
    if (derived !== undefined) cache.seed(catKey, derived, { updatedAt });
  }
}
/** When a resource's value was made: its answer's time, or the page's own for a value its HTML brought. */
export function resourceTime(key) {
  return cache.updatedAt(key);
}
/** Returns an already-resolved resource without initiating a request. */
export function cachedResource(key) {
  return cache.value(key);
}
/** Replaces a cached resource entry in-place and notifies mounted subscribers (e.g. live -> core handoff). */
export function updateResource(key, value) {
  cache.seed(key, value, { updatedAt: Date.now(), force: true });
}
/** Starts (or reuses) a resource outside a component, e.g. a background load. `keepError` (ms): its failure stands
 *  for the components that ask within that time (resource-cache.js). */
export function primeResource(key, loader, { keepError = 0 } = {}) {
  return cache.load(key, loader, { retain: true, keepError });
}
/**
 * Like `primeResource`, but binds the prefetch's ownership to `signal`: when `signal` aborts
 * (e.g. hover leave or scheduler stop), only this prefetch's subscription is released so the
 * cache aborts the in-flight read ONLY if no mounted consumer holds it, while preserving any
 * shared read a destination page already subscribed to.
 */
export function primeHeldResource(key, loader, { signal, keepError = 0 } = {}) {
  if (!signal) return primeResource(key, loader, { keepError });
  if (signal.aborted) return Promise.resolve();
  const release = cache.subscribe(key, () => {});
  const onAbort = () => release();
  signal.addEventListener("abort", onAbort, { once: true });
  return cache.load(key, loader, { retain: false, keepError }).finally(() => {
    signal.removeEventListener("abort", onAbort);
    release();
  });
}
/** Holds a resource for its caller (a page's navigation) until the returned release: a read nobody else holds is
 *  then cancelled (the cache's last leaver), one a component holds goes on. `keepError`: as primeResource. */
export function holdResource(key, loader, { keepError = 0 } = {}) {
  const release = cache.subscribe(key, () => {});
  cache.load(key, loader, { keepError }).catch(() => {});
  return release;
}
const onScreen = new Set();
/**
 * Takes for old the resources whose key passes `test`, however recent: those on screen are read again and keep their value
 * meanwhile, the others are forgotten.
 */
export function rereadResources(test) {
  // An evicted body can still have a timestamp in a mounted row.
  for (const key of cache.trackedKeys())
    if (!cache.peek(key) && test(key)) cache.forget(key);
  for (const key of [...cache.keys()]) if (test(key)) cache.forget(key);
  for (const reread of [...onScreen]) reread(test);
}
const answered = Object.freeze({ loading: false });
/**
 * The state of a shared read that another hook asks for: `loading` until it has a first value or an error.
 * For a component that must know whether an answer is in when the read's own hook only gives its value
 * (services/match-reserve.js). It never asks itself: a read nobody asks stays `loading`.
 */
export function useResourceState(key) {
  const bootstrap = useResourceBootstrap();
  // As useResource: the server and the hydration only see this request's bootstrap.
  const seeded = resolveBootstrapResource(bootstrap, key) !== undefined;
  const subscribe = useCallback(
    (listener) => cache.subscribe(key, listener),
    [key],
  );
  const fallback = seeded ? answered : unavailable;
  const snapshot = useCallback(() => {
    const state = cache.peek(key);
    return state && !state.loading ? state : fallback;
  }, [key, fallback]);
  return useSyncExternalStore(subscribe, snapshot, () => fallback);
}
/**
 * One key's read, as useResource hands it out. Its loader is the one the last committed render gave for that key: an
 * old subscription or callback must never store the next route's response under its previous key.
 *
 * A class, not functions written in useResource: the functions of one call share all that any of them uses, and a
 * loader holds the whole render of the component it was written in, its data included. Each `retry` held the render
 * it was born in, which held the reads before it, and so on: a page left open kept every publication's data
 * (tests/page-left-open.test.mjs). A helper function would not do: the build writes it back in its caller.
 */
class ResourceRead {
  constructor(key, loader, enabled) {
    this.key = key;
    this.loader = loader;
    this.enabled = enabled;
    this.revalidate = this.revalidate.bind(this);
    this.retry = this.retry.bind(this);
  }
  load(options) {
    // Capture the function before the cache schedules its Promise microtask.
    return cache.load(this.key, this.loader, {
      ...options,
      keepError: FAILURE_STANDS_MS,
    });
  }
  revalidate() {
    if (!this.enabled) return Promise.resolve(undefined);
    return this.load({ force: true });
  }
  retry() {
    return this.revalidate().catch(() => {});
  }
}
function useRead(key, loader, enabled, stamp) {
  const bootstrap = useResourceBootstrap();
  const read = useMemo(
    () => new ResourceRead(key, loader, enabled),
    [key, enabled],
  );
  // Only committed renders may replace a key's loader.
  useEffect(() => {
    read.loader = loader;
  }, [read, loader]);
  const store = useMemo(() => {
    const seededValue = resolveBootstrapResource(bootstrap, key);
    const updatedAt = bootstrap?.resourceTimes?.[key] ?? bootstrap?.createdAt;
    const seeded =
      seededValue !== undefined
        ? {
            key,
            value: seededValue,
            loading: false,
            refreshing: false,
          }
        : null;
    // Hydrated as its HTML was made, then as if the page had brought nothing.
    const kept = seeded && !outOfDate(bootstrap, key);
    let committed = false;
    return {
      getSnapshot() {
        if (!enabled) return unavailable;
        // Before commit, a request-specific seed may supply an absent/older
        // cache entry. Once subscribed, the cache owns pending/error states as
        // well as values; a seed must never hide a live refresh or publication.
        if (committed) return cache.peek(key) || unavailable;
        return kept
          ? cache.peekSince(key, updatedAt) || seeded
          : cache.peek(key) || unavailable;
      },
      // SSR/hydration must only see this request's bootstrap, never a value
      // retained by another server request. Both fallbacks are stable objects.
      getServerSnapshot: () => (enabled ? seeded || unavailable : unavailable),
      subscribe(listener) {
        if (!enabled) return () => {};
        if (kept) cache.seed(key, seeded.value, { updatedAt });
        if (key.startsWith("compact-cohort:")) {
          const others = [...cache.keys()].filter(
            (old) => old.startsWith("compact-cohort:") && old !== key,
          );
          while (others.length >= COMPACT_COHORT_LIMIT) {
            cache.forget(others.shift());
          }
        }
        committed = true;
        // The cache's immediate replay is kept. React compares its stable
        // snapshot with the one already rendered, so a warm subscription does
        // not schedule a second identical render.
        return cache.subscribe(key, listener);
      },
    };
  }, [key, enabled, bootstrap]);
  const result = useSyncExternalStore(
    store.subscribe,
    store.getSnapshot,
    store.getServerSnapshot,
  );
  const { retry, revalidate } = read;
  useEffect(() => {
    if (!enabled) return;
    let reconnect;
    const refreshIfStale = (event) => {
      // A hidden tab waits for visibility. Remember only the failed snapshot,
      // so a later failure cannot use an earlier connection event.
      if (event?.type === "online") {
        const state = cache.peek(key);
        reconnect = state?.error ? state : undefined;
      }
      if (document.visibilityState === "hidden") return;
      if (stamp && cache.stillFresh(stamp)) return;
      read.load(reconnect && { reconnect }).catch(() => {});
      reconnect = undefined;
    };
    const reread = (test) => {
      if (test(key)) void retry();
    };
    refreshIfStale();
    onScreen.add(reread);
    window.addEventListener("focus", refreshIfStale);
    // What failed while the browser was offline comes back with the connection, without a tap.
    window.addEventListener("online", refreshIfStale);
    document.addEventListener("visibilitychange", refreshIfStale);
    return () => {
      onScreen.delete(reread);
      window.removeEventListener("focus", refreshIfStale);
      window.removeEventListener("online", refreshIfStale);
      document.removeEventListener("visibilitychange", refreshIfStale);
    };
  }, [key, enabled, retry, stamp]);
  return {
    ...result,
    retry,
    revalidate,
  };
}
/**
 * A followed row keeps the last answer it displayed. While mounted, its own
 * successful read can still be fresh after the shared cache evicts the body.
 * The row continues to receive replacements, forced reads and focus events.
 */
export function useRowResource(key, loader, enabled, revision, owner) {
  const stamp = useMemo(
    () => (revision == null ? null : { updatedAt: -Infinity, seen: false }),
    [key, revision, owner],
  );
  const track = stamp && (enabled || stamp.seen);
  useEffect(() => {
    if (track) return cache.track(key, stamp);
  }, [key, stamp, track]);
  // Once settled, keep the row settled during a later refresh. Otherwise
  // focusing an expired row would cancel and restart its two other reads.
  const reused = useMemo(
    () => Boolean(enabled && stamp && cache.stillFresh(stamp)),
    [enabled, stamp],
  );
  const { value, error } = useRead(key, loader, enabled, stamp);
  // A replacement may arrive as a row leaves the screen. Only reuse the
  // answer the row committed at its own original time. The shared cache
  // alone decides when to repeat a missing answer (404, mapped to null).
  useEffect(() => {
    if (stamp && value != null && cache.peek(key)?.value === value)
      stamp.seen = stamp.updatedAt === cache.updatedAt(key);
  });
  return { value, error, reused };
}
/** A newer publication's read that failed is asked again after this, as the season's rows (FootballContext.jsx). */
const AGAIN_MS = 60_000;
/**
 * A shared read. `publication`: the one its key names, if it names one. What the publication before gave then stays on
 * screen until the newer answer is there, as useCompactRead does: one comes every five minutes while matches are collected
 * and seldom changes what a page shows, whose blocks went grey, then came back the same. Another player, season or
 * competition is a different `subject` (the tuple of fields other than the publication). So is a publication the link asks
 * for (`?v=`): its own answer or none. `whileOff`: what is shown stays too while `enabled` is false, for a block that asks
 * once it is near the screen. docs/audits/2026-12-27/FAILURE_MODES_PLAYER_KEPT.md
 */
export function useResource(
  key,
  loader,
  enabled = true,
  { publication = "", subject, whileOff = false } = {},
) {
  const read = useRead(key, loader, enabled);
  // The generation may occur in an actor id, a season, or an encoded query
  // value. Never derive identity by removing text from the cache key.
  const pinned = isExplicitPublication(publication);
  const identity =
    publication && subject && !pinned ? JSON.stringify(subject) : null;
  const shown = useRef(null);
  const has = enabled && read.value !== undefined;
  useEffect(() => {
    if (!identity) shown.current = null;
    else if (has) shown.current = { identity, value: read.value };
  }, [has, read.value, identity]);
  const kept =
    Boolean(identity) &&
    (enabled || whileOff) &&
    !has &&
    shown.current?.identity === identity;
  const failed = Boolean(kept && read.error);
  const { retry } = read;
  useEffect(() => {
    if (!failed) return undefined;
    const timer = setTimeout(retry, AGAIN_MS);
    return () => clearTimeout(timer);
  }, [failed, retry]);
  if (!kept) return read;
  return {
    ...read,
    value: shown.current.value,
    loading: false,
    refreshing: enabled && read.loading,
    refreshError: read.error,
    error: undefined,
  };
}
export function download(name, body, type = "application/json") {
  const url = URL.createObjectURL(new Blob([body], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
