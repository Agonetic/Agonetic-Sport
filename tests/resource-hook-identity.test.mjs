import test from "node:test";
import assert from "node:assert/strict";
import { createResourceCache } from "../dashboard/frontend/src/services/resource-cache.js";
import { loadHook } from "./support/compile.mjs";

const flush = () => new Promise((resolve) => setImmediate(resolve));

// Render and commit are separate so the tests can reproduce a route change
// before a queued loader runs, including a render that never commits.
async function withResourceHook(run, bootstrap = null) {
  const previousWindow = globalThis.window,
    previousDocument = globalThis.document,
    slots = [];
  let cursor = 0,
    pending = [],
    cache;
  const equal = (left, right) =>
    left?.length === right?.length &&
    left.every((value, index) => Object.is(value, right[index]));
  globalThis.window = {
    addEventListener() {},
    removeEventListener() {},
  };
  globalThis.document = {
    visibilityState: "visible",
    addEventListener() {},
    removeEventListener() {},
  };
  try {
    const stubs = {
      react: {
        useState(initial) {
          const index = cursor++,
            slot = (slots[index] ||= { value: initial });
          return [slot.value, (value) => (slot.value = value)];
        },
        useRef(initial) {
          const index = cursor++;
          return (slots[index] ||= { current: initial });
        },
        useEffect(effect, deps) {
          const index = cursor++;
          if (!equal(slots[index]?.deps, deps))
            pending.push({ index, effect, deps });
        },
        useCallback(callback, deps) {
          const index = cursor++;
          if (equal(slots[index]?.deps, deps)) return slots[index].callback;
          pending.push({ index, callback, deps });
          return callback;
        },
        useMemo(factory, deps) {
          const index = cursor++;
          if (equal(slots[index]?.deps, deps)) return slots[index].value;
          const value = factory();
          pending.push({ index, value, deps });
          return value;
        },
        useSyncExternalStore(subscribe, getSnapshot) {
          const index = cursor++;
          if (!equal(slots[index]?.deps, [subscribe]))
            pending.push({
              index,
              deps: [subscribe],
              effect: () => subscribe(() => {}),
            });
          // Identity tests explicitly render and commit. Actual React store
          // consistency checks/render counts live in the ReactDOM suite.
          return getSnapshot();
        },
      },
      "../data-url.js": { apiUrl: (url) => url },
      "./public-api-fetch.js":
        await import("../dashboard/frontend/src/services/public-api-fetch.js"),
      "./resource-bootstrap.js": { useResourceBootstrap: () => bootstrap },
      "./resource-cache.js": {
        createResourceCache: (options) =>
          (cache = createResourceCache(options)),
      },
      "./bootstrap-manifest.js":
        await import("../dashboard/frontend/src/services/bootstrap-manifest.js"),
      "./publication-change.js":
        await import("../dashboard/frontend/src/services/publication-change.js"),
    };
    const hook = await loadHook("services/resources.js", stubs);
    await run({
      cache,
      render(key, loader) {
        cursor = 0;
        pending = [];
        return hook.useResource(key, loader);
      },
      commit() {
        for (const change of pending) slots[change.index]?.cleanup?.();
        for (const change of pending) {
          slots[change.index] = {
            ...change,
            cleanup: change.effect?.(),
          };
        }
        pending = [];
      },
    });
  } finally {
    for (const slot of slots) slot?.cleanup?.();
    await flush();
    globalThis.window = previousWindow;
    globalThis.document = previousDocument;
  }
}

test("a route change cannot store its response under the previous shared key", async () => {
  await withResourceHook(async ({ cache, render, commit }) => {
    const requested = [],
      loader = (key) => () => {
        requested.push(key);
        return key;
      };
    render("A", loader("A"));
    commit();
    // Another mounted consumer still needs A while this component moves to B.
    const unsubscribeOther = cache.subscribe("A", () => {});
    render("B", loader("B"));
    commit();
    await flush();
    assert.deepEqual(requested, ["A", "B"]);
    assert.equal(cache.peek("A").value, "A");
    assert.equal(cache.peek("B").value, "B");
    unsubscribeOther();
  });
});

test("uncommitted renders cannot replace a committed key's refresh loader", async () => {
  await withResourceHook(async ({ cache, render, commit }) => {
    const first = render("A", () => "A1");
    commit();
    await flush();
    const latest = render("A", () => "A2");
    commit();
    assert.equal(latest.revalidate, first.revalidate);
    render("B", () => "B"); // This speculative route never commits.
    await first.revalidate();
    assert.equal(cache.peek("A").value, "A2");
    assert.equal(cache.peek("B"), undefined);
  });
});

test("a retained callback keeps its key after a different route commits", async () => {
  await withResourceHook(async ({ cache, render, commit }) => {
    const previous = render("A", () => "A");
    commit();
    await flush();
    const unsubscribeOther = cache.subscribe("A", () => {});
    render("B", () => "B");
    commit();
    await previous.revalidate();
    await flush();
    assert.equal(cache.peek("A").value, "A");
    assert.equal(cache.peek("B").value, "B");
    unsubscribeOther();
  });
});

test("request bootstrap renders without mutating cache until commit", async () => {
  const bootstrap = {
    createdAt: Date.now(),
    resources: { home: { marker: "SSR" } },
  };
  await withResourceHook(async ({ cache, render, commit }) => {
    let calls = 0;
    const result = render("home", () => {
      calls++;
      return { marker: "network" };
    });
    assert.deepEqual(result.value, { marker: "SSR" });
    assert.equal(cache.peek("home"), undefined);
    commit();
    await flush();
    assert.deepEqual(cache.peek("home").value, { marker: "SSR" });
    assert.equal(calls, 0);
  }, bootstrap);
});
