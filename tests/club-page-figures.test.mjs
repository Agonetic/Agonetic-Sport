// docs/FAILURE_MODES_SITE_SPEED.md, CF-1 to CF-5: a club's page shows the club's own figures from its own read, in its
// HTML. On main they stayed grey until the page's code, then its league's matches and Europe's clubs, had arrived.
import test from "node:test";
import assert from "node:assert/strict";
import {
  defaultI18nStub,
  React,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import * as staticRender from "../dashboard/frontend/src/hooks/useStaticRender.js";

const NOW = Date.parse("2027-10-06T12:00:00Z");
const SEASON = "2027/2028";
const CLUB = "t_aaaaa1";
const LEAGUE = { id: "l_3FJFUl", name: "Ligue 1", country: "FRA" };
const CUP = { id: "l_0bfbkO", name: "Champions League", country: "UEFA" };
const NAMES = { [CLUB]: "Club Un", t_aaaaa2: "Deux", t_aaaaa3: "Trois" };
const CLUBS = Object.keys(NAMES);
const MANIFEST = {
  storage: "aws-relational",
  publicationVersion: "42",
  defaultSeason: SEASON,
  seasons: [{ id: SEASON }],
  competitions: [],
  capabilities: { compactReads: { club: true, clubs: true, league: true } },
};

const match = (n, league, home, away, hs, as, day, xg, over = {}) => ({
  id: `m_aaaaa${n}`,
  season: SEASON,
  leagueId: league.id,
  league: league.name,
  country: league.country,
  date: day,
  timeUtc: `${day}T19:00:00Z`,
  status: "finished",
  home: { id: home, name: NAMES[home], imageUrl: null, score: hs },
  away: { id: away, name: NAMES[away], imageUrl: null, score: as },
  coverage: { teamStatsReliable: true },
  stats: xg
    ? [
        { key: "expected_goals", home: xg[0], away: xg[1] },
        { key: "total_shots", home: 14, away: 9 },
      ]
    : [],
  ...over,
});
const [, B, C] = CLUBS;
const MATCHES = [
  match(1, LEAGUE, CLUB, B, 2, 0, "2027-08-16", [1.9, 0.4]),
  match(2, LEAGUE, B, C, 1, 1, "2027-08-23", [1.1, 0.9]),
  match(3, LEAGUE, C, CLUB, 0, 3, "2027-08-30", [0.3, 2.6]),
  // Scores and nothing else: no xPts for this one.
  match(4, LEAGUE, B, CLUB, 1, 0, "2027-09-13", null),
  match(5, CUP, CLUB, C, 1, 1, "2027-09-17", [1.2, 0.2]),
];
/** The read of the club: its matches of every competition, and its next one. */
const clubRead = (next = "2027-10-06T19:00:00Z") => {
  const matches = MATCHES.filter((m) => [m.home.id, m.away.id].includes(CLUB));
  return {
    data: {
      meta: { currentSeason: SEASON, actor: { kind: "club", id: CLUB } },
      competitions: [LEAGUE, CUP],
      teams: CLUBS.map((id) => ({ id, name: NAMES[id], country: "FRA" })),
      matches,
      fixtures: [
        ...matches.map((m) => ({
          id: m.id,
          date: m.date,
          time_utc: m.timeUtc,
          status: "finished",
          home_team: { id: m.home.id, name: m.home.name },
          away_team: { id: m.away.id, name: m.away.name },
          league: { id: m.leagueId, name: m.league },
          score_home: m.home.score,
          score_away: m.away.score,
        })),
        {
          id: "m_aaaaa9",
          date: next.slice(0, 10),
          time_utc: next,
          status: "not_started",
          home_team: { id: CLUB, name: NAMES[CLUB] },
          away_team: { id: B, name: NAMES[B] },
          league: { id: LEAGUE.id, name: LEAGUE.name },
        },
      ],
      appearances: [],
    },
    meta: { generation: "42" },
    pagination: { page: 1, pages: 1, limit: 100, total: 5, generation: "42" },
  };
};

const { prepareEntityBootstrap } =
  await import("../dashboard/frontend/src/server/entity-bootstrap.js");
/** What the page of the club is made with. `ranked`: the ranking of the clubs, or none. */
const made = ({ next, ranked = true } = {}) =>
  prepareEntityBootstrap(
    "club",
    new URLSearchParams({ id: CLUB }),
    async (url) => {
      if (url.startsWith("/api/dashboard/manifest")) return MANIFEST;
      if (url.startsWith("/api/read/club?")) return clubRead(next);
      if (url.startsWith("/api/rankings/power?") && ranked)
        return { rows: [{ teamId: CLUB, score: 84.3, elo: 842.6, rank: 9 }] };
      throw new Error("HTTP 503");
    },
    NOW,
  );
const dataOf = (bootstrap) =>
  Object.entries(bootstrap.resources).find(([, value]) => value?.matches)[1];

/** The page's sources with the club's page open on `bootstrap`. `data`: what the page holds of the club; `time`: what
 * replaces a part of useStaticRender.js. */
function site(bootstrap, data = dataOf(bootstrap), time = {}) {
  const football = {
    manifest: MANIFEST,
    season: SEASON,
    data,
    loading: false,
    compactMode: true,
    entityId: CLUB,
    href: (path) => path,
  };
  return tree({
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/FootballContext.jsx": {
      useFootball: () => football,
      useFootballData: () => football,
    },
    "services/resource-bootstrap.js": {
      useResourceBootstrap: () => bootstrap,
    },
    "hooks/useStaticRender.js": { ...staticRender, ...time },
    "components/ApiImage.jsx": { __esModule: true, default: () => null },
  });
}
const page = (load) =>
  React.createElement(load("components/ClubScoutProfile.jsx").default, {
    clubId: CLUB,
  });
/** The head's figures: the text of each place, « … » where it is grey. */
const figures = (html) =>
  [...html.matchAll(/<dd>(.*?)<\/dd>/g)].map(([, dd]) =>
    /skeleton-line/.test(dd) ? "…" : dd.replace(/<[^>]*>/g, ""),
  );

test("CF-1: a club's HTML holds its own figures; its league's rank, not read yet, stays grey", async () => {
  const html = renderToStaticMarkup(page(site(await made())));
  assert.deepEqual(figures(html), ["…", "84", "2-0-1", "5–1", "5,1", "VVDN"]);
  assert.match(html, /<dt>Ligue 1<\/dt>/);
  // The rest of the page keeps its grey shape.
  assert.match(html, /team-skeleton-tabs/);
});

test("CF-2: the same figures as the page ends on, whatever the club's other competitions", async () => {
  const bootstrap = await made(),
    scout = site(bootstrap)("services/club-scout.js"),
    data = dataOf(bootstrap);
  const answers = {
    clubs: CLUBS.map((id) => ({ id, name: NAMES[id] })),
    matches: MATCHES.filter((m) => m.leagueId === LEAGUE.id),
  };
  const cohort = await scout.readLeagueCohort(
    LEAGUE,
    { season: SEASON, generation: "42", whole: true },
    () => {},
    {
      fetcher: async (url) => {
        const name = /read\/clubs/.test(url) ? "clubs" : "matches",
          total = answers[name].length;
        return Response.json({
          data: { [name]: answers[name] },
          meta: { generation: "42" },
          pagination: {
            page: 1,
            pages: 1,
            limit: 100,
            total,
            generation: "42",
          },
        });
      },
    },
  );
  const { self } = scout.buildDossier({
    id: CLUB,
    season: SEASON,
    data,
    ...scout.clubLeagues(data, CLUB),
    cohort,
  });
  assert.equal(cohort.clubs.length, 3);
  const early = scout.clubEarly(data, CLUB, SEASON).self;
  assert.deepEqual(
    early,
    Object.fromEntries(Object.keys(early).map((key) => [key, self[key]])),
  );
  assert.deepEqual(early.record, {
    matches: 3,
    w: 2,
    d: 0,
    l: 1,
    gf: 5,
    ga: 1,
    points: 6,
  });
  assert.equal(early.pairedMatches, 2);
  // No place among the others is claimed.
  assert.equal(early.position, undefined);
});

test("CF-3: a part of the season, or another season's read, gives no figure", async () => {
  const bootstrap = await made(),
    data = dataOf(bootstrap);
  for (const meta of [{ complete: false }, { currentSeason: "2026/2027" }]) {
    const load = site(bootstrap, { ...data, meta: { ...data.meta, ...meta } });
    const html = renderToStaticMarkup(page(load));
    assert.match(html, /Club Un/);
    assert.deepEqual(figures(html), []);
  }
});

test("CF-4: an index not read yet stays grey, never « — »", async () => {
  const html = renderToStaticMarkup(page(site(await made({ ranked: false }))));
  assert.deepEqual(figures(html).slice(0, 3), ["…", "…", "2-0-1"]);
});

test("CF-5: a page kept past the end of the club's next match shows its figures in grey", async () => {
  const key = `club-figures:${CLUB}`;
  const until = async (next) =>
    ((await made({ next })).resourceUntil[key] - NOW) / 60_000;
  // Tonight's match, 7 h later, and its 105 minutes; a day at most.
  assert.equal(await until("2027-10-06T19:00:00Z"), 7 * 60 + 105);
  assert.equal(await until("2027-10-20T19:00:00Z"), 24 * 60);

  const bootstrap = await made();
  const html = renderToStaticMarkup(page(site(bootstrap)));
  // Before the code: the grey places stand first, and the script hides what follows them.
  const [, old] = html.match(/<div class="if-old"[^>]*>(.*?)<\/script>/s);
  assert.match(old, /team-hero-figs.*skeleton-line/s);
  assert.match(
    old,
    new RegExp(`Date.now\\(\\)>${bootstrap.resourceUntil[key]}`),
  );
  assert.ok(html.indexOf("if-old") < html.indexOf("2-0-1"));

  // Once the code runs.
  const shown = (time) =>
    figures(
      renderToStaticMarkup(
        page(
          site(
            { ...bootstrap, resourceUntil: { [key]: Date.now() + time } },
            dataOf(bootstrap),
            { useHydrated: () => true },
          ),
        ),
      ),
    )[2];
  assert.equal(shown(60_000), "2-0-1");
  assert.equal(shown(-1), undefined);
});
