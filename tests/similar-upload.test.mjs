import assert from "node:assert/strict";
import test from "node:test";
import { gzipSync, gunzipSync } from "node:zlib";
import { handleReservedAnalysis } from "../dashboard/frontend/src/server/reserved-analyses.js";
import { askAnalysis, useReservedAnalysis } from "../dashboard/frontend/src/services/reserved-analysis.js";
import { openPage } from "./support/drive-component.mjs";
import { React } from "./support/render-component.mjs";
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
const percentilesType = "application/gzip; format=percentiles-v1";
let seed = 794;
const scores = Array.from({ length: 2400 }, (_, i) => [
  "p_" + String(i).padStart(6, "0"),
  ...keys.map(() => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed % 9 ? seed % 101 : null;
  }),
]);
scores.push(scores[0], ["p_é\n", ...scores[1].slice(1)], scores[1]);
const percentiles = JSON.stringify({
  keys,
  target: scores[0][0],
  rows: scores,
});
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

test("integer percentiles and gaps travel in one byte each with identical complete rankings", async (t) => {
  const request = new Request(url, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: percentiles,
  });
  const expected = await (await handleReservedAnalysis(request, kind)).json();
  const calls = t.mock.method(globalThis, "fetch", async (_, options) => {
    assert.equal(contentType(options), percentilesType);
    assert.ok(options.body.byteLength < gzipSync(percentiles).length);
    const decoded = gunzipSync(options.body);
    const end = decoded.indexOf(10);
    assert.deepEqual(JSON.parse(decoded.subarray(0, end)), {
      keys,
      target: scores[0][0],
      rows: scores.map(([id]) => id),
    });
    assert.deepEqual(
      decoded.subarray(end + 1),
      Buffer.from(scores.flatMap((row) => row.slice(1).map((v) => v ?? 255))),
    );
    return handleReservedAnalysis(new Request(url, options), kind);
  });
  assert.deepEqual(await askAnalysis(kind, percentiles), expected.data);
  assert.equal(calls.mock.callCount(), 1);
});

test("the position and any additional request fields survive the compact upload", async (t) => {
  const hints = {
    rolesFor: "D",
    context: { season: "next", label: "défense" },
  };
  const input = { ...JSON.parse(percentiles), ...hints };
  t.mock.method(globalThis, "fetch", async (_, options) => {
    assert.equal(contentType(options), percentilesType);
    const bytes = gunzipSync(options.body);
    const header = JSON.parse(bytes.subarray(0, bytes.indexOf(10)));
    assert.deepEqual(header, { ...input, rows: scores.map(([id]) => id) });
    return json(header.rolesFor);
  });
  assert.equal(await askAnalysis(kind, JSON.stringify(input)), "D");
});

test("future or out-of-range values are never rounded or dropped to fit a byte", async (t) => {
  const calls = t.mock.method(globalThis, "fetch", async (_, options) => {
    assert.equal(contentType(options), "application/gzip");
    return json(gunzipSync(options.body).toString());
  });
  for (const extra of [0.25, -1, 101, 255]) {
    const body = JSON.stringify({
      keys,
      target: scores[0][0],
      rows: [...scores, ["extra", extra, ...scores[0].slice(2)]],
    });
    assert.equal(await askAnalysis(kind, body), body);
  }
  assert.equal(calls.mock.callCount(), 4);
});

test("a question over the original byte limit cannot be made valid by packing it", async (t) => {
  const oversized = percentiles.padEnd(2 * 1024 * 1024);
  assert.ok(Buffer.byteLength(oversized) > oversized.length);
  const calls = t.mock.method(globalThis, "fetch", async (_, options) =>
    handleReservedAnalysis(new Request(url, options), kind),
  );
  await assert.rejects(askAnalysis(kind, oversized), { status: 413 });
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

test("older cancellation signals still allow comparisons and stop requests when leaving", async (t) => {
  const controller = new AbortController();
  const { signal } = controller;
  Object.defineProperties(signal, {
    throwIfAborted: { value: undefined },
    reason: { value: undefined },
  });
  const original = globalThis.CompressionStream;
  t.after(() => {
    globalThis.CompressionStream = original;
  });
  const types = [];
  t.mock.method(globalThis, "fetch", async (_, options) => {
    types.push(contentType(options));
    return handleReservedAnalysis(new Request(url, options), kind);
  });
  const compressed = await askAnalysis(kind, percentiles, signal);
  assert.ok(compressed.all.length);
  globalThis.CompressionStream = undefined;
  assert.deepEqual(await askAnalysis(kind, percentiles, signal), compressed);
  controller.abort();
  await assert.rejects(askAnalysis(kind, percentiles, signal), {
    name: "AbortError",
  });
  assert.deepEqual(types, [percentilesType, "application/json"]);
});

test("a confirmed rollback lasts one minute even if the device clock jumps forward or back", async (t) => {
  // Give this tab its own clock and rollback window.
  const { askAnalysis } =
    await import("../dashboard/frontend/src/services/reserved-analysis.js?rollback");
  let now = 1000,
    wall = 10_000_000;
  t.mock.method(performance, "now", () => now);
  t.mock.method(Date, "now", () => wall);
  const { signal } = new AbortController();
  const types = [];
  t.mock.method(globalThis, "fetch", async (_, options) => {
    assert.equal(options.signal, signal);
    const type = contentType(options);
    types.push(type);
    if (type !== "application/json" && now < 61_000)
      return Response.json(oldRefusal, { status: 400 });
    if (type === "application/json") assert.equal(options.body, percentiles);
    return json("answered");
  });
  for ([now, wall] of [
    [1000, 10_000_000],
    [2000, 13_600_000],
    [60_999, 6_400_000],
    [61_000, 6_400_001],
  ])
    assert.equal(await askAnalysis(kind, percentiles, signal), "answered");
  assert.deepEqual(types, [
    percentilesType,
    "application/json",
    "application/json",
    "application/json",
    percentilesType,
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

test("upload a whole position without copying its JSON and rereading each chunk as a file", async (t) => {
  const request = new Request(url, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: percentiles,
  });
  const expected = await (await handleReservedAnalysis(request, kind)).json();
  const encode = t.mock.method(TextEncoder.prototype, "encode");
  const slice = t.mock.method(Blob.prototype, "slice");
  const calls = t.mock.method(globalThis, "fetch", async (_, options) => {
    assert.equal(contentType(options), percentilesType);
    return handleReservedAnalysis(new Request(url, options), kind);
  });
  assert.deepEqual(await askAnalysis(kind, percentiles), expected.data);
  assert.equal(calls.mock.callCount(), 1);
  assert.equal(slice.mock.callCount(), 0, "use the in-memory scores directly");
  assert.ok(!encode.mock.calls.some((call) => call.arguments[0] === percentiles),
    "a compact position known to fit does not need another full UTF-8 copy");
});

test("the comparison page packs its own rows without parsing the same large question again", async (t) => {
  const request = JSON.parse(percentiles);
  const expected = await (await handleReservedAnalysis(
    new Request(url, { method: "POST", headers: { "content-type": "application/json" }, body: percentiles }),
    kind,
  )).json();
  const ready = Promise.withResolvers();
  let current, parsed = 0;
  const parse = JSON.parse;
  t.mock.method(JSON, "parse", (text, ...rest) => {
    if (text === percentiles) parsed++;
    return parse(text, ...rest);
  });
  const calls = t.mock.method(globalThis, "fetch", async (_, options) => {
    const response = await handleReservedAnalysis(new Request(url, options), kind);
    ready.resolve();
    return response;
  });
  await openPage(t).mount(() => {
    current = useReservedAnalysis(kind, request);
    return null;
  });
  await React.act(async () => { await ready.promise; });
  assert.equal(calls.mock.callCount(), 1);
  assert.equal(contentType(calls.mock.calls[0].arguments[1]), percentilesType);
  assert.deepEqual(current.value, expected.data);
  assert.equal(parsed, 0, "reuse the rows held by the page");
});

test("the full ranking travels in fewer bytes only when the comparison reader supports it", async (t) => {
  const full = await (await handleReservedAnalysis(new Request(url, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: percentiles,
  }), kind)).text();
  const expected = JSON.parse(full).data;
  const replies = [];
  let previousServer = false;
  const calls = t.mock.method(globalThis, "fetch", async (_, options) => {
    const request = new Request(url, options);
    if (previousServer) request.headers.delete("accept");
    const response = await handleReservedAnalysis(request, kind);
    replies.push(await response.clone().text());
    return response;
  });
  const result = await askAnalysis(kind, percentiles);
  assert.deepEqual(result, expected);
  assert.deepEqual(result, expected, "reopen all roles without fetching");
  previousServer = true;
  assert.deepEqual(await askAnalysis(kind, percentiles), expected);
  previousServer = false;
  const native = Uint8Array.fromBase64;
  try {
    Uint8Array.fromBase64 = undefined;
    assert.deepEqual(await askAnalysis(kind, percentiles), expected);
  } finally {
    Uint8Array.fromBase64 = native;
  }
  assert.equal(calls.mock.callCount(), 3);
  assert.equal(replies[1], full);
  assert.equal(replies[2], full);
  const bytes = (s) => gzipSync(s, { level: 1 }).length;
  assert.ok(bytes(replies[0]) < bytes(full), "send fewer bytes for the same rankings");
});

test("reopening a ranking keeps the validated IDs and scores independently of the response", async (t) => {
  const ids = ["one", "two"];
  const scores = [992000, 850000];
  const ranking = (stride) => {
    const indices = Buffer.alloc(2 * stride);
    indices.set([1, 7]);
    indices.set([1, 5], stride);
    return { format: "application/json; rankings=v1", ids, scores, keys: indices.toString("base64") };
  };
  const calls = t.mock.method(globalThis, "fetch", async () => ({
    ok: true,
    json: async () => ({ data: { all: ranking(16), roles: { build: ranking(4) } } }),
  }));
  // Force the same path as a read after collection, without relying on GC timing.
  const original = globalThis.WeakRef;
  try {
    globalThis.WeakRef = undefined;
    const result = await askAnalysis(kind, percentiles);
    const expected = [["one", 99.2, [7]], ["two", 85, [5]]];
    assert.deepEqual(result.all, expected);
    ids.reverse();
    scores.fill(0);
    assert.deepEqual(result.all, expected);
    assert.deepEqual(result.roles.build, expected);
    assert.equal(calls.mock.callCount(), 1);
  } finally {
    globalThis.WeakRef = original;
  }
});

test("an incomplete comparison cannot give one player the next player's metrics", async (t) => {
  let all;
  const calls = t.mock.method(globalThis, "fetch", async () =>
    json({ all, roles: {} }),
  );
  const intact = {
    format: "application/json; rankings=v1",
    ids: ["one", "two"],
    scores: [992000, 850000],
    keys: Buffer.from([1, 7, ...Array(14).fill(0), 1, 5, ...Array(14).fill(0)]).toString("base64"),
  };
  all = intact;
  assert.deepEqual((await askAnalysis(kind, percentiles)).all,
    [["one", 99.2, [7]], ["two", 85, [5]]]);
  const tooWide = Buffer.from(intact.keys, "base64");
  tooWide[0] = 17;
  const wrongKey = Buffer.from(intact.keys, "base64");
  wrongKey[1] = keys.length;
  const empty = Buffer.from(intact.keys, "base64");
  empty[0] = 0;
  const corrupt = [
    { keys: empty.toString("base64") },
    { scores: [992000] },
    { ids: ["one"] },
    { keys: intact.keys.slice(4) },
    { keys: tooWide.toString("base64") },
    { scores: [-50000, 850000] },
    { scores: [992000, 1000001] },
    { scores: [992000.25, 850000] },
    { ids: [null, "two"] },
    { ids: "ab" },
    { keys: wrongKey.toString("base64") },
  ];
  const accepted = [];
  for (const change of corrupt) {
    all = { ...intact, ...change };
    const response = await askAnalysis(kind, percentiles).catch(() => null);
    if (response) accepted.push(change);
  }
  assert.deepEqual(accepted, []);
  assert.equal(calls.mock.callCount(), 1 + corrupt.length, "a malformed answer never authorizes a retry");
});
