import {
  shotBlocked,
  shotOnTarget,
  shotPeriod,
  SHOOTOUT,
} from "./match-shots.js";

export function shotOutcome(s) {
  if (s.isOwnGoal) return "Contre son camp";
  if (s.isGoal) return "But";
  if (shotBlocked(s)) return "Bloqué";
  if (s.type === "Post" || s.type === "post") return "Poteau";
  if (shotOnTarget(s)) return "Cadré sans but";
  if (["miss", "Miss", "MissedShots", "MissedShot"].includes(s.type))
    return "Non cadré";
  return "Résultat inconnu";
}

export { shotPosition, shotSituation } from "./match-shots.js";

/** Match by fixture before comparing appearance xG with map xG. The two
 * series need not agree even when every attempt has coordinates and xG. */
export function matchedShotGames(rows, shots) {
  const byGame = new Map();
  for (const shot of shots) {
    if (shot.isOwnGoal || !shot.matchId || shotPeriod(shot) === SHOOTOUT)
      continue;
    if (!byGame.has(shot.matchId)) byGame.set(shot.matchId, []);
    byGame.get(shot.matchId).push(shot);
  }
  const games = [];
  for (const row of rows) {
    const attempts = byGame.get(row.matchId) || [];
    if (
      !row.matchId ||
      !Number.isFinite(row.xg) ||
      row.shots !== attempts.length ||
      !attempts.every((s) => Number.isFinite(s.xg))
    )
      continue;
    games.push({
      ...row,
      attempts,
      mapXg: attempts.reduce((sum, s) => sum + s.xg, 0),
    });
  }
  return games.sort((a, b) => String(a.date).localeCompare(String(b.date)));
}
/**
 * What the strikes added to the chances: the sum of xGOT minus xG over the shots whose
 * two values are known. A shot off target or blocked is worth 0 after the strike; a shot
 * on target without an xGOT is left out, as is an own goal. Null without any such shot.
 */
export function strikeQuality(shots) {
  let value = 0,
    counted = 0,
    onTarget = 0;
  for (const shot of shots || []) {
    if (
      !shot ||
      shot.isOwnGoal ||
      !Number.isFinite(shot.xg) ||
      shotPeriod(shot) === SHOOTOUT
    )
      continue;
    const framed = shotOnTarget(shot);
    if (framed !== false && !Number.isFinite(shot.xgot)) continue;
    const after = framed === false ? 0 : shot.xgot;
    value += after - shot.xg;
    counted++;
    if (framed) onTarget++;
  }
  return counted ? { value, shots: counted, onTarget } : null;
}
