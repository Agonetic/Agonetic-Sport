import { z } from "zod";
import { isCoreStat } from "../../../../dashboard/shared/core-stats.js";
import { mayPlayAhead, playsAhead } from "../../../../dashboard/frontend/src/services/club-season.js";
import { finishedAppearances } from "../../../../dashboard/frontend/src/services/season-player.js";
import { CHART_ROWS, CHART_ROWS_OUTSIDE } from "./chart.mjs";
import { actorSeason } from "./population.mjs";
import { ReadRefusal } from "./api.mjs";
import { clubSeasonOf, competitionOf, seasonOf, ToolRefusal } from "./scope.mjs";
import { clean, pages, reservedNote, round, sum } from "./shape.mjs";
import { club as clubName, competition, day, limit, page, player, round as knockout, season } from "./inputs.mjs";
import { roundStart } from "./rounds.mjs";
import { clubOf, doubtOf, playerOf } from "./search.mjs";

/** An answer that may not exist (a player without a level, a match without grades): null. */
export const optional = (promise) =>
  promise.catch((error) => {
    if (error instanceof ReadRefusal && error.kind === "not_found") return null;
    throw error;
  });

const REASONS = {
  minutes: "pas assez de minutes cette saison",
  national: "connu par sa seule sélection",
  no_league: "son club ne joue dans aucun championnat suivi",
  league: "niveau de son championnat encore mal mesuré",
};
export const reasonOf = (row) => (row.provisional ? (REASONS[row.provisionalReason] ?? "classement provisoire") : null);

/** A player's appearances added up: a statistic nobody measured stays absent, never zero. */
function totalsOf(rows) {
  const played = rows.filter((a) => a.minutes > 0);
  const graded = played.filter((a) => a.minutes >= 20 && Number.isFinite(a.gradeZ));
  const weight = sum(graded, "minutes");
  const z = weight ? graded.reduce((total, a) => total + a.gradeZ * a.minutes, 0) / weight : null;
  return clean({
    matchs: played.length,
    titularisations: played.filter((a) => a.starter === true).length,
    minutes: sum(played, "minutes"),
    buts: sum(played, "goals"),
    passes_decisives: sum(played, "assists"),
    xg: round(sum(played, "xg"), 2),
    xa: round(sum(played, "xa"), 2),
    tirs: sum(played, "shots"),
    occasions_creees: sum(played, "chancesCreated"),
    dribbles_reussis: sum(played, "dribbles"),
    tacles: sum(played, "tackles"),
    interceptions: sum(played, "interceptions"),
    recuperations: sum(played, "recoveries"),
    arrets: sum(played, "saves"),
    // The season grade: that of the minutes-weighted mean z of the matches of 20 minutes or more.
    note_agonetic: z === null ? null : round(100 / (1 + 10 ** (-z / 4)), 1),
  });
}

export const fiche_joueur = {
  title: "Fiche d'un joueur",
  description:
    "Identité d'un joueur, ses chiffres de la saison au total et par compétition (buts, passes décisives, xG, minutes, note Agonetic sur 100), ses cinq derniers matchs et son Score Agonetic avec ses rangs.",
  input: z.strictObject({ joueur: player, club: clubName.optional().describe("Son club, si la question le dit : départage les homonymes"), saison: season }),
  async run({ joueur: named, club, saison }, { read, catalogue, today }) {
    const known = await catalogue(read);
    const meant = await playerOf(named, saison, { read, catalogue }, club);
    const joueur = meant.id;
    let { label } = seasonOf(known, saison);
    const missing = read.missing("/api/read/player");
    const seasonData = (season) => optional(actorSeason(read, "player", { player: joueur, season, detail: "full", depth: missing ? null : "full" }));
    const [profile, current] = await Promise.all([read(`/api/players/${joueur}`), seasonData(label)]);
    let data = current;
    // Calendar-year players switch when the club page does, unless the reader explicitly chose a season.
    if (!saison && mayPlayAhead(known, current?.appearances, Date.parse(today))) {
      const next = await seasonData(known.clubsAhead.season);
      if (playsAhead(known, current?.appearances, next?.appearances)) {
        data = next;
        label = known.clubsAhead.season;
      }
    }
    const levels = await optional(read("/api/rankings/level/player", { player: joueur, season: label }));
    // The market value, the contract and the foot may be Transfermarkt's: they never leave this function.
    const p = profile.data;
    const rows = finishedAppearances(data);
    const matches = new Map((data?.matches ?? []).map((m) => [m.id, m]));
    const fixtures = new Map((data?.fixtures ?? []).map((f) => [f.id, f]));
    const live = (data?.appearances ?? []).filter((a) =>
      (matches.get(a.matchId)?.status ?? fixtures.get(a.matchId)?.status) === "in_play" && a.minutes > 0);
    const latest = rows.filter((a) => a.minutes > 0).sort((a, b) => String(b.date).localeCompare(String(a.date)));
    const leagues = [...new Set(rows.map((a) => a.league))];
    const byTeam = Map.groupBy(latest, (a) => a.teamId ?? a.team);
    const level = levels?.player;
    const line = (a, statut) => {
      const m = matches.get(a.matchId);
      return clean({
        match: a.matchId,
        date: a.date,
        statut,
        rencontre: m && `${m.home.name} ${m.home.score}-${m.away.score} ${m.away.name}`,
        minutes: a.minutes,
        buts: a.goals,
        passes_decisives: a.assists,
        note_agonetic: round(a.grade, 1),
        page: pages.match(a.matchId),
      });
    };
    return clean({
      id: p.id,
      nom: p.name,
      ...doubtOf(meant),
      saison: label,
      club: latest.find((a) => !a.teamIsNational)?.team,
      selection: latest.find((a) => a.teamIsNational)?.team,
      poste: level?.position,
      naissance: p.birth_date?.slice(0, 10),
      taille_cm: p.height_cm,
      saison_total: rows.length ? totalsOf(rows) : null,
      par_competition: leagues.length > 1 ? leagues.map((league) => ({ competition: league, ...totalsOf(rows.filter((a) => a.league === league)) })) : [],
      par_equipe: byTeam.size > 1 ? [...byTeam.values()].map((group) =>
        clean({ equipe: group[0].team, id: group[0].teamId, type: group[0].teamIsNational ? "sélection" : "club", ...totalsOf(group) })) : [],
      derniers_matchs: latest.slice(0, 5).map((a) => line(a)),
      en_cours: live.map((a) => line(a, "en cours")),
      score_agonetic: level && clean({ score: level.score, rang_mondial: level.rank, rang_au_poste: level.positionRank, joueurs_au_poste: level.positionCount, provisoire: reasonOf(level) }),
      reserve: rows.length ? reservedNote("Récupérations", missing) : null,
      remarque: rows.length || live.length ? null : `Aucun match terminé de ce joueur en ${label} chez Agonetic.`,
      page: pages.player(p.id, saison || label !== known.defaultSeason ? label : null),
    });
  },
};

// The statistic as people say it -> the read's own key and what it is called in a row.
export const METRICS = {
  buts: "goals",
  passes_decisives: "assists",
  xg: "xg",
  xg_hors_penalty: "npxg",
  xa: "xa",
  tirs: "shots",
  tirs_cadres: "shotsOnTarget",
  occasions_creees: "chancesCreated",
  grosses_occasions_creees: "bigChancesCreated",
  ballons_surface: "touchesBox",
  dribbles_reussis: "dribbles",
  passes_reussies: "passesAccurate",
  precision_passes: "passAccuracy",
  passes_dernier_tiers: "passesFinalThird",
  duels_gagnes: "duelsWon",
  tacles: "tackles",
  interceptions: "interceptions",
  recuperations: "recoveries",
  degagements: "clearances",
  arrets: "saves",
  buts_evites: "goalsPrevented",
  fautes_commises: "fouls",
  fautes_subies: "wasFouled",
  note_agonetic: "grade",
  reussite_devant_le_but: "finishingDelta",
};
/** The statistics of the read's public half; the gate refuses the others below the plan that opens them. */
const isPublic = (key) => isCoreStat(key) || key === "grade" || key === "finishingDelta";
const BASES = { total: "total", par_match: "perMatch", par_90: "per90" };
const LINES = { gardien: "G", defenseur: "D", milieu: "M", attaquant: "A" };

/** The most players named beside a list as level with its last line. */
const EQUALS_MAX = 10;
/** Those left out of a list with the figure of its last line: « quatre joueurs à 6 buts » were six. */
const equalsOf = (rest) =>
  !rest.length ? null : rest.length > EQUALS_MAX ? { nombre: `plus de ${EQUALS_MAX}` } : { nombre: rest.length, joueurs: rest.map((r) => (r.team ? `${r.name} (${r.team})` : r.name)) };

export const meilleurs_joueurs = {
  title: "Meilleurs joueurs sur une statistique",
  isDrawable: true,
  description:
    "Classe les joueurs d'une saison sur une statistique, au total, par match ou par 90 minutes, avec des filtres de compétition, de club, de poste, de minutes, de dates et de tour. « forme » donne les joueurs dont la note monte ou baisse le plus sur leurs cinq derniers matchs. Par 90 minutes, fixer minutes_minimum (450 par exemple) pour écarter les petits temps de jeu. « reussite_devant_le_but » est l'écart entre les buts et les xG.",
  input: z.strictObject({
    statistique: z.enum([...Object.keys(METRICS), "forme"]),
    competitions: z.array(competition).min(1).max(8).optional().describe("Sans elles, toutes les compétitions suivies"),
    saison: season,
    poste: z.enum(Object.keys(LINES)).optional(),
    club: clubName.optional(),
    base: z.enum(Object.keys(BASES)).optional().describe("total par défaut"),
    minutes_minimum: z.int().min(0).max(6000).optional().describe("Au total sur les matchs retenus"),
    a_partir_du_tour: knockout.optional().describe("Les seuls matchs d'une coupe à partir de ce tour, avec une seule compétition ; sans saison, la dernière où il a été joué"),
    du: day.optional().describe("Les seuls matchs depuis ce jour"),
    au: day.optional(),
    ordre: z.enum(["decroissant", "croissant"]).optional(),
    limite: limit,
    page,
  }),
  async run({ statistique, competitions = [], saison, poste, club: named, base = "total", minutes_minimum = 0, ordre = "decroissant", limite = 10, page: number = 1, a_partir_du_tour: tour, du, au }, { read, catalogue, draw, redistributes }) {
    const known = await catalogue(read);
    const chosen = competitions.map((text) => competitionOf(known, text));
    const meant = named ? await clubOf(named, saison, { read, catalogue }) : null;
    const club = meant?.id;
    let { label } = clubSeasonOf(known, club, saison, chosen.length === 1 ? chosen[0] : null);
    const leagues = chosen.length ? chosen.map((c) => c.id).sort().join(",") : "all";
    const names = chosen.map((c) => c.name);
    const competitionPage = () => (chosen.length === 1 ? pages.competition(chosen[0].id, saison || label !== known.defaultSeason ? label : null) : null);
    if (statistique === "forme") {
      if (poste || club || tour || du || au || number !== 1 || minutes_minimum !== 0 || ordre !== "decroissant" || base !== "total")
        throw new ToolRefusal("La forme accepte la saison, les compétitions et la limite. Elle ne propose ni page suivante ni autre filtre.");
      const { data } = await read("/api/player-form", { season: label, leagues, limit: limite });
      const line = (r) => clean({ id: r.id, nom: r.name, club: r.team?.name, poste: r.position, note_5_derniers: r.grade_last, note_5_precedents: r.grade_before, ecart: r.delta, page: pages.player(r.id, saison || label !== known.defaultSeason ? label : null) });
      return clean({ saison: label, competitions: names, note_au: data.as_of, en_hausse: data.up.slice(0, limite).map(line), en_baisse: data.down.slice(0, limite).map(line), page: competitionPage() });
    }
    let started = null;
    if (tour) {
      if (chosen.length !== 1 || du) throw new ToolRefusal("Un tour se demande pour une seule compétition, sans date de début.");
      started = await roundStart(read, chosen[0], label, tour, { isAsked: Boolean(saison) });
      label = started.season;
    }
    const from = started?.day ?? du;
    if (from && au && from > au) throw new ToolRefusal("La fin de la période précède son début.");
    const key = METRICS[statistique];
    const ranking = key === "finishingDelta" ? (ordre === "croissant" ? "wasteful" : "clinical")
      : ordre === "decroissant" && ["goals", "assists", "grade"].includes(key) ? key : null;
    // A chart keeps more lines than the model reads, so the page can raise the minutes without asking again.
    const isDrawn = Boolean(draw) && number === 1 && ordre === "decroissant" && key !== "finishingDelta";
    const drawnRows = redistributes ? CHART_ROWS_OUTSIDE : CHART_ROWS;
    const { data, pagination } = await read("/api/read/players", {
      season: label,
      leagues,
      basis: BASES[base],
      sort: key,
      direction: ordre === "croissant" ? "asc" : "desc",
      pos: poste && LINES[poste],
      playedFor: club,
      ranking,
      measured: ranking ? null : 1,
      minTotalMinutes: minutes_minimum || null,
      from,
      to: au,
      depth: isPublic(key) && !from && !au ? null : "full",
      page: number,
      // A few more than asked: a list cut among equals must say so.
      limit: isDrawn ? drawnRows : limite + (number === 1 ? EQUALS_MAX + 1 : 0),
    });
    const valueOf = (r) => round(r[key], 2);
    const lines = data.players.slice(0, limite);
    const rankOf = (r, i) => (number - 1) * limite + (number === 1 ? lines.findIndex((one) => valueOf(one) === valueOf(r)) : i) + 1;
    const pageOf = (r) => pages.player(r.id, saison || label !== known.defaultSeason ? label : null);
    if (isDrawn)
      draw({
        scope: [...names, label],
        round: tour,
        from: du,
        to: au,
        minutes: minutes_minimum,
        isWhole: (pagination?.total ?? Infinity) <= data.players.length,
        measures: [clean(key === "passAccuracy" ? { key, unit: "percent" } : { key, base: key === "grade" ? null : BASES[base] })],
        rows: data.players.slice(0, drawnRows).map((r) => ({ name: r.name, team: r.team?.split(" · ")[0], page: pageOf(r), matches: r.matches, minutes: r.profile?.minutes, values: [round(r[key], 2)] })),
      });
    return clean({
      saison: label,
      competitions: names,
      club: meant && clean({ id: club, ...doubtOf(meant) }),
      a_partir_du_tour: tour,
      du: from,
      au,
      statistique,
      base: ["precision_passes", "note_agonetic"].includes(statistique) ? null : base,
      minutes_minimum: minutes_minimum || null,
      joueurs_retenus: pagination?.total,
      joueurs: lines.map((r, i) =>
        clean({ rang: rankOf(r, i), id: r.id, nom: r.name, club: r.team, poste: r.position, [statistique]: valueOf(r), matchs: r.matches, minutes: r.profile?.minutes, page: pageOf(r) }),
      ),
      a_egalite_avec_la_derniere_ligne: number === 1 && lines.length === limite ? equalsOf(data.players.slice(limite).filter((r) => valueOf(r) === valueOf(lines.at(-1)))) : null,
      remarque: [started?.instead, started?.early && `${started.early} match(s) du tour précédent, joués le premier jour de celui-ci ou après, sont comptés aussi.`].filter(Boolean).join(" "),
      page: competitionPage(),
    });
  },
};
