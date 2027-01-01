// A short failure of the API must not empty a page that was good (docs/FAILURE_MODES_SITE_SPEED.md, KP-1 to KP-14).
// Written before the code: on main, a page made again during an outage came without its data, and was kept so.
import test from "node:test";
import assert from "node:assert/strict";
import { AsyncLocalStorage } from "node:async_hooks";

// As Next's server does before anything else is loaded: its storages are made from it.
globalThis.AsyncLocalStorage ??= AsyncLocalStorage;
const { workAsyncStorage } =
  await import("../dashboard/node_modules/next/dist/server/app-render/work-async-storage.external.js");
const { workUnitAsyncStorage } =
  await import("../dashboard/node_modules/next/dist/server/app-render/work-unit-async-storage.external.js");
const { unstable_cache } =
  await import("../dashboard/node_modules/next/cache.js");
const { KEPT_GRACE_MS, pageReader, pageReads, readBeside } =
  await import("../dashboard/frontend/src/server/page-read.js");
const { runWithDeadline } =
  await import("../dashboard/frontend/src/server/bootstrap-deadline.js");
const { prepareEntityBootstrap } =
  await import("../dashboard/frontend/src/server/entity-bootstrap.js");
const { prepareDirectoryBootstrap } =
  await import("../dashboard/frontend/src/server/directory-bootstrap.js");
const { prepareHomeBootstrap } =
  await import("../dashboard/frontend/src/server/home-bootstrap.js");
const { officialTable, pointsTaken } =
  await import("../dashboard/frontend/src/server/points-taken.js");

const ORIGIN = "https://api.test";

/**
 * Next's own `unstable_cache`, as a static page being made runs it, over a store kept from one making to the next.
 * `answersIn(n)`: how long the store takes for the nth question of a making. `hosted`: it says itself that an answer is
 * old, once its own time is past, as the hosting's does. `host`: the store itself, for the reads with `last`; `written`
 * lists what was put there.
 */
function site({ answersIn, hosted } = {}) {
  const store = new Map();
  let clock = 0,
    questions = 0;
  const incrementalCache = {
    generateSimpleCacheKey: async (key) => key,
    get: async (key, { revalidate }) => {
      const entry = store.get(key);
      if (answersIn)
        await new Promise((done) => setTimeout(done, answersIn(questions++)));
      return (
        entry && {
          value: entry.value,
          isStale:
            clock - entry.at >
            (hosted ? entry.value.revalidate : revalidate) * 1000,
        }
      );
    },
    set: async (key, value) => void store.set(key, { value, at: clock }),
  };
  const written = [];
  return {
    store,
    written,
    host: {
      get: async (key) => {
        if (answersIn)
          await new Promise((done) => setTimeout(done, answersIn(questions++)));
        const entry = store.get(key);
        return entry && clock - entry.at <= entry.ttl * 1000
          ? JSON.parse(entry.value)
          : null;
      },
      set: async (key, value, { ttl }) => {
        written.push(key);
        store.set(key, { value: JSON.stringify(value), at: clock, ttl });
      },
    },
    /** Later, by the cache's clock. */
    later: (ms) => (clock += ms),
    make: async (work) => {
      const page = { incrementalCache, route: "/loc/[lang]/matchs/e/[id]" };
      questions = 0;
      const made = await workAsyncStorage.run(page, () =>
        workUnitAsyncStorage.run(
          { type: "prerender-legacy", revalidate: 300, tags: null },
          work,
        ),
      );
      await Promise.all(Object.values(page.pendingRevalidates || {}));
      return made;
    },
  };
}

/** The API's answers, one function for all addresses; `asked` lists what it was asked. */
async function withApi(answer, run) {
  const real = globalThis.fetch,
    log = console.error,
    asked = [];
  globalThis.fetch = async (url, init) => {
    asked.push({ url: String(url), init });
    init.signal?.throwIfAborted();
    return new Promise((resolve, reject) => {
      init.signal?.addEventListener("abort", () => reject(init.signal.reason), {
        once: true,
      });
      Promise.resolve()
        .then(() => answer(String(url)))
        .then(resolve, reject);
    });
  };
  // Next writes each failed renewal in the log.
  console.error = () => {};
  try {
    return await run(asked);
  } finally {
    globalThis.fetch = real;
    console.error = log;
  }
}

const reader = (options = {}) =>
  pageReader({
    origin: ORIGIN,
    headers: () => ({}),
    budgetMs: 500,
    revalidate: 60,
    keep: unstable_cache,
    ...options,
  });
const DOWN = () =>
  new Response('{"error":"DATA_UNAVAILABLE"}', { status: 503 });

test("KP-1, KP-2, KP-7: cache only the answer, reuse it through an outage and refresh it on recovery", async () => {
  const next = site(),
    key = "secret-".repeat(6),
    read = reader({ headers: () => ({ "X-Vega-Edge-Key": key }) });
  const page = (answer) =>
    withApi(answer, () => next.make(() => read("/api/x")));
  await withApi(
    () => Response.json({ n: 1 }),
    async (asked) => {
      assert.deepEqual(await next.make(() => read("/api/x")), { n: 1 });
      assert.equal(asked[0].init.headers["X-Vega-Edge-Key"], key);
      assert.equal(next.store.size, 1);
      assert.ok(!JSON.stringify([...next.store]).includes(key));
      next.later(59_000);
      assert.deepEqual(await next.make(() => read("/api/x")), { n: 1 });
      assert.equal(asked.length, 1);
    },
  );
  next.later(2_000);
  for (const failure of [
    DOWN,
    () => new Response("", { status: 500 }),
    () => new Response("slow down", { status: 429 }),
    // The door before the API, or its key while it changes: nothing about the address.
    () => new Response("", { status: 401 }),
    () => new Response("", { status: 403 }),
    () => new Response('{"n":', { status: 200 }),
    () => Promise.reject(new TypeError("fetch failed")),
  ])
    assert.deepEqual(await page(failure), { n: 1 });
  assert.deepEqual(await page(() => Response.json({ n: 2 })), { n: 2 });
});

test("KP-3: nothing kept, the failure stays a failure (a first visit, a build without the API)", async () => {
  const next = site(),
    read = reader();
  await withApi(DOWN, () =>
    assert.rejects(
      next.make(() => read("/api/x")),
      /503/,
    ),
  );
  assert.equal(next.store.size, 0, "a failure is never kept");
});

test("KP-4: what the API says of an address replaces what was kept", async () => {
  const next = site(),
    read = reader();
  const page = (answer) =>
    withApi(answer, () => next.make(() => read("/api/x")));
  await page(() => Response.json({ n: 1 }));
  next.later(61_000);
  assert.equal(await page(() => new Response("{}", { status: 404 })), null);
  assert.equal(await page(DOWN), null, "the match withdrawn stays withdrawn");
  next.later(61_000);
  await assert.rejects(
    page(() => new Response("{}", { status: 400 })),
    /400/,
  );
});

test("KP-5: a page given old answers says so, with the oldest one's time", async () => {
  const next = site(),
    now = Date.now(),
    seen = [];
  const old = now - 3_600_000;
  const read = reader({
    keep: (ask, key, options) => async () => {
      const answer = await unstable_cache(ask, key, options)();
      return key[1].endsWith("/old") ? { ...answer, at: old } : answer;
    },
  });
  await withApi(
    () => Response.json({ n: 1 }),
    () =>
      next.make(async () => {
        const page = pageReads(read, now);
        await page.read("/api/new");
        assert.equal(page.madeAt(), now);
        await page.read("/api/old", {
          onHeaders: (headers) => seen.push(headers.get("date")),
        });
        assert.equal(page.madeAt(), old);
      }),
  );
  assert.deepEqual(seen, [null]);
});

test("KP-6: the answer's own dates are kept with it", async () => {
  const next = site(),
    read = reader(),
    date = "Thu, 24 Dec 2026 20:00:00 GMT";
  const page = (answer) =>
    withApi(answer, () =>
      next.make(async () => {
        let seen;
        await read("/api/x", {
          onHeaders: (headers) =>
            (seen = [headers.get("date"), headers.get("age")]),
        });
        return seen;
      }),
    );
  const first = await page(() =>
    Response.json({ n: 1 }, { headers: { date, age: "12" } }),
  );
  assert.deepEqual(first, [date, "12"]);
  next.later(61_000);
  assert.deepEqual(await page(DOWN), first);
});

test("KP-8: a slow API: the page is made with what was kept, within its budget and the grace", async () => {
  const next = site(),
    read = reader();
  const page = (answer) =>
    withApi(answer, () =>
      next.make(() =>
        runWithDeadline(
          // The second address depends on the first answer, as a club's exact read on its manifest.
          async (signal) => {
            const { n } = await read("/api/x", { signal });
            return [n, await read(`/api/y?n=${n}`, { signal })];
          },
          80,
          null,
          { graceMs: KEPT_GRACE_MS },
        ),
      ),
    );
  const good = await page((url) =>
    Response.json(url.includes("/y") ? { y: 1 } : { n: 1 }),
  );
  assert.deepEqual(good, [1, { y: 1 }]);
  next.later(61_000);
  const started = Date.now();
  assert.deepEqual(await page(() => new Promise(() => {})), good);
  assert.ok(
    Date.now() - started < 80 + KEPT_GRACE_MS,
    "the second read does not start a budget of its own",
  );
});

test("KP-9: a slow API and nothing kept: the page does not wait for the grace", async () => {
  const next = site(),
    read = reader(),
    started = Date.now();
  const made = await withApi(
    () => new Promise(() => {}),
    () =>
      next.make(() =>
        runWithDeadline((signal) => read("/api/x", { signal }), 60, "empty", {
          graceMs: 5_000,
        }),
      ),
  );
  assert.equal(made, "empty");
  assert.ok(Date.now() - started < 1_000);
  // Work that hears nothing is still cut, at the end of the grace.
  assert.equal(
    await runWithDeadline(() => new Promise(() => {}), 20, "empty", {
      graceMs: 20,
    }),
    "empty",
  );
});

test("KP-11: what is kept names its format: another one is never read as this one", async () => {
  const keys = [];
  const kept = [];
  const read = reader({
    keep: (ask, key) => async () => {
      keys.push(key);
      const answer = await ask();
      kept.push(Object.keys(answer));
      return answer;
    },
  });
  await withApi(
    () => Response.json({ n: 1 }),
    () => read("/api/x"),
  );
  // Another list of fields needs another number: a deployment reads what the one before it kept.
  assert.deepEqual(kept, [["at", "status", "date", "age", "body"]]);
  assert.deepEqual(keys, [["page-1", `${ORIGIN}/api/x`]]);
});

const MANIFEST = {
  storage: "aws-relational",
  publicationVersion: "77",
  retrievedAt: "2026-12-24T12:00:00Z",
  defaultSeason: "2026/2027",
  capabilities: {
    compactReads: { home: true, club: true, player: true, clubs: true },
    versionedReads: { home: true, club: true, player: true, clubs: true },
    actorSummary: true,
  },
  competitions: [{ id: "l_3FJFUl", name: "Ligue 1", country: "FRA" }],
  seasons: [{ id: "2026/2027", chunks: [{ leagueId: "l_3FJFUl" }] }],
};
const MATCH = {
  id: "m_111111",
  status: "finished",
  season: "2026/2027",
  date: "2026-10-12",
  league: "Ligue 1",
  home: { id: "t_0tnX1I", name: "Paris SG", score: 2 },
  away: { id: "t_222222", name: "Lyon", score: 0 },
};
const answers = (url) =>
  url.endsWith("/api/dashboard/manifest")
    ? Response.json(MANIFEST)
    : /\/api\/matches\/[^/]+\/summary$/.test(url)
      ? Response.json({ data: { match: MATCH } })
      : /\/api\/read\/(home|clubs|club)\?/.test(url)
        ? Response.json({
            data: {
              matches: [],
              teams: [{ id: "t_0tnX1I", name: "Paris SG" }],
            },
            meta: { generation: "77" },
            pagination: { pages: 1 },
          })
        : new Response("{}", { status: 404 });

test("KP-10: a match's, a club's, a list's page and the home, made during an outage, are the ones made before it", async () => {
  // The three bootstraps read with Next's cache only where Next runs them.
  const prior = process.env.NEXT_RUNTIME;
  process.env.NEXT_RUNTIME = "nodejs";
  try {
    const now = Date.now();
    const pages = {
      match: (at) =>
        prepareEntityBootstrap(
          "match",
          new URLSearchParams("id=m_111111"),
          undefined,
          at,
        ),
      club: (at) =>
        prepareEntityBootstrap(
          "club",
          new URLSearchParams("id=t_0tnX1I&season=2026/2027"),
          undefined,
          at,
        ),
      clubs: (at) => prepareDirectoryBootstrap("clubs", undefined, at),
      home: (at) =>
        prepareHomeBootstrap(
          new URLSearchParams("season=2026/2027"),
          null,
          undefined,
          at,
        ),
    };
    for (const [name, make] of Object.entries(pages)) {
      const next = site();
      const good = await withApi(answers, () => next.make(() => make(now)));
      assert.ok(good?.resources?.manifest, name);
      assert.equal(good.createdAt, now, name);
      next.later(3_600_000);
      const kept = await withApi(DOWN, () => next.make(() => make(now)));
      assert.deepEqual(kept, good, name);
    }
    assert.equal(
      await withApi(DOWN, () => site().make(() => pages.match(now))),
      null,
      "nothing kept: as before",
    );
  } finally {
    if (prior === undefined) delete process.env.NEXT_RUNTIME;
    else process.env.NEXT_RUNTIME = prior;
  }
});

test("KP-12: the key names the address and the format, never the code, whose letters each build changes", async () => {
  const next = site(),
    read = reader();
  await withApi(
    () => Response.json({ n: 1 }),
    () => next.make(() => read("/api/x")),
  );
  assert.deepEqual(
    [...next.store.keys()],
    [`page-read-page-1,${ORIGIN}/api/x-[]`],
  );
});

test("KP-13: a look at what is kept never stands for its renewal, whichever of the two the store answers first", async (t) => {
  const HOUR = 3600_000;
  const READ = {
    waitMs: 60,
    bareMs: 400,
    budgetMs: 500,
    keptS: 3600,
    revalidate: 300,
  };
  t.mock.timers.enable({
    apis: ["Date"],
    now: Date.parse("2026-12-29T12:00Z"),
  });
  // `now`: made for the first time since a publication, a page uses what is kept at once.
  for (const now of [false, true])
    for (const readFirst of [true, false]) {
      const next = site({
        hosted: true,
        answersIn: (n) => ((n === 0) === readFirst ? 0 : 20),
      });
      const page = (answer, options) =>
        withApi(answer, () =>
          next.make(() =>
            readBeside(reader({ store: next.host }), "/api/x", READ)(options),
          ),
        );
      const later = (ms) => {
        next.later(ms);
        t.mock.timers.tick(ms);
      };
      const says = `now ${now}, the read first ${readFirst}`;
      await page(() => Response.json({ n: 1 }));
      // Older than a page may use: only its renewal gives the page its content back.
      later(2 * HOUR);
      assert.deepEqual(
        await page(() => Response.json({ n: 2 }), { now }),
        { n: 2 },
        says,
      );
      // Two makings on, a page made while the API is down has it.
      later(HOUR / 4);
      await page(() => Response.json({ n: 3 }));
      later(HOUR / 4);
      await page(() => Response.json({ n: 4 }));
      later(HOUR / 4);
      const down = await page(DOWN, { now });
      assert.ok(down?.n >= 3, `${says}: ${JSON.stringify(down)}`);
    }
});

test("KP-14: an answer a page can take before its renewal is written once, and not again while it is recent", async (t) => {
  const READ = { waitMs: 60, budgetMs: 500, keptS: 3600, revalidate: 300 };
  t.mock.timers.enable({ apis: ["Date"], now: Date.parse("2026-12-29T12:00Z") });
  const next = site();
  let n = 0;
  const make = (options) =>
    withApi(
      () => Response.json({ n: ++n }),
      () =>
        next.make(() =>
          readBeside(reader({ store: next.host }), "/api/x", READ)(options),
        ),
    );
  const later = (ms) => {
    next.later(ms);
    t.mock.timers.tick(ms);
  };
  assert.deepEqual(await make(), { n: 1 });
  assert.equal(next.store.size, 1, "one copy");
  later(299_000);
  assert.deepEqual(await make(), { n: 1 });
  assert.equal(next.written.length, 1);
  later(2_000);
  assert.deepEqual(await make(), { n: 2 });
  assert.equal(next.written.length, 2);
  // Made for the first time since a publication: what is kept, at once, and its renewal for the next making.
  later(400_000);
  assert.deepEqual(await make({ now: true }), { n: 2 });
  await new Promise((done) => setImmediate(done));
  assert.deepEqual(await make(), { n: 3 });
  assert.deepEqual([next.store.size, next.written.length], [1, 3]);
});

test("a fresh cache hit keeps the original reading time for a page's own display limit", async (t) => {
  const at = Date.parse("2027-02-10T12:00Z");
  t.mock.timers.enable({ apis: ["Date"], now: at });
  const next = site();
  const read = reader({ store: next.host });
  const make = async (revalidate) => {
    let oldest = Date.now();
    const body = await readBeside(read, `/api/snapshot-${revalidate}`, {
      waitMs: 30, budgetMs: 500, keptS: 3600, revalidate,
    })({ onAt: (stamp) => (oldest = Math.min(oldest, stamp)) });
    assert.deepEqual(body, { n: 1 });
    return oldest;
  };
  await withApi(() => Response.json({ n: 1 }), async (asked) => {
    await make(60);
    await make(300);
    t.mock.timers.tick(59_000);
    assert.equal(await make(60) + 120_000, at + 120_000);
    t.mock.timers.tick(240_000);
    assert.equal(await make(300) + 12 * 3600_000, at + 12 * 3600_000);
    assert.equal(asked.length, 2);
  });
});

test("a refused standings read is still unknown on replay; a 404 confirms no deductions", async () => {
  for (const status of [400, 409, 404]) {
    const next = site();
    const read = reader({ store: next.host });
    const path = "/api/standings?competition=l_3FJFUl&season=2026%2F2027";
    await withApi(() => new Response(null, { status }), async () => {
      const request = read(path, { last: true });
      if (status === 404) assert.equal(await request, null);
      else await assert.rejects(request, new RegExp(String(status)));
      const table = officialTable(read, "l_3FJFUl", "2026/2027", { current: true });
      const result = await pointsTaken(table, 100);
      assert.deepEqual(result, status === 404 ? new Map() : null);
      assert.equal((await read.kept(path, 60))?.body, status === 404 ? null : undefined);
    });
  }
});

test("a recent cached official table still supplies positions until its own deadline", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: Date.parse("2027-02-10T12:00Z") });
  const next = site();
  const read = reader({ store: next.host });
  const standings = { source: "SportScore", tables: [{ rows: [{ id: "t_aaaaa1", position: 2 }] }] };
  await withApi(() => Response.json(standings), async (asked) => {
    for (const age of [0, 59_000]) {
      t.mock.timers.tick(age);
      const table = officialTable(read, "l_3FJFUl", "2026/2027", { current: true, revalidate: 60 });
      let fresh;
      await pointsTaken(table, 100, (body) => (fresh = body));
      assert.deepEqual(fresh, standings);
    }
    assert.equal(asked.length, 1);
  });
});

test("KP-15: an answer that does not say what the page asks of it leaves the last one that does in its place", async (t) => {
  const says = (body) => body.taken !== undefined;
  const READ = { waitMs: 60, budgetMs: 500, keptS: 3600, revalidate: 300, says };
  t.mock.timers.enable({ apis: ["Date"], now: Date.parse("2026-12-29T12:00Z") });
  const next = site();
  const asked = [];
  const make = (body, options) =>
    withApi(
      () => (asked.push(body), Response.json(body)),
      () =>
        next.make(() =>
          readBeside(reader({ store: next.host }), "/api/x", READ)(options),
        ),
    );
  const later = (ms) => {
    next.later(ms);
    t.mock.timers.tick(ms);
  };
  const sure = { sure: true };
  const SAID = { n: 1, taken: 4 }, MUTE = { n: 2 };
  assert.deepEqual(await make(SAID, sure), SAID);
  later(400_000);
  assert.deepEqual(await make(MUTE, sure), SAID);
  // Whoever does not need it said has the new answer, and does not put it in the other's place.
  assert.deepEqual(await make(MUTE), MUTE);
  assert.deepEqual(await make(MUTE, { now: true, ...sure }), SAID);
  assert.equal(next.written.length, 1);
  // Too old for the page: it goes without, and has the first answer that says it.
  later(2 * 3600_000);
  assert.equal(await make(MUTE, sure), undefined);
  assert.deepEqual(await make({ n: 3, taken: 0 }, sure), { n: 3, taken: 0 });
  assert.equal(next.written.length, 2);

  // None ever said it: the last one is kept, and the API asked again for one that does.
  const bare = site();
  const first = (body, options) =>
    withApi(
      () => (asked.push(body), Response.json(body)),
      () => bare.make(() => readBeside(reader({ store: bare.host }), "/api/x", READ)(options)),
    );
  assert.equal(await first(MUTE, sure), undefined);
  assert.deepEqual(await first(MUTE, { now: true }), MUTE);
  asked.length = 0;
  assert.deepEqual(await first(SAID, { now: true, ...sure }), SAID);
  assert.deepEqual(asked, [SAID]);
});

test("KP-14: a store that fails or says nothing leaves the page its own read", async () => {
  const broken = {
    get: () => Promise.reject(new Error("store")),
    set: () => Promise.reject(new Error("store")),
  };
  const READ = { waitMs: 60, budgetMs: 500, keptS: 3600 };
  await withApi(
    () => Response.json({ n: 1 }),
    async () =>
      assert.deepEqual(
        await readBeside(reader({ store: broken }), "/api/x", READ)(),
        { n: 1 },
      ),
  );
});

test("KP-6 the origin time survives a cache hit and an outage, including Age without Date", async () => {
  const next = site(),
    then = Math.floor(Date.now() / 1000) * 1000 - 20_000;
  const read = reader({
    keep: (ask, key, options) =>
      unstable_cache(
        async () => ({ ...(await ask()), at: then }),
        key,
        options,
      ),
  });
  const marked = async (response) =>
    withApi(response, () =>
      next.make(async () => {
        const seen = [];
        const page = pageReads(read, Date.now());
        for (const suffix of ["age", "date", "neither"])
          await page.read("/api/" + suffix, {
            onReadAt: (at) => seen.push(at),
          });
        return seen;
      }),
    );
  const first = await marked((url) =>
    Response.json(
      { n: 1 },
      {
        headers: url.endsWith("/age")
          ? { age: "3600" }
          : url.endsWith("/date")
            ? { date: new Date(then - 86_400_000).toUTCString(), age: "3" }
            : {},
      },
    ),
  );
  assert.deepEqual(first, [then - 3600_000, then - 86_400_000, then]);
  assert.deepEqual(await marked(DOWN), first);
  next.later(61_000);
  assert.deepEqual(await marked(DOWN), first);
});
