// The analyses the site works out for the plans that open them (docs/COMPTES_SITE.md section 14, R1 to R8).
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { gzipSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import { FEATURES } from "../dashboard/shared/plan-access.js";
import { handleReservedAnalysis, handleReservedList, MAX_BODY } from "../dashboard/frontend/src/server/reserved-analyses.js";
import { similarProfiles } from "../dashboard/frontend/src/server/similar-profiles.js";
import { ROLE_PROFILES, STYLE_KEYS } from "../dashboard/frontend/src/services/scouting.js";

const SRC = fileURLToPath(new URL("../dashboard/frontend/src/", import.meta.url));
const club = (id) => ({
  id,
  forms: Array.from({ length: 6 }, (_, i) => ({
    side: "home",
    match: { id: `m_${id}${i}`, stats: [["shots_inside_box", id === "a" ? 6 + (i % 2) : 12 + (i % 3), 5]] },
  })),
});
const PLAN = { clubs: { home: club("a"), away: club("b") }, appearances: { home: [], away: [] } };
const SIMILAR = {
  keys: STYLE_KEYS,
  target: "p_a",
  rows: ["p_a", "p_b", "p_c"].map((id, n) => [id, ...STYLE_KEYS.map(() => 50 + 10 * n)]),
};
const ZONES = {
  rows: [
    { side: "home", zone: "six", shots: 3, goals: 1, mean: 1.5, xg: 0.42 },
    { side: "away", zone: "outside", shots: 0, goals: 0, mean: null, xg: 0 },
    { side: "away", zone: "left", shots: 2, goals: 0, mean: null, xg: null },
  ],
  comma: true,
  words: {
    team: "Équipe", area: "Zone", count: "Tirs", mean: "Moy.", goals: "Buts", home: "Nice", away: '=Le "PSG"',
    six: "Six mètres", central: "Axe", edge: "Axe en retrait", left: "Gauche", right: "Droite", outside: "Hors surface",
  },
};
const QUESTIONS = { "match-plan": PLAN, "similar-profiles": SIMILAR, "shot-zones-file": ZONES };
const post = (body, headers = {}) =>
  new Request("https://site.example/api/analyses/x", {
    method: "POST",
    headers: { "content-type": "application/json", cookie: "session=1", ...headers },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
/** The accounts of a visitor: `level` null for none, "down" for a server that does not answer. */
const visitor = (level) => ({
  features: { auth: true, sync: true },
  upstream: "https://accounts.example",
  tokenCoalescer: null,
  getToken: async () => (level === null ? { error: "missing" } : { token: "jwt" }),
  fetch: async () => {
    if (level === "down") throw new Error("down");
    return Response.json({ accountId: "acc", level });
  },
});
const ask = async (kind, level, { mode = "on", body = QUESTIONS[kind], ...headers } = {}) => {
  const response = await handleReservedAnalysis(post(body, headers), kind, { mode, account: visitor(level) });
  return { status: response.status, body: await response.json(), headers: response.headers };
};

test("R1 a plan that does not open an analysis gets a refusal, and nothing of the answer", async () => {
  for (const [kind, feature] of [["match-plan", "matchPlan"], ["similar-profiles", "similar"], ["shot-zones-file", "exports"]]) {
    const { level: wanted } = FEATURES[feature];
    for (const level of [null, 0, 1, 2, 3, 4]) {
      const { status, body, headers } = await ask(kind, level);
      assert.equal(status, level === null ? 401 : level < wanted ? 403 : 200, `${kind} ${level}`);
      assert.equal("data" in body, status === 200);
      assert.match(headers.get("cache-control"), /no-store/);
      if (status !== 200) assert.equal(body.error.minimumLevel, wanted);
    }
  }
});

test("R2 accounts that do not answer open nothing", async () => {
  assert.equal((await ask("match-plan", "down")).status, 503);
  const strange = { ...visitor(3), fetch: async () => Response.json({ level: "3" }) };
  assert.equal((await handleReservedAnalysis(post(PLAN), "match-plan", { mode: "on", account: strange })).status, 503);
});

test("R3 with the paywall off, and in a preview, everyone is answered and no account is asked", async () => {
  for (const mode of ["", "preview"]) assert.equal((await ask("match-plan", "down", { mode })).status, 200);
});

test("R4 a level sent by the browser counts for nothing", async () => {
  const { status } = await ask("match-plan", 1, { body: { ...PLAN, level: 4 }, "x-vega-pass": "forged", "x-vega-level": "4" });
  assert.equal(status, 403);
});

test("R5 a question that is not one is refused, never thrown", async () => {
  const wrong = [
    "", "null", "[]", "{", { clubs: null }, { ...PLAN, appearances: null },
    { ...PLAN, clubs: { ...PLAN.clubs, home: { id: "a", forms: Array(11).fill(club("a").forms[0]) } } },
    { ...PLAN, clubs: { ...PLAN.clubs, home: { id: "a", forms: [{ side: "x", match: { id: "m", stats: [] } }] } } },
  ];
  for (const body of wrong) assert.equal((await ask("match-plan", 3, { body })).status, 400, JSON.stringify(body));
  for (const body of [{}, { ...SIMILAR, rows: [["p_a", 1]] }, { ...SIMILAR, keys: "x" }])
    assert.equal((await ask("similar-profiles", 3, { body })).status, 400);
  assert.equal((await ask("match-plan", 3, { body: " ".repeat(MAX_BODY + 1) })).status, 413);
  assert.equal((await ask("unknown", 3, { body: "{}" })).status, 404);
  const get = await handleReservedAnalysis(new Request("https://site.example/api/analyses/match-plan"), "match-plan", { mode: "" });
  assert.equal(get.status, 405);
});

test("R10 everybody of a position in all competitions is a question it takes; more than that, and the other kinds, keep a limit", async () => {
  // 2025/2026, all competitions, 450 minutes or more: 7,274 defenders. Figures as long as the site's own.
  const rows = Array.from({ length: 7_274 }, (_, n) => [`p_${String(n).padStart(6, "0")}`, ...STYLE_KEYS.map((_, i) => 12.34 + ((n * 7 + i * 13) % 80))]);
  const body = { keys: STYLE_KEYS, target: rows[0][0], rows };
  const size = JSON.stringify(body).length;
  assert.ok(size > MAX_BODY && size < 2 * 1024 * 1024, `${size} characters`);
  const { status, body: answer } = await ask("similar-profiles", 3, { body, "content-length": String(size) });
  assert.equal(status, 200);
  assert.equal(answer.data.all.length, 7_273);
  assert.equal((await ask("similar-profiles", 3, { body: " ".repeat(2 * 1024 * 1024 + 1) })).status, 413);
  assert.equal((await ask("similar-profiles", 3, { body: { ...SIMILAR, rows: Array(15_001).fill(SIMILAR.rows[0]) } })).status, 400);
  assert.equal((await ask("shot-zones-file", 3, { body: " ".repeat(MAX_BODY + 1) })).status, 413);
});

test("R6 the calculations are in no file the browser can receive", () => {
  const files = fs.readdirSync(SRC, { recursive: true }).filter((f) => /\.jsx?$/.test(f) && !f.startsWith("server" + path.sep));
  for (const file of files)
    assert.doesNotMatch(
      fs.readFileSync(path.join(SRC, file), "utf8"),
      /from\s+["'][^"']*server\/(?:opposition-plan|similar-profiles|shot-zones-file|reserved-analyses)/,
      file,
    );
});

test("R7 similar profiles: the closest first, too few shared figures left out, a role read on all of its own", () => {
  const at = (id, value, missing = 0) => [id, ...STYLE_KEYS.map((_, i) => (i < missing ? null : value))];
  const rows = [at("p_a", 50), at("p_far", 90), at("p_b", 55), at("p_near", 52), at("p_thin", 50, 4), at("p_few", 50, 3)];
  const { all, roles } = similarProfiles({ keys: STYLE_KEYS, target: "p_a", rows });
  assert.deepEqual(all.map(([id]) => id), ["p_few", "p_near", "p_b", "p_far"]);
  assert.equal(all[1][1], 98);
  assert.equal(all[0][2].length, STYLE_KEYS.length - 3);
  // A role whose figures the page did not send has nobody.
  for (const role of ROLE_PROFILES)
    assert.equal(roles[role.id].length > 0, role.keys.every((key) => STYLE_KEYS.includes(key)), role.id);
  assert.deepEqual(similarProfiles({ keys: STYLE_KEYS, target: "p_z", rows }), { all: [], roles: {} });
});

test("R8 the CSV is Pro, holds the figures asked and nothing else, and the browser makes none", async () => {
  assert.equal(FEATURES.exports.level, 3);
  assert.equal((await ask("shot-zones-file", 2)).status, 403);
  const { body } = await ask("shot-zones-file", 3);
  // A French spreadsheet opens it in columns, with figures it can add up, the clubs' and the zones' names, no formula.
  assert.deepEqual(body.data.split("\r\n"), [
    '\uFEFF"Équipe";"Zone";"Tirs";"Moy.";"Buts";xG',
    '"Nice";"Six mètres";3;1,5;1;0,42',
    '"Le ""PSG""";"Hors surface";0;;0;0',
    '"Le ""PSG""";"Gauche";2;;0;',
  ]);
  const english = await ask("shot-zones-file", 3, { body: { ...ZONES, comma: false } });
  assert.equal(english.body.data.split("\r\n")[1], '"Nice","Six mètres",3,1.5,1,0.42');
  const [row] = ZONES.rows;
  // A match without our averages: no column that would stay empty.
  const bare = await ask("shot-zones-file", 3, { body: { ...ZONES, rows: ZONES.rows.map((zone) => ({ ...zone, mean: null })) } });
  assert.deepEqual(bare.body.data.split("\r\n").slice(0, 2), ['\uFEFF"Équipe";"Zone";"Tirs";"Buts";xG', '"Nice";"Six mètres";3;1;0,42']);
  for (const wrong of [{}, { rows: Array(13).fill(row) }, ...[{ side: "=1" }, { zone: "=1+1" }, { shots: -1 }, { goals: "1" }, { xg: "x" }].map((bad) => ({ ...ZONES, rows: [{ ...row, ...bad }] })), { rows: ZONES.rows }, { ...ZONES, words: { ...ZONES.words, six: 6 } }])
    assert.equal((await ask("shot-zones-file", 3, { body: wrong })).status, 400, JSON.stringify(wrong));
  const files = fs.readdirSync(SRC, { recursive: true }).filter((f) => /\.jsx?$/.test(f));
  assert.deepEqual(files.filter((f) => /text\/csv/.test(fs.readFileSync(path.join(SRC, f), "utf8"))), [path.join("components", "PlanGate.jsx")]);
});

test("gzip comparisons keep the plan gate ahead of reading and accept no other kind", async () => {
  const packed = gzipSync(JSON.stringify(SIMILAR));
  for (const level of [null, 0, 1, 2, 3, 4, "down"]) {
    const request = postGzip(packed);
    const response = await handleReservedAnalysis(request, "similar-profiles", { mode: "on", account: visitor(level) });
    const status = level === "down" ? 503 : level === null ? 401 : level < FEATURES.similar.level ? 403 : 200;
    assert.equal(response.status, status);
    assert.equal(request.bodyUsed, status === 200);
    assert.equal("data" in await response.json(), status === 200);
    assert.match(response.headers.get("cache-control"), /no-store/);
  }
  for (const kind of ["match-plan", "shot-zones-file"])
    assert.equal((await handleReservedAnalysis(postGzip(gzipSync(JSON.stringify(QUESTIONS[kind]))), kind)).status, 400);
});

function postGzip(body, headers = {}) {
  return new Request("https://site.example/api/analyses/similar-profiles", {
    method: "POST", headers: { "content-type": "application/gzip", cookie: "session=1", ...headers }, body, duplex: "half",
  });
}

test("gzip comparisons bound uploaded and decoded bytes and apply the same question checks", async () => {
  const limit = 2 * 1024 * 1024;
  const read = (body, headers) => handleReservedAnalysis(postGzip(body, headers), "similar-profiles");
  const valid = JSON.stringify(SIMILAR).padEnd(limit);
  assert.equal((await read(gzipSync(valid))).status, 200);
  assert.equal((await read(gzipSync(valid + " "))).status, 413);
  assert.equal((await read(gzipSync("{}"), { "content-length": String(limit + 1) })).status, 413);
  let cancelled = false, chunks = 0;
  const stream = new ReadableStream({
    pull(controller) { if (++chunks > 34) controller.close(); else controller.enqueue(new Uint8Array(64 * 1024)); },
    cancel() { cancelled = true; },
  });
  assert.equal((await read(stream)).status, 413);
  assert.equal(cancelled, true);
  for (const body of [null, "plain", gzipSync(valid).subarray(0, 10), gzipSync("{"), gzipSync(JSON.stringify({ ...SIMILAR, rows: Array(15_001).fill(SIMILAR.rows[0]) }))]) {
    const response = await read(body);
    assert.equal(response.status, 400);
    assert.notEqual((await response.json()).error.code, "INVALID_REQUEST", "the old server's unsupported media response");
  }
});

test("R11 a list the site keeps goes to the plan alone, read with the pass of who asks", async () => {
  const LIST = { rows: [{ id: "p_a", name: "Kept" }] };
  for (const feature of ["finds", "clubStats"])
    for (const level of [null, "down", 0, 1, 2, 3, 4]) {
      const passes = [];
      const account = visitor(level);
      if (Number.isInteger(level)) account.fetch = async () => Response.json({ accountId: "acc", level, pass: "own-pass" });
      const response = await handleReservedList(new Request("https://site.example/api/finds", { headers: { cookie: "session=1" } }), feature,
        async (pass) => (passes.push(pass), LIST), { mode: "on", account });
      const text = await response.text(), open = level >= FEATURES[feature].level;
      assert.equal(response.status, level === null ? 401 : level === "down" ? 503 : open ? 200 : 403, `${feature} ${level}`);
      assert.equal(text.includes("Kept"), open && Number.isInteger(level));
      assert.deepEqual(passes, response.status === 200 ? ["own-pass"] : []);
      assert.match(response.headers.get("cache-control"), /no-store/);
    }
});

test("R12 a list that is missing, or that cannot be read, says which", async () => {
  const ask = async (read) => (await handleReservedList(new Request("https://site.example/api/finds"), "finds", read, { mode: "" })).status;
  assert.equal(await ask(async () => null), 404);
  assert.equal(await ask(async () => { throw new Error("down"); }), 503);
});

test("the compact comparison checks access before decoding and refuses corrupt or expanded questions", async () => {
  const headers = { "content-type": "application/gzip; format=percentiles-v1" };
  const header = { keys: SIMILAR.keys, target: SIMILAR.target, rows: SIMILAR.rows.map(([id]) => id) };
  const scores = Buffer.from(SIMILAR.rows.flatMap((row) => row.slice(1)));
  const pack = (meta, data) => gzipSync(Buffer.concat([Buffer.from(JSON.stringify(meta) + "\n"), data]));
  const valid = pack(header, scores);
  for (const level of [null, 0, 1, 2, 3, 4, "down"]) {
    const request = postGzip(valid, headers);
    const response = await handleReservedAnalysis(request, "similar-profiles", { mode: "on", account: visitor(level) });
    const status = level === "down" ? 503 : level === null ? 401 : level < FEATURES.similar.level ? 403 : 200;
    assert.equal(response.status, status);
    assert.equal(request.bodyUsed, status === 200);
    assert.deepEqual((await response.json()).data, status === 200 ? similarProfiles(SIMILAR) : undefined);
    assert.match(response.headers.get("cache-control"), /no-store/);
  }
  const ask = (body, kind = "similar-profiles") => handleReservedAnalysis(postGzip(body, headers), kind);
  for (const kind of ["match-plan", "shot-zones-file"])
    assert.equal((await ask(valid, kind)).status, 400);
  const invalid = Buffer.from(scores);
  invalid[0] = 101;
  for (const body of [
    gzipSync(JSON.stringify(header)), gzipSync("{\n"), pack(header, invalid),
    pack(header, scores.subarray(1)), pack(header, Buffer.concat([scores, Buffer.from([0])])),
    pack({ ...header, rows: ["", "p_b", "p_c"] }, scores),
    pack({ ...header, rows: Array(15_001).fill("a"), keys: [] }, Buffer.alloc(0)),
    pack({ ...header, keys: Array(61).fill("k") }, Buffer.alloc(183)),
    pack({ ...header, keys: "x" }, scores),
  ]) {
    const response = await ask(body);
    assert.equal(response.status, 400);
    assert.equal((await response.json()).error.code, "INVALID_GZIP_REQUEST");
  }
  // 450,000 missing values fit the wire limit but exceed it as the original JSON.
  assert.equal((await ask(pack(
    { keys: Array(60).fill("k"), target: "x", rows: Array(7500).fill("x") },
    Buffer.alloc(450_000, 255),
  ))).status, 413);
});
