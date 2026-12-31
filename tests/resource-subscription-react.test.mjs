import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import v8 from "node:v8";
import vm from "node:vm";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { createResourceCache } from "../dashboard/frontend/src/services/resource-cache.js";
import { createPublicApiTransport } from "../dashboard/frontend/src/services/public-api-fetch.js";
import {
  compactCatalogueSeedKey,
  resolveBootstrapResource,
} from "../dashboard/frontend/src/services/bootstrap-manifest.js";
import { compileSource } from "./support/compile.mjs";

process.env.NODE_ENV = "development";
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const local = createRequire(path.join(root, "dashboard/package.json"));
const React = local("react");
const { renderToStaticMarkup } = local("react-dom/server");
const h = React.createElement;

function eventTarget() {
  const listeners = new Map();
  return {
    addEventListener(name, listener) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(listener);
    },
    removeEventListener(name, listener) {
      listeners.get(name)?.delete(listener);
    },
    emit(name) {
      for (const listener of [...(listeners.get(name) || [])])
        listener(new Event(name));
    },
  };
}
// A real ReactDOM root renders null: no fake hook dispatcher or scheduler.
// This host supplies only the container/document APIs needed by that empty
// output. It does not stand in for native layout, image decoding or paint.
function host() {
  const doc = {
    ...eventTarget(),
    nodeType: 9,
    activeElement: null,
    visibilityState: "visible",
  };
  const element = (name) => ({
    ...eventTarget(),
    nodeType: 1,
    nodeName: name.toUpperCase(),
    tagName: name.toUpperCase(),
    ownerDocument: doc,
    namespaceURI: "http://www.w3.org/1999/xhtml",
    style: {},
    textContent: "",
    setAttribute() {},
    removeAttribute() {},
    getRootNode: () => doc,
  });
  doc.createElement = element;
  doc.documentElement = element("html");
  doc.body = element("body");
  const view = {
    ...eventTarget(),
    document: doc,
    HTMLIFrameElement: class {},
    HTMLElement: class {},
  };
  doc.defaultView = view;
  return { doc, view, container: element("div") };
}

async function withHook(run, { strict = false } = {}) {
  const before = {
    window: globalThis.window,
    document: globalThis.document,
    act: globalThis.IS_REACT_ACT_ENVIRONMENT,
  };
  const { doc, view, container } = host();
  globalThis.window = view;
  globalThis.document = doc;
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  const { createRoot } = local("react-dom/client");
  const renderer = createRoot(container);
  const Bootstrap = React.createContext(null);
  const renders = [],
    commits = [];
  let cache,
    clock = 1000,
    mounted = true,
    committed;
  const filename = path.join(
    root,
    "dashboard/frontend/src/services/resources.js",
  );
  const code = compileSource(await fs.readFile(filename, "utf8"), filename, { jsx: false });
  const mod = { exports: {} };
  const stubs = {
    react: React,
    "../data-url.js": { apiUrl: (url) => url },
    "./public-api-fetch.js": {
      publicApiFetch: () => {
        throw Error("Unexpected HTTP");
      },
    },
    "./resource-bootstrap.js": {
      useResourceBootstrap: () => React.useContext(Bootstrap),
    },
    "./resource-cache.js": {
      createResourceCache: (options) =>
        (cache = createResourceCache({ ...options, now: () => clock })),
    },
    "./publication-change.js": { isExplicitPublication: () => false },
    "./bootstrap-manifest.js": {
      compactCatalogueSeedKey,
      resolveBootstrapResource,
    },
  };
  vm.runInThisContext(`(function(require,module,exports){${code}\n})`, {
    filename,
  })(
    (name) => {
      if (!(name in stubs)) throw Error(`Unexpected import ${name}`);
      return stubs[name];
    },
    mod,
    mod.exports,
  );
  function Probe({ resourceKey, loader, enabled = true, suspend }) {
    const value = mod.exports.useResource(resourceKey, loader, enabled);
    renders.push({ requestedKey: resourceKey, ...value });
    React.useLayoutEffect(() => {
      committed = value;
      commits.push({ requestedKey: resourceKey, ...value });
    });
    if (suspend) throw suspend;
    return null;
  }
  function Publisher({ publish }) {
    React.useLayoutEffect(() => publish?.(), [publish]);
    return null;
  }
  function tree(props, bootstrap, publish) {
    let content = h(
      Bootstrap.Provider,
      { value: bootstrap || null },
      h(
        React.Suspense,
        { fallback: null },
        h(Probe, props),
        h(Publisher, { publish }),
      ),
    );
    if (strict) content = h(React.StrictMode, null, content);
    return content;
  }
  const act = (operation) =>
    React.act(async () => {
      await operation?.();
    });
  const unmount = async () => {
    if (mounted) {
      mounted = false;
      await act(() => renderer.unmount());
    }
  };
  try {
    await run({
      cache,
      renders,
      commits,
      doc,
      view,
      act,
      get value() {
        return committed;
      },
      advance(ms) {
        clock += ms;
      },
      render(props, { bootstrap, publish } = {}) {
        return act(() => renderer.render(tree(props, bootstrap, publish)));
      },
      useResource: mod.exports.useResource,
      rereadResources: mod.exports.rereadResources,
      mount: (component) => act(() => renderer.render(h(component))),
      transition(props) {
        return act(() =>
          React.startTransition(() => renderer.render(tree(props))),
        );
      },
      server(props, bootstrap) {
        let value;
        function ServerProbe() {
          value = mod.exports.useResource(
            props.resourceKey,
            props.loader,
            props.enabled,
          );
          return null;
        }
        globalThis.window = undefined;
        globalThis.document = undefined;
        try {
          renderToStaticMarkup(
            h(Bootstrap.Provider, { value: bootstrap || null }, h(ServerProbe)),
          );
        } finally {
          globalThis.window = view;
          globalThis.document = doc;
        }
        return value;
      },
      unmount,
    });
  } finally {
    await unmount();
    globalThis.window = before.window;
    globalThis.document = before.document;
    globalThis.IS_REACT_ACT_ENVIRONMENT = before.act;
  }
}

test("React warm mount commits once from the fresh cached value", async () => {
  await withHook(async (f) => {
    const value = { marker: "warm" };
    f.cache.seed("A", value);
    await f.render({
      resourceKey: "A",
      loader: () => {
        throw Error("must not load");
      },
    });
    assert.equal(f.renders.length, 1);
    assert.equal(f.commits.length, 1);
    assert.equal(f.value.value, value);
  });
});

test("React A to B to A reads a newer unsubscribed A without an old-value commit", async () => {
  await withHook(async (f) => {
    const loader = () => {
      throw Error("must not load");
    };
    f.cache.seed("A", { marker: "A1" });
    f.cache.seed("B", { marker: "B1" });
    await f.render({ resourceKey: "A", loader });
    await f.render({ resourceKey: "B", loader });
    f.advance(1);
    f.cache.seed("A", { marker: "A2" });
    await f.render({ resourceKey: "A", loader });
    assert.deepEqual(
      f.commits.map((entry) => entry.value.marker),
      ["A1", "B1", "A2"],
    );
    assert.equal(f.renders.length, 3);
  });
});

test("publication between React render and subscription wins the consistency check", async () => {
  await withHook(async (f) => {
    f.cache.seed("A", { marker: "before" });
    await f.render(
      {
        resourceKey: "A",
        loader: () => {
          throw Error("must not load");
        },
      },
      {
        publish() {
          f.advance(1);
          f.cache.seed("A", { marker: "after" });
        },
      },
    );
    assert.equal(f.commits[0].value.marker, "before");
    assert.equal(f.value.value.marker, "after");
    assert.equal(f.cache.peek("A").value.marker, "after");
  });
});

test("React retains refresh, error and retry notifications after a warm subscription", async () => {
  await withHook(async (f) => {
    f.cache.seed("A", { marker: "before" });
    let complete, pending;
    const loader = () =>
      new Promise((resolve, reject) => {
        complete = { resolve, reject };
      });
    await f.render({ resourceKey: "A", loader });
    await f.act(() => {
      pending = f.value.revalidate();
      pending.catch(() => {});
    });
    assert.equal(f.value.refreshing, true);
    assert.equal(f.value.value.marker, "before");
    await f.act(async () => {
      complete.reject(Error("offline"));
      await pending.catch(() => {});
    });
    assert.equal(f.value.refreshing, false);
    assert.equal(f.value.refreshError, "offline");
    assert.equal(f.value.value.marker, "before");
    await f.act(() => {
      pending = f.value.retry();
    });
    assert.equal(f.value.refreshing, true);
    await f.act(async () => {
      complete.resolve({ marker: "after" });
      await pending;
    });
    assert.equal(f.value.value.marker, "after");
    assert.equal(f.value.refreshError, undefined);
  });
});

test("React ignores an older bootstrap and accepts a newer committed bootstrap", async () => {
  await withHook(async (f) => {
    let loads = 0;
    const loader = () => { loads++; throw Error("must not load"); };
    const home = "compact:home:generation=43";
    const oldHome = "compact:home:generation=42";
    const older = {
      createdAt: 800,
      resources: { manifest: { publicationVersion: "42" }, [oldHome]: { marker: "stale" } },
    };
    f.cache.seed("manifest", { publicationVersion: "43" }, { updatedAt: 900 });
    f.cache.seed(home, { marker: "current" }, { updatedAt: 900 });
    await f.render({ resourceKey: "manifest", loader }, { bootstrap: older });
    assert.equal(f.renders.length, 1);
    assert.equal(f.value.value.publicationVersion, "43");
    assert.equal(f.cache.peek("manifest").value.publicationVersion, "43");
    await f.render({ resourceKey: home, loader }, { bootstrap: older });
    assert.equal(f.value.value.marker, "current");
    assert.equal(f.cache.peek(oldHome), undefined);
    await f.render(
      { resourceKey: "manifest", loader },
      { bootstrap: { createdAt: 1000, resources: { manifest: { publicationVersion: "44" } } } },
    );
    assert.equal(f.value.value.publicationVersion, "44");
    assert.equal(f.cache.peek("manifest").value.publicationVersion, "44");
    assert.ok(f.renders.every((entry) => entry.value.publicationVersion !== "42" && entry.value.marker !== "stale"));
    assert.equal(loads, 0);
  });
});

test("server snapshots stay request-specific and never seed or expose the shared cache", async () => {
  await withHook(async (f) => {
    const loader = () => {
      throw Error("SSR must not load");
    };
    f.cache.seed("A", { marker: "other-request" });
    const first = f.server(
      { resourceKey: "A", loader },
      { createdAt: 1, resources: { A: { marker: "request-1" } } },
    );
    const second = f.server(
      { resourceKey: "A", loader },
      { createdAt: 2, resources: { A: { marker: "request-2" } } },
    );
    const absent = f.server({ resourceKey: "A", loader });
    assert.equal(first.value.marker, "request-1");
    assert.equal(second.value.marker, "request-2");
    assert.equal(absent.value, undefined);
    assert.equal(absent.loading, true);
    assert.equal(f.cache.peek("A").value.marker, "other-request");
  });
});

test("a bootstrap cannot hide or replace a request already pending at subscription", async () => {
  await withHook(async (f) => {
    let resolve,
      calls = 0;
    const loader = () => {
      calls++;
      return new Promise((done) => {
        resolve = done;
      });
    };
    const pending = f.cache.load("A", loader);
    await f.render(
      { resourceKey: "A", loader },
      {
        bootstrap: { createdAt: 1000, resources: { A: { marker: "seed" } } },
      },
    );
    assert.equal(calls, 1);
    assert.equal(f.value.loading, true);
    assert.equal(f.value.value, undefined);
    await f.act(async () => {
      resolve({ marker: "network" });
      await pending;
    });
    assert.equal(f.value.value.marker, "network");
  });
});

test("a suspended uncommitted React render cannot replace the active key's loader", async () => {
  await withHook(async (f) => {
    const loads = [];
    f.cache.seed("A", { marker: "A1" });
    await f.render({
      resourceKey: "A",
      loader: () => {
        loads.push("A");
        return { marker: "A2" };
      },
    });
    const refreshA = f.value.revalidate;
    await f.transition({
      resourceKey: "B",
      loader: () => {
        loads.push("B");
        return { marker: "B" };
      },
      suspend: new Promise(() => {}),
    });
    await f.act(() => refreshA());
    assert.equal(f.cache.peek("A").value.marker, "A2");
    assert.equal(f.cache.peek("B"), undefined);
    assert.deepEqual(loads, ["A"]);
    assert.ok(f.commits.every((entry) => entry.requestedKey === "A"));
  });
});

test("StrictMode resubscription keeps a single pending request until actual unmount", async () => {
  await withHook(
    async (f) => {
      let calls = 0,
        signal,
        resolve;
      await f.render({
        resourceKey: "A",
        loader: (options) => {
          calls++;
          signal = options.signal;
          return new Promise((done) => {
            resolve = done;
          });
        },
      });
      assert.equal(calls, 1);
      assert.equal(signal.aborted, false);
      await f.unmount();
      assert.equal(signal.aborted, true);
      resolve({ marker: "ignored" });
      await Promise.resolve();
      assert.equal(f.cache.value("A"), undefined);
    },
    { strict: true },
  );
});

test("disabled resources do not subscribe and visibility/focus still refresh stale values", async () => {
  await withHook(async (f) => {
    let calls = 0;
    const loader = () => ({ marker: ++calls });
    await f.render({ resourceKey: "A", loader, enabled: false });
    assert.equal(f.cache.peek("A"), undefined);
    await f.render({ resourceKey: "A", loader });
    assert.equal(f.value.value.marker, 1);
    f.advance(300001);
    f.doc.visibilityState = "hidden";
    await f.act(() => f.view.emit("focus"));
    assert.equal(calls, 1);
    f.doc.visibilityState = "visible";
    await f.act(() => f.doc.emit("visibilitychange"));
    assert.equal(f.value.value.marker, 2);
    assert.equal(calls, 2);
    await f.render({ resourceKey: "A", loader, enabled: false });
    assert.equal(f.cache.forget("A"), true);
  });
});

test("a read that failed while the browser was offline is asked again with the connection, and one that came is not", async () => {
  await withHook(async (f) => {
    let asked = 0;
    const loader = async () => {
      asked += 1;
      if (asked === 1) throw Error("offline");
      return { version: asked };
    };
    await f.render({ resourceKey: "O", loader });
    assert.equal(f.value.error, "offline");
    f.advance(3000);
    await f.act(() => f.view.emit("online"));
    assert.deepEqual([asked, f.value.value?.version, f.value.error], [2, 2, undefined]);
    await f.act(() => f.view.emit("online"));
    assert.equal(asked, 2);
  });
});

test("LC-13 a quick reconnect recovers a cut GET or body once for all readers", async () => {
  for (const body of [false, true]) {
    await withHook(async (f) => {
      const transport = createPublicApiTransport({
        patient: true,
        sleep: async () => {},
      });
      const methods = [];
      let back = false,
        finish;
      const fetcher = async (_url, { method = "GET" }) => {
        methods.push(method);
        if (back) return new Promise((resolve) => (finish = resolve));
        if (!body || method === "HEAD") throw new TypeError("offline");
        return new Response(
          new ReadableStream({
            start(stream) {
              stream.enqueue(new TextEncoder().encode('{"rows":'));
              stream.error(new TypeError("cut body"));
            },
          }),
        );
      };
      const loader = (options) =>
        transport
          .read("/api/a", options, fetcher)
          .then((response) => response.json());
      function Pair() {
        f.useResource("A", loader);
        f.useResource("A", loader);
        return null;
      }
      await f.mount(Pair);
      assert.deepEqual(methods, [
        "GET",
        "HEAD",
        "HEAD",
        "HEAD",
        "HEAD",
        "HEAD",
      ]);
      assert.equal(f.cache.peek("A").error, body ? "cut body" : "offline");
      f.advance(body ? 1999 : 0);
      back = true;
      await f.act(() => f.view.emit("online"));
      assert.equal(f.cache.peek("A").loading, true);
      await f.act(() => f.view.emit("online"));
      await f.act(() => finish(Response.json({ rows: [1, 2] })));
      await f.act(() => f.view.emit("online"));
      assert.deepEqual(f.cache.peek("A").value, { rows: [1, 2] });
      assert.deepEqual(methods.slice(6), ["GET"]);
    });
  }
});

const lostConnection = () =>
  Object.assign(new TypeError("lost"), { final: true });

test("LC-13 an outage gets one early reconnect, even across remounts, and manual retry still works", async () => {
  await withHook(async (f) => {
    let attempts = 0;
    const props = {
      resourceKey: "A",
      loader() {
        attempts++;
        throw lostConnection();
      },
    };
    await f.render(props);
    for (let i = 0; i < 40; i++) {
      f.advance(25);
      await f.render({ ...props, enabled: false });
      await f.render(props);
      await f.act(() => f.view.emit("focus"));
      await f.act(() => f.doc.emit("visibilitychange"));
      assert.equal(attempts, i === 0 ? 1 : 2);
      await f.act(() => f.view.emit("online"));
    }
    assert.equal(attempts, 2);
    await f.act(() => f.value.retry());
    assert.equal(attempts, 3);
    f.advance(2000);
    await f.act(() => f.view.emit("focus"));
    assert.equal(attempts, 4);
  });
});

test("LC-13 a hidden page uses the reconnect only for the failure it saw", async () => {
  await withHook(async (f) => {
    let attempts = 0;
    const props = {
      resourceKey: "A",
      loader() {
        attempts++;
        throw lostConnection();
      },
    };
    await f.render(props);
    f.doc.visibilityState = "hidden";
    await f.act(() => f.view.emit("online"));
    assert.equal(attempts, 1);
    await f.act(() => f.value.retry());
    f.doc.visibilityState = "visible";
    await f.act(() => f.doc.emit("visibilitychange"));
    assert.equal(attempts, 2, "the newer failure did not see a reconnect");
    f.doc.visibilityState = "hidden";
    await f.act(() => f.view.emit("online"));
    await f.act(() => f.view.emit("focus"));
    assert.equal(attempts, 2);
    f.doc.visibilityState = "visible";
    await f.act(() => f.doc.emit("visibilitychange"));
    assert.equal(attempts, 3);
    await f.render({ ...props, enabled: false });
    f.advance(3000);
    await f.act(() => f.view.emit("online"));
    assert.equal(attempts, 3);
  });
});

test("LC-11 reconnect respects HTTP, parse and application failures and fresh seeds", async () => {
  await withHook(async (f) => {
    let attempts = 0;
    for (const error of [
      Object.assign(new Error("rate limit"), { status: 429 }),
      Object.assign(lostConnection(), { status: 503 }),
      new SyntaxError("invalid JSON"),
      new TypeError("bad payload"),
      Object.assign(new Error("declined"), { final: true }),
    ]) {
      await f.render({
        resourceKey: error.message,
        loader() {
          attempts++;
          throw error;
        },
      });
      await f.act(() => f.view.emit("online"));
      assert.equal(f.value.error, error.message);
    }
    await f.render(
      { resourceKey: "seed", loader: () => ++attempts },
      { bootstrap: { createdAt: 1000, resources: { seed: "cached" } } },
    );
    await f.act(() => f.view.emit("online"));
    assert.equal(f.value.value, "cached");
    assert.equal(attempts, 5);
  });
});

test("LC-13 a stale seed stays visible through refresh failure and reconnect", async () => {
  await withHook(async (f) => {
    let attempts = 0,
      finish;
    f.advance(300001);
    await f.render(
      {
        resourceKey: "A",
        loader() {
          if (++attempts === 1) throw lostConnection();
          return new Promise((resolve) => (finish = resolve));
        },
      },
      { bootstrap: { createdAt: 1000, resources: { A: "old" } } },
    );
    assert.equal(f.value.refreshError, "lost");
    assert.equal(f.value.value, "old");
    await f.act(() => f.view.emit("online"));
    assert.equal(f.value.refreshing, true);
    assert.equal(f.value.value, "old");
    await f.act(() => finish("new"));
    assert.equal(f.value.value, "new");
    assert.equal(attempts, 2);
  });
});

test("LC-12 a reconnect cannot restart an abandoned read", async () => {
  await withHook(async (f) => {
    let attempts = 0,
      signal;
    await f.render({
      resourceKey: "A",
      loader(options) {
        signal = options.signal;
        attempts++;
        if (attempts === 1) throw lostConnection();
        return new Promise((_, reject) =>
          signal.addEventListener("abort", () => reject(signal.reason)),
        );
      },
    });
    await f.act(() => f.view.emit("online"));
    await f.unmount();
    assert.equal(signal.aborted, true);
    await f.act(() => f.view.emit("online"));
    assert.equal(attempts, 2);
    assert.equal(f.cache.peek("A").error, undefined);
  });
});

for (const delay of [500, 1999, 2000, 3000]) {
  test(`reconnect after ${delay} ms bypasses only a failed read and shares the retry`, async () => {
    await withHook(async (f) => {
      let calls = 0, answer;
      const loader = async () => {
        if (++calls === 1) throw lostConnection();
        return new Promise((resolve) => (answer = resolve));
      };
      await f.render({ resourceKey: "offline", loader });
      assert.equal(f.value.error, "lost");
      f.advance(delay);
      await f.act(() => {
        f.view.emit("online");
        f.view.emit("focus");
        f.view.emit("online");
      });
      assert.equal(calls, 2);
      await f.act(() => answer("fresh"));
      assert.deepEqual([f.value.value, f.value.error], ["fresh", undefined]);
      await f.act(() => f.view.emit("online"));
      assert.equal(calls, 2);
    });
  });
}

test("a short reconnect while hidden retries only on return, and an ordinary remount keeps the failure", async () => {
  await withHook(async (f) => {
    let calls = 0;
    const loader = () => {
      if (++calls === 1) throw lostConnection();
      return "recovered";
    };
    await f.render({ resourceKey: "offline", loader });
    f.advance(500);
    await f.render({ resourceKey: "offline", loader, enabled: false });
    await f.render({ resourceKey: "offline", loader });
    await f.act(() => f.view.emit("focus"));
    assert.equal(calls, 1);
    f.doc.visibilityState = "hidden";
    await f.act(() => f.view.emit("online"));
    assert.equal(calls, 1);
    f.doc.visibilityState = "visible";
    await f.act(() => f.doc.emit("visibilitychange"));
    assert.deepEqual([calls, f.value.value], [2, "recovered"]);
  });
});

test("FW15 what a block asked too early is read again on demand: its value stays meanwhile, another key's is not asked", async () => {
  await withHook(async (f) => {
    let asked = 0, answer;
    const loader = () => {
      asked += 1;
      return asked === 1 ? { rows: 0 } : new Promise((done) => (answer = done));
    };
    await f.render({ resourceKey: "statistics:m_a", loader });
    await f.act(() => f.rereadResources((key) => key.includes("m_b")));
    assert.equal(asked, 1);
    await f.act(() => f.rereadResources((key) => key.includes("m_a")));
    assert.deepEqual([asked, f.value.value, f.value.loading], [2, { rows: 0 }, false], "no skeleton over what is shown");
    await f.act(() => answer({ rows: 9 }));
    assert.deepEqual(f.value.value, { rows: 9 });
    await f.unmount();
    f.rereadResources(() => true);
    assert.equal(asked, 2, "a block that has left asks nothing");
    assert.equal(f.cache.peek("statistics:m_a"), undefined, "opened again, it asks");
  });
});

test("a failed read is not asked again by the block its end mounts (§ 95)", () =>
  withHook(async ({ useResource, mount, act, advance, view }) => {
    let asked = 0,
      retry;
    const loader = () => {
      asked += 1;
      // Without the rule the reads never end: the test stops them.
      return asked > 20 ? new Promise(() => {}) : Promise.reject(Error("503"));
    };
    function Block() {
      useResource("context:m", loader);
      return null;
    }
    // MatchPreviewHeld.jsx: the block waits for the read it also asks for.
    function Held() {
      const read = useResource("context:m", loader);
      retry = read.retry;
      return read.loading ? null : h(Block);
    }
    await mount(Held);
    assert.equal(asked, 1);
    await act(() => retry());
    assert.equal(asked, 2, "« Réessayer » reads at once, and once");
    advance(2001);
    await act(() => view.emit("focus"));
    assert.equal(asked, 3, "later, the page's return reads again");
  }));

test("a page left open lets go of its past renders: a read's retry holds none of them", async () => {
  v8.setFlagsFromString("--expose-gc");
  const collect = vm.runInNewContext("gc");
  await withHook(async (f) => {
    const past = [];
    let step = 0;
    // As the site's provider (FootballContext): two reads whose keys change in turn, at each publication and each
    // page, loaders that use the render's data, and a function that uses both reads.
    const Page = () => {
      const data = { step };
      past.push(new WeakRef(data));
      const season = f.useResource(`season:${step >> 1}`, async () => data.step);
      const player = f.useResource(`player:${(step + 1) >> 1}`, async () => data.step);
      React.useEffect(() => {
        const again = () => Promise.all([season.retry(), player.retry()]);
        f.view.addEventListener("again", again);
        return () => f.view.removeEventListener("again", again);
      });
      return null;
    };
    for (; step < 40; step++) await f.mount(Page);
    await new Promise((resolve) => setImmediate(resolve));
    collect();
    const held = past.filter((ref) => ref.deref()).length;
    assert.ok(past.length >= 40);
    assert.ok(held <= 8, `${held} of ${past.length} renders are still held`);
  });
});

test("FW15 full-time rereads also replace successful short statistics in the client response cache", async () => {
  const { FootballDataClient } = await import("../dashboard/frontend/src/services/football-client.js");
  const matchResources = await import("../dashboard/frontend/src/services/match-resources.js");
  const { compile } = await import("./support/render-component.mjs");
  await withHook(async (f) => {
    const manifest = { publicationVersion: "game" };
    const client = new FootballDataClient({ data: { competitions: [] }, manifest });
    let count = 0, visible;
    client.fetcher = () => { throw Error("unexpected outside request"); };
    client.endpointResponse = async (_, family) => {
      assert.equal(family, "stats");
      return { data: { rows: [2, 4, 7][count++] } };
    };
    const { default: useMatchSection } = await compile("hooks/useMatchSection.js", {
      react: React,
      "./FootballContext.jsx": { useFootball: () => ({ client, manifest, statusKnown: true }) },
      "../services/resources.js": { useResource: f.useResource },
      "../services/match-resources.js": matchResources,
    });
    function Statistics() {
      visible = useMatchSection({ id: "m_final" }, "stats").data;
      return null;
    }
    await f.mount(Statistics);
    assert.deepEqual(visible, { rows: 2 });
    const refresh = () => f.rereadResources((key) => key.includes("m_final"));
    await f.act(refresh);
    assert.deepEqual(visible, { rows: 4 });
    f.advance(75_000);
    await f.act(refresh);
    assert.deepEqual([visible, count], [{ rows: 7 }, 3]);
  });
});

for (const outcome of ["success", "failure", "left"])
  test(`FW15 two invalidations during a pending read require at most one visible refresh (${outcome})`, () =>
    withHook(async (f) => {
      const first = Promise.withResolvers();
      let asked = 0;
      const loader = () => ++asked === 1 ? first.promise : { rows: 7 };
      await f.render({ resourceKey: "statistics:m_a", loader });
      const refresh = () => f.rereadResources((key) => key.includes("m_a"));
      await f.act(refresh);
      f.advance(75_000);
      await f.act(refresh);
      assert.equal(asked, 1);
      if (outcome === "left") await f.unmount();
      await f.act(() => outcome === "failure" ? first.reject(new Error("cut")) : first.resolve({ rows: 0 }));
      assert.equal(asked, outcome === "left" ? 1 : 2);
      if (outcome !== "left") assert.deepEqual(f.value.value, { rows: 7 });
    }));
