/**
 * What a match dossier is made of: the figures of one match to come, read once from the public API. `content` is what
 * the page draws and `told` what the model writes from; both hold public figures alone, whatever the plan of whoever
 * asked, because the page is then shared with anyone. The paid half of the forecast (exact scores, expected goals) is
 * never read here. Failure modes: FAILURE_MODES.md, section 10.
 *
 * Who is absent stays out of both: that list is Transfermarkt's, which no text of ours may be written from. It is read
 * only to leave an absent player out of the key players, and the page shows the site's own list, as it is that day.
 */
import { clubSummary } from "../../../../dashboard/frontend/src/services/club-analysis.js";
import { clubLabel } from "../../../../dashboard/frontend/src/services/club-names.js";
import { seasonGrade } from "../../../../dashboard/frontend/src/services/grades.js";
import { optional } from "../tools/players.mjs";
import { byKickoff, fixtures } from "../tools/population.mjs";
import { seasonOf, ToolRefusal } from "../tools/scope.mjs";
import { clean, recordOf, round } from "../tools/shape.mjs";

/** A change of what a dossier holds: those already kept are written again instead of read. */
export const FACTS_VERSION = 2;
export const SIDES = ["home", "away"];
/** The last matches of a club, whose results and shots are drawn, and the meetings listed. */
export const FORM = 6;
const MEETINGS = 5;
/** Minutes with the club from which a player's season says something. */
const PLAYER_MINUTES = 300;
/** The box of a 105 × 68 pitch, in shares of its length and width. */
const BOX = { x: 1 - 16.5 / 105, y: 20.16 / 68 };

const opposite = { home: "away", away: "home" };
const sum = (rows, of) => rows.reduce((total, row) => total + of(row), 0);
/** The source's own spelling, where it is wrong. */
const COMPETITIONS = { "Trophee Champions": "Trophée des champions" };
const competitionName = (name) => COMPETITIONS[name] ?? name;
const share = (part, whole) => (whole ? Math.round((100 * part) / whole) : null);

/** A match as the club's season gives it, in the shape `clubSummary` takes. */
const seasonOfClub = (read, team, season) =>
  optional(read("/api/read/club", { team, season, leagues: "all", detail: "preview", include: "appearances", played: 1, page: 1, limit: 100 })).then((body) => body?.data ?? null);

const isGoal = (shot) => shot.event_type === "Goal" && !shot.is_own_goal;
const isTaken = (shot) => !shot.is_own_goal;
const takenBy = (shots, team) => shots.filter((shot) => isTaken(shot) && shot.team_id === team);
const concededBy = (shots, team) => shots.filter((shot) => isTaken(shot) && shot.team_id !== team);
const xgOf = (shots) => sum(shots, (shot) => shot.expected_goals);

/**
 * The shots of one of the club's matches, a shootout's left out; null unless each has its xG and every goal of the score
 * is among them. An own goal is nobody's shot and has no xG. The source has no shot of an extra time: its goals miss.
 */
async function shotsIn(read, { match, scoreFor, scoreAgainst }, id) {
  const body = await optional(read(`/api/matches/${match.id}/shots`));
  const shots = (body?.data?.periods ?? []).filter((p) => p.period !== "Penalties").flatMap((p) => p.shots ?? []);
  const scored = (isOurs) => shots.filter((shot) => (isGoal(shot) ? (shot.team_id === id) === isOurs : shot.is_own_goal && (shot.team_id === id) !== isOurs)).length;
  const isWhole = shots.length && shots.filter(isTaken).every((shot) => Number.isFinite(shot.expected_goals)) && scored(true) === scoreFor && scored(false) === scoreAgainst;
  return isWhole ? shots : null;
}

/** The last matches; `shots`: those of each (shotsIn). A match the source gives no club's xG of, a cup's, takes its shots'. */
function formOf(forms, shots, id) {
  return forms.map(({ match, side, result, scoreFor, scoreAgainst }, i) => {
    const opponent = match[opposite[side]];
    const isMeasured = match.coverage?.teamStatsReliable !== false && [match[side].xg, opponent.xg].every(Number.isFinite);
    const [xgFor, xgAgainst] = isMeasured ? [match[side].xg, opponent.xg] : shots[i] ? [xgOf(takenBy(shots[i], id)), xgOf(concededBy(shots[i], id))] : [];
    return clean({
      match: match.id,
      date: match.date,
      competition: competitionName(match.league),
      venue: side,
      opponent: clean({ id: opponent.id, name: opponent.name, imageUrl: opponent.imageUrl }),
      for: scoreFor,
      against: scoreAgainst,
      result: { V: "win", N: "draw", D: "loss" }[result],
      xgFor: round(xgFor, 2),
      xgAgainst: round(xgAgainst, 2),
    });
  });
}

/** One shot as the page draws it: [length, width, xG, goal?, player, match], places in shares of the pitch, or null without its place. */
function shotOf(shot, players, at) {
  const [x, y] = [shot.x / 105, shot.y / 68];
  if (!(x >= 0 && x <= 1 && y >= 0 && y <= 1) || shot.is_own_goal) return null;
  const name = shot.player?.name ?? "";
  let player = players.indexOf(name);
  if (player < 0) player = players.push(name) - 1;
  return [round(x, 3), round(y, 3), round(shot.expected_goals, 2) ?? 0, shot.event_type === "Goal" ? 1 : 0, player, at];
}

const totalsOf = (shots, matches) => ({
  perMatch: round(shots.length / matches, 1),
  goals: shots.filter(isGoal).length,
  xg: round(xgOf(shots), 1),
  xgPerShot: shots.length ? round(xgOf(shots) / shots.length, 2) : null,
  inBox: share(shots.filter((shot) => shot.x / 105 >= BOX.x && Math.abs(shot.y / 68 - 0.5) <= BOX.y).length, shots.length),
});

/** The shots of the same matches as the form's, those measured; null under three of them. `shots`: as in formOf. */
function shotsOf(forms, shots, id) {
  const measured = forms.map(({ match }, i) => ({ match, shots: shots[i] })).filter((one) => one.shots);
  if (measured.length < 3) return null;
  const players = [];
  return {
    matches: measured.map(({ match }) => ({ match: match.id, date: match.date, opponent: match.home.id === id ? match.away.name : match.home.name })),
    ...totalsOf(measured.flatMap((one) => takenBy(one.shots, id)), measured.length),
    against: totalsOf(measured.flatMap((one) => concededBy(one.shots, id)), measured.length),
    taken: measured.flatMap((one, at) => takenBy(one.shots, id).map((shot) => shotOf(shot, players, at)).filter(Boolean)),
    players,
  };
}

/** Whoever is said to be out on the day of the match, by identifier: an absence without a known return counts. */
function absentsOf(body, kickoff) {
  const day = kickoff.slice(0, 10);
  return new Set((body?.data?.absences ?? []).filter((a) => a.player?.id && (!a.expectedReturn || a.expectedReturn > day)).map((a) => a.player.id));
}

/**
 * Three players of a side, each for a reason of his own: the likeliest to score, the likeliest to give a goal, the best
 * graded of the rest. Among those expected to start when an eleven is known.
 */
function playersOf(data, club, { insights, side, absents, positions }) {
  const known = (id) => insights?.[`${side}:${id}`];
  const valid = new Set(club.games.filter((m) => m.status === "finished").map((m) => m.id));
  const rows = Map.groupBy((data.appearances ?? []).filter((a) => a.teamId === club.id && valid.has(a.matchId) && a.minutes > 0), (a) => a.playerId);
  const all = [...rows].flatMap(([id, played]) => {
    const minutes = sum(played, (a) => a.minutes);
    const seen = known(id);
    if (minutes < PLAYER_MINUTES || absents.has(id) || seen?.departed || ["absent", "departed"].includes(seen?.probableRole)) return [];
    const { grade } = seasonGrade(played);
    const latest = played.toSorted((a, b) => String(b.date).localeCompare(String(a.date)))[0];
    return [{
      id, name: latest.name, imageUrl: latest.imageUrl, line: positions.get(id) ?? null,
      matches: played.length, minutes, goals: sum(played, (a) => a.goals ?? 0), assists: sum(played, (a) => a.assists ?? 0),
      grade: round(grade, 0), toScore: seen?.toScorePct ?? null, toAssist: seen?.assistPct ?? null, isExpected: seen?.probableRole === "starter",
    }];
  });
  const expected = all.filter((p) => p.isExpected);
  const squad = expected.length >= 6 ? expected : all;
  const chosen = [];
  const pick = (reason, key, isEnough) => {
    const [best] = squad.filter((p) => !chosen.some((one) => one.id === p.id) && isEnough(p)).sort((a, b) => b[key] - a[key] || b.minutes - a.minutes || a.id.localeCompare(b.id));
    if (best) chosen.push({ ...best, reason });
  };
  pick("scorer", "toScore", (p) => p.toScore >= 5);
  pick("creator", "toAssist", (p) => p.toAssist >= 3);
  pick("rated", "grade", (p) => Number.isFinite(p.grade));
  return chosen.map(({ isExpected: _, ...player }) => clean(player));
}

const LINES = [[20, "keeper"], [40, "defender"], [80, "midfielder"], [120, "forward"]];
/** Where the expected eleven puts each player: his line, from the provider's numbering of places (11, 32 to 38, 65…). */
const positionsOf = (lineup) => new Map((lineup?.starters ?? []).map((p) => [p.player_id, LINES.find(([most]) => p.position_id < most)?.[1] ?? null]));

function tableOf(xpos, standings, id) {
  const row = standings?.tables?.flatMap((t) => t.rows).find((r) => r.id === id);
  if (!xpos) return row ? clean({ place: row.position, points: row.points, played: row.played }) : null;
  return clean({ place: xpos.tablePos, deserved: xpos.xpos, expectedPoints: round(xpos.xpts, 1), clubs: xpos.leagueSize, points: row?.points, played: row?.played });
}

/** What two clubs did against each other: the count over every match kept, and the last ones. */
function meetingsOf(rows, home) {
  const played = (rows ?? []).filter((m) => m.status === "finished" && Number.isFinite(m.score_home)).sort(byKickoff("desc"));
  if (!played.length) return null;
  const { joues, victoires, nuls, defaites } = recordOf(played, (m) => (m.home_team.id === home ? [m.score_home, m.score_away] : [m.score_away, m.score_home]));
  return {
    played: joues, home: victoires, draws: nuls, away: defaites,
    last: played.slice(0, MEETINGS).map((m) => clean({
      match: m.id, date: m.date, competition: competitionName(m.league?.name), homeId: m.home_team.id, homeName: m.home_team.name, awayName: m.away_team.name,
      home: m.score_home, away: m.score_away, homePenalties: m.score_penalty_home, awayPenalties: m.score_penalty_away,
    })),
  };
}

const VENUE = { home: "domicile", away: "extérieur" };
const RESULT = { win: "victoire", draw: "nul", loss: "défaite" };
const REASON = { scorer: "le plus de chances de marquer de son équipe", creator: "le plus de chances de donner un but dans son équipe", rated: "une des meilleures notes Agonetic de son équipe" };

/**
 * The same figures under plain French names, for the model: no identifier, no address, no picture. The xG of several
 * matches is said once, with the shots: the source's figure for a match is not quite the sum of its shots.
 */
function toldOf(content) {
  const { match, chances, sides, meetings } = content;
  const points = (rows) => sum(rows, (r) => ({ win: 3, draw: 1, loss: 0 })[r.result]);
  const side = (key) => {
    const { table, form, shots, players } = sides[key];
    return clean({
      nom: clubLabel(match[key].name),
      joue: key === "home" ? "à domicile" : "à l'extérieur",
      classement: table && clean({ place: table.place, points: table.points, matchs_joues: table.played, place_selon_les_occasions: table.deserved, points_selon_les_occasions: table.expectedPoints, clubs: table.clubs }),
      forme: form.length ? clean({
        derniers_matchs: form.map((r) => clean({ date: r.date, competition: r.competition, contre: clubLabel(r.opponent.name), lieu: VENUE[r.venue], resultat: RESULT[r.result], score: `${r.for}-${r.against}`, xg: r.xgFor, xg_contre: r.xgAgainst })),
        matchs: form.length,
        victoires: form.filter((r) => r.result === "win").length,
        nuls: form.filter((r) => r.result === "draw").length,
        defaites: form.filter((r) => r.result === "loss").length,
        points: points(form),
        buts_marques: sum(form, (r) => r.for),
        buts_encaisses: sum(form, (r) => r.against),
      }) : null,
      tirs: shots && {
        matchs: shots.matches.length,
        tirs_par_match: shots.perMatch, buts: shots.goals, xg_total: shots.xg, xg_par_tir: shots.xgPerShot, part_dans_la_surface_pourcent: shots.inBox,
        concedes: { tirs_par_match: shots.against.perMatch, buts: shots.against.goals, xg_total: shots.against.xg, xg_par_tir: shots.against.xgPerShot, part_dans_la_surface_pourcent: shots.against.inBox },
      },
      joueurs_cles: players.map((p) => clean({
        nom: p.name, choisi_pour: REASON[p.reason], matchs: p.matches, minutes: p.minutes, buts: p.goals, passes_decisives: p.assists,
        note_agonetic_sur_100: p.grade, chance_de_marquer_pourcent: p.toScore, chance_de_passe_decisive_pourcent: p.toAssist,
      })),
    });
  };
  return clean({
    match: clean({ competition: match.competition.name, journee: match.round, date: match.date, stade: match.stadium }),
    prevision_agonetic: chances && { victoire_domicile_pourcent: chances.home, nul_pourcent: chances.draw, victoire_exterieur_pourcent: chances.away },
    domicile: side("home"),
    exterieur: side("away"),
    confrontations: meetings && {
      matchs: meetings.played, victoires: { [clubLabel(match.home.name)]: meetings.home, [clubLabel(match.away.name)]: meetings.away }, nuls: meetings.draws,
      dernieres: meetings.last.map((m) => clean({ date: m.date, competition: m.competition, rencontre: `${clubLabel(m.homeName)} ${m.home}-${m.away} ${clubLabel(m.awayName)}` })),
    },
  });
}

/** Whole percents that add up to a hundred: the largest remainders take what rounding leaves. */
function wholePercents(shares) {
  const exact = shares.map((s) => s * 100), floors = exact.map(Math.floor);
  const order = exact.map((v, i) => [v - floors[i], i]).sort((a, b) => b[0] - a[0]);
  for (let left = 100 - sum(floors, (v) => v), i = 0; left > 0; left -= 1, i += 1) floors[order[i][1]] += 1;
  return floors;
}

/** The figures of the match `id`: { content, told }. Refuses a match already begun, or one of which too little is known. */
export async function factsOf(id, { read, catalogue }) {
  const { data: m } = await read(`/api/matches/${id}`);
  if (m.status !== "not_started") throw new ToolRefusal("Un dossier se prépare avant le match, et celui-ci a commencé ou n'aura pas lieu : lire match pour en parler.");
  const teams = { home: m.home_team, away: m.away_team };
  const kickoff = m.time_utc ?? `${m.date}T12:00:00Z`;
  // The match and standings use the native edition. Club reads need its sporting season.
  // A single year can name a league starting that year or a tournament filed in the preceding season.
  const known = catalogue && !/^\d{4}[/-]\d{4}$/.test(m.season) ? await catalogue(read) : {};
  const competition = known.competitions?.find((c) => c.id === m.league.id);
  const { label } = seasonOf(known, m.season, competition);
  const [forecast, preview, lineup, standings, seasons, absences, met] = await Promise.all([
    optional(read("/api/forecasts/match", { match: id })),
    optional(read(`/api/matches/${id}/preview`)),
    optional(read(`/api/matches/${id}/lineups/probable`)),
    optional(read("/api/standings", { competition: m.league.id })),
    Promise.all(SIDES.map((side) => seasonOfClub(read, teams[side].id, label))),
    Promise.all(SIDES.map((side) => optional(read(`/api/teams/${teams[side].id}/absences`)))),
    optional(fixtures(read, { teams: `${teams.home.id},${teams.away.id}`, status: "played", order: "desc" })),
  ]);
  // A table of another season says nothing of this match.
  const table = standings?.season === m.season ? standings : null;
  const sides = Object.fromEntries(await Promise.all(SIDES.map(async (side, i) => {
    const team = teams[side], data = seasons[i];
    const club = data && clubSummary(data, team.id, {});
    const known = club?.forms?.length ? club : null;
    const forms = known ? known.forms.slice(0, FORM) : [];
    const shots = await Promise.all(forms.map((one) => shotsIn(read, one, team.id)));
    const positions = positionsOf(lineup?.data?.[side]);
    return [side, {
      table: tableOf(preview?.data?.xpos?.[side], table, team.id),
      form: formOf(forms, shots, team.id),
      shots: shotsOf(forms, shots, team.id),
      players: known ? playersOf(data, { ...known, id: team.id }, { insights: preview?.data?.players, side, absents: absentsOf(absences[i], kickoff), positions }) : [],
    }];
  })));
  if (SIDES.some((side) => sides[side].form.length < 3)) throw new ToolRefusal("Agonetic a trop peu de matchs de ces équipes cette saison pour préparer un dossier.");
  const said = forecast?.lineups?.home && forecast.lineups.away ? (forecast.lineups.forecast ?? forecast.forecast) : forecast?.forecast;
  const [home, draw, away] = said ? wholePercents([said.home, said.draw, said.away]) : [];
  const teamOf = (t) => clean({ id: t.id, name: t.name, imageUrl: t.image_url });
  const content = {
    version: FACTS_VERSION,
    match: clean({
      id, date: m.date, kickoff: m.time_utc, season: m.season, round: m.round_name, stadium: m.stadium,
      competition: clean({ id: m.league.id, name: competitionName(m.league.name), imageUrl: m.league.image_url }), home: teamOf(m.home_team), away: teamOf(m.away_team),
    }),
    chances: said ? { home, draw, away } : null,
    sides,
    meetings: meetingsOf(met, teams.home.id),
  };
  return { content, told: toldOf(content) };
}

