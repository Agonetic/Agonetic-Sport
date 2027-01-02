import test from "node:test";
import assert from "node:assert/strict";
import {
  defaultI18nContext,
  defaultI18nStub,
  React,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { openPage } from "./support/drive-component.mjs";
import { navMatch } from "../dashboard/frontend/src/services/match-nav.js";

const time = "2030-10-12T16:30:00Z";
const now = Date.parse("2030-10-12T17:00:00Z");
const fixture = (id, fields) =>
  navMatch({
    id: "m_" + id.repeat(6),
    round_name: "1",
    status: "not_started",
    date: time.slice(0, 10),
    time_utc: time,
    home_team: { id: "h" + id, name: "Home " + id },
    away_team: { id: "a" + id, name: "Away " + id },
    ...fields,
  });
const a = fixture("a");
const b = fixture("b");
const shootout = {
  status: "finished",
  score_home: 1,
  score_away: 1,
  score_penalty_home: 4,
  score_penalty_away: 3,
};
const live = {
  match: b.id,
  status: "in_play",
  minute: 30,
  period: "first_half",
  score: { home: 0, away: 1 },
  revision: 1,
};

function links({
  first = a,
  second = b,
  scores = {},
  currentLive,
  current = first,
  renderBanner,
  requested,
  picker = false,
} = {}) {
  const links = {};
  const load = tree({
    react: {
      ...React,
      useState: (first) => React.useState(first === false ? true : first),
    },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "next/navigation": { useSearchParams: () => new URLSearchParams() },
    "next/link": (props) => {
      const key = new URL(props.href, "https://site.test").searchParams
        .get("id")
        .at(-1);
      const content = renderToStaticMarkup(props.children)
        .replace(/<[^>]*>/g, " ")
        .replace(/\s+/g, " ")
        .trim();
      (links[key] ??= {})[props.className] = {
        label: props["aria-label"],
        href: props.href,
        content,
      };
      return null;
    },
    "hooks/FootballContext.jsx": {
      useFootballData: () => ({
        manifest: {},
        statusKnown: true,
        href: (path, params) => path + "?" + new URLSearchParams(params),
      }),
    },
    "hooks/useLiveScores.js": (ids) => {
      requested?.push(...ids);
      return { [a.id]: scores.a, [b.id]: scores.b };
    },
    "components/UI.jsx": {
      ClubCrest: () => null,
      Modal: ({ children }) => children,
    },
    "services/resources.js": {
      useResource: () => ({
        value: {
          matches: [first, second],
          rounds: { [a.id]: first.round, [b.id]: second.round },
        },
      }),
    },
  });
  const Head = load("components/MatchNav.jsx").default;
  const html = renderToStaticMarkup(
    React.createElement(Head, {
      match: { ...current, leagueId: "l_test", season: "2030/2031" },
      currentLive,
      renderBanner,
    }),
  );
  return picker ? html : links;
}

test.beforeEach((t) => t.mock.timers.enable({ apis: ["Date"], now }));

test("the picker skips closed and expired fixtures without calling them played", () => {
  const second = fixture("b", {
    round_name: "2",
    date: "2030-10-15",
    time_utc: "2030-10-15T16:30:00Z",
  });
  const upcoming = defaultI18nContext.td("match.upcomingLower");
  const draw = (first, scores) =>
    links({ first, second, scores, picker: true });
  for (const fields of [
    { date: "2030-10-09", time_utc: "2030-10-09T08:30:00Z" },
    { status: "canceled" },
    { status: "postponed" },
    { status: "abandoned" },
  ]) {
    const html = draw(fixture("a", fields));
    assert.match(html, /data-round="regular:2"[^>]+data-state="next"/);
    assert.doesNotMatch(html, /data-round="regular:1"[^>]+data-state/);
    assert.ok(!html.includes(upcoming));
  }
  const first = fixture("a", {
    date: "2030-10-13",
    time_utc: "2030-10-13T16:30:00Z",
  });
  assert.match(draw(first), /data-round="regular:1"[^>]+data-state="next"/);
  assert.ok(draw(first).includes(upcoming));
  const terminal = draw(a, { a: { ...live, match: a.id, status: "finished" } });
  assert.match(terminal, /data-round="regular:1"[^>]+data-state="played"/);
  assert.match(terminal, /data-round="regular:2"[^>]+data-state="next"/);
  const missing = draw(a, {
    a: { ...live, match: a.id, status: "finished", score: null },
  });
  assert.doesNotMatch(missing, /data-round="regular:1"[^>]+data-state/);
  const award = draw(
    fixture("a", { status: "awarded", score_home: 3, score_away: 0 }),
  );
  assert.match(award, /data-round="regular:1"[^>]+data-state="played"/);
});

test("a provisional final still reaches every link after the calendar labels a missing result", (t) => {
  const requested = [];
  t.mock.timers.setTime(Date.parse(time) + 56 * 3600_000);
  const final = { ...live, status: "finished", score: { home: 2, away: 1 } };
  const scores = { b: final };
  const { tile, row, step } = links({ scores, requested }).b;
  for (const link of [tile, row, step]) assert.match(link.label, /2–1/);
  assert.ok(requested.includes(b.id));
  assert.match(links({ currentLive: { ...final, match: a.id } }).a.tile.label, /2–1/);
  assert.match(links({ second: fixture("b", shootout), scores }).b.tile.label, /1–1/);
  const missing = defaultI18nContext.t("calendar.withoutResult");
  assert.ok(links().b.row.content.includes(missing));
  assert.ok(links({ scores: { b: live } }).b.row.content.includes(missing));
  requested.length = 0;
  t.mock.timers.setTime(Date.parse(time) + 75 * 3600_000);
  assert.ok(links({ scores, requested }).b.row.content.includes(missing));
  assert.deepEqual(requested, []);
});

test("a late season response after sleep asks for provisional results in the fallback window", async (t) => {
  let value, requested;
  const page = openPage(t);
  const Head = tree({
    "next/navigation": { useSearchParams: () => new URLSearchParams() },
    "hooks/FootballContext.jsx": { useFootballData: () => ({ statusKnown: true, href: () => "/match" }) },
    "hooks/useLiveScores.js": (ids) => { requested = ids; return {}; },
    "services/resources.js": { useResource: () => ({ value, loading: !value }) },
    "i18n/I18nProvider.jsx": defaultI18nStub,
  })("components/MatchNav.jsx").default;
  const settled = fixture("a", shootout);
  const props = { match: { ...settled, leagueId: "l_test", season: "2030/2031" } };
  const kickoff = Date.parse(time);
  t.mock.timers.setTime(kickoff - 3600_000);
  const head = await page.mount(Head, props);
  assert.deepEqual(requested, []);
  t.mock.timers.setTime(kickoff + 5 * 3600_000);
  value = { matches: [settled, b], rounds: { [a.id]: settled.round, [b.id]: b.round } };
  await head.render(props);
  assert.deepEqual(requested, [b.id]);
});

test("a shoot-out stays separate from the goals through settlement and corrections", () => {
  const scores = {
    b: {
      ...live,
      status: "finished",
      score: { home: 1, away: 1 },
      penalties: { home: 4, away: 3 },
    },
  };
  const settled = fixture("b", shootout);
  for (const second of [settled, b]) {
    const { tile, row, step } = links({ second, scores }).b;
    assert.match(tile.content, /1 \(4\).*1 \(3\)/);
    assert.match(row.content, /1 – 1.*4–3/);
    for (const link of [tile, row, step]) assert.match(link.label, /1–1.*4–3/);
  }
  const corrected = fixture("b", { ...shootout, score_penalty_home: 0 });
  assert.match(links({ second: corrected, scores }).b.tile.label, /1–1.*0–3/);
  const partial = fixture("b", { ...shootout, score_penalty_home: null });
  assert.doesNotMatch(
    links({ second: partial, scores }).b.tile.label,
    /4–3|0–3/,
  );
});

test("in-play goals known by the fixture reach every link before the feed arrives", () => {
  const second = fixture("b", {
    status: "in_play",
    score_home: 1,
    score_away: 0,
  });
  const { tile, row, step } = links({ second }).b;
  for (const link of [tile, row, step]) assert.match(link.label, /1–0/);
  assert.match(row.content, /1 – 0/);
});

test("a live neighbour has the same result link and description on its arrow and tile", () => {
  const { step, tile } = links({ scores: { b: live } }).b;
  assert.match(tile.label, /0–1/);
  assert.ok(step.label.endsWith(tile.label));
  assert.equal(step.href, tile.href);
});

test("a settled unscored award is announced as awarded, a scored one keeps its score", () => {
  const award = { status: "awarded", time_utc: null };
  const { row, tile } = links({ second: fixture("b", award) }).b;
  const label = defaultI18nContext.t("calendar.awarded");
  assert.ok(row.content.includes(label));
  assert.ok(tile.label.includes(label));
  assert.match(
    links({ second: fixture("b", { ...award, score_home: 3, score_away: 0 }) })
      .b.row.content,
    /3 – 0/,
  );
});

test("after the live window only the current match feed or a terminal entry can supply a score", () => {
  const first = fixture("a", { time_utc: "2030-10-12T10:00:00Z" });
  const batch = { ...live, match: a.id };
  const current = (entry, currentLive) =>
    links({ first, scores: { a: entry }, currentLive }).a;
  assert.doesNotMatch(current(batch).tile.label, /0–1/);
  assert.match(current(null, batch).row.label, /0–1/);
  assert.match(current({ ...batch, status: "finished" }).tile.label, /0–1/);
});

test("the current full-time result replaces a cached shoot-out including a withdrawn pair", () => {
  const first = fixture("a", shootout);
  const correction = { ...first, penalties: [0, 3] };
  assert.match(links({ first, current: correction }).a.row.label, /1–1.*0–3/);
  const withdrawn = { ...first, penalties: null };
  assert.doesNotMatch(links({ first, current: withdrawn }).a.row.label, /4–3/);
});

test("the strip prefers detail on ties and only compares generations known to both feeds", () => {
  const currentLive = { ...live, match: a.id, generation: 2, revision: 5, score: { home: 3, away: 1 } };
  const score = (generation, revision) => links({
    currentLive,
    scores: { a: { ...live, match: a.id, generation, revision } },
  }).a.tile.label;
  assert.match(score(2, 5), /3–1/);
  assert.match(score(1, 8), /3–1/);
  assert.match(score(3, 0), /0–1/);
  assert.match(score(undefined, 6), /0–1/);
  assert.match(score(NaN, 4), /3–1/);
});

test("a stale batch cannot supersede a provisional final after cutoff", () => {
  const first = fixture("a", { time_utc: "2030-10-12T10:00:00Z" });
  const final = {
    ...live,
    match: first.id,
    status: "finished",
    score: { home: 3, away: 1 },
  };
  const scores = { a: { ...live, match: first.id, revision: 2 } };
  assert.match(
    links({ first, scores, currentLive: final }).a.tile.label,
    /3–1/,
  );
});

test("a summary without shoot-out fields only reuses penalties for an unchanged result", () => {
  const first = fixture("a", shootout);
  const current = fixture("a", {
    status: "finished",
    score_home: 1,
    score_away: 1,
  });
  assert.match(links({ first, current }).a.tile.label, /1–1.*4–3/);
  const changed = { ...current, home: { ...current.home, score: 2 } };
  delete changed.penalties;
  const label = links({ first, current: changed }).a.tile.label;
  assert.match(label, /2–1/);
  assert.doesNotMatch(label, /4–3/);
});

test("when the detail has no kickoff, the current fixture sets the batch window", () => {
  const current = { ...a, timeUtc: null };
  const scores = { a: { ...live, match: a.id } };
  assert.match(links({ current, scores }).a.tile.label, /0–1/);
});

const noShots = {
  status: "finished",
  score_home: 0,
  score_away: 0,
  xg_home: 0,
  xg_away: 0,
  outcome: [0, 1, 0],
};

test("the strip shows both measured zeroes in a season fixture without promoting placeholders", () => {
  const readings = (change) =>
    links({ second: fixture("b", { ...noShots, ...change }) }).b.tile.content.match(/[\d,.]+ xG/g) || [];
  assert.deepEqual(readings({ outcome: undefined }), []);
  assert.deepEqual(readings({ xg_away: null }), []);
  assert.deepEqual(readings({ xg_home: 1.25 }), ["1,25 xG", "0,00 xG"]);
  assert.deepEqual(readings({}), ["0,00 xG", "0,00 xG"]);
});

test("the active match uses the summary's own evidence for its xG correction", () => {
  const first = fixture("a", { ...noShots, outcome: undefined, xg_home: 1.25 });
  const measured = fixture("a", noShots);
  const tile = (old, current) => links({ first: old, current }).a.tile.content;
  assert.doesNotMatch(tile(measured, { ...measured, outcome: undefined }), /xG/);
  assert.doesNotMatch(tile(first, { ...measured, away: { id: first.away.id } }), /xG/);
  assert.match(tile(measured, { ...measured, home: {}, away: {}, outcome: undefined }), /0,00 xG/);
  assert.match(tile(first, { ...first, home: { id: first.home.id } }), /1,25 xG/);
  assert.doesNotMatch(tile(first, { ...measured, home: { ...measured.home, score: null } }), /xG/);
  assert.deepEqual(tile(first, measured).match(/[\d,.]+ xG/g), ["0,00 xG", "0,00 xG"]);
});

test("the banner gets the verified shoot-out for the same final even without a goal timeline", () => {
  const first = fixture("a", { ...shootout, score_penalty_home: 0 });
  const result = (current, row = first) => {
    let banner;
    links({ first: row, current, renderBanner: (_, pair) => { banner = pair; return null; } });
    return banner;
  };
  const summary = { ...first };
  delete summary.penalties;
  assert.deepEqual(result(summary), [0, 3]);
  assert.deepEqual(result({ ...summary, penalties: [5, 6] }), [5, 6]);
  assert.equal(result({ ...summary, penalties: null }), null);
  assert.equal(result({ ...summary, away: { ...summary.away, score: 2 } }), null);
  assert.equal(result({ ...summary, home: { ...summary.home, id: "another" } }), null);
  assert.equal(result({ ...summary, status: "in_play" }), null);
  assert.equal(result(summary, { ...first, status: "in_play" }), null, "an ongoing shoot-out is not a final score");
  assert.equal(result(summary, { ...first, penalties: [2, 2] }), null, "a level shoot-out has no winner");
  const secondLeg = fixture("a", { ...shootout, score_home: 2 });
  assert.deepEqual(result({ ...secondLeg, penalties: undefined }, secondLeg), [4, 3]);
  const final = links({ first: { ...first, status: "in_play" }, current: summary });
  assert.doesNotMatch(final.a.row.label, /0–3/);
});
