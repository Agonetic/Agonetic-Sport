// An evening of many matches in play: a live message draws one match again in a competition's round and in the match
// page's strip, and everything else they show still draws it (docs/audits/2026-12-27/FAILURE_MODES_LIVE_ROWS.md).
import test from "node:test";
import assert from "node:assert/strict";
import { defaultI18nContext, React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const h = React.createElement;
const byDefault = (value) => ({ __esModule: true, default: value });
const NOW = Date.parse("2026-12-29T20:15:00Z");
const IDS = ["m_aaaaaa", "m_bbbbbb", "m_cccccc", "m_dddddd"];
const team = (id) => ({ id, name: id });
const fixture = (id, more) => ({
  id,
  season: "2026/2027",
  round_name: "22",
  date: "2026-12-29",
  time_utc: "2026-12-29T19:45:00Z",
  status: "not_started",
  home_team: team(`t_h${id}`),
  away_team: team(`t_a${id}`),
  score_home: null,
  score_away: null,
  ...more,
});
const live = (match, revision, home = 0, more) => ({
  match,
  revision,
  status: "in_play",
  minute: 30,
  period: "first_half",
  score: { home, away: 0 },
  updatedAt: new Date(NOW).toISOString(),
  freshAt: new Date(NOW).toISOString(),
  ...more,
});

/** `shown(load)`: the element to draw. `change({...})` hands it new live scores, language or data and returns what was
 * drawn again, `[match, home goals]`. */
async function evening(
  t,
  stubs,
  shown,
  matches = IDS.map((id) => fixture(id)),
) {
  t.mock.timers.enable({
    apis: ["Date", "setTimeout", "setInterval"],
    now: NOW,
  });
  const contexts = Object.fromEntries(
    ["i18n", "football", "scores"].map((name) => [
      name,
      React.createContext(null),
    ]),
  );
  const read = (name) => () => React.useContext(contexts[name]);
  let drawn = [];
  const load = tree({
    "next/navigation": { useSearchParams: () => new URLSearchParams() },
    "i18n/I18nProvider.jsx": { useI18n: read("i18n") },
    "hooks/FootballContext.jsx": {
      useFootball: read("football"),
      useFootballData: read("football"),
    },
    "hooks/useStaticRender.js": {
      useStaticQuery: (query) => query,
      useStaticTime: (time) => time,
    },
    "hooks/useLiveScores.js": byDefault(read("scores")),
    ...stubs((match, score) => drawn.push([match, score]), matches),
  });
  const element = shown(load, matches);
  const football = {
    manifest: { publicationVersion: "1" },
    statusKnown: true,
    client: {},
    href: (path, params) => `${path}?${new URLSearchParams(params)}`,
  };
  let state = {
    i18n: defaultI18nContext,
    football,
    scores: Object.fromEntries(IDS.map((id) => [id, live(id, 1)])),
  };
  const page = await mount(t);
  const change = async (next) => {
    drawn = [];
    state = { ...state, ...next };
    await page.render(
      Object.entries(state).reduce(
        (inner, [name, value]) => h(contexts[name].Provider, { value }, inner),
        element,
      ),
    );
    return drawn;
  };
  // Twice at the opening: in Paris time, then in the visitor's.
  assert.deepEqual(
    [...new Set((await change({})).map(([id]) => id))].sort(),
    IDS,
  );
  return {
    change,
    scores: () => state.scores,
    football,
    tick: async (ms) => (
      (drawn = []),
      await page.act(() => t.mock.timers.tick(ms)),
      drawn
    ),
  };
}

const round = [
  (draw, matches) => ({
    "services/resources.js": { useResource: () => ({ value: { rounds: {} } }) },
    "components/MatchLink.jsx": {
      MatchLink: ({ match, liveTick }) => (
        draw(match.id, liveTick?.scores?.[0] ?? null),
        null
      ),
    },
    "components/SelectPill.jsx": byDefault(() => null),
  }),
  (load, matches) =>
    h(load("components/MatchdaySchedule.jsx").default, {
      competition: { id: "l_1W6idJ" },
      season: "2026/2027",
      matches,
    }),
];
const strip = [
  (draw, matches) => ({
    "next/link": byDefault((props) => {
      const id = props["data-match-tile"];
      if (id) draw(id, /(\d+)–\d+/.exec(props["aria-label"])?.[1] ?? null);
      return null;
    }),
    "services/resources.js": {
      ...tree()("services/resources.js"),
      useResource: () => STRIP_LIST(matches),
    },
  }),
  (load) =>
    h(load("components/MatchNav.jsx").default, {
      match: MATCH,
      competition: { id: "l_1W6idJ", name: "League Two" },
    }),
];
const MATCH = {
  id: IDS[0],
  season: "2026/2027",
  leagueId: "l_1W6idJ",
  status: "not_started",
  timeUtc: "2026-12-29T19:45:00Z",
  home: team("t_h"),
  away: team("t_a"),
};
const lists = new WeakMap();
const { navMatch } =
  await import("../dashboard/frontend/src/services/match-nav.js");
const STRIP_LIST = (matches) => {
  if (!lists.has(matches))
    lists.set(matches, {
      value: { matches: matches.map(navMatch), rounds: {} },
    });
  return lists.get(matches);
};

for (const [name, parts, goals] of [
  ["a competition's round", round, (n) => n],
  ["the match page's strip", strip, String],
]) {
  test(`${name}: a live message draws its match only`, async (t) => {
    const { change, scores } = await evening(t, ...parts);
    const goal = { ...scores(), m_cccccc: live("m_cccccc", 2, 1) };
    assert.deepEqual(await change({ scores: goal }), [["m_cccccc", goals(1)]]);
    // Two at once: two rows.
    const two = {
      ...goal,
      m_aaaaaa: live("m_aaaaaa", 2, 1),
      m_dddddd: live("m_dddddd", 2, 2),
    };
    assert.deepEqual((await change({ scores: two })).sort(), [
      ["m_aaaaaa", goals(1)],
      ["m_dddddd", goals(2)],
    ]);
  });

  test(`${name}: a score withdrawn, the final whistle and a match that leaves the feed are drawn`, async (t) => {
    const { change, scores } = await evening(t, ...parts);
    const step = async (entry) => {
      const next = { ...scores(), m_bbbbbb: entry };
      if (!entry) delete next.m_bbbbbb;
      return change({ scores: next });
    };
    assert.deepEqual(await step(live("m_bbbbbb", 2, 1)), [
      ["m_bbbbbb", goals(1)],
    ]);
    assert.deepEqual(await step(live("m_bbbbbb", 3, 0)), [
      ["m_bbbbbb", goals(0)],
    ]);
    assert.deepEqual(
      await step(live("m_bbbbbb", 4, 2, { status: "finished" })),
      [["m_bbbbbb", goals(2)]],
    );
    assert.deepEqual(await step(null), [["m_bbbbbb", null]]);
  });

  test(`${name}: the half-minute, another language and new site data draw every match`, async (t) => {
    const { change, tick, football } = await evening(t, ...parts);
    const all = async (drawn) =>
      assert.deepEqual(
        [...new Set((await drawn).map(([id]) => id))].sort(),
        IDS,
      );
    await all(tick(30_000));
    await all(change({ i18n: { ...defaultI18nContext, locale: "en-GB" } }));
    await all(
      change({
        football: {
          ...football,
          manifest: { publicationVersion: "1", inplayModel: {} },
        },
      }),
    );
  });
}
