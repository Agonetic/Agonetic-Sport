import test from "node:test";
import assert from "node:assert/strict";
import { loadDisciplineByMatch } from "../dashboard/frontend/src/services/player-discipline.js";
import { loadPlayerCompetitionFixtures } from "../dashboard/frontend/src/services/player-competition-fixtures.js";
import { playerCompetitionHistory } from "../dashboard/frontend/src/services/player-competition-history.js";
import { FootballDataClient } from "../dashboard/frontend/src/services/football-client.js";

const player = "p_000001",
  team = "t_000001",
  league = "l_000001",
  season = "2031/2032";
const manifest = {
  storage: "aws-relational",
  publicationVersion: "1",
  capabilities: { matchSheets: 20, compactReads: { club: true } },
};
const client = (config = manifest) =>
  new FootballDataClient({ manifest: config, data: { competitions: [] } });
const matches = (count) =>
  Array.from({ length: count }, (_, i) => ({
    id: "m_" + String(i + 1).padStart(6, "0"),
    season,
    status: "finished",
    leagueId: league,
    date: "2032-01-" + String((i % 28) + 1).padStart(2, "0"),
    home: { id: team },
    away: { id: "t_000002" },
  }));
const [a, b, c, d] = matches(4);
const native = { ...a, id: "m_v0001234" };
const empty = { yellow: 0, secondYellow: 0, directRed: 0 };
const event = (event_type) => ({
  minute: 48,
  period: 2,
  event_type,
  player: { id: player },
});
const events = (id) => ({
  match_id: id,
  events:
    id === a.id
      ? [event("yellowcard"), event("secondyellow"), event("redcard")]
      : [],
});
const people = Array.from({ length: 11 }, (_, i) => ({
  player_id: "p_" + String(i + 2).padStart(6, "0"),
}));
const lineup = (id) => ({
  match_id: id,
  home_team: { id: team },
  away_team: { id: "t_000002" },
  home: { confirmed: true, starters: people, subs: [] },
  away: { confirmed: false, starters: [], subs: [] },
});
const absent = {
  error: {
    code: "RESOURCE_NOT_FOUND",
    message: "Donnée indisponible.",
    retry: false,
  },
};
function intercept(t, handle) {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (input, { signal }) => {
    const u = new URL(input, "https://test");
    const parts = u.pathname.split("/");
    const ids = u.searchParams.get("ids")?.split(",") ?? [parts[3]];
    const family = parts.at(-1),
      group = u.searchParams.has("ids");
    const req = { ids, family, group, signal };
    calls.push(req);
    return handle(req);
  });
  return calls;
}
const serve = (
  { ids, family, group },
  value = family === "events" ? events : lineup,
) =>
  Response.json({
    data: group
      ? Object.fromEntries(
          [...ids].reverse().map((id) => [id, { data: value(id) }]),
        )
      : value(ids[0]),
  });
const cards = (client, games, signal) =>
  loadDisciplineByMatch(client, games, player, { signal });
const turn = () => new Promise((resolve) => setImmediate(resolve));

test("cold sheets only, full offline click-through, aliases, no sheet vs no cards", async (t) => {
  const calls = intercept(t, (req) => {
    if (!req.group) return serve(req);
    return Response.json({
      data: {
        [b.id]: absent,
        [native.id]: { aliasOf: a.id, data: events(a.id) },
        [c.id]: { data: events(c.id) },
      },
    });
  });
  const first = client();
  await first.ensureEndpoint(a, "events");
  const other = client();
  const result = await cards(other, [a, b, c, native, c, { id: "uefa:20001" }]);
  assert.deepEqual(
    calls.map((r) => r.ids),
    [[a.id], [b.id, c.id, native.id]],
  );
  assert.deepEqual(result.get(a.id), {
    yellow: 1,
    secondYellow: 1,
    directRed: 0,
  });
  assert.deepEqual(result.get(native.id), result.get(a.id));
  assert.deepEqual(result.get(c.id), empty);
  assert.equal(result.has(b.id), false);
  assert.equal(
    (await other.ensureEndpoint(b, "events")).code,
    "RESOURCE_NOT_FOUND",
  );
  assert.deepEqual(
    (await client().ensureEndpoint(native, "events")).data,
    events(a.id),
  );
  assert.equal(calls.length, 2);
  other.forgetAbsent(b.id);
  await cards(other, [a, b, c]);
  assert.deepEqual(
    calls.map((r) => r.ids),
    [[a.id], [b.id, c.id, native.id], [b.id]],
  );
});

test("only finished gaps get lineups, including unknown, confirmed bench and partial sheets", async (t) => {
  const games = matches(8);
  games.at(-1).status = "not_started";
  const [one, two, three, four, five, six, seven] = games;
  const calls = intercept(t, (req) => {
    if (!req.group) return serve(req);
    const data = Object.fromEntries(
      req.ids.map((id) => [id, { data: lineup(id) }]),
    );
    data[two.id] = absent;
    data[three.id].data.home.confirmed = false;
    data[four.id].data.home.starters = people.slice(1);
    data[five.id].data.home.starters = [...people.slice(1), people.at(-1)];
    data[six.id].data.home.subs = [{ player_id: player }];
    data[six.id].data.away_team.id = null;
    return Response.json({ data });
  });
  const appearance = {
    playerId: player,
    leagueId: league,
    teamId: team,
    minutes: 20,
  };
  const appearances = [one, seven].map((m) => ({
    ...appearance,
    id: m.id + ":" + player,
    matchId: m.id,
    date: m.date,
  }));
  const data = {
    matches: games,
    appearances,
    fixtures: games,
    competitions: [],
    teams: [],
    metrics: [],
    meta: {},
  };
  const entries = [{ season, data }];
  const fetcher = async () =>
    Response.json({
      data,
      pagination: { page: 1, pages: 1, total: 8, limit: 25, generation: "1" },
      meta: { generation: "1" },
    });
  const rows = await loadPlayerCompetitionFixtures(
    manifest,
    entries,
    player,
    league,
    { client: client(), fetcher },
  );
  assert.deepEqual(
    calls.map((r) => r.ids),
    [games.slice(1, 6).map((m) => m.id)],
  );
  assert.equal(rows[1].lineup, null);
  assert.equal(rows[2].lineup.confirmed, false);
  assert.equal(rows[3].lineup.complete, false);
  assert.equal(rows[4].lineup.complete, false);
  assert.equal(rows[5].lineup.complete, true);
  const detail = playerCompetitionHistory(entries, player, league, rows, {
    from: "2032-01-02",
    to: "2032-01-06",
  });
  assert.deepEqual(
    detail.rows.map((r) => r.status),
    ["substitute_unknown", ...Array(4).fill("participation_unknown")],
  );
  assert.deepEqual(detail.groups[0].cardMatchIds, [six.id]);
  assert.deepEqual(
    (await client().ensureEndpoint(three, "lineups")).data.home.confirmed,
    false,
  );
  assert.equal(calls.length, 1);
});

test("a transfer can need both sides of one sheet while other leagues stay out", async (t) => {
  const away = a.away.id;
  const foreign = { ...d, leagueId: "l_000002" };
  const entries = [
    {
      season,
      data: {
        appearances: [team, away].map((teamId) => ({
          playerId: player,
          leagueId: league,
          teamId,
        })),
      },
    },
  ];
  const fetcher = async (input) => {
    const current = new URL(input, "https://test").searchParams.get("team");
    const fixtures = [a, current === team ? b : c, foreign];
    return Response.json({
      data: {
        fixtures,
        matches: [],
        appearances: [],
        competitions: [],
        teams: [],
        metrics: [],
        meta: {},
      },
      pagination: { page: 1, pages: 1, total: 3, limit: 25, generation: "1" },
      meta: { generation: "1" },
    });
  };
  const calls = intercept(t, (req) => serve(req));
  const rows = await loadPlayerCompetitionFixtures(
    manifest,
    entries,
    player,
    league,
    { client: client(), fetcher },
  );
  assert.deepEqual(
    calls.map((r) => r.ids),
    [[a.id, b.id, c.id]],
  );
  assert.deepEqual(
    rows.map(({ teamId, match, lineup }) => [
      teamId,
      match.id,
      lineup.complete,
    ]),
    [
      [team, a.id, true],
      [team, b.id, true],
      [away, a.id, false],
      [away, c.id, false],
    ],
  );
});

test("only the missing or malformed members are retried on re-entry", async (t) => {
  const calls = intercept(t, (req) =>
    req.group && req.ids.length === 4
      ? Response.json({
          data: {
            [a.id]: { data: events(a.id) },
            [b.id]: { data: events(c.id) },
            [c.id]: { data: { match_id: c.id } },
          },
        })
      : serve(req),
  );
  const owner = client();
  assert.deepEqual([...(await cards(owner, [a, b, c, d])).keys()], [a.id]);
  assert.equal((await cards(owner, [a, b, c, d])).size, 4);
  assert.deepEqual(
    calls.map((r) => r.ids),
    [
      [a.id, b.id, c.id, d.id],
      [b.id, c.id, d.id],
    ],
  );
});

const brokenJson = (body = "{", headers = {}, status = 200) =>
  new Response(body, {
    status,
    headers: { "content-type": "application/json; charset=utf-8", ...headers },
  });

test("a broken JSON reply waits for another visit, including when it breaks twice", async (t) => {
  const many = matches(38),
    left = client(),
    right = client();
  const broken = ["{", ""];
  const calls = intercept(t, (req) =>
    req.ids.includes(a.id) && broken.length
      ? brokenJson(broken.shift())
      : serve(req),
  );
  for (const [size, count] of [
    [25, 3],
    [25, 4],
    [38, 5],
  ]) {
    const [first, second] = await Promise.all([
      cards(left, many),
      cards(right, many),
    ]);
    assert.equal(first.size, size);
    assert.deepEqual(first, second);
    assert.equal(calls.length, count);
    if (count > 3) assert.deepEqual(calls.at(-1).ids, calls[0].ids);
  }
});

const heldSheet = { "retry-after": "90" };
for (const [name, status, headers, body] of [
  ["unreadable", 200, heldSheet, "{"],
  ["missing envelope", 200, heldSheet, "{}"],
  ["missing members", 200, heldSheet, '{"data":{}}'],
  [
    "provider hold",
    200,
    { "x-amzn-errortype": "TooManyRequestsException" },
    "{",
  ],
  ["HTML", 200, { "content-type": "text/html" }, "<error>"],
  ["refusal", 403, {}, "null"],
  ["rate limit", 429, heldSheet, "null"],
  ["busy server", 503, heldSheet, "null"],
])
  test("broken replies respect " + name + " on return", async (t) => {
    const owner = client();
    let time = Date.now();
    t.mock.method(Date, "now", () => time);
    const calls = intercept(t, (req) =>
      calls.length === 1 ? brokenJson(body, headers, status) : serve(req),
    );
    assert.equal((await cards(owner, [a, b, c])).size, 0);
    time += 89000;
    assert.equal((await cards(owner, [a, b])).size, 0);
    assert.equal(calls.length, 1);
    time += 2000;
    const expired = status === 429 || status === 503;
    assert.equal((await cards(owner, [a, b, c])).size, expired ? 3 : 0);
    assert.equal(calls.length, expired ? 2 : 1);
  });

test("a wait on an incomplete group keeps valid and explicitly unavailable members intact", async (t) => {
  const owner = client(),
    data = { [a.id]: { data: events(a.id) }, [b.id]: absent };
  const calls = intercept(t, () =>
    Response.json({ data }, { headers: heldSheet }),
  );
  assert.deepEqual([...(await cards(owner, [a, b, c, d])).keys()], [a.id]);
  assert.equal(
    (await owner.ensureEndpoint(b, "events")).code,
    "RESOURCE_NOT_FOUND",
  );
  assert.equal((await cards(owner, [c, d])).size, 0);
  assert.equal(calls.length, 1);
});

test("a successful individual read retains its complete API envelope", async (t) => {
  const owner = client(),
    reply = { ok: true, data: events(a.id), available: true };
  intercept(t, () => Response.json(reply, { headers: heldSheet }));
  assert.deepEqual(await owner.request("matches/" + a.id + "/events"), reply);
});

for (const [status, code, hold = false] of [
  [401, "PLAN_REQUIRED"],
  [403, "FORBIDDEN"],
  [404, "OTHER"],
  [429, "THROTTLED", true],
  [503, "THROTTLED", true],
  [503, "DATA_UNAVAILABLE"],
]) {
  test(
    "a refusal " +
      status +
      (hold ? " with Retry-After" : "") +
      " does not fan out or become absence",
    async (t) => {
      let refuse = true;
      const calls = intercept(t, (req) =>
        refuse
          ? Response.json(
              { error: { code, message: code } },
              {
                status,
                headers: hold ? { "retry-after": "30" } : {},
              },
            )
          : serve(req),
      );
      const owner = client();
      assert.equal((await cards(owner, [a, b, c])).size, 0);
      assert.equal(calls.length, 1);
      refuse = false;
      const transient = status === 503 && !hold;
      const overlap = await cards(owner, [b, c, d]);
      assert.equal(overlap.size, transient ? 3 : 1);
      assert.deepEqual(
        calls.map((r) => r.ids),
        [[a.id, b.id, c.id], transient ? [b.id, c.id, d.id] : [d.id]],
      );
      assert.equal((await cards(owner, [a, b, c])).size, transient ? 3 : 0);
      assert.equal(calls.length, transient ? 3 : 2);
    },
  );
}
test("recovery accepts an individual read another route has already warmed", async (t) => {
  let refuse = true;
  const calls = intercept(t, (req) =>
    refuse
      ? Response.json({ error: { code: "DATA_UNAVAILABLE" } }, { status: 503 })
      : serve(req),
  );
  const owner = client();
  assert.equal((await cards(owner, [a, b, c])).size, 0);
  refuse = false;
  await client().ensureEndpoint(b, "events");
  assert.equal((await cards(owner, [a, b, c])).size, 3);
  assert.deepEqual(
    calls.map((r) => r.ids),
    [[a.id, b.id, c.id], [b.id], [a.id, c.id]],
  );
});

test("an older manifest stays on singles, a rolled back API only gets bounded singles after an explicit route 404", async (t) => {
  let active = 0,
    peak = 0;
  const calls = intercept(t, async (req) => {
    peak = Math.max(peak, ++active);
    await turn();
    active--;
    return req.group ? Response.json(absent, { status: 404 }) : serve(req);
  });
  const collection = matches(82);
  assert.equal(
    (await cards(client({ ...manifest, capabilities: {} }), [a, b, c])).size,
    3,
  );
  assert.equal(calls.length, 3);
  assert.equal((await cards(client(), collection)).size, collection.length);
  assert.ok(peak <= 3);
  assert.equal(calls.filter((r) => !r.group).length, collection.length);
  assert.ok(
    calls.filter((r) => r.group).length > 0 &&
      calls.filter((r) => r.group).length <= 3,
  );
});
test("a single in flight is joined and another reader keeps a group alive", async (t) => {
  const waits = [];
  const calls = intercept(
    t,
    (req) => new Promise((resolve) => waits.push(() => resolve(serve(req)))),
  );
  const owner = client();
  const pending = owner.ensureEndpoint(a, "events");
  await turn();
  const controller = new AbortController();
  const result = cards(client(), [a, b, c], controller.signal);
  await turn();
  assert.deepEqual(
    calls.map((r) => r.ids),
    [[a.id], [b.id, c.id]],
  );
  const retained = client().ensureEndpoint(c, "events");
  await turn();
  controller.abort();
  await assert.rejects(result, { name: "AbortError" });
  await turn();
  assert.ok(calls.every((r) => !r.signal.aborted));
  waits.forEach((f) => f());
  assert.deepEqual((await pending).data, events(a.id));
  assert.deepEqual((await retained).data, events(c.id));
  assert.equal(calls.length, 2);
});
test("last reader abort releases each pending member and stops queued groups", async (t) => {
  const calls = intercept(
    t,
    (req) =>
      new Promise((resolve, reject) =>
        req.signal.addEventListener("abort", () => reject(req.signal.reason)),
      ),
  );
  const owner = client(),
    controller = new AbortController();
  const result = cards(owner, matches(1000), controller.signal);
  await turn();
  controller.abort();
  await assert.rejects(result, { name: "AbortError" });
  await turn();
  assert.deepEqual(
    calls.map((r) => r.ids.length),
    [20, 20, 20],
  );
  assert.ok(calls.every((r) => r.signal.aborted));
  assert.equal(owner.payloads.size, 0);
});

test("late answers stay with their publication, a same-turn remount can share, and expired sheets refresh", async (t) => {
  let now = Date.now();
  t.mock.method(Date, "now", () => now);
  const waits = [];
  const calls = intercept(
    t,
    (req) => new Promise((resolve) => waits.push(() => resolve(serve(req)))),
  );
  const owner = client(),
    controller = new AbortController();
  const first = cards(owner, [b, c], controller.signal);
  await turn();
  controller.abort();
  const replacement = cards(owner, [b, c]);
  await assert.rejects(first, { name: "AbortError" });
  await turn();
  assert.equal(calls.length, 1);
  owner.manifest = { ...manifest, publicationVersion: "new" };
  const updated = cards(owner, [b, c]);
  await turn();
  assert.equal(calls.length, 2);
  waits[1]();
  assert.equal((await updated).size, 2);
  const current = owner.payloads.get(b.id + ":events");
  waits[0]();
  assert.equal((await replacement).size, 2);
  assert.equal(owner.payloads.get(b.id + ":events"), current);
  await cards(owner, [b, c]);
  assert.equal(calls.length, 2);
  now += 300001;
  const expired = cards(owner, [b, c]);
  await turn();
  assert.equal(calls.length, 3);
  waits[2]();
  await expired;
});
test("a failed group leaves its siblings intact and a later read asks only that group", async (t) => {
  let failed = false;
  const calls = intercept(t, (req) => {
    if (req.group && req.ids.includes(a.id) && !failed) {
      failed = true;
      return Response.json(
        { error: { code: "DATA_UNAVAILABLE" } },
        { status: 503 },
      );
    }
    return serve(req);
  });
  const collection = matches(38),
    owner = client();
  assert.equal((await cards(owner, collection)).size, 25);
  assert.deepEqual(
    calls.map((r) => r.ids.length).sort((a, b) => a - b),
    [12, 13, 13],
  );
  assert.equal((await cards(owner, collection)).size, 38);
  assert.equal(calls.length, 4);
  assert.deepEqual(
    calls.at(-1).ids,
    collection.slice(0, 13).map((m) => m.id),
  );
});
test("the public wait starts at receipt and retains no unrelated HTTP statuses", async () => {
  const { createPublicApiTransport, publicApiRetryAt, wasPublicApiThrottle } =
    await import("../dashboard/frontend/src/services/public-api-fetch.js");
  const start = Date.UTC(2032, 1, 25);
  let now = start;
  const transport = createPublicApiTransport({
    now: () => now,
    sleep: async () => {},
  });
  for (const [status, header, expected] of [
    [429, "30", start + 30000],
    [503, new Date(start + 60000).toUTCString(), start + 60000],
    [429, undefined, Infinity],
    [429, "not a date", Infinity],
    [503, new Date(start - 60000).toUTCString(), Infinity],
    [503, "bad", undefined],
    [403, "30", undefined],
  ]) {
    now = start;
    const r = await transport.read(
      "/test",
      {},
      async () =>
        new Response(null, {
          status,
          headers: header ? { "retry-after": header } : {},
        }),
    );
    now += 9000;
    assert.equal(wasPublicApiThrottle(r), expected !== undefined);
    assert.equal(publicApiRetryAt(r), expected);
  }
});

for (const status of [429, 503]) {
  test(
    "an explicit return after the " +
      status +
      " wait retries only outstanding keys",
    async (t) => {
      const { canRetrySheets } =
        await import("../dashboard/frontend/src/services/player-match-sheets.js");
      const start = Date.now();
      let time = start;
      t.mock.method(Date, "now", () => time);
      const header =
        status === 429 ? "60" : new Date(start + 60000).toUTCString();
      const calls = intercept(t, (req) => {
        if (!req.ids.includes(a.id) || time >= start + 60000) return serve(req);
        const response = Response.json(
          { error: { code: "DATA_UNAVAILABLE" } },
          { status, headers: { "retry-after": header } },
        );
        const json = response.json.bind(response);
        response.json = async () => {
          time += 30000;
          return json();
        };
        return response;
      });
      const owner = client();
      const first = await cards(owner, [a, b, c]);
      assert.equal(first.size, 0);
      assert.equal(canRetrySheets(first), false);
      time = start + 58000;
      assert.equal((await cards(owner, [a, b, c, d])).size, 1);
      assert.deepEqual(
        calls.map((r) => r.ids),
        [[a.id, b.id, c.id], [d.id]],
      );
      time = start + 62000;
      assert.equal(canRetrySheets(first), true);
      assert.equal(calls.length, 2);
      await client().ensureEndpoint(b, "events");
      assert.equal((await cards(owner, [a, b, c, d])).size, 4);
      assert.deepEqual(
        calls.map((r) => r.ids),
        [[a.id, b.id, c.id], [d.id], [b.id], [a.id, c.id]],
      );
    },
  );
}

test("a Retry-After header alone never permits fallback or converts a refusal into missing coverage", async (t) => {
  let reply;
  const calls = intercept(t, () =>
    Response.json(
      { error: { code: reply.code } },
      { status: reply.status, headers: { "retry-after": reply.header } },
    ),
  );
  for (const [status, code, header = "30"] of [
    [401, "PLAN_REQUIRED"],
    [403, "FORBIDDEN"],
    [404, "RESOURCE_NOT_FOUND"],
    [413, "PAGE_TOO_LARGE"],
    [503, "DATA_UNAVAILABLE", "broken"],
  ]) {
    reply = { status, code, header };
    const owner = client(),
      before = calls.length;
    assert.equal((await cards(owner, [a, b])).size, 0);
    assert.equal((await cards(owner, [a, b])).size, 0);
    assert.equal(calls.length - before, 1, "status " + status);
    assert.notEqual(
      owner.payloads.get(a.id + ":events").code,
      "RESOURCE_NOT_FOUND",
    );
  }
});

test("clients sharing a failed group can both recover after the hold", async (t) => {
  const { canRetrySheets } =
    await import("../dashboard/frontend/src/services/player-match-sheets.js");
  const start = Date.now();
  let time = start;
  t.mock.method(Date, "now", () => time);
  const calls = intercept(t, (req) =>
    time === start
      ? Response.json(
          { error: { code: "THROTTLED" } },
          { status: 429, headers: { "retry-after": "60" } },
        )
      : serve(req),
  );
  const owners = [client(), client()];
  const partial = await Promise.all(
    owners.map((owner) => cards(owner, [a, b, c])),
  );
  assert.deepEqual(partial.map(canRetrySheets), [false, false]);
  assert.equal(calls.length, 1);
  time += 62000;
  assert.deepEqual(partial.map(canRetrySheets), [true, true]);
  const complete = await Promise.all(
    owners.map((owner) => cards(owner, [a, b, c])),
  );
  assert.deepEqual(
    complete.map((m) => m.size),
    [3, 3],
  );
  assert.equal(calls.length, 2);
});

test("partly overlapping groups respect the longest active refusal per selection", async (t) => {
  const { canRetrySheets } =
    await import("../dashboard/frontend/src/services/player-match-sheets.js");
  const start = Date.now();
  let time = start;
  t.mock.method(Date, "now", () => time);
  const owner = client(),
    games = matches(5),
    e = games[4];
  const calls = intercept(t, (req) =>
    time === start
      ? Response.json(
          { error: { code: "THROTTLED" } },
          {
            status: 503,
            headers: { "retry-after": req.ids.includes(a.id) ? "60" : "120" },
          },
        )
      : serve(req),
  );
  const first = await cards(owner, [a, b, c]);
  const second = await cards(owner, [c, d, e]);
  time = start + 62000;
  assert.equal(canRetrySheets(first), true);
  assert.equal(canRetrySheets(second), false);
  assert.equal((await cards(owner, [b, c, d, e])).size, 2);
  time = start + 122000;
  assert.equal(canRetrySheets(second), true);
  assert.equal((await cards(owner, games)).size, 5);
  assert.deepEqual(
    calls.map((r) => r.ids),
    [
      [a.id, b.id, c.id],
      [d.id, e.id],
      [b.id, c.id],
      [a.id, d.id, e.id],
    ],
  );
});

test("a bounded large history never exceeds the three event readers", async (t) => {
  let peak = 0,
    active = 0;
  const calls = intercept(t, async (req) => {
    peak = Math.max(peak, ++active);
    await turn();
    active--;
    return serve(req);
  });
  assert.equal((await cards(client(), matches(1001))).size, 1001);
  assert.equal(calls.length, 51);
  assert.equal(peak, 3);
  assert.ok(calls.every((r) => r.ids.length <= 20));
});
test("a malformed event cannot invalidate the other sheets", async (t) => {
  intercept(t, (req) =>
    serve(req, (id) =>
      id === b.id ? { match_id: id, events: [null] } : events(id),
    ),
  );
  const result = await cards(client(), [a, b, c]);
  assert.equal(result.size, 2);
  assert.ok(result.has(a.id) && result.has(c.id));
});

test("only a visit after the server wait or a transient failure can retry, never a remount", async (t) => {
  const { compile } = await import("./support/render-component.mjs");
  const services =
    await import("../dashboard/frontend/src/services/player-match-sheets.js");
  let reply,
    cleanup,
    saved,
    retries = 0;
  intercept(t, () =>
    Response.json({ error: { code: "DATA_UNAVAILABLE" } }, reply),
  );
  const { default: usePlayerSheets } = await compile(
    "hooks/usePlayerSheets.js",
    {
      react: {
        useEffect: (fn) => {
          cleanup = fn();
        },
      },
      "../services/resources.js": {
        useResource: () => ({ retry: () => retries++ }),
        cachedResource: () => saved,
      },
      "../services/player-match-sheets.js": services,
    },
  );
  const old = globalThis.window;
  const start = Date.now();
  let now = start;
  t.mock.method(Date, "now", () => now);
  const location = { href: "/player?stats" };
  globalThis.window = { location };
  try {
    for (const [status, headers, expected] of [
      [429, { "retry-after": "30" }, 0],
      [503, { "retry-after": "30" }, 0],
      [403, {}, 0],
      [503, {}, 1],
    ]) {
      now = start;
      reply = { status, headers };
      saved = await cards(client(), [a, b, c]);
      const mount = () => usePlayerSheets("cards", () => {}, true);
      retries = 0;
      mount();
      cleanup();
      mount();
      assert.equal(retries, 0);
      location.href = "/player?overview";
      cleanup();
      location.href = "/player?stats";
      mount();
      assert.equal(retries, expected);
      cleanup();
      mount();
      assert.equal(retries, expected);
      if (headers["retry-after"]) {
        location.href = "/player?overview";
        cleanup();
        now = start + 32000;
        location.href = "/player?stats";
        mount();
        assert.equal(retries, 1);
      }
    }
  } finally {
    if (old === undefined) delete globalThis.window;
    else globalThis.window = old;
  }
});

test("policy refusal on one group suppresses remount recovery for the entire result", async (t) => {
  const { canRetrySheets } =
    await import("../dashboard/frontend/src/services/player-match-sheets.js");
  intercept(t, (req) =>
    Response.json(
      { error: { code: "DATA_UNAVAILABLE" } },
      {
        status: 503,
        headers: req.ids.includes(a.id) ? { "retry-after": "30" } : {},
      },
    ),
  );
  const result = await cards(client(), matches(38));
  assert.equal(result.size, 0);
  assert.equal(canRetrySheets(result), false);
});
test("the public transport retries a throttle once as the same group, a server ignoring ids cannot seed any member", async (t) => {
  let attempt = 0;
  const calls = intercept(t, (req) => {
    if (++attempt === 1)
      return Response.json({ error: { code: "THROTTLED" } }, { status: 429 });
    if (attempt === 2) return Response.json({ data: events(a.id) });
    return serve(req);
  });
  const owner = client();
  assert.equal((await cards(owner, [a, b, c])).size, 0);
  assert.equal((await cards(owner, [a, b, c])).size, 3);
  assert.deepEqual(
    calls.map((r) => r.ids),
    Array(3).fill([a.id, b.id, c.id]),
  );
});
test("only an explicit size refusal permits bounded singles for an oversized group", async (t) => {
  let active = 0,
    peak = 0;
  const calls = intercept(t, async (req) => {
    peak = Math.max(peak, ++active);
    await turn();
    active--;
    return req.group
      ? Response.json({ error: { code: "PAGE_TOO_LARGE" } }, { status: 413 })
      : serve(req);
  });
  const games = matches(38);
  assert.equal((await cards(client(), games)).size, 38);
  assert.equal(calls.filter((r) => r.group).length, 3);
  assert.equal(calls.filter((r) => !r.group).length, 38);
  assert.ok(peak <= 3);
});

// The read API's response to a failed database read.
const unavailable = (headers = {}, status = 503) =>
  Response.json(
    {
      ok: false,
      available: false,
      error: {
        code: "DATA_UNAVAILABLE",
        message: "Données indisponibles.",
        retry: true,
      },
    },
    { status, headers },
  );

test("one retry can restore a failed group for both readers while the page is open", async (t) => {
  let fail = true;
  const calls = intercept(t, (req) => {
    if (fail && req.ids.includes(a.id)) {
      fail = false;
      return unavailable();
    }
    return serve(req);
  });
  const many = matches(38);
  const [first, second] = await Promise.all([
    cards(client(), many),
    cards(client(), many),
  ]);
  assert.equal(first.size, 38);
  assert.deepEqual(first, second);
  assert.deepEqual(
    calls.map((x) => x.ids.length),
    [13, 13, 12, 13],
  );
  assert.deepEqual(calls[3].ids, calls[0].ids);
  assert.equal((await cards(client(), many)).size, 38);
  assert.equal(calls.length, 4);
});

test("only an isolated failure among fresh groups can retry", async (t) => {
  let refuse;
  const calls = intercept(t, (req) => refuse(req) || serve(req));
  const many = matches(38);
  for (const [i, [handler, want]] of [
    [() => unavailable(), 0],
    [(req) => !req.ids.includes(many[37].id) && unavailable(), 12],
    [
      (req) =>
        req.ids.includes(a.id)
          ? unavailable()
          : req.ids.includes(many[13].id) &&
            unavailable({ "retry-after": "60" }, 429),
      12,
    ],
    [(req) => req.ids.includes(a.id) && new Response("", { status: 503 }), 25],
    [
      (req) => req.ids.includes(a.id) && unavailable({ "retry-after": "bad" }),
      25,
    ],
  ].entries()) {
    refuse = handler;
    const owner = client({ ...manifest, publicationVersion: "error" + i });
    assert.equal((await cards(owner, many)).size, want);
    assert.equal(calls.length, 3 * (i + 1));
  }
  refuse = () => false;
  const owner = client();
  await cards(owner, many.slice(13));
  const before = calls.length;
  refuse = () => unavailable();
  assert.equal((await cards(owner, many)).size, 25);
  assert.equal(calls.length, before + 1);
});

test("a server wait on the second attempt reaches both readers and overlapping selections", async (t) => {
  let now = Date.now();
  t.mock.method(Date, "now", () => now);
  let i = 0;
  const calls = intercept(t, (req) => {
    if (req.ids.includes(a.id)) {
      ++i;
      if (i === 1) return unavailable();
      if (i === 2) return unavailable({ "retry-after": "60" }, 429);
    }
    return serve(req);
  });
  const many = matches(38),
    left = client(),
    right = client();
  const together = () => Promise.all([cards(left, many), cards(right, many)]);
  const [first, second] = await together();
  assert.equal(first.size, 25);
  assert.deepEqual(first, second);
  now += 59000;
  assert.equal((await cards(left, [a, b])).size, 0);
  assert.equal((await cards(right, [c, d])).size, 0);
  assert.equal(calls.length, 4);
  now += 2000;
  const [again, next] = await together();
  assert.equal(again.size, 38);
  assert.deepEqual(again, next);
  assert.deepEqual(calls.at(-1).ids, calls[0].ids);
  assert.equal(calls.length, 5);
});

test("the one extra attempt never fans out and only retryable failures recover on return", async (t) => {
  let attempt, second;
  const calls = intercept(t, (req) => {
    if (!req.ids.includes(a.id)) return serve(req);
    if (++attempt === 1) return unavailable();
    return attempt === 2 ? second(req) : serve(req);
  });
  const many = matches(38);
  const refusal = (status, code, headers) => () =>
    Response.json({ error: { code } }, { status, headers });
  const hold = { "retry-after": "60" };
  for (const [i, [answer, retry]] of [
    [() => unavailable({}, 429), false],
    [
      () => unavailable({ "x-amzn-errortype": "TooManyRequestsException" }),
      false,
    ],
    [refusal(404, "RESOURCE_NOT_FOUND", hold), false],
    [refusal(413, "PAGE_TOO_LARGE", hold), false],
    [refusal(404, "OTHER"), false],
    [refusal(413, "OTHER"), false],
    [refusal(404, "RESOURCE_NOT_FOUND"), true],
    [refusal(413, "PAGE_TOO_LARGE"), true],
    [() => unavailable(), true],
    [() => new Response("{"), true],
    [() => brokenJson("{", heldSheet), false],
    [
      () => brokenJson("{", { "x-amzn-errortype": "TooManyRequestsException" }),
      false,
    ],
    [
      (req) => {
        const response = serve(req);
        response.json = async () => {
          throw new TypeError("disconnected");
        };
        return response;
      },
      true,
    ],
  ].entries()) {
    const owner = client({ ...manifest, publicationVersion: String(i) });
    const before = calls.length;
    second = answer;
    attempt = 0;
    assert.equal((await cards(owner, many)).size, 25);
    assert.equal(calls.length, before + 4);
    assert.equal((await cards(owner, many)).size, retry ? 38 : 25);
    assert.equal(calls.length, before + (retry ? 5 : 4));
    assert.deepEqual(calls.at(-1).ids, calls[before].ids);
  }
});

for (const order of ["before", "after"]) {
  test(
    "leaving " +
      order +
      " a failure frees a retained member even if another group is still pending",
    async (t) => {
      const many = matches(20),
        controller = new AbortController();
      const first = Promise.withResolvers(),
        sibling = Promise.withResolvers();
      const calls = intercept(
        t,
        (req) => (req.ids.includes(a.id) ? first : sibling).promise,
      );
      const aggregate = cards(client(), many, controller.signal);
      await turn();
      let done = false;
      const retained = client()
        .ensureEndpoint(a, "events")
        .then(() => {
          done = true;
        });
      const keeper = client().ensureEndpoint(many[10], "events");
      await turn();
      if (order === "after") first.resolve(unavailable());
      await turn();
      controller.abort();
      await assert.rejects(aggregate, { name: "AbortError" });
      await turn();
      if (order === "before") first.resolve(unavailable());
      await turn();
      assert.equal(done, true);
      assert.equal(calls[1].signal.aborted, false);
      sibling.resolve(serve(calls[1]));
      await retained;
      assert.deepEqual((await keeper).data, events(many[10].id));
      assert.equal(calls.length, 2);
    },
  );
}
test("changing publication during another group suppresses the old retry", async (t) => {
  const held = Promise.withResolvers();
  const owner = client(),
    many = matches(20);
  const calls = intercept(t, (req) => {
    if (calls.length === 1) return unavailable();
    if (calls.length === 2) return held.promise;
    return serve(req);
  });
  const first = cards(owner, many);
  await turn();
  owner.manifest = { ...manifest, publicationVersion: "new" };
  held.resolve(serve(calls[1]));
  assert.equal((await first).size, 10);
  assert.equal(calls.length, 2);
  assert.equal((await cards(owner, many)).size, 20);
  assert.equal(calls.length, 4);
});

test("a service failure after transport recovery is final for a group", async () => {
  const { createPublicApiTransport, firstGroupFailure } =
    await import("../dashboard/frontend/src/services/public-api-fetch.js");
  const transport = createPublicApiTransport({
    patient: true,
    sleep: async () => {},
  });
  for (const mode of ["cut", "throttle"]) {
    let gets = 0;
    const reply = await transport.read(
      "/test",
      {},
      async (input, opts) => {
        if (opts.method === "HEAD") return new Response();
        if (++gets > 1) return unavailable();
        if (mode === "cut") throw new TypeError("disconnected");
        return unavailable({}, 429);
      },
      "group",
    );
    assert.equal(gets, 2);
    assert.equal(firstGroupFailure(reply), false);
  }
});

test("all competitions in an earlier season retain match links, teams, score and disciplinary sheets", async () => {
  const { React, defaultI18nStub, renderToStaticMarkup } =
    await import("./support/render-component.mjs");
  const { tree } = await import("./support/render-tree.mjs");
  const { aggregateSeason } = await import("../dashboard/frontend/src/services/season-player.js");
  const game = {
    ...a,
    home: { ...a.home, name: "Home", score: 2 },
    away: { ...a.away, name: "Away", score: 0 },
  };
  const competition = { id: league, name: "League" };
  const appearances = [{ playerId: player, matchId: a.id, teamId: team, leagueId: league, minutes: 90, date: a.date }];
  const data = { teams: [game.home, game.away], competitions: [competition], matches: [game], appearances };
  const history = [{ season, data, profile: aggregateSeason(appearances, player) }];
  const f = {
    manifest: { ...manifest, competitions: [competition] },
    season: "2032/2033", statusKnown: true, client: { id: "local" },
    href: (path, { id }) => path + "?id=" + id,
  };
  const sheets = [];
  const load = tree({
    "next/navigation": { useSearchParams: () => new URLSearchParams({ performanceSeason: season }) },
    "next/link": ({ children, href }) => React.createElement("a", { href }, children),
    "hooks/FootballContext.jsx": { useFootball: () => f, useFootballData: () => f },
    "hooks/usePlayerSheets.js": (key, _, enabled) => {
      if (enabled) sheets.push(key);
      return enabled ? { value: new Map([[a.id, { ...empty, yellow: 1 }]]) } : {};
    },
    "services/resources.js": { useResource: (key) => ({
      value: key.endsWith(":routes") ? { index: { routes: { [player]: { [season]: [league] } } } } : history,
    }) },
    "components/PlayerProfileFilters.jsx": () => null,
    "components/CompetitionPicker.jsx": { CompetitionPicker: () => null },
    "components/SeasonSelect.jsx": () => null,
    "components/UI.jsx": { AsyncState: () => null, Segments: () => null },
    "components/Hint.jsx": { Term: ({ children }) => children },
    "i18n/I18nProvider.jsx": defaultI18nStub,
  });
  const { PlayerPerformanceStats } = load("components/PlayerSeasonStats.jsx");
  const html = renderToStaticMarkup(React.createElement(PlayerPerformanceStats, { id: player }));
  assert.match(html, /Home.*href="\/matchs\/\?id=m_000001".*>2 – 0<.*Away/);
  assert.deepEqual(sheets.map((key) => key.split(":cards:")[1]), [a.id]);
  assert.match(html, /<td>90<\/td><td>1<\/td>/);
});

test("the history keeps rows and cards until a new publication's sheets arrive", async (t) => {
  const { React, defaultI18nStub } =
    await import("./support/render-component.mjs");
  const { tree, mount } = await import("./support/render-tree.mjs");
  const f = { statusKnown: true };
  let now = Date.now(),
    busy = true;
  t.mock.method(Date, "now", () => now);
  const page = await mount(t),
    seen = [],
    asked = [];
  const params = new URLSearchParams({
    performanceSeason: season,
    performanceCompetition: league,
  });
  const load = tree({
    "next/navigation": { useSearchParams: () => params },
    "next/link": () => null,
    "hooks/FootballContext.jsx": { useFootball: () => f },
    "components/PlayerProfileFilters.jsx": () => null,
    "components/CompetitionPicker.jsx": { CompetitionPicker: () => null },
    "components/SeasonSelect.jsx": () => null,
    "components/UI.jsx": { AsyncState: () => null },
    "components/PlayerCompetitionMatches.jsx": ({
      sections,
      disciplineByMatch,
    }) => {
      seen.push([
        sections.flatMap(({ rows }) => rows.map(({ status }) => status)),
        disciplineByMatch?.get(a.id)?.yellow,
      ]);
      return null;
    },
    "components/PlayerObservedValue.jsx": () => null,
    "components/NationalFlag.jsx": () => null,
    "components/Hint.jsx": { Term: () => null },
    "i18n/I18nProvider.jsx": defaultI18nStub,
  });
  const { PlayerPerformanceStats } = load("components/PlayerSeasonStats.jsx");
  const { FootballDataClient } = load("services/football-client.js");
  const history = Promise.withResolvers(),
    lineups = Promise.withResolvers(),
    updates = Promise.withResolvers();
  const appearances = [a, d].map((m) => ({
    id: m.id + player,
    matchId: m.id,
    playerId: player,
    teamId: team,
    leagueId: league,
    minutes: 90,
    date: m.date,
    season,
  }));
  t.mock.method(globalThis, "fetch", async (input) => {
    const url = new URL(input, "https://test");
    const family = url.pathname.split("/").at(-1),
      generation = f.manifest.publicationVersion;
    if (family === "routes")
      return Response.json({ routes: { [player]: { [season]: [league] } } });
    if (family === "player" || family === "club") {
      asked.push([generation, family]);
      if (generation === "1002" && family === "player") await history.promise;
      const fixtures = family === "player" ? [a, d] : [a, b, c, d];
      return Response.json({
        data: { matches: fixtures, fixtures, appearances },
        meta: { generation },
        pagination: {
          page: 1,
          limit: 25,
          total: fixtures.length,
          pages: 1,
          generation,
        },
      });
    }
    const ids = url.searchParams.get("ids").split(",");
    asked.push([generation, family]);
    if (generation === "1003" && family === "lineups" && busy) {
      busy = false;
      return brokenJson("null", heldSheet, 429);
    }
    if (generation === "1002") {
      await (family === "lineups" ? lineups : updates).promise;
      if (family === "events")
        return serve({ ids, group: true, family }, (id) => ({
          match_id: id,
          events: [],
        }));
    }
    return serve({ ids, group: true, family });
  });
  const settle = async () => {
    for (let i = 0; i < 8; i++) await page.act(turn);
  };
  const draw = async (publicationVersion) => {
    f.manifest = {
      ...manifest,
      publicationVersion,
      seasons: [{ id: season }],
      competitions: [{ id: league, name: "League" }],
      capabilities: {
        matchSheets: 20,
        compactReads: { player: true, club: true },
      },
    };
    f.client = new FootballDataClient({
      manifest: f.manifest,
      data: { competitions: [] },
    });
    await page.render(
      React.createElement(PlayerPerformanceStats, { id: player }),
    );
    await settle();
  };
  const rows = ["played", "absent", "absent", "played"];
  await draw("1001");
  assert.deepEqual(seen.at(-1), [rows, 1]);
  seen.length = 0;
  await draw("1002");
  assert.deepEqual(asked.at(-1), ["1002", "player"]);
  for (const entry of seen) assert.deepEqual(entry, [rows, 1]);
  history.resolve();
  await settle();
  assert.deepEqual(asked.at(-1), ["1002", "lineups"]);
  for (const entry of seen) assert.deepEqual(entry, [rows, 1]);
  lineups.resolve();
  await settle();
  assert.deepEqual(asked.at(-1), ["1002", "events"]);
  for (const entry of seen) assert.deepEqual(entry, [rows, 1]);
  updates.resolve();
  await settle();
  assert.deepEqual(seen.at(-1), [rows, 0]);
  assert.deepEqual(
    asked.filter(([version]) => version === "1002").map(([, family]) => family),
    ["player", "club", "lineups", "events"],
  );
  // Moving away and back can replace the page client without changing the
  // publication. The missing team sheets must still observe the server wait.
  window.location.href = "https://site.test/?playerView=stats";
  await draw("1003");
  const reads = () =>
    asked.filter(([v, family]) => v === "1003" && family === "lineups").length;
  assert.equal(reads(), 1);
  for (const [delay, expected] of [
    [1000, 1],
    [90000, 2],
  ]) {
    window.location.href = "https://site.test/?playerView=overview";
    await page.render(null);
    now += delay;
    window.location.href = "https://site.test/?playerView=stats";
    await draw("1003");
    assert.equal(reads(), expected);
  }
  assert.deepEqual(seen.at(-1), [rows, 1]);
  seen.length = 0;
  await page.render(
    React.createElement(PlayerPerformanceStats, { id: "p_000002" }),
  );
  await settle();
  assert.deepEqual(
    seen,
    [],
    "another player never sees the previous player's history",
  );
});

for (const status of [403, 429, 503])
  test(
    "a null response on the last missing member respects HTTP " + status,
    async (t) => {
      const owner = client();
      let time = Date.now();
      t.mock.method(Date, "now", () => time);
      const calls = intercept(t, (req) => {
        if (calls.length === 1)
          return Response.json({
            data: {
              [a.id]: { data: events(a.id) },
              [c.id]: { data: events(c.id) },
            },
          });
        if (calls.length === 2)
          return brokenJson("null", status === 403 ? {} : heldSheet, status);
        return serve(req);
      });
      const games = [a, b, c];
      assert.equal((await cards(owner, games)).size, 2);
      assert.equal((await cards(owner, games)).size, 2);
      time += 89000;
      assert.equal((await cards(owner, games)).size, 2);
      assert.deepEqual(
        calls.map((r) => r.ids),
        [[a.id, b.id, c.id], [b.id]],
      );
      time += 2000;
      assert.equal((await cards(owner, games)).size, status === 403 ? 2 : 3);
      assert.equal(calls.length, status === 403 ? 2 : 3);
    },
  );

test("malformed event records never certify a zero, but documented null types remain valid", async (t) => {
  const answers = [[], {}, { event_type: null }];
  const owner = client();
  intercept(t, (req) =>
    serve(req, (id) => ({
      match_id: id,
      events: [answers[[a.id, b.id, c.id].indexOf(id)]],
    })),
  );
  assert.deepEqual([...(await cards(owner, [a, b, c])).keys()], [c.id]);
});

for (const [label, body, headers] of [
  ["a truncated document", "{"],
  ["an absent envelope", "{}"],
  ["an empty member", '{"data":{}}'],
  ["a malformed event", '{"data":{"match_id":"m_000002","events":[{}]}}'],
  ["a held document", "null", heldSheet],
])
  test("the last missing member stays unknown after " + label, async (t) => {
    const owner = client();
    const calls = intercept(t, (req) => {
      if (calls.length === 1)
        return Response.json({ data: { [a.id]: { data: events(a.id) } } });
      if (calls.length === 2) return brokenJson(body, headers);
      return serve(req);
    });
    assert.deepEqual([...(await cards(owner, [a, b])).keys()], [a.id]);
    assert.equal((await cards(owner, [b])).size, 0);
    assert.equal((await cards(owner, [a, b])).size, headers ? 1 : 2);
    assert.deepEqual(
      calls.map((r) => r.ids),
      headers ? [[a.id, b.id], [b.id]] : [[a.id, b.id], [b.id], [b.id]],
    );
  });
