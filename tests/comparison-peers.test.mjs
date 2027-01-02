// « Comparer » reads the players it counts: those of each player's role with the minutes asked for
// (docs/audits/2026-12-27/FAILURE_MODES_PROFILES.md, CP-1 to CP-7).
import assert from "node:assert/strict";
import test from "node:test";
import { compile, src } from "./support/render-component.mjs";

const nothing = new Proxy({}, { get: (_, name) => (name === "__esModule" ? true : () => null) });
const services = Object.fromEntries(
  await Promise.all(
    ["season-player", "duel-impact", "player-directory", "advanced-filters", "scouting", "research-storage", "scouting-history", "compact-reads", "comparison-peers", "format", "directory-report"].map(
      async (name) => [`../services/${name}.js`, await src(`services/${name}.js`)],
    ),
  ),
);
services["../../../shared/competition-scope.js"] = await import("../dashboard/shared/competition-scope.js");
const { comparisonSamples } = await compile(
  "components/PlayerComparison.jsx",
  new Proxy(services, { has: (own, name) => name in own || !name.startsWith("../i18n/"), get: (own, name) => own[name] ?? nothing }),
);
const { buildCohorts } = services["../services/scouting.js"];

const SEASON = "2026/2027", [L1, CL] = ["l_3FJFUl", "l_0bfbkO"], LINES = { G: 11, D: 31, M: 61, O: 91 };
const manifestWith = (capabilities = {}) => ({
  storage: "aws-relational", publicationVersion: "77",
  capabilities: { compactReads: { players: true, player: true }, playerProfiles: true, wholeSelection: true, roleGroups: true, playerCohortFilters: true, ...capabilities },
  seasons: [{ id: SEASON, chunks: [{ leagueId: L1 }, { leagueId: CL }] }],
});
// 156 players: 39 per role, enough to draw measured peer dots, two competitions each but the last ten.
const people = Array.from({ length: 156 }, (_, i) => ({
  id: `p_${String(i).padStart(6, "0")}`, group: "GDMO"[i % 4], minutes: 30 + 60 * Math.floor(i / 4),
  // Attackers list their competitions in the opposite order to defenders.
  leagues: i >= 146 ? [L1] : i % 4 === 3 ? [L1, CL] : [CL, L1],
}));
const id = (group, minutes) => people.find((p) => p.group === group && p.minutes === minutes).id;
const profileOf = (p, group = p.group) => ({
  id: p.id, name: p.id, matches: 1, minutes: p.minutes, role: { label: group, group, peers: group }, teams: [], teamIds: [], leagueIds: p.leagues,
  leagues: p.leagues.map((l) => (l === L1 ? "Ligue 1" : "Champions League")), stats: { npxg: {sum: 1, count: 1, minutes: p.minutes}, xa: {sum: 2, count: 1, minutes: p.minutes}, goals: { sum: p.minutes % 7, count: 1, minutes: p.minutes } }, ratios: {}, rows: [],
});

/** The public API on `people`; `roles`: the role it gives some, whatever their own matches say. */
function api({ roles = {}, switchPeer = false, routed } = {}) {
  const asked = [];
  globalThis.fetch = async (url) => {
    const { pathname, searchParams: q } = new URL(String(url), "http://site.test");
    const answer = (body) => new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });
    if (pathname === "/api/scouting/routes")
      return answer({ routes: Object.fromEntries(q.get("player").split(",").map((p) => [p, { [SEASON]: routed || people.find((x) => x.id === p).leagues }])) });
    if (pathname === "/api/read/player") {
      const p = people.find((x) => x.id === q.get("player")), matchId = "m_000001";
      return answer({
        data: { matches: [{ id: matchId, season: SEASON, leagueId: L1, status: "finished" }], fixtures: [], competitions: [], teams: [],
          appearances: [{ id: matchId + p.id, playerId: p.id, matchId, season: SEASON, leagueId: L1, league: "Ligue 1", date: "2026-09-01", minutes: p.minutes, positionId: LINES[p.group], goals: 1 }] },
        pagination: { page: 1, limit: 100, pages: 1, total: 1, generation: "77" }, meta: { generation: "77" },
      });
    }
    assert.equal(pathname, "/api/read/players");
    asked.push(Object.fromEntries(q));
    const lines = q.get("pos")?.split(","), role = (p) => roles[p.id] || p.group, leagues = q.get("leagues").split(",");
    const kept = people.filter((p) => p.leagues.some((l) => leagues.includes(l)) && (!q.get("group") || role(p) === q.get("group"))
      && (!lines || lines.includes(role(p) === "O" ? "A" : role(p))) && p.minutes >= Number(q.get("minTotalMinutes") || 0));
    return answer({ data: { players: kept.map((p) => ({ id: p.id, profile: profileOf(switchPeer && q.get("group") === "O" && p.minutes === 690 ? {...p, id: "p_other0"} : p, role(p)) })) },
      pagination: { page: 1, limit: 3000, pages: 1, total: kept.length, generation: "77" }, meta: { generation: "77" } });
  };
  return asked;
}
const scope = { league: "all", focus: "all", role: "all", venue: "all", result: "all", from: "", to: "" };
async function compare(ids, { capabilities, minMinutes = 270, alone = true, ...server } = {}) {
  const asked = api(server), signal = new AbortController().signal;
  const f = { manifest: manifestWith(capabilities), season: SEASON, client: { id: 1 }, compactMode: true, data: { competitions: [], matches: [] } };
  const entries = ids.map((id) => ({ id, name: id, season: SEASON, scope }));
  const own = alone ? await comparisonSamples(f, entries, { signal, includePeers: false }) : null;
  const samples = await comparisonSamples(f, entries, { signal, own, minMinutes });
  return { asked, samples, counted: samples.map((s) => buildCohorts(s.profiles, minMinutes).groups.get(s.profile.role.group)?.profiles.map((p) => p.id)) };
}
const everyone = (group, minutes) => people.filter((p) => p.group === group && p.minutes >= minutes).map((p) => p.id);
const lines = (asked) => asked.map((q) => [q.group ?? q.pos ?? "", q.minTotalMinutes ?? ""]).sort();

test("two players are compared with those of their roles who played enough, and nobody else is read", async () => {
  const { asked, samples, counted } = await compare([id("O", 630), id("D", 510)]);
  assert.deepEqual(lines(asked), [["D", "270"], ["O", "270"]]);
  assert.deepEqual(counted, [everyone("O", 270), everyone("D", 270)]);
  assert.deepEqual(samples.map((s) => [s.profile.id, s.profile.minutes]), [[id("O", 630), 630], [id("D", 510), 510]]);
  // CP-7: competition names appear in one order regardless of the player.
  for (const sample of samples) assert.deepEqual(sample.competitionNames, ["Champions League", "Ligue 1"]);
});
test("two players of one role and the same competitions share one read, so their cloud is one", async () => {
  const { asked, samples } = await compare([id("O", 630), id("O", 330)]);
  assert.deepEqual(lines(asked), [["O", "270"]]);
  assert.ok(samples[0].profiles.every((p, i) => p === samples[1].profiles[i]));
});
test("one who has not played enough keeps his figures, and the other his cloud: their role is read whole, once", async () => {
  const { asked, samples, counted } = await compare([id("O", 630), id("O", 90)]);
  assert.deepEqual(lines(asked), [["O", ""]]);
  assert.equal(samples[1].profile.minutes, 90);
  assert.deepEqual(counted, [everyone("O", 270), everyone("O", 270)]);
  assert.ok(samples[0].profiles.every((p, i) => p === samples[1].profiles[i]));
});
test("a role the API judges otherwise: everyone is read, as before", async () => {
  const moved = id("M", 630), { asked, samples, counted } = await compare([moved, id("D", 510)], { roles: { [moved]: "O" } });
  assert.deepEqual(lines(asked), [["", ""], ["D", "270"], ["M", "270"]]);
  assert.equal(samples[0].profile.role.group, "O");
  assert.deepEqual(counted[0], people.filter((p) => p.minutes >= 270 && (p.group === "O" || p.id === moved)).map((p) => p.id));
});
test("without their own matches, everyone is read, as before", async () => {
  const { asked, counted } = await compare([id("O", 630), id("D", 510)], { alone: false });
  assert.deepEqual(lines(asked), [["", ""]]);
  assert.deepEqual(counted, [everyone("O", 270), everyone("D", 270)]);
});
test("an API without role groups nor a floor of minutes: the lines that hold the role", async () => {
  const { asked, counted } = await compare([id("O", 630), id("D", 510)], { capabilities: { roleGroups: false, playerCohortFilters: false } });
  assert.deepEqual(lines(asked), [["D", ""], ["M,A", ""]]);
  assert.deepEqual(counted, [everyone("O", 270), everyone("D", 270)]);
});
test("a corrected role keeps the same impact plot as a full read, only for the same people", async () => {
  const { impactPeers } = services["../services/duel-impact.js"];
  const first = id("M", 630), second = id("O", 330);
  const roles = { [first]: "O" };
  const plot = ({samples}) => impactPeers(
    samples.map(({profile}) => profile),
    samples.map(({profiles}) => buildCohorts(profiles, 270)),
    "threat", Boolean(samples[0].cohortScope) && samples[0].cohortScope === samples[1].cohortScope,
  );
  const full = await compare([first, second], {roles, alone: false});
  const corrected = await compare([first, second], {roles});
  assert.deepEqual(corrected.counted, full.counted);
  assert.ok(plot(full).peers.length >= 30);
  assert.deepEqual(plot(corrected), plot(full));
  assert.equal(plot(await compare([first, second])).peers.length, 0);
});

test("even with the same scope and role, a changed population cannot supply common dots", async () => {
  const { impactPeers } = services["../services/duel-impact.js"];
  const first = id("M", 630), second = id("O", 330);
  const {samples, counted} = await compare([first, second], {roles: {[first]: "O"}, switchPeer: true});
  assert.equal(counted[0].length, counted[1].length);
  assert.notDeepEqual(counted[0], counted[1]);
  const {peers} = impactPeers(samples.map((s) => s.profile), samples.map((s) => buildCohorts(s.profiles, 270)), "threat", true);
  assert.deepEqual(peers, []);
});

test("a European comparison counts each player's domestic cups unless their scope excludes them", async () => {
  const cup = { id: "l_Testcp", name: "Coupe de France", country: "FRA" };
  const manifest = { ...manifestWith(), competitions: [cup] };
  const players = people.slice(0, 2).map((player, index) => ({
    id: player.id, season: SEASON, scope: { ...scope, focus: "europe", ...(index ? { league: L1 } : {}) },
  }));
  const asked = api({ routed: [L1, cup.id] });
  await comparisonSamples({ manifest, season: SEASON, compactMode: true }, players, { signal: new AbortController().signal });
  assert.deepEqual(asked.map(q => q.leagues).sort(), [L1, [L1, cup.id].sort().join(",")]);
});
