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

/** The links of the calendar opened at `query`. */
function calendar(query, matches) {
  const links = [];
  const football = {
    manifest: { seasons: [], publicationVersion: "42" },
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
    value: { matches, complete: true, generation: 1, last: "2027-10-10" },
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
    "services/resources.js": { useResource: () => read },
  });
  const Page = load("components/CalendarPage.jsx").default;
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
