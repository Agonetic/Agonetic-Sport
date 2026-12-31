import { z } from "zod";
import { byClock, minuteOf, placeOf } from "../../../../dashboard/frontend/src/services/match-clock.js";
import { cardsOf, lineupSides } from "../../../../dashboard/frontend/src/services/match-tabs.js";
import { optional } from "./players.mjs";
import { actorSeason, byKickoff, fixtures } from "./population.mjs";
import { clubSeasonOf, competitionOf, ToolRefusal } from "./scope.mjs";
import { clean, fixtureOf, pages, percent, recordOf, reservedNote, round, statusOf } from "./shape.mjs";
import { club as clubName, competition, day, limit, matchId, season } from "./inputs.mjs";
import { clubOf, doubtOf } from "./search.mjs";

const STATS = {
  BallPossesion: "possession",
  expected_goals: "xg",
  total_shots: "tirs",
  ShotsOnTarget: "tirs_cadres",
  big_chance: "grosses_occasions",
  accurate_passes: "passes_reussies",
  touches_opp_box: "ballons_surface_adverse",
  corners: "corners",
  fouls: "fautes",
  yellow_cards: "cartons_jaunes",
  red_cards: "cartons_rouges",
};
const EVENTS = { goal: "but", yellowcard: "carton jaune", redcard: "carton rouge", secondyellow: "deuxième carton jaune" };

function statsOf(body) {
  const whole = body?.data?.periods?.find((p) => p.period === "All");
  const items = (whole?.groups ?? []).flatMap((g) => g.items);
  return Object.fromEntries(
    Object.entries(STATS).flatMap(([key, name]) => {
      const item = items.find((i) => i.key === key);
      return item ? [[name, { domicile: item.home, exterieur: item.away }]] : [];
    }),
  );
}

const lineupOf = (side, statut) => side && clean({
  statut, systeme: side.formation, entraineur: side.coach?.name,
  titulaires: (side.starters ?? side.players)?.map((p) => p.name), remplacants: side.subs?.map((p) => p.name),
});

async function startingLineups(read, id) {
  const path = `/api/matches/${id}/lineups`;
  const published = (await optional(read(path)))?.data;
  const starters = (side) => side?.starters?.length ? side : null;
  const home = starters(published?.home), away = starters(published?.away);
  const probable = home && away ? null : (await optional(read(path + "/probable")))?.data;
  const chosen = lineupSides({ home, away }, probable);
  const lineup = (side) => lineupOf(side, side?.state === "official" ? "officielle" : "probable");
  const compositions = clean({ domicile: lineup(chosen.home), exterieur: lineup(chosen.away) });
  return {
    compositions,
    // Preserve the probable-XI field only for estimates still used in the answer.
    onze_probable: !home && !away && probable ? { remarque: "Estimation d'Agonetic", ...compositions } : null,
  };
}

function incidents(match, events) {
  // Retain the original event for the combined card/goal chronology. The site's card logic consumes each
  // companion red card only once, including rows without a player identifier.
  const sides = { home: match.home_team, away: match.away_team };
  const marked = events.map((e) => ({ ...e, player: { ...e.player, event: e } }));
  const cards = cardsOf(marked, sides).map((card) => card.player.event);
  const goals = events.filter((e) => e.event_type === "goal");
  const line = (e) => clean({
    minute: minuteOf(e), type: EVENTS[e.event_type],
    equipe: Object.values(sides).find((side) => side.id === e.team_id)?.name,
    joueur: e.player?.name, id: e.event_type === "goal" ? e.player?.id : null,
    penalty: e.is_penalty || null, contre_son_camp: e.is_own_goal || null,
  });
  const sequence = [...goals, ...cards].sort(byClock);
  return {
    evenements: sequence.filter((e) => placeOf(e) !== "penalties").map(line),
    seance_tirs_au_but: sequence.filter((e) => placeOf(e) === "penalties").map(line),
  };
}

/** What two clubs did against each other, from their own fixtures. */
function meetingsOf(rows, home) {
  const played = (rows ?? []).filter((m) => m.status === "finished").sort(byKickoff("desc"));
  if (!played.length) return null;
  const record = recordOf(played, (m) => (m.home_team.id === home.id ? [m.score_home, m.score_away] : [m.score_away, m.score_home]));
  return { bilan_pour: home.name, ...record, derniers: played.slice(0, 5).map(fixtureOf) };
}

const WHEN = { dernier: "finished", en_cours: "in_play", prochain: "not_started" };
/** What names a match: its identifier, or a club with an opponent, a day, or which of its matches. */
export const whichMatch = {
  match: matchId.optional(),
  club: clubName.optional().describe("Sans identifiant : un des deux clubs, par son nom"),
  adversaire: clubName.optional().describe("L'autre club, s'il est connu"),
  date: day.optional().describe("Jour du match, AAAA-MM-JJ"),
  quand: z.enum(Object.keys(WHEN)).optional(),
};
const dayBefore = (date) => new Date(Date.parse(date) - 86_400_000).toISOString().slice(0, 10);
/** The seasons a day can belong to: autumn to spring, then the calendar year's, filed under the season it starts. */
const seasonsAround = (date) => {
  const year = Number(date.slice(0, 4));
  const [before, after] = [`${year - 1}/${year}`, `${year}/${year + 1}`];
  return Number(date.slice(5, 7)) < 7 ? [before, after] : [after, before];
};

/** The match asked, by identifier or by its clubs: { id, meant }. `usual`: which one is meant when nothing says so. */
export async function matchOf({ match: id, club: named, adversaire, date, quand }, { read, catalogue, today }, usual) {
  if (id) return { id, meant: null };
  if (!named) throw new ToolRefusal("Donner l'identifiant du match, ou au moins un club.");
  const [own, other] = await Promise.all([named, adversaire].map((text) => (text ? clubOf(text, undefined, { read, catalogue }) : null)));
  const when = quand ?? (date ? null : usual);
  const order = when === "dernier" ? "desc" : "asc";
  const isIt = (f) => (!date || f.date === date) && (!when || (f.status === WHEN[when] && (when !== "prochain" || f.date >= today)));
  let found = [];
  if (other)
    found = await fixtures(read, { teams: `${own.id},${other.id}`, status: { dernier: "played", prochain: "upcoming" }[when] ?? "all", from: date ?? { prochain: today, en_cours: dayBefore(today) }[when], to: date, order }, 1);
  else {
    const known = await catalogue(read);
    for (const label of date ? seasonsAround(date) : [clubSeasonOf(known, own.id).label]) {
      found = (await optional(actorSeason(read, "club", { team: own.id, season: label })))?.fixtures ?? [];
      if (found.some(isIt)) break;
    }
  }
  const [first] = found.filter(isIt).sort(byKickoff(order));
  if (!first) throw new ToolRefusal("Aucun match pour ces critères chez Agonetic : chercher dans calendrier, ou dans fiche_selection pour une équipe nationale.");
  return { id: first.id, meant: own };
}

export const match = {
  title: "Un match",
  description:
    "Tout sur un match, par son identifiant ou par ses clubs : le dernier d'un club sans autre précision, ou quand, adversaire et date. Terminé : score, buteurs et cartons, statistiques principales, compositions et meilleures notes Agonetic. À venir : date, stade, confrontations passées et onze officiel ou probable par équipe. Pour les chances de victoire, appeler prevision_match.",
  input: z.strictObject(whichMatch),
  async run(input, context) {
    const { read } = context;
    const { id, meant } = await matchOf(input, context, "dernier");
    const { data: m } = await read(`/api/matches/${id}`);
    const head = {
      id,
      ...(meant && doubtOf(meant)),
      competition: m.league?.name,
      saison: m.season,
      journee: m.round_name,
      date: m.date,
      heure_utc: m.time_utc?.slice(11, 16),
      stade: m.stadium,
      arbitre: m.referee,
      statut: statusOf(m.status),
      domicile: { id: m.home_team.id, nom: m.home_team.name },
      exterieur: { id: m.away_team.id, nom: m.away_team.name },
      page: pages.match(id),
    };
    if (m.status === "not_started") {
      const [meetings, lineups] = await Promise.all([
        optional(fixtures(read, { teams: `${m.home_team.id},${m.away_team.id}`, status: "played", order: "desc" })),
        startingLineups(read, id),
      ]);
      return clean({ ...head, confrontations: meetingsOf(meetings, m.home_team), ...lineups });
    }
    const [events, stats, lineups, grades] = await Promise.all([
      optional(read(`/api/matches/${id}/events`)),
      optional(read(`/api/matches/${id}/stats`)),
      optional(read(`/api/matches/${id}/lineups`)),
      optional(read("/api/rankings/match", { match: id })),
    ]);
    return clean({
      ...head,
      score: Number.isFinite(m.score_home) ? `${m.score_home}-${m.score_away}` : null,
      tirs_au_but: Number.isFinite(m.score_penalty_home) ? `${m.score_penalty_home}-${m.score_penalty_away}` : null,
      ...incidents(m, events?.data?.events ?? []),
      statistiques: statsOf(stats),
      compositions: lineups?.data && clean({ domicile: lineupOf(lineups.data.home), exterieur: lineupOf(lineups.data.away) }),
      meilleures_notes_agonetic: (grades?.grades ?? []).slice(0, 6).map((g) => clean({ joueur: g.name, id: g.playerId, equipe: g.team, note: g.grade, minutes: g.minutes, buts: g.goals || null, passes_decisives: g.assists || null })),
    });
  },
};

export const calendrier = {
  title: "Calendrier et résultats",
  description:
    "Liste de matchs avec leurs scores ou leurs dates, filtrée par compétition, par période, ou entre deux clubs. Pour les matchs d'un seul club, donner club ; pour les confrontations, donner club et adversaire. Sans période ni statut, donne les prochains matchs.",
  input: z.strictObject({
    competition: competition.optional(),
    club: clubName.optional(),
    adversaire: clubName.optional().describe("Un deuxième club, pour leurs confrontations, toutes saisons si la saison est omise"),
    du: day.optional().describe("Premier jour, AAAA-MM-JJ"),
    au: day.optional().describe("Dernier jour, AAAA-MM-JJ"),
    statut: z.enum(["tous", "joues", "a_venir"]).optional(),
    saison: season,
    limite: limit,
  }),
  async run({ competition: text, club: named, adversaire: against, du, au, statut, saison, limite = 15 }, { read, catalogue, today }) {
    if (against && !named) throw new ToolRefusal("Donner aussi club : adversaire seul ne suffit pas.");
    if (du && au && du > au) throw new ToolRefusal("La période est à l'envers : du est après au.");
    const known = await catalogue(read);
    const chosen = text ? competitionOf(known, text) : null;
    const [meant, other] = await Promise.all([named, against].map((name) => (name ? clubOf(name, saison, { read, catalogue }) : null)));
    const club = meant?.id,
      adversaire = other?.id;
    const { label, year } = clubSeasonOf(known, club, saison, chosen);
    const allSeasons = adversaire && !saison;
    const wanted = statut ?? (du || au || adversaire ? "tous" : "a_venir");
    const status = { tous: "all", joues: "played", a_venir: "upcoming" }[wanted];
    // Played matches from the latest, the others from the nearest.
    const order = wanted === "joues" || (adversaire && wanted === "tous") ? "desc" : "asc";
    const from = du ?? (wanted === "a_venir" ? today : null);
    let rows;
    if (club && !adversaire) {
      const data = await actorSeason(read, "club", { team: club, season: label, leagues: chosen?.id ?? "all" });
      rows = data.fixtures.filter((f) => (status === "all" || f.status === (status === "played" ? "finished" : "not_started")) && (!from || f.date >= from) && (!au || f.date <= au));
    } else {
      rows = await fixtures(read, {
        teams: adversaire ? `${club},${adversaire}` : undefined,
        seasons: allSeasons ? undefined : `${label},${year}`,
        league: chosen?.id,
        status,
        from,
        to: au,
        order,
      }, limite);
    }
    const more = rows.length > limite;
    rows = rows.toSorted(byKickoff(order)).slice(0, limite);
    return clean({
      saison: allSeasons ? null : label,
      competition: chosen?.name,
      club: meant && clean({ id: club, ...doubtOf(meant) }),
      adversaire: other && clean({ id: adversaire, ...doubtOf(other) }),
      matchs: rows.map(fixtureOf),
      remarque: rows.length ? null : "Aucun match pour ces critères.",
      suite: more ? "D'autres matchs correspondent : resserrer la période pour les voir." : null,
      page: chosen && pages.competition(chosen.id, saison || label !== known.defaultSeason ? label : null),
    });
  },
};

export const prevision_match = {
  title: "Prévision d'un match",
  description: "Les chances de victoire, de nul et de défaite d'un match à venir selon le modèle d'Agonetic, ses buts attendus et ses scores les plus probables. Le match se donne par son identifiant ou par un club : son prochain, sans autre précision. Ce sont des estimations statistiques, jamais un conseil de pari.",
  input: z.strictObject(whichMatch),
  async run(input, context) {
    const { read } = context;
    const { id, meant } = await matchOf(input, context, "prochain");
    const missing = read.missing("/api/forecasts/match");
    const [{ data: m }, body] = await Promise.all([read(`/api/matches/${id}`), optional(read("/api/forecasts/match", { match: id, depth: missing ? null : "full" }))]);
    // A lineup update is one publication, matching matchForecastReading on the site.
    const update = body?.lineups;
    const revised = update?.home && update?.away ? update.forecast : null;
    const forecast = revised ?? body?.forecast;
    const grid = forecast?.grid ?? [];
    const exact = [], groups = [];
    for (const [home, row] of grid.entries()) {
      for (const [away, share] of row.entries()) {
        const lastHome = home === grid.length - 1, lastAway = away === row.length - 1;
        const score = home + (lastHome ? "+" : "") + "-" + away + (lastAway ? "+" : "");
        (lastHome || lastAway ? groups : exact).push({ score, share });
      }
    }
    const ordered = (cells) => cells.sort((a, b) => b.share - a.share).map(({ score, share }) => ({ score, pourcent: percent(share) }));
    return clean({
      match: id,
      ...(meant && doubtOf(meant)),
      rencontre: `${m.home_team.name} - ${m.away_team.name}`,
      date: m.date,
      statut: statusOf(m.status),
      chances_pourcent: forecast && { domicile: percent(forecast.home), nul: percent(forecast.draw), exterieur: percent(forecast.away) },
      buts_attendus: Number.isFinite(forecast?.homeGoals) ? { domicile: round(forecast.homeGoals, 2), exterieur: round(forecast.awayGoals, 2) } : null,
      score_le_plus_probable: forecast?.score?.join("-"),
      scores_probables: ordered(exact).slice(0, 5),
      scores_groupes: ordered(groups),
      compositions_confirmees: revised ? true : null,
      reserve: forecast && reservedNote("Buts attendus et scores probables", missing),
      remarque: forecast ? (m.status === "finished" ? "Prévision faite avant le match." : null) : "Pas de prévision d'Agonetic pour ce match.",
      modele: body?.model?.version,
      page: pages.match(id),
    });
  },
};
