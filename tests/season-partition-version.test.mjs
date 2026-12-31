import test from "node:test";
import assert from "node:assert/strict";
import {
  loadSeason,
  readPages,
} from "../dashboard/frontend/src/season_data.js";

const season = "2027/2028";
const league = "l_000001";
const digest = "0123456789abcdef";
const manifest = {
  storage: "aws-relational",
  capabilities: { versionedPartitions: true },
  publicationVersion: "7",
  seasons: [
    { id: season, chunks: [{ leagueId: league, sourceDigest: digest }] },
  ],
};
const page = (generation, id, nextCursor = null) =>
  Response.json({
    data: { fixtures: [{ id }], matches: [], appearances: [] },
    pagination: { generation, nextCursor },
  });

test("each page keeps the edition digest in v and accepts either supported generation", async () => {
  for (const generation of ["7", digest]) {
    const calls = [];
    const fetcher = async (path) => {
      const url = new URL(path, "https://api.test");
      assert.equal(url.pathname, "/api/seasons/partition");
      const params = url.searchParams;
      assert.equal(params.get("season"), season);
      assert.equal(params.get("league"), league);
      assert.equal(params.get("v"), digest);
      calls.push(params.get("cursor"));
      return params.has("cursor")
        ? page(generation, "b")
        : page(generation, "a", "next");
    };
    const result = await loadSeason(manifest, season, fetcher);
    assert.deepEqual(result.fixtures, [{ id: "a" }, { id: "b" }]);
    assert.deepEqual(await loadSeason(manifest, season, fetcher), result);
    assert.deepEqual(calls, [null, "next"]);
  }
});

test("a stale or incomplete traversal cannot fill the partition cache", async () => {
  for (const other of ["8", "a".repeat(16), null]) {
    let calls = 0;
    const fetcher = async () => {
      if (++calls === 1) return page("7", "partial", "next");
      if (calls === 2) return page(other, "wrong");
      return page("7", "complete");
    };
    await assert.rejects(loadSeason(manifest, season, fetcher), /invalide/);
    assert.equal(calls, 2);
    const result = await loadSeason(manifest, season, fetcher);
    assert.deepEqual(result.fixtures, [{ id: "complete" }]);
    assert.equal(calls, 3);
  }
});

test("an unchanged digest cannot join or reuse a read of another publication", async () => {
  let calls = 0;
  const fetcher = async () => {
    const generation = String(7 + calls++);
    return page(generation, generation);
  };
  const load = (publicationVersion) =>
    loadSeason({ ...manifest, publicationVersion }, season, fetcher);
  const [first, second] = await Promise.all([load("7"), load("8")]);
  assert.deepEqual(first.fixtures, [{ id: "7" }]);
  assert.deepEqual(second.fixtures, [{ id: "8" }]);
  assert.deepEqual((await load("9")).fixtures, [{ id: "9" }]);
  await assert.rejects(
    load("7"),
    /invalide/,
    "the superseded copy was released",
  );
  assert.deepEqual((await load("9")).fixtures, [{ id: "9" }]);
  assert.equal(calls, 4);
});

test("other readers and manifests without versioned partitions still require the digest", async () => {
  const fetcher = async () => page("7", "wrong");
  for (const change of [
    { storage: "archive" },
    { capabilities: undefined },
    { capabilities: {} },
    { capabilities: { versionedPartitions: false } },
    { publicationVersion: undefined },
    { publicationVersion: "8" },
  ]) {
    await assert.rejects(
      loadSeason({ ...manifest, ...change }, season, fetcher),
      /invalide/,
    );
  }
  await assert.rejects(
    readPages("/api/seasons/partition", { v: digest }, fetcher, {
      expectedGeneration: "7",
    }),
    /invalide/,
  );
});

test("the two supported labels cannot be mixed within one traversal", async () => {
  let calls = 0;
  const fetcher = async () => {
    if (++calls % 2 === 1) return page("7", "partial", "next");
    return page(digest, "other");
  };
  await assert.rejects(
    loadSeason(manifest, season, fetcher),
    /pendant la lecture/,
  );
  assert.equal(calls, 4, "one restart from the beginning");
});

test("a stale digest is never retried without v, even when the publication matches", async () => {
  const calls = [];
  const fetcher = async (path) => {
    const v = new URL(path, "https://api.test").searchParams.get("v");
    calls.push(v);
    if (v !== digest) return new Response(null, { status: 409 });
    return page("7", "ok");
  };
  const changed = structuredClone(manifest);
  const stale = "f".repeat(16);
  changed.seasons[0].chunks[0].sourceDigest = stale;
  assert.deepEqual((await loadSeason(manifest, season, fetcher)).fixtures, [
    { id: "ok" },
  ]);
  await assert.rejects(loadSeason(changed, season, fetcher), /HTTP 409/);
  assert.deepEqual(calls, [digest, stale, stale]);
});

test("only a well-formed versioned manifest can name the publication separately", async () => {
  for (const publicationVersion of [
    "",
    "007",
    "9223372036854775808",
    7,
    "arbitrary",
  ]) {
    await assert.rejects(
      loadSeason({ ...manifest, publicationVersion }, season, async () =>
        page(publicationVersion, "bad"),
      ),
      /invalide/,
    );
  }
  const older = structuredClone(manifest);
  older.seasons[0].chunks[0].sourceDigest = "legacy";
  await assert.rejects(
    loadSeason(older, season, async () => page("7", "bad")),
    /invalide/,
  );
  assert.deepEqual(
    (await loadSeason(older, season, async () => page("legacy", "ok")))
      .fixtures,
    [{ id: "ok" }],
  );
});

test("late readers share their pending page, then only the newest complete publication stays cached", async () => {
  let calls = 0;
  const first = Promise.withResolvers();
  const fetcher = async () =>
    ++calls === 1 ? first.promise : page("10", "new");
  const order = [];
  const load = async (publicationVersion) => {
    const result = await loadSeason(
      { ...manifest, publicationVersion },
      season,
      fetcher,
    );
    order.push(publicationVersion);
    return result;
  };
  const pending = Promise.all([load("9"), load("9"), load("10"), load("10")]);
  // Release even if a regression makes both publications wait on the first fetch.
  setImmediate(() => first.resolve(page("9", "old")));
  const results = await pending;
  assert.deepEqual(order, ["10", "10", "9", "9"]);
  assert.deepEqual(
    results.map((result) => result.fixtures[0].id),
    ["old", "old", "new", "new"],
  );
  assert.equal(calls, 2);
  await assert.rejects(load("9"), /invalide/, "the older copy was released");
  assert.deepEqual((await load("10")).fixtures, [{ id: "new" }]);
  assert.equal(calls, 3, "the failed stale read did not evict the current one");
});

test("a failed refresh preserves the last completed copy even at the 48-entry bound", async () => {
  let calls = 0;
  const fetcher = async () => {
    calls++;
    return page("7", "kept");
  };
  const load = (n, publicationVersion = "7") => {
    const leagueId = "l_" + String(n + 1).padStart(6, "0");
    const seasons = [
      { id: season, chunks: [{ leagueId, sourceDigest: digest }] },
    ];
    return loadSeason(
      { ...manifest, seasons, publicationVersion },
      season,
      fetcher,
    );
  };
  for (let i = 0; i < 48; i++) await load(i);
  await assert.rejects(load(0, "8"), /invalide/);
  await load(0);
  assert.equal(calls, 49, "publication 7 was still available");
  await load(1);
  assert.equal(
    calls,
    50,
    "the least recently used unrelated partition was released",
  );
});

test("a newer publication releases older digests of just its league and season", async () => {
  let publication = "7";
  const calls = [];
  const fetcher = async (path) => {
    const params = new URL(path, "https://api.test").searchParams;
    const id = [
      params.get("season"),
      params.get("league"),
      params.get("v"),
    ].join("/");
    calls.push(id);
    return page(publication, id);
  };
  const load = (
    sourceDigest,
    publicationVersion,
    leagueId = league,
    id = season,
  ) => {
    const seasons = [{ id, chunks: [{ leagueId, sourceDigest }] }];
    return loadSeason(
      { ...manifest, seasons, publicationVersion },
      id,
      fetcher,
    );
  };
  const other = "a".repeat(16);
  const a = await load(digest, "7");
  const b = await load(other, "7");
  assert.notDeepEqual(
    a.fixtures,
    b.fixtures,
    "even a publication tie must not substitute a different digest",
  );
  assert.deepEqual(await load(digest, "7"), a);
  assert.deepEqual(await load(other, "7"), b);
  assert.equal(calls.length, 2);
  const sibling = await load(digest, "7", "l_000002");
  const earlier = await load(digest, "7", league, "2026/2027");
  publication = "8";
  const fresh = await load("b".repeat(16), "8");
  await assert.rejects(load(digest, "7"), /invalide/);
  await assert.rejects(load(other, "7"), /invalide/);
  assert.deepEqual(await load("b".repeat(16), "8"), fresh);
  assert.deepEqual(await load(digest, "7", "l_000002"), sibling);
  assert.deepEqual(await load(digest, "7", league, "2026/2027"), earlier);
  assert.equal(calls.length, 7);
});
