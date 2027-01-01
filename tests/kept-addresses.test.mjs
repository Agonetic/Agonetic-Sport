// The reads the worker keeps ready are the ones the site asks for (backend/api/src/routes/kept-reads.mjs; the API's side:
// backend/api/test/kept-reads.test.mjs, the worker's: backend/tests/test_kept_reads.py).
//
// Failure modes and expected outcomes (docs/audits/2027-01-01/FAILURE_MODES_KEPT_READS.md, section B):
//  KA-1 A club's season, asked for by its page's HTML or by the browser, is among them.
//  KA-2 The players a player is ranked among are too, for each position and each club, clubs of the same level included.
import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { clubRead, keptAddresses } from "../backend/api/src/routes/kept-reads.mjs";
import { defaultI18nStub } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const SEASON = "2026/2027", NOW = Date.parse("2026-12-20T12:00:00Z");
const LEAGUES = ["l_4WFCIZ", "l_0ErfuF", "l_1Isor4"];
// Top of Europe to its last, four at a time at the same level; one club of a league Europe does not rank, one without a level.
const CLUBS = Array.from({ length: 48 }, (_, i) => ({ id: `t_club${String(i * 7 % 48).padStart(2, "0")}`, leagueId: LEAGUES[i % 3], level: 1900 - 15 * Math.floor(i / 4) }));
const EUROPE = {
  season: SEASON, leagues: LEAGUES.map((id) => ({ id, name: id })),
  clubs: [...CLUBS, { id: "t_other1", leagueId: "l_zzzzzz", level: 1850 }, { id: "t_other2", leagueId: LEAGUES[0], level: null }],
  levels: {}, women: [],
};
const MANIFEST = {
  storage: "aws-relational", publicationVersion: "42", defaultSeason: SEASON, competitions: [],
  seasons: [{ id: SEASON, chunks: [...LEAGUES, "l_zzzzzz"].map((leagueId) => ({ leagueId })) }, { id: "2025/2026", chunks: [] }],
  capabilities: { compactReads: { player: true, players: true, club: true }, versionedReads: { player: true, club: true }, playerCohortFilters: true, playerProfiles: true, wholeSelection: true, roleGroups: true, actorSummary: true },
};
const load = tree({ "i18n/I18nProvider.jsx": defaultI18nStub, "hooks/FootballContext.jsx": { useFootball: () => ({}), useFootballData: () => ({}) } });
const { readCompactPages } = load("services/compact-reads.js");

/** The key a read is kept under: its address, the parameters by name, its first page. */
const keyOf = (address) => {
  const { pathname, searchParams } = new URL(address, "http://api");
  if (!searchParams.has("page")) searchParams.set("page", "1");
  return createHash("sha256").update(`${pathname}?${new URLSearchParams([...searchParams].sort(([a], [b]) => (a < b ? -1 : 1)))}`).digest("hex");
};
const kept = keptAddresses(MANIFEST, EUROPE, SEASON);
/** The first address a reader asks for. */
const first = async (kind, params) => {
  let asked = null;
  await readCompactPages(kind, params, { parallelPages: true, fetcher: async (address) => ((asked ??= address), Promise.reject(new Error("seen"))) }).catch(() => {});
  return asked;
};

test("KA-1 a club's page asks for the season that is kept, in its HTML and in the browser", async () => {
  const { id } = CLUBS[5], asked = [];
  const { prepareEntityBootstrap } = load("server/entity-bootstrap.js");
  await prepareEntityBootstrap("club", new URLSearchParams({ id }), async (url) => {
    asked.push(url);
    if (url.startsWith("/api/dashboard/manifest")) return MANIFEST;
    throw new Error("HTTP 503");
  }, NOW).catch(() => {});
  const own = asked.filter((url) => url.startsWith("/api/read/club?"));
  assert.ok(own.length);
  for (const url of own) assert.equal(kept.get(keyOf(url))?.club, id, url);
  // club-scout.js, loadBaseDossier: an API that validates a club's season by its own version is asked for no publication.
  const browser = await first("club", { season: SEASON, team: id, leagues: "all", detail: "summary", limit: 100, generation: "42", versioned: 1 });
  assert.equal(kept.get(keyOf(browser))?.club, id, browser);
  assert.equal(keyOf(clubRead(id, SEASON)), keyOf(browser));
});

test("KA-2 a player's page asks for the list that is kept, whatever his position and his club", async () => {
  const { buildEuropeLevels, levelPeerClubs } = load("services/club-scout.js");
  const { playerCohort } = load("services/player-cohort.js");
  const { EMPTY_ADVANCED } = load("services/advanced-filters.js");
  const filters = { query: "", league: "all", leagues: [], match: "all", minutes: 0, minTotalMinutes: 0, basis: "perMatch", ranking: "all", advanced: EMPTY_ADVANCED };
  const levels = buildEuropeLevels(EUROPE), lists = new Set();
  for (const club of CLUBS)
    for (const group of ["G", "D", "M", "O"]) {
      const { params, eligible } = playerCohort({ manifest: MANIFEST, season: SEASON, focus: "europe", filters, compactMode: true }, filters, {
        id: "p_aaaa01", overview: true,
        subject: { minutes: 900, role: { group }, rows: [{ leagueId: club.leagueId }], leagueIds: [club.leagueId] },
        hints: { minTotalMinutes: 450, teams: [...levelPeerClubs(levels, club.id).ids].sort(), apart: false },
      });
      assert.ok(eligible);
      const address = await first("players", params);
      assert.equal(kept.get(keyOf(address))?.kind, "peers", `${club.id} ${group} ${address}`);
      lists.add(keyOf(address));
    }
  // And nothing is kept that nobody asks for.
  assert.equal([...kept.values()].filter((read) => read.kind === "peers").length, lists.size);
  assert.equal([...kept.values()].filter((read) => read.kind === "club").length, CLUBS.length);
});
