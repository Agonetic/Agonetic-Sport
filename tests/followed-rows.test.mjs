// docs/COMPTES_SITE.md, section 12, F14: a long list of followed players, shown whole, reads the rows on screen. Every
// row at once made three reads each: the browser's queue holds 256, so past some 90 players the rest never filled.
import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate } from "node:timers/promises";
import v8 from "node:v8";
import vm from "node:vm";
import { mount, tree } from "./support/render-tree.mjs";
import {
  compile,
  React,
  renderToStaticMarkup,
  src,
} from "./support/render-component.mjs";

const h = React.createElement;
const followed = await src("services/followed.js");
const ID = "p_aaaaa1";
const GRADES = `followed:/api/read/player?season=2026%2F2027&player=${ID}&leagues=all&limit=12`;
const SCORE = `followed:/api/rankings/level/player?season=2026%2F2027&player=${ID}`;
const ABSENCES = `followed:/api/players/${ID}/injuries?`;
const answer = {
  data: {
    teams: [{ id: "t_1", name: "Club" }],
    fixtures: [
      { id: "m_1", home_team: { id: "t_1", name: "Club" }, away_team: { id: "t_2", name: "Other" } },
    ],
    appearances: [
      { playerId: ID, matchId: "m_1", teamId: "t_1", minutes: 90, date: "2026-12-20", grade: 71 },
    ],
  },
};

const Season = React.createContext("2026/2027");
const Language = React.createContext({ t: (key) => key, formatDate: String, lang: "fr" });
const asked = new Set();
let answers = {};
const { FollowedOwner, useNear, usePlayerNotes } = await compile("hooks/useFollowed.js", {
  "./FootballContext.jsx": {
    useFootballData: () => ({ manifest: { defaultSeason: React.useContext(Season) } }),
  },
  "../services/account-onboarding.js": {},
  "../services/followed.js": followed,
  "../services/player-pages.js": await src("services/player-pages.js"),
  "../services/global-search-client.js": {},
  "../services/public-half.js": await src("services/public-half.js"),
  // As the real one, a read not asked for is waiting (resources.js).
  "../services/resources.js": {
    json: () => assert.fail("no request in this test"),
    observers: new Map(),
    cachedResource: (key) => answers[key]?.value,
    resourceTime: () => 0,
    useRead: (key, _loader, enabled) => {
      if (enabled) asked.add(key);
      return (enabled && answers[key]) || { loading: true };
    },
  },
});
const draw = (component) => {
  asked.clear();
  renderToStaticMarkup(h(component));
  return [...asked];
};

test("F14 a row on screen reads its grades first, then its score and absence, even when the grades are refused", () => {
  const Row = () => (usePlayerNotes(ID, true), null);
  answers = {};
  assert.deepEqual(draw(Row), [GRADES]);
  answers = { [GRADES]: { value: answer } };
  assert.deepEqual(draw(Row), [GRADES, SCORE, ABSENCES]);
  answers = { [GRADES]: { error: "HTTP 503" } };
  assert.deepEqual(draw(Row), [GRADES, SCORE, ABSENCES]);
});

function observe(t) {
  const before = globalThis.IntersectionObserver;
  const watches = [];
  globalThis.IntersectionObserver = class {
    constructor(tell, { rootMargin }) {
      assert.equal(rootMargin, "200px 0px");
      this.see = (...states) => React.act(() => tell(states.map((isIntersecting) => ({ isIntersecting }))));
      watches.push(this);
    }
    observe(node) {
      this.node = node;
    }
    disconnect() {
      this.node = null;
    }
  };
  t.after(() => {
    globalThis.IntersectionObserver = before;
    assert.ok(watches.every((watch) => !watch.node), "nothing is watched once the list has gone");
  });
  return watches;
}

test("F14 attaching a far row needs no second render and the last observation counts", async (t) => {
  const { render } = await mount(t);
  const watches = observe(t);
  let near, renders = 0;
  const Row = () => {
    const [ref, now] = useNear();
    near = now;
    renders++;
    return h("li", { ref });
  };
  await render(h(Row));
  assert.equal(near, false);
  assert.equal(renders, 1);
  const [watch] = watches;
  await watch.see(true);
  assert.equal(near, true);
  await watch.see(false);
  assert.equal(near, false);
  // In and out between two frames: the last word counts.
  await watch.see(true, false);
  assert.equal(near, false);
});

test("F14 a delayed observation cannot reach a row after the first six change", async (t) => {
  const { render } = await mount(t);
  const watches = observe(t);
  let near;
  const Row = ({ first }) => {
    const [ref, now] = useNear(first);
    near = now;
    return h("li", { ref });
  };
  const show = (first) => render(h(React.StrictMode, null, h(Row, { first })));
  await show(false);
  const past = watches.at(-1);
  const node = past.node;
  assert.equal(watches.filter((one) => one.node).length, 1);
  await show(true);
  assert.equal(near, true);
  assert.equal(past.node, null);
  await show(false);
  const current = watches.at(-1);
  assert.equal(current.node, node);
  await current.see(false);
  await past.see(true);
  assert.equal(near, false);
  await current.see(true);
  assert.equal(near, true);
  await render(null);
  assert.equal(current.node, null);
});

test("F14 a browser without an observer still fills the list", async (t) => {
  const { render } = await mount(t);
  observe(t);
  globalThis.IntersectionObserver = undefined;
  let near;
  const Row = () => {
    const [ref, now] = useNear();
    near = now;
    return h("li", { ref });
  };
  await render(h(Row));
  assert.equal(near, true);
});

async function expanded(t, players, readNotes, highlights = followed.highlights) {
  // The component relies on the site's JSX runtime; the tests compile to React.createElement.
  globalThis.React = React;
  t.after(() => delete globalThis.React);
  const Nothing = () => null;
  const research = { data: { lists: [{ id: "main", entries: players }] }, update() {} };
  const { default: AccountFollowTab } = await compile("components/account/AccountFollowTab.jsx", {
    // « Afficher les N autres » already pressed.
    react: { ...React, useState: (first) => React.useState(first === false ? true : first) },
    "next/link": { __esModule: true, default: ({ children }) => h("a", null, children) },
    "lucide-react": { Check: Nothing, Plus: Nothing, Search: Nothing, Star: Nothing },
    "../../i18n/engine.js": await src("i18n/engine.js"),
    "../../i18n/I18nProvider.jsx": { useI18n: () => React.useContext(Language) },
    "../../hooks/ResearchContext.jsx": {
      useResearch: () => research,
    },
    "../../hooks/useFollowed.js": {
      FollowedOwner,
      useClubSeason: () => assert.fail("no club here"),
      useNear,
      usePlayerNotes: readNotes,
      useSuggestions: () => ({ value: [] }),
      useUpcoming: () => ({ matches: [], settled: true }),
    },
    "../../services/followed.js": { ...followed, highlights },
    "../../services/format.js": await src("services/format.js"),
    "../HomeCommon.jsx": { clubLabel: String },
    "../UI.jsx": { Media: Nothing, Modal: Nothing },
  });
  return h(AccountFollowTab, { page: { f: { href: (to) => to }, competitions: [] }, editCompetitions: null });
}

const entries = (n) => Array.from({ length: n }, (_, i) => ({ kind: "players", id: `p_${i}`, name: `Player ${i}` }));

test("F14 only the first six rows set up reads until another comes near", async (t) => {
  const rows = [];
  const players = entries(100);
  const html = renderToStaticMarkup(await expanded(t, players, (id, near) => {
    rows.push([id, near]);
    return { grades: near ? [{ id: "m_1", grade: 71, opponent: "Other" }] : [], settled: near };
  }));
  assert.equal(rows.length, 6, "unvisited rows do not even set up disabled reads");
  assert.deepEqual(rows, players.slice(0, 6).map(({ id }) => [id, true]));
  assert.equal(html.match(/<li class="follow-player"/g)?.length, 100);
  assert.equal(html.match(/<output>7[,.]1<\/output>/g)?.length, 6, "first grades render immediately");
  assert.equal(html.match(/<output>–<\/output>/g)?.length, 94);
  assert.match(html, /Player 99/, "every name is there without a read");
});

test("F14 switching accounts keeps the same player link and public top grade", async (t) => {
  const { render } = await mount(t);
  const watches = observe(t);
  const element = document.createElement;
  document.createElement = (tag) => ({ ...element(tag), style: { setProperty() {} } });
  let best;
  const tab = await expanded(t, [...entries(6), { kind: "players", id: ID, name: "Last" }], usePlayerNotes, (input) => {
    const top = followed.highlights(input);
    best = top.grade?.match.grade;
    return top;
  });
  const show = (id) => render(React.cloneElement(tab, { page: { ...tab.props.page, user: { id } } }));
  answers = { [GRADES]: { value: answer } };
  await show("one");
  await watches[0].see(true);
  await watches[0].see(false);
  answers = {};
  await show("one");
  assert.equal(best, 71);
  await show("two");
  assert.equal(watches.length, 1, "the same player link stays mounted across an account refresh");
  assert.equal(best, 71, "the same public top grade stays displayed until another answer");
});

test("F14 an offscreen player joins the top on sight, then keeps only the current season's grade", async (t) => {
  const { render } = await mount(t);
  const watches = observe(t);
  // The bars use a CSS custom property.
  const element = document.createElement;
  document.createElement = (tag) => ({ ...element(tag), style: { setProperty() {} } });
  const players = [...entries(6), { kind: "players", id: ID, name: "Last" }];
  const best = [];
  let lastNotes;
  const readNotes = (id, near) => (lastNotes = usePlayerNotes(id, near));
  const tab = await expanded(t, players, readNotes, (input) => {
    const top = followed.highlights(input);
    best.push(top.grade?.match.grade);
    return top;
  });
  const show = (value) => render(h(Season.Provider, { value }, tab));
  asked.clear();
  answers = {
    [GRADES]: { value: answer },
    [SCORE]: { value: { player: { score: 68.4 } } },
    [ABSENCES]: { value: null },
  };
  await show("2026/2027");
  assert.deepEqual(best, [undefined], "unread rows leave the top alone");
  assert.deepEqual([...asked].filter((key) => key.includes(ID)), []);
  assert.equal(watches.length, 1);
  const [watch] = watches;
  await watch.see(true);
  assert.equal(best.at(-1), 71);
  assert.deepEqual([...asked].filter((key) => key.includes(ID)), [GRADES, SCORE, ABSENCES]);
  asked.clear();
  await watch.see(false);
  assert.deepEqual([...asked].filter((key) => key.includes(ID)), []);
  assert.equal(best.at(-1), 71);
  assert.equal(lastNotes.score, 68.4);
  assert.equal(lastNotes.team.name, "Club");
  const known = best.length;
  await watch.see(true);
  await watch.see(false);
  assert.equal(best.length, known, "the same cached grades do not redraw the top on return");
  asked.clear();
  await show("2027/2028");
  assert.equal(best.at(-1), undefined);
  assert.deepEqual([...asked].filter((key) => key.includes(ID)), []);
  await show("2026/2027");
  assert.equal(best.at(-1), 71);
});

test("F7 changing language the next day rechecks the end of a later player's absence", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: Date.parse("2026-12-20T20:00:00Z") });
  const { render } = await mount(t);
  const watches = observe(t);
  const tab = await expanded(t, [...entries(6), { kind: "players", id: ID, name: "Last" }], usePlayerNotes);
  answers = {
    [GRADES]: { value: null },
    [SCORE]: { value: { player: { score: 68.4 } } },
    [ABSENCES]: { value: { data: { injuries: [{ kind: "injury", start: "2026-12-01", end: "2026-12-20" }] } } },
  };
  let caption;
  const translate = (key) => {
    if (key === "follow.outUntil" || key === "follow.score") caption = key;
    return key;
  };
  const show = (lang) => render(h(Language.Provider, { value: { t: translate, formatDate: String, lang } }, tab));
  await show("fr");
  await watches[0].see(true);
  assert.equal(caption, "follow.outUntil");
  t.mock.timers.setTime(Date.parse("2026-12-21T08:00:00Z"));
  await show("en");
  assert.equal(caption, "follow.score");
});

test("F14 a row keeps the grades and crest after the profile is freed", async (t) => {
  v8.setFlagsFromString("--expose-gc");
  const collect = vm.runInNewContext("gc");
  const { render } = await mount(t);
  const watches = observe(t);
  const load = tree({
    "hooks/FootballContext.jsx": { useFootballData: () => ({ season: "2026/2027" }) },
    "services/account-onboarding.js": {},
    "services/global-search-client.js": {},
  });
  const { usePlayerNotes } = load("hooks/useFollowed.js");
  const { cachedResource, updateResource, rereadResources } = load("services/resources.js");
  const seed = () => {
    const profile = structuredClone(answer);
    profile.data.teams[0].imageUrl = "/crest.png";
    updateResource(GRADES, profile);
    updateResource(SCORE, { player: { score: 68.4 } });
    updateResource(ABSENCES, null);
    return new WeakRef(profile.data.appearances);
  };
  const full = seed();
  let notes;
  const element = document.createElement;
  document.createElement = (tag) => ({ ...element(tag), style: { setProperty() {} } });
  const players = [...entries(6), { kind: "players", id: ID, name: "Last" }];
  const tab = await expanded(t, players, (id, near) => {
    const row = usePlayerNotes(id, near && id === ID);
    if (id === ID) notes = row;
    return row;
  });
  await render(tab);
  await watches[0].see(true);
  assert.equal(notes.settled, true);
  assert.equal(cachedResource(GRADES).data.appearances, full.deref());
  await watches[0].see(false);
  rereadResources((key) => key === GRADES);
  assert.equal(cachedResource(GRADES), undefined);
  assert.equal(notes.settled, false);
  assert.equal(notes.score, 68.4);
  assert.deepEqual(notes.team, { id: "t_1", name: "Club", imageUrl: "/crest.png" });
  assert.deepEqual(notes.grades, followed.recentGrades(answer.data, ID));
  // A weak reference survives at least until the end of the current job.
  await setImmediate();
  collect();
  await setImmediate();
  collect();
  assert.equal(full.deref(), undefined, "the row no longer owns the season sheet");
});
