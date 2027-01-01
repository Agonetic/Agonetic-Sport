/**
 * Why a club concedes, scores or wins as it does: its figures beside those of every club of its championship, the gap to
 * the average shared out between its causes, then where and when it happens. The figures are those of the club's own page
 * (dashboard/shared/europe-pool.js, POOL_METRICS), reserved like them: the read is made with its `depth`.
 */
import { z } from "zod";
import { centile, POOL_METRICS, teamRows, xgotAgainst, xgotFor } from "../../../../dashboard/shared/europe-pool.js";
import { clubLeagues, leagueMatches } from "../../../../dashboard/frontend/src/services/club-league.js";
import { gameStates } from "../../../../dashboard/frontend/src/services/club-game-states.js";
import { placeOf } from "../../../../dashboard/frontend/src/services/match-clock.js";
import { club as clubName, competition, season } from "./inputs.mjs";
import { actorSeason } from "./population.mjs";
import { clubSeasonOf, competitionOf, ToolRefusal } from "./scope.mjs";
import { clubOf, doubtOf } from "./search.mjs";
import { clean, pages, round } from "./shape.mjs";

const mean = (values) => {
  const known = values.filter(Number.isFinite);
  return known.length ? known.reduce((a, b) => a + b, 0) / known.length : null;
};

/** What a penalty was worth is in no figure of the club's page: the whole less what is without them. */
const penalties = (side) => {
  const value = (row) => (Number.isFinite(row[side]?.xg) && Number.isFinite(row[side].npxg) ? Math.max(0, row[side].xg - row[side].npxg) : null);
  return { better: side === "opp" ? -1 : 1, get: (rows) => mean(rows.map(value)), count: (rows) => rows.filter((row) => value(row) !== null).length };
};
const FIGURES = { ...POOL_METRICS, xgPenalty: penalties("own"), xgPenaltyAgainst: penalties("opp") };

/** What is asked -> the figures that explain it, the first being the one to explain; `drawn`: those of the chart. */
export const SUBJECTS = {
  buts_encaisses: {
    figures: {
      buts_encaisses: "goalsAgainst", xg_concedes: "xga", tirs_concedes: "shotsAgainst", tirs_cadres_concedes: "shotsOnTargetAgainst", grosses_occasions_concedees: "bigChancesAgainst",
      ballons_adverses_dans_la_surface: "touchesBoxAgainst", xg_concedes_dans_le_jeu: "xgOpenAgainst", xg_concedes_sur_coups_arretes: "xgSetAgainst", xg_concedes_sur_penalty: "xgPenaltyAgainst", corners_concedes: "cornersAgainst",
      apport_du_gardien: "keeper", passes_adverses_par_action_defensive: "ppda", pourcent_duels_gagnes: "duels", pourcent_duels_aeriens_gagnes: "aerials", possession: "possession",
    },
    drawn: ["goalsAgainst", "xga", "shotsAgainst", "xgSetAgainst", "keeper"],
  },
  buts_marques: {
    figures: {
      buts_marques: "goalsFor", xg: "xg", tirs: "shots", tirs_cadres: "shotsOnTarget", grosses_occasions: "bigChances", ballons_dans_la_surface: "touchesBox", xg_dans_le_jeu: "xgOpen",
      xg_sur_coups_arretes: "xgSet", xg_sur_penalty: "xgPenalty", corners: "corners", xg_par_tir_hors_penalty: "xgPerShot", buts_moins_xg: "finishing", pourcent_ballons_dans_le_camp_adverse: "fieldTilt", possession: "possession",
    },
    drawn: ["goalsFor", "xg", "shots", "xgSet", "finishing"],
  },
  resultats: {
    figures: {
      points: "ppm", points_merites: "xpts", buts_marques: "goalsFor", buts_encaisses: "goalsAgainst", xg: "xg", xg_concedes: "xga", buts_moins_xg: "finishing", apport_du_gardien: "keeper", possession: "possession",
    },
    drawn: ["ppm", "xpts", "goalsFor", "goalsAgainst"],
  },
};
const NOTES = {
  apport_du_gardien: "xG cadrés subis moins buts encaissés : au-dessus de zéro, il arrête plus que prévu. Son nom : meilleurs_joueurs, statistique buts_evites, avec ce club",
  points_merites: "les points que ses occasions et celles de ses adversaires donnent en moyenne",
  passes_adverses_par_action_defensive: "moins il y en a, plus il presse haut",
};
/** Under this share of the matches, a figure says nothing of the season. */
const MEASURED = 0.6;

const figureOf = (rows, key) => {
  const metric = FIGURES[key];
  return rows.length && metric.count(rows) >= rows.length * MEASURED ? metric.get(rows) : null;
};

/** The gap in points a match: what the chances of both sides gave, and what came on top. */
function pointsOf(rows, all) {
  const of = (list) => list.filter((r) => Number.isFinite(r.xpts));
  const gap = (value) => mean(of(rows).map(value)) - mean(of(all).map(value));
  return of(rows).length < rows.length * MEASURED ? null : { points_par_match: round(gap((r) => r.points), 2), dont: { occasions_creees_et_concedees: round(gap((r) => r.xpts), 2), reussite: round(gap((r) => r.points - r.xpts), 2) } };
}

/** The gap in goals a match to the championship's average, shared out: how many shots, how good, how they were hit, the keeper. */
function sharesOf(rows, all, side) {
  const of = (list) => {
    const xgot = side === "opp" ? xgotAgainst : xgotFor;
    const told = list.filter((r) => [r[side]?.xg, xgot(r), r[side]?.shots].every(Number.isFinite));
    const sum = (value) => told.reduce((total, r) => total + value(r), 0) / told.length;
    const goals = (r) => (side === "opp" ? r.ga : r.gf);
    const given = (r) => (side === "opp" ? r.opponent.ownGoalsFor : r.match[r.side].ownGoalsFor) ?? 0;
    return told.length >= list.length * MEASURED && told.length && { goals: sum(goals), own: sum(given), xg: sum((r) => r[side].xg), xgot: sum(xgot), shots: sum((r) => r[side].shots) };
  };
  const [mine, usual] = [of(rows), of(all)];
  if (!mine || !usual || !mine.shots) return null;
  const quality = usual.xg / usual.shots;
  const parts = {
    nombre_de_tirs: (mine.shots - usual.shots) * quality,
    qualite_des_occasions: mine.xg - mine.shots * quality,
    precision_des_tireurs: mine.xgot - mine.xg - (usual.xgot - usual.xg),
    gardien: mine.goals - mine.own - mine.xgot - (usual.goals - usual.own - usual.xgot),
    buts_contre_leur_camp: mine.own - usual.own,
  };
  return { buts_par_match: round(mine.goals - usual.goals, 2), dont: Object.fromEntries(Object.entries(parts).map(([name, value]) => [name, round(value, 2)])) };
}

const SITUATIONS = { regular_play: "jeu", individual_play: "jeu", fast_break: "contre_attaque", from_corner: "corner", set_piece: "coup_franc_ou_touche", free_kick: "coup_franc_direct", throw_in_set_piece: "coup_franc_ou_touche", penalty: "penalty" };
const QUARTERS = ["1-15", "16-30", "31-45", "46-60", "61-75", "76-90"];

/** The goals of one side by situation and by quarter of an hour, on the matches whose shots give the whole score. */
function goalsOf(rows, club, side) {
  const situations = {}, quarters = Object.fromEntries(QUARTERS.map((name) => [name, 0]));
  let told = 0, goals = 0;
  for (const row of rows) {
    // An own goal is under the team that hit it.
    const scored = (row.match.shots ?? []).filter((s) => (s.isGoal || s.isOwnGoal) && s.period !== "penalties" && ((s.teamId === club) !== Boolean(s.isOwnGoal)) === (side === "own"));
    const total = side === "own" ? row.gf : row.ga;
    if (scored.length !== total) continue;
    told++;
    goals += total;
    for (const shot of scored) {
      const name = shot.isOwnGoal ? "contre_son_camp" : (SITUATIONS[shot.situation] ?? "autre");
      situations[name] = (situations[name] ?? 0) + 1;
      const half = { first: 0, second: 3 }[placeOf(shot)];
      if (half === undefined || !Number.isFinite(shot.minute)) continue;
      quarters[QUARTERS[Math.min(half + 2, Math.max(half, Math.floor((shot.minute - 0.01) / 15)))]]++;
    }
  }
  return told ? { matchs: told, buts: goals, par_situation: situations, par_quart_d_heure: goals ? quarters : null } : null;
}

const tell = (row) =>
  clean({ match: row.match.id, date: row.match.date, competition: row.match.league, lieu: row.side === "home" ? "domicile" : "extérieur", adversaire: row.opponent.name, score: `${row.gf}-${row.ga}`, xg: round(row.own?.xg, 2), xg_concedes: round(row.opp?.xg, 2), carton_rouge: row.own?.red || null, page: pages.match(row.match.id) });

export const analyser_club = {
  title: "Analyser un club",
  isDrawable: true,
  description:
    "L'enquête sur un club : pourquoi il encaisse, marque ou gagne plus ou moins que les autres. Donne ses chiffres par match face à la moyenne et au rang du championnat, l'écart en buts réparti entre ses causes (nombre et qualité des tirs, précision, gardien), les buts par situation et par moment, domicile et extérieur, l'évolution, les entraîneurs, la saison d'avant et les matchs qui pèsent le plus.",
  input: z.strictObject({
    club: clubName,
    sujet: z.enum(Object.keys(SUBJECTS)),
    competition: competition.optional().describe("Son championnat par défaut"),
    saison: season,
  }),
  async run({ club: named, sujet, competition: asked, saison }, { read, catalogue, draw }) {
    const known = await catalogue(read);
    const meant = await clubOf(named, saison, { read, catalogue });
    const club = meant.id;
    const { label, year } = clubSeasonOf(known, club, saison);
    const seasonRead = (query) => actorSeason(read, "club", { team: club, played: 1, depth: "full", ...query });
    const before = `${Number(year) - 1}/${year}`;
    const [data, past] = await Promise.all([
      seasonRead({ season: label, include: "shots" }),
      // A club that the season before does not have is still told about this one.
      known.seasons.some((s) => s.id === before) ? seasonRead({ season: before }).catch(() => null) : null,
    ]);
    const wanted = asked && competitionOf(known, asked).id;
    const leagueIn = (all) => {
      const { competitions } = clubLeagues({ ...all, matches: all.matches.filter((m) => m.status === "finished") }, club);
      return wanted ? competitions.find((c) => c.id === wanted) : competitions.find((c) => c.country && !/^INT/.test(c.country));
    };
    const rowsIn = (list, one, id = club) => teamRows(leagueMatches(list, one.id), id, one.id);
    const league = leagueIn(data);
    const rows = league ? rowsIn(data.matches, league) : [];
    if (!rows.length) throw new ToolRefusal(`Aucun match joué par ce club ${wanted ? "dans cette compétition" : "en championnat"} en ${label} chez Agonetic.`);

    const whole = (await actorSeason(read, "league", { leagues: undefined, league: league.id, season: label, played: 1 })).matches;
    const clubs = [...new Set(leagueMatches(whole, league.id).flatMap((m) => [m.home.id, m.away.id]))].map((id) => ({ id, rows: rowsIn(whole, league, id) })).filter((one) => one.rows.length);
    const { figures, drawn } = SUBJECTS[sujet];
    const side = sujet === "buts_marques" ? "own" : "opp";
    const pastLeague = past && leagueIn(past);
    const pastRows = pastLeague ? rowsIn(past.matches, pastLeague) : [];

    const place = (key) => {
      const values = clubs.map((one) => ({ id: one.id, value: figureOf(one.rows, key) })).filter(({ value }) => Number.isFinite(value));
      const value = figureOf(rows, key);
      const { better } = FIGURES[key];
      const isAhead = (other) => (better === -1 ? other < value : other > value);
      return {
        value,
        mean: mean(values.map((one) => one.value)),
        rank: value === null || !values.some(({ id }) => id === club) ? null : 1 + values.filter((one) => one.id !== club && isAhead(one.value)).length,
        share: value === null ? null : centile(values.map((one) => one.value), value, better || 1),
      };
    };
    const places = Object.fromEntries([...new Set([...Object.values(figures), ...drawn])].map((key) => [key, place(key)]));
    const name = [rows[0].match.home, rows[0].match.away].find((t) => t.id === club).name;
    const page = pages.club(club, saison || label !== known.defaultSeason ? label : null);

    const line = (row, values, ranks) => ({ page, ...row, values, ranks });
    draw?.({
      kind: "club",
      scope: [league.name, label],
      clubs: clubs.length,
      isWhole: false,
      measures: drawn.map((key) => ({ key, base: "perMatch" })),
      rows: [
        line({ name, team: label }, drawn.map((key) => places[key].value), drawn.map((key) => places[key].share)),
        ...(pastRows.length ? [line({ name, team: pastLeague.id === league.id ? before : `${before} · ${pastLeague.name}` }, drawn.map((key) => figureOf(pastRows, key)), drawn.map(() => null))] : []),
        line({ name: league.name, team: label, page: pages.competition(league.id, label), isAverage: true }, drawn.map((key) => places[key].mean), drawn.map(() => null)),
      ],
    });

    const short = (list) => {
      const goals = sujet === "buts_marques" ? { buts: mean(list.map((r) => r.gf)), xg: mean(list.map((r) => r.own?.xg)) } : { buts_encaisses: mean(list.map((r) => r.ga)), xg_concedes: mean(list.map((r) => r.opp?.xg)) };
      const points = sujet === "resultats" && { points: mean(list.map((r) => r.points)), buts_marques: mean(list.map((r) => r.gf)), xg: mean(list.map((r) => r.own?.xg)) };
      return list.length ? clean({ matchs: list.length, ...Object.fromEntries(Object.entries({ ...points, ...goals }).map(([key, value]) => [key, round(value, 2)])) }) : null;
    };
    const everyone = clubs.flatMap((one) => one.rows);
    // Every club does better at home: its own two halves are read beside the championship's.
    const ground = (place) => {
      const its = short(rows.filter((r) => r.side === place));
      return its && { ...its, moyenne_du_championnat: { ...short(everyone.filter((r) => r.side === place)), matchs: undefined } };
    };
    const coaches = Map.groupBy(rows.filter((r) => r.match[r.side].coach), (r) => r.match[r.side].coach);
    const others = data.competitions.filter((c) => c.id !== league.id).map((c) => ({ nom: c.name, ...short(rowsIn(data.matches, c)) })).filter((c) => c.matchs);
    // What its opponents usually do against the others: a hard run of matches is a cause too.
    const opponents = rows.map((r) => mean(rowsIn(whole, league, r.opponent.id).filter((o) => o.opponent.id !== club).map((o) => (side === "opp" ? o.own?.xg : o.opp?.xg))));
    const weigh = { buts_encaisses: (r) => r.ga, buts_marques: (r) => -r.gf, resultats: (r) => (r.xpts ?? r.points) - r.points }[sujet];
    const heaviest = [...rows].sort((a, b) => weigh(b) - weigh(a) || String(b.match.date).localeCompare(String(a.match.date))).slice(0, 4);
    const states = gameStates(rows, club);
    const sent = rows.filter((r) => r.own?.red > 0);

    return clean({
      id: club,
      nom: name,
      ...doubtOf(meant),
      saison: label,
      competition: league.name,
      matchs: rows.length,
      mesure: `Par match, en ${league.name}. rang : sur ${clubs.length} clubs, 1 = le meilleur (pour possession, le plus haut).`,
      chiffres: Object.fromEntries(
        Object.entries(figures)
          .filter(([, key]) => places[key].value !== null)
          .map(([told, key]) => [told, clean({ club: round(places[key].value, 2), moyenne: round(places[key].mean, 2), rang: places[key].rank, saison_d_avant: round(figureOf(pastRows, key), 2), sens: NOTES[told] })]),
      ),
      saison_d_avant: pastRows.length ? `${before}, ${pastLeague.name}, ${pastRows.length} matchs` : null,
      ecart_a_la_moyenne: (sujet === "resultats" ? pointsOf : sharesOf)(rows, everyone, side),
      buts: sujet === "resultats" ? null : goalsOf(rows, club, side),
      domicile: ground("home"),
      exterieur: ground("away"),
      cinq_derniers: rows.length > 7 ? short(rows.slice(-5)) : null,
      avant_eux: rows.length > 7 ? short(rows.slice(0, -5)) : null,
      entraineurs: coaches.size > 1 ? [...coaches].map(([coach, list]) => ({ nom: coach, depuis: list[0].match.date, ...short(list) })) : null,
      score: states.matches && clean({
        matchs: states.matches,
        ouvre_le_score: states.scoredFirst.matches && { matchs: states.scoredFirst.matches, points: states.scoredFirst.points },
        encaisse_en_premier: states.concededFirst.matches && { matchs: states.concededFirst.matches, points: states.concededFirst.points },
        points_perdus_apres_avoir_mene: states.pointsDropped,
      }),
      avec_un_exclu: sent.length ? short(sent) : null,
      adversaires: clean({ [side === "opp" ? "xg_habituels_contre_les_autres" : "xg_concedes_habituels_contre_les_autres"]: round(mean(opponents), 2), moyenne_du_championnat: round(places[side === "opp" ? "xga" : "xg"]?.mean, 2) }),
      autres_competitions: others,
      matchs_qui_pesent_le_plus: heaviest.map(tell),
      page,
    });
  },
};
