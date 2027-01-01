// The season a player's page opens on when his club plays a calendar-year season, and the links that lead to it.
// Failure modes, written first: docs/audits/2026-12-26/FAILURE_MODES_PLAYER_CALENDAR_YEAR.md (the numbers in the names).
import test from "node:test";
import assert from "node:assert/strict";
import { linkSeason, mayPlayAhead, playsAhead } from "../dashboard/frontend/src/services/club-season.js";
import { compile } from "./support/render-component.mjs";
import { openPage } from "./support/drive-component.mjs";
import { usePlayerSeason } from "../dashboard/frontend/src/hooks/usePlayerSeason.js";
import { playerRoutes } from "../dashboard/frontend/src/services/scouting-history.js";
import * as actorReads from "../dashboard/frontend/src/services/actor-reads.js";
import * as clubs from "../dashboard/frontend/src/services/club-season.js";
import { prepareEntityBootstrap } from "../dashboard/frontend/src/server/entity-bootstrap.js";

const SITE = "2026/2027", NEXT = "2027/2028", PAST = "2024/2025", NOW = Date.parse("2027-03-20T12:00:00Z");
const PALMEIRAS = "t_Palmei", ARSENAL = "t_Arsena", AMERICA = "t_Americ", BRAZIL = "t_Brazil", MIAMI = "t_Miami0";
const seasons = [NEXT, SITE, PAST].map((id) => ({ id, chunks: [] }));
const plain = { defaultSeason: SITE, seasons, competitions: [], storage: "aws-relational", publicationVersion: "42", capabilities: { compactReads: { player: true }, actorSummary: true, versionedReads: { player: true } } };
const manifest = { ...plain, clubsAhead: { season: NEXT, clubs: [MIAMI, PALMEIRAS] } };
const played = (teamId, ...dates) => dates.map((date) => ({ id: `m_${date}:p_abcdef`, playerId: "p_abcdef", name: "Le joueur", team: teamId, matchId: `m_${date}`, teamId, date, minutes: 90, statsReliable: true }));
const bench = (teamId, ...dates) => played(teamId, ...dates).map((row) => ({ ...row, minutes: 0 }));

/** A player's page as the server answers it: his matches of each season, the address's query, and the reads it made. */
async function open(rows, { query = "", at = NOW, published = manifest, broken = "", routes, pages = {} } = {}) {
  const asked = [];
  const made = await prepareEntityBootstrap("player", new URLSearchParams(`id=p_abcdef${query}`), async (path) => {
    if (path.startsWith("/api/dashboard/manifest")) return published;
    if (path === "/api/players/p_abcdef") return { data: { id: "p_abcdef", name: "Le joueur" } };
    if (path.startsWith("/api/scouting/routes")) return { routes: { p_abcdef: routes } };
    if (!path.startsWith("/api/read/player")) return null;
    const season = new URLSearchParams(path.split("?")[1]).get("season");
    asked.push(season);
    if (season === broken) throw new Error("503");
    const page = Number(new URLSearchParams(path.split("?")[1]).get("page") || 1);
    const appearances = pages[season]?.[page - 1] ?? rows[season] ?? [];
    return {
      data: { teams: [], competitions: [], fixtures: [], metrics: [], meta: { currentSeason: season }, appearances,
        matches: appearances.map((row) => ({ id: row.matchId, date: row.date, status: "finished" })) },
      meta: { currentSeason: season }, pagination: { pages: pages[season]?.length || 1 },
    };
  }, at);
  return { season: made?.entityReady?.season, state: made?.state, read: Object.keys(made?.resources || {}).filter((key) => key.startsWith("compact-actor")), asked };
}
const AUTUMN = ["2026-10-03", "2026-11-08", "2026-12-06"];

const CASES = [
  ["A1 he has played in 2027", { [SITE]: played(PALMEIRAS, ...AUTUMN), [NEXT]: played(PALMEIRAS, "2027-01-20", "2027-02-14") }, NEXT],
  ["A2 he has not played there yet", { [SITE]: played(PALMEIRAS, ...AUTUMN), [NEXT]: [] }, SITE],
  ["A2 on the bench there, without a minute", { [SITE]: played(PALMEIRAS, ...AUTUMN), [NEXT]: bench(PALMEIRAS, "2027-01-20") }, SITE],
  ["A3 he came from Arsenal in January", { [SITE]: played(ARSENAL, ...AUTUMN, "2027-01-03"), [NEXT]: played(PALMEIRAS, "2027-02-10", "2027-02-17", "2027-03-02") }, NEXT],
  ["A4 he left for Arsenal, and has played less there", { [SITE]: [...played(PALMEIRAS, ...AUTUMN), ...played(ARSENAL, "2027-02-20")], [NEXT]: played(PALMEIRAS, "2027-01-15", "2027-01-22") }, NEXT],
  ["A4 he left for Arsenal, and has played more there", { [SITE]: [...played(PALMEIRAS, ...AUTUMN), ...played(ARSENAL, "2027-02-20", "2027-02-27", "2027-03-06")], [NEXT]: played(PALMEIRAS, "2027-01-15", "2027-01-22") }, SITE],
  ["A5 a Mexican club in the CONCACAF cup", { [SITE]: [], [NEXT]: played(AMERICA, "2027-02-03", "2027-02-10") }, SITE],
  ["A6 called by Brazil in March", { [SITE]: [...played(PALMEIRAS, ...AUTUMN), ...played(BRAZIL, "2027-03-19")], [NEXT]: played(PALMEIRAS, "2027-01-20", "2027-02-14") }, NEXT],
  ["A7 his first season", { [SITE]: [], [NEXT]: played(MIAMI, "2027-03-01") }, NEXT],
];
for (const [name, rows, expected] of CASES)
  test(name, async () => {
    const page = await open(rows);
    assert.equal(page.season, expected);
    assert.deepEqual(page.state, { page: "/joueurs", season: expected, player: "p_abcdef" });
    assert.equal(page.read.length, 1);
    assert.ok(page.read[0].includes(encodeURIComponent(expected)), "the read the browser is given is that season's");
  });

test("A8 a European regular costs no request more; one injured for two months costs one", async () => {
  const regular = await open({ [SITE]: played(ARSENAL, ...AUTUMN, "2027-03-14") });
  assert.deepEqual([regular.season, regular.asked], [SITE, [SITE]]);
  assert.deepEqual(regular.state, { page: "/joueurs", season: SITE, player: "p_abcdef" });
  const injured = await open({ [SITE]: played(ARSENAL, ...AUTUMN) });
  assert.deepEqual([injured.season, [...new Set(injured.asked)].sort()], [SITE, [SITE, NEXT]]);
});

test("A9 no named club: the same reads, the same state", async () => {
  const page = await open({ [SITE]: played(PALMEIRAS, ...AUTUMN), [NEXT]: played(PALMEIRAS, "2027-01-20") }, { published: plain });
  assert.deepEqual([page.season, page.asked, page.state], [SITE, [SITE], { page: "/joueurs", season: SITE }]);
});

test("A10 the next season cannot be read: the site's", async () => {
  const page = await open({ [SITE]: played(PALMEIRAS, ...AUTUMN) }, { broken: NEXT });
  assert.equal(page.season, SITE);
});

test("B2 a season in the address is kept, without a look at the other", async () => {
  const rows = { [SITE]: played(PALMEIRAS, ...AUTUMN), [NEXT]: played(PALMEIRAS, "2027-01-20") };
  for (const season of [SITE, NEXT]) {
    const page = await open(rows, { query: `&season=${encodeURIComponent(season)}` });
    assert.deepEqual([page.season, page.asked], [season, [season]]);
  }
});

test("A8 no manifest, absent appearances and a long absence", () => {
  assert.equal(mayPlayAhead(manifest, played(ARSENAL, "2027-02-10"), NOW), true);
  assert.equal(mayPlayAhead(manifest, undefined, NOW), true);
  assert.equal(mayPlayAhead(undefined, [], NOW), false);
  assert.equal(playsAhead(manifest, [], undefined), false);
  assert.equal(playsAhead(plain, [], played(PALMEIRAS, "2027-01-20")), false);
});

test("C3 from a player on 2027", () => {
  const link = (page, id, season = NEXT) => linkSeason(manifest, { season, page, id, club: null, player: "p_abcdef" });
  assert.equal(link("/joueurs", "p_abcdef"), NEXT);
  assert.equal(link("/matchs", "m_abcdef"), NEXT);
  assert.equal(link("/clubs", PALMEIRAS), NEXT);
  assert.equal(link("/clubs", ARSENAL), SITE);
  assert.equal(link("/joueurs", "p_ghijkl"), "");
  assert.equal(link("/joueurs", undefined), SITE, "back to the directory");
  assert.equal(link("/joueurs", "p_abcdef", SITE), SITE, "2026 chosen for him: his tabs stay there");
  assert.equal(link("/joueurs", undefined, PAST), PAST);
});

const year = Number(NEXT.slice(0, 4)) + 1;
const site = (year - 1) + "/" + year, next = year + "/" + (year + 1);
const published = { ...manifest, defaultSeason: site, seasons: [site, next].map((id) => ({ id, chunks: [] })),
  clubsAhead: { ...manifest.clubsAhead, season: next } };
const at = Date.UTC(year, 1, 15, 12);
const transfer = (date) => ({ [site]: played(ARSENAL, year + "-" + date),
  [next]: played(PALMEIRAS, year + "-02-01", year + "-02-07", year + "-02-13") });

test("A3 a move with one January match either side of the thirty-day shortcut", async () => {
  for (const date of ["01-15", "01-17"]) {
    const rows = transfer(date);
    const page = await open(rows, { at, published });
    assert.deepEqual([page.season, page.asked], [next, [site, next]], date);
    for (const choice of [site, next]) {
      const explicit = await open(rows, { at, published, query: "&season=" + encodeURIComponent(choice) });
      assert.deepEqual([explicit.season, explicit.asked], [choice, [choice]]);
    }
  }
});

test("A3 the player's routes can confirm a more recent switch, even with a match last week", async () => {
  const rows = transfer("02-10");
  const regular = await open(rows, { at, published, routes: { [site]: ["l_abcdef"] } });
  assert.deepEqual([regular.season, regular.asked], [site, [site]]);
  const moved = await open(rows, { at, published, routes: { [site]: ["l_abcdef"], [next]: ["l_123456"] } });
  assert.deepEqual([moved.season, moved.asked], [next, [site, next]]);
});

test("A3 both seasons count every page, and an incomplete one cannot displace the current one", async () => {
  const rows = transfer("01-15");
  const pages = { [next]: [rows[next].slice(0, 1), rows[next].slice(1)] };
  assert.equal((await open(rows, { at, published, pages })).season, next);
  pages[site] = [rows[site], played(ARSENAL, year + "-01-03", year + "-01-05")];
  assert.equal((await open(rows, { at, published, pages })).season, site);
  assert.equal((await open(rows, { at, published, pages: { [next]: [rows[next], [], [], [], []] } })).season, site);
});

test("A3 a catalogue without the season ahead never asks for it", async () => {
  const single = await open(transfer("01-15"), { at, published: { ...published, seasons: published.seasons.slice(0, 1) } });
  assert.deepEqual([single.season, single.asked], [site, [site]]);
});

test("B3 an internal link waits for both seasons after a January move and keeps the server's explicit answer", async () => {
  const asked = [];
  const rows = transfer("01-17");
  let done = false;
  const { usePlayerSeason } = await compile("hooks/usePlayerSeason.js", {
    "../services/resources.js": { cachedResource: () => undefined, useResource(key, load, enabled) {
      if (!enabled) return {};
      const season = load().season;
      asked.push(season);
      return season === next && !done ? {} : { value: { appearances: rows[season] } };
    } },
    "../services/actor-reads.js": actorReads, "../services/club-season.js": clubs,
  });
  const real = Date.now;
  Date.now = () => at;
  try {
    const navigate = (known) => usePlayerSeason(published, { id: "p_abcdef", season: site, known, read: (params) => params });
    assert.equal(navigate(), null);
    done = true;
    assert.equal(navigate(), next);
    assert.deepEqual(asked, [site, next, site, next]);
    asked.length = 0;
    assert.equal(navigate(site), site);
    assert.deepEqual(asked, []);
  } finally { Date.now = real; }
});

test("B3 an already loaded next season is evidence even for a player who played last week", async () => {
  const rows = transfer("02-10");
  const { usePlayerSeason } = await compile("hooks/usePlayerSeason.js", {
    "../services/resources.js": {
      cachedResource: (key) => key.includes(encodeURIComponent(next)) ? { appearances: rows[next] } : undefined,
      useResource(key, load, enabled) { return enabled ? { value: { appearances: rows[load().season] } } : {}; },
    },
    "../services/actor-reads.js": actorReads, "../services/club-season.js": clubs,
  });
  const real = Date.now;
  Date.now = () => at;
  try {
    assert.equal(usePlayerSeason(published, { id: "p_abcdef", season: site, read: (params) => params }), next);
  } finally { Date.now = real; }
});

test("B3 a cold internal transfer uses the same indexed seasons as the direct visit", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: at });
  const rows = { ...transfer("01-20"), [site]: played(ARSENAL, year + "-01-20", year + "-01-24") };
  let routes = { [site]: ["l_abcdef"], [next]: ["l_123456"] };
  const page = await open(rows, { at, published, routes });
  assert.equal(page.season, next);
  const asked = [];
  let lookup;
  const { usePlayerSeason } = await compile("hooks/usePlayerSeason.js", {
    "../services/resources.js": {
      cachedResource: () => undefined,
      useResource(key, load, enabled) {
        if (!enabled) return { loading: true };
        if (key.endsWith(":routes")) return lookup;
        const { season } = load();
        asked.push(season);
        return { value: { appearances: rows[season] } };
      },
    },
    "../services/actor-reads.js": actorReads, "../services/club-season.js": clubs,
  });
  const navigate = (known) => usePlayerSeason(published, { id: "p_abcdef", season: site, known, read: params => params });
  lookup = { loading: true };
  assert.equal(navigate(), null);
  asked.length = 0;
  lookup = { value: { routes: { p_abcdef: routes } } };
  assert.equal(navigate(), page.season);
  assert.deepEqual(asked, [site, next]);
  delete routes[next];
  asked.length = 0;
  assert.equal(navigate(), site);
  assert.deepEqual(asked, [site]);
  lookup = { error: new Error("unavailable") };
  assert.equal(navigate(), site);
  assert.equal(navigate(next), next);
});

test("B3 an internal transfer shares the real player route lookup", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: at });
  const rows = { ...transfer("01-20"), [site]: played(ARSENAL, year + "-01-20", year + "-01-24") };
  const id = "p_abcdef";
  const urls = [];
  t.mock.method(globalThis, "fetch", async url => {
    urls.push(String(url));
    return Response.json({ routes: { [id]: { [next]: ["l_123456"] } } });
  });
  const asked = [];
  const read = async ({ season }) => {
    asked.push(season);
    return { appearances: rows[season] };
  };
  const page = await openPage(t).mount(() => usePlayerSeason(published, { id, season: site, read }));
  assert.equal(page.html(), next);
  assert.deepEqual(asked, [site, next]);
  await playerRoutes(published, { players: [id] });
  assert.equal(urls.length, 1);
  assert.match(urls[0], /\/api\/scouting\/routes\?player=p_abcdef/);
});
