/** The day a cup's knock-out round began: the players' read takes dates, and people name a round. */
import { stageKind } from "../../../../dashboard/shared/tournament-stages.js";
import { fixtures } from "./population.mjs";
import { ToolRefusal } from "./scope.mjs";

const ROUNDS = { seiziemes: ["r32", "les seizièmes de finale"], huitiemes: ["r16", "les huitièmes de finale"], quarts: ["quarter", "les quarts de finale"], demies: ["semi", "les demi-finales"], finale: ["final", "la finale"] };
const ORDER = Object.values(ROUNDS).map(([stage]) => stage);
const seasonBefore = (label) => label.replace(/\d+/g, (year) => String(Number(year) - 1));

/**
 * `season`: the one asked; when nobody asked for one (`isAsked` false) and the round is still to come, the one before.
 * Gives { season, day, early, instead }: `instead` says so when it is the one before, and `early` counts the matches of
 * an earlier round played on that day or later, which dates alone cannot leave out (a World Cup starts a round the day
 * the last one ends).
 */
export async function roundStart(read, competition, season, round, { isAsked }) {
  const [stage, words] = ROUNDS[round];
  const seasons = isAsked ? [season] : [season, seasonBefore(season)];
  for (const label of seasons) {
    const played = await fixtures(read, { leagues: competition.id, season: label, status: "played", order: "desc" });
    const days = played.filter((m) => stageKind(m.round_name) === stage).map((m) => m.date);
    if (!days.length) continue;
    const day = days.reduce((a, b) => (a < b ? a : b));
    const isEarlier = (m) => {
      const kind = stageKind(m.round_name);
      return kind !== "third" && ORDER.indexOf(kind) < ORDER.indexOf(stage);
    };
    return {
      season: label,
      day,
      early: played.filter((m) => m.date >= day && isEarlier(m)).length,
      instead: label === season ? null : `Aucun match joué en ${season} pour ${words} : la saison lue est ${label}.`,
    };
  }
  throw new ToolRefusal(`Agonetic n'a aucun match joué pour ${words} de ${competition.name} en ${seasons.join(" ni en ")}.`);
}
