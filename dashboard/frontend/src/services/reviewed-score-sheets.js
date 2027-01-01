// Match display only. Keep the underlying result and collection state intact.
// These adaptations of Wikipedia are CC BY-SA 4.0, with revision and author
// histories for every field in /data/league-goals-credits.txt.
import { validScorers } from "./historical-matches.js";
import { siteFile } from "./again.js";

const ids = new Set(
  (process.env.NEXT_PUBLIC_REVIEWED_MATCHES || "").split(","),
);
export const readSheets = () => siteFile("/data/reviewed-score-sheets.json");
export const reviewedCandidate = (match) =>
  ids.has(match.id) &&
  match.status === "finished" &&
  match.coverage?.notice === "result";

export function withReviewedSheet(match, file) {
  const sheet = file?.matches?.[match.id];
  if (
    !sheet ||
    !reviewedCandidate(match) ||
    match.detailCollected ||
    match.halfTime ||
    match.penalties ||
    match.shots?.length ||
    match.stats?.length ||
    match.events?.length ||
    match.lineups ||
    match.leagueId !== sheet.leagueId ||
    match.season !== sheet.season ||
    match.date !== sheet.date ||
    match.home?.id !== sheet.home ||
    match.away?.id !== sheet.away ||
    match.home.score !== sheet.score[0] ||
    match.away.score !== sheet.score[1] ||
    !validScorers(sheet)
  )
    return match;
  return { ...match, archive: { ...sheet, goals: reviewedGoals(sheet) } };
}

// The credited side benefits from the goal. The timeline expects the player's
// own side. A list without agreed minutes belongs on the score alone.
function reviewedGoals(sheet) {
  return (
    sheet?.goals?.map(({ side, name, minute, ownGoal, penalty }, id) => ({
      id,
      kind: "goal",
      player: name,
      minute,
      ownGoal,
      penalty,
      archived: true,
      side: ownGoal ? (side === "home" ? "away" : "home") : side,
    })) ?? []
  );
}
