import assert from "node:assert/strict";
import test from "node:test";
import { gzipSync, gunzipSync } from "node:zlib";
import { handleReservedAnalysis } from "../dashboard/frontend/src/server/reserved-analyses.js";
import { askAnalysis } from "../dashboard/frontend/src/services/reserved-analysis.js";
import {
  ROLE_PROFILES,
  STYLE_KEYS,
} from "../dashboard/frontend/src/services/scouting.js";

const kind = "similar-profiles";
const url = "https://site.example/api/analyses/" + kind;
const keys = [
  ...new Set([...STYLE_KEYS, ...ROLE_PROFILES.flatMap((r) => r.keys)]),
];
const rows = Array.from({ length: 2_000 }, (_, i) => [
  "p_" + i,
  ...keys.map((_, j) =>
    i && (i + j) % 29 === 0 ? null : ((i * 13 + j) % 10000) / 100,
  ),
]);
// Repeated targets and ties, including metric order and missing values.
rows.push(rows[0], ["p_é", ...rows[1].slice(1)], rows[1]);
const question = JSON.stringify({ keys, rows, target: rows[0][0] });
const oldRefusal = {
  ok: false,
  error: { code: "INVALID_REQUEST", message: "Requête invalide." },
};
const json = (data) => Response.json({ ok: true, data });
const contentType = (options) =>
  new Headers(options.headers).get("content-type");

test("a large comparison uploads the original JSON in gzip and gets the same complete rankings as an old browser", async (t) => {
  const plain = new Request(url, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: question,
  });
  const expected = await (await handleReservedAnalysis(plain, kind)).json();
  const controller = new AbortController();
  const calls = t.mock.method(globalThis, "fetch", async (path, options) => {
    assert.equal(path, new URL(url).pathname);
    assert.equal(options.method, "POST");
    assert.equal(options.cache, "no-store");
    assert.equal(options.signal, controller.signal);
    assert.equal(contentType(options), "application/gzip");
    const request = new Request(url, options);
    const bytes = Buffer.from(await request.clone().arrayBuffer());
    assert.ok(bytes.length < Buffer.byteLength(question));
    assert.deepEqual(gunzipSync(bytes), Buffer.from(question));
    return handleReservedAnalysis(request, kind);
  });
  assert.deepEqual(
    await askAnalysis(kind, question, controller.signal),
    expected.data,
  );
  assert.equal(calls.mock.callCount(), 1);
});

test("small comparisons, other analyses and browsers without working compression send JSON once", async (t) => {
  const original = globalThis.CompressionStream;
  t.after(() => {
    globalThis.CompressionStream = original;
  });
  const calls = t.mock.method(globalThis, "fetch", async (_, options) => {
    assert.equal(contentType(options), "application/json");
    return json(options.body);
  });
  const small = JSON.stringify({
    keys,
    rows: rows.slice(0, 500),
    target: rows[0][0],
  });
  assert.equal(await askAnalysis(kind, small), small);
  for (const other of ["match-plan", "shot-zones-file"])
    assert.equal(await askAnalysis(other, question), question);
  globalThis.CompressionStream = undefined;
  assert.equal(await askAnalysis(kind, question), question);
  globalThis.CompressionStream = class {
    constructor() {
      throw new Error("unavailable");
    }
  };
  assert.equal(await askAnalysis(kind, question), question);
  globalThis.CompressionStream = class extends TransformStream {
    constructor() {
      super();
    }
  };
  assert.equal(await askAnalysis(kind, question), question);
  globalThis.CompressionStream = class extends TransformStream {
    constructor() {
      super({ transform() {} });
    }
  };
  assert.equal(await askAnalysis(kind, question), question);
  assert.equal(calls.mock.callCount(), 7);
});

test("a confirmed rollback sends JSON directly for a minute, then tries compression again", async (t) => {
  let now = 1000;
  t.mock.method(Date, "now", () => now);
  const { signal } = new AbortController();
  const types = [];
  t.mock.method(globalThis, "fetch", async (_, options) => {
    assert.equal(options.signal, signal);
    const type = contentType(options);
    types.push(type);
    if (type !== "application/json" && now < 61_000)
      return Response.json(oldRefusal, { status: 400 });
    if (type === "application/json") assert.equal(options.body, question);
    return json("answered");
  });
  for (now of [1000, 60_999, 61_000])
    assert.equal(await askAnalysis(kind, question, signal), "answered");
  assert.deepEqual(types, [
    "application/gzip",
    "application/json",
    "application/json",
    "application/gzip",
  ]);
});

test("a failed JSON resend cannot disable compression or trigger another resend", async (t) => {
  const types = [];
  t.mock.method(globalThis, "fetch", async (_, options) => {
    types.push(contentType(options));
    if (types.length === 2) throw new TypeError("disconnected");
    if (types.length === 4) return new Response("not JSON");
    return Response.json(oldRefusal, { status: 400 });
  });
  for (let i = 0; i < 3; i++) await assert.rejects(askAnalysis(kind, question));
  assert.deepEqual(
    types,
    Array(3).fill(["application/gzip", "application/json"]).flat(),
  );
});

test("refusals, ambiguous errors and lost responses never repeat an upload", async (t) => {
  let reply;
  const calls = t.mock.method(globalThis, "fetch", async () => reply());
  const cases = [
    ...[401, 403, 413, 429, 500, 503].map(
      (status) => () => Response.json(oldRefusal, { status }),
    ),
    () =>
      Response.json(oldRefusal, {
        status: 400,
        headers: { "Retry-After": "90" },
      }),
    () => Response.json({ ...oldRefusal, retry: false }, { status: 400 }),
    () =>
      Response.json(
        { ...oldRefusal, error: { ...oldRefusal.error, retry: false } },
        { status: 400 },
      ),
    () =>
      Response.json(
        {
          ...oldRefusal,
          error: { ...oldRefusal.error, message: "Other refusal" },
        },
        { status: 400 },
      ),
    () =>
      new Response(JSON.stringify(oldRefusal, null, 2), {
        status: 400,
        headers: { "content-type": "application/json" },
      }),
    () => new Response(JSON.stringify(oldRefusal), { status: 400 }),
    () => Response.json({ error: oldRefusal.error }, { status: 400 }),
    () => Response.json({ ...oldRefusal, data: {} }, { status: 400 }),
    () =>
      Response.json(oldRefusal, {
        status: 400,
        headers: { "content-type": "application/json-patch+json" },
      }),
    () =>
      Response.json({ ok: false, error: { code: "OTHER" } }, { status: 400 }),
    () =>
      new Response("{", {
        status: 400,
        headers: { "content-type": "application/json" },
      }),
    () => {
      throw new TypeError("disconnected");
    },
    () => new Response("{"),
    () =>
      handleReservedAnalysis(
        new Request(url, {
          method: "POST",
          headers: { "content-type": "application/gzip" },
          body: gzipSync("{}"),
        }),
        kind,
      ),
  ];
  const counts = [];
  for (reply of cases) {
    const before = calls.mock.callCount();
    await assert.rejects(askAnalysis(kind, question));
    counts.push(calls.mock.callCount() - before);
  }
  assert.deepEqual(
    counts,
    cases.map(() => 1),
  );
});

test("leaving before or during compression, or while the old site's refusal arrives, cancels the upload", async (t) => {
  const original = globalThis.CompressionStream;
  t.after(() => {
    globalThis.CompressionStream = original;
  });
  const before = new AbortController(),
    during = new AbortController(),
    after = new AbortController();
  const calls = t.mock.method(globalThis, "fetch", async () => {
    after.abort();
    return Response.json(oldRefusal, { status: 400 });
  });
  before.abort();
  await assert.rejects(askAnalysis(kind, question, before.signal), {
    name: "AbortError",
  });
  const chunks = [];
  globalThis.CompressionStream = class extends TransformStream {
    constructor() {
      super({
        transform(chunk) {
          chunks.push(chunk.byteLength);
          during.abort();
        },
      });
    }
  };
  await assert.rejects(askAnalysis(kind, question, during.signal), {
    name: "AbortError",
  });
  assert.equal(calls.mock.callCount(), 0);
  assert.equal(chunks.length, 1);
  assert.ok(
    chunks[0] > 0 && chunks[0] <= 48 * 1024,
    `the encoder received ${chunks[0]} bytes at once`,
  );
  globalThis.CompressionStream = original;
  await assert.rejects(askAnalysis(kind, question, after.signal), {
    name: "AbortError",
  });
  assert.equal(calls.mock.callCount(), 1);
});
