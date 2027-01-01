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

test("SH-25: a restart goal cannot precede the scorer's playing time on his chart", async () => {
  const player = { id: "p", name: "Scorer" };
  const events = [
    { event_type: "substitution", minute: 46, period: null, player: { id: "other" }, sub_in_player: player },
    { event_type: "goal", minute: 45, period: "second_half", player },
  ];
  const { default: Sections } = await load({ events: { events } });
  const html = renderToStaticMarkup(React.createElement(Sections, { match: { id: "m" }, row: { playerId: player.id, starter: false } }));
  assert.match(html, /title="46′ /);
  assert.match(html, /title="45′ /);
  assert.deepEqual([...html.matchAll(/left:([\d.]+)%/g)].map(m => Number(m[1])), [50, 50, 50]);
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

test("a first-half goal without a minute comes before the second-half substitution, without a kickoff marker", async () => {
  const player = { id: "p" };
  const events = [
    { event_type: "substitution", player, minute: 66, period: "second_half" },
    { event_type: "goal", player, minute: null, period: "FirstHalf" },
  ];
  const { default: Sections, playerMoments } = await load({ events: { events } });
  const html = renderToStaticMarkup(React.createElement(Sections, { match: { id: "m" }, row: { playerId: "p" } }));
  assert.equal(html.split("⚽").length - 1, 1);
  assert.deepEqual(playerMoments(events, "p").map((m) => [m.kind, m.at]), [["goal", ""], ["off", "66′"]]);
  assert.match(html, /title="66′ /);
});

test("shot labels keep the figure and outcome without inventing a minute", async () => {
  const attempts = [null, 15].map((minute, id) => ({
    id, minute, event_type: "Goal", x: 97, y: 33, expected_goals: 0.35, player: { id: "p" },
  }));
  const { default: Sections } = await load({ shots: { periods: [{ period: "FirstHalf", shots: attempts }] } });
  const html = renderToStaticMarkup(React.createElement(Sections, { match: { id: "m" }, row: { playerId: "p" } }));
  assert.match(html, /<title>0,35 xG · but<\/title>/);
  assert.match(html, /<title>15′ · 0,35 xG · but<\/title>/);
});
