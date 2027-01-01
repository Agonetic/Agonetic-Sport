// The calendar kept since before a match and opened once it has started or ended: its score before the page's code
// (docs/audits/2026-12-27/FAILURE_MODES_KEPT_CALENDAR.md, by the same numbers). The script itself is tested in
// live-first.test.mjs; here it runs over the places the calendar's own HTML leaves.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import vm from "node:vm";
import { defaultI18nContext, React, renderToStaticMarkup, root } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const HOUR = 3_600_000;
const MORNING = Date.parse("2026-12-26T09:00:00Z"), KICKOFF = Date.parse("2026-12-26T12:30:00Z");
const byDefault = (value) => ({ __esModule: true, default: value });
const fixture = (id, more) => ({
  id, status: "not_started", time_utc: "2026-12-26T12:30:00Z", date: "2026-12-26", league: { id: "l_3FJFUl" }, season: "2026/2027",
  home_team: { id: `t_${id}`, name: `Home ${id}` }, away_team: { id: `t_away_${id}`, name: `Away ${id}` },
  forecast: { home: 0.5, draw: 0.3, away: 0.2 }, ...more,
});
const feed = (more) => ({
  status: "finished", period: "second_half", score: { home: 2, away: 1 }, families: { score: "core" },
  kickoffAt: "2026-12-26T12:30:00Z", freshAt: "2026-12-26T14:24:00Z", ...more,
});

/** The calendar's HTML on 26 December, drawn at `now` with `scores` from the live feed. */
function drawn(t, matches, now = MORNING, scores = {}) {
  t.mock.timers.enable({ apis: ["Date"], now });
  const load = tree({
    "next/link": byDefault((props) => props.children ?? null),
    "next/navigation": { useSearchParams: () => new URLSearchParams("day=2026-12-26") },
    "i18n/I18nProvider.jsx": { useI18n: () => defaultI18nContext },
    "hooks/FootballContext.jsx": {
      useFootball: () => ({ manifest: { seasons: [{ id: "2026/2027" }] }, season: "2026/2027", focus: "all", filters: { league: "all" }, competitions: [], href: () => "/" }),
    },
    "hooks/useFavourites.js": byDefault(() => ({ clubs: new Set() })),
    "hooks/useFantasySquads.js": byDefault(() => ({ badgesForFixture: () => null, playerIds: new Set() })),
    "hooks/useLiveScores.js": byDefault(() => scores),
    "hooks/usePreselect.js": { recordPreselectionChange() {} },
    "services/resources.js": { useResource: (_, __, enabled) => (enabled ? { value: { matches, complete: true } } : {}) },
    "components/SeasonSelect.jsx": byDefault(() => null),
    "components/CompetitionPicker.jsx": { CompetitionPicker: () => null },
    "components/ResearchUI.jsx": { ResearchLists: () => null },
    "components/UI.jsx": { Media: () => null },
    "components/CalendarCentre.jsx": { ...byDefault(() => null), CalendarBadge: () => null, ForecastTrack: () => null },
    "components/FantasyBadge.jsx": { FixtureFantasyBadges: () => null },
  });
  const html = renderToStaticMarkup(React.createElement(load("components/CalendarPage.jsx").default));
  t.mock.timers.reset();
  return html;
}

const placesOf = (html) =>
  [...html.matchAll(/<(\w+)([^>]* data-live-first="(\w+)"[^>]*)>/g)].map(([, , attributes, id]) => ({
    id, attributes, hidden: attributes.includes('hidden=""'), textContent: "",
    getAttribute: (name) => attributes.match(new RegExp(`${name}="([^"]*)"`))?.[1] ?? null,
  }));

/** Opens that HTML at `at`: the reads of its script, and what it shows, by match. */
async function opened(html, at, matches, enabled = true) {
  const places = placesOf(html), reads = [], shown = {};
  const source = html.match(/<script>(\(function liveFirst[^]*?)<\/script>/)?.[1];
  const addEventListener = () => {}, window = { addEventListener };
  if (source)
    vm.runInNewContext(source, {
      window, location: { search: "" }, document: { hidden: false, addEventListener, querySelectorAll: () => places },
      URLSearchParams, AbortController, Promise, Number, setTimeout: () => 0, Date: class extends Date { static now() { return at; } },
      fetch: async (url) => (reads.push(url), { ok: true, json: async () => (url.endsWith("config") ? { enabled } : { matches }) }),
    });
  await new Promise((resolve) => setImmediate(resolve));
  for (const place of places.filter((one) => !one.hidden)) {
    const side = place.getAttribute("data-live-side");
    (shown[place.id] ||= []).push(side ? `${side} ${place.textContent}` : place.getAttribute("data-live-when") || "live");
  }
  return { reads: reads.length, shown };
}
const FINAL = ["final provisional", "home 2", "away 1"];

test("K1 K2 kept since the morning: the final score once the match is over, the live one while it is played", async (t) => {
  const html = drawn(t, [fixture("m_a"), fixture("m_b", { time_utc: "2026-12-26T20:00:00Z" })]);
  assert.ok(placesOf(html).every((place) => place.hidden), "nothing on screen until the script writes");
  assert.match(html, /data-state="upcoming">–</);
  const waiting = { status: "scheduled", score: { home: null, away: null }, kickoffAt: "2026-12-26T20:00:00Z" };
  for (const [name, after, one, shown] of [
    ["over, the base has it", 3 * HOUR, feed(), FINAL],
    ["over, the feed's still: « Fin », as the page's code says", 3 * HOUR, feed({ provisional: true, families: { score: "live" } }), FINAL],
    ["under way", HOUR, feed({ status: "in_play", minute: 42, families: { score: "live" }, freshAt: new Date(KICKOFF + HOUR).toISOString() }), ["live", "both 2 – 1"]],
  ])
    assert.deepEqual(await opened(html, KICKOFF + after, { m_a: one, m_b: waiting }), { reads: 2, shown: { m_a: shown } }, name);
});

test("K3 what needs other words stays for the page", async (t) => {
  const html = drawn(t, [fixture("m_a")]);
  for (const one of [
    feed({ period: "penalties", penalties: { home: 4, away: 3 } }),
    feed({ status: "abandoned", statusReason: "abandoned" }),
    feed({ status: "abandoned", statusReason: "postponed", score: { home: null, away: null } }),
    feed({ status: "abandoned", statusReason: "awarded", score: { home: 3, away: 0 } }),
    undefined,
  ])
    assert.deepEqual(await opened(html, KICKOFF + 3 * HOUR, { m_a: one }), { reads: 2, shown: {} }, JSON.stringify(one));
  assert.deepEqual((await opened(html, KICKOFF + 3 * HOUR, { m_a: feed() }, false)).shown, {}, "the live is off");
});

for (const source of ["live", "fixtures"]) {
  test("an award keeps its ruling and only a complete score from " + source, (t) => {
    for (const away of [3, null]) {
      const regular = { status: "awarded", score_home: 0, score_away: away };
      const live = feed({ status: "abandoned", statusReason: "awarded", score: { home: 0, away } });
      const html = drawn(t, [fixture("m_a", source === "fixtures" ? regular : {})], KICKOFF + 3 * HOUR, { m_a: live });
      assert.ok(html.includes(defaultI18nContext.t("calendar.awarded")));
      assert.equal(placesOf(html).length, 0);
      assert.equal(html.includes('<span data-side="home">0</span> – <span data-side="away">3</span>'), away === 3);
      if (away === null) assert.doesNotMatch(html, /calendar-scoreline/);
    }
  });
}

test("K4 nothing is asked that cannot serve", async (t) => {
  const html = drawn(t, [fixture("m_a")]);
  assert.equal((await opened(html, KICKOFF - 60_000, {})).reads, 0, "before the kick-off");
  assert.equal((await opened(html, KICKOFF + 25 * HOUR, {})).reads, 0, "a day after: the feed has forgotten it");
  const over = { status: "finished", score_home: 2, score_away: 1 };
  const known = drawn(t, [fixture("m_a", over), fixture("m_b", { status: "postponed" }), fixture("m_c", { status: "suspended" }), fixture("m_d", { time_utc: null })], KICKOFF + 3 * HOUR);
  assert.deepEqual([placesOf(known).length, known.includes("liveFirst")], [0, false], "a page made after the end, a match called off, stopped or without an hour");
});

test("K5 a page kept since the match was played says it is over", async (t) => {
  const html = drawn(t, [fixture("m_a")], KICKOFF + HOUR);
  assert.deepEqual((await opened(html, KICKOFF + 3 * HOUR, { m_a: feed() })).shown, { m_a: FINAL });
  const playing = feed({ status: "in_play", families: { score: "live" }, freshAt: new Date(KICKOFF + HOUR).toISOString() });
  assert.deepEqual((await opened(html, KICKOFF + HOUR, { m_a: playing })).shown, { m_a: ["both 2 – 1"] }, "its live score once");
});

test("K6 the places stay until the row has the score itself", (t) => {
  for (const [name, now] of [["to come", MORNING], ["taken as under way", KICKOFF + 3 * HOUR], ["past the live window", KICKOFF + 9 * HOUR]])
    assert.ok(placesOf(drawn(t, [fixture("m_a")], now)).some((place) => place.getAttribute("data-live-when") === "final provisional"), name);
  for (const after of [3, 9]) {
    const html = drawn(t, [fixture("m_a")], KICKOFF + after * HOUR, { m_a: feed() });
    assert.equal(placesOf(html).length, 0);
    assert.match(html, /<strong><span data-side="home">2<\/span> – <span data-side="away">1<\/span><\/strong><span>Fin<\/span>/);
  }
});

test("K7 a place not written takes no room, whatever its class says", async () => {
  const css = await fs.readFile(path.join(root, "dashboard/frontend/src/calendar.css"), "utf8");
  assert.match(css, /\.calendar-outcome > \[data-live-first\]\[hidden\],[^{}]*\{\s*display: none;/);
});
