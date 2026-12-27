// What a comparison of players reads of the others: those of each one's role, with the minutes it counts them from.
// It read every player of his competitions, all roles and one minute included: 2,479 for the Champions League and
// Ligue 1 on 27 December 2026 (3.7 MB, 4.1 s), of which a forward was compared with 249. docs/audits/2026-12-27/FAILURE_MODES_PROFILES.md.
import { cohortGroupParams } from "./compact-reads.js";

/**
 * For each of `actors` ({ scope, group, minutes }: the competitions he is compared in, his role group and his minutes
 * there, null when unknown), what narrows the read of his peers, or null for everyone.
 *
 * Two players of one role in the same competitions share one read, whole for both or for neither: their two clouds are
 * drawn as one only when they are the same players (duel-impact.js). One who has not played `minMinutes` is not in the
 * narrow read: his own figures would be missing, so his role is read whole.
 */
export function peerNeeds(manifest, actors, minMinutes) {
  return actors.map((actor) => {
    const role = cohortGroupParams(manifest, actor?.group);
    if (!Object.keys(role).length) return null;
    const enough = actors.every(
      (other) =>
        other?.scope !== actor.scope ||
        other.group !== actor.group ||
        other.minutes >= minMinutes,
    );
    return { role, minTotalMinutes: enough ? minMinutes : 0 };
  });
}
