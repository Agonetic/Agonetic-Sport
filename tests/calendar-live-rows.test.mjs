// The calendar on a day of many matches in play: a live message draws one row again, everything else a row shows still
// draws it (docs/FAILURE_MODES_SITE_SPEED.md, RD-6 and RD-7).
import test from "node:test";
import assert from "node:assert/strict";
import { defaultI18nContext, React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const h = React.createElement;
const NOW = "2026-12-26T16:00:00Z";
const byDefault = (value) => ({ __esModule: true, default: value });
const fixture = (id, kickoff, more) => ({
  id,
  status: "not_started",
  time_utc: `2026-12-${kickoff}:00Z`,
  league: { id: "l_3FJFUl" },
  season: "2026/2027",
  home_team: { id: `t_${id}`, name: id },
  away_team: { id: `t_away_${id}`, name: `Away ${id}` },
  ...more,
});
const live = (match, revision, home = 0) => ({
  match,
  revision,
  status: "in_play",
  minute: 50,
  period: "second_half",
  score: { home, away: 0 },
  updatedAt: NOW,
  freshAt: NOW,
});

/** The calendar over `matches`. `change({...})` hands it new live scores, favourites, squads, language or data, and
 * returns the matches whose row was drawn again. */
async function calendar(t, matches, { partialWeek } = {}) {
  t.mock.timers.enable({
    apis: ["Date", "setTimeout", "setInterval"],
    now: Date.parse(NOW),
  });
  // As on the site, each of them wakes its own readers only.
  const contexts = Object.fromEntries(
    ["i18n", "football", "favourites", "squads", "scores"].map((name) => [name, React.createContext(null)]),
  );
  const read = (name) => () => React.useContext(contexts[name]);
  const links = new Map(),
    asked = {};
  let drawn = [];
  let week = { matches, complete: true };
  const load = tree({
    "next/link": byDefault((props) => {
      if (props.className?.includes("is-today"))
        asked.today = new URL(props.href, "https://site.test").searchParams.get("day");
      if (props.className?.includes("calendar-match-action"))
        links.set(new URL(props.href, "https://site.test").searchParams.get("id"), props);
      return props.children ?? null;
    }),
    "next/navigation": {
      useSearchParams: () => new URLSearchParams("day=2026-12-26"),
    },
    "i18n/I18nProvider.jsx": { useI18n: read("i18n") },
    "hooks/FootballContext.jsx": { useFootball: read("football") },
    "hooks/useFavourites.js": byDefault(read("favourites")),
    "hooks/useFantasySquads.js": byDefault(read("squads")),
    "hooks/useLiveScores.js": byDefault((ids) => ((asked.ids = [...ids]), read("scores")())),
    "hooks/usePreselect.js": { recordPreselectionChange() {} },
    "services/resources.js": {
      useResource: (key, _, enabled) => {
        if (!enabled) return {};
        return { value: partialWeek && key.startsWith("calendar-week:") ? partialWeek : week };
      },
    },
    "components/SeasonSelect.jsx": byDefault(() => null),
    "components/CompetitionPicker.jsx": { CompetitionPicker: () => null },
    "components/ResearchUI.jsx": { ResearchLists: () => null },
    "components/UI.jsx": { Media: () => null },
    "components/CalendarCentre.jsx": {
      ...byDefault(({ view }) => {
        asked.open = view.fixture.id;
        asked.minute = view.status;
        return null;
      }),
      CalendarBadge: () => null,
      ForecastTrack: () => null,
    },
    "components/FantasyBadge.jsx": {
      FixtureFantasyBadges: ({ badges, liveData }) => (
        drawn.push([badges.home.slice(2), liveData?.score?.home]), null
      ),
    },
  });
  const { default: CalendarPage } = load("components/CalendarPage.jsx");
  const squads = () => ({
    badgesForFixture: (home) => ({ home }),
    playerIds: new Set(),
  });
  let state = {
    i18n: defaultI18nContext,
    football: {
      manifest: { seasons: [{ id: "2026/2027" }] },
      season: "2026/2027",
      focus: "all",
      filters: { league: "all" },
      competitions: [],
      href: (path, params) => `${path}?${new URLSearchParams(params)}`,
    },
    favourites: { clubs: new Set() },
    squads: squads(),
    scores: Object.fromEntries(matches.map(({ id }) => [id, live(id, 1)])),
  };
  const page = await mount(t);
  const events = new EventTarget();
  document.addEventListener = events.addEventListener.bind(events);
  document.removeEventListener = events.removeEventListener.bind(events);
  // One element for the whole visit: the page draws again for what it reads, not because the test does.
  const shown = h(CalendarPage);
  const change = async (next) => {
    drawn = [];
    state = { ...state, ...next };
    await page.render(
      Object.entries(state).reduce((inner, [name, value]) => h(contexts[name].Provider, { value }, inner), shown),
    );
    return drawn;
  };
  await change({});
  return {
    asked,
    change,
    replaceWeek: (matches) => {
      week = { matches, complete: true };
      return change({ football: { ...state.football } });
    },
    squads,
    state: () => state,
    tick: async (ms) => ((drawn = []), await page.act(() => t.mock.timers.tick(ms)), drawn),
    visibility: async (state) => {
      drawn = [];
      document.visibilityState = state;
      await page.act(() => events.dispatchEvent(new Event("visibilitychange")));
      return drawn;
    },
    click: async (id) => {
      drawn = [];
      asked.open = null;
      await page.act(() =>
        links.get(id).onClick({ button: 0, preventDefault() {} }),
      );
      return drawn.map(([match]) => match).sort();
    },
  };
}

const PLAYING = ["m_a", "m_b", "m_c", "m_d"];
const inPlay = () => PLAYING.map((id) => fixture(id, "26T15:00"));

test("a live message draws the row of its match only", async (t) => {
  const { change, state } = await calendar(t, inPlay());
  const { scores } = state();
  assert.deepEqual(
    await change({ scores: { ...scores, m_c: live("m_c", 2, 1) } }),
    [["m_c", 1]],
  );
});

test("on returning to a full day, a simultaneous score refresh only redraws the changed match", async (t) => {
  const matches = Array.from({ length: 108 }, (_, i) => fixture("m_" + i, "26T15:00"));
  const { state, change, tick, visibility } = await calendar(t, matches);
  await visibility("hidden");
  await tick(120_000);
  await visibility("visible");
  const scores = { ...state().scores, m_50: live("m_50", 2, 1) };
  assert.deepEqual(await change({ scores }), [["m_50", 1]]);
});

test("the live clock skips hidden rows and catches up as soon as the calendar is seen", async (t) => {
  const { tick, visibility } = await calendar(t, inPlay());
  await tick(1_000);
  assert.deepEqual(await visibility("hidden"), []);
  assert.deepEqual(await tick(30_000), []);
  assert.deepEqual(await tick(30_000), []);
  assert.deepEqual(await visibility("visible"), [], "only the minute needs a new drawing");
  assert.deepEqual(await tick(30_000), []);
});

test("after a suspension only a change of freshness redraws the whole row, and the open score follows the minute", async (t) => {
  const { asked, click, tick, visibility } = await calendar(t, inPlay());
  await click("m_a");
  assert.equal(asked.minute, "50’");
  await visibility("hidden");
  t.mock.timers.setTime(Date.parse(NOW) + 120_000);
  assert.deepEqual(await visibility("visible"), []);
  assert.equal(asked.minute, "52’");
  await visibility("hidden");
  t.mock.timers.setTime(Date.parse(NOW) + 181_000);
  assert.deepEqual((await visibility("visible")).map(([id]) => id).sort(), PLAYING);
  assert.equal(asked.minute, "52’", "a stale feed freezes at the last trustworthy minute");
  assert.deepEqual(await tick(30_000), [], "still stale");
});

test("a time update leaves the team badges alone even on a row with a forecast", async (t) => {
  const matches = inPlay();
  matches[1].forecast = { home: 0.6, draw: 0.3, away: 0.1 };
  matches[1].rates = { home: 1.1, away: 0.9 };
  const { visibility, state, change } = await calendar(t, matches);
  // A read of the lead factor starts a new probability table. A tick alone
  // can read a later minute of the same table. A new model must replace it.
  let builds = 0;
  const install = async (lead) => {
    const { football } = state();
    const inplayModel = {
      version: "inplay-v3",
      profile: [0.14, 0.16, 0.16, 0.16, 0.16, 0.16, 0.06],
      down: 0.72,
      up: 1.25,
      get ahead() { builds++; return lead; },
    };
    await change({ football: { ...football, manifest: { ...football.manifest, inplayModel } } });
  };
  await install(0.9);
  assert.ok(builds > 0);
  const initial = builds;
  await visibility("hidden");
  t.mock.timers.setTime(Date.parse(NOW) + 120_000);
  assert.deepEqual(await visibility("visible"), [], "the clock and the probability bar own their updates");
  assert.equal(builds, initial, "read the next minute without rebuilding the same probability table");
  await install(0.8);
  assert.ok(builds > initial, "a different model has its own probabilities");
});

test("the one-off wake before kick-off still runs in a hidden calendar", async (t) => {
  const { tick, visibility } = await calendar(t, [fixture("m_next", "26T16:31")]);
  await visibility("hidden");
  assert.deepEqual(await tick(59_999), []);
  assert.equal((await tick(1)).length, 1, "thirty minutes before kick-off");
  assert.deepEqual(await tick(30_000), []);
});

test("the hidden calendar keeps its live subscriptions current for its return", async (t) => {
  const { asked, tick, visibility } = await calendar(t, [
    fixture("m_old", "23T16:01"),
    fixture("m_now", "26T15:00"),
    fixture("m_next", "26T16:02"),
  ]);
  await visibility("hidden");
  await tick(60_000);
  assert.deepEqual(asked.ids, ["m_now", "m_old"], "still within the provisional window");
  await tick(30_000);
  assert.deepEqual(asked.ids, ["m_now"], "provisional window ended");
  await tick(60_000);
  assert.deepEqual(asked.ids, ["m_next", "m_now"], "another match kicked off");
});

test("a new week arriving in the background sees the last tick even if no row was drawn", async (t) => {
  const { asked, replaceWeek, tick, visibility } = await calendar(t, inPlay());
  await visibility("hidden");
  assert.deepEqual(await tick(30_000), []);
  await replaceWeek([fixture("m_next", "26T16:00")]);
  assert.deepEqual(asked.ids, ["m_next"]);
});

test("the day still changes at Paris midnight while the live calendar is hidden", async (t) => {
  const { asked, tick, visibility } = await calendar(t, [fixture("m_now", "26T15:00", { status: "in_play" })]);
  await visibility("hidden");
  assert.deepEqual(await tick(7 * 3_600_000 - 30_000), []);
  assert.equal(asked.today, "2026-12-26");
  await tick(30_000);
  assert.equal(asked.today, "2026-12-27");
  t.mock.timers.setTime(Date.parse(NOW));
  await visibility("visible");
  assert.equal(asked.today, "2026-12-26", "a clock correction back to the opening time");
});

test("the rest of what a row shows still draws it again", async (t) => {
  const { asked, change, click, squads, state, tick } = await calendar(t, inPlay());
  const all = (rows) => assert.deepEqual(rows.map(([id]) => id).sort(), PLAYING);
  assert.deepEqual(await tick(30_000), [], "a routine tick leaves the teams and badges alone");
  all(await change({ i18n: { ...defaultI18nContext, lang: "en", locale: "en-GB" } }));
  all(await change({ football: { ...state().football } }));
  all(await change({ squads: squads() }));
  const starred = await change({ favourites: { clubs: new Set(["t_m_b"]) } });
  assert.deepEqual(starred, [["m_b", 0]]);

  assert.deepEqual([await click("m_a"), asked.open], [["m_a"], "m_a"]);
  assert.deepEqual([await click("m_d"), asked.open], [["m_a", "m_d"], "m_d"]);
  assert.deepEqual([await click("m_d"), asked.open], [["m_d"], null], "a second click closes it");
});

test("were there too many matches in play, those of the day shown and the last to begin come first", async (t) => {
  const { asked } = await calendar(t, [
    fixture("m_a", "25T19:00", { status: "suspended" }),
    fixture("m_b", "26T13:00"),
    fixture("m_c", "26T15:30"),
    fixture("m_d", "26T15:00"),
    fixture("m_e", "26T19:00"),
  ]);
  assert.deepEqual(asked.ids, ["m_c", "m_d", "m_b", "m_a"]);
});

test("a kick-off still updates the list, except confirmed results, whose other updates still draw them", async (t) => {
  const { change, click, state, tick } = await calendar(t, [
    fixture("m_now", "26T15:00", { status: "in_play" }),
    fixture("m_result", "26T12:00", { status: "finished", score_home: 2, score_away: 1 }),
    fixture("m_next", "26T16:01"),
    fixture("m_old", "26T10:00"),
  ]);
  const { scores } = state();
  await change({ scores: { ...scores, m_old: { ...live("m_old", 2, 1), status: "finished" } } });
  assert.deepEqual(await tick(30_000), []);
  assert.deepEqual((await tick(60_000)).map(([id]) => id).sort(), ["m_next", "m_now", "m_old"]);
  assert.deepEqual(await click("m_result"), ["m_result"]);
  assert.deepEqual(await change({ favourites: { clubs: new Set(["t_m_result"]) } }), [["m_result", 0]]);
});

test("when the week is cut, the day read separately also keeps its results between ticks", async (t) => {
  const result = fixture("m_result", "26T12:00", { status: "finished", score_home: 1, score_away: 2 });
  const playing = fixture("m_now", "26T15:00");
  const { asked, change, state, tick } = await calendar(t, [result, playing], {
    partialWeek: { matches: [result], complete: false, last: "2026-12-26" },
  });
  assert.deepEqual(asked.ids, ["m_now"]);
  assert.deepEqual(await tick(30_000), []);
  assert.deepEqual(await change({ scores: { ...state().scores, m_now: live("m_now", 2, 1) } }), [["m_now", 1]]);
});
