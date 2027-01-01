// Live match feed grouping and presentation (dashboard/frontend/src/services/match-live.js).
//
// Stage 1C failure modes and expected outcomes (written before the implementation):
//  M1 Plain 91'–105' events without period (minute=95, minuteAdded=null, period=null) during extra time
//     were filed under regular and rendered BELOW the "Prolongation" divider in newest-first order,
//     also skewing the start-of-ET 90' score → classified into extra when inExtra is true, rendered
//     ABOVE "Prolongation", and excluded from the "Prolongation" divider's 90' score.
//  M2 Second-half stoppage time 90+4' (minute=90, minuteAdded=4, period=null) during ET must stay in
//     regular (BELOW "Prolongation") and count toward the "Prolongation" divider's 90' score.
//  M3 Plain 93' (minute=93, minuteAdded=null, period=null) in a regular 90-minute match (inExtra=false)
//     must stay in regular with NO spurious "Prolongation" divider.
//  M4 Explicit period="second_half" at 95' during ET must stay in regular (BELOW "Prolongation") and
//     sort before explicit period="extra_time" events (e.g. 92' extra_time) so running scores stay coherent.
//  M5 First-ET-half stoppage 105+2' (minute=105, minuteAdded=2, period=null) during ET must go in extra
//     (ABOVE "Prolongation").
//  M6 inExtra inference: true when live.period is "extra_time" or "penalties", OR any event has
//     period === "extra_time", OR any event has period == null && minute > 105 (e.g., finished AET match
//     whose feed omitted period — both a 95' period=null and a 108' period=null event go in extra);
//     false when only minute <= 105 null-period events exist and live.period is not ET/penalties.
import test from "node:test";
import assert from "node:assert/strict";
import {
  cleanLivePlayerName,
  effectiveLiveMinute,
  liveEvents,
  liveEventsToLineupEvents,
  liveFeed,
  liveInsights,
  livePerformance,
  liveRunning,
  liveShootout,
  liveStatGroups,
  liveStatRows,
  liveStatus,
} from "../dashboard/frontend/src/services/match-live.js";

const MATCH = {
  id: "m_live01",
  home: { id: "t_home01", name: "Paris" },
  away: { id: "t_away01", name: "Lyon" },
};
const NAMES = new Map([
  ["p_h1", "Buteur Home"],
  ["p_a1", "Buteur Away"],
  ["p_h2", "Passeur Home"],
]);

const ev = (seq, extra) => ({
  seq,
  revision: seq,
  type: "goal",
  minute: 10,
  minuteAdded: null,
  period: null,
  teamId: MATCH.home.id,
  player: null,
  relatedPlayer: null,
  playerName: null,
  cancelled: false,
  ...extra,
});

test("the live score follows the clock when one event already includes the added minutes", () => {
  const early = ev(2, { minute: 92, minuteAdded: 2, period: "second_half" });
  const late = ev(1, { minute: 90, minuteAdded: 6, period: "second_half", teamId: MATCH.away.id });
  const line = liveEvents(baseLive({ events: [late, early], period: "second_half", score: {home: 1, away: 1} }), MATCH);
  assert.deepEqual(line.map(e => [e.minute, e.score]), [["90+2’", "1–0"], ["90+6’", "1–1"]]);
});

const baseLive = (overrides = {}) => ({
  match: MATCH.id,
  revision: 10,
  status: "in_play",
  provisional: false,
  minute: 98,
  minuteAdded: null,
  period: "extra_time",
  score: { home: 1, away: 2 },
  families: { score: "live", events: "live", stats: "live" },
  events: [],
  stats: [],
  ...overrides,
});

test("the clock stops before the stale boundary without a transient extra minute", () => {
  const updatedAt = "2030-01-01T10:00:00Z";
  const fixture = baseLive({minute:30,period:"first_half",updatedAt});
  const ticks = [179999,180000,180001].map(ms => effectiveLiveMinute(fixture, Date.parse(updatedAt)+ms));
  assert.deepEqual(ticks.map(t=>[t.minute,t.stale]), [[32,false],[32,false],[32,true]]);
});

test("an unattributed goal stops inferred scores, not the published half-time or final result", () => {
  const events=[ev(1,{minute:25,teamId:null}),ev(2,{minute:55,teamId:MATCH.away.id,period:"second_half"})];
  const fixture = baseLive({status:"finished",minute:90,period:"second_half",events,score:{home:1,away:1}});
  const rows = liveFeed(fixture,MATCH);
  assert.equal(rows.find(e=>e.seq===2).score,null);
  assert.equal(rows.find(e=>e.marker==="full_time").score,"1–1");
  assert.equal(rows.find(e=>e.marker==="half_time").score,undefined);
  const half = liveFeed({...fixture,status:"half_time",minute:45,period:"first_half",score:{home:1,away:0},events:events.slice(0,1)},MATCH);
  assert.equal(half.find(e=>e.marker==="half_time").score,"1–0");
  const cancelled = liveEvents({...fixture,events:[{...events[0],cancelled:true}, events[1]]},MATCH);
  assert.equal(cancelled[1].score,"0–1");
});

test("M1 & M2: during ET, 90+4' stays below Prolongation (counts in 90' score) while plain 95' renders above Prolongation", () => {
  const live = baseLive({
    period: "extra_time",
    minute: 98,
    score: { home: 1, away: 2 },
    events: [
      ev(1, { minute: 25, period: "first_half", teamId: MATCH.home.id, playerName: "A" }),
      ev(2, { minute: 90, minuteAdded: 4, period: null, teamId: MATCH.away.id, playerName: "B" }),
      ev(3, { minute: 95, minuteAdded: null, period: null, teamId: MATCH.away.id, playerName: "C" }),
    ],
  });
  const feed = liveFeed(live, MATCH, NAMES);
  const idx95 = feed.findIndex((r) => r.seq === 3);
  const idxEt = feed.findIndex((r) => r.marker === "extra_time");
  const idx904 = feed.findIndex((r) => r.seq === 2);
  const idxHt = feed.findIndex((r) => r.marker === "half_time");
  const idx25 = feed.findIndex((r) => r.seq === 1);
  const idxKo = feed.findIndex((r) => r.marker === "kickoff");

  assert.ok(idx95 >= 0 && idxEt > idx95, `plain 95' (${idx95}) must render ABOVE Prolongation (${idxEt}) in newest-first order`);
  assert.ok(idx904 > idxEt, `90+4' (${idx904}) must render BELOW Prolongation (${idxEt}) in newest-first order`);
  assert.ok(idxHt > idx904 && idx25 > idxHt && idxKo > idx25, "half-time, first-half goal, and kickoff stay ordered");
  assert.equal(feed[idxEt].label, "Prolongation");
  assert.equal(feed[idxEt].score, "1–1", "Prolongation divider shows exact 90' score (including 90+4', excluding 95')");
  assert.equal(feed[idx95].score, "1–2", "95' ET goal carries cumulative 1–2 score");
  assert.equal(feed[idx904].minute, "90+4’");
  assert.equal(feed[idx95].minute, "95’");
});

test("M3: plain 93' without period in a regular 90-minute match stays in regular with NO spurious Prolongation divider", () => {
  const live = baseLive({
    status: "in_play",
    period: null,
    minute: 94,
    score: { home: 2, away: 1 },
    events: [
      ev(1, { minute: 30, teamId: MATCH.home.id, playerName: "A" }),
      ev(2, { minute: 60, teamId: MATCH.away.id, playerName: "B" }),
      ev(3, { minute: 93, minuteAdded: null, period: null, teamId: MATCH.home.id, playerName: "C" }),
    ],
  });
  const feed = liveFeed(live, MATCH, NAMES);
  assert.equal(feed.some((r) => r.marker === "extra_time"), false, "period=null: must not show Prolongation");
  assert.equal(feed[0].seq, 3, "93' is the newest row");
  assert.equal(feed[0].score, "2–1");
});

test("M4: explicit period='second_half' at 95' during ET stays in regular below Prolongation and precedes 92' extra_time", () => {
  const live = baseLive({
    period: "extra_time",
    minute: 96,
    score: { home: 1, away: 2 },
    events: [
      ev(1, { minute: 95, minuteAdded: null, period: "second_half", teamId: MATCH.home.id, playerName: "Stoppage" }),
      ev(2, { minute: 92, minuteAdded: null, period: "extra_time", teamId: MATCH.away.id, playerName: "ET1" }),
      ev(3, { minute: 95, minuteAdded: null, period: null, teamId: MATCH.away.id, playerName: "ET2" }),
    ],
  });
  const feed = liveFeed(live, MATCH, NAMES);
  const idxEt2 = feed.findIndex((r) => r.seq === 3);
  const idxEt1 = feed.findIndex((r) => r.seq === 2);
  const idxMarker = feed.findIndex((r) => r.marker === "extra_time");
  const idxSecondHalf95 = feed.findIndex((r) => r.seq === 1);

  assert.ok(idxEt2 >= 0 && idxEt1 > idxEt2 && idxMarker > idxEt1, "both ET goals render above Prolongation");
  assert.ok(idxSecondHalf95 > idxMarker, "explicit second_half 95' renders below Prolongation");
  assert.equal(feed[idxMarker].score, "1–0", "90' score includes explicit second_half 95' only");
  assert.equal(feed[idxEt1].score, "1–1");
  assert.equal(feed[idxEt2].score, "1–2");

  // Reverse provider order: the chronological categories and running scores stay the same.
  const reversed = liveFeed(baseLive({
    period: "extra_time",
    events: [
      ev(3, { minute: 93, period: null, teamId: MATCH.away.id, playerName: "ET93" }),
      ev(2, { minute: 92, period: "extra_time", teamId: MATCH.away.id, playerName: "ET92" }),
      ev(1, { minute: 95, period: "second_half", teamId: MATCH.home.id, playerName: "SH95" }),
    ],
  }), MATCH, NAMES);
  assert.deepEqual(reversed.filter((r) => !r.marker).map((r) => [r.seq, r.score]), [[3, "1–2"], [2, "1–1"], [1, "1–0"]]);
  assert.equal(reversed.find((r) => r.marker === "extra_time")?.score, "1–0");
});

test("M5: 105+2' (minute=105, minuteAdded=2, period=null) during ET goes in extra above Prolongation", () => {
  const live = baseLive({
    status: "half_time",
    period: "extra_time",
    minute: 105,
    minuteAdded: 2,
    score: { home: 2, away: 1 },
    events: [
      ev(1, { minute: 80, period: "second_half", teamId: MATCH.home.id, playerName: "H1" }),
      ev(2, { minute: 88, period: "second_half", teamId: MATCH.away.id, playerName: "A1" }),
      ev(3, { minute: 105, minuteAdded: 2, period: null, teamId: MATCH.home.id, playerName: "H2" }),
    ],
  });
  const feed = liveFeed(live, MATCH, NAMES);
  const idx105 = feed.findIndex((r) => r.seq === 3);
  const idxMarker = feed.findIndex((r) => r.marker === "extra_time");
  assert.ok(idx105 >= 0 && idxMarker > idx105, "105+2' renders above Prolongation");
  assert.equal(feed[idx105].minute, "105+2’");
  assert.equal(feed[idxMarker].score, "1–1");
});

test("M6: inExtra inferred from null-period event > 105', explicit extra_time event, or penalties period", () => {
  // Finished AET match with live.period = null and a 108' null-period event -> both 95' and 108' go in extra!
  const finishedAet = baseLive({
    status: "finished",
    period: null,
    minute: 120,
    score: { home: 2, away: 1 },
    events: [
      ev(1, { minute: 70, period: null, teamId: MATCH.home.id, playerName: "H70" }),
      ev(2, { minute: 90, minuteAdded: 3, period: null, teamId: MATCH.away.id, playerName: "A90+3" }),
      ev(3, { minute: 95, period: null, teamId: MATCH.home.id, playerName: "H95" }),
      ev(4, { minute: 108, type: "yellow_card", period: null, teamId: MATCH.away.id, playerName: "Card108" }),
    ],
  });
  const feed = liveFeed(finishedAet, MATCH, NAMES);
  const idxFt = feed.findIndex((r) => r.marker === "full_time");
  const idx108 = feed.findIndex((r) => r.seq === 4);
  const idx95 = feed.findIndex((r) => r.seq === 3);
  const idxEt = feed.findIndex((r) => r.marker === "extra_time");
  const idx903 = feed.findIndex((r) => r.seq === 2);
  assert.ok(idxFt === 0 && idx108 > idxFt && idx95 > idx108 && idxEt > idx95 && idx903 > idxEt);
  assert.equal(feed[idxEt].score, "1–1");

  // Direct penalties with live.period === "penalties" and a plain 95' goal -> 95' in extra above Prolongation.
  const pens = baseLive({
    status: "in_play",
    period: "penalties",
    minute: 120,
    score: { home: 1, away: 1 },
    events: [
      ev(1, { minute: 95, period: null, teamId: MATCH.home.id, playerName: "H95" }),
      ev(2, { minute: 110, period: "extra_time", teamId: MATCH.away.id, playerName: "A110" }),
      ev(3, { minute: 120, type: "penalty_goal", period: "penalties", teamId: MATCH.home.id, playerName: "Pen1" }),
    ],
  });
  const penFeed = liveFeed(pens, MATCH, NAMES);
  const pPen = penFeed.findIndex((r) => r.marker === "penalties");
  const p110 = penFeed.findIndex((r) => r.seq === 2);
  const p95 = penFeed.findIndex((r) => r.seq === 1);
  const pEt = penFeed.findIndex((r) => r.marker === "extra_time");
  assert.ok(pPen === 0 && p110 > pPen && p95 > p110 && pEt > p95);
  assert.equal(penFeed[pEt].score, "0–0");
  assert.equal(penFeed[pPen].score, "1–1");
  assert.deepEqual(liveShootout(pens, MATCH, NAMES)?.score, "1–0");
});

test("M7: a goal and a cancelled event, with names and score, and the clock and statistics beside them", () => {
  const live = baseLive({
    period: "extra_time",
    events: [
      ev(1, { minute: 95, period: null, teamId: MATCH.home.id, player: "p_h1", relatedPlayer: "p_h2" }),
      ev(2, { minute: 97, period: null, teamId: MATCH.away.id, player: "p_a1", cancelled: true }),
    ],
    stats: [
      { teamId: MATCH.home.id, possessionPct: 58, totalShots: 12, shotsOnTarget: 5, corners: 6, fouls: 9 },
      { teamId: MATCH.away.id, possessionPct: 42, totalShots: 8, shotsOnTarget: 3, corners: 4, fouls: 11 },
    ],
  });
  const events = liveEvents(live, MATCH, NAMES);
  assert.equal(events.length, 2);
  assert.equal(events[0].type, "goal");
  assert.equal(events[0].name, "Buteur Home");
  assert.equal(events[0].detail, "Passe de Passeur Home");
  assert.equal(events[1].cancelled, true);
  assert.equal(events[1].score, null);
  assert.equal(liveRunning(live), true);
  assert.equal(liveStatus(live)?.period, "Prolongation");
  assert.equal(liveStatRows(live, MATCH)?.length, 5);
});

test("M8: TBD / placeholder scorer and assist names are stripped to null across live events, shootout and lineups", () => {
  for (const bad of ["TBD", "tbd", "T.B.D.", "TBC", "TBA", "To be decided", "Unknown", "Unknown Player", "N/A", "—", "-", "?", "  "]) {
    assert.equal(cleanLivePlayerName(bad), null, `expected placeholder ${JSON.stringify(bad)} -> null`);
  }
  for (const ok of ["Na", "Jo", "Son", "K. Mbappé", "T. Bakayoko", "Bradley Barcola"]) {
    assert.equal(cleanLivePlayerName(ok), ok, `expected real name ${JSON.stringify(ok)} preserved`);
  }

  const live = baseLive({
    period: "first_half",
    minute: 31,
    score: { home: 2, away: 0 },
    events: [
      ev(1, { minute: 18, period: "first_half", teamId: MATCH.home.id, playerName: "TBD", relatedPlayerName: "Assist by TBD" }),
      ev(2, { minute: 27, period: "first_half", teamId: MATCH.home.id, player: "p_h1", playerName: "tbd", relatedPlayerName: "Ousmane Dembélé" }),
      ev(3, { minute: 30, period: "penalties", type: "penalty_goal", teamId: MATCH.home.id, playerName: "TBD" }),
    ],
  });
  const events = liveEvents(live, MATCH, NAMES);
  assert.equal(events[0].name, null, "anonymous TBD goal has null name so UI shows 'But' only");
  assert.equal(events[0].detail, null, "'Assist by TBD' must not produce 'Passe de TBD'");
  assert.equal(events[1].name, "Buteur Home", "TBD playerName falls back to known lineup player name when player id exists");
  assert.equal(events[1].detail, "Passe de Ousmane Dembélé");

  const shootout = liveShootout(live, MATCH, NAMES);
  assert.equal(shootout.home[0].name, null, "shootout kick with TBD name becomes null");

  const lineupEvents = liveEventsToLineupEvents(live);
  assert.equal(lineupEvents.length, 1);
  assert.equal(lineupEvents[0].player.name, null, "liveEventsToLineupEvents strips TBD playerName");
});

test("M9: liveStatGroups splits Possession hero + Attack vs Play groups, and liveInsights derives non-duplicate live metrics", () => {
  const live = baseLive({
    period: "second_half",
    minute: 67,
    score: { home: 2, away: 1 },
    events: [
      ev(1, { minute: 22, type: "goal", period: "first_half", teamId: MATCH.home.id, playerName: "Barcola" }),
      ev(2, { minute: 64, type: "substitution", period: "second_half", teamId: MATCH.home.id, playerName: "Doué", relatedPlayerName: "Barcola" }),
      ev(3, { minute: 65, type: "yellow_card", period: "second_half", teamId: MATCH.away.id, playerName: "Cherki" }),
    ],
    stats: [
      {
        teamId: MATCH.home.id,
        possessionPct: 61, xg: 1.85, totalShots: 14, shotsOnTarget: 6, shotsInsideBox: 9,
        bigChances: 3, keeperSaves: 2, corners: 6, passes: 412, accuratePasses: 365, fouls: 8, yellowCards: 1, redCards: 0,
      },
      {
        teamId: MATCH.away.id,
        possessionPct: 39, xg: 0.72, totalShots: 7, shotsOnTarget: 3, shotsInsideBox: 4,
        bigChances: 1, keeperSaves: 4, corners: 3, passes: 268, accuratePasses: 215, fouls: 12, yellowCards: 2, redCards: 0,
      },
    ],
  });
  const rows = liveStatRows(live, MATCH);
  const { possession, groups } = liveStatGroups(rows);
  assert.equal(possession?.key, "BallPossesion");
  assert.deepEqual(groups.map((g) => g.key), ["attack", "play"]);
  assert.ok(groups[0].rows.some((r) => r.key === "expected_goals"));
  assert.ok(groups[1].rows.some((r) => r.key === "passes"));

  const chart = {
    start: { home: 0.334, draw: 0.334, away: 0.332 },
    end: { home: 0.664, draw: 0.168, away: 0.168 },
    goals: [
      { minute: 22, side: "home", label: "1–0", from: 0.33, to: 0.55 },
      { minute: 60, side: "home", label: "2–1", from: 0.42, to: 0.66 },
    ],
  };
  const lineups = { home: { formation: "4-2-3-1" }, away: { formation: "3-4-2-1" } };
  const insights = liveInsights(live, MATCH, { chart, lineups });
  assert.deepEqual(insights.probShift, { home: 33, away: -16 });
  assert.deepEqual(insights.turningPoint, { minute: 60, side: "home", label: "2–1", deltaPct: 24 });
  assert.deepEqual(insights.efficiency.map((e) => e.key), ["xgPerShot", "finishing", "shotAccuracy", "passAccuracy"]);
  assert.equal(Math.round(insights.efficiency[0].home * 100) / 100, 0.13);
  assert.equal(Math.round(insights.efficiency[1].home * 100) / 100, 0.15);
  assert.equal(insights.efficiency[2].home, 43);
  assert.equal(insights.efficiency[3].home, 89);
  assert.deepEqual(insights.subs, { home: 1, away: 0 });
  assert.deepEqual(insights.cards, { home: { yellow: 1, red: 0 }, away: { yellow: 2, red: 0 } });
  assert.deepEqual(insights.formations, { home: "4-2-3-1", away: "3-4-2-1" });

  // Zero-shots / empty stats safety: never divides by zero or emits NaN.
  const emptyStatsInsights = liveInsights(
    baseLive({
      score: { home: 0, away: 0 },
      events: [],
      stats: [
        { teamId: MATCH.home.id, totalShots: 0, shotsOnTarget: 0, xg: 0, passes: 0, accuratePasses: 0 },
        { teamId: MATCH.away.id, totalShots: 0, shotsOnTarget: 0, xg: 0, passes: 0, accuratePasses: 0 },
      ],
    }),
    MATCH,
  );
  assert.deepEqual(emptyStatsInsights.efficiency.map((e) => e.key), ["finishing"]);
  assert.equal(emptyStatsInsights.efficiency[0].home, 0);
});

// The card of a player opened while his match is played: the base has neither the score nor his figures yet, and showed
// « – » under the live score (iPhone, 28 December 2026).
//  PC1 The score and his goals and assists come from the feed.
//  PC2 A figure the base has stays the base's; once it has the score, the feed adds nothing.
//  PC3 His goals are said only when the feed names as many goals as the score counts, and only of a player who has played.
//  PC4 An own goal, a cancelled goal and a shoot-out are nobody's goals.
const liveCard = (more) => ({
  match: MATCH.id, status: "in_play", score: { home: 2, away: 1 }, families: { score: "live" },
  events: [
    ev(1, { player: "p_h1", relatedPlayer: "p_h2" }),
    ev(2, { type: "penalty_goal", player: "p_h1", relatedPlayer: "p_h3" }),
    ev(3, { type: "own_goal", player: "p_h2", teamId: MATCH.away.id }),
    ev(4, { player: "p_h1", cancelled: true }),
    ev(5, { type: "substitution", player: "p_h4", relatedPlayer: "p_h3" }),
  ],
  ...more,
});
const cardRow = (playerId, more) => ({ playerId, starter: true, goals: null, assists: null, xg: null, ...more });
const figuresOf = (playerId, more, live = liveCard()) => {
  const { row } = livePerformance(cardRow(playerId, more), MATCH, live);
  return [row.goals, row.assists];
};

test("PC1: the card of a match being played has the live score, his goals and his assists", () => {
  const { row, match } = livePerformance(cardRow("p_h1"), MATCH, liveCard());
  assert.deepEqual([match.home.score, match.away.score], [2, 1]);
  assert.equal(match.home.name, "Paris");
  assert.deepEqual([row.goals, row.assists, row.xg], [2, 0, null]);
  assert.deepEqual(figuresOf("p_h2"), [0, 1]);
  assert.deepEqual(figuresOf("p_h3"), [0, 0], "who won a penalty has no assist");
});

test("PC2: what the base has is kept", () => {
  assert.deepEqual(figuresOf("p_h1", { goals: 1, assists: 1 }), [1, 1]);
  const finished = { ...MATCH, home: { ...MATCH.home, score: 0 }, away: { ...MATCH.away, score: 0 } };
  const row = cardRow("p_h1");
  assert.deepEqual(livePerformance(row, finished, liveCard()), { row, match: finished });
  for (const live of [null, liveCard({ match: "m_other1" }), liveCard({ status: "scheduled" }), liveCard({ families: { score: "core" } })])
    assert.deepEqual(livePerformance(row, MATCH, live), { row, match: MATCH });
  assert.deepEqual(livePerformance(row, undefined, liveCard()), { row, match: undefined });
});

test("PC3: no figure is guessed", () => {
  // The feed counts a third goal of Paris and has not said whose.
  const late = liveCard({ score: { home: 3, away: 1 } });
  assert.deepEqual(figuresOf("p_h1", {}, late), [null, null]);
  assert.equal(livePerformance(cardRow("p_h1"), MATCH, late).match.home.score, 3);
  // A goal without a scorer.
  const unnamed = liveCard({ events: liveCard().events.map((e) => (e.seq === 2 ? { ...e, player: null } : e)) });
  assert.deepEqual(figuresOf("p_h1", {}, unnamed), [null, null]);
  // On the bench, then on the pitch.
  assert.deepEqual(figuresOf("p_h9", { starter: false }), [null, null]);
  assert.deepEqual(figuresOf("p_h4", { starter: false }), [0, 0]);
  // The feed has a state but no score yet.
  const unscored = liveCard({ score: null });
  assert.deepEqual(livePerformance(cardRow("p_h1"), MATCH, unscored), { row: cardRow("p_h1"), match: MATCH });
});

test("a score correction to the other side invalidates stale live figures until the events agree", () => {
  const corrected=liveCard({score:{home:1,away:2}});
  assert.deepEqual(figuresOf("p_h1",{},corrected), [null,null]);
  assert.deepEqual(figuresOf("p_h2",{goals:0},corrected), [0,null]);
  const uncredited=liveCard({events:liveCard().events.map(e=>e.seq===1?{...e,teamId:null}:e)});
  assert.deepEqual(figuresOf("p_h1",{},uncredited),[null,null]);
});

test("PC4: a shoot-out is no goal of the match", () => {
  const shootout = liveCard({ events: [...liveCard().events, ev(9, { type: "penalty_goal", player: "p_h1", period: "penalties" })] });
  assert.deepEqual(figuresOf("p_h1", {}, shootout), [2, 0]);
});
