// docs/FAILURE_MODES_SITE_SPEED.md, CD-1 to CD-4: another day, another week or another view of the calendar shows at
// once. On main each of these links first asked the server for the calendar's page again, the same for every address.
import test from "node:test";
import assert from "node:assert/strict";
import {
  defaultI18nStub,
  React,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { openPage } from "./support/drive-component.mjs";
import * as formatters from "../dashboard/frontend/src/i18n/formatters.js";

const NOW = Date.parse("2027-10-06T12:00:00Z");
const match = (id, day, hour = 19) => ({
  id,
  date: day,
  time_utc: `${day}T${hour}:00:00Z`,
  status: "not_started",
  league: { id: "l_3FJFUl", name: "Ligue 1" },
  home_team: { id: "t_aaaaa1", name: "Un" },
  away_team: { id: "t_aaaaa2", name: "Deux" },
});

/** The page's address and history, as Next's own `Link` finds them. */
function visit(t, address) {
  const before = globalThis.window;
  const pushed = [];
  globalThis.window = {
    location: new URL(address, "https://site.example"),
    history: {
      pushState(state, title, url) {
        pushed.push(url);
        globalThis.window.location = new URL(url, globalThis.window.location);
      },
    },
  };
  t.after(() => (globalThis.window = before));
  return pushed;
}
/** A plain tap on a link: true when the page's server is asked, as Next does unless `onNavigate` prevents it. */
function tap(link) {
  let asks = true;
  link.onNavigate?.({ preventDefault: () => (asks = false) });
  return asks;
}

function loadCalendar(query, matches, { bounds, cut = false, timeZone, resources } = {}) {
  const links = [];
  const football = {
    manifest: {
      seasons: bounds ? [{ id: "2027/2028", chunks: [{ meta: bounds }] }] : [],
      publicationVersion: "42",
    },
    season: "2027/2028",
    focus: "europe",
    filters: { league: "all" },
    competitions: [],
    preferences: {},
    href: (page, params = {}) => {
      const search = new URLSearchParams(params);
      for (const [key, value] of [...search]) if (!value) search.delete(key);
      return `${page}?season=2027%2F2028&${search}`;
    },
  };
  const read = {
    loading: false,
    value: { matches, complete: !cut, generation: 1, last: cut ? null : "2027-10-10" },
  };
  const load = tree({
    "next/link": {
      __esModule: true,
      default: (props) => {
        links.push(props);
        return React.createElement("a", { href: props.href }, props.children);
      },
    },
    "next/navigation": { useSearchParams: () => new URLSearchParams(query) },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    ...(timeZone && { "i18n/formatters.js": { ...formatters, useVisitorTimeZone: () => timeZone } }),
    "hooks/FootballContext.jsx": {
      useFootball: () => football,
      useFootballData: () => football,
    },
    "hooks/ResearchContext.jsx": {
      useResearch: () => ({
        items: [],
        has: () => false,
        isFavorite: () => false,
        favoriteIds: new Set(),
        toggle() {},
      }),
    },
    "services/resources.js": { useResource: resources || (() => read) },
    "hooks/useLiveScores.js": { __esModule: true, default: () => ({}) },
  });
  return { Page: load("components/CalendarPage.jsx").default, links };
}

function calendar(query, matches, options) {
  const { Page, links } = loadCalendar(query, matches, options);
  renderToStaticMarkup(React.createElement(Page));
  return links;
}
const classed = (name) => (link) => link.className?.split(" ").includes(name);

test("the calendar's days, weeks and views change the address at once, without asking the server", (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: NOW });
  const pushed = visit(t, "/matchs");
  const links = calendar("", [
    match("m_aaaaa1", "2027-10-06"),
    match("m_aaaaa2", "2027-10-09"),
  ]);
  const own = links.filter((link) => !/[?&]id=/.test(link.href));
  assert.equal(own.filter(classed("calendar-day")).length, 7);
  assert.equal(own.filter(classed("calendar-arrow")).length, 2);
  for (const name of ["analysis", "record", "saved"])
    assert.equal(own.filter(classed(`calendar-${name}`)).length, 1, name);
  const asked = own.filter(tap).map((link) => link.className);
  assert.deepEqual(asked, [], "links that ask the server for the page again");
  assert.equal(pushed.length, own.length, "one entry of the history each");
  assert.ok(pushed.every((url) => url.startsWith("/matchs?season=")));
  // They stay links: opened in another tab, or before the code is there, by their address.
  assert.ok(own.every((link) => link.href.startsWith("/matchs/?")));
});

test("the link of an empty week to the next one does too, and a match still opens its own page", (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: NOW });
  visit(t, "/matchs");
  const [next] = calendar("week=2027-11-01", []).filter(classed("is-filled"));
  assert.match(next.href, /week=2027-11-08/);
  assert.equal(tap(next), false);
  const [row] = calendar("", [match("m_aaaaa1", "2027-10-06")]).filter(
    classed("calendar-match-action"),
  );
  assert.match(row.href, /[?&]id=m_aaaaa1/);
  assert.equal(row.onNavigate, undefined);
});

test("a tap on the address already shown adds nothing to the history, a link to another page is a plain link", (t) => {
  const { default: SamePageLink } = tree({
    "next/link": { __esModule: true, default: () => null },
  })("components/SamePageLink.jsx");
  const link = (href) => SamePageLink({ href, className: "x" }).props;
  const pushed = visit(t, "/matchs?day=2027-10-06");
  assert.equal(tap(link("/matchs/?day=2027-10-06")), false);
  assert.deepEqual(pushed, []);
  assert.equal(tap(link("/matchs/?day=2027-10-07")), false);
  assert.deepEqual(pushed, ["/matchs?day=2027-10-07"]);
  assert.equal(tap(link("/clubs/?id=t_aaaaa1")), true);
  assert.equal(pushed.length, 1);
  assert.equal(link("/matchs/").scroll, false);
  assert.equal(link("/matchs/").prefetch, false);
  assert.equal(link("/matchs/").className, "x");
});

test("empty weeks lead into the season, never straight back to another empty week", (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: NOW });
  const bounds = { startDate: "2027-08-03", endDate: "2027-12-29" };
  const walk = (week, expected) => {
    let query = "week=" + week;
    for (const target of expected) {
      const links = calendar(query, [], { bounds });
      assert.equal(links.filter(classed("calendar-arrow")).length, 2);
      const shortcut = links.find(classed("is-filled"));
      if (!target) {
        assert.equal(shortcut, undefined);
        break;
      }
      query = new URL(shortcut.href, "https://site.test").searchParams;
      assert.equal(query.get("week"), target);
    }
  };
  walk("2027-12-27", ["2027-12-20", "2027-12-13"]);
  walk("2027-12-13", ["2027-12-20", "2027-12-27", null]);
});

test("whole-day analysis leaves the Live filter and its count with the fixture list", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: NOW });
  const day = "2027-10-06";
  const query = new URLSearchParams({ day });
  const matches = [
    { ...match("m_now", day, 11), status: "in_play" },
    { ...match("m_end", day, 10), status: "finished", score_home: 2, score_away: 1 },
  ];
  const { mount } = openPage(t);
  const { Page } = loadCalendar(query, matches);
  const page = await mount(Page);
  const toggle = (el) => "data-live-filter" in el.props;
  const count = () => page.find((el) => classed("calendar-day-summary")(el.props)).props.children;
  const shown = () => page.find((el) => el.props.entries).props.entries.map((entry) => entry.fixture.id);
  const both = count();
  await page.fire(toggle);
  assert.notEqual(count(), both);
  assert.deepEqual(shown(), ["m_now"]);
  query.set("dayView", "analysis");
  await page.render({});
  assert.equal(page.has(toggle), false);
  assert.equal(count(), both);
  assert.deepEqual(shown(), ["m_end", "m_now"]);
  const partial = await mount(loadCalendar(query, matches, { cut: true }).Page);
  assert.ok(partial.has((el) => classed("calendar-notice")(el.props)));
  query.delete("dayView");
  await page.render({});
  assert.equal(page.find(toggle).props["aria-pressed"], true);
  assert.deepEqual(shown(), ["m_now"]);
});

test("a Paris calendar day opens a match on the visitor's actual kickoff date and offset", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: NOW });
  const { mount } = openPage(t);
  const banner = async (day, time_utc) => {
    const fixture = { ...match("m_a", day), time_utc, status: "finished", score_home: 2, score_away: 1 };
    const { Page } = loadCalendar("day=" + day, [fixture], { timeZone: "America/New_York" });
    const page = await mount(Page);
    const list = page.find((el) => el.props.entries);
    const card = await mount(list.type, list.props);
    const row = card.find((el) => el.props.entry);
    await React.act(() => row.props.onSelect("m_a", false));
    const centre = card.find((el) => el.props.view);
    assert.equal(centre.props.view.day, day);
    return renderToStaticMarkup(centre).match(/<time [^>]+>(.*?)<\/time>/)[1];
  };
  assert.equal(await banner("2026-11-23", "2026-11-22T23:30:00Z"), "22 nov. 2026 · 18:30 GMT-5");
  assert.equal(await banner("2026-03-08", "2026-03-08T02:30:00Z"), "7 mars 2026 · 21:30 GMT-5");
  assert.equal(await banner("2026-03-08", null), "8 mars 2026");
});

test("retry follows the missing read and a publication change keeps the last settled list", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: NOW });
  const calls = [];
  const week = { error: "week", retry: () => calls.push("week") };
  const day = { error: "day", retry: () => calls.push("day") };
  const resources = (key) => key.startsWith("calendar-week:") ? week : day;
  const { Page } = loadCalendar("day=2027-10-06", [], { resources });
  const page = await openPage(t).mount(Page);
  const retry = (el) => classed("button-secondary")(el.props);
  const list = (el) => el.props.entries;
  await page.fire(retry);
  delete week.error;
  await page.render({});
  await page.fire(retry);
  assert.deepEqual(calls, ["week", "day"]);
  day.value = { publicationUnsettled: true };
  await page.render({});
  assert.equal(page.has(list), false);
  assert.ok(page.has((el) => classed("calendar-notice")(el.props)));
  week.value = { complete: true, matches: [match("m_a", "2027-10-06")] };
  await page.render({});
  const settled = page.find(list).props.entries;
  week.value = { publicationUnsettled: true };
  await page.render({});
  assert.ok(page.has((el) => classed("calendar-notice")(el.props)));
  assert.equal(page.find(list).props.entries, settled);
});

test("a group does not claim a single offset when the visitor's clocks change between kickoffs", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: NOW });
  const { mount } = openPage(t);
  const day = "2026-03-08";
  const timeZone = "America/New_York";
  const zones = async (clocks) => {
    const matches = clocks.map((time, i) => match("m_" + i, day, time));
    const { Page } = loadCalendar("day=" + day, matches, { timeZone });
    const page = await mount(Page);
    const list = page.find((el) => el.props.entries);
    const card = await mount(list.type, list.props);
    return card.all((el) => el.props.title === timeZone).map((el) => el.props.children.at(-1));
  };
  assert.deepEqual(await zones(["01", "06"]), ["GMT-5"]);
  assert.deepEqual(await zones(["01", "08"]), []);
});
