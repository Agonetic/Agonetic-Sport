// The end of a match on its open page (docs/audits/2026-12-26/FAILURE_MODES_FINAL_WHISTLE.md; the numbers in the names):
// the real MatchDetail, its state and its reads, on a clock the test holds. What it draws below itself is not drawn: the
// test reads what each block is given. The feed and the base say what the test makes them say.
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import test from "node:test";
import { compile, React, renderToStaticMarkup, root, src } from "./support/render-component.mjs";
import { openPage } from "./support/drive-component.mjs";

const h = React.createElement;
const KICKOFF = Date.parse("2026-12-26T19:00:00Z"), MINUTE = 60_000;
const ID = "m_aaaaaa";

const component = (name) => ({ [name]: () => null })[name];
const parts = (file) =>
  new Proxy({ __esModule: true, default: component(path.basename(file, ".jsx")) }, {
    get: (own, name) => (typeof name !== "string" ? undefined : (own[name] ??= component(name))),
    has: () => true,
  });
/** Every import of a component: its real module, but for the other components, which are only names. */
async function given(file, own) {
  const source = await fs.readFile(path.join(root, "dashboard/frontend/src", file), "utf8");
  const stubs = {};
  for (const [, name] of source.matchAll(/^(?:import|\}) .*?from "([^"]+)";$/gm)) {
    if (name in own || name === "react" || name.endsWith(".css") || /\/i18n\/|useStaticRender|brand-config/.test(name)) continue;
    stubs[name] = name.endsWith(".jsx") ? parts(name) : await src(path.join(path.dirname(file), name));
  }
  return { ...stubs, ...own };
}

const STATS = [{ teamId: "t_h", totalShots: 9, possessionPct: 60 }, { teamId: "t_a", totalShots: 4, possessionPct: 40 }];
const GOAL = { seq: 1, type: "goal", teamId: "t_h", minute: 12, playerName: "Un Joueur" };
const feedOf = (status, families, more) => ({
  match: ID, revision: 1, status, minute: 90, period: "second_half", score: { home: 2, away: 1 }, events: [GOAL], stats: STATS,
  families: Object.fromEntries(["score", "events", "stats"].map((f) => [f, families.includes(f) ? "core" : "live"])), ...more,
});
const baseOf = (status, more) => ({
  id: ID, status, timeUtc: "2026-12-26T19:00:00Z", season: "2026/2027", leagueId: "l_1", summaryVersion: 1, stats: [],
  home: { id: "t_h", name: "Un", score: status === "in_play" ? null : 2 },
  away: { id: "t_a", name: "Deux", score: status === "in_play" ? null : 1 }, ...more,
});
const FULL = { stats: [{ key: "totalShots", home: 9, away: 4 }] };
const CORE_GOALS = ["t_h", "t_a", "t_h"].map((team_id, i) => ({
  event_type: "goal", team_id, seq: i + 1, minute: 12 + i * 30, period: i < 2 ? "first_half" : "second_half",
}));

/** The key of the match's page, from the real route. */
const routed = async (page) => {
  const { default: MatchesPage } = await compile("views/MatchesPage.jsx", await given("views/MatchesPage.jsx", {
    "next/navigation": { useSearchParams: () => new URLSearchParams({ id: ID }) },
    "../hooks/FootballContext.jsx": { useFootball: () => ({ manifest: {}, client: {}, data: {}, filters: {}, allCompetitions: [] }) },
    "../services/resources.js": { useResource: () => ({ value: null }), primeResource: async () => {}, json: async () => {} },
    "../hooks/usePreselect.js": { __esModule: true, default: () => {} },
  }));
  const route = (await page.mount(MatchesPage)).find((e) => e.type?.name === "RemoteDetail");
  const { props } = (await page.mount(route.type, route.props)).find((e) => typeof e.props.children === "function");
  return (match) => props.children(match).key;
};

async function open(t, { endpoints = false, fallback, minutes = 113, feed = null, base = baseOf("in_play"), shown = base } = {}) {
  const page = openPage(t);
  const pageKey = await routed(page);
  t.mock.timers.enable({ apis: ["setTimeout", "setInterval", "Date"], now: KICKOFF + minutes * MINUTE });
  const say = { feed, base, events: false, fails: false, listening: null, reads: [], forgotten: 0, published: [], reread: [] };
  let publish = null, wake = null, drawn = null, mounts = 0;
  const { matchResourceKey } = await src("services/match-resources.js");
  const { default: MatchDetail } = await compile("components/MatchDetail.jsx", await given("components/MatchDetail.jsx", {
    "next/link": component("Link"),
    "next/navigation": { useSearchParams: () => new URLSearchParams(page.window.location.search) },
    "../hooks/FootballContext.jsx": {
      useFootball: () => football,
    },
    ...(fallback && {
      "../services/live-client.js": {
        ...await src("services/live-client.js"),
        peekLiveConfig: () => ({}), peekLiveMatch: () => fallback.warm || null,
        loadLiveConfig: async () => ({}), liveConfigured: () => !fallback.disabled,
        readLive: fallback.read,
      },
    }),
    "../hooks/useLiveMatch.js": {
      useLiveMatchState: (id, enabled) => {
        say.listening = enabled;
        return { data: enabled ? say.feed : null, settling: false };
      },
    },
    "../hooks/useEarlyLive.js": { __esModule: true, default: (_, pending) => (say.probing = pending, null) },
    "../hooks/useFinalRead.js": await compile("hooks/useFinalRead.js", {}),
    "../hooks/useLeagueSeason.js": { __esModule: true, default: () => say.season || { loading: true } },
    "../hooks/useCrestColours.js": { __esModule: true, default: () => ({}) },
    "../services/resources.js": {
      useResource: () => ({}), useResourceState: () => say.curve || ({}),
      updateResource: (key, value) => {
        if (key === summaryKey) {
          say.published.push(value);
          publish(value);
        } else {
          assert.equal(key, matchResourceKey(football.client, "section", ID, "events", "snapshot", 0));
          say.timelines++;
          say.timeline = value;
        }
      },
      rereadResources: (test) => {
        if (test("match-win-probability:" + ID)) say.curves++;
        if (test(matchResourceKey(football.client, "section", ID, "events", "snapshot", 0))) say.timelines++;
        say.reread.push([`match:statistics:["${ID}"]`, "match-grades:m_bbbbbb", summaryKey].map(test));
      },
      json: async (url) => {
        if (url === `/api/matches/${ID}/events`) {
          if (!say.events) throw Object.assign(new Error("HTTP 404"), { status: 404 });
          return { data: { events: [] } };
        }
        assert.equal(url, `/api/matches/${ID}/summary`);
        say.reads.push(Math.round((Date.now() - opened) / 1000));
        if (say.fails) throw new Error("cut");
        return { data: { state: say.base.summaryState || "ready", match: say.base } };
      },
    },
    "../services/match-preview.js": { useCompetitionTable: (_, enabled) => (say.preview = enabled, null), tableRow: () => null, place: String, countdown: () => null },
    "../services/match-reserve.js": { holdsOverviewRest: () => false, useHoldWindow: () => false, winProbabilityKey: (id) => "match-win-probability:" + id },
    "../services/match-grades.js": { useMatchGrades: () => new Map(), leadingPlayers: () => [], playerOf: () => null },
    "../services/forecasts.js": { useMatchWinProbability: () => say.outcome ?? null },
    "./MatchSummary.jsx": { __esModule: true, default: component("MatchSummary"), SummaryBanner: component("SummaryBanner"), useSummaryReview: (match, on) => (on ? {} : null) },
  }));
  const football = {
    data: { appearances: [] }, allCompetitions: [], season: "2026/2027", statusKnown: true, href: (to) => to,
    client: { payloads: new Map(), manifest: {}, forgetAbsent: () => say.forgotten++ },
  };
  say.curves = 0;
  say.timelines = 0;
  if (endpoints) {
    const { FootballDataClient } = await src("services/football-client.js");
    const client = new FootballDataClient({ data: {}, manifest: { publicationVersion: "1" } });
    client.fetcher = () => { throw new Error("unexpected outside request"); };
    say.requests = [];
    client.endpointResponse = async (_, section) => {
      assert.equal(section, "events");
      say.requests.push(Math.round((Date.now() - opened) / 1000));
      if (say.events) return { data: { events: say.events === true ? CORE_GOALS : say.events }, source: "api" };
      throw Object.assign(new Error("HTTP 404"), { status: 404, code: "NOT_COLLECTED" });
    };
    say.getEvents = (force) => client.ensureEndpoint({ id: ID }, "events", force);
    football.client = client;
  }
  const opened = Date.now(), summaryKey = matchResourceKey(football.client, "summary", ID);
  const Shown = ({ match }) => {
    React.useState(() => (mounts += 1));
    drawn = MatchDetail({ match });
    return null;
  };
  const Page = () => {
    const [match, set] = React.useState(shown);
    [, wake] = React.useState(0);
    publish = set;
    return h(Shown, { key: pageKey(match), match, at: wake });
  };
  await page.place()(h(Page));
  const all = (test) => {
    const found = [];
    const walk = (node) => {
      if (Array.isArray(node)) return node.forEach(walk);
      if (!React.isValidElement(node)) return;
      if (test(node)) found.push(node);
      walk(node.props.children);
    };
    walk(drawn);
    return found;
  };
  const text = (className) => {
    const [node] = all((e) => String(e.props.className || "").startsWith(className));
    return node ? renderToStaticMarkup(node).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim() : null;
  };
  /** Time goes by, a second at a time. */
  const wait = async (seconds) => {
    for (let i = 0; i < seconds; i += 1)
      await React.act(async () => {
        t.mock.timers.tick(1000);
        for (let k = 0; k < 6; k += 1) await null;
      });
  };
  return {
    say, wait, text, window: page.window,
    block: (name) => all((e) => e.type?.name === name)[0],
    phoneTitle: () => all((e) => e.type === "h1")[0]?.props["data-phone-title"],
    teams: () => all((e) => e.props.className?.startsWith?.("scoreboard-team")).map(({ props }) =>
      renderToStaticMarkup(h("a", { href: props.href, className: props.className }, props.children))),
    tell: async ({ cached, ...change }) => {
      Object.assign(say, change);
      await React.act(async () => (cached && publish(cached), wake((n) => n + 1)));
      await wait(1);
    },
    note: () => text("scoreboard-shootout"),
    probabilities: () => all((e) => e.type?.name === "MatchSummary")[0]?.props.probabilities,
    bannerNote: (pair) => all((e) => e.type?.default?.name === "MatchNav" || e.type?.name === "MatchNav")[0]
      .props.renderBanner(null, pair).props.afterNote,
    mounts: () => mounts,
    preview: () => say.preview,
    /** What a visitor sees: the view, the score, the state in words, and the feed's blocks. */
    seen: () => ({
      view: all((e) => e.type?.name === "MatchViewTabs")[0].props.view,
      final: Boolean(all((e) => e.type?.default?.name === "MatchNav" || e.type?.name === "MatchNav")[0].props.renderBanner),
      status: text("match-status")?.split(" · ")[0] ?? null,
      score: text("scoreboard-score"),
      goals: all((e) => e.type?.name === "LiveTimeline")[0]?.props.events.length ?? 0,
      stats: all((e) => e.type?.name === "MatchKpis" || (e.props.className === "match-kpis" && e.props["data-live"] === "")).length,
      listening: say.listening,
    }),
  };
}

test("reselecting Analyses keeps the topic, range and chosen pass network", async (t) => {
  const page = await open(t, { base: baseOf("finished", FULL) });
  const { location, history } = page.window;
  const link = `/matchs/?id=${ID}&view=analyses&period=first&network=away&passView=out#passes`;
  history.replaceState = (_, __, url) => { location.href = new URL(url, location).href; };
  history.replaceState(null, "", link);
  await page.tell({});
  assert.equal(page.seen().view, "analyses");
  page.block("MatchViewTabs").props.onChange("analyses");
  assert.equal(location.pathname + location.search + location.hash, link);
  page.block("MatchViewTabs").props.onChange("lineups");
  assert.equal(location.searchParams.get("view"), "lineups");
  assert.equal(location.hash, "");
  assert.equal(location.searchParams.has("network"), false);
  assert.equal(location.searchParams.has("passView"), false);
});

const LIVE = { view: "live", final: false, status: "Terminé", score: "2 – 1", goals: 1, listening: true };
const isLive = (page, more) => {
  const { stats, ...seen } = page.seen();
  assert.deepEqual(seen, { ...LIVE, ...more });
};
const isFinal = (page) => {
  const seen = page.seen();
  assert.deepEqual([seen.view, seen.final, seen.listening], ["overview", true, false]);
};

/** The seconds between the reads. */
const gaps = (reads) => reads.map((s, i) => s - (reads[i - 1] ?? s)).slice(1);

test("FW1 the score first: the live blocks stay, then the final page comes by itself", async (t) => {
  const page = await open(t, { feed: feedOf("in_play", []) });
  await page.tell({ feed: feedOf("finished", []) });
  isLive(page, { status: "Résultat provisoire" });
  await page.tell({ feed: feedOf("finished", ["score"]), base: baseOf("finished") });
  isLive(page);
  await page.wait(180);
  isLive(page);
  assert.deepEqual(gaps(page.say.reads), [16, 5, 27, 60, 60]);
  // The statistics are the last to come: the feed says so, and the summary has them.
  await page.tell({ feed: feedOf("finished", ["score", "events"]) });
  isLive(page);
  await page.tell({ feed: feedOf("finished", ["score", "events", "stats"]), base: baseOf("finished", FULL) });
  isFinal(page);
  assert.ok(page.say.forgotten, "FW11 the 404s kept for the visit are asked again");
  const reread = [true, false, false];
  await page.wait(1);
  assert.deepEqual(page.say.reread, [reread], "FW15 this match's reads, but its summary, just read");
  assert.equal(page.mounts(), 1, "FW15 the page is not drawn afresh: a dialog open, a field being typed in stay");
  const { length } = page.say.reads;
  await page.wait(3600);
  assert.equal(page.say.reads.length, length, "nothing more is read");
  assert.deepEqual(page.say.reread, [reread, reread], "FW15 once more, when the edge has forgotten its 404s");
});

test("FW1 the feed never says that the details are in: the summary read every minute finds them", async (t) => {
  const page = await open(t, { feed: feedOf("finished", ["score", "events"]), base: baseOf("finished"), shown: baseOf("in_play") });
  await page.wait(60);
  isLive(page);
  await page.tell({ base: baseOf("finished", FULL) });
  isLive(page);
  await page.wait(60);
  isFinal(page);
});

test("FW2 the statistics first: the final page waits for the events", async (t) => {
  const page = await open(t, { feed: feedOf("finished", ["score", "stats"]), base: baseOf("finished", FULL), shown: baseOf("in_play") });
  await page.wait(30);
  isLive(page);
  await page.tell({ feed: feedOf("finished", ["score", "events", "stats"]) });
  isFinal(page);
});

test("FW2 the feed is never told that the events are in: the base, asked for them, says so", async (t) => {
  const page = await open(t, { feed: feedOf("finished", ["score"]), base: baseOf("finished", FULL), shown: baseOf("in_play") });
  await page.wait(30);
  isLive(page);
  page.say.events = true;
  await page.wait(20);
  isFinal(page);
});

test("FW2 the events never come: the final page all the same, with the statistics", async (t) => {
  const page = await open(t, { feed: feedOf("finished", ["score", "stats"]), base: baseOf("finished", FULL), shown: baseOf("in_play") });
  await page.wait(800);
  isLive(page);
  await page.wait(120);
  isFinal(page);
  assert.equal(page.say.reads.length, 18);
});

test("FW3 the base has all at once: the final page at the first read", async (t) => {
  const page = await open(t, { feed: feedOf("in_play", []) });
  await page.tell({ feed: feedOf("finished", ["score", "events", "stats"]), base: baseOf("finished", FULL) });
  isFinal(page);
  assert.equal(page.say.reads.length, 1);
});

test("FW4 a league that never has the statistics: eighteen reads, then the final page, and nothing more", async (t) => {
  const page = await open(t, { feed: feedOf("finished", ["score"]), base: baseOf("finished"), shown: baseOf("in_play") });
  await page.wait(870);
  isLive(page);
  await page.wait(30);
  isFinal(page);
  assert.deepEqual([page.say.reads.length, page.say.reads.at(-1) - page.say.reads[0]], [18, 888]);
  await page.wait(3 * 3600);
  assert.equal(page.say.reads.length, 18);
  isFinal(page);
});

test("FW5 a feed that had nothing: the final page at once, and the same limit", async (t) => {
  const nothing = { events: [], stats: [] };
  const page = await open(t, { feed: feedOf("in_play", [], nothing) });
  await page.tell({ feed: feedOf("finished", ["score"], nothing), base: baseOf("finished") });
  assert.deepEqual([page.seen().view, page.seen().final], ["overview", true]);
  await page.tell({ base: baseOf("finished", FULL) });
  await page.wait(16);
  isFinal(page);
});

test("FW6 the page opened between the score and the statistics", async (t) => {
  const page = await open(t, { feed: feedOf("finished", ["score"]), base: baseOf("finished") });
  isLive(page);
  await page.wait(15);
  assert.deepEqual(page.say.reads, [], "its summary has just been read");
  await page.wait(50);
  assert.deepEqual(page.say.reads, [16, 32, 37, 64]);
  await page.tell({ base: baseOf("finished", FULL), feed: feedOf("finished", ["score", "events", "stats"]) });
  isFinal(page);
});

test("FW6 the page opened with an older summary, kept by the site's server: read again at once when the feed knows better", async (t) => {
  const page = await open(t, { feed: feedOf("finished", ["score", "events", "stats"]), base: baseOf("finished", FULL), shown: baseOf("finished") });
  isLive(page);
  await page.wait(1);
  isFinal(page);
  assert.equal(page.say.reads.length, 1);
});

test("FW5 FW6 opened after the whistle, no feed and no statistics: the final page, and eighteen reads at most", async (t) => {
  const page = await open(t, { feed: null, base: baseOf("finished") });
  assert.deepEqual([page.seen().view, page.seen().final], ["overview", true]);
  await page.wait(3600);
  isFinal(page);
  assert.equal(page.say.reads.length, 18);
});

test("FW7 a late feed that still says « in play » never replaces the base's result", async (t) => {
  const page = await open(t, { feed: feedOf("in_play", [], { minute: 88, score: { home: 1, away: 1 } }), base: baseOf("finished") });
  assert.deepEqual([page.seen().view, page.seen().final], ["overview", true]);
  await page.tell({ feed: feedOf("finished", [], { score: { home: 1, away: 1 } }) });
  isLive(page, { score: "2 – 1" });
});

test("FW15 opened when the match is over and whole: nothing is asked twice", async (t) => {
  const page = await open(t, { feed: null, base: baseOf("finished", FULL) });
  await page.wait(200);
  assert.deepEqual([page.say.reread, page.say.forgotten, page.say.reads], [[], 0, []]);
});

test("FW14 the base corrects its score after the feed was told of it: the base's, at the next read", async (t) => {
  const page = await open(t, { feed: feedOf("finished", ["score"]), base: baseOf("finished"), shown: baseOf("in_play") });
  await page.wait(2);
  isLive(page);
  const corrected = baseOf("finished", { home: { id: "t_h", name: "Un", score: 3 } });
  await page.tell({ base: corrected });
  await page.wait(60);
  isLive(page, { score: "3 – 1" });
  // Told of it at last, the feed changes nothing on screen; told of another score, it has the base asked at once.
  const { length } = page.say.reads;
  await page.tell({ feed: feedOf("finished", ["score"], { score: { home: 3, away: 2 } }) });
  assert.equal(page.say.reads.length, length + 1);
});

test("FW14 a page opened after the correction, before the feed is told of it", async (t) => {
  const page = await open(t, { feed: feedOf("finished", ["score"]), base: baseOf("finished", { home: { id: "t_h", name: "Un", score: 3 } }) });
  isLive(page, { score: "3 – 1" });
});

test("FW16 a match over in the base, then in play again: live again, and its new result is the one shown", async (t) => {
  const page = await open(t, { feed: feedOf("in_play", []) });
  await page.tell({ feed: feedOf("finished", ["score"], { revision: 2 }), base: baseOf("finished") });
  isLive(page);
  await page.tell({ feed: feedOf("in_play", [], { revision: 3, period: "extra_first", minute: 95 }), base: baseOf("in_play") });
  isLive(page, { status: "En direct" });
  const { length } = page.say.reads;
  await page.wait(1200);
  isLive(page, { status: "En direct" });
  assert.equal(page.say.reads.length, length, "no read of the base while the match is played");
  const score = { home: 3, away: 1 }, won = { home: { id: "t_h", name: "Un", score: 3 } };
  await page.tell({ feed: feedOf("finished", [], { revision: 4, score }) });
  isLive(page, { status: "Résultat provisoire", score: "3 – 1" });
  await page.tell({ feed: feedOf("finished", ["score"], { revision: 5, score }), base: baseOf("finished", won) });
  isLive(page, { score: "3 – 1" });
  await page.tell({ feed: feedOf("finished", ["score", "events", "stats"], { revision: 6, score }), base: baseOf("finished", { ...won, ...FULL }) });
  isFinal(page);
});

test("FW16 in play again for the feed alone: the base, read again, still has the result, and it stays", async (t) => {
  const page = await open(t, { feed: feedOf("finished", ["score"]), base: baseOf("finished"), shown: baseOf("in_play") });
  await page.wait(1);
  await page.tell({ feed: feedOf("in_play", [], { revision: 2 }) });
  isLive(page, { status: "En direct" });
  await page.tell({ cached: baseOf("finished") });
  assert.equal(page.seen().final, true);
  await page.wait(1200);
  assert.deepEqual([page.seen().final, page.seen().listening], [true, false]);
});

test("FW8 an abandoned match that the base is slow to have: the same reads, no block of the feed kept", async (t) => {
  const page = await open(t, { feed: feedOf("in_play", []), minutes: 60 });
  await page.tell({ feed: feedOf("abandoned", ["score"]) });
  assert.notEqual(page.seen().view, "live");
  await page.wait(100);
  assert.deepEqual(gaps(page.say.reads), [16, 5, 27]);
  await page.tell({ base: baseOf("abandoned") });
  await page.wait(60);
  assert.deepEqual([page.seen().status, page.seen().listening], ["Interrompu", false]);
  const { length } = page.say.reads;
  await page.wait(3600);
  assert.equal(page.say.reads.length, length);
});

test("FW8 a match that the feed calls abandoned and the base never closes: eighteen reads at most", async (t) => {
  const page = await open(t, { feed: feedOf("in_play", []), minutes: 60 });
  await page.tell({ feed: feedOf("abandoned", ["score"]) });
  await page.wait(3 * 3600);
  assert.equal(page.say.reads.length, 18);
});

test("FW8 an abandoned match that the base has: as before, at the first read", async (t) => {
  const page = await open(t, { feed: feedOf("in_play", []), minutes: 60 });
  await page.tell({ feed: feedOf("abandoned", ["score"]), base: baseOf("abandoned") });
  assert.deepEqual([page.say.reads.length, page.seen().status, page.seen().listening], [1, "Interrompu", false]);
});

test("FW9 the tab hidden at the whistle: no read, one when it is seen again", async (t) => {
  const page = await open(t, { feed: feedOf("in_play", []) });
  document.visibilityState = "hidden";
  await page.tell({ feed: feedOf("finished", ["score"]), base: baseOf("finished") });
  await page.wait(600);
  assert.deepEqual(page.say.reads, []);
  document.visibilityState = "visible";
  await React.act(async () => document.emit("visibilitychange"));
  await page.wait(1);
  assert.equal(page.say.reads.length, 1);
  isLive(page);
  await page.tell({ base: baseOf("finished", FULL), feed: feedOf("finished", ["score", "events", "stats"]) });
  isFinal(page);
});

test("FW10 the connection cut at the whistle: no read while offline, one when it is back; a failed read ends nothing", async (t) => {
  const before = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  const online = (onLine) => Object.defineProperty(globalThis, "navigator", { value: { onLine }, configurable: true });
  t.after(() => (before ? Object.defineProperty(globalThis, "navigator", before) : delete globalThis.navigator));
  online(false);
  const page = await open(t, { feed: feedOf("finished", ["score"]), base: baseOf("finished"), shown: baseOf("in_play") });
  await page.wait(1200);
  assert.deepEqual(page.say.reads, []);
  isLive(page);
  online(true);
  page.say.fails = true;
  await React.act(async () => page.window.emit("online"));
  await page.wait(20);
  assert.equal(page.say.reads.length, 2);
  isLive(page);
  await page.tell({ fails: false, base: baseOf("finished", FULL), feed: feedOf("finished", ["score", "events", "stats"]) });
  isFinal(page);
});

test("FW12 four and a half hours after the kick-off, the final page whatever the base has", async (t) => {
  const page = await open(t, { minutes: 268, feed: feedOf("finished", ["score"]), base: baseOf("finished"), shown: baseOf("in_play") });
  await page.wait(60);
  isLive(page);
  await page.wait(120);
  isFinal(page);
  const { length } = page.say.reads;
  await page.wait(3600);
  assert.equal(page.say.reads.length, length);
});

test("FW13 an API that keeps the summary of the match in play for minutes: the live blocks until the reads outlast it", async (t) => {
  const page = await open(t, { feed: feedOf("finished", ["score", "events", "stats"]), base: baseOf("in_play") });
  await page.wait(170);
  isLive(page);
  await page.tell({ base: baseOf("finished", FULL) });
  await page.wait(60);
  isFinal(page);
});

test("extra time, then a shoot-out: the score of the shoot-out stays with the live blocks", async (t) => {
  const shootout = { period: "penalties", minute: 120, score: { home: 2, away: 1 }, penalties: { home: 4, away: 3 } };
  const page = await open(t, { minutes: 170, feed: feedOf("in_play", [], shootout) });
  await page.tell({ feed: feedOf("finished", ["score"], shootout), base: baseOf("finished") });
  isLive(page);
  assert.match(page.note(), /4\D+3/);
  await page.tell({ base: baseOf("finished", FULL), feed: feedOf("finished", ["score", "events", "stats"], shootout) });
  isFinal(page);
});

test("FW2 direct visit with statistics recovers a cached 404 and the probability curve without refreshing the page", async (t) => {
  const page = await open(t, { endpoints: true, base: baseOf("finished", FULL) });
  await page.wait(2);
  assert.equal((await page.say.getEvents()).code, "NOT_COLLECTED");
  await page.wait(28);
  page.say.events = true;
  await page.wait(180);
  isFinal(page);
  assert.deepEqual((await page.say.getEvents()).data?.events, CORE_GOALS);
  assert.ok(page.say.requests.some((s) => s >= 30 && s < 210));
  assert.equal(page.say.timelines, 1);
  assert.equal(page.say.curves, 1);
  assert.equal(page.mounts(), 1);
  assert.equal(page.say.reads.length, 0, "the summary is already ready");
  const count = page.say.requests.length;
  await page.wait(1200);
  assert.equal(page.say.requests.length, count);
});

test("FW2 no events, a hidden tab and a disconnected browser never start an unbounded retry", async (t) => {
  const page = await open(t, { endpoints: true, base: baseOf("finished", FULL) });
  await page.say.getEvents();
  const before = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  t.after(() => (before ? Object.defineProperty(globalThis, "navigator", before) : delete globalThis.navigator));
  Object.defineProperty(globalThis, "navigator", { value: { onLine: false }, configurable: true });
  document.visibilityState = "hidden";
  await page.wait(90);
  assert.equal(page.say.requests.length, 1);
  navigator.onLine = true;
  await React.act(async () => page.window.emit("online"));
  await page.wait(5);
  assert.equal(page.say.requests.length, 1);
  document.visibilityState = "visible";
  await React.act(async () => document.emit("visibilitychange"));
  await page.wait(1200);
  const count = page.say.requests.length;
  assert.ok(count > 1 && count <= 19, String(count));
  await page.wait(1200);
  assert.equal(page.say.requests.length, count);
  assert.equal(page.say.curves, 0);
});

test("FW17 the curve can arrive after the events and include extra time and penalties", async (t) => {
  const page = await open(t, { endpoints: true, minutes: 144, base: baseOf("finished", FULL) });
  page.say.events = true;
  await page.say.getEvents();
  await page.tell({ curve: { value: { status: "not_started", points: [{}] } } });
  await page.wait(80);
  assert.ok(page.say.curves > 0);
  await page.tell({ curve: { value: { status: "finished", points: [{}, {}], extraTime: true, penalties: [5, 4] } } });
  const count = page.say.curves;
  await page.wait(300);
  assert.equal(page.say.curves, count);
  assert.equal(page.say.timelines, 0);
  assert.equal(page.say.requests.length, 1);
});

test("FW2 an old match and its absent timeline are left alone", async (t) => {
  const page = await open(t, { endpoints: true, minutes: 360, base: baseOf("finished", FULL) });
  await page.say.getEvents();
  await page.wait(300);
  assert.equal(page.say.requests.length, 1);
  assert.deepEqual(page.say.reread, []);
});

test("FW2 statistics arrive before a late goal on an open page with no event feed", async (t) => {
  const page = await open(t, { endpoints: true, base: baseOf("finished", FULL), shown: baseOf("finished") });
  await page.wait(20);
  assert.equal((await page.say.getEvents()).code, "NOT_COLLECTED");
  // Even the first refresh past the edge's cache can still be early.
  await page.wait(80);
  assert.equal((await page.say.getEvents()).code, "NOT_COLLECTED");
  page.say.events = true;
  await page.wait(110);
  assert.ok(page.say.requests.some((s) => s >= 100 && s < 210));
  assert.deepEqual((await page.say.getEvents()).data?.events, CORE_GOALS);
  assert.equal(page.mounts(), 1);
});

const pending = baseOf("in_play", { status: "not_started" });

test("the live label waits for both scores before saying the score was collected", async (t) => {
  const page = await open(t, { minutes: 26 });
  assert.equal(page.seen().status, "En direct");
  const home = { ...pending.home, score: 0 };
  await page.tell({ cached: baseOf("in_play", { home }) });
  assert.equal(page.seen().status, "En direct");
  await page.tell({ cached: baseOf("in_play", { home, away: { ...pending.away, score: 0 } }) });
  assert.equal(page.seen().status, "Score collecté");
});

test("a midnight countdown waits until the season confirms the kickoff", async (t) => {
  const base = { ...pending, timeUtc: "2026-12-27T00:00:00Z", date: "2026-12-27" };
  const page = await open(t, { minutes: 265, base });
  assert.equal(page.text("scoreboard-countdown"), null);
  await page.tell({ season: { matches: Array(5).fill(base) } });
  assert.equal(page.text("scoreboard-countdown"), null);
  await page.tell({ season: { matches: Array(4).fill(base) } });
  assert.match(page.text("scoreboard-countdown"), /35/);
});

const abandoned = (statusReason, score = { home: null, away: null }) => feedOf("abandoned", ["score"], {
  statusReason, score, events: [], stats: [], minute: null, period: null,
});

test("an awarded result remains visible until the official summary replaces it", async (t) => {
  const feed = abandoned("awarded", { home: 3, away: 0 });
  const page = await open(t, { minutes: 60, base: pending, feed });
  assert.equal(page.seen().score, "3 – 0");
  assert.equal(page.phoneTitle(), "Un 3–0 Deux");
  await page.tell({ base: baseOf("awarded") });
  await page.wait(17);
  assert.equal(page.seen().score, "2 – 1");
  assert.equal(page.seen().listening, false);
});

for (const reason of ["postponed", "canceled"]) {
  test("an unplayed match stays on context during the " + reason + " handoff", async (t) => {
    const page = await open(t, { minutes: -2, base: pending, feed: abandoned(reason) });
    const before = page.seen();
    assert.equal(before.view, "context");
    assert.equal(page.preview(), false);
    assert.equal(page.block("MatchViewTabs").props.views.length, 3);
    await page.tell({ base: { ...pending, status: reason } });
    await page.wait(17);
    assert.equal(page.seen().listening, false);
    assert.deepEqual(page.seen(), { ...before, listening: false });
  });
}

test("a match interrupted during play does not revert to pre-match context", async (t) => {
  const page = await open(t, { minutes: 60, base: pending, feed: { ...abandoned("abandoned"), minute: 56 } });
  assert.equal(page.seen().view, "overview");
});

test("the scoreboard keeps both club links, formations and named scorer annotations", async (t) => {
  const base = { ...pending, home: { ...pending.home, formation: "4-4-2" } };
  const events = ["own_goal", "penalty_goal", "missed_penalty", "red_card"].map((type, i) => ({
    ...GOAL, type, seq: i + 1, playerName: i === 1 ? null : "Un Joueur",
  }));
  const page = await open(t, { base, feed: feedOf("in_play", [], { events }) });
  const [home, away] = page.teams();
  assert.match(home, /href="\/clubs\/" class="scoreboard-team".*<strong>Un<\/strong>.*scoreboard-formation">4-4-2/);
  assert.match(away, /href="\/clubs\/" class="scoreboard-team scoreboard-away".*<strong>Deux<\/strong>/);
  assert.doesNotMatch(away, /scoreboard-formation/);
  const board = renderToStaticMarkup(page.block("LiveTimeline"));
  const labels = [...board.matchAll(/<strong>([^<]+)<\/strong><span>([^<]+)<\/span>/g)].map(([, name, minute]) => [name, minute]);
  assert.equal(labels.length, 4);
  assert.match(labels[0][1], /^12’ .+/);
  assert.notEqual(labels[1][0], "Un Joueur");
  assert.equal(labels[1][1], "12’");
  assert.match(labels[2][1], /^12’ .+/);
  assert.match(board, /class="sr-only"/);
});

test("the scoreboard and live list keep goals of unknown team neutral", async (t) => {
  const events = [null, "t_a", "t_h"].map((teamId, i) => ({ ...GOAL, teamId, seq: i + 1, minute: 51 + i }));
  const feed = feedOf("in_play", [], { events });
  const page = await open(t, { feed });
  const board = renderToStaticMarkup(page.block("LiveTimeline"));
  assert.deepEqual([...board.matchAll(/<li class="is-([^"]+)"/g)].map(([, side]) => side), ["neutral", "away", "home"]);
  const html = await renderLive(feed);
  assert.deepEqual([...html.matchAll(/data-side="([^"]+)"/g)].map(([, side]) => side).sort(), ["away", "home", "neutral"]);
});

async function renderLive(feed) {
  const { default: MatchLive } = await compile("components/MatchLive.jsx", await given("components/MatchLive.jsx", {
    "../hooks/useMatchSection.js": { __esModule: true, default: () => ({}) },
    "../hooks/useOppositionClub.js": { __esModule: true, default: () => ({}) },
    "../services/forecasts.js": { useMatchWinProbability: () => null, withLive: () => null, probabilityLines: () => null },
    "./UI.jsx": { Card: ({ children }) => children, Empty: () => null },
  }));
  const match = baseOf("in_play", { home: { ...pending.home, formation: "4-4-2" } });
  return renderToStaticMarkup(h(MatchLive, { match, live: feed }));
}

test("live statistics identify the metric before both team values, including cards and formations", async () => {
  const html = await renderLive(feedOf("in_play", [], {
    stats: STATS.map((stats) => ({ ...stats, shotsOnTarget: 2 })),
    events: ["red_card", "yellow_card", "yellow_card"].map((type, i) => ({ ...GOAL, type, seq: i + 1 })),
  }));
  const rows = [...html.matchAll(/<dl\b[^>]*>(.*?)<\/dl>/g)].flatMap(([, dl]) =>
    [...dl.matchAll(/<div\b[^>]*>(.*?)<\/div>/g)].map(([, row]) => row));
  assert.equal(rows.length, 4);
  for (const row of rows)
    assert.deepEqual([...row.matchAll(/<(dt|dd)\b/g)].map(([, tag]) => tag), ["dt", "dd", "dd"]);
  const figures = (row) => [...row.matchAll(/<dd\b[^>]*>(.*?)<\/dd>/g)].map(([, cell]) => cell.replace(/<[^>]+>/g, ""));
  assert.deepEqual(figures(rows[0]), ["22 %", "50 %"]);
  assert.deepEqual(figures(rows[2]), ["21", "0"]);
  assert.deepEqual(figures(rows[3]), ["4-4-2", "—"]);
});

for (const [label, rows] of [
  ["one card", []],
  ["a goal and two shoot-out kicks", CORE_GOALS.map((g, i) => i ? { ...g, period: "penalties" } : g)],
]) {
  test("FW2 recovers every scorer after receiving " + label, async (t) => {
    const page = await open(t, { endpoints: true, base: baseOf("finished", FULL) });
    const card = { event_type: "yellowcard", team_id: "t_h", minute: 1 };
    page.say.events = [card, ...rows];
    await page.say.getEvents();
    await page.wait(120);
    assert.deepEqual((await page.say.getEvents()).data.events[0], card);
    page.say.events = [card, ...CORE_GOALS];
    await page.wait(126);
    assert.deepEqual((await page.say.getEvents()).data.events, page.say.events);
    assert.deepEqual(page.say.timeline?.data.events, page.say.events, "the page gets the same complete list without a second fetch");
    assert.equal(page.say.timelines, 1);
    const count = page.say.requests.length;
    await page.wait(240);
    assert.equal(page.say.requests.length, count);
    assert.ok(count <= 19);
  });
}

test("FW2 a corrected score can change the credited side without changing the number of goals", async (t) => {
  const home = { ...pending.home, score: 1 };
  const page = await open(t, { endpoints: true, base: baseOf("finished", { ...FULL, home }) });
  const pair = CORE_GOALS.slice(0, 2);
  page.say.events = pair;
  await page.say.getEvents();
  await page.wait(20);
  assert.equal(page.say.requests.length, 1);
  await page.tell({ cached: baseOf("finished", { ...FULL, away: { ...pending.away, score: 0 } }) });
  page.say.events = [pair[0], { ...pair[1], is_own_goal: true }];
  await page.wait(110);
  assert.deepEqual(page.say.timeline?.data.events, page.say.events);
  const count = page.say.requests.length;
  await page.wait(180);
  assert.equal(page.say.requests.length, count);
});

test("FW17 a corrected final hides and refreshes the old draw curve independently of the timeline", async (t) => {
  const base = baseOf("finished", { ...FULL, home: { ...pending.home, score: 1 } });
  const page = await open(t, { endpoints: true, base });
  page.say.events = CORE_GOALS.slice(0, 2);
  await page.say.getEvents();
  const old = { status: "finished", points: [{ score: [0, 0] }, { score: [1, 1], draw: 1 }], penalties: [5, 4] };
  await page.tell({ outcome: old, curve: { value: old } });
  await page.wait(30);
  assert.equal(page.probabilities(), old);
  assert.equal(page.say.curves, 0);
  page.say.events = true;
  await page.say.getEvents(true);
  await page.tell({ cached: baseOf("finished", FULL) });
  assert.equal(page.probabilities(), null);
  assert.equal(page.bannerNote(null), null);
  await page.wait(80);
  assert.ok(page.say.curves > 0);
  const corrected = { status: "finished", points: [{ score: [0, 0] }, { score: [2, 1], home: 1 }] };
  await page.tell({ outcome: corrected, curve: { value: corrected } });
  assert.equal(page.probabilities(), corrected);
  const count = page.say.curves;
  await page.wait(240);
  assert.equal(page.say.curves, count);
  assert.equal(page.say.requests.length, 2);
});

test("a reminder cannot download after kickoff, including from an already-open popup", async (t) => {
  const page = openPage(t);
  t.mock.timers.enable({ apis: ["Date"], now: KICKOFF - 2 * MINUTE });
  const downloads = [];
  const { default: MatchAlertButton } = await compile("components/MatchAlertButton.jsx", await given("components/MatchAlertButton.jsx", {
    "../services/match-alerts.js": {
      ...await src("services/match-alerts.js"),
      downloadMatchIcs: (match, options) => downloads.push({ match, ...options }),
    },
  }));
  const trigger = (e) => e.props["aria-expanded"] !== undefined;
  const download = (e) => e.type === "button" && e.props.title;
  const screen = await page.mount(MatchAlertButton, { match: pending });
  await screen.fire(trigger);
  t.mock.timers.tick(2 * MINUTE);
  await screen.fire(download);
  assert.equal(downloads.length, 0);
  for (const hours of [0, 6, 24, 51]) {
    t.mock.timers.setTime(KICKOFF + hours * 60 * MINUTE);
    await screen.render({ match: pending });
    assert.equal(screen.has(trigger), false);
  }
  await screen.render({ match: { ...pending, timeUtc: null, date: "2026-12-30" } });
  if (!screen.has(download)) await screen.fire(trigger);
  await screen.fire(download);
  assert.deepEqual(downloads.map((d) => d.alarms), [[]]);
});

test("a stale missing result offers context, without pre-match predictions or a countdown", async (t) => {
  const base = baseOf("not_started", { home: { id: "t_h", name: "Un" }, away: { id: "t_a", name: "Deux" } });
  const page = await open(t, { minutes: 4 * 24 * 60, base });
  assert.equal(page.seen().status, "Sans résultat");
  assert.equal(page.preview(), false);
});

const resultAt = (revision, home) => feedOf("finished", [], { generation: 1, revision, score: { home, away: 1 } });
for (const [label, fallback, home] of [
  ["missing", { read: async () => null }, 2],
  ["offline", { disabled: true }, 2],
  ["failed", { read: async () => { throw new Error("offline"); } }, 2],
  ["late", { read: () => new Promise(() => {}) }, 2],
  ["older", { read: async () => resultAt(3, 1) }, 2],
  ["cached older", { warm: resultAt(3, 1), read: async () => null }, 2],
  ["corrected", { read: async () => resultAt(5, 3) }, 3],
  ["already withdrawn", { warm: feedOf("in_play", [], { generation: 1, revision: 5 }), read: async () => resultAt(4, 2) }, null],
  ["withdrawn", { read: async () => feedOf("in_play", [], { generation: 1, revision: 5 }) }, null],
]) {
  test("the last feed result at the live cutoff, fallback " + label, async (t) => {
    const page = await open(t, { minutes: 269, feed: resultAt(4, 2), fallback });
    assert.equal(page.seen().score, "2 – 1");
    await page.wait(125);
    const seen = page.seen();
    assert.equal(seen.listening, false);
    if (home == null) assert.notEqual(seen.score, "2 – 1");
    else assert.equal(seen.score, home + " – 1");
  });
}

test("a delayed retry does not extend the provisional score probe", async (t) => {
  let tries = 0;
  const fallback = { read: async () => {
    if (++tries === 1) throw Object.assign(new Error("busy"), { retryable: true, retryAfterMs: 3000 });
    return resultAt(2, 3);
  } };
  const page = await open(t, { minutes: 280, fallback });
  assert.equal(page.say.probing, true);
  await React.act(async () => t.mock.timers.tick(1800));
  assert.deepEqual([tries, page.say.probing], [1, false]);
  await page.wait(2);
  assert.deepEqual([tries, page.seen().score], [2, "3 – 1"]);
});

test("a finished match keeps the shoot-out in its banner when no goal minutes were reported", async (t) => {
  const base = baseOf("finished");
  base.away.score = 2;
  const page = await open(t, { minutes: 24 * 60, base });
  assert.equal(page.bannerNote(null), null);
  assert.match(page.bannerNote([4, 5]), /4–5/);
  await page.tell({ outcome: { penalties: [3, 0] } });
  assert.match(page.bannerNote([4, 5]), /3–0/);
  await page.tell({ outcome: { extraTime: true, penalties: null } });
  assert.doesNotMatch(page.bannerNote([4, 5]), /4–5/);
});

for (const held of [true, false]) for (const corrected of [true, false]) {
  test(`a terminal feed cannot reinstate a ${corrected ? "corrected" : "withdrawn"} shoot-out (events still live: ${held})`, async (t) => {
    const base = baseOf("finished", { penalties: corrected ? [3, 4] : null, extraTime: true });
    const feed = feedOf("finished", held ? ["score"] : ["score", "events", "stats"], {
      penalties: { home: 4, away: 3 }, period: "penalties", stats: [],
      events: held ? [GOAL, { ...GOAL, seq: 2, type: "penalty_goal", period: "penalties" }] : [],
    });
    const page = await open(t, { base, feed });
    const note = page.seen().final ? page.bannerNote([4, 3]) : page.note();
    assert.ok(note, "keep a known decision while the feed still has the events");
    if (corrected) assert.match(note, /3–4/);
    else assert.match(note, /prolongation/i);
    assert.deepEqual(feed.penalties, { home: 4, away: 3 });
  });
}

for (const penalties of [[3, 4], null]) {
  test(`keep the probability series but use the current decision (${penalties})`, async (t) => {
    const base = baseOf("finished", { ...FULL, penalties, extraTime: true });
    const page = await open(t, { minutes: 24 * 60, base });
    const outcome = { points: [{ minute: 120 }], extraTime: true, penalties: [4, 3] };
    await page.tell({ outcome });
    assert.deepEqual(page.probabilities(), { ...outcome, penalties });
    assert.deepEqual(outcome.penalties, [4, 3]);
  });
}

test("a shoot-out in progress stays live, including an equal provisional score", async (t) => {
  const feed = feedOf("in_play", [], { penalties: { home: 2, away: 2 }, period: "penalties" });
  const page = await open(t, { base: baseOf("in_play"), feed });
  assert.match(page.note(), /2–2/);
});
