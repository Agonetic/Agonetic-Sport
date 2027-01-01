// docs/audits/2026-12-26/FAILURE_MODES_CLUB_PROFILE.md, CP-1 to CP-9: a club's page holds in its HTML the club's place in
// its league, its tabs and its profile among the clubs of its level. On main they stayed grey until the page's code, then
// its league's matches and Europe's clubs, had arrived.
import test from "node:test";
import assert from "node:assert/strict";
import {
  defaultI18nStub,
  defaultI18nContext,
  React,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import * as staticRender from "../dashboard/frontend/src/hooks/useStaticRender.js";
import { summarizeEuropeMatches } from "../dashboard/shared/europe-pool.js";
import { slimBootstrapManifest } from "../dashboard/frontend/src/services/bootstrap-manifest.js";

const NOW = Date.parse("2027-10-06T12:00:00Z");
const HOUR = 3600_000;
const SEASON = "2027/2028";
const CLUB = "t_aaaaa1";
const LEAGUE = { id: "l_3FJFUl", name: "Ligue 1", country: "FRA" };
const CUP = { id: "l_0bfbkO", name: "Champions League", country: "UEFA" };
const NAMES = Object.fromEntries(
  Array.from("123456", (n) => [`t_aaaaa${n}`, `Club ${n}`]),
);
const IDS = Object.keys(NAMES);
const [, B, C] = IDS;
const FOREIGN = "t_bbbbb1";
const MANIFEST = {
  storage: "aws-relational",
  publicationVersion: "42",
  defaultSeason: SEASON,
  seasons: [{ id: SEASON, chunks: [] }],
  competitions: [],
  clubCountries: { [CLUB]: "FRA", [B]: "FRA" },
  capabilities: { compactReads: { club: true, clubs: true, league: true } },
};

const match = (n, home, away, hs, as, day, league = LEAGUE) => ({
  id: `m_${String(n).padStart(6, "a")}`,
  season: SEASON,
  leagueId: league.id,
  league: league.name,
  country: league.country,
  date: day,
  timeUtc: `${day}T19:00:00Z`,
  status: "finished",
  home: { id: home, name: NAMES[home] || home, imageUrl: null, score: hs },
  away: { id: away, name: NAMES[away] || away, imageUrl: null, score: as },
  coverage: { teamStatsReliable: true },
  stats: [
    { key: "expected_goals", home: 0.4 + hs * 0.7, away: 0.3 + as * 0.6 },
    { key: "total_shots", home: 9 + hs * 2, away: 7 + as },
    { key: "BallPossesion", home: 50 + hs * 3, away: 50 - hs * 3 },
    { key: "duel_won", home: 40 + n, away: 45 },
  ],
});
// Everyone plays everyone once; the club wins all but one.
const PLAYED = IDS.flatMap((home, i) =>
  IDS.slice(i + 1).map((away, j) =>
    match(
      `${i}${j}`,
      home,
      away,
      i === 0 ? 2 : (i + j) % 3,
      i === 0 && j === 3 ? 3 : (i * j) % 2,
      `2027-08-${10 + i * 5 + j}`,
    ),
  ),
);
const EUROPEAN = match("90", CLUB, FOREIGN, 1, 0, "2027-09-17", CUP);
const fixture = (m, status = "finished") => ({
  id: m.id,
  date: m.date,
  time_utc: m.timeUtc,
  status,
  home_team: { id: m.home.id, name: m.home.name },
  away_team: { id: m.away.id, name: m.away.name },
  league: { id: m.leagueId, name: m.league },
  score_home: status === "finished" ? m.home.score : null,
  score_away: status === "finished" ? m.away.score : null,
});
const clubRead = () => {
  const matches = [...PLAYED, EUROPEAN].filter((m) =>
    [m.home.id, m.away.id].includes(CLUB),
  );
  return {
    data: {
      meta: { currentSeason: SEASON, actor: { kind: "club", id: CLUB } },
      competitions: [LEAGUE, CUP],
      teams: IDS.map((id) => ({ id, name: NAMES[id], country: "FRA" })),
      matches,
      fixtures: [
        ...matches.map((m) => fixture(m)),
        // A match of the league, then one against a club of another.
        fixture(match("80", CLUB, B, 0, 0, "2027-10-08"), "not_started"),
        fixture(
          match("81", FOREIGN, CLUB, 0, 0, "2027-10-12", CUP),
          "not_started",
        ),
      ],
      appearances: [],
    },
    meta: { generation: "42" },
    pagination: { page: 1, pages: 1, limit: 100, total: 6, generation: "42" },
  };
};
const level = (id, i) => 1700 - 40 * i;
const europe = ({ clubs = IDS, women } = {}) => ({
  data: {
    ...summarizeEuropeMatches({
      season: SEASON,
      builtAt: "2027-10-06T03:00:00Z",
      leagues: [LEAGUE],
      uefa: [CUP],
      clubs: clubs.map((id, i) => ({
        id,
        name: NAMES[id],
        imageUrl: null,
        country: "FRA",
        leagueId: LEAGUE.id,
        level: level(id, i),
        uefaCoefficient: null,
      })),
      levels: Object.fromEntries([...IDS, FOREIGN].map((id, i) => [id, level(id, i)])),
      matches: [...PLAYED, EUROPEAN],
    }),
    ...(women && { women }),
  },
});
/** The league's official table: `taken` points off the club. */
const table = (taken = 0) => ({
  source: "SportScore",
  tables: [
    {
      rows: IDS.map((id) => {
        const r = { id, wins: 0, draws: 0, losses: 0, played: 5 };
        for (const m of PLAYED)
          for (const [us, them] of [
            [m.home, m.away],
            [m.away, m.home],
          ])
            if (us.id === id)
              r[us.score > them.score ? "wins" : us.score < them.score ? "losses" : "draws"]++;
        return { ...r, points: 3 * r.wins + r.draws - (id === CLUB ? taken : 0) };
      }),
    },
  ],
});
const page = (name, rows) => ({
  data: { [name]: rows },
  meta: { generation: "42" },
  pagination: { page: 1, pages: 1, limit: 100, total: rows.length, generation: "42" },
});
/** The API. `over`: another answer for the addresses that hold a text; a function is called, null refuses. */
const answers = (over = {}) => async (url) => {
  const { pathname, search } = new URL(url, "https://api.test");
  for (const [part, answer] of Object.entries(over))
    if (pathname.startsWith(part)) {
      if (answer === null) throw new Error("HTTP 503");
      return typeof answer === "function" ? answer() : answer;
    }
  if (pathname === "/api/dashboard/manifest") return MANIFEST;
  if (pathname === "/api/read/club") return clubRead();
  if (pathname === "/api/rankings/power")
    return { rows: [{ teamId: CLUB, score: 84.3, elo: 842.6, rank: 9 }] };
  if (pathname === "/api/clubs/europe/summary") return europe();
  if (pathname === "/api/standings") return table();
  if (pathname === "/api/read/clubs")
    return page("clubs", IDS.map((id) => ({ id, name: NAMES[id] })));
  if (pathname === "/api/read/league") return page("matches", PLAYED);
  if (pathname === "/api/fixtures/season")
    return {
      data: {
        matches: [
          ...PLAYED.map((m) => fixture(m)),
          // Two other clubs of the league, tonight.
          fixture(match("70", B, C, 0, 0, "2027-10-06"), "not_started"),
        ],
      },
    };
  throw new Error(`Unexpected ${pathname}${search}`);
};
/** The same, its answers kept from an earlier page: all but those a test refuses or holds back. */
const api = (over = {}) => {
  const read = answers(over);
  read.kept = async (url) => {
    const [, answer] = Object.entries(over).find(([part]) => url.startsWith(part)) || [];
    return answer === null || typeof answer === "function" ? undefined : read(url);
  };
  return read;
};

/** The site's sources with the club's page open on `bootstrap`; `time` replaces a part of useStaticRender.js. */
function site(bootstrap, { time = {}, football = {} } = {}) {
  const data = bootstrap && Object.values(bootstrap.resources).find((value) => value?.matches);
  const f = {
    manifest: MANIFEST,
    season: SEASON,
    data,
    loading: false,
    compactMode: true,
    entityId: CLUB,
    href: (path) => path,
    ...football,
  };
  const load = tree({
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/FootballContext.jsx": { useFootball: () => f, useFootballData: () => f },
    "services/resource-bootstrap.js": { useResourceBootstrap: () => bootstrap },
    "hooks/useStaticRender.js": { ...staticRender, ...time },
    "components/ApiImage.jsx": { __esModule: true, default: () => null },
    "hooks/ResearchContext.jsx": {
      useResearch: () => ({ ready: false, isFavorite: () => false }),
    },
  });
  load.football = f;
  return load;
}
const { clubFirstReader } = site(null)("server/club-first.js");
const { prepareEntityBootstrap } = site(null)("server/entity-bootstrap.js");
const made = (over, options = {}) =>
  prepareEntityBootstrap("club", new URLSearchParams({ id: CLUB }), api(over), NOW, {
    timeoutMs: 1800,
    clubFirstReader,
    ...options,
  });
const FIRST = `club-first:${SEASON}:${CLUB}`;
const draw = (load) =>
  renderToStaticMarkup(
    React.createElement(load("components/ClubScoutProfile.jsx").default, { clubId: CLUB }),
  );
/** What the page's HTML says once its code runs: without what only waits for it (IfOld.jsx). */
const settled = (bootstrap, options) =>
  site(bootstrap, { time: { useHydrated: () => true }, ...options });
const rank = (html) =>
  html.match(/<dt>Ligue 1<\/dt><dd>(.*?)<\/dd>/)?.[1].replace(/<div class="if-old.*?<\/div><\/div>|<[^>]*>/g, "");
const later = (bootstrap, ms) => ({
  ...bootstrap,
  resourceUntil: Object.fromEntries(
    Object.keys(bootstrap.resourceUntil).map((key) => [key, Date.now() + ms]),
  ),
});

/** The same page once every read has come: the dossier and Europe's clubs, in memory. */
async function read(t, bootstrap, over, detail = false) {
  const load = settled(bootstrap);
  const answer = api(over);
  const { fetch } = globalThis;
  t.after(() => (globalThis.fetch = fetch));
  globalThis.fetch = async (url) => Response.json(await answer(url));
  const scout = load("services/club-scout.js");
  const publication = scout.publicationOf(load.football);
  scout.startClubDossier(CLUB, load.football, { detail });
  await Promise.all([
    scout.leagueCohort(LEAGUE, publication).promise,
    scout.referentialLoad([LEAGUE], publication).promise,
  ]);
  // Europe's clubs and the dossier end with them.
  await new Promise((resolve) => setTimeout(resolve, 60));
  return load;
}

test("CP-1, CP-2: the HTML holds the place, the tabs and the profile, as the page ends on them", async (t) => {
  for (const over of [{}, { "/api/standings": table(9) }]) {
    const bootstrap = later(await made(over), HOUR);
    const html = draw(site(bootstrap));
    assert.match(html, /role="tablist"/);
    assert.match(html, /id="club-profile-panel"/);
    const first = draw(settled(bootstrap));
    // The page without what the server brought, once it has read the league and Europe.
    const bare = { ...bootstrap, resources: { ...bootstrap.resources, [FIRST]: undefined } };
    const end = draw(await read(t, bare, over));
    assert.match(end, /Europe · niveau comparable|comparable/);
    assert.doesNotMatch(end, /skeleton-line/);
    // The place of a dated figure is a span of its own in the first drawing.
    const plain = (text) => text.replace(/<\/?span>/g, "");
    assert.equal(plain(first), plain(end));
    assert.equal(rank(first), over["/api/standings"] ? "4e" : "1er");
  }
});

test("CP-3: a late or refused read gives today's page, in time", async () => {
  for (const path of [
    "/api/read/league",
    "/api/read/clubs",
    "/api/standings",
    "/api/clubs/europe/summary",
    "/api/fixtures/season",
  ])
    for (const answer of [null, () => new Promise(() => {})]) {
      const start = performance.now();
      const bootstrap = await made({ [path]: answer });
      assert.ok(performance.now() - start < 1600, path);
      assert.equal(bootstrap.resources[FIRST], undefined, path);
      const html = draw(site(later(bootstrap, HOUR)));
      assert.match(html, /team-skeleton-tabs/);
      assert.match(html, /4-0-1|5-0-1/);
      assert.equal(rank(html), "");
    }
});

test("CP-4: the page's own deadline comes first", async () => {
  const slow = () => new Promise((resolve) => setTimeout(resolve, 250, clubRead()));
  const bootstrap = await made(
    { "/api/read/club": slow, "/api/standings": () => new Promise(() => {}) },
    { timeoutMs: 500 },
  );
  assert.equal(bootstrap?.entityReady.id, CLUB);
  assert.equal(bootstrap.resources[FIRST], undefined);
});

test("CP-5: any match of the league ends the time the place may be shown", async () => {
  const { resourceUntil } = await made();
  // Tonight's match is between two others; the club's own is in two days.
  assert.equal(resourceUntil[FIRST] - NOW, 7 * HOUR + 105 * 60_000);
  assert.equal(resourceUntil[`club-figures:${CLUB}`] - NOW, 24 * HOUR);
  const quiet = await made({
    "/api/fixtures/season": { data: { matches: PLAYED.map((m) => fixture(m)) } },
  });
  assert.equal(quiet.resourceUntil[FIRST] - NOW, 12 * HOUR);

  // Before the code: a script puts the grey places back, for the place and the profile alone.
  const html = draw(site(later(quiet, HOUR)));
  for (const name of ["rank", "profile"])
    assert.match(html, new RegExp(`Date.now\\(\\)&gt;|Date.now\\(\\)>\\d+\\)[^<]*<style>.if-old-${name}\\{`));
  // Once it runs: the place and the profile wait for the reads, the club's own figures stay.
  const old = { ...quiet, resourceUntil: { ...later(quiet, HOUR).resourceUntil, [FIRST]: Date.now() - 1 } };
  const after = draw(settled(old));
  assert.equal(rank(after), "");
  assert.match(after, /role="tablist"/);
  assert.match(after, /4-0-1|5-0-1/);
  assert.match(after, /club-skeleton-disc/);
});

test("CP-6: an address that asks for another tab, or the values, keeps the grey places", async () => {
  const html = draw(site(later(await made(), HOUR)));
  assert.match(html, /if\(\/\[\?&]clubView=\/.test\(location.search\)\)[^<]*<style>.if-old-tabs\{/);
  assert.match(html, /if\(location.hash\[1\]\|\|\/\[\?&]clubView=/);
});

test("CP-7: Europe's clubs read before the league, for a club that is not one of them", async () => {
  const bootstrap = later(await made({ "/api/clubs/europe/summary": europe({ clubs: IDS.slice(1) }) }), HOUR);
  const load = settled(bootstrap);
  const { fetch } = globalThis;
  globalThis.fetch = async (url) =>
    /europe\/summary/.test(url)
      ? Response.json(europe({ clubs: IDS.slice(1) }))
      : new Promise(() => {});
  try {
    load("services/club-scout.js").startClubDossier(CLUB, load.football, { detail: false });
    await new Promise((resolve) => setTimeout(resolve, 60));
    assert.equal(rank(draw(load)), "1er");
  } finally {
    globalThis.fetch = fetch;
  }
});

test("CP-8: a women's club opens on its own league", async (t) => {
  const over = { "/api/clubs/europe/summary": europe({ clubs: IDS.slice(1), women: [CLUB] }) };
  const bootstrap = later(await made(over), HOUR);
  assert.equal(bootstrap.resources[FIRST].apart, true);
  assert.equal(bootstrap.resources[FIRST].label, "Ligue 1");
  const plain = (text) => text.replace(/<\/?span>/g, "");
  const bare = { ...bootstrap, resources: { ...bootstrap.resources, [FIRST]: undefined } };
  assert.equal(plain(draw(settled(bootstrap))), plain(draw(await read(t, bare, over))));
});

test("CP-9: another season than the page's, and another club's read, bring nothing of it", async () => {
  const bootstrap = later(await made(), HOUR);
  for (const football of [
    { season: "2026/2027" },
    { data: { ...clubRead().data, matches: PLAYED } },
  ])
    assert.doesNotMatch(draw(settled(bootstrap, { football })), /role="tablist"/);
});

test("CP-10: the page is not sent the country of every club, and does not ask for it", async () => {
  const bootstrap = await made();
  assert.deepEqual(bootstrap.resources.manifest.clubCountries, {});
  const { slimManifestLacks } = await import("../dashboard/frontend/src/services/bootstrap-manifest.js");
  const slim = slimBootstrapManifest(MANIFEST, { activeSeason: SEASON });
  assert.equal(slimManifestLacks(slim, { season: SEASON, clubs: true }), true);
  assert.equal(slimManifestLacks(slim, { season: SEASON, clubs: false }), false);
});

const BESIDE = /read\/(league|clubs)|europe\/summary|standings|fixtures/;
/** The API with nothing kept, or all: the reads beside the page's own end when `free` is called. */
/** An API that hangs until `free`; `kept`: how long ago what the server kept was read, false when it kept nothing. */
function slowApi(kept, over) {
  const answer = answers(over);
  let free;
  const freed = new Promise((resolve) => (free = resolve));
  const ended = [];
  const read = async (url) => {
    if (BESIDE.test(url)) {
      await freed;
      ended.push(url);
    }
    return answer(url);
  };
  read.kept = async (url, maxAge) =>
    kept !== false && kept <= maxAge * 1000 ? { body: await answer(url), at: NOW - kept } : undefined;
  return { read, free, ended };
}
/** What `work` gives within `ms` of a clock that the test moves; undefined when it still waits. */
async function within(t, ms, work) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let given;
  work().then((value) => (given = value));
  for (let at = 0; at <= ms && given === undefined; at++) {
    for (let i = 0; i < 5; i++) await new Promise((resolve) => setImmediate(resolve));
    t.mock.timers.tick(1);
  }
  t.mock.timers.reset();
  return given;
}
const visit = (read) =>
  prepareEntityBootstrap("club", new URLSearchParams({ id: CLUB }), read, NOW, {
    timeoutMs: 1800,
    clubFirstReader,
  });

test("a computed current table cannot restore docked points in the first view alone", async () => {
  const computed = { ...table(), source: "Vega" };
  const read = answers({ "/api/standings": computed });
  read.kept = async (url) => url.startsWith("/api/standings") ? { body: table(9), at: NOW - 60_000 } : undefined;
  const page = await visit(read);
  assert.equal(page.entityReady.seo.points, 3);
  assert.equal(page.resources[FIRST].self.record.points, 3);
  assert.equal(page.resources[FIRST].self.position, 4);
  const unknown = await visit(answers({ "/api/standings": computed }));
  assert.equal(unknown.entityReady.seo.points, null);
  assert.equal(unknown.resources[FIRST], undefined);
});

test("CP-16: a visitor waits for what nobody has read, 1.2 s at most, and a later read ends behind the page", async (t) => {
  const soon = slowApi(false);
  const first = within(t, 1000, () => visit(soon.read));
  setImmediate(soon.free);
  assert.equal((await first)?.resources[FIRST]?.self.record.matches, 5);

  const { read, free, ended } = slowApi(false);
  assert.equal(await within(t, 1100, () => visit(read)), undefined);
  const bootstrap = await within(t, 1300, () => visit(read));
  assert.equal(bootstrap?.entityReady.id, CLUB);
  assert.equal(bootstrap.resources[FIRST], undefined);
  assert.deepEqual(ended, []);
  free();
  await new Promise((resolve) => setTimeout(resolve, 60));
  assert.ok(ended.some((url) => /summary/.test(url)) && ended.some((url) => /league/.test(url)));
});

test("CP-17: what is kept is used at once, however late the API", async (t) => {
  const bootstrap = await within(t, 50, () => visit(slowApi(0).read));
  assert.equal(bootstrap?.resources[FIRST]?.self.record.matches, 5);
});

test("CP-20: what is kept is good until a match of the league can have changed it, six hours at most", async (t) => {
  const played = (time_utc) => ({
    "/api/fixtures/season": {
      data: { matches: [...PLAYED.map((m) => fixture(m)), { ...fixture(match("71", B, C, 1, 0, "2027-10-06")), time_utc }] },
    },
  });
  const first = async (kept, over) => {
    const { read, free } = slowApi(kept, over);
    const bootstrap = await within(t, 50, () => visit(read));
    // Two makings that ask for the same address at the same time share the answer.
    free();
    await new Promise((resolve) => setTimeout(resolve, 20));
    return bootstrap ?? {};
  };
  const quiet = await first(5 * HOUR);
  assert.equal(quiet.resources?.[FIRST]?.self.record.matches, 5);
  // Shown until the league's next match ends, twelve hours after it was read at most.
  assert.equal(quiet.resourceUntil[FIRST] - NOW, 7 * HOUR);
  assert.equal((await first(7 * HOUR)).resources?.[FIRST], undefined);
  // Kicked off six hours ago: over and counted for two hours. An answer read before that lacks it.
  const lunch = played("2027-10-06T06:00:00Z");
  assert.ok((await first(1.5 * HOUR, lunch)).resources?.[FIRST]);
  assert.equal((await first(3 * HOUR, lunch)).resources?.[FIRST], undefined);
  // It may have just ended: an hour, as before.
  const justOver = played("2027-10-06T10:00:00Z");
  assert.ok((await first(0.9 * HOUR, justOver)).resources?.[FIRST]);
  assert.equal((await first(1.1 * HOUR, justOver)).resources?.[FIRST], undefined);
});

test("CP-18: only a page made again by the same publication of the site prefers the API to what is kept", async (t) => {
  const { madeBefore } = site(null)("server/page-read.js");
  const held = new Set();
  const keep = (read, key) => async () => {
    const name = JSON.stringify(key);
    if (!held.has(name)) await read();
    held.add(name);
  };
  const before = (page, on = "dpl_1") => madeBefore(page, { site: on, keep });
  assert.equal(await before("club:fr:a:"), false);
  assert.equal(await before("club:fr:a:"), true);
  assert.equal(await before("club:en:a:"), false);
  assert.equal(await before("club:fr:a:", "dpl_2"), false);
  for (const [page, on] of [["", "dpl_1"], ["club:fr:a:", ""]])
    for (let i = 0; i < 2; i++) assert.equal(await before(page, on), false);

  const { read, free } = slowApi(false);
  const asked = { id: CLUB, season: SEASON, manifest: MANIFEST, data: clubRead().data, now: NOW };
  const work = clubFirstReader(read, SEASON)({ ...asked, again: true });
  setTimeout(free, 400);
  assert.equal((await work)?.value.self.record.matches, 5);
});

test("CP-19: a league read before the club's last match gives no place", async () => {
  const last = PLAYED.filter((m) => [m.home.id, m.away.id].includes(CLUB)).at(-1);
  const bootstrap = await made({
    "/api/read/league": page("matches", PLAYED.filter((m) => m !== last)),
  });
  assert.equal(bootstrap.resources[FIRST], undefined);
});

test("the first and settled pickers name the full European pool when Elo is missing", async (t) => {
  const summary = europe({ clubs: IDS.slice(1) });
  delete summary.data.levels[CLUB];
  const over = { "/api/clubs/europe/summary": summary };
  const bootstrap = later(await made(over), HOUR);
  assert.equal(bootstrap.resources[FIRST].label, "Top 7 Europe + UEFA");
  const bare = { ...bootstrap, resources: { ...bootstrap.resources, [FIRST]: undefined } };
  for (const load of [settled(bootstrap), await read(t, bare, over)]) {
    const html = draw(load);
    assert.ok(html.includes(defaultI18nContext.td("club.ref.allClubs")));
    assert.ok(!html.includes(defaultI18nContext.td("club.ref.comparableLevel")));
  }
});

for (const empty of [true, false]) {
  test(`no comparable Elo peers uses the available group, empty pool=${empty}`, async (t) => {
    const summary = europe({ clubs: empty ? [] : IDS });
    for (const entry of summary.data.clubs) {
      if (entry.id !== CLUB) {
        entry.level = null;
        delete summary.data.levels[entry.id];
      }
    }
    const over = { "/api/clubs/europe/summary": summary };
    const bootstrap = later(await made(over), HOUR);
    const first = bootstrap.resources[FIRST];
    assert.equal(first.label, empty ? LEAGUE.name : "Top 7 Europe + UEFA");
    assert.equal(first.phases.length, IDS.length);
    const bare = { ...bootstrap, resources: { ...bootstrap.resources, [FIRST]: undefined } };
    for (const load of [settled(bootstrap), await read(t, bare, over)]) {
      const html = draw(load);
      assert.equal(html.includes(defaultI18nContext.td("club.ref.allClubs")), !empty);
      assert.ok(!html.includes(defaultI18nContext.td("club.ref.comparableLevel")));
    }
  });
}

for (const detail of [false, true]) {
  test(`a missing league debut keeps the local loss without a rank, detail=${detail}`, async (t) => {
    const loss = match("30", CLUB, B, 0, 3, "2027-08-08");
    const peers = [match("31", IDS[2], IDS[3], 1, 0, "2027-08-08"),
      match("32", IDS[4], IDS[5], 2, 1, "2027-08-08")];
    const own = clubRead();
    own.data.matches = [loss];
    own.data.fixtures = [fixture(loss)];
    own.pagination.total = 1;
    for (const complete of [true, false]) {
      const over = {
        "/api/read/clubs": page("clubs", IDS.map((id) => ({ id, name: NAMES[id] }))),
        "/api/read/club": own,
        "/api/read/league": page("matches", complete ? [...peers, loss] : peers),
      };
      const bootstrap = later(await made(over), HOUR);
      const bare = { ...bootstrap, resources: { ...bootstrap.resources, [FIRST]: undefined } };
      const html = draw(await read(t, bare, over, detail));
      assert.match(html, /0-0-1/);
      assert.match(html, /0–3/);
      assert.equal(rank(html), complete ? "6e" : "—");
    }
  });
}

test("different league scorelines invalidate the place without losing the club record or deduction", async (t) => {
  const matches = structuredClone(PLAYED);
  matches[0].away.score = 3;
  const over = { "/api/read/league": page("matches", matches), "/api/standings": table(9) };
  const bootstrap = await made(over);
  const load = await read(t, bootstrap, over);
  const html = draw(load);
  assert.equal(rank(html), "—");
  assert.match(html, /4-0-1/);
  const scout = load("services/club-scout.js");
  const cohort = await scout.leagueCohort(LEAGUE, scout.publicationOf(load.football)).promise;
  const { self } = scout.buildDossier({ id: CLUB, season: SEASON, data: clubRead().data, league: LEAGUE, competitions: [LEAGUE], cohort });
  assert.deepEqual([self.record.points, self.record.deducted], [3, 9]);
  assert.equal(self.ranks.ppm, null);
});

test("the first view compares only the games counted by a UEFA league table", async () => {
  const qualifier = { ...EUROPEAN, roundName: "Qualifying", hasPlayoff: true };
  const regular = { ...match("84", CLUB, B, 1, 0, "2027-09-23", CUP), roundName: "1", hasPlayoff: false };
  const own = clubRead().data;
  own.matches = [qualifier, regular];
  own.fixtures = own.matches.map((m) => fixture(m));
  own.competitions = [CUP];
  const over = { "/api/read/league": page("matches", own.matches) };
  const first = await clubFirstReader(api(over), SEASON)({
    id: CLUB, season: SEASON, manifest: MANIFEST, data: own, now: NOW, again: true,
  });
  assert.equal(first?.value.self.record.matches, 1);
  assert.equal(first?.value.self.position, 1);
});


test("the first view requires the same fixtures, scores and sides even with unchanged goal totals", async () => {
  const verify = async (change) => {
    const matches = structuredClone(PLAYED);
    change(matches.filter((m) => m.home.id === CLUB));
    const first = (await made({ "/api/read/league": page("matches", matches) })).resources[FIRST];
    assert.equal(first, undefined);
  };
  await verify((own) => {
    own.find((m) => !m.away.score).away.score = 1;
    own.find((m) => m.away.score === 3).away.score = 2;
  });
  await verify(([m]) => { m.id = "m_zzz100"; });
  await verify(([m, n]) => { [m.away, n.away] = [n.away, m.away]; });
  let asked = 0;
  const docked = await made({ "/api/standings": () => (asked++, table(9)) });
  assert.equal(docked.resources[FIRST].self.record.points, 3);
  // The text of a search result says as much (tests/club-league-points.test.mjs).
  assert.equal(docked.entityReady.seo.points, 3);
  assert.equal(asked, 1, "one read of the table for both");
});
