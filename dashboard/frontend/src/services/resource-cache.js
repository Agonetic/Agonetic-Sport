function lostConnection(error) {
  return (
    error instanceof TypeError && error.final === true && error.status == null
  );
}

/** Keep an exhausted connection cut visible to the online listener, even for optional data. */
export function optionalData(error, fallback = null) {
  if (lostConnection(error) || error?.name === "AbortError") throw error;
  return fallback;
}

/** A missing response is expected on these reads. Keep every other rejection. */
export const nullOn404Message = (error) =>
  /\bHTTP 404\b/.test(error?.message || "") ? null : Promise.reject(error);

export const nullOn404 = (error) =>
  error?.status === 404 ? null : nullOn404Message(error);

/** Shared, bounded client reads. A failed refresh never discards a valid value. */
export function createResourceCache({
  maxAge = 5 * 60_000,
  maxEntries = 96,
  now = Date.now,
} = {}) {
  const entries = new Map();
  // Passive observers may outlive eviction but must never pin a response.
  const observers = new Map();
  function entry(key) {
    let item = entries.get(key);
    if (!item) {
      item = {
        snapshot: { key, loading: true, refreshing: false },
        hasValue: false,
        updatedAt: -Infinity,
        listeners: new Set(),
        pending: null,
        controller: null,
        retained: false,
        failure: null,
      };
      entries.set(key, item);
    }
    return item;
  }
  function publish(item, snapshot) {
    observers.get(snapshot.key)?.update(snapshot, item.updatedAt);
    item.snapshot = snapshot;
    for (const listener of item.listeners) listener(snapshot);
  }
  function trim() {
    for (const [key, item] of entries) {
      if (entries.size <= maxEntries) break;
      if (!item.pending && !item.listeners.size) entries.delete(key);
    }
  }
  // A phone clock correction must not extend an answer or a failed read's hold.
  function recent(at, lifetime) {
    const age = now() - at;
    return age >= 0 && age < lifetime;
  }
  function fresh(item, age) {
    return item.hasValue && recent(item.updatedAt, age);
  }
  // keepError (ms): a failure of this read, the entry holding no value, stands for the non-forced loads that follow
  // within that time, as their own read's would (a read started before its readers mount: FAILURE_MODES_OPTIMISATIONS.md
  // GH129-h). Without it, as always, the next load reads again.
  function load(
    key,
    loader,
    {
      force = false,
      age = maxAge,
      retain = false,
      keepError = 0,
      reconnect,
    } = {},
  ) {
    const item = entry(key);
    // Revalidation is also coalesced: focus, a timer and several components
    // asking for one resource share the same network request.
    if (item.pending) {
      item.retained ||= retain;
      return item.pending;
    }
    if (!force && fresh(item, age)) return Promise.resolve(item.snapshot.value);
    // An online event can retry only the cut read it saw. If that retry also
    // fails, even another online event must respect the hold (§ 95, LC-13).
    const reconnecting = reconnect === item.snapshot;
    if (
      !force &&
      item.failure &&
      recent(item.failure.at, item.failure.keepError) &&
      !(reconnecting && item.failure.retryOnline)
    )
      return Promise.reject(item.failure.error);
    item.failure = null;
    const controller = new AbortController();
    item.controller = controller;
    item.retained = retain;
    let pending;
    pending = Promise.resolve()
      .then(() => loader({ signal: controller.signal, force }))
      .then(
        (value) => {
          if (item.pending === pending && entries.get(key) === item) {
            item.pending = null;
            item.controller = null;
            item.hasValue = true;
            item.updatedAt = now();
            entries.delete(key);
            entries.set(key, item);
            publish(item, { key, value, loading: false, refreshing: false });
            trim();
          }
          return value;
        },
        (error) => {
          if (item.pending === pending && entries.get(key) === item) {
            item.pending = null;
            item.controller = null;
            if (keepError > 0 && !item.hasValue && error?.name !== "AbortError")
              item.failure = {
                error,
                at: now(),
                keepError,
                retryOnline: !reconnecting && lostConnection(error),
              };
            publish(item, {
              key,
              ...(item.hasValue ? { value: item.snapshot.value } : {}),
              loading: false,
              refreshing: false,
              ...(error?.name === "AbortError"
                ? {}
                : {
                    errorStatus: error?.status,
                    [item.hasValue ? "refreshError" : "error"]:
                      error?.message || String(error),
                  }),
            });
            trim();
          }
          throw error;
        },
      );
    item.pending = pending;
    publish(item, {
      key,
      ...(item.hasValue ? { value: item.snapshot.value } : {}),
      loading: !item.hasValue,
      refreshing: item.hasValue,
    });
    return pending;
  }
  const cache = {
    seed(
      key,
      value,
      { updatedAt = now(), force = false, supersede = false } = {},
    ) {
      const item = entry(key);
      // A navigation already in flight owns its result; hydration cannot replace it unless forced.
      if (
        !force &&
        (item.pending || (item.hasValue && item.updatedAt >= updatedAt))
      )
        return;
      // Earlier readers can still receive their answer, but it no longer owns this entry.
      if (supersede) {
        item.pending = null;
        item.controller = null;
        item.failure = null;
      }
      item.hasValue = true;
      item.updatedAt = Math.max(updatedAt, item.updatedAt);
      publish(item, { key, value, loading: false, refreshing: false });
      trim();
    },
    load,
    observers,
    recent,
    pending: (key) => entries.get(key)?.pending,
    peek: (key) => entries.get(key)?.snapshot,
    updatedAt: (key) => entries.get(key)?.updatedAt ?? -Infinity,
    peekSince(key, since) {
      const item = entries.get(key);
      return item?.hasValue && item.updatedAt >= since && fresh(item, maxAge)
        ? item.snapshot
        : undefined;
    },
    value: (key, { age = maxAge } = {}) => {
      const item = entries.get(key);
      return item && fresh(item, age) ? item.snapshot.value : undefined;
    },
    subscribe(key, listener) {
      const item = entry(key);
      item.listeners.add(listener);
      listener(item.snapshot);
      return () => {
        item.listeners.delete(listener);
        // Allow a React strict-mode remount to re-subscribe before cancelling.
        queueMicrotask(() => {
          if (!item.listeners.size && item.pending && !item.retained) {
            const controller = item.controller;
            item.pending = null;
            item.controller = null;
            publish(item, {
              key,
              ...(item.hasValue ? { value: item.snapshot.value } : {}),
              loading: !item.hasValue,
              refreshing: false,
            });
            controller?.abort();
            trim();
          }
        });
        trim();
      };
    },
    // Only unobserved entries may be evicted. A second component may still
    // depend on a shared request even when its first subscriber has left.
    forget(key) {
      observers.get(key)?.update();
      const item = entries.get(key);
      if (!item || item.listeners.size) return false;
      entries.delete(key);
      item.controller?.abort();
      return true;
    },
    keys: () => entries.keys(),
    size: () => entries.size,
  };
  // Non-React consumers follow the same cancellation rule as mounted hooks:
  // one caller leaving must not abort a shared request another still needs.
  cache.read = (key, loader, { signal, age = maxAge } = {}) => {
    signal?.throwIfAborted();
    const unsubscribe = cache.subscribe(key, () => {});
    return new Promise((resolve, reject) => {
      let finished = false;
      const complete = (settle, value) => {
        if (finished) return;
        finished = true;
        signal?.removeEventListener("abort", abort);
        unsubscribe();
        settle(value);
      };
      const abort = () =>
        complete(
          reject,
          signal.reason || new DOMException("Aborted", "AbortError"),
        );
      signal?.addEventListener("abort", abort, { once: true });
      cache.load(key, loader, { age }).then(
        (value) => complete(resolve, value),
        (error) => complete(reject, error),
      );
    });
  };
  return cache;
}
