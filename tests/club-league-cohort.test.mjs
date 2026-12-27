// A club profile ranks its club against its league: the league's matches come in one read
// (/api/read/league) where each club was read on its own, and the cohort is the same.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { compileSource } from "./support/compile.mjs";
import { EUROPE_FOCUS_COUNTRIES } from "../dashboard/shared/competition-scope.js";

const root = fileURLToPath(new URL("../", import.meta.url)),
  requireLocal = createRequire(path.join(root, "dashboard/package.json")),
  React = requireLocal("react");

const LIGUE_1 = { id: "l_3FJFUl", name: "Ligue 1", country: "FRA" };
const CUP = "l_0bfbkO";
const CLUBS = ["t_aaaaa1", "t_aaaaa2", "t_aaaaa3"].map((id) => ({ id, name: id, imageUrl: null, country: "FRA" }));
const match = (id, leagueId, home, away, hs, as, day, xg) => ({
  id, leagueId, date: day, timeUtc: "19:00", status: "finished",
  home: { id: home, name: home, imageUrl: null, score: hs },
  away: { id: away, name: away, imageUrl: null, score: as },
  coverage: { teamStatsReliable: true },
  stats: [{ key: "expected_goals", home: xg[0], away: xg[1] }, { key: "total_shots", home: 14, away: 9 }],
});
const MATCHES = [
  match("m_aaaaa1", LIGUE_1.id, "t_aaaaa1", "t_aaaaa2", 2, 0, "2025-08-16", [1.9, 0.4]),
  match("m_aaaaa2", LIGUE_1.id, "t_aaaaa2", "t_aaaaa3", 1, 1, "2025-08-23", [1.1, 0.9]),
  match("m_aaaaa3", LIGUE_1.id, "t_aaaaa3", "t_aaaaa1", 0, 3, "2025-08-30", [0.3, 2.6]),
  // A club's own read also carries its other competitions: they are not the league's.
  match("m_aaaaa4", CUP, "t_aaaaa1", "t_outsid", 1, 0, "2025-09-17", [1.2, 0.2]),
  { ...match("m_aaaaa5", LIGUE_1.id, "t_aaaaa1", "t_aaaaa3", null, null, "2026-02-01", [null, null]), status: "not_started" },
];
const page = (matches) => ({ pages: [{ matches, fixtures: [], appearances: [], teams: [], competitions: [] }] });

/** club-scout.js with its real code; React, the football context and the reads stubbed. */
function loadClubScout(reads, params_seen, standings = async () => ({ ok: false }), wait, {
  matches = MATCHES, CompressionStream = globalThis.CompressionStream, DecompressionStream = globalThis.DecompressionStream,
  Response = globalThis.Response,
} = {}) {
  const stubs = {
    react: React,
    "../hooks/FootballContext.jsx": { useFootball: () => null },
    "../data-url.js": { apiUrl: (p) => p },
    // The league's official table, for the points it took from a club; every other read is a mistake.
    "./public-api-fetch.js": {
      publicApiFetch: async (url) =>
        url.startsWith("/api/standings?") ? standings(url) : assert.fail("no other read"),
    },
    "./compact-reads.js": {
      compactGeneration: (manifest) => manifest?.publicationVersion || "",
      compactScope: (ids) => ids.join(","),
      supportsCompactRead: (manifest, kind) => manifest?.capabilities?.compactReads?.[kind] === true,
      readCompact: async () => assert.fail("no single read"),
      readCompactPages: async (kind, params) => {
        reads.push([kind, params.team || params.league || params.leagues, params.detail || ""]);
        params_seen?.push([kind, params]);
        await wait?.(kind, params);
        // The league's clubs are read by name and crest alone: no analysis.
        if (kind === "clubs") return assert.equal(params.analysis, undefined), { pages: [{ clubs: CLUBS }] };
        if (kind === "league")
          return page(matches.filter((m) => m.leagueId === params.league && (!params.played || m.status === "finished")));
        if (kind === "club") return page(MATCHES.filter((m) => m.home.id === params.team || m.away.id === params.team));
        return assert.fail("unexpected read " + kind);
      },
    },
  };
  const cache = new Map();
  const load = (file) => {
    if (cache.has(file)) return cache.get(file).exports;
    const mod = { exports: {} };
    cache.set(file, mod);
    const code = compileSource(fs.readFileSync(file, "utf8"), file);
    vm.runInThisContext("(function(require,module,exports,process,CompressionStream,DecompressionStream,Response){" + code + "\n})", { filename: file })(
      (name) => {
        if (name in stubs && (file.endsWith("club-scout.js") || name === "react")) return stubs[name];
        if (!name.startsWith(".")) return requireLocal(name);
        return load(path.resolve(path.dirname(file), name));
      },
      mod,
      mod.exports,
      process,
      CompressionStream,
      DecompressionStream,
      Response,
    );
    return mod.exports;
  };
  return load(path.join(root, "dashboard/frontend/src/services/club-scout.js"));
}

test("one read of the league's matches gives the cohort read club by club", async () => {
  const reads = [];
  const scout = loadClubScout(reads);
  const publication = { season: "2025/2026", generation: "7" };
  const byClub = await scout.leagueCohort(LIGUE_1, publication).promise;
  assert.deepEqual(reads, [
    ["clubs", LIGUE_1.id, ""],
    ["club", "t_aaaaa1", "summary"],
    ["club", "t_aaaaa2", "summary"],
    ["club", "t_aaaaa3", "summary"],
  ]);
  reads.length = 0;
  // Another publication: the cohort of a league is kept per publication.
  const whole = await scout.leagueCohort(LIGUE_1, { ...publication, generation: "8", whole: true }).promise;
  assert.deepEqual(reads, [
    ["clubs", LIGUE_1.id, ""],
    ["league", LIGUE_1.id, "summary"],
  ]);
  assert.deepEqual(JSON.parse(JSON.stringify(whole)), JSON.parse(JSON.stringify(byClub)));
  assert.deepEqual(
    whole.clubs.map((c) => [c.id, c.position, c.record.matches, c.record.points]),
    [["t_aaaaa1", 1, 2, 6], ["t_aaaaa2", 2, 2, 1], ["t_aaaaa3", 3, 2, 1]],
  );
  // The cup match and the match to come count for no club of the league.
  assert.ok(whole.clubs.every((c) => c.rows.every((row) => row.match.leagueId === LIGUE_1.id && row.match.status === "finished")));
});

test("the league's matches name no publication where the API validates them by their version", async () => {
  const reads = [],
    params = [];
  const scout = loadClubScout(reads, params);
  const publication = { season: "2025/2026", generation: "12", whole: true, played: true };
  const pinned = await scout.leagueCohort(LIGUE_1, publication).promise;
  const kept = await scout.leagueCohort(LIGUE_1, { ...publication, generation: "13", versioned: { league: true } }).promise;
  assert.deepEqual(JSON.parse(JSON.stringify(kept)), JSON.parse(JSON.stringify(pinned)));
  // The league's clubs are still the publication's; its matches name none.
  assert.deepEqual(
    params.map(([kind, p]) => [kind, p.generation]),
    [["clubs", "12"], ["league", "12"], ["clubs", "13"], ["league", undefined]],
  );
});

test("the same publication is read once, whoever asks", async () => {
  const reads = [];
  const scout = loadClubScout(reads);
  const publication = { season: "2025/2026", generation: "9", whole: true };
  const [a, b] = await Promise.all([scout.leagueCohort(LIGUE_1, publication).promise, scout.leagueCohort(LIGUE_1, publication).promise]);
  assert.equal(a, b);
  assert.equal(reads.length, 2);
});

test("a page left open keeps the last two publications' cohorts, not every one since it was opened", async () => {
  const reads = [];
  const scout = loadClubScout(reads);
  const cohort = (generation) => scout.leagueCohort(LIGUE_1, { season: "2025/2026", generation: String(generation), whole: true }).promise;
  for (let generation = 30; generation < 50; generation++) await cohort(generation);
  assert.equal(reads.length, 40);
  // The publication shown and the one before it are not read again.
  const [shown, before] = [await cohort(49), await cohort(48)];
  assert.equal(await cohort(49), shown);
  assert.equal(await cohort(48), before);
  assert.equal(reads.length, 40);
  // The older ones were let go: asked for, they are read again.
  await cohort(30);
  assert.equal(reads.length, 42);
});

test("two seasons and several leagues of one publication are all kept", async () => {
  const reads = [];
  const scout = loadClubScout(reads);
  const asked = [];
  for (const season of ["2024/2025", "2025/2026"])
    for (const id of ["l_3FJFUl", "l_aaaaa1", "l_aaaaa2"]) asked.push([{ ...LIGUE_1, id }, { season, generation: "60", whole: true }]);
  const first = await Promise.all(asked.map(([league, publication]) => scout.leagueCohort(league, publication).promise));
  const count = reads.length;
  const again = await Promise.all(asked.map(([league, publication]) => scout.leagueCohort(league, publication).promise));
  again.forEach((value, i) => assert.equal(value, first[i]));
  assert.equal(reads.length, count);
});

const publication = { season: "2027/2028", generation: "61", whole: true };
const capacity = EUROPE_FOCUS_COUNTRIES.size + 1;
const leagueChoices = (length) => Array.from({ length }, (_, i) => ({ ...LIGUE_1, id: `l_${String(i).padStart(6, "0")}` }));
const choices = leagueChoices(capacity + 1);

test("the comparison picker and direct reads share the most recently used leagues of each publication", async () => {
  const reads = [];
  let offline = false;
  const scout = loadClubScout(reads, undefined, undefined, () => {
    if (offline) throw new Error("offline");
  });
  const pick = (league, pub = publication) => scout.referentialLoad([league], pub).promise;
  const next = { ...publication, generation: "62" };
  const held = [];
  for (const league of choices.slice(0, capacity)) held.push(await pick(league));
  const other = await pick(choices[2], next);
  assert.equal(await pick(choices[0]), held[0]);
  assert.equal(await scout.leagueCohort(choices[1], publication).promise, held[1][0]);
  await pick(choices[capacity]);
  const count = reads.length;
  offline = true;
  assert.equal(await pick(choices[2], next), other);
  for (const [i, value] of held.entries()) {
    if (i !== 2) assert.equal(await pick(choices[i]), value);
  }
  assert.equal(reads.length, count);
  await assert.rejects(pick(choices[2]), /offline/);
  offline = false;
  const again = await pick(choices[2]);
  assert.deepEqual(again, held[2]);
  assert.equal(reads.length, count + 4, "one failed and one successful pair of reads");
});

test("a group releases an old league and reuses the rest on its next visit", async () => {
  const reads = [];
  const scout = loadClubScout(reads);
  const group = () => scout.referentialLoad(choices.slice(0, 2), publication).promise;
  const first = await group();
  for (const league of choices.slice(1)) await scout.leagueCohort(league, publication).promise;
  const count = reads.length;
  const again = await group();
  assert.equal(reads.length, count + 2);
  assert.equal(again[1], first[1]);
  assert.deepEqual(again, first);
});

test("six comparisons across two seasons stay ready in both publications", async () => {
  const reads = [];
  const scout = loadClubScout(reads);
  const picks = [];
  for (const generation of ["61", "62"])
    for (const season of ["2026/2027", "2027/2028"])
      for (const league of choices.slice(0, 3))
        picks.push(() => scout.referentialLoad([league], { ...publication, generation, season }).promise);
  const first = await Promise.all(picks.map((pick) => pick()));
  for (let turn = 0; turn < 3; turn++)
    for (const [i, pick] of picks.entries()) assert.equal(await pick(), first[i]);
  assert.equal(reads.length, 2 * picks.length);
});

test("a pending comparison stays shared while other leagues come and go", async () => {
  const reads = [];
  let finish;
  const slow = new Promise((resolve) => { finish = resolve; });
  const scout = loadClubScout(reads, undefined, undefined, (kind, { league }) => league === LIGUE_1.id ? slow : null);
  const group = [choices[0], LIGUE_1];
  const first = scout.referentialLoad(group, publication);
  const direct = scout.leagueCohort(LIGUE_1, publication);
  const ready = await scout.leagueCohort(choices[0], publication).promise;
  for (const league of choices) await scout.referentialLoad([league], publication).promise;
  const count = reads.length;
  assert.equal(scout.referentialLoad(group, publication), first);
  finish();
  assert.equal((await first.promise)[1], await direct.promise);
  assert.equal(direct.listeners.size, 0);
  assert.equal(await scout.leagueCohort(choices[0], publication).promise, ready);
  assert.equal(scout.leagueCohort(LIGUE_1, publication), direct);
  assert.equal(reads.length, count);
  await scout.leagueCohort(choices[1], publication).promise;
  assert.equal(reads.length, count + 2);
});

test("a failed group lets go of its earlier leagues", async () => {
  const reads = [];
  let fail;
  const stalled = new Promise((_, reject) => { fail = reject; });
  const scout = loadClubScout(reads, undefined, undefined, (kind, { league }) => league === LIGUE_1.id ? stalled : null);
  const group = scout.referentialLoad([choices[0], LIGUE_1], publication);
  const first = await scout.leagueCohort(choices[0], publication).promise;
  for (const league of choices.slice(1)) await scout.leagueCohort(league, publication).promise;
  const count = reads.length;
  fail(new Error("network"));
  await assert.rejects(group.promise, /network/);
  assert.equal(group.waitingFor?.length ?? 0, 0, "a mounted error state holds no league through the group");
  assert.deepEqual(await scout.leagueCohort(choices[0], publication).promise, first);
  assert.equal(reads.length, count + 2);
});

test("browsing other leagues keeps a prepared club's cohort for its detailed dossier", async () => {
  const reads = [];
  const scout = loadClubScout(reads);
  const manifest = { publicationVersion: publication.generation, capabilities: { compactReads: { league: true } } };
  const start = (detail) => scout.startClubDossier(CLUBS[0].id, { manifest, season: publication.season }, { detail });
  start(false);
  await new Promise(setImmediate);
  const cohort = await scout.leagueCohort(LIGUE_1, publication).promise;
  for (const league of choices) await scout.referentialLoad([league], publication).promise;
  const count = reads.length;
  start(true);
  await new Promise(setImmediate);
  assert.deepEqual(reads.slice(count), [["club", CLUBS[0].id, ""]]);
  assert.equal(await scout.leagueCohort(LIGUE_1, publication).promise, cohort);
});

test("reopening a displaced league offline restores its matches and official deductions within this publication", async () => {
  const reads = [];
  let blocked = false, calls = 0;
  const table = async () => {
    calls++;
    const rows = CLUBS.map(({ id }, index) => ({ id, wins: index ? 0 : 2, draws: 0, losses: 0, played: index ? 0 : 2, points: 0 }));
    return { ok: true, json: async () => ({ source: "SportScore", tables: [{ rows }] }) };
  };
  const scout = loadClubScout(reads, undefined, table, () => {
    if (blocked) throw new Error("offline");
  });
  const pub = { ...publication, played: true };
  const load = (league, at = pub) => scout.referentialLoad([league], at).promise;
  const first = await load(LIGUE_1);
  assert.equal(first[0].clubs[2].record.deducted, 6);
  for (const league of choices) await load(league);
  const count = reads.length;
  blocked = true;
  const again = load(LIGUE_1);
  assert.equal(load(LIGUE_1), again);
  assert.deepEqual(await again, first);
  assert.equal(calls, 1);
  assert.equal(reads.length, count);
  await assert.rejects(load(LIGUE_1, { ...pub, season: "2028/2029" }), /offline/);
  await assert.rejects(load(LIGUE_1, { ...pub, generation: "62" }), /offline/);
});

async function displaced(options) {
  const reads = [];
  const scout = loadClubScout(reads, undefined, undefined, undefined, options);
  const load = (league, generation = publication.generation) =>
    scout.leagueCohort(league, { ...publication, generation, played: true }).promise;
  const first = await load(LIGUE_1);
  for (const league of choices) await load(league);
  return { first, reads, count: reads.length, revisit: (generation) => load(LIGUE_1, generation) };
}

test("ranking starts as soon as the matches arrive, even while the official table is pending", async () => {
  const table = Promise.withResolvers();
  let measured = false;
  const matches = [{ ...MATCHES[0], get stats() { measured = true; return MATCHES[0].stats; } }];
  const scout = loadClubScout([], undefined, () => table.promise, undefined, { matches });
  const result = scout.leagueCohort(LIGUE_1, publication).promise;
  await new Promise(setImmediate);
  const early = measured;
  table.resolve({ ok: false });
  await result;
  assert.equal(early, true);
});

test("the reserve skips empty, unrankable and oversized inputs", async () => {
  for (const matches of [
    [],
    [{ ...MATCHES[0], home: { ...MATCHES[0].home, score: null } }],
    [{ ...MATCHES[0], extra: "x".repeat(3 * 1024 ** 2) }],
  ]) {
    const { revisit, reads, count } = await displaced({ matches });
    await revisit();
    assert.equal(reads.length, count + 2);
  }
});

test("a large competition with all team statistics can reopen without compression support", async () => {
  const matches = [{ ...MATCHES[0], extra: "x".repeat(2_700_000) }];
  const { revisit, first, reads, count } = await displaced({ matches, CompressionStream: null });
  assert.deepEqual(await revisit(), first);
  assert.equal(reads.length, count);
});

// Match the packed sizes of full seasons, smaller leagues and a mix of both.
// Raw bytes keep the eviction boundary independent of the browser's gzip.
for (const [older, bytes] of [[12, 115_000], [92, 23_000], [122, 54_000]]) {
  test(`reopening ${capacity + older} comparisons in order avoids a second round of reads`, async () => {
    const leagues = leagueChoices(capacity + older);
    const matches = leagues.map(({ id }) => ({ ...MATCHES[0], leagueId: id, extra: "x".repeat(bytes) }));
    const reads = [];
    const scout = loadClubScout(reads, undefined, undefined, undefined, { matches, CompressionStream: null });
    const load = (league) => scout.referentialLoad([league], { ...publication, played: true }).promise;
    for (const league of leagues) await load(league);
    const count = reads.length;
    for (const league of leagues) await load(league);
    assert.equal(reads.length, count);
  });
}

test("compressing a full season avoids a second raw copy", async () => {
  const packing = hold(CompressionStream);
  const matches = [{ ...MATCHES[0], extra: "x".repeat(1_750_000) }];
  let copied = 0;
  class MeasuredResponse extends Response {
    constructor(body) {
      if (body instanceof Uint8Array) copied += body.byteLength;
      super(body);
    }
  }
  const { revisit, first, reads, count } = await displaced({ matches, CompressionStream: packing.stream, Response: MeasuredResponse });
  await packing.finish();
  assert.equal(copied, 0, "building a response from raw bytes copies the entire season before gzip");
  assert.deepEqual(await revisit(), first);
  assert.equal(reads.length, count);
});

test("reopening nine full seasons keeps the next league available even while compression is busy", async () => {
  const packing = hold(CompressionStream);
  const matches = choices.map(({ id }) => ({ ...MATCHES[0], leagueId: id, extra: "x".repeat(1_750_000) }));
  const reads = [];
  const scout = loadClubScout(reads, undefined, undefined, undefined, { matches, CompressionStream: packing.stream });
  const load = (league) => scout.referentialLoad([league], { ...publication, played: true }).promise;
  for (const league of choices) await load(league);
  await packing.started;
  const count = reads.length;
  for (const league of choices) await load(league);
  await packing.finish();
  assert.equal(reads.length, count);
});

test("only one more large season can wait for gzip and it expires with the publication", async () => {
  const packing = hold(CompressionStream);
  // Of seven displaced seasons, one is compressing, four fit as raw bytes,
  // and only the most recent waits for gzip.
  const leagues = leagueChoices(capacity + 7);
  const matches = leagues.map(({ id }) => ({ ...MATCHES[0], leagueId: id, extra: "x".repeat(1_750_000) }));
  const reads = [];
  const scout = loadClubScout(reads, undefined, undefined, undefined, { matches, CompressionStream: packing.stream });
  const load = (league, generation = publication.generation) =>
    scout.leagueCohort(league, { ...publication, generation, played: true }).promise;
  for (const league of leagues) await load(league);
  await packing.started;
  const count = reads.length;
  await load(choices[2]);
  assert.equal(reads.length, count);
  await load(choices[1]);
  assert.equal(reads.length, count + 2);
  await load(choices[5], "62");
  await load(choices[5], "63");
  await packing.finish();
  await load(choices[5]);
  assert.equal(reads.length, count + 8);
});

test("the byte limit drops the oldest inputs and a third publication releases the rest", async () => {
  const reads = [];
  const matches = choices.slice(0, 3).map((league) => ({
    ...MATCHES[0], leagueId: league.id, extra: "x".repeat(2_900_000),
  }));
  const scout = loadClubScout(reads, undefined, undefined, undefined, { matches, CompressionStream: null });
  const load = (league, generation = publication.generation) =>
    scout.leagueCohort(league, { ...publication, generation, played: true }).promise;
  const first = [];
  for (const league of [...choices, LIGUE_1, { ...LIGUE_1, id: CUP }]) first.push(await load(league));
  const count = reads.length;
  assert.deepEqual(await load(choices[2]), first[2]);
  assert.equal(reads.length, count);
  await load(choices[0]);
  assert.equal(reads.length, count + 2);
  await load(LIGUE_1, "62");
  await load(LIGUE_1, "63");
  await load(choices[1]);
  assert.equal(reads.length, count + 8);
});

// Hold the native stream's output until the page has moved to other publications.
function hold(Stream) {
  const started = Promise.withResolvers(), resume = Promise.withResolvers(), done = Promise.withResolvers();
  return {
    stream: class {
      constructor(format) {
        const stream = new Stream(format);
        this.writable = stream.writable;
        this.readable = stream.readable.pipeThrough(new TransformStream({
          async transform(chunk, controller) {
            started.resolve();
            await resume.promise;
            controller.enqueue(chunk);
          },
          flush() { done.resolve(); },
        }));
      }
    },
    started: started.promise,
    async finish() {
      resume.resolve();
      await done.promise;
      await new Promise(setImmediate);
    },
  };
}

test("a pending compression never delays a revisit or brings a discarded publication back", async () => {
  const packing = hold(CompressionStream);
  const { revisit, reads, count, first } = await displaced({ CompressionStream: packing.stream });
  await packing.started;
  assert.deepEqual(await revisit(), first);
  assert.equal(reads.length, count);
  await revisit("62");
  await revisit("63");
  await packing.finish();
  await revisit();
  assert.equal(reads.length, count + 6);
});

test("a restore finishing two publications late cannot replace a fresh read of the same key", async () => {
  const packing = hold(CompressionStream), restoring = hold(DecompressionStream);
  const { revisit, first } = await displaced({ CompressionStream: packing.stream, DecompressionStream: restoring.stream });
  await packing.finish();
  const pending = revisit();
  await restoring.started;
  await revisit("62");
  await revisit("63");
  const current = await revisit();
  await restoring.finish();
  const late = await pending;
  assert.deepEqual(late, first);
  assert.notEqual(current, late);
  assert.equal(await revisit(), current);
});

test("failed or unsupported compression keeps raw inputs, a decoder error falls back to a read", async () => {
  class Broken { constructor() { throw new Error("stream unavailable"); } }
  class FailingWrite extends TransformStream {
    constructor() { super({ transform() { throw new Error("write failed"); } }); }
  }
  for (const CompressionStream of [null, Broken, FailingWrite]) {
    const { revisit, first, reads, count } = await displaced({ CompressionStream });
    await new Promise(setImmediate);
    assert.deepEqual(await revisit(), first);
    assert.equal(reads.length, count);
  }
  const packing = hold(CompressionStream);
  const { revisit, first, reads, count } = await displaced({ CompressionStream: packing.stream, DecompressionStream: Broken });
  await packing.finish();
  assert.deepEqual(await revisit(), first);
  assert.equal(reads.length, count + 2);
});

test("a read let go that fails later does not take away the one that replaced it", async () => {
  const reads = [];
  const held = [];
  // The first read of the league at publication 70 waits, then fails.
  const scout = loadClubScout(reads, undefined, undefined, (kind, { generation }) =>
    kind === "league" && generation === "70" && !held.length ? new Promise((_, reject) => held.push(reject)) : null);
  const at = (generation) => scout.leagueCohort(LIGUE_1, { season: "2025/2026", generation, whole: true }).promise;
  const failing = assert.rejects(at("70"), /network/);
  await at("71");
  await at("72");
  const again = at("70");
  assert.equal(reads.length, 8, "publication 70, let go, is read again");
  const replaced = await again;
  held[0](new Error("network"));
  await failing;
  const count = reads.length;
  assert.equal(await at("70"), replaced);
  assert.equal(reads.length, count);
});

test("the finished matches alone give the same cohort", async () => {
  const reads = [];
  const scout = loadClubScout(reads);
  const all = await scout.leagueCohort(LIGUE_1, { season: "2025/2026", generation: "10", whole: true }).promise;
  const played = await scout.leagueCohort(LIGUE_1, { season: "2025/2026", generation: "11", whole: true, played: true }).promise;
  assert.deepEqual(JSON.parse(JSON.stringify(played)), JSON.parse(JSON.stringify(all)));
});

test("a club's league is its domestic competition with most matches played", () => {
  const scout = loadClubScout([]);
  const competitions = [
    { id: LIGUE_1.id, name: "Ligue 1", country: "FRA", imageUrl: "https://img.example/l1.png" },
    { id: CUP, name: "Champions League", country: "UEFA", imageUrl: null },
  ];
  const data = { matches: MATCHES, fixtures: [], appearances: [], teams: [], competitions };
  const { league, competitions: played } = scout.clubLeagues(data, "t_aaaaa1");
  assert.deepEqual([league.id, league.country, league.imageUrl], [LIGUE_1.id, "FRA", "https://img.example/l1.png"]);
  assert.deepEqual(played.map((c) => c.id), [LIGUE_1.id, CUP]);
  // Without a domestic competition, its first one; without a match, none.
  const european = { ...data, matches: MATCHES.filter((m) => m.leagueId === CUP) };
  assert.equal(scout.clubLeagues(european, "t_aaaaa1").league.id, CUP);
  assert.equal(scout.clubLeagues(data, "t_nobody").league, undefined);
});

test("the page's read of a club is recognised before its comparisons start", () => {
  const scout = loadClubScout([]);
  const own = MATCHES.filter((m) => [m.home.id, m.away.id].includes("t_aaaaa1"));
  assert.equal(scout.isClubRead({ matches: own }, "t_aaaaa1"), true);
  // The league's matches, or another club's read still on the page: not this club's.
  assert.equal(scout.isClubRead({ matches: MATCHES }, "t_aaaaa1"), false);
  assert.equal(scout.isClubRead({ matches: own }, "t_aaaaa2"), false);
  // A club without match statistics is ranked against nothing.
  assert.equal(scout.isClubRead({ matches: own.map((m) => ({ ...m, stats: [] })) }, "t_aaaaa1"), false);
  for (const data of [null, {}, { matches: [] }]) assert.equal(scout.isClubRead(data, "t_aaaaa1"), false);
  assert.equal(scout.isClubRead({ matches: own }, null), false);
});

test("the points a league took from a club are off its total and its place, not off what each match gave", async () => {
  const row = (id, wins, draws, losses, points) => ({ id, wins, draws, losses, played: wins + draws + losses, points });
  const official = (first) => ({
    source: "SportScore",
    tables: [{ rows: [row("t_aaaaa2", 0, 1, 1, 1), row("t_aaaaa3", 0, 1, 1, 1), row("t_aaaaa1", 2, 0, 0, first)] }],
  });
  const answers = (body, urls = []) => async (url) => (urls.push(url), { ok: true, json: async () => body });
  const publication = { season: "2025/2026", generation: "20", whole: true };
  const cohort = async (standings) => {
    const { clubs } = await loadClubScout([], undefined, standings).leagueCohort(LIGUE_1, publication).promise;
    return clubs;
  };
  const urls = [];
  const clubs = await cohort(answers(official(0), urls));
  assert.deepEqual(urls, [`/api/standings?competition=${LIGUE_1.id}&season=2025%2F2026`]);
  assert.deepEqual(
    clubs.map((c) => [c.id, c.position, c.record.points, c.record.deducted ?? 0]),
    [["t_aaaaa2", 1, 1, 0], ["t_aaaaa3", 2, 1, 0], ["t_aaaaa1", 3, 0, 6]],
  );
  // What its matches gave, beside their xPts, is what it was: only the total and the place move.
  const [same] = (await cohort()).filter((c) => c.id === "t_aaaaa1"),
    last = clubs[2];
  assert.equal(same.record.points, 6);
  assert.deepEqual(
    [last.pairedActualPoints, last.pairedPointsDelta, last.values, last.xptsPosition],
    [6, same.pairedPointsDelta, same.values, same.xptsPosition],
  );
  // Nothing taken, a table worked out from the results, several tables, no answer: the results' points.
  for (const standings of [
    answers(official(6)),
    answers({ ...official(0), source: "Vega" }),
    answers({ ...official(0), tables: [...official(0).tables, ...official(0).tables] }),
    answers({}),
    async () => ({ ok: false }),
    async () => {
      throw new Error("offline");
    },
  ])
    assert.deepEqual(
      (await cohort(standings)).map((c) => [c.id, c.record.points]),
      [["t_aaaaa1", 6], ["t_aaaaa2", 1], ["t_aaaaa3", 1]],
    );
});

test("a league without an official table asks for none", async () => {
  const other = { id: "l_nowhere", name: "Elsewhere", country: "XXX" };
  await loadClubScout([], undefined, async () => assert.fail("no table to read")).leagueCohort(other, {
    season: "2025/2026",
    generation: "21",
    whole: true,
  }).promise;
});
