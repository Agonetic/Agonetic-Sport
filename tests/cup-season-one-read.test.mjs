// A cup's season in one read (docs/audits/2026-12-26/FAILURE_MODES_WHOLE_SEASON.md: the numbers in the names): its reader
// (cup-worker-client.js) names no manifest, and its fixtures came fifty at a time, each page waiting for the one before.
import test from "node:test";
import assert from "node:assert/strict";
import { cupWorkerSnapshot } from "../dashboard/frontend/src/services/cup-worker-client.js";

const LEAGUE = "l_0bfbkO", SEASON = "2025/2026";
const ROWS = Array.from({ length: 281 }, (_, i) => ({
  id: `m_${String(i).padStart(6, "0")}`, season: SEASON, date: "2025-09-16", status: "finished", round_name: String(1 + Math.floor(i / 36)), has_playoff: i > 200,
  home_team: { id: "t_000001", name: "Un" }, away_team: { id: "t_000002", name: "Deux" }, league: { id: LEAGUE, name: "Champions League" }, score_home: 1, score_away: 0,
}));
const refused = (status) => Response.json({ ok: false, error: { code: "X", retry: false } }, { status });

/** The API as it is in production: the season in one answer (or `season`, a status), its pages, and the saved edition. */
function api(t, { season = 200, saved = null, pages = true, down = 500 } = {}) {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url, init = {}) => {
    const u = new URL(String(url), "https://api.test");
    init.signal?.throwIfAborted();
    calls.push(u.pathname + u.search);
    if (u.pathname === "/api/cup-snapshot") return saved ? Response.json(saved) : refused(404);
    if (u.pathname === "/api/fixtures/season")
      return season === 200 ? Response.json({ data: { matches: ROWS }, meta: { generation: "7", count: ROWS.length } })
        : typeof season === "number" ? refused(season) : season();
    if (u.pathname !== "/api/fixtures" || !pages) return refused(down);
    const limit = Number(u.searchParams.get("limit")), start = Number(u.searchParams.get("cursor") || 0);
    return Response.json({ data: { matches: ROWS.slice(start, start + limit) }, pagination: { limit, generation: "7", nextCursor: start + limit < ROWS.length ? String(start + limit) : null } });
  });
  return { calls, asked: (path) => calls.filter((c) => c.startsWith(path)) };
}
const read = (options) => cupWorkerSnapshot("native", LEAGUE, SEASON, null, options);

test("WS-1 a cup's season is one read, not a chain of pages", async (t) => {
  const server = api(t);
  const cup = await read();
  assert.deepEqual(server.asked("/api/fixtures"), ["/api/fixtures/season?league=l_0bfbkO&season=2025%2F2026"]);
  assert.deepEqual(cup.matches.map((m) => m.id), ROWS.map((m) => m.id));
  assert.deepEqual(cup.rounds[ROWS[280].id], { name: "8", playoff: true });
});

test("WS-2 an API without this read, or a season too long for it: its pages, whole", async (t) => {
  for (const status of [400, 404, 405, 413, 501]) {
    const server = api(t, { season: status });
    const cup = await read();
    assert.equal(server.asked("/api/fixtures?").length, 6, String(status));
    assert.equal(cup.matches.length, 281);
    t.mock.restoreAll();
  }
});

test("WS-3 a base that could not give the season whole is asked for its pages", async (t) => {
  for (const status of [500, 503]) {
    const server = api(t, { season: status });
    assert.equal((await read()).matches.length, 281, String(status));
    // The small pages at once: twelve of twenty-five.
    assert.equal(server.asked("/api/fixtures?").length, 12);
    assert.ok(server.asked("/api/fixtures?").every((url) => /limit=25/.test(url)));
    t.mock.restoreAll();
  }
});

test("WS-4 nothing answers: the saved edition stands, as before", async (t) => {
  api(t, { season: 503, pages: false, saved: { matches: ROWS.slice(0, 3), rounds: {} } });
  assert.equal((await read()).matches.length, 3);
});

test("WS-9 an API that is down is not asked more than before: two reads of the fixtures, not three", async (t) => {
  const server = api(t, { season: 503, pages: false, down: 503 });
  await assert.rejects(read(), /HTTP 503/);
  assert.deepEqual(server.asked("/api/fixtures").map((url) => url.replace(/\?.*limit=/, " ").replace(/\?.*/, "")), ["/api/fixtures/season", "/api/fixtures 25"]);
});

test("WS-10 the edge has no room (429): nothing is asked another way", async (t) => {
  const server = api(t, { season: () => Response.json({}, { status: 503, headers: { "retry-after": "60" } }), saved: { matches: ROWS.slice(0, 3), rounds: {} } });
  assert.equal((await read()).matches.length, 3);
  assert.equal(server.asked("/api/fixtures").length, 1);
});

test("WS-5 an answer that is not a season is not shown as one", async (t) => {
  api(t, { season: () => Response.json({ data: { matches: null }, meta: { generation: "7" } }) });
  await assert.rejects(read(), /Page de rencontres invalide/);
});

test("WS-6 the reader leaves: nothing more is asked", async (t) => {
  const leave = new AbortController();
  const server = api(t, { season: () => { leave.abort(); throw leave.signal.reason; } });
  await assert.rejects(read({ signal: leave.signal }), { name: "AbortError" });
  assert.equal(server.asked("/api/fixtures?").length, 0);
});
