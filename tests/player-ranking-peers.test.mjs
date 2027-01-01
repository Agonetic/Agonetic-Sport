import test from "node:test";
import assert from "node:assert/strict";
import { React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const season = "2026/2027",
  role = "winger";
const id = (rank) => "p_" + String(rank).padStart(6, "0");
const player = (rank, score = 80) => ({
  playerId: id(rank),
  name: "Player " + rank,
  team: "Club",
  score,
  positionRank: rank,
  positionKey: role,
  rank,
});
const text = (key, vars) =>
  vars?.count == null ? key : key + "-" + vars.count;
const empty = () => null;
const children = ({ children }) => children;

test("only missing award, level and breakout publications settle as absent", async () => {
  const statuses = [];
  const { useAwardResource, playerPowerResource, useBreakoutResource } = tree({
    "services/resources.js": {
      useResource: (_, read) => read(),
      json: async () => {
        throw Object.assign(new Error("Unavailable"), {
          status: statuses.shift(),
        });
      },
    },
  })("services/ballon-dor.js");
  for (const [read, fallback] of [
    [() => useAwardResource(season), [404]],
    [playerPowerResource(season, id(1))[1], []],
    [() => useBreakoutResource(season), []],
  ]) {
    statuses.push(...fallback, 404);
    assert.equal(await read(), null);
    statuses.push(...fallback, 503);
    await assert.rejects(read(), { status: 503 });
    assert.deepEqual(statuses, []);
  }
});

// Keep the real resource cache, ranking requests, player levels and age curves.
// Only the transport and child views are replaced.
async function show(t, options = {}) {
  const { render, act } = await mount(t);
  const {
    rank = 50,
    universe = "men",
    rows = [],
    analysis = false,
    missing = [],
  } = options;
  const level = {
    id: id(rank),
    ...player(rank),
    positionCount: rows.length,
    universe,
  };
  if (options.legacy) delete level.universe;
  const seen = { pages: [], universes: [], status: options.status, act };
  const api = async (url) => {
    const { pathname, searchParams: q } = new URL(url, "https://site.test");
    const reply = (data) => Response.json(data);
    if (pathname === "/api/read/player")
      return reply({ data: { appearances: [level] } });
    if (pathname === "/api/rankings/level/player") {
      if (seen.status) return new Response(null, { status: seen.status });
      return reply({
        player: options.breakout ? { id: level.id, breakout: {} } : level,
      });
    }
    if (pathname === "/api/rankings/level/history")
      return missing.includes(q.get("player"))
        ? new Response(null, { status: 503 })
        : reply({ seasons: [{ season, score: 80 }] });
    assert.equal(pathname, "/api/rankings/level");
    seen.universes.push(q.get("universe"));
    const page = Number(q.get("page")),
      limit = Number(q.get("limit"));
    if (q.get("position") === role) seen.pages.push(page);
    const available = q.get("universe") === universe ? rows : [player(777)];
    return reply({
      total: available.length,
      method: { computedAt: options.split ? page : 1 },
      rows: available.slice((page - 1) * limit, page * limit),
    });
  };
  const Failed = empty;
  const Skeleton = () => null,
    Empty = () => null;
  const app = tree({
    "services/public-api-fetch.js": {
      publicApiFetch: api,
      wasPublicApiThrottle: () => false,
    },
    "data-url.js": { apiUrl: (p) => p },
    "hooks/FootballContext.jsx": { useFootballData: () => ({ season }) },
    "i18n/I18nProvider.jsx": {
      useI18n: () => ({ t: text, td: text, lang: "en" }),
    },
    "i18n/tools.js": { useTools: () => ({ ready: true, tl: text }) },
    "i18n/details-client.js": {},
    "i18n/engine.js": { formatOrdinal: String },
    "components/UI.jsx": { Skeleton, Empty, Segments: empty },
    "components/ToolView.jsx": { ToolStyles: empty, ToolFailed: Failed },
    "components/ClubPicker.jsx": {
      PlayerPicker: ({ suggestions }) => {
        seen.suggestions = suggestions.map((p) => p.id);
        return null;
      },
    },
    "components/PlayerComparison.jsx": empty,
    "components/analysis-kit.jsx": {
      Analysis: children,
      fmt: String,
      Face: empty,
      Findings: ({ items }) => {
        seen.finding = items[0]?.text;
        return null;
      },
      Block: ({ id, children }) => {
        if (id === "compare-ideas") {
          seen.display =
            children.type === Skeleton
              ? "loading"
              : children.type === Failed
                ? "failed"
                : children.type === Empty
                  ? "empty"
                  : "ideas";
          seen.retry = children.props.onRetry;
        }
        return null;
      },
    },
    "services/player-prefetch.js": {
      playerRecordResource: () => [
        "",
        async () => ({ birthDate: "2001-01-01" }),
      ],
    },
    "services/club-scout.js": { useEuropeLevels: () => ({}) },
    "components/ToolLink.jsx": {},
    "components/analysis-boards.jsx": {},
    "components/HomeCommon.jsx": {},
    "components/SelectPill.jsx": empty,
    "components/PlanGate.jsx": empty,
  });
  const View = app(
    analysis
      ? "components/PlayerAnalysis.jsx"
      : "components/tools/PlayerCompare.jsx",
  ).default;
  await render(
    React.createElement(
      View,
      analysis
        ? {
            view: "analysis",
            id: level.id,
            profile: { rows: [] },
            power: level,
          }
        : { ids: [level.id] },
    ),
  );
  return seen;
}

for (const options of [{ status: 404 }, { breakout: true }])
  test(
    "a single unranked player settles without a permanent loader " +
      JSON.stringify(options),
    async (t) => {
      const seen = await show(t, options);
      assert.equal(seen.display, "empty");
      assert.deepEqual(seen.suggestions, []);
    },
  );

test("a failed level read can be retried without losing the selection", async (t) => {
  const seen = await show(t, {
    rank: 1,
    status: 503,
    rows: [player(1), player(2)],
  });
  assert.equal(seen.display, "failed");
  seen.status = null;
  await seen.act(() => seen.retry());
  assert.equal(seen.display, "ideas");
  assert.deepEqual(seen.suggestions, [id(2)]);
});

test("suggestions for a ranked woman only consult her ranking", async (t) => {
  const seen = await show(t, {
    rank: 1,
    universe: "women",
    rows: [player(1), player(2)],
  });
  assert.deepEqual([...new Set(seen.universes)], ["women"]);
  assert.deepEqual(seen.suggestions, [id(2)]);
});

for (const rank of [50, 51])
  test(
    "nearest non-provisional players across the page boundary at " + rank,
    async (t) => {
      const rows = Array.from({ length: 130 }, (_, i) => {
        const gap = rank - i - 1;
        return player(
          i + 1,
          80 + gap * 0.1 + (i < 50 === (rank === 50) ? Math.sign(gap) * 2 : 0),
        );
      });
      rows[rank === 50 ? 50 : 49].provisional = true;
      const seen = await show(t, { rank, rows });
      assert.deepEqual(
        seen.suggestions,
        rows
          .slice(rank === 50 ? 51 : 39, rank === 50 ? 61 : 49)
          .map((r) => r.playerId),
      );
      assert.deepEqual(seen.pages.sort(), [1, 2]);
    },
  );

test("a full page of provisional players does not hide the next eligible peers", async (t) => {
  const rows = Array.from({ length: 140 }, (_, i) => ({
    ...player(i + 1, 80 - i / 10),
    provisional: i > 0 && i < 100,
  }));
  const seen = await show(t, { rank: 1, rows });
  assert.deepEqual(
    seen.suggestions,
    rows.slice(100, 110).map((r) => r.playerId),
  );
});

test("equal tenth-point gaps across a provisional page edge favour the earlier rank", async (t) => {
  const rows = Array.from({ length: 62 }, (_, i) =>
    player(i + 1, i < 49 ? 71 : i < 51 ? 70.2 : i === 61 ? 70 : 70.1),
  );
  rows[50].provisional = true;
  const seen = await show(t, { rank: 52, rows });
  assert.deepEqual(seen.suggestions, [
    id(50),
    ...rows.slice(52, 61).map((r) => r.playerId),
  ]);
});

test("the legacy ranking without a universe keeps the default", async (t) => {
  const seen = await show(t, {
    rank: 1,
    rows: [player(1), player(2)],
    legacy: true,
  });
  assert.deepEqual(seen.universes, ["men"]);
  assert.deepEqual(seen.suggestions, [id(2)]);
});

test("mixed ranking publications invite a retry instead of combining candidates", async (t) => {
  const rows = Array.from({ length: 52 }, (_, i) => player(i + 1, 90 - i / 10));
  const seen = await show(t, { rank: 50, rows, split: true });
  assert.equal(seen.display, "failed");
  assert.deepEqual(seen.suggestions, []);
});

test("a player's lone history does not promise a comparison if all peers failed", async (t) => {
  const seen = await show(t, {
    rank: 1,
    analysis: true,
    rows: [player(1), player(2)],
    missing: [id(2)],
  });
  assert.equal(seen.finding, undefined);
});

for (const missing of [[], [id(1)], [id(2), id(3)]])
  test(
    "a woman's age chart counts only comparable available histories " + missing,
    async (t) => {
      const seen = await show(t, {
        rank: 1,
        universe: "women",
        analysis: true,
        missing,
        rows: [
          player(1),
          player(2),
          player(3),
          { ...player(4), provisional: true },
        ],
      });
      assert.deepEqual(seen.universes, ["women"]);
      assert.equal(
        seen.finding,
        missing.length ? undefined : "analysis.player.findScore-2",
      );
    },
  );

test("an age comparison with only provisional peers makes no comparison claim", async (t) => {
  const seen = await show(t, {
    rank: 1,
    analysis: true,
    rows: [player(1), { ...player(2), provisional: true }],
  });
  assert.equal(seen.finding, undefined);
});
