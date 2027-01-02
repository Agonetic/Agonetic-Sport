/**
 * A read pinned to a publication the API no longer serves (409 PUBLICATION_CHANGED).
 *
 * The site holds one publication (manifest.publicationVersion) and names it on its reads
 * (`generation`). The worker publishes every few minutes; the site re-reads its manifest
 * every four. In between, every pinned read was refused with « Les données ont été
 * actualisées. Rechargez la première page. », shown as it was in the player's
 * « Performance du joueur » window, the lists and the cards, with a « Réessayer » that
 * sent the same stale pin again.
 *
 * Failure modes and expected outcomes:
 * F1  One read pinned to a stale publication: read again once without the pin, answered by
 *     the current publication, labelled with the publication the site holds (its callers'
 *     invariant); the site is told to re-read its manifest. Two requests, no error.
 * F2  The read without the pin fails too: an error, with a neutral message (never
 *     « Rechargez la première page » nor « actualisées »), status kept. Two requests, no loop.
 * F3  A read that names no publication is never read again on a 409 (one request).
 * F4  A paged read whose next page is refused (stale publication): read again once from
 *     its first page without the stale pin, the next pages on the publication the first one
 *     gave; never pages of two publications.
 * F5  A paged read whose first page is refused: same, from the first page, unpinned.
 * F6  A paged read refused again after its restart: neutral error, no loop.
 * F7  The fixtures' page N>1 refused (stale cursor): page 1 read again with the same
 *     filters, then the cursors up to page N, all at the new publication; that page comes
 *     marked `restarted` with its new cursors. A shorter list gives its last page.
 * F8  A fixture page of another publication than the held one: same, never mixed rows. A
 *     second refusal during that recovery: `publicationUnsettled` (the list keeps its last
 *     pages and offers « Actualiser »), no error, no loop.
 * F9  The competition preview, both pages of a newer publication: shown; pages of two
 *     publications: read again once, then a neutral error.
 * F10 No site source carries « Rechargez la première page » nor « La publication a changé ».
 * F11 A publication the visitor asked for by its link (?v=, holdExplicitPublication): a read
 *     pinned to it and refused is never read again at another publication nor relabelled
 *     with it (single read: one request; paged read: no restart without its pin), the error
 *     neutral; once released, the ordinary recovery applies again.
 */
import test from "node:test";
import assert from "node:assert/strict";
import {
  playerReadParams,
  readCompact,
  readCompactPages,
} from "../dashboard/frontend/src/services/compact-reads.js";
import { readFixturePage } from "../dashboard/frontend/src/services/match-pages.js";
import { competitionFixturePreview } from "../dashboard/frontend/src/services/fixture-pages.js";
import {
  holdExplicitPublication,
  onPublicationChanged,
} from "../dashboard/frontend/src/services/publication-change.js";

const STALE = /Rechargez|actualisées|actualisez/i;
const changed = () =>
  Response.json(
    {
      error: {
        code: "PUBLICATION_CHANGED",
        message: "Les données ont été actualisées. Rechargez la première page.",
        retry: true,
      },
    },
    { status: 409 },
  );
const performance = (generation) =>
  Response.json({
    data: { row: { id: "m_aaaaaa:p_bbbbbb", name: "Joueur" }, profile: { sections: [] } },
    meta: { generation },
  });
const params = (url) => new URL(url, "https://site.test").searchParams;
async function withPublicationListener(check) {
  const events = [];
  const stop = onPublicationChanged(() => events.push(Date.now()));
  try {
    await check(events);
  } finally {
    stop();
  }
}

const performanceFilters = { season: "2026/2027", appearance: "m_aaaaaa:p_bbbbbb" };
function pinnedPerformance(calls, filters = {}) {
  const request = { ...performanceFilters, ...filters };
  return readCompact("performance", { ...request, generation: "41" }, {
    fetcher: async (url) => {
      const query = params(url);
      const generation = query.get("generation");
      calls.push(generation);
      query.delete("generation");
      assert.deepEqual(Object.fromEntries(query), request);
      return generation === "41" ? changed() : performance("42");
    },
  });
}

test("F1 a single read pinned to a stale publication is read again once, unpinned, without an error", async () => {
  await withPublicationListener(async (events) => {
    const calls = [];
    const body = await pinnedPerformance(calls, { leagues: "all" });
    assert.deepEqual(calls, ["41", null]);
    assert.equal(body.data.row.name, "Joueur");
    // Labelled with the publication the site holds; the served one is kept beside it.
    assert.equal(body.meta.generation, "41");
    assert.equal(body.meta.servedGeneration, "42");
    assert.ok(events.length >= 1);
  });
});

test("F2 a read still refused without its pin fails once, with a neutral message", async () => {
  for (const second of [changed, () => new Response("{}", { status: 503 })]) {
    let calls = 0;
    await assert.rejects(
      readCompact(
        "performance",
        { ...performanceFilters, generation: "41" },
        {
          fetcher: async () => (++calls === 1 ? changed() : second()),
        },
      ),
      (error) => {
        assert.doesNotMatch(error.message, STALE);
        assert.ok([409, 503].includes(error.status));
        return true;
      },
    );
    assert.equal(calls, 2);
  }
});

test("F3 a read that names no publication is not read again on a 409, and says nothing stale", async () => {
  let calls = 0;
  await assert.rejects(
    readCompact(
      "performance",
      performanceFilters,
      { fetcher: async () => (calls++, changed()) },
    ),
    (error) => error.status === 409 && !STALE.test(error.message),
  );
  assert.equal(calls, 1);
});

const playersPage = (page, generation, total = 3) =>
  Response.json({
    data: { players: [{ playerId: `p_${page}${generation}` }], teams: [] },
    meta: { generation },
    pagination: { page, limit: 1, total, pages: total, generation },
  });

test("F4 a paged read refused on a next page restarts once from its first page, never mixing publications", async () => {
  await withPublicationListener(async (events) => {
    const calls = [];
    let current = "41";
    const result = await readCompactPages(
      "players",
      { season: "2026/2027", limit: 1, generation: "41" },
      {
        fetcher: async (url) => {
          const q = params(url);
          calls.push([q.get("page"), q.get("generation")]);
          if (calls.length === 1) {
            const first = playersPage(1, current);
            current = "42";
            return first;
          }
          return q.get("generation") && q.get("generation") !== current
            ? changed()
            : playersPage(Number(q.get("page")), current);
        },
      },
    );
    assert.deepEqual(calls, [
      ["1", "41"],
      ["2", "41"],
      ["1", null],
      ["2", "42"],
      ["3", "42"],
    ]);
    assert.deepEqual(
      result.pages.map((page) => page.players[0].playerId),
      ["p_142", "p_242", "p_342"],
    );
    assert.equal(result.meta.generation, "41");
    assert.equal(result.meta.servedGeneration, "42");
    assert.ok(events.length >= 1);

    const firstPageCalls = [];
    const firstPageResult = await readCompactPages(
      "players",
      { season: "2026/2027", limit: 1, generation: "41" },
      {
        fetcher: async (url) => {
          const q = params(url);
          firstPageCalls.push([q.get("page"), q.get("generation")]);
          return q.get("generation") === "41"
            ? changed()
            : playersPage(Number(q.get("page")), "42", 2);
        },
      },
    );
    assert.deepEqual(firstPageCalls, [
      ["1", "41"],
      ["1", null],
      ["2", "42"],
    ]);
    assert.equal(firstPageResult.pages.length, 2);
  });
});

test("F6 a paged read refused again after its restart fails with a neutral message, without a loop", async () => {
  const calls = [];
  await assert.rejects(
    readCompactPages(
      "players",
      { season: "2026/2027", limit: 1, generation: "41" },
      {
        fetcher: async (url) => {
          const q = params(url);
          calls.push(q.get("page"));
          return q.get("page") === "1" ? playersPage(1, String(40 + calls.length)) : changed();
        },
      },
    ),
    (error) => error.status === 409 && !STALE.test(error.message),
  );
  assert.deepEqual(calls, ["1", "2", "1", "2"]);
});

const fixtureFilters = Object.freeze({ season: "2026/2027", limit: "30", status: "played", order: "desc" });
// Ask for a page of publication 41. Only 42 remains, with one match per page.
async function oldPage(page, { last = 9, acceptOld = false, refuse } = {}) {
  const calls = [];
  const value = await readFixturePage(fixtureFilters, {
    generation: "41",
    ...(page ? { page, cursor: `41-${page}` } : {}),
    fetcher: async (url) => {
      const query = params(url);
      const cursor = query.get("cursor");
      calls.push(cursor);
      query.delete("cursor");
      assert.deepEqual(Object.fromEntries(query), fixtureFilters);
      if ((!acceptOld && cursor?.startsWith("41-")) || cursor === refuse)
        return new Response(null, { status: 409 });
      const index = cursor ? Number(cursor.split("-")[1]) : 0;
      return Response.json({
        data: { matches: [{ id: `m_42_${index}` }] },
        pagination: { generation: "42", nextCursor: index < last ? `42-${index + 1}` : null },
      });
    },
  });
  return { calls, value };
}

test("F7 page 2 refused (stale publication): page 1 is read again, then page 2 at the new version", async () => {
  await withPublicationListener(async (events) => {
    const { value, calls } = await oldPage(1);
    assert.deepEqual(calls, ["41-1", null, "42-1"]);
    assert.equal(value.restarted, true);
    assert.equal(value.page, 1);
    assert.deepEqual(value.cursors, [null, "42-1"]);
    assert.equal(value.pagination.generation, "42");
    assert.deepEqual(value.data.matches, [{ id: "m_42_1" }]);
    assert.equal(value.publicationUnsettled, undefined);
    assert.ok(events.length >= 1);
  });
  // Page 4: the new cursors up to it, all of the new publication.
  const { calls, value: fourth } = await oldPage(3);
  assert.deepEqual(calls, ["41-3", null, "42-1", "42-2", "42-3"]);
  assert.equal(fourth.page, 3);
  assert.deepEqual(fourth.data.matches, [{ id: "m_42_3" }]);
  // The list got shorter: its last page.
  const { value: last } = await oldPage(3, { last: 1 });
  assert.equal(last.page, 1);
  assert.deepEqual(last.cursors, [null, "42-1"]);
});

test("F8 a page of another publication never mixes rows; a second refusal keeps the list (publicationUnsettled)", async () => {
  // The cursor's page answered, but under a newer publication than the previous pages'.
  const { calls, value } = await oldPage(1, { acceptOld: true });
  assert.deepEqual(calls, ["41-1", null, "42-1"]);
  assert.equal(value.restarted, true);
  assert.deepEqual(value.data.matches, [{ id: "m_42_1" }]);
  // A first page of a newer publication is itself the restart: no second request.
  const { calls: first, value: fresh } = await oldPage(0);
  assert.deepEqual(first, [null]);
  assert.equal(fresh.restarted, true);
  assert.equal(fresh.page, 0);
  // A second refusal on either recovery page leaves the list as it was.
  for (const refuse of ["42-1", null]) {
    const result = await oldPage(1, { refuse });
    assert.deepEqual(result.value, { publicationUnsettled: true });
    assert.deepEqual(result.calls, refuse ? ["41-1", null, "42-1"] : ["41-1", null]);
  }
});

function preview(generations, empty = false) {
  const request = { league: "l_000001", season: "2026/2027", generation: "41" };
  const calls = [];
  const answer = competitionFixturePreview(request, {
    fetcher: async (url) => {
      const query = params(url);
      assert.equal(query.get("league"), request.league);
      assert.equal(query.get("season"), request.season);
      const status = query.get("status");
      const generation = generations[calls.length];
      calls.push(status);
      return Response.json({
        data: { matches: empty ? [] : [{ id: status }] },
        pagination: { generation, nextCursor: null },
      });
    },
  });
  return { answer, calls };
}

test("F9 the competition preview accepts a newer publication, and reads mixed pages again once", async () => {
  const pair = ["played", "upcoming"];
  const newer = preview(["42", "42"]);
  assert.deepEqual((await newer.answer).matches.map(({ id }) => id), pair);
  assert.deepEqual(newer.calls, pair);
  const mixedOnce = preview(["41", "42", "42", "42"]);
  assert.deepEqual((await mixedOnce.answer).matches.map(({ id }) => id), pair);
  assert.deepEqual(mixedOnce.calls, [...pair, ...pair]);
  const always = preview(["1", "2", "3", "4"], true);
  await assert.rejects(always.answer, (error) => error.status === 409 && !STALE.test(error.message));
  assert.deepEqual(always.calls, [...pair, ...pair]);
});

test("F11 a read pinned to the publication a ?v= link asked for is never read again at another", async () => {
  const release = holdExplicitPublication("41");
  try {
    const single = [];
    await assert.rejects(
      pinnedPerformance(single),
      (error) => error.status === 409 && !STALE.test(error.message),
    );
    assert.deepEqual(single, ["41"]);
    const paged = [];
    await assert.rejects(
      readCompactPages(
        "players",
        { season: "2026/2027", generation: "41", limit: 1 },
        {
          fetcher: async (url) => {
            const q = params(url);
            paged.push([q.get("page"), q.get("generation")]);
            return q.get("generation") === "41" && q.get("page") === "2" ? changed() : playersPage(Number(q.get("page")), q.get("generation") || "42");
          },
        },
      ),
      (error) => error.status === 409 && !STALE.test(error.message),
    );
    assert.ok(paged.every(([, generation]) => generation === "41"), JSON.stringify(paged));
  } finally {
    release();
  }
  // Released (the link left): the ordinary recovery again.
  const calls = [];
  const body = await pinnedPerformance(calls);
  assert.deepEqual(calls, ["41", null]);
  assert.equal(body.meta.servedGeneration, "42");
});

test("a link to a club or player never takes a newer answer from the versioned actor endpoint", async (t) => {
  const { actorReadParams } = await import("../dashboard/frontend/src/services/actor-reads.js");
  const season = "2028/2029";
  const manifest = {
    publicationVersion: "41",
    capabilities: { versionedReads: { club: true, player: true } },
  };
  t.after(holdExplicitPublication("41"));
  for (const [kind, id] of [["club", "t_aaaaaa"], ["player", "p_bbbbbb"]]) {
    const calls = [];
    const read = actorReadParams(manifest, kind, { season, id });
    const answer = readCompactPages(kind, read, {
      fetcher: async (url) => {
        calls.push(params(url).get("generation"));
        if (calls.at(-1) === "41") return changed();
        return Response.json({
          data: { matches: [{ id: "new" }] },
          meta: { generation: "42", version: "abc123abc123abcd" },
          pagination: { page: 1, pages: 1, total: 1, limit: 100, generation: "42" },
        });
      },
    });
    await assert.rejects(answer, { status: 409 });
    assert.deepEqual(calls, ["41"]);
  }
});

test("even without versioned reads an actor recovered at a newer publication cannot seed a pin", async (t) => {
  const { actorReadParams, actorReadKey } = await import("../dashboard/frontend/src/services/actor-reads.js");
  const input = { id: "p_aaaaaa", season: "2027/2028" };
  const manifest = { publicationVersion: "41" };
  const key = () => actorReadKey("player", actorReadParams(manifest, "player", input));
  const ordinary = key();
  t.after(holdExplicitPublication("41"));
  assert.notEqual(key(), ordinary);
});

for (const [label, read, delay] of [
  ["a direct read refused after leaving", readCompact, false],
  ["a paged read refused after leaving", readCompactPages, false],
  ["a dependent read started after leaving", readCompactPages, true],
]) {
  test("reopening a pin after " + label + " never finds a newer actor in the cache", async (t) => {
    const { actorReadParams, actorReadKey } = await import("../dashboard/frontend/src/services/actor-reads.js");
    const { createResourceCache } = await import("../dashboard/frontend/src/services/resource-cache.js");
    const cache = createResourceCache();
    const release = holdExplicitPublication("41");
    t.after(release);
    const input = actorReadParams({ publicationVersion: "41" }, "club", {
      id: "t_aaaaaa", season: "2027/2028",
    });
    const key = actorReadKey("club", input);
    const started = Promise.withResolvers(), answer = Promise.withResolvers();
    const calls = [];
    const load = () => cache.load(key, () => read("club", input, {
      fetcher: async (url) => {
        const query = params(url);
        calls.push(query.get("generation"));
        assert.ok(!query.has("versioned"));
        started.resolve();
        if (query.get("generation") === "41") {
          await answer.promise;
          return changed();
        }
        return Response.json({
          data: { matches: [{ id: "new" }] },
          meta: { generation: "42" },
          pagination: { page: 1, pages: 1, total: 1, limit: 100, generation: "42" },
        });
      },
    }));
    const pending = load();
    if (!delay) await started.promise;
    release();
    answer.resolve();
    await assert.rejects(pending, { status: 409 });
    t.after(holdExplicitPublication("41"));
    await assert.rejects(load(), { status: 409 });
    assert.deepEqual(calls, ["41", "41"]);
    assert.equal(cache.peek(key).value, undefined);
  });
}

test("a player group cannot silently follow a new publication after leaving a shared link", async () => {
  const view = {
    season: "2027/2028",
    focus: "all",
    filters: { league: "all", leagues: [], match: "all", basis: "total" },
    manifest: {
      publicationVersion: "41",
      capabilities: { wholeSelection: true, playerProfiles: true, versionedReads: { players: true } },
    },
  };
  const make = (cohort, explicitPublication) =>
    playerReadParams({ ...view, manifest: { ...view.manifest, explicitPublication } }, { cohort });
  for (const cohort of [true, false]) {
    const release = holdExplicitPublication("41");
    const link = make(cohort, true);
    const ordinary = make(cohort, false);
    const held = make(cohort);
    release();
    assert.deepEqual(link, held);
    assert.equal(ordinary.generation, undefined);
    assert.equal(ordinary.detail, cohort ? "profile" : undefined);
    assert.equal(link.generation, "41");
    assert.equal(link.detail, cohort ? "profile" : undefined);
    assert.equal(link.whole, cohort ? 1 : undefined);
    const calls = [];
    await assert.rejects(readCompactPages("players", link, {
      fetcher: async (url) => {
        const query = params(url);
        assert.ok(!query.has("versioned") && !query.has("v"));
        assert.equal(query.has("detail"), cohort);
        calls.push(query.get("generation"));
        return changed();
      },
    }), { status: 409 });
    assert.deepEqual(calls, [cohort ? null : "41"]);
  }
});

test("linked profiles stay compact on every page and replace a stale selection from page one", async () => {
  const request = { generation: "41", versioned: 0, whole: 1, detail: "profile", group: "D", depth: "full" };
  const version = "1234567890abcdef";
  for (const mismatch of ["none", "first", "last", "meta", "pagination", "refused", "wrong", "aborted"]) {
    const calls = [], controller = new AbortController();
    const read = readCompactPages("players", request, {
      signal: controller.signal,
      fetcher: async (url) => {
        const q = params(url);
        const page = Number(q.get("page")), light = q.has("detail");
        assert.ok(!q.has("versioned"));
        assert.equal(q.get("generation"), light ? null : "41");
        assert.equal(q.get("v"), light && page === 2 ? version : null);
        assert.equal(q.get("depth"), "full");
        assert.equal(q.get("group"), "D");
        calls.push([light, page]);
        if (!light && mismatch === "refused") return changed();
        const stale = light ? mismatch !== "none" && page === (mismatch === "last" ? 2 : 1) : mismatch === "wrong";
        const data = await playersPage(page, stale ? "42" : "41", 2).json();
        if (light) data.meta.version = version;
        if (mismatch === "meta") data.pagination.generation = "41";
        if (mismatch === "pagination") data.meta.generation = "41";
        if (mismatch === "aborted") controller.abort();
        return Response.json(data);
      },
    });
    if (mismatch === "aborted") await assert.rejects(read, { name: "AbortError" });
    else if (mismatch === "refused") await assert.rejects(read, { status: 409 });
    else if (mismatch === "wrong") await assert.rejects(read, /publication/);
    else assert.deepEqual((await read).pages.flatMap(p => p.players.map(r => r.playerId)), ["p_141", "p_241"]);
    const expected = [[true, 1]];
    if (["none", "last"].includes(mismatch)) expected.push([true, 2]);
    if (!["none", "aborted"].includes(mismatch)) expected.push([false, 1]);
    if (!["none", "aborted", "refused", "wrong"].includes(mismatch)) expected.push([false, 2]);
    assert.deepEqual(calls, expected, mismatch);
  }
});
