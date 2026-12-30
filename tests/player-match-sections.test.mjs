// A player's match in his performance dialog (components/PlayerMatchSections.jsx) says what the match page says.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { React, compile, renderToStaticMarkup, src } from "./support/render-component.mjs";

const clock = await src("services/match-clock.js");
const shotDetails = await src("services/match-shots.js");
const { normalizeShots } = await compile("components/MatchSections.jsx", {});
const provider = (file) => JSON.parse(readFileSync(new URL(`../backend/tests/fixtures/match_m_08LEIz/${file}.json`, import.meta.url), "utf8")).data;
const load = (families) =>
  compile("components/PlayerMatchSections.jsx", {
    "../services/match-shots.js": shotDetails,
    "../hooks/useMatchSection.js": (_match, family) => ({ data: families[family] ?? null }),
    "./MatchSections.jsx": { normalizeShots }, "./MatchAnalyses.jsx": { ZonePitch: () => null }, "./PlayerMatch.module.css": {}, "../services/match-clock.js": clock,
  });

test("a blocked shot is not on target: each player's count is the source's", async () => {
  const shots = provider("shots");
  const { default: Sections } = await load({ shots });
  const official = new Map(provider("players").map((p) => [p.player.id, p.stats.flatMap((group) => Object.values(group.stats)).find((s) => s.key === "ShotsOnTarget")?.stat.value ?? 0]));
  const shooters = new Set(shots.periods.flatMap((p) => p.shots.map((s) => s.player.id)));
  let blocked = 0;
  for (const playerId of shooters) {
    const html = renderToStaticMarkup(React.createElement(Sections, { match: { id: "m_08LEIz" }, row: { playerId } }));
    const count = official.get(playerId);
    assert.equal(Number(html.match(/>(\d+) cadrés?</)[1]), count, playerId);
    assert.equal(html.split('stroke="var(--home)"').length - 1, count, `${playerId}, drawn`);
    assert.equal(html.match(/<title>[^<]*(?:but|cadré)[^<]*<\/title>/gi)?.length ?? 0, count, `${playerId}, named`);
    blocked += shots.periods.flatMap((p) => p.shots).filter((s) => s.player.id === playerId && s.is_on_target && s.is_blocked).length;
  }
  assert.ok(blocked > 0, "the match holds blocked shots marked as on target");
});

test("the player totals include unlocated shots and distinguish missing target data and xG from zero", async () => {
  const player = { id: "p_one" };
  const line = async (rows) => {
    const shots = { periods: [{ period: "FirstHalf", shots: rows.map((s, i) => ({ id: String(i), player, minute: i + 1, ...s })) }] };
    const { default: Sections } = await load({ shots });
    return renderToStaticMarkup(React.createElement(Sections, { match: { id: "m_one" }, row: { playerId: player.id } }));
  };
  const mixed = await line([{ x: 98, y: 33, event_type: "AttemptSaved", expected_goals: 0.3 }, { is_goal: false }]);
  assert.match(mixed, />2 tirs</);
  assert.match(mixed, /<strong>—<\/strong> xG/);
  assert.match(mixed, />— cadrés?</);
  assert.equal(mixed.split("<circle").length - 1, 1);
  const missing = await line([{ event_type: "Goal", expected_goals: 0 }]);
  assert.match(missing, />1 cadré</);
  assert.match(missing, /<strong>0,00<\/strong> xG/);
  assert.doesNotMatch(missing, /<svg/);
  assert.doesNotMatch(missing.replace(/<[^>]+>/g, ""), /NaN|undefined/);
});

test("a second yellow card and its red card are one dismissal", async () => {
  const { playerMoments } = await load({});
  const card = (event_type, minute, id = "p") => ({ event_type, minute, period: "SecondHalf", player: { id }, team_id: "t" });
  const kinds = (...events) => playerMoments(events, "p").map((m) => [m.kind, m.at]);
  assert.deepEqual(kinds(card("yellowcard", 50), card("secondyellow", 70), card("redcard", 70)), [["yellow", "50′"], ["red", "70′"]]);
  assert.deepEqual(kinds(card("redcard", 60, "other"), card("redcard", 80)), [["red", "80′"]]);
});

// docs/FAILURE_MODES_MISSING_DATA.md, D32: his goals, his assists and his minutes are all that is known of him there.
test("a player's performance names what is missing even when nothing of it was measured", async () => {
  const { performanceProfile } = await src("services/player-profile.js");
  const nothing = new Proxy({}, { get: (_, name) => (name === "__esModule" ? true : () => null) });
  const line = async (row) => {
    const file = "components/PlayerDetails.jsx", profile = performanceProfile(row, []);
    const own = {
      react: React,
      "../hooks/FootballContext.jsx": { useFootball: () => ({ player: row.id, comparison: [], href: () => "/", performanceData: { appearances: [], matches: [], competitions: [] },
        performanceSummary: { value: { data: { row, profile, rank: null, match: { id: "m_one", home: { score: 1 }, away: { score: 0 } } } } } }) },
      "../hooks/useLiveMatch.js": () => null,
      "../services/match-live.js": { livePerformance: (own, match) => ({ row: own, match }) },
      "../services/player-profile.js": await src("services/player-profile.js"),
      "../services/format.js": await src("services/format.js"),
      "../i18n/I18nProvider.jsx": { useI18n: () => ({ lang: "fr", locale: "fr-FR", t: (key) => key, td: (key, vars) => (key === "player.dialog.missingList" ? `manquent : ${vars.list}` : key) }) },
      "./UI.jsx": new Proxy({ Modal: ({ children }) => React.createElement("div", null, children) }, { get: (known, name) => known[name] ?? (name === "__esModule" ? true : () => null) }),
    };
    const { PlayerDialog } = await compile(file, new Proxy(own, { has: () => true, get: (known, name) => known[name] ?? nothing }));
    const html = renderToStaticMarkup(React.createElement(PlayerDialog));
    return [...html.matchAll(/manquent : ([^<]*)</g)].map((m) => m[1].split(", ").length);
  };
  const row = { id: "a_one", name: "Ein Spieler", minutes: 90, goals: 1, assists: 0, position: 105, statsReliable: true };
  const [unfollowed] = await line(row);
  assert.ok(unfollowed > 10, "the figures nobody has");
  const [followed] = await line({ ...row, xg: 0.4, shots: 3, shotsOnTarget: 1, touches: 40 });
  assert.ok(followed > 0 && followed < unfollowed, "the same line under what was measured");
  assert.deepEqual(await line({ ...row, minutes: 0 }), [], "he did not play: nothing is missing");
});
