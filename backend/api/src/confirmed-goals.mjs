// The prediction row only has the clock, side and sequence number. For a
// repeated goal, check both lists together in one snapshot, through the same
// public views as the match sheet. A grouped request pays once per season.
export const GOAL_READS = ["api.match_detail_fixtures", "api.match_family_coverage", "api.match_event_rows", "api.match_shots"];
const EVIDENCE = `SELECT m.id AS match_id, f.home_raw_team_id AS home, f.away_raw_team_id AS away,
    f.score_home, f.score_away,
    (SELECT json_agg(g ORDER BY g.seq) FROM (
      SELECT e.seq, e.minute, e.minute_added, e.period, e.team_id, e.player_id, e.is_own_goal,
             e.is_penalty, e.score_home, e.score_away
      FROM api.match_event_rows e WHERE e.season_id=$1::smallint AND e.match_id=m.id
        AND e.event_type='goal' AND e.period IS DISTINCT FROM 'penalties') g) AS goals,
    (SELECT json_agg(x ORDER BY x.shot_no) FROM (
      SELECT s.shot_no, s.minute, s.minute_added, s.period, s.team_public_id AS team_id,
             s.player_public_id AS player_id, s.is_own_goal, s.situation
      FROM api.match_shots s WHERE s.season_id=$1::smallint AND s.match_id=m.id
        AND s.is_goal AND s.period IS DISTINCT FROM 'penalties') x) AS shots
  FROM unnest($2::int[]) m(id)
  JOIN LATERAL (SELECT home_raw_team_id, away_raw_team_id, score_home, score_away FROM api.match_detail_fixtures
    WHERE season_id=$1::smallint AND match_id=m.id AND status='finished' AND home_team_id<>away_team_id LIMIT 1) f ON true
  JOIN LATERAL (SELECT 1 FROM api.match_family_coverage
    WHERE season_id=$1::smallint AND match_id=m.id AND events='ok' AND shots='ok' LIMIT 1) c ON true`;

const added = (e) => e.minute_added ?? e.added ?? 0;
const sameClock = (a, b) => a.period === b.period && a.minute === b.minute && added(a) === added(b);
const sameScore = (a, b) => a.score_home === b.score_home && a.score_away === b.score_away;
const period = { first_half: 1, second_half: 2, extra_time: 3 };
const compareClock = (a, b) => period[a.period] - period[b.period] || a.minute - b.minute || added(a) - added(b);

function repeatedGoal(e, index, goals) {
  const prior = goals[index - 1];
  if (!prior || !sameClock(prior, e)) return false;
  // The prediction has no running score. The full sheet will check it.
  if (e.kind === "goal") return e.side === prior.side;
  return e.team_id === prior.team_id && sameScore(e, prior);
}

// Do not filter an older list if a correction arrived between statements.
function sameEvent(original, e, side) {
  if (original.seq !== e.seq || !sameClock(original, e)) return false;
  if (original.kind === "goal") return original.side === side;
  return original.team_id === e.team_id && original.player_id === e.player_id && sameScore(original, e) &&
    original.is_own_goal === e.is_own_goal && original.is_penalty === e.is_penalty;
}

// Goal teams are credited sides. A shot belongs to the player who took it,
// so a flagged own goal has to match a shot from the opposite side.
function confirms(shot, e, { home, away }) {
  const opposite = e.team_id === home ? away : home;
  return sameClock(shot, e) && shot.player_id === e.player_id && shot.team_id === (e.is_own_goal ? opposite : e.team_id) &&
    Boolean(shot.is_own_goal) === Boolean(e.is_own_goal) && (shot.situation === "penalty") === Boolean(e.is_penalty);
}

function rejectedClaims(source, sheet) {
  const { home, away, goals, shots } = sheet;
  if (!home || !away || home === away || !sameScore(source, sheet) ||
      goals?.length !== source.goals.length || shots?.length !== sheet.score_home + sheet.score_away) return;
  const slots = [];
  let h = 0, a = 0;
  for (const [i, e] of goals.entries()) {
    const side = e.team_id === home ? "home" : e.team_id === away ? "away" : null;
    if (!side || !e.player_id || !period[e.period] || !(e.minute > 0) || added(e) < 0 ||
        !sameEvent(source.goals[i], e, side)) return;

    const prev = goals[i - 1];
    if (prev && sameScore(prev, e)) {
      if (e.team_id !== prev.team_id || !sameClock(prev, e)) return;
      slots.at(-1).push(e);
    } else {
      // The score *before* each goal tells two goals in one minute apart.
      if (e.score_home !== h || e.score_away !== a || (prev && compareClock(prev, e) > 0)) return;
      if (side === "home") h++;
      else a++;
      slots.push([e]);
    }
  }
  if (h !== sheet.score_home || a !== sheet.score_away) return;
  const used = new Set(), reject = new Set();
  for (const claims of slots) {
    const matches = claims.flatMap((e) => shots.filter((s) => confirms(s, e, sheet)).map((s) => [e, s]));
    if (matches.length !== 1) return;
    const [[scorer, shot]] = matches;
    if (used.has(shot)) return;
    used.add(shot);
    for (const e of claims) if (e !== scorer) reject.add(e.seq);
  }
  return reject;
}

/** Replacement lists only for completed matches with a fully explained surplus. */
export async function confirmedEvents(read, matches) {
  const seasons = new Map(), corrected = new Map();
  for (const match of matches) {
    const { season_id, match_id, score_home, score_away, status, events } = match;
    if (status !== "finished" || score_home == null || score_away == null || !events?.length) continue;
    // A sheet already knows its coverage. Predictions check it in the statement.
    if (match.shots !== undefined && match.shots !== "ok") continue;
    const goals = events.filter((e) => (e.kind ?? e.event_type) === "goal" && e.period !== "penalties");
    if (goals.length <= score_home + score_away || !goals.some(repeatedGoal)) continue;
    if (!seasons.has(season_id)) seasons.set(season_id, new Map());
    seasons.get(season_id).set(match_id, { ...match, goals });
  }
  for (const [season, games] of seasons) {
    for (const sheet of await read(EVIDENCE, [season, [...games.keys()]])) {
      const match = games.get(sheet.match_id);
      const rejected = rejectedClaims(match, sheet);
      if (rejected?.size) corrected.set(sheet.match_id, match.events.filter((e) => !rejected.has(e.seq)));
    }
  }
  return corrected;
}
