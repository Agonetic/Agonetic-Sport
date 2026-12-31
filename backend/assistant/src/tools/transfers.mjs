/**
 * « Et si Mbappé signait à Arsenal ? » : what the site's own estimates say of a player in another club, or missing from his
 * own, then that club's season played again with the level it gains or loses (scenarios.mjs). It reads « S'il signe là »
 * (/api/forecasts/signing) and the swap of two players (/api/forecasts/swap), and measures nothing itself.
 * FAILURE_MODES.md, section 9.
 */
import { z } from "zod";
import { chanceAt } from "../../../../dashboard/frontend/src/services/transfer.js";
import { club as clubName, player } from "./inputs.mjs";
import { optional } from "./players.mjs";
import { actorSeason } from "./population.mjs";
import { replaySeason } from "./replay.mjs";
import { chartOfShift, clubsOf, compare, leagueOf, lineOf, seasonToReplay } from "./scenarios.mjs";
import { seasonOf, ToolRefusal } from "./scope.mjs";
import { clubOf, doubtOf, playerOf } from "./search.mjs";
import { clean, pages, reservedNote, round } from "./shape.mjs";

/** The most players one read of /api/forecasts/swap compares. */
const CANDIDATES_MAX = 20;
const STATS = {
  goals: "buts", shots: "tirs", box_touches: "ballons_dans_la_surface", key_passes: "passes_cles", assists: "passes_decisives", dribbles: "dribbles",
  passes: "passes", final_third_passes: "passes_dernier_tiers", tackles: "tacles", interceptions: "interceptions",
};
const byMinutes = (a, b) => b.minutes - a.minutes;

/** A club's players this season, those who played the most first. */
async function rosterOf(club, season, read) {
  const { data } = await read("/api/read/players", { playedFor: club, season, sort: "minutes", direction: "desc", page: 1, limit: 60 });
  return data.players.map((p) => ({ id: p.id, name: p.name, position: p.position, minutes: p.profile?.minutes ?? 0 })).sort(byMinutes);
}

/**
 * The club's players of his role with enough minutes to be compared, those who play the most first, each with what he is
 * worth beside him (`worth`, in points a season: the more, the better), and how many of them start together (`starters`).
 */
async function rolemates(who, club, season, read) {
  const roster = await rosterOf(club, season, read);
  const others = roster.filter((p) => p.id !== who).slice(0, CANDIDATES_MAX);
  if (!others.length) return { roster, mates: [], starters: 1 };
  const { swaps } = (await optional(read("/api/forecasts/swap", { season, out: who, candidates: others.map((p) => p.id).join(",") }))) ?? { swaps: [] };
  const mates = others.flatMap((p, i) => (swaps[i]?.estimate ? [{ ...p, worth: swaps[i].estimate.pointsPerSeason }] : []));
  const his = roster.find((p) => p.id === who)?.minutes ?? 0;
  const played = mates.reduce((total, p) => total + p.minutes, his);
  return { roster, mates, starters: Math.max(1, Math.round(played / Math.max(1, roster[0]?.minutes ?? 0))) };
}

/** Whose place he takes: of those who start in his role, the least good. */
const displaced = ({ mates, starters }) => mates.slice(0, starters).sort((a, b) => a.worth - b.worth)[0] ?? null;
/** Who takes his: the first of his role who does not start already. */
const understudy = ({ mates, starters }) => mates[starters - 1] ?? null;

const swap = (season, out, into, read) => optional(read("/api/forecasts/swap", { season, out, in: into }));

/** The club he played for last, his national team apart. */
async function clubOfPlayer(id, season, read) {
  const data = await optional(actorSeason(read, "player", { player: id, season }));
  const [last] = (data?.appearances ?? []).filter((a) => !a.teamIsNational && a.teamId).sort((a, b) => String(b.date).localeCompare(String(a.date)));
  return last ? { id: last.teamId, name: last.team } : null;
}

/** What « S'il signe là » says of him at `club`: his chance to start, at his usual price, and his figures here and there. */
function signingAt({ player: who, clubs = [], stats = [], now = [], fee, best }, club) {
  const there = clubs.find((c) => c.id === club);
  if (!who || !there) return null;
  const chance = (c) => chanceAt(fee, c.z, who.price);
  const strongest = clubs.find((c) => c.id === best);
  return clean({
    chance_d_etre_titulaire_pourcent: chance(there),
    par_90_minutes: Object.fromEntries(
      stats.slice(0, 4).map((stat, i) => {
        const [expected, low, high] = there.to[i];
        return [STATS[stat], { aujourd_hui: round(now[i], 2), la_bas: round(expected, 2), entre: [round(low, 2), round(high, 2)] }];
      }),
    ),
    club_le_plus_fort_ou_il_serait_titulaire: strongest && strongest.id !== club ? { club: strongest.name, chance_pourcent: chance(strongest) } : null,
  });
}

/** The change of level of one club, as the model reads it. */
const effectOf = (answer, matches) =>
  clean({ elo: round(answer.estimate.elo, 1), points_par_match: round(answer.estimate.pointsPerMatch, 2), points_sur_une_saison_entiere: round(answer.estimate.pointsPerMatch * matches, 1) });

export const simuler_transfert = {
  title: "Et si ? Un transfert, une absence",
  isDrawable: true,
  description:
    "« Et si Mbappé signait à Arsenal ? » Sa chance d'y être titulaire et ses chiffres là-bas (cinq grands championnats), puis ce que le club gagne avec lui à la place d'un joueur du même poste, et la fin de saison rejouée. Sans club : ce que son club perd s'il part ou se blesse. À appeler pour toute question « et si » sur un joueur. Ce sont des estimations, pas une rumeur ni un conseil de pari.",
  input: z.strictObject({
    joueur: player,
    club: clubName.optional().describe("Le club où il irait ; sans lui, son club joue sans lui"),
    a_la_place_de: player.optional().describe("Le joueur dont il prend la place, si la question le dit"),
  }),
  async run({ joueur, club: named, a_la_place_de: instead }, { read, catalogue, draw }) {
    const known = await catalogue(read);
    const { label } = seasonOf(known);
    const [who, meant] = await Promise.all([playerOf(joueur, undefined, { read, catalogue }), named ? clubOf(named, undefined, { read, catalogue }) : null]);
    const [signing, home] = await Promise.all([optional(read("/api/forecasts/signing", { player: who.id })), clubOfPlayer(who.id, label, read)]);
    if (!home) throw new ToolRefusal(`Aucun match de ce joueur avec un club en ${label} chez Agonetic.`);
    if (meant?.id === home.id) throw new ToolRefusal(`Il joue déjà à ${home.name}.`);
    const [there, here] = await Promise.all([meant && rolemates(who.id, meant.id, label, read), rolemates(who.id, home.id, label, read)]);
    let taken = there && displaced(there);
    if (there && instead) {
      const { id } = await playerOf(instead, undefined, { read, catalogue }, named);
      taken = there.mates.find((p) => p.id === id);
      if (!taken) throw new ToolRefusal("Ces deux joueurs ne se comparent pas : il faut le même poste et assez de minutes sur deux saisons.", { joueurs_du_meme_poste: there.mates.slice(0, 5).map((p) => p.name) });
    }
    const next = understudy(here);
    const league = await leagueOf(meant?.id ?? home.id, known, read);
    const [gain, loss, season] = await Promise.all([
      taken && swap(label, taken.id, who.id, read),
      next && swap(label, who.id, next.id, read),
      seasonToReplay(league, known, read),
    ]);
    const { start, projection, missing } = season;
    const plays = (id) => projection.teams.some((t) => t.id === id);
    const levels = new Map([[meant?.id, gain], [home.id, loss]].filter(([id, answer]) => id && plays(id) && answer?.estimate).map(([id, answer]) => [id, answer.estimate.elo]));
    const concerned = [...(meant ? [meant.id] : []), ...(plays(home.id) ? [home.id] : [])];
    const isMeasured = levels.has(meant?.id ?? home.id);
    const result = isMeasured && compare(season, replaySeason(start, { levels }));
    if (isMeasured) draw?.(chartOfShift(season, result, concerned));
    const his = here.roster.find((p) => p.id === who.id);
    const place = (id) => start.index.get(id);
    const matches = (id) => (plays(id) ? start.played[place(id)] + start.left[place(id)] : 2 * (projection.teams.length - 1));
    const person = (p) => p && clean({ id: p.id, nom: p.name, poste: p.position, minutes_cette_saison: p.minutes, page: pages.player(p.id) });
    return clean({
      saison: label,
      joueur: clean({ ...person(his ?? { id: who.id }), club: home.name }),
      homonymes: [...who.others, ...(meant ? doubtOf(meant).homonymes : [])],
      nom_approchant: meant && doubtOf(meant).nom_approchant,
      ...(meant && {
        club: clean({ id: meant.id, nom: projection.teams.find((t) => t.id === meant.id)?.name ?? named, page: pages.club(meant.id) }),
        la_bas: signing && signingAt(signing, meant.id),
        a_la_place_de: person(taken),
        ce_que_le_club_gagne: gain?.estimate && effectOf(gain, matches(meant.id)),
      }),
      son_club_sans_lui: loss?.estimate && (!meant || plays(home.id)) ? clean({ club: home.name, remplace_par: person(next), ce_que_le_club_gagne: effectOf(loss, matches(home.id)) }) : null,
      fin_de_saison: isMeasured
        ? { competition: league.name, hypothese: `à partir d'aujourd'hui, il ${meant ? "joue tous les matchs de championnat là-bas" : "ne joue plus aucun match de championnat"}`, clubs: clubsOf(result, concerned).map((c) => lineOf(c, concerned.includes(c.id))), page: pages.competition(league.id, label) }
        : null,
      remarque: isMeasured ? "Sans temps d'adaptation ni changement de jeu : un ordre de grandeur, un seul joueur pesant peu sur une équipe." : "Effet sur le club non mesuré : il faut un joueur du même poste, et assez de minutes sur deux saisons pour les deux.",
      reserve: isMeasured ? reservedNote("Chances de titre, de podium, de montée ou de relégation", missing) : null,
    });
  },
};
