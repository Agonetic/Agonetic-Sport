// Live match React hook (dashboard/frontend/src/hooks/useLiveMatch.js) executed on a real
// ReactDOM root (react-dom/client createRoot + React.act, deterministic fake timers, zero real sleeps).
//
// Stage 1C failure modes and expected outcomes (written before the implementation):
//  H1 Early WS deltas arriving while current.current === null (before initial readLive() resolves)
//     were dropped by applyLive(null, msg) -> must be buffered for the active match and replayed in
//     ascending revision order once readLive() resolves (including out-of-order arrival, ignoring
//     already-included revisions and other matches).
//  H2 Buffered early WS messages that skip a revision relative to the resolved snapshot (missing())
//     must still apply any contiguous prefix immediately AND trigger load(maxBufferedRev) to backfill
//     the gap (bounded by RETRIES).
//  H3 Buffer must clear on stop() (tab hidden), match ID change (also clearing stale previous match
//     state immediately), and unmount so old messages never leak into a later run or match.
//  H4 HTTP 503 from readLive() with status=503 & retryAfterMs must schedule a bounded retry after
//     err.retryAfterMs (fallback RETRY_MS), up to RETRIES attempts total (attempt < RETRIES);
//     non-503 errors must NOT schedule retries.
//  H5 Retry timers must be deduplicated/cancelled on newer load(), stop() (tab hidden), and unmount,
//     and an in-flight readLive() resolving/rejecting after stop() must NOT leak a retry timer.
//  H6 subscribeLive() receives onReconnect; when a dropped socket reconnects, useLiveMatch triggers
//     load() immediately (<500 ms instead of waiting 30 s).
//  H7 When onRefused fires (expired AppSync key), useLiveMatch calls forgetLiveConfig() AND triggers
//     an immediate loadLiveConfig() refresh (not waiting 30 s), reconnecting subscribeLive with the
//     rotated key as soon as it arrives.
//  H8 Full integration with real live-client.js: 503 Retry-After: 1 -> 200 OK with early WS delta
//     buffered during the 503 and replayed after 200, then WS drop -> backoff reconnect -> onReconnect reload.
//
// A page that opens with the score its inline script wrote (services/live-first.js, live-first.test.mjs):
//  F1 That score is known, not drawn alone: the page is drawn once, with the full state, the settings not read again.
//  F2 A match read older than that score (two copies at the edge) never takes the score back.
//  F3 A match read that fails or never answers leaves the page with that score, not without one.
//  F4 A scores answer that comes after the page is ready is taken when it comes.
import test from "node:test";
import assert from "node:assert/strict";
import { eventTarget, recordingSockets } from "./support/live-socket.mjs";
import { requireLocal as local } from "./support/compile.mjs";
import { compile } from "./support/render-component.mjs";
import * as realLiveClient from "../dashboard/frontend/src/services/live-client.js";

process.env.NODE_ENV = "development";
const React = local("react");
const { createRoot } = local("react-dom/client");
const h = React.createElement;

const CONFIG = {
  origin: "https://api.example",
  enabled: true,
  http: "abc.appsync-api.us-east-2.amazonaws.com",
  realtime: "abc.appsync-realtime-api.us-east-2.amazonaws.com",
  key: "da2-key-1",
};

const snapshot = (match, revision, { minute = 10, home = 0, away = 0, events = [] } = {}) => ({
  match,
  revision,
  status: "in_play",
  provisional: false,
  minute,
  minuteAdded: null,
  period: "first_half",
  score: { home, away },
  families: { score: "live", events: "live", stats: "live" },
  events,
  stats: [],
});

const delta = (match, revision, { minute = 10, home = 0, away = 0, events = [] } = {}) => ({
  match,
  revision,
  state: { status: "in_play", minute, minute_added: null, period: "first_half", home_score: home, away_score: away, finished_at: null },
  ...(events.length ? { events } : {}),
});

const err503 = (retryAfterMs) =>
  Object.assign(new Error("Direct indisponible."), { status: 503, retryable: true, ...(retryAfterMs !== undefined ? { retryAfterMs } : {}) });

function createDomHost() {
  const doc = { ...eventTarget(), nodeType: 9, activeElement: null, visibilityState: "visible" };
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
  const view = { ...eventTarget(), document: doc, HTMLIFrameElement: class {}, HTMLElement: class {} };
  doc.defaultView = view;
  return { doc, view, container: element("div") };
}

function createFakeClock() {
  let nextId = 1;
  let now = 0;
  const timeouts = new Map(), intervals = new Map();
  function schedule(queue, fn, delay) {
    const id = nextId++;
    const ms = Math.max(queue === intervals ? 1 : 0, Number(delay) || 0);
    queue.set(id, { fn, delay: ms, due: now + ms });
    return id;
  }
  return {
    timeouts,
    intervals,
    setTimeout: (fn, delay) => schedule(timeouts, fn, delay),
    clearTimeout(id) { timeouts.delete(id); },
    setInterval: (fn, delay) => schedule(intervals, fn, delay),
    clearInterval(id) { intervals.delete(id); },
    async advanceBy(ms) {
      const target = now + ms;
      while (true) {
        let next;
        for (const queue of [timeouts, intervals]) {
          for (const [id, task] of queue) {
            if (task.due <= target && (!next || task.due < next.task.due)) next = { queue, id, task };
          }
        }
        if (!next) break;
        const { queue, id, task } = next;
        now = task.due;
        if (queue === timeouts) queue.delete(id);
        else task.due += task.delay;
        await React.act(async () => { task.fn(); });
      }
      now = target;
    },
  };
}

async function turn(doc, state) {
  doc.visibilityState = state;
  await React.act(async () => doc.emit("visibilitychange"));
}

async function mountClient(fetcher, fn) {
  const { sockets, Socket } = recordingSockets();
  const { fetch, WebSocket } = globalThis;
  globalThis.WebSocket = Socket;
  globalThis.fetch = fetcher;
  try {
    realLiveClient.forgetLiveConfig();
    await mountHook(realLiveClient, (hook) => fn({ ...hook, sockets }));
  } finally {
    globalThis.fetch = fetch;
    globalThis.WebSocket = WebSocket;
    realLiveClient.forgetLiveConfig();
  }
}

async function mountHook(liveClientStub, fn, file = "hooks/useLiveMatch.js") {
  const prev = {
    window: globalThis.window,
    document: globalThis.document,
    act: globalThis.IS_REACT_ACT_ENVIRONMENT,
    setTimeout: globalThis.setTimeout,
    clearTimeout: globalThis.clearTimeout,
    setInterval: globalThis.setInterval,
    clearInterval: globalThis.clearInterval,
  };
  const { doc, view, container } = createDomHost();
  const clock = createFakeClock();
  globalThis.window = view;
  globalThis.document = doc;
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  globalThis.setTimeout = clock.setTimeout;
  globalThis.clearTimeout = clock.clearTimeout;
  globalThis.setInterval = clock.setInterval;
  globalThis.clearInterval = clock.clearInterval;

  const dependencies = {
    react: React,
    "../services/live-client.js": liveClientStub,
  };
  const { default: useLiveMatch } = await compile(file, {
    ...dependencies,
    "./useLiveSettings.js": await compile("hooks/useLiveSettings.js", dependencies),
  });

  const rootInstance = createRoot(container);
  let latest = null;
  const states = [];
  function Harness({ id, enabled, options }) {
    latest = options === undefined ? useLiveMatch(id, enabled) : useLiveMatch(id, enabled, options);
    states.push(latest);
    return null;
  }
  const render = async (id, enabled = true, options = undefined) => {
    await React.act(async () => {
      rootInstance.render(h(Harness, { id, enabled, options }));
    });
  };
  const unmount = async () => {
    await React.act(async () => {
      rootInstance.unmount();
    });
  };
  liveClientStub?.clearLiveScoresCache?.();
  try {
    await fn({ render, unmount, getState: () => latest, states, clock, doc, view });
  } finally {
    await React.act(async () => {
      rootInstance.unmount();
    });
    liveClientStub?.clearLiveScoresCache?.();
    globalThis.window = prev.window;
    globalThis.document = prev.document;
    globalThis.IS_REACT_ACT_ENVIRONMENT = prev.act;
    globalThis.setTimeout = prev.setTimeout;
    globalThis.clearTimeout = prev.clearTimeout;
    globalThis.setInterval = prev.setInterval;
    globalThis.clearInterval = prev.clearInterval;
  }
}

function liveReader(overrides) {
  const subs = [];
  const stub = {
    ...realLiveClient,
    loadLiveConfig: async () => CONFIG,
    forgetLiveConfig: () => {},
    subscribeLive(id, onMessage, opts) {
      const sub = { id, onMessage, opts, unsubscribed: false };
      subs.push(sub);
      return () => { sub.unsubscribed = true; };
    },
    ...overrides,
  };
  return { stub, subs };
}

test("H1: early WS messages buffered while current is null and replayed in ascending revision order once readLive resolves", async () => {
  const read1 = Promise.withResolvers();
  const reads = [];
  const { stub, subs } = liveReader({
    readLive: (id, opts) => {
      reads.push({ id, opts });
      return read1.promise;
    },
  });

  await mountHook(stub, async ({ render, getState }) => {
    await render("m_live01", true);
    assert.equal(reads.length, 1);
    assert.equal(subs.length, 1);
    assert.equal(getState(), null);

    // Arrive OUT OF ORDER while readLive() is still pending (plus stale rev 3 and another match's message).
    await React.act(async () => {
      subs[0].onMessage(delta("m_live01", 6, { minute: 52, home: 2, away: 1 }));
      subs[0].onMessage(delta("m_other9", 5, { minute: 99, home: 9, away: 9 }));
      subs[0].onMessage(delta("m_live01", 3, { minute: 20, home: 0, away: 0 }));
      subs[0].onMessage(delta("m_live01", 5, { minute: 51, home: 1, away: 1 }));
    });
    assert.equal(getState(), null, "state stays null until initial snapshot arrives");

    // Resolve initial snapshot at rev 4 -> buffered rev 5 and rev 6 replay in ascending order!
    await React.act(async () => {
      read1.resolve(snapshot("m_live01", 4, { minute: 50, home: 1, away: 0 }));
    });
    assert.equal(getState()?.revision, 6);
    assert.deepEqual(getState()?.score, { home: 2, away: 1 });
    assert.equal(getState()?.minute, 52);
    assert.equal(reads.length, 1, "contiguous replay needed zero extra HTTP reload");
  });
});

test("H2: early WS buffer with a revision gap applies contiguous prefix and triggers load(maxBufferedRev)", async () => {
  const reads = [];
  const { stub, subs } = liveReader({
    readLive: (id, opts) => {
      const d = Promise.withResolvers();
      reads.push({ id, opts, d });
      return d.promise;
    },
  });

  await mountHook(stub, async ({ render, getState }) => {
    await render("m_live01", true);
    assert.equal(reads.length, 1);

    // Buffered: rev 5 (contiguous with rev 4) AND rev 7 (gap over rev 6!).
    await React.act(async () => {
      subs[0].onMessage(delta("m_live01", 7, { minute: 65, home: 3, away: 0 }));
      subs[0].onMessage(delta("m_live01", 5, { minute: 61, home: 2, away: 0 }));
    });

    await React.act(async () => {
      reads[0].d.resolve(snapshot("m_live01", 4, { minute: 60, home: 1, away: 0 }));
    });

    // Contiguous rev 5 applied immediately, AND reload triggered for maxBufferedRev=7!
    assert.equal(getState()?.revision, 5);
    assert.equal(reads.length, 2, "must immediately trigger load(maxBufferedRev) on buffered gap");

    await React.act(async () => {
      reads[1].d.resolve(snapshot("m_live01", 7, { minute: 65, home: 3, away: 0 }));
    });
    assert.equal(getState()?.revision, 7);
    assert.deepEqual(getState()?.score, { home: 3, away: 0 });
  });
});

test("H3: buffer cleared on stop() (tab hidden), match change, and unmount", async () => {
  const reads = [];
  const { stub, subs } = liveReader({
    readLive: (id, opts) => {
      const d = Promise.withResolvers();
      reads.push({ id, opts, d });
      return d.promise;
    },
  });

  await mountHook(stub, async ({ render, getState, doc }) => {
    await render("m_live01", true);
    // Buffer rev 5 before readLive resolves, then hide tab (stop()).
    await React.act(async () => {
      subs[0].onMessage(delta("m_live01", 5, { minute: 70, home: 4, away: 0 }));
    });
    await turn(doc, "hidden");
    assert.equal(subs[0].unsubscribed, true);
    assert.equal(reads[0].opts.signal.aborted, true, "stop() aborts in-flight readLive");

    // Show tab again: new readLive resolves at rev 4; OLD buffered rev 5 from before hide MUST NOT replay!
    await turn(doc, "visible");
    assert.equal(reads.length, 2);
    await React.act(async () => {
      reads[1].d.resolve(snapshot("m_live01", 4, { minute: 50, home: 1, away: 0 }));
    });
    assert.equal(getState()?.revision, 4, "stale pre-hide buffered rev 5 was cleared on stop()");

    // Switch match ID: stale state cleared immediately and old messages never leak into m_live02.
    await render("m_live02", true);
    assert.equal(getState(), null, "switching match ID clears previous match state");
    assert.equal(reads.at(-1).id, "m_live02");
  });
});

test("H4 & H5: 503 Retry-After bounded retries, non-503 no retry, and timer dedup/cancel on load() & stop()", async () => {
  const err500 = () => Object.assign(new Error("Direct indisponible."), { status: 500 });

  // 1) 503 with Retry-After 1500 ms -> retries after 1500 ms and recovers on 200 OK.
  {
    let attempt = 0;
    const { stub } = liveReader({
      readLive: async () => {
        attempt += 1;
        if (attempt === 1) throw err503(1500);
        return snapshot("m_live01", 2, { minute: 12, home: 1, away: 0 });
      },
    });
    await mountHook(stub, async ({ render, getState, clock }) => {
      await render("m_live01", true);
      assert.equal(attempt, 1);
      assert.equal(getState(), null);
      assert.equal(clock.timeouts.size, 1);
      assert.equal([...clock.timeouts.values()][0].delay, 1500);

      await clock.advanceBy(1499);
      assert.equal(attempt, 1, "does not fire before Retry-After");
      await clock.advanceBy(1);
      assert.equal(attempt, 2, "fires exactly at Retry-After (1500 ms)");
      assert.equal(getState()?.revision, 2);
      assert.equal(clock.timeouts.size, 0);
    });
  }

  // 2) Bounded retries: 3 consecutive 503s stop after RETRIES=3 (2 retries after initial).
  {
    let attempts = 0;
    const { stub } = liveReader({
      readLive: async () => {
        attempts += 1;
        throw err503(500);
      },
    });
    await mountHook(stub, async ({ render, clock }) => {
      await render("m_live01", true);
      assert.equal(attempts, 1);
      await clock.advanceBy(500);
      assert.equal(attempts, 2);
      await clock.advanceBy(500);
      assert.equal(attempts, 3);
      assert.equal(clock.timeouts.size, 0, "stops scheduling retries once attempt === RETRIES (3)");
      await clock.advanceBy(5000);
      assert.equal(attempts, 3);
    });
  }

  // 3) Non-503 error does NOT schedule a retry; overlapping load() & stop() cancel pending retry timer!
  {
    let attempts = 0;
    const { stub, subs } = liveReader({
      readLive: async () => {
        attempts += 1;
        if (attempts === 1) throw err503(4000);
        if (attempts === 2) throw err503(3000);
        throw err500();
      },
    });
    await mountHook(stub, async ({ render, clock, doc }) => {
      await render("m_live01", true);
      assert.equal(attempts, 1);
      assert.equal(clock.timeouts.size, 1);

      // onReconnect triggers a newer load() while the 4000ms retry timer is pending -> MUST cancel the old timer!
      await React.act(async () => {
        subs[0].opts.onReconnect();
      });
      assert.equal(attempts, 2);
      assert.equal(clock.timeouts.size, 1, "zero overlapping retry timers");
      assert.equal([...clock.timeouts.values()][0].delay, 3000);

      // Hide tab while 3000ms retry timer is pending -> MUST cancel timer so it never fires while hidden!
      await turn(doc, "hidden");
      assert.equal(clock.timeouts.size, 0);
      await clock.advanceBy(10_000);
      assert.equal(attempts, 2, "no retry fired while hidden");

      // Show tab -> attempt 3 throws 500 -> NO retry scheduled.
      await turn(doc, "visible");
      assert.equal(attempts, 3);
      assert.equal(clock.timeouts.size, 0, "500 does not schedule retry");
    });
  }
});

test("H6 & H7: onReconnect immediately reloads state; onRefused forgets config AND immediately refreshes config", async () => {
  let configCalls = 0;
  let forgetCalls = 0;
  let readCalls = 0;
  const configs = [CONFIG, { ...CONFIG, key: "da2-key-2" }];
  const { stub, subs } = liveReader({
    loadLiveConfig: async () => {
      const idx = Math.min(configCalls, configs.length - 1);
      configCalls += 1;
      return configs[idx];
    },
    forgetLiveConfig: () => {
      forgetCalls += 1;
    },
    readLive: async () => {
      readCalls += 1;
      return snapshot("m_live01", readCalls, { minute: 10 + readCalls, home: readCalls, away: 0 });
    },
  });

  await mountHook(stub, async ({ render, getState }) => {
    await render("m_live01", true);
    assert.equal(configCalls, 1);
    assert.equal(readCalls, 1);
    assert.equal(subs.length, 1);
    assert.equal(subs[0].opts.config.key, "da2-key-1");

    // WS reconnect triggers immediate load() without waiting 30 s!
    await React.act(async () => {
      subs[0].opts.onReconnect();
    });
    assert.equal(readCalls, 2);
    assert.equal(getState()?.revision, 2);

    // AppSync refuses expired key -> forgetLiveConfig() + immediate loadLiveConfig() -> reconnects with da2-key-2!
    await React.act(async () => {
      subs[0].opts.onRefused();
    });
    assert.equal(forgetCalls, 1);
    assert.equal(configCalls, 2, "config refreshed immediately without waiting 30 s");
    assert.equal(subs[0].unsubscribed, true);
    assert.equal(subs.length, 2);
    assert.equal(subs[1].opts.config.key, "da2-key-2");
  });

  // P1-1: TWO consecutive stale cached /live/config responses (t=0 immediate refresh AND t=30s inside
  // 60s CloudFront TTL) must NOT spin-loop AND must NOT permanently pin stale key — rotated key at t=60s recovers!
  let cfgFetches = 0;
  await mountClient(async (url) => {
    if (String(url).endsWith("/live/config")) {
      cfgFetches += 1;
      // Fetch #1 (mount), #2 (t=0 refusal refresh), #3 (t=30s inside 60s TTL) -> stale key; #4 (t=60s) -> rotated key!
      const key = cfgFetches <= 3 ? "da2-stale" : "da2-fresh";
      return { ok: true, status: 200, json: async () => ({ enabled: true, http: CONFIG.http, realtime: CONFIG.realtime, key }) };
    }
    return { ok: true, status: 200, json: async () => snapshot("m_live01", 1) };
  }, async ({ render, clock, sockets }) => {
    await render("m_live01", true);
    assert.equal(cfgFetches, 1);
    assert.equal(sockets.length, 1);
    // t=0: Refusal triggers immediate /live/config refresh (fetch #2), still stale -> NO spin-loop!
    await React.act(async () => {
      sockets[0].onmessage({ data: JSON.stringify({ type: "connection_error" }) });
    });
    assert.equal(cfgFetches, 2);
    assert.equal(sockets.length, 1, "does not spin-loop on 1st stale key");
    // t=30s: Still inside 60s CloudFront TTL -> fetch #3 still returns stale key -> NO spin-loop, STILL unpinned!
    await clock.advanceBy(30_000);
    assert.equal(cfgFetches, 3, "t=30s tick re-fetched /live/config");
    assert.equal(sockets.length, 1, "does not spin-loop on 2nd stale key");
    // t=60s: CloudFront TTL rolls over -> fetch #4 returns da2-fresh -> WebSocket #2 connects!
    await clock.advanceBy(30_000);
    assert.equal(cfgFetches, 4, "t=60s tick STILL re-fetched /live/config after two stale responses");
    assert.equal(sockets.length, 2, "reconnects once rotated key propagates at t=60s");
  });
});

test("P2-1: same-match config rotation keeps current.current (no rollback to stale rev) and switching id has zero 1-render flash", async () => {
  let cfgIdx = 0;
  const configs = [CONFIG, { ...CONFIG, key: "da2-key-2" }];
  let readIdx = 0;
  const { stub, subs } = liveReader({
    loadLiveConfig: async () => configs[Math.min(cfgIdx++, configs.length - 1)],
    readLive: async (id) => {
      readIdx += 1;
      if (id === "m_live01" && readIdx === 1) return snapshot("m_live01", 10, { minute: 60, home: 2, away: 1 });
      if (id === "m_live01" && readIdx === 2) return snapshot("m_live01", 8, { minute: 55, home: 1, away: 1 }); // 2s CloudFront stale
      return snapshot(id, 1, { minute: 5, home: 0, away: 0 });
    },
  });

  await mountHook(stub, async ({ render, getState, states }) => {
    await render("m_live01", true);
    assert.equal(getState()?.revision, 10);

    // Trigger key rotation on the SAME match ID -> stale CloudFront rev 8 MUST NOT roll state backward!
    await React.act(async () => {
      subs[0].opts.onRefused();
    });
    assert.equal(readIdx, 2);
    assert.equal(getState()?.revision, 10, "same-match key rotation preserves rev 10 against stale rev 8");

    // Switch to m_live02 -> check EVERY render recorded during the switch: ZERO cross-match flash of m_live01!
    const beforeLen = states.length;
    await render("m_live02", true);
    const rendersDuringSwitch = states.slice(beforeLen);
    assert.ok(rendersDuringSwitch.length > 0);
    assert.equal(
      rendersDuringSwitch.some((s) => s && s.match === "m_live01"),
      false,
      "switching match id must NEVER expose previous match state even for 1 render",
    );
    assert.equal(getState()?.match, "m_live02");
  });
});

test("P2-2: out-of-order stale 404 (null) from older read never wipes a newer snapshot", async () => {
  const reads = [];
  const { stub, subs } = liveReader({
    readLive: () => {
      const d = Promise.withResolvers();
      reads.push(d);
      return d.promise;
    },
  });

  await mountHook(stub, async ({ render, getState }) => {
    await render("m_live01", true);
    assert.equal(reads.length, 1);

    // Start read #2 via onReconnect while read #1 is still in flight.
    await React.act(async () => {
      subs[0].opts.onReconnect();
    });
    assert.equal(reads.length, 2);

    // Read #2 resolves FIRST with rev 9, then stale read #1 resolves LATE with null (404)!
    await React.act(async () => {
      reads[1].resolve(snapshot("m_live01", 9, { minute: 75, home: 3, away: 1 }));
    });
    assert.equal(getState()?.revision, 9);

    await React.act(async () => {
      reads[0].resolve(null);
    });
    assert.equal(getState()?.revision, 9, "stale older 404 must NEVER wipe newer snapshot");
  });
});

test("P2-3: gap storm preserves active 503 Retry-After timer, keeps unapplied suffix across gap, and recovers 404-before-first-delta", async () => {
  // (a) Gap storm while 503 Retry-After: 10000 timer is active must NOT cancel timer or fire duplicate GETs!
  {
    let reads = 0;
    const { stub, subs } = liveReader({
      readLive: async () => {
        reads += 1;
        if (reads === 1) return snapshot("m_live01", 4, { minute: 40, home: 1, away: 0 });
        if (reads === 2) throw err503(10_000);
        return snapshot("m_live01", 17, { minute: 58, home: 2, away: 1 });
      },
    });
    await mountHook(stub, async ({ render, getState, clock }) => {
      await render("m_live01", true);
      assert.equal(getState()?.revision, 4);
      assert.equal(reads, 1);

      // First gap delta rev 7 -> triggers read #2 -> 503 Retry-After: 10000.
      await React.act(async () => {
        subs[0].onMessage(delta("m_live01", 7, { minute: 45, home: 1, away: 1 }));
      });
      assert.equal(reads, 2);
      assert.equal(clock.timeouts.size, 1);
      assert.equal([...clock.timeouts.values()][0].delay, 10_000);

      // Storm of 10 more gap deltas (rev 8..17) while 10s 503 backoff is pending -> ZERO extra GETs!
      await React.act(async () => {
        for (let r = 8; r <= 17; r += 1) subs[0].onMessage(delta("m_live01", r, { minute: 40 + r, home: 2, away: 1 }));
      });
      assert.equal(reads, 2, "gap storm MUST NOT bypass active 503 Retry-After timer");
      assert.equal(clock.timeouts.size, 1);

      // Advance 9999 ms -> still waiting; at 10000 ms -> single retry fires and recovers rev 17!
      await clock.advanceBy(9999);
      assert.equal(reads, 2);
      await clock.advanceBy(1);
      assert.equal(reads, 3);
      assert.equal(getState()?.revision, 17);
    });
  }

  // (b) Unapplied future messages stay buffered in pending across gap (snapshot rev 4 -> rev 6 replays buffered rev 7 & 8).
  {
    const reads = [];
    const { stub, subs } = liveReader({
      readLive: () => {
        const d = Promise.withResolvers();
        reads.push(d);
        return d.promise;
      },
    });
    await mountHook(stub, async ({ render, getState }) => {
      await render("m_live01", true);
      // Buffer rev 7 and rev 8 while initial snapshot is pending.
      await React.act(async () => {
        subs[0].onMessage(delta("m_live01", 7, { minute: 62, home: 2, away: 0 }));
        subs[0].onMessage(delta("m_live01", 8, { minute: 64, home: 2, away: 1 }));
      });
      // Read #1 resolves at rev 4 -> gap over 5,6 -> keeps rev 7,8 buffered and triggers read #2.
      await React.act(async () => {
        reads[0].resolve(snapshot("m_live01", 4, { minute: 50, home: 1, away: 0 }));
      });
      assert.equal(getState()?.revision, 4);
      assert.equal(reads.length, 2);

      // Read #2 resolves at rev 6 (just below buffered rev 7!) -> rev 7 and rev 8 replay cleanly to rev 8!
      await React.act(async () => {
        reads[1].resolve(snapshot("m_live01", 6, { minute: 60, home: 1, away: 0 }));
      });
      assert.equal(getState()?.revision, 8, "unapplied rev 7 & 8 preserved across gap and replayed onto rev 6");
      assert.deepEqual(getState()?.score, { home: 2, away: 1 });
      assert.equal(reads.length, 2, "zero extra reloads needed once buffered suffix closes the gap");
    });
  }

  // (c) 404 before first WS delta: initial readLive() already resolved null (idle); first WS delta
  // arrives while current is null -> buffers it AND immediately kicks off baseline load() (no 30s wait!).
  {
    let reads = 0;
    const { stub, subs } = liveReader({
      readLive: async () => {
        reads += 1;
        if (reads === 1) return null; // 404 before kickoff
        return snapshot("m_live01", 0, { minute: 1, home: 0, away: 0 });
      },
    });
    await mountHook(stub, async ({ render, getState }) => {
      await render("m_live01", true);
      assert.equal(reads, 1);
      assert.equal(getState(), null);

      // First WS delta rev 1 arrives after 404 -> triggers immediate baseline load() and replays rev 1!
      await React.act(async () => {
        subs[0].onMessage(delta("m_live01", 1, { minute: 2, home: 1, away: 0 }));
      });
      assert.equal(reads, 2, "first WS delta after idle 404 immediately triggers baseline load");
      assert.equal(getState()?.revision, 1);
      assert.deepEqual(getState()?.score, { home: 1, away: 0 });
    });
  }
});

test("H8: real useLiveMatch + real live-client.js end-to-end (503 Retry-After -> 200 + early WS replay + WS drop reconnect)", async () => {
  let matchReads = 0;
  await mountClient(async (url) => {
    if (String(url).endsWith("/live/config")) {
      return { ok: true, status: 200, json: async () => ({ enabled: true, http: CONFIG.http, realtime: CONFIG.realtime, key: CONFIG.key }) };
    }
    matchReads += 1;
    if (matchReads === 1) {
      return { ok: false, status: 503, headers: new Headers({ "Retry-After": "1" }) };
    }
    if (matchReads === 2) {
      return { ok: true, status: 200, json: async () => snapshot("m_v12345678", 4, { minute: 40, home: 1, away: 0 }) };
    }
    return { ok: true, status: 200, json: async () => snapshot("m_v12345678", 8, { minute: 55, home: 2, away: 1 }) };
  }, async ({ render, getState, clock, sockets }) => {
    await render("m_v12345678", true);
    // Initial fetch returned 503 Retry-After: 1; WS already connected & pushes early delta rev 5!
    assert.equal(matchReads, 1);
    assert.equal(sockets.length, 1);
    sockets[0].onopen();
    sockets[0].onmessage({ data: JSON.stringify({ type: "connection_ack" }) });
    await React.act(async () => {
      sockets[0].onmessage({
        data: JSON.stringify({
          type: "data",
          id: sockets[0].sent.find((m) => m.type === "subscribe").id,
          event: JSON.stringify(delta("m_v12345678", 5, { minute: 41, home: 2, away: 0 })),
        }),
      });
    });
    assert.equal(getState(), null);

    // Advance 1000 ms -> 503 Retry-After fires -> 200 OK (rev 4) + buffered rev 5 replayed immediately!
    await clock.advanceBy(1000);
    assert.equal(matchReads, 2);
    assert.equal(getState()?.revision, 5);
    assert.deepEqual(getState()?.score, { home: 2, away: 0 });

    // WS drops -> backoff reconnect (~1s) -> connection_ack -> onReconnect reloads rev 8!
    await React.act(async () => {
      sockets[0].onclose();
    });
    await clock.advanceBy(1000);
    assert.equal(sockets.length, 2);
    await React.act(async () => {
      sockets[1].onopen();
      sockets[1].onmessage({ data: JSON.stringify({ type: "connection_ack" }) });
    });
    assert.equal(matchReads, 3);
    assert.equal(getState()?.revision, 8);
    assert.deepEqual(getState()?.score, { home: 2, away: 1 });
  });
});

async function openedWithScore({ scores, match }, fn) {
  const reads = [];
  await mountClient((url) => {
    reads.push(String(url).replace(/^.*\/live\//, ""));
    return match();
  }, async (hook) => {
    const { origin, ...config } = CONFIG;
    hook.view.__vegaLiveFirst = { origin: "", at: Date.now(), config: Promise.resolve(config), scores };
    await hook.render("m_v12345678", true);
    await fn({ ...hook, reads });
  });
}
const scoreOnly = (revision, score) => ({ matches: { m_v12345678: { ...snapshot("m_v12345678", revision, score), events: undefined } } });
const answer = (body) => ({ ok: true, status: 200, json: async () => body });

test("F1: a page that opens with its script's score is drawn once, with the full state", async () => {
  const read = Promise.withResolvers();
  await openedWithScore({ scores: Promise.resolve(scoreOnly(5, { home: 1 })), match: () => read.promise }, async ({ getState, reads }) => {
    assert.deepEqual(reads, ["matches/m_v12345678"]);
    assert.equal(getState(), null);
    await React.act(async () => read.resolve(answer(snapshot("m_v12345678", 6, { home: 1 }))));
    assert.equal(getState()?.revision, 6);
    assert.deepEqual(getState()?.events, []);
  });
});

test("F2: a match read older than the script's score never takes the score back", async () => {
  await openedWithScore({ scores: Promise.resolve(scoreOnly(5, { home: 1 })), match: async () => answer(snapshot("m_v12345678", 4, { home: 0 })) }, async ({ getState, states }) => {
    assert.deepEqual(getState()?.score, { home: 1, away: 0 });
    assert.ok(states.every((state) => !state || state.score.home === 1));
  });
});

test("F3: a match read that fails or never answers leaves the page with the script's score", async () => {
  for (const [match, wait] of [[async () => ({ ok: false, status: 500 }), 0], [() => new Promise(() => {}), 1_800]]) {
    await openedWithScore({ scores: Promise.resolve(scoreOnly(5, { home: 1 })), match }, async ({ getState, clock }) => {
      if (wait) assert.equal(getState(), null);
      await clock.advanceBy(wait);
      assert.deepEqual(getState()?.score, { home: 1, away: 0 });
    });
  }
});

test("F4: a scores answer that comes after the page is ready is taken when it comes", async () => {
  const scores = Promise.withResolvers();
  await openedWithScore({ scores: scores.promise, match: () => new Promise(() => {}) }, async ({ getState, clock, reads }) => {
    await clock.advanceBy(1_800);
    assert.equal(getState(), null);
    await React.act(async () => scores.resolve(scoreOnly(5, { home: 1 })));
    assert.deepEqual(getState()?.score, { home: 1, away: 0 });
    assert.deepEqual(reads, ["matches/m_v12345678"]);
  });
});

// Limit the transport to individual reads so even the ticker exercises the
// fallback when the batch reader is unavailable.
function handoff(read) {
  const calls = { reads: 0, subscriptions: 0, stops: 0 };
  const client = {
    loadLiveConfig: async () => CONFIG,
    forgetLiveConfig: () => {},
    liveConfigured: realLiveClient.liveConfigured,
    applyLive: realLiveClient.applyLive,
    missing: realLiveClient.missing,
    newer: realLiveClient.newer,
    readLive: async () => read(++calls.reads),
    subscribeLive(_id, onMessage) {
      calls.subscriptions++;
      calls.send = onMessage;
      return () => { calls.stops++; };
    },
  };
  return { client, calls };
}

test("L8d: terminal settled match (finished+core or abandoned) stops 30s polling and WS while preserving final state", async () => {
  const settled = handoff(() => ({
    ...snapshot("m_term01", 9, { minute: 90, home: 2, away: 1 }),
    status: "finished",
    families: { score: "core", events: "core", stats: "core" },
  }));
  await mountHook(settled.client, async ({ render, getState, clock, doc }) => {
    await render("m_term01", true);
    assert.equal(settled.calls.reads, 1);
    assert.equal(settled.calls.subscriptions, 1);
    assert.equal(settled.calls.stops, 1, "Settled terminal match must unsubscribe WebSocket immediately");
    assert.deepEqual(getState()?.score, { home: 2, away: 1 });
    assert.equal(getState()?.status, "finished");

    // Advance 2 minutes + toggle tab visibility -> ZERO additional reads or subscriptions, state stays intact!
    await clock.advanceBy(120_000);
    await turn(doc, "hidden");
    await turn(doc, "visible");
    assert.equal(settled.calls.reads, 1, "Terminal settled match must not keep polling every 30s");
    assert.equal(settled.calls.subscriptions, 1, "Terminal settled match must not reopen WebSocket on visibilitychange");
    assert.deepEqual(getState()?.score, { home: 2, away: 1 });
  });

  // Confirmed abandoned (families.score === "core") stops; unconfirmed abandoned (families.score === "live") stays active (PL-06).
  const abandoned = handoff(() => ({
    ...snapshot("m_term02", 4, { minute: 52, home: 1, away: 0 }),
    status: "abandoned",
    families: { score: "live", events: "live", stats: "live" },
  }));
  await mountHook(abandoned.client, async ({ render, getState, clock, doc }) => {
    await render("m_term02", true);
    assert.equal(abandoned.calls.reads, 1);
    assert.equal(abandoned.calls.subscriptions, 1);
    assert.equal(abandoned.calls.stops, 0, "Unconfirmed abandoned (score=live) must stay active for PL-06 resume");
    await React.act(async () => {
      abandoned.calls.send({
        match: "m_term02",
        revision: 5,
        families: ["score"],
      });
    });
    assert.equal(abandoned.calls.stops, 1, "Confirmed abandoned (score=core) must unsubscribe WebSocket immediately");
    assert.equal(getState()?.status, "abandoned");
    await clock.advanceBy(120_000);
    await turn(doc, "hidden");
    await turn(doc, "visible");
    assert.equal(abandoned.calls.reads, 1, "Confirmed abandoned match must not keep polling every 30s");
    assert.equal(abandoned.calls.subscriptions, 1, "Confirmed abandoned match must not reopen WebSocket on visibilitychange");
  });
});

test("L8e: default useLiveMatch preserves MatchDetail family-by-family handoff; scoreOnly quiesces on score=core; no post-stop fetch on buffered gap", async () => {
  // 1) Default mode (MatchDetail): score=core alone MUST NOT stop while events/stats are still live.
  const scoreConfirmed = () => ({
    ...snapshot("m_handoff", 5, { minute: 90, home: 2, away: 1 }),
    status: "finished",
    families: { score: "core", events: "live", stats: "live" },
  });
  const detail = handoff(scoreConfirmed);
  await mountHook(detail.client, async ({ render, getState }) => {
    await render("m_handoff", true);
    assert.equal(detail.calls.reads, 1);
    assert.equal(detail.calls.stops, 0, "Default useLiveMatch MUST stay alive while events/stats are still live");
    await React.act(async () => {
      detail.calls.send({ match: "m_handoff", revision: 6, families: ["score", "events"] });
    });
    assert.equal(detail.calls.stops, 0, "Still waiting for stats=core");
    await React.act(async () => {
      detail.calls.send({ match: "m_handoff", revision: 7, families: ["score", "events", "stats"] });
    });
    assert.equal(detail.calls.stops, 1, "Stops once all three families reach core");
    assert.equal(getState()?.families?.stats, "core");
  });

  // 2) scoreOnly mode (ComingTick): stops immediately when score=core even if stats/events are live.
  const ticker = handoff(scoreConfirmed);
  await mountHook(ticker.client, async ({ render }) => {
    await render("m_handoff", true, { scoreOnly: true });
    assert.equal(ticker.calls.stops, 1, "scoreOnly ticker card stops immediately once score=core");
  });

  // 3) Post-stop fetch leak guard: WS buffers rev 12 while readLive() resolves with settled rev 10 -> ZERO post-stop reads!
  const initial = Promise.withResolvers();
  const gap = handoff((attempt) => attempt === 1 ? initial.promise : null);
  await mountHook(gap.client, async ({ render, clock }) => {
    await render("m_gapstop", true, { scoreOnly: true });
    assert.equal(gap.calls.reads, 1);
    // Buffer rev 12 while initial readLive is still in flight
    await React.act(async () => {
      gap.calls.send({ type: "state", match: "m_gapstop", revision: 12, status: "finished", minute: 90, score: { home: 2, away: 1 } });
    });
    // Resolve initial readLive with settled rev 10 (causes set(next) -> stop())
    await React.act(async () => {
      initial.resolve({
        ...snapshot("m_gapstop", 10, { minute: 90, home: 2, away: 1 }),
        status: "finished",
        families: { score: "core", events: "core", stats: "core" },
      });
    });
    await clock.advanceBy(10_000);
    assert.equal(gap.calls.stops, 1);
    assert.equal(gap.calls.reads, 1, "MUST NOT trigger a post-stop readLive() or retry timer after terminal quiescence");
  });

  // 4) onMessage settling with a buffered higher rev MUST NOT trigger a post-stop readLive()!
  const msg = handoff(() => ({
    ...snapshot("m_msggap", 5, { minute: 90, home: 2, away: 1 }),
    status: "finished",
    families: { score: "live", events: "live", stats: "live" },
  }));
  await mountHook(msg.client, async ({ render, clock }) => {
    await render("m_msggap", true, { scoreOnly: true });
    assert.equal(msg.calls.reads, 1);
    // Revision 8 is still pending when revision 6 settles the match.
    await React.act(async () => {
      msg.calls.send({ type: "state", match: "m_msggap", revision: 8, status: "finished", minute: 90, score: { home: 2, away: 1 } });
    });
    const readsBeforeSettle = msg.calls.reads;
    await React.act(async () => {
      msg.calls.send({ match: "m_msggap", revision: 6, families: ["score"] });
    });
    await clock.advanceBy(10_000);
    assert.equal(msg.calls.stops, 1);
    assert.equal(msg.calls.reads, readsBeforeSettle, "onMessage terminal quiescence MUST NOT fire a post-stop readLive() for buffered gap");
  });

  // 5) PR #392 Codex P2: full-detail MatchDetail subscriber refreshes authoritative corrected score on families-only handoff before settling!
  const corrected = handoff((attempt) => {
    const source = attempt === 1 ? "live" : "core";
    return {
      ...snapshot("m_corr01", attempt === 1 ? 4 : 5, { minute: 90, home: attempt === 1 ? 2 : 1, away: 1 }),
      status: "finished",
      families: { score: source, events: source, stats: source },
    };
  });
  await mountHook(corrected.client, async ({ render, getState }) => {
    await render("m_corr01", true);
    assert.deepEqual(getState()?.score, { home: 2, away: 1 });
    await React.act(async () => {
      corrected.calls.send({ match: "m_corr01", revision: 5, families: ["score", "events", "stats"] });
    });
    assert.equal(corrected.calls.reads, 2, "full-detail subscriber must refresh authoritative corrected score before settling");
    assert.deepEqual(getState()?.score, { home: 1, away: 1 });
    assert.equal(corrected.calls.stops, 1, "settles cleanly once corrected rev 5 arrives");
  });
});

for (const scoreOnly of [false, true]) {
  for (const gap of [false, true]) {
    test(`a queued score handover verifies the final result after ${gap ? "a missing delta" : "the opening read"} (${scoreOnly ? "ticker" : "detail"})`, async () => {
      const match = "m_corr02";
      const initial = Promise.withResolvers();
      const old = {
        ...snapshot(match, 4, { minute: 90, home: 2, away: 1 }),
        status: "finished",
      };
      const final = {
        ...snapshot(match, 5, { minute: 90, home: 1, away: 1 }),
        status: "finished",
        families: { score: "core", events: "live", stats: "live" },
      };
      let stops = 0, send;
      const reads = [];
      const read = (force) => {
        reads.push(force);
        return [initial.promise, old, final][reads.length - 1];
      };
      const client = {
        ...realLiveClient,
        peekLiveConfig: () => null,
        loadLiveConfig: async () => CONFIG,
        readLive: async () => read("detail"),
        readLiveScores: async ({ force }) => ({ matches: { [match]: await read(force) } }),
        subscribeLive: (_, listener) => {
          send = listener;
          return () => { stops++; };
        },
      };
      await mountHook(client, async ({ render, getState, clock, states }) => {
        await render(match, true, { scoreOnly });
        await React.act(async () => {
          send({ match, revision: 5, families: ["score"] });
          send({ match, revision: 6, families: ["score", "events", "stats"] });
          initial.resolve(gap ? snapshot(match, 3) : old);
        });
        if (gap) {
          // A cached read can be one revision short of the handover.
          assert.equal(reads.length, 3);
        } else {
          assert.equal(stops, 0);
          await clock.advanceBy(2500);
        }
        await clock.advanceBy(90_000);
        assert.deepEqual(reads, scoreOnly ? [false, true, true] : ["detail", "detail", "detail"]);
        assert.equal(stops, 1);
        assert.equal(getState()?.revision, 6);
        assert.deepEqual(getState()?.score, { home: 1, away: 1 });
        assert.ok(!states.some((s) => s?.families.score === "core" && s.score.home === 2));
      });
    });
  }
}

// docs/FAILURE_MODES_SITE_SPEED.md, RD-3. With the live off (or its settings out of reach) each turn is a request.
for (const [file, watched] of [
  ["hooks/useLiveMatch.js", "m_live01"],
  ["hooks/useLiveScores.js", ["m_live01"]],
])
  test(`${file}: a hidden tab does not ask for the live's settings, and asks at once when it is seen again`, async () => {
    let asked = 0;
    const stub = { ...realLiveClient, peekLiveConfig: () => null, loadLiveConfig: async () => ((asked += 1), null) };
    await mountHook(
      stub,
      async ({ render, unmount, clock, doc }) => {
        doc.visibilityState = "hidden";
        await render(watched, true);
        assert.equal(asked, 0);
        await turn(doc, "visible");
        assert.equal(asked, 1);
        await clock.advanceBy(30_000);
        assert.equal(asked, 2);
        // A quick look elsewhere changes nothing.
        await turn(doc, "hidden");
        await turn(doc, "visible");
        assert.equal(asked, 2);
        await turn(doc, "hidden");
        await clock.advanceBy(300_000);
        assert.equal(asked, 2);
        await turn(doc, "visible");
        assert.equal(asked, 3);
        await clock.advanceBy(30_000);
        assert.equal(asked, 4);
        await unmount();
        await turn(doc, "visible");
        await clock.advanceBy(60_000);
        assert.equal(asked, 4);
      },
      file,
    );
  });

test("hooks/useLiveScores.js: the events of the matches asked for stay from one poll to the next, each read once", async () => {
  const goal = { seq: 1, revision: 4, type: "goal", minute: 12, period: "first_half", teamId: "t_a", player: "p_a", relatedPlayer: null, cancelled: false };
  const ids = ["m_live01", "m_live02"], reads = [], subs = new Map();
  let feed = snapshot("m_live01", 4, { home: 1, events: [goal] });
  // What GET /live/scores says of a match: everything but its events and its figures.
  const score = ({ events, stats, ...rest }) => rest;
  const stub = {
    ...realLiveClient,
    peekLiveConfig: () => CONFIG,
    loadLiveConfig: async () => CONFIG,
    readLiveScores: async () => ({ matches: { m_live01: score(feed), m_live02: score(snapshot("m_live02", 7)) } }),
    readLive: async (id) => (reads.push(id), feed),
    subscribeLive: (id, onMessage) => (subs.set(id, onMessage), () => {}),
  };
  await mountHook(
    stub,
    async ({ render, getState, states, clock }) => {
      const held = () => [getState().m_live01.revision, getState().m_live01.events?.map((e) => e.seq)];
      await render(ids, true);
      await clock.advanceBy(60_000);
      assert.deepEqual([held(), reads], [[4, undefined], []], "a list that shows no event reads none");

      await render(ids, true, ["m_live01"]);
      assert.deepEqual([held(), reads], [[4, [1]], ["m_live01"]]);
      const shown = states.length;
      feed = { ...feed, revision: 5, events: [goal, { ...goal, seq: 2, revision: 5 }] };
      await React.act(async () => subs.get("m_live01")(delta("m_live01", 5, { home: 2, events: [{ ...goal, seq: 2 }] })));
      await clock.advanceBy(90_000);
      assert.deepEqual([held(), reads.length], [[5, [1, 2]], 1], "the socket's own events need no other read");

      feed = { ...feed, revision: 8, events: [...feed.events, { ...goal, seq: 3, revision: 8 }] };
      await clock.advanceBy(30_000);
      assert.deepEqual([held(), reads.length], [[8, [1, 2, 3]], 2], "revisions the socket missed are read again, once");
      await clock.advanceBy(60_000);
      await render([...ids, "m_live03"], true, ["m_live01"]);
      assert.equal(reads.length, 2, "another match that begins has nothing read again");
      assert.ok(states.slice(shown).every((state) => state.m_live01.events.length), "never without its events in between");
      assert.equal(getState().m_live02.events, undefined);
    },
    "hooks/useLiveScores.js",
  );
});

test("hooks/useLiveScores.js: restarting live tracking discards goals and their revision", async () => {
  const id = "m_live01";
  let score = { match: id, generation: 1, revision: 1, status: "in_play", score: { home: 1, away: 0 } };
  const reads = [];
  const stub = {
    ...realLiveClient,
    peekLiveConfig: () => CONFIG,
    loadLiveConfig: async () => CONFIG,
    readLiveScores: async () => ({ matches: { [id]: score } }),
    readLive: async () => {
      reads.push(score.generation);
      return { ...score, events: score.generation === 1 ? [{ seq: 1, type: "goal" }] : [] };
    },
    subscribeLive: () => () => {},
  };
  await mountHook(
    stub,
    async ({ render, getState, clock }) => {
      await render([id], true, [id]);
      assert.equal(getState()[id].events[0].type, "goal");
      score = { match: id, generation: 2, revision: 0, status: "scheduled", score: null };
      await clock.advanceBy(30_000);
      assert.deepEqual(getState()[id], score);
      assert.deepEqual(reads, [1]);
      score = { ...score, revision: 1, status: "in_play", score: { home: 0, away: 0 } };
      await clock.advanceBy(60_000);
      assert.deepEqual(getState()[id], { ...score, events: [], eventsAt: 1 });
      assert.deepEqual(reads, [1, 2]);
    },
    "hooks/useLiveScores.js",
  );
});

test("hooks/useLiveScores.js: a full Saturday is followed match by match, and past the bound the caller's first ones are", async () => {
  // 108 matches in their live window at once on 31 October 2026; the ids' own order says nothing of which ones matter.
  const ids = Array.from({ length: 170 }, (_, i) => `m_${String(999_999 - i)}`);
  let open = [];
  const stub = {
    ...realLiveClient,
    peekLiveConfig: () => CONFIG,
    loadLiveConfig: async () => CONFIG,
    readLiveScores: async () => ({ matches: {} }),
    subscribeLive: (id) => (open.push(id), () => (open = open.filter((other) => other !== id))),
  };
  await mountHook(
    stub,
    async ({ render }) => {
      await render(ids.slice(0, 108));
      assert.equal(new Set(open).size, 108);
      const before = open;
      await render(ids.slice(0, 108).reverse());
      assert.equal(open, before, "another order of the same matches subscribes nothing again");
      await render(ids, true, [ids[169]]);
      assert.ok(open.length < 200, "AppSync takes 200 subscriptions per connection");
      assert.deepEqual(open, [ids[169], ...ids.slice(0, open.length - 1)], "a match whose events are shown, then the caller's order");
      const selected = ids.slice(85);
      await render([...selected, ...ids.slice(0, 85)], true, [ids[169]]);
      assert.equal(open.length, 150);
      assert.ok(selected.every((id) => open.includes(id)), "all 85 fixtures on the newly selected day have subscriptions");
      await render(ids, true, [ids[169]]);
      assert.deepEqual(new Set(open), new Set([ids[169], ...ids.slice(0, 149)]), "the match showing events retains priority on return");
    },
    "hooks/useLiveScores.js",
  );
});

test("hooks/useLiveScores.js: a match whose subscription AppSync refuses follows the 30 s read, the others the socket", async () => {
  const { sockets, Socket } = recordingSockets();
  const ids = ["m_live01", "m_live02", "m_live03"];
  const feed = Object.fromEntries(ids.map((id) => [id, snapshot(id, 1)]));
  let configs = 0;
  const stub = {
    ...realLiveClient,
    peekLiveConfig: () => CONFIG,
    loadLiveConfig: async () => ((configs += 1), CONFIG),
    readLiveScores: async () => ({ matches: { ...feed } }),
    subscribeLive: (id, onMessage, options) =>
      realLiveClient.subscribeLive(id, onMessage, { ...options, WebSocketImpl: Socket, onlineTarget: null }),
  };
  await mountHook(
    stub,
    async ({ render, getState, clock }) => {
      await render(ids);
      const [socket] = sockets;
      socket.onopen();
      socket.says({ type: "connection_ack" });
      const sub = (id) => socket.sent.find((m) => m.type === "subscribe" && m.channel.endsWith(id.replace("_", "-"))).id;
      const goal = (id) => {
        feed[id] = snapshot(id, 2, { home: 1 });
        return React.act(async () => socket.says({ type: "data", id: sub(id), event: JSON.stringify(delta(id, 2, { home: 1 })) }));
      };
      const errors = [{ errorType: "MaxSubscriptionsReachedError", message: "Max number of 200 subscriptions reached" }];
      const scores = () => ids.map((id) => getState()[id].score.home);

      await React.act(async () => socket.says({ type: "subscribe_error", id: sub("m_live03"), errors }));
      await goal("m_live01");
      assert.deepEqual(scores(), [1, 0, 0], "the others go on");
      await goal("m_live03");
      assert.deepEqual(scores(), [1, 0, 0]);
      await clock.advanceBy(30_000);
      assert.deepEqual(scores(), [1, 0, 1], "the refused one at the next read");
      assert.deepEqual([sockets.length, socket.readyState, configs], [1, 1, 2], "same connection, no more reads of the settings");
    },
    "hooks/useLiveScores.js",
  );
});
