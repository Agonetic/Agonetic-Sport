/* What one shot says, for the pages that count shots without drawing them: apart from match-shots.js, whose texts would
 * otherwise be copied into each of their chunks. */

/** Some summaries only carry the score and xG. A non-goal alone says nothing about the target. */
export function shotOnTarget(s) {
  if (
    s.isOwnGoal ||
    s.isBlocked ||
    s.type === "BlockedShot" ||
    s.type === "Blocked"
  )
    return false;
  if (s.isGoal) return true;
  if (typeof s.isOnTarget === "boolean") return s.isOnTarget;
  if (s.type === "AttemptSaved") return true;
  if (
    ["Miss", "miss", "MissedShots", "MissedShot", "Post", "post"].includes(
      s.type,
    )
  )
    return false;
  if (Number.isFinite(s.xgot) && s.xgot > 0 && s.xgot <= 1) return true;
  return null;
}

const BASE = {
  first_half: "FirstHalf",
  second_half: "SecondHalf",
  extra_time: "ExtraTime",
  extra_first_half: "ExtraFirstHalf",
  extra_second_half: "ExtraSecondHalf",
  penalties: "Penalties",
};

/** A shot's period in the family's spelling, whichever it came in; null without one. */
export const shotPeriod = (shot) =>
  shot?.period ? BASE[shot.period] || shot.period : null;
