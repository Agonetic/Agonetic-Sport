import { test } from "node:test";
import assert from "node:assert/strict";
import { createHandler } from "../src/handler.mjs";
import {
  SLOTS,
  buildCongestion,
  buildMatchup,
  buildPlayerInsights,
  buildPreviewPayload,
  buildStyleAndTraits,
  buildXPos,
  percentileMap,
} from "../src/routes/match-preview.mjs";

function makeFixtureBundle(overrides = {}) {
  // Build a realistic 10-team league cohort for style & similar-sides tests
  const teams = [101, 102, 103, 104, 105, 106, 107, 108, 109, 110];
  const stylePercentiles = [];
  const metrics = [
    "ppda_approx", "duels_pct", "aerials_pct", "field_tilt_pct", "pass_accuracy_pct",
    "possession_pct", "directness_pct", "crosses_pm", "def_actions_adj", "fouls_pm",
    "yellow_pm", "xg_per_shot", "box_shots_pct", "set_share_pct",
  ];
  for (let ti = 0; ti < teams.length; ti++) {
    const tk = teams[ti];
    for (const mk of metrics) {
      // Distinct deterministic spread across teams
      let pct = Math.round(((ti + 1) / teams.length) * 90);
      if (tk === 101 && (mk === "possession_pct" || mk === "pass_accuracy_pct" || mk === "yellow_pm")) pct = 92;
      if (tk === 102 && (mk === "duels_pct" || mk === "aerials_pct" || mk === "fouls_pm" || mk === "def_actions_adj")) pct = 88;
      if (tk === 101 && mk === "fouls_pm") pct = 15;
      stylePercentiles.push({ team_key: tk, metric_key: mk, value: pct / 10, percentile: pct, covered_matches: 14 });
    }
  }

  // Generate round-robin finished matches among the 10 teams
  const editionMatches = [];
  for (let i = 0; i < teams.length; i++) {
    for (let j = i + 1; j < teams.length; j++) {
      const h = teams[i];
      const a = teams[j];
      editionMatches.push({
        home_team_id: h,
        away_team_id: a,
        home_score: h === 101 ? 2 : 1,
        away_score: a === 102 ? 2 : 1,
        home_score_ht: h === 102 ? 2 : 1,
        away_score_ht: a === 102 ? 1 : 0,
        home_xg: h === 101 ? 1.9 : 1.3,
        away_xg: a === 102 ? 1.6 : 1.0,
      });
    }
  }

  const defRows = [];
  for (const side of ["home", "away"]) {
    SLOTS.forEach((slot, idx) => {
      defRows.push({
        side,
        slot,
        matches: 14,
        goals: idx % 3,
        assists: idx % 2,
        gi: (idx % 3) + (idx % 2),
        xg: 0.4 * (idx + 1),
        xa: 0.2 * (idx + 1),
        xg_matches: 14,
        xt: null,
        xt_matches: 0,
      });
    });
  }

  return {
    match: {
      match_id: "m_2FVfvL",
      match_key: 42,
      season_id: 2026,
      competition_season_id: 7,
      comp_kind: "league",
      comp_name: "Premier League",
      home_team_id: "t_1LpqZD",
      away_team_id: "t_2MqrAE",
      home_team_key: 101,
      away_team_key: 102,
      home_name: "Arsenal",
      away_name: "Bournemouth",
      kickoff_at: "2026-12-12T15:00:00Z",
      status: "not_started",
      revision: 9,
    },
    forecast: { home_goals: 1.8, away_goals: 1.1, home_win: 0.53, draw: 0.25, away_win: 0.22, source: "base" },
    xpos: {
      sides: {
        home: { table_pos: 1, xpos: 2, xpts: 31.2, xpts_matches: 14, league_size: 20 },
        away: { table_pos: 8, xpos: 5, xpts: 24.8, xpts_matches: 14, league_size: 20 },
      },
      by_team: { t_1LpqZD: 2, t_2MqrAE: 5, t_3NrsBF: 1 },
    },
    congestion: [
      {
        side: "home",
        relation: "before",
        days_offset: 4,
        competition_name: "Champions League",
        opponent_name: "Real Madrid",
        venue: "away",
        kickoff_at: "2026-12-08T20:00:00Z",
      },
      {
        side: "away",
        relation: "after",
        days_offset: 3,
        competition_name: "EFL Cup",
        opponent_name: "Liverpool",
        venue: "home",
        kickoff_at: "2026-12-15T19:45:00Z",
      },
    ],
    attacking_zones: {
      home: { matches: 14, left: 147, centre: 86, right: 202, total: 435, source: "heatmaps" },
      away: { matches: 14, left: 130, centre: 62, right: 119, total: 311, source: "heatmaps" },
    },
    defensive_weak_spots: defRows,
    style_percentiles: stylePercentiles,
    style_advanced: [],
    edition_matches: editionMatches,
    players: [
      {
        player_id: "p_000001",
        side: "home",
        appearances: 14,
        starts: 13,
        minutes: 1140,
        team_matches: 14,
        goals: 8,
        assists: 4,
        xg: 7.4,
        xg_min: 1140,
        xa: 3.1,
        xa_min: 1140,
        probable_role: "starter",
        probable_share: 0.92,
        replaces_id: null,
        recent_starts: 5,
        recent_matches: 5,
        vs_matches: 4,
        vs_minutes: 330,
        vs_goals: 2,
        vs_assists: 1,
        vs_xg: 1.4,
        vs_xa: 0.5,
        vs_xgi_minutes: 330,
      },
      {
        player_id: "p_000002",
        side: "home",
        appearances: 10,
        starts: 10,
        minutes: 870,
        team_matches: 14,
        goals: 6,
        assists: 6,
        xg: 5.5,
        xg_min: 870,
        xa: 4.9,
        xa_min: 870,
        probable_role: "absent",
        probable_share: null,
        replaces_id: null,
        recent_starts: 2,
        recent_matches: 5,
        vs_matches: 0,
        vs_minutes: 0,
        vs_goals: 0,
        vs_assists: 0,
        vs_xg: null,
        vs_xa: null,
        vs_xgi_minutes: 0,
      },
    ],
    ...overrides,
  };
}

test("buildMatchup exposes xT only when both sides have >= 3 xT matches", () => {
  const bundle = makeFixtureBundle();
  bundle.defensive_weak_spots = bundle.defensive_weak_spots.map((r) => ({ ...r, xt: 0.85, xt_matches: 6 }));
  const m = buildMatchup(bundle);
  assert.deepEqual(m.availableMetrics, ["gi", "xg", "xt"]);
  assert.ok(m.defensive.home.xt.LW > 0);
});

test("each tactical rate identifies the defensive appearances in its denominator", () => {
  const bundle = makeFixtureBundle();
  for (const r of bundle.defensive_weak_spots) {
    r.xt = 0.85;
    r.xt_matches = r.side === "away" ? 6 : 8;
    r.xg_matches = r.side === "away" ? 9 : 12;
  }
  const { defensive, sampleMatches } = buildMatchup(bundle);
  assert.equal(sampleMatches, 14);
  assert.equal(defensive.away.xt.LW, 0.14);
  assert.deepEqual(defensive.home.samples, { gi: 14, xg: 12, xt: 8 });
  assert.deepEqual(defensive.away.samples, { gi: 14, xg: 9, xt: 6 });
  for (const row of bundle.defensive_weak_spots) row.xt_matches = 2;
  assert.equal(buildMatchup(bundle).defensive.home.samples.xt, undefined);
});

test("inverting a league rank complements its rounded percentile", () => {
  const values = Array.from({ length: 20 }, (_, i) => [i, i]);
  const ranks = percentileMap(values);
  const inverse = percentileMap(values, { invert: true });
  assert.equal(ranks.get(0), 3);
  assert.equal(inverse.get(0), 97);
  for (const [club, pct] of ranks) assert.equal(inverse.get(club) + pct, 100);
});

test("blended style axes are midrank percentiles of the league scores, including ties", () => {
  const bundle = makeFixtureBundle();
  for (const r of bundle.style_percentiles) {
    const rank = r.team_key - 101;
    if (r.metric_key === "pass_accuracy_pct") r.percentile = 95 - 10 * rank;
    if (r.metric_key === "possession_pct") r.percentile = 5 + 10 * rank;
    if (r.metric_key === "duels_pct" || r.metric_key === "aerials_pct") r.percentile = rank < 2 ? 80 : 35;
  }
  const axes = buildStyleAndTraits(bundle).style.axes;
  assert.deepEqual(axes.find((r) => r.key === "control"), { key: "control", homePct: 95, awayPct: 85 });
  assert.deepEqual(axes.find((r) => r.key === "physicality"), { key: "physicality", homePct: 90, awayPct: 90 });
});

test("the style badge follows the weakest displayed input, not xG, cards or a discarded fallback", () => {
  const bundle = makeFixtureBundle();
  const metrics = ["ppda_approx", "duels_pct", "field_tilt_pct", "crosses_pm"];
  bundle.style_percentiles = bundle.style_percentiles.filter((r) => metrics.includes(r.metric_key));
  for (const r of bundle.style_percentiles) r.covered_matches = 5;
  const before = buildStyleAndTraits(bundle).style;
  for (const team_key of [101, 102]) {
    for (const metric_key of ["xg_pm", "yellow_pm", "red_pm"]) {
      bundle.style_percentiles.push({ team_key, metric_key, percentile: 87, covered_matches: 9 });
    }
  }
  assert.equal(before.coveredMatches, 5);
  assert.deepEqual(buildStyleAndTraits(bundle).style, before);
  for (const r of bundle.style_percentiles) r.covered_matches = r.metric_key === "ppda_approx" ? 5 : 12;
  bundle.style_advanced = Array.from({ length: 10 }, (_, i) => ({
    team_id: i + 101, counterpress_5s: i, counterpress_n: i === 1 ? 6 : 10,
  }));
  const advanced = buildStyleAndTraits(bundle).style;
  assert.deepEqual([advanced.coveredMatches, advanced.settled], [6, false]);
  bundle.style_advanced[1].counterpress_n = 10;
  const settled = buildStyleAndTraits(bundle).style;
  assert.deepEqual([settled.coveredMatches, settled.settled], [10, true]);
  bundle.style_advanced.length = 5;
  assert.equal(buildStyleAndTraits(bundle).style.coveredMatches, 5);
});

test("the rival must itself qualify for its high-trait peers, ties at the cutoff included", () => {
  const bundle = makeFixtureBundle();
  bundle.style_percentiles = bundle.style_percentiles.filter((r) => r.metric_key === "crosses_pm");
  for (const r of bundle.style_percentiles) r.percentile = 5 + (r.team_key - 101) * 10;
  // 15 cannot describe wide clubs, nor can 55 when four other rivals rank higher.
  const rival = bundle.style_percentiles.find((r) => r.team_key === 102);
  const wide = () => buildStyleAndTraits(bundle).similarSides?.home.find((r) => r.trait === "wide");
  assert.equal(wide(), undefined);
  rival.percentile = 55;
  assert.equal(wide(), undefined);
  rival.percentile = 65;
  assert.equal(wide().matches, 5);
});

test("buildPlayerInsights computes rotation, EB probabilities, and excludes absent/departed players", () => {
  const bundle = makeFixtureBundle();
  bundle.players.push({
    player_id: "p_000003",
    side: "home",
    appearances: 8,
    starts: 7,
    minutes: 620,
    team_matches: 14,
    goals: 4,
    assists: 2,
    xg: 3.6,
    xg_min: 620,
    xa: 1.5,
    xa_min: 620,
    probable_role: null,
    probable_share: null,
    replaces_id: null,
    departed: true,
    recent_starts: 0,
    recent_matches: 5,
    vs_matches: 0,
    vs_minutes: 0,
    vs_goals: 0,
    vs_assists: 0,
    vs_xg: null,
    vs_xa: null,
    vs_xgi_minutes: 0,
  });
  const players = buildPlayerInsights(bundle);
  const p1 = players["home:p_000001"];
  assert.equal(p1.rotation, "low");
  assert.equal(p1.departed, false);
  assert.ok(p1.toScorePct > 0 && p1.toScorePct <= 85);
  assert.ok(p1.assistPct > 0 && p1.assistPct <= 75);
  assert.equal(p1.vsOpponent.matches, 4);
  assert.equal(p1.vsOpponent.xgiPer90, 0.52);

  const p2 = players["home:p_000002"];
  assert.equal(p2.probableRole, "absent");
  assert.equal(p2.toScorePct, null);
  assert.equal(p2.assistPct, null);
  assert.equal(p2.rotation, null);
  assert.equal(p2.vsOpponent, null);

  const p3 = players["home:p_000003"];
  assert.equal(p3.departed, true);
  assert.equal(p3.probableRole, "departed");
  assert.equal(p3.toScorePct, null);
  assert.equal(p3.assistPct, null);
  assert.equal(p3.rotation, null);
});

test("buildPlayerInsights preserves side identity when a player played for both clubs in the season", () => {
  const departedHome = {
    player_id: "p_transfer",
    side: "home",
    appearances: 6,
    starts: 5,
    minutes: 450,
    team_matches: 14,
    goals: 2,
    assists: 1,
    xg: 2.1,
    xg_min: 450,
    xa: 0.9,
    xa_min: 450,
    probable_role: null,
    probable_share: null,
    replaces_id: null,
    departed: true,
    recent_starts: 0,
    recent_matches: 5,
    vs_matches: 0,
    vs_minutes: 0,
    vs_goals: 0,
    vs_assists: 0,
    vs_xg: null,
    vs_xa: null,
    vs_xgi_minutes: 0,
  };
  const activeAway = {
    ...departedHome,
    side: "away",
    appearances: 7,
    starts: 7,
    minutes: 610,
    xg: 3.4,
    xg_min: 610,
    xa: 1.8,
    xa_min: 610,
    probable_role: "starter",
    probable_share: 0.9,
    departed: false,
    recent_starts: 5,
  };

  for (const pair of [
    [departedHome, activeAway],
    [activeAway, departedHome],
  ]) {
    const bundle = makeFixtureBundle({ players: pair });
    const players = buildPlayerInsights(bundle);
    assert.equal(players["home:p_transfer"].departed, true);
    assert.equal(players["home:p_transfer"].toScorePct, null);
    assert.equal(players["home:p_transfer"].assistPct, null);
    assert.equal(players["away:p_transfer"].departed, false);
    assert.ok(players["away:p_transfer"].toScorePct > 0);
    assert.ok(players["away:p_transfer"].assistPct > 0);
  }
});

test("buildXPos and buildCongestion gracefully handle empty inputs", () => {
  assert.equal(buildXPos({}), null);
  assert.deepEqual(buildCongestion({}), []);
  const xp = buildXPos(makeFixtureBundle());
  assert.equal(xp.home.delta, -1);
  assert.equal(xp.away.delta, 3);
  assert.equal(xp.byTeam.t_3NrsBF, 1);
});

test("GET /api/matches/{id}/preview serves payload with ETag and 304 support", async () => {
  const bundle = makeFixtureBundle();
  const handle = createHandler({
    read: async (sql) => {
      if (sql.includes("api.match_preview_bundle")) return [{ bundle }];
      return [];
    },
  });
  const res = await handle(new Request("https://api.test/api/matches/m_2FVfvL/preview?depth=full"));
  assert.equal(res.status, 200);
  const etag = res.headers.get("etag");
  assert.match(etag, /^W\/"match-preview-v1-[a-f0-9]{64}"$/);
  const json = await res.json();
  assert.equal(json.data.match_id, "m_2FVfvL");
  assert.ok(json.data.matchup);
  const matchup = json.data.matchup;
  assert.equal(matchup.attacking.home.channels.left.share + matchup.attacking.home.channels.centre.share + matchup.attacking.home.channels.right.share, 100);
  assert.equal(matchup.attacking.away.channels.left.share + matchup.attacking.away.channels.centre.share + matchup.attacking.away.channels.right.share, 100);
  assert.deepEqual(matchup.availableMetrics, ["gi", "xg"]);
  assert.equal(matchup.defensive.home.xt, null);
  assert.equal(matchup.defensive.away.xt, null);
  assert.ok(json.data.style);
  assert.equal(json.data.style.axes.length, 8);
  assert.equal(json.data.style.settled, true);
  assert.ok(json.data.similarSides.home.length >= 1);
  assert.ok(json.data.similarSides.away.length >= 1);
  for (const row of [...json.data.similarSides.home, ...json.data.similarSides.away]) {
    assert.ok(row.matches >= 2);
    assert.ok(row.ppg >= 0 && row.ppg <= 3);
  }
  assert.ok(json.data.players["home:p_000001"]);

  const res304 = await handle(
    new Request("https://api.test/api/matches/m_2FVfvL/preview?depth=full", {
      headers: { "If-None-Match": etag },
    }),
  );
  assert.equal(res304.status, 304);
});

test("D7: without its depth the preview keeps what everyone reads, and says nothing of the styles", async () => {
  const handle = createHandler({ read: async (sql) => (sql.includes("api.match_preview_bundle") ? [{ bundle: makeFixtureBundle() }] : []) });
  const ask = async (query) => {
    const res = await handle(new Request(`https://api.test/api/matches/m_2FVfvL/preview${query}`));
    return { status: res.status, etag: res.headers.get("etag"), data: res.status === 200 ? (await res.json()).data : null };
  };
  const open = await ask(""), full = await ask("?depth=full");
  assert.notEqual(open.etag, full.etag);
  const { matchup, style, similarSides, ...rest } = full.data;
  assert.ok(matchup && style && similarSides);
  assert.deepEqual(open.data, rest);
  for (const query of ["?depth=1", "?depth=", "?x=1"]) assert.equal((await ask(query)).status, 400, query);
});

test("GET /api/matches/{id}/preview returns 404 when match missing", async () => {
  const handle = createHandler({ read: async () => [{ bundle: null }] });
  const res = await handle(new Request("https://api.test/api/matches/m_2FVfvL/preview"));
  assert.equal(res.status, 404);
});

test("buildPreviewPayload degrades cleanly when optional analytics are empty", () => {
  const sparse = makeFixtureBundle({
    forecast: null,
    xpos: { sides: {}, by_team: {} },
    congestion: [],
    attacking_zones: {},
    defensive_weak_spots: [],
    style_percentiles: [],
    edition_matches: [],
    players: [],
  });
  const payload = buildPreviewPayload(sparse);
  assert.equal(payload.match_id, "m_2FVfvL");
  assert.equal(payload.xpos, null);
  assert.deepEqual(payload.congestion, []);
  assert.equal(payload.matchup, null);
  assert.equal(payload.style, null);
  assert.equal(payload.similarSides, null);
  assert.deepEqual(payload.players, {});
});
