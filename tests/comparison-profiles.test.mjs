import test from "node:test";
import assert from "node:assert/strict";
import { tree } from "./support/render-tree.mjs";

const load = tree({
  "hooks/FootballContext.jsx": {},
  "hooks/ResearchContext.jsx": {},
  "components/UI.jsx": {},
  "components/ResearchUI.jsx": {},
  "components/PlayerDuelBoard.jsx": {},
  "components/CompetitionPicker.jsx": {},
  "components/SelectPill.jsx": {},
  "components/SeasonSelect.jsx": {},
  "i18n/I18nProvider.jsx": {},
});
const { comparisonSamples } = load("components/PlayerComparison.jsx");
const { DEFAULT_SAMPLE } = load("services/research-storage.js");

const season = "2026/2027",
  league = "l_4WFCIZ";
function fixture(t, serve = (value) => Response.json(value)) {
  const view = Object.getOwnPropertyDescriptor(globalThis, "window");
  globalThis.window = { document: {} };
  t.after(() => {
    if (view) Object.defineProperty(globalThis, "window", view);
    else delete globalThis.window;
  });
  const f = {
    client: { id: 1 },
    manifest: {
      publicationVersion: "11",
      storage: "aws-relational",
      capabilities: { compactReads: { players: true }, wholeSelection: true, playerProfiles: true },
      seasons: [{ id: season, chunks: [{ leagueId: league }] }],
    },
  };
  const players = ["p_000001", "p_000002", "p_000003", "p_000004"].map((id, i) => ({
    id,
    profile: {
      id,
      name: "Player " + i,
      imageUrl: null,
      role: { group: "D" },
      matches: 10,
      minutes: 900,
      leagues: ["League"],
      stats: { goals: { sum: i, count: 10, minutes: 900 } },
      ratios: {},
      rows: [],
    },
  }));
  const asked = [];
  const response = {
    data: { players },
    meta: { generation: "11", version: "0123456789abcdef" },
    pagination: { generation: "11", total: players.length, limit: 3000, page: 1, pages: 1 },
  };
  t.mock.method(globalThis, "fetch", async (url) => {
    const { pathname, searchParams } = new URL(url, "https://site.test");
    if (pathname === "/api/scouting/routes")
      return Response.json({ routes: Object.fromEntries(players.map(({ id }) => [id, { [season]: [league] }])) });
    assert.equal(pathname, "/api/read/players");
    asked.push(searchParams);
    return serve(response, searchParams, asked.length);
  });
  const compare = (indices, filters = {}, signal) =>
    comparisonSamples(
      f,
      indices.map((i) => ({
        id: players[i].id,
        season,
        scope: { ...DEFAULT_SAMPLE, ...filters },
      })),
      { signal },
    );
  return { f, players, asked, response, compare };
}

test("changing opponents reads again but keeps only one identical list of peers", async (t) => {
  const { compare, asked, players } = fixture(t);
  const a = await compare([0, 1]);
  const b = await compare([2, 1, 3]);
  assert.equal(asked.length, 2);
  assert.deepEqual(
    b.map((item) => item.profile),
    [2, 1, 3].map((i) => players[i].profile),
  );
  assert.ok(b.every((item) => item.profiles === a[0].profiles));
  assert.equal(b[0].profile, a[0].profiles[2]);
});

test("the same version can give a changed player and a different selection", async (t) => {
  const { compare, players, f, response } = fixture(t);
  const read = async (filters) => (await compare([0, 1], filters))[0].profiles;
  let previous = await read();
  for (const change of [
    () => {
      players[0].profile.name = "Renamed";
    },
    () => {
      players[0].profile.imageUrl = "https://cdn.pitchapi.dev/fresh";
    },
    () => {
      players[1].profile.stats.goals.sum++;
    },
    () => {
      players.reverse();
    },
    () => {
      response.meta.version = "0123456789abcdea";
    },
    () => {
      response.meta.generation = response.pagination.generation = "12";
    },
    () => {
      f.manifest.publicationVersion = "12";
    },
    () => {
      f.client = { id: 2 };
    },
  ]) {
    change();
    const next = await read();
    assert.notEqual(next, previous);
    assert.deepEqual(
      next,
      players.map((p) => p.profile),
    );
    previous = next;
  }
  assert.notEqual(await read({ venue: "home" }), previous);
});

test("incomplete versions are not reused, and an error is still an error", async (t) => {
  const { compare, response } = fixture(t, (body, q, n) =>
    n === 5 ? Response.json({}, { status: 403 }) : Response.json(body),
  );
  const read = async () => (await compare([0, 1]))[0].profiles;
  delete response.meta.version;
  assert.notEqual(await read(), await read());
  response.meta.version = "0123456789abcdef";
  assert.equal(await read(), await read());
  await assert.rejects(read(), /403/);
});

test("no comparison may reorder the next one's list", async (t) => {
  const { compare } = fixture(t);
  const [a] = await compare([0, 1]);
  assert.throws(() => a.profiles.reverse(), TypeError);
});

test("a refusal halfway through starts over and never keeps half a list", async (t) => {
  const { compare, asked, players } = fixture(t, (body, q, n) => {
    const page = Number(q.get("page"));
    if (n === 4) return Response.json({}, { status: 409 });
    const version = n < 4 ? "aaaaaaaaaaaaaaaa" : "bbbbbbbbbbbbbbbb";
    return Response.json({
      meta: { ...body.meta, version },
      pagination: { ...body.pagination, page, pages: 2, limit: 2 },
      data: {
        players: body.data.players.slice(page * 2 - 2, page * 2).map((row) => ({
          ...row,
          profile: { ...row.profile, name: version + row.profile.name },
        })),
      },
    });
  });
  const a = await compare([0, 1]);
  const b = await compare([1, 2]);
  const c = await compare([2, 3]);
  assert.notEqual(a[0].profiles, b[0].profiles);
  assert.equal(b[0].profiles, c[0].profiles);
  assert.deepEqual(
    b[0].profiles.map((p) => p.name),
    players.map((p) => "bbbbbbbbbbbbbbbb" + p.profile.name),
  );
  assert.deepEqual(
    asked.map((q) => q.get("v")),
    [null, "aaaaaaaaaaaaaaaa", null, "aaaaaaaaaaaaaaaa", null, "bbbbbbbbbbbbbbbb", null, "bbbbbbbbbbbbbbbb"],
  );
});

test("an older browser and a reader without a publication keep the ordinary read", async (t) => {
  const { compare, f } = fixture(t);
  const read = async () => (await compare([0, 1]))[0].profiles;
  const old = Object.getOwnPropertyDescriptor(globalThis, "WeakRef");
  try {
    globalThis.WeakRef = undefined;
    assert.notEqual(await read(), await read());
  } finally {
    Object.defineProperty(globalThis, "WeakRef", old);
  }
  delete f.manifest.publicationVersion;
  assert.notEqual(await read(), await read());
});

test("abandoning a second read leaves a concurrent comparison intact", async (t) => {
  const stop = new AbortController();
  const { compare, asked } = fixture(t, (body, q, n) => {
    if (n === 2) stop.abort();
    return Response.json(body);
  });
  const a = await compare([0, 1]);
  const b = compare([1, 2], {}, stop.signal);
  const c = compare([0, 3]);
  await assert.rejects(b, { name: "AbortError" });
  assert.equal((await c)[0].profiles, a[0].profiles);
  assert.equal(asked.length, 3);
});

test("the browser may refuse to fingerprint a response", async (t) => {
  const { compare, players } = fixture(t);
  t.mock.method(crypto.subtle, "digest", async () => {
    throw new Error("not available");
  });
  const a = await compare([0, 1]);
  const b = await compare([0, 1]);
  assert.notEqual(a[0].profiles, b[0].profiles);
  assert.deepEqual(
    b[0].profiles,
    players.map((p) => p.profile),
  );
});

test("clearing an image still takes effect when the same answer is read again", async (t) => {
  const { acceptMediaPayload, getResolvedSnapshot } = load("services/media-registry.js");
  const { API_ORIGIN } = load("api-origin.js");
  const { players, response, compare } = fixture(t);
  const image = "https://cdn.pitchapi.dev/face.png";
  const alias = API_ORIGIN + "/data/sources/faces/" + "a".repeat(64) + ".png";
  players[0].profile.imageUrl = image;
  response.media = {};
  const register = () => acceptMediaPayload("/api/read/players", { media: { [image]: alias } });
  register();
  const a = await compare([0, 1]);
  assert.equal(getResolvedSnapshot()[image], null);
  register();
  assert.equal(getResolvedSnapshot()[image], alias);
  const b = await compare([0, 1]);
  assert.equal(b[0].profiles, a[0].profiles);
  assert.equal(getResolvedSnapshot()[image], null);
});

test("a response buffer the browser cannot detach still gives its players", async (t) => {
  const { compare, players } = fixture(t);
  t.mock.method(ArrayBuffer.prototype, "transfer", () => {
    throw new TypeError("not detachable");
  });
  const a = await compare([0, 1]);
  assert.deepEqual(a[0].profile, players[0].profile);
});
