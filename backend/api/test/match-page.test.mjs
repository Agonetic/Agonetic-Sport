// GET /api/matches/{id}/page (docs/audits/2026-12-29/FAILURE_MODES_MATCH_PAGE.md): MP-1 to MP-5.
import test from "node:test";
import assert from "node:assert/strict";
import { context, get, skip } from "./context.mjs";
import { createMatchPageRoute, matchPageParts } from "../src/routes/match-page.mjs";
import { levelOfRead } from "../../../dashboard/shared/plan-access.js";

const ID = "m_abc123",
  PATH = `/api/matches/${ID}/page`;
/** The route on a handler that gives `answers[address]`, else an empty 200. */
function page(answers = {}, status = "finished") {
  const asked = [];
  const route = createMatchPageRoute(async (req) => {
    const url = new URL(req.url),
      address = url.pathname + url.search;
    asked.push(address);
    if (answers[address]) return answers[address]();
    const data = address.endsWith("/summary") ? { match: { id: ID, status } } : { address };
    return Response.json({ data }, { headers: { "cache-control": "public, max-age=300, s-maxage=3600" } });
  }, async () => []);
  return { asked, ask: (headers = {}) => route(new Request("https://api.test" + PATH, { headers }), PATH, new URLSearchParams()) };
}

test("MP-1 no part is one that a plan reserves", () => {
  for (const address of matchPageParts(ID)) assert.equal(levelOfRead(address), 0, address);
});

test("MP-2 each address is asked once and its answer comes back under it", async () => {
  const p = page({ [`/api/matches/${ID}/absences`]: () => Response.json({ error: { code: "NOT_COLLECTED" } }, { status: 404 }) });
  const response = await p.ask();
  const { parts } = (await response.json()).data;
  assert.deepEqual([...p.asked].sort(), matchPageParts(ID).sort());
  assert.deepEqual(Object.keys(parts).sort(), matchPageParts(ID).sort());
  assert.deepEqual(parts[`/api/matches/${ID}/stats`], { status: 200, body: { data: { address: `/api/matches/${ID}/stats` } } });
  assert.equal(parts[`/api/matches/${ID}/absences`].status, 404);
  assert.match(response.headers.get("cache-control"), /s-maxage=3600/);
  assert.equal((await page({ [`/api/matches/${ID}/absences`]: () => Response.json({ error: { code: "NOT_COLLECTED" } }, { status: 404 }) }).ask({ "if-none-match": response.headers.get("etag") })).status, 304);
});

test("MP-3 a part that fails is left out, and the answer is kept a few seconds only", async () => {
  for (const status of [409, 429, 500, 503]) {
    const response = await page({ [`/api/matches/${ID}/shots`]: () => new Response("{}", { status }) }).ask();
    const { parts } = (await response.json()).data;
    assert.equal(response.status, 200);
    assert.ok(!(`/api/matches/${ID}/shots` in parts));
    assert.equal(Object.keys(parts).length, matchPageParts(ID).length - 1);
    assert.match(response.headers.get("cache-control"), /s-maxage=15\b/);
  }
});

test("MP-4 a match that is not over, or that does not exist, has no such answer and reads nothing more", async () => {
  for (const status of ["not_started", "in_play"]) {
    const p = page({}, status);
    await assert.rejects(p.ask(), { status: 404 });
    assert.equal(p.asked.length, 1);
  }
  const p = page({ [`/api/matches/${ID}/summary`]: () => new Response("{}", { status: 503 }) });
  assert.equal((await p.ask()).status, 503);
  assert.equal(p.asked.length, 1);
});

test("MP-5 on the base, each part is what its own address answers", { skip }, async () => {
  const { rows } = { rows: await context.reader.read("SELECT api.public_id('match', match_id) id FROM api.match_detail_fixtures WHERE status='finished' ORDER BY match_id", []) };
  assert.ok(rows.length >= 3);
  for (const { id } of rows) {
    const { response, body } = await get(`/api/matches/${id}/page`);
    assert.equal(response.status, 200, id);
    assert.deepEqual(Object.keys(body.data.parts).sort(), matchPageParts(id).sort());
    for (const [address, part] of Object.entries(body.data.parts)) {
      const own = await get(address);
      assert.equal(part.status, own.response.status, address);
      assert.deepEqual(part.body, own.body, address);
    }
  }
});
