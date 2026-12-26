// The season a player's page opens on when his club plays a calendar-year season, and the links that lead to it.
// Failure modes, written first: docs/audits/2026-12-26/FAILURE_MODES_PLAYER_CALENDAR_YEAR.md (the numbers in the names).
import test from "node:test";
import assert from "node:assert/strict";
import { keepsSeason, linkSeason, mayPlayAhead, playsAhead } from "../dashboard/frontend/src/services/club-season.js";
import { prepareEntityBootstrap } from "../dashboard/frontend/src/server/entity-bootstrap.js";

const SITE = "2026/2027", NEXT = "2027/2028", PAST = "2024/2025", NOW = Date.parse("2027-03-20T12:00:00Z");
const PALMEIRAS = "t_Palmei", ARSENAL = "t_Arsena", AMERICA = "t_Americ", BRAZIL = "t_Brazil", MIAMI = "t_Miami0";
const seasons = [NEXT, SITE, PAST].map((id) => ({ id, chunks: [] }));
const plain = { defaultSeason: SITE, seasons, competitions: [], storage: "aws-relational", publicationVersion: "42", capabilities: { compactReads: { player: true }, actorSummary: true, versionedReads: { player: true } } };
const manifest = { ...plain, clubsAhead: { season: NEXT, clubs: [MIAMI, PALMEIRAS] } };
const played = (teamId, ...dates) => dates.map((date) => ({ id: `m_${date}:p_abcdef`, playerId: "p_abcdef", name: "Le joueur", team: teamId, matchId: `m_${date}`, teamId, date, minutes: 90, statsReliable: true }));
const bench = (teamId, ...dates) => played(teamId, ...dates).map((row) => ({ ...row, minutes: 0 }));

/** A player's page as the server answers it: his matches of each season, the address's query, and the reads it made. */
async function open(rows, { query = "", at = NOW, published = manifest, broken = "" } = {}) {
  const asked = [];
  const made = await prepareEntityBootstrap("player", new URLSearchParams(`id=p_abcdef${query}`), async (path) => {
    if (path.startsWith("/api/dashboard/manifest")) return published;
    if (path === "/api/players/p_abcdef") return { data: { id: "p_abcdef", name: "Le joueur" } };
    if (!path.startsWith("/api/read/player")) return null;
    const season = new URLSearchParams(path.split("?")[1]).get("season");
    asked.push(season);
    if (season === broken) throw new Error("503");
    const appearances = rows[season] || [];
    return {
      data: { teams: [], competitions: [], fixtures: [], metrics: [], meta: { currentSeason: season }, appearances,
        matches: appearances.map((row) => ({ id: row.matchId, date: row.date, status: "finished" })) },
      meta: { currentSeason: season }, pagination: { pages: 1 },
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
    assert.equal(page.state.season, expected);
    assert.equal(page.read.length, 1);
    assert.ok(page.read[0].includes(encodeURIComponent(expected)), "the read the browser is given is that season's");
  });

test("A8 a European regular costs no request more; one injured for two months costs one", async () => {
  const regular = await open({ [SITE]: played(ARSENAL, ...AUTUMN, "2027-03-14") });
  assert.deepEqual([regular.season, regular.asked], [SITE, [SITE]]);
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

test("B1 the browser knows whose season the server chose", async () => {
  const ahead = await open({ [SITE]: played(PALMEIRAS, ...AUTUMN), [NEXT]: played(PALMEIRAS, "2027-01-20") });
  assert.deepEqual(ahead.state, { page: "/joueurs", season: NEXT, player: "p_abcdef" });
  const site = await open({ [SITE]: played(ARSENAL, ...AUTUMN, "2027-03-14") });
  assert.deepEqual(site.state, { page: "/joueurs", season: SITE, player: "p_abcdef" });
});

test("B2 a season in the address is kept, without a look at the other", async () => {
  const rows = { [SITE]: played(PALMEIRAS, ...AUTUMN), [NEXT]: played(PALMEIRAS, "2027-01-20") };
  for (const season of [SITE, NEXT]) {
    const page = await open(rows, { query: `&season=${encodeURIComponent(season)}` });
    assert.deepEqual([page.season, page.asked], [season, [season]]);
  }
});

test("A1 A8 the rule alone: a doubt, then the count since 1 January", () => {
  assert.equal(mayPlayAhead(manifest, played(PALMEIRAS, "2026-12-06"), NOW), true);
  assert.equal(mayPlayAhead(manifest, played(ARSENAL, "2027-03-14"), NOW), false);
  assert.equal(mayPlayAhead(manifest, played(ARSENAL, "2027-02-10"), NOW), true);
  assert.equal(mayPlayAhead(manifest, undefined, NOW), true);
  assert.equal(mayPlayAhead(plain, [], NOW), false);
  assert.equal(mayPlayAhead(undefined, [], NOW), false);
  assert.equal(playsAhead(manifest, played(PALMEIRAS, "2026-12-06"), played(PALMEIRAS, "2027-01-20")), true, "2026 does not count");
  assert.equal(playsAhead(manifest, [], undefined), false);
  assert.equal(playsAhead(plain, [], played(PALMEIRAS, "2027-01-20")), false);
});

test("B5 the next season of a player is not remembered", () => {
  assert.equal(keepsSeason(manifest, { club: null, player: "p_abcdef", season: NEXT }), false);
  assert.equal(keepsSeason(manifest, { club: null, player: "p_abcdef", season: SITE }), true);
  assert.equal(keepsSeason(manifest, { club: null, player: "p_abcdef", season: PAST }), true);
  assert.equal(keepsSeason(manifest, { club: null, player: null, season: NEXT }), true, "chosen in the directory");
});

test("C1 C2 a link to a player", () => {
  const link = (season, id = "p_abcdef", page = "/joueurs") => linkSeason(manifest, { season, page, id, club: null, player: null });
  assert.equal(link(SITE), "", "his page decides");
  assert.equal(link(PAST), PAST);
  assert.equal(link(NEXT), NEXT, "the list's season, chosen by the visitor");
  assert.equal(link(SITE, null), SITE, "the directory");
  assert.equal(link(SITE, "m_abcdef", "/matchs"), SITE);
});

test("C3 from a player on 2027", () => {
  const link = (page, id, season = NEXT) => linkSeason(manifest, { season, page, id, club: null, player: "p_abcdef" });
  assert.equal(link("/joueurs", "p_abcdef"), NEXT);
  assert.equal(link("/matchs", "m_abcdef"), NEXT);
  assert.equal(link("/clubs", PALMEIRAS), NEXT);
  assert.equal(link("/clubs", ARSENAL), SITE);
  assert.equal(link("/joueurs", "p_ghijkl"), "");
  for (const page of ["/joueurs", "/clubs", "/matchs", "/", "/classement-joueurs"]) assert.equal(link(page, undefined), SITE, page);
  assert.equal(link("/joueurs", "p_abcdef", SITE), SITE, "2026 chosen for him: his tabs stay there");
  assert.equal(link("/joueurs", undefined, PAST), PAST);
});

test("C4 from Palmeiras: its players on its season", () => {
  const link = (season) => linkSeason(manifest, { season, page: "/joueurs", id: "p_abcdef", club: PALMEIRAS, player: null });
  assert.equal(link(NEXT), NEXT);
  assert.equal(link(SITE), SITE, "2026 chosen by the visitor");
  assert.equal(linkSeason(manifest, { season: SITE, page: "/joueurs", id: "p_abcdef", club: ARSENAL, player: null }), "");
});

test("C5 no named club: every link keeps the page's season", () => {
  for (const season of [NEXT, SITE, PAST, ""]) for (const page of ["/clubs", "/joueurs", "/"]) for (const id of ["p_abcdef", undefined]) for (const player of ["p_abcdef", "p_ghijkl", null])
    assert.equal(linkSeason(plain, { season, page, id, club: null, player }), season);
});
