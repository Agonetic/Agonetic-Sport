/**
 * « Et si… ? »: what the end of a season becomes with results imposed. The season is played again from what the site
 * already publishes (replay.mjs), and the figures before are the published ones, so that an answer never contradicts the
 * projection's own page. FAILURE_MODES.md, section 9.
 */
import { z } from "zod";
import { leaguePhaseMatches } from "../../../../dashboard/frontend/src/services/analysis-models.js";
import { deductionsOf } from "../../../../dashboard/frontend/src/services/points-deducted.js";
import { leagueZones } from "../../../../dashboard/frontend/src/services/standings-zones.js";
import { club as clubName, competition } from "./inputs.mjs";
import { optional } from "./players.mjs";
import { actorSeason, byKickoff, fixtures } from "./population.mjs";
import { replaySeason, RUNS, seasonStart } from "./replay.mjs";
import { clubSeasonOf, competitionOf, editionOf, seasonOf, ToolRefusal } from "./scope.mjs";
import { clubOf, doubtOf } from "./search.mjs";
import { clean, pages, percent, reservedNote, round } from "./shape.mjs";

/** The clubs an answer gives: those named, then those whose season moves the most. */
const CLUBS_SHOWN = 8;
/** The matches it lists one by one; the others are counted. */
const MATCHES_SHOWN = 10;
/** The value of `prochains` that asks for all remaining matches. */
const ALL_REMAINING = 60;
/** Points a club, on average, between our replay and the published projection. Past it the two do not count the same season. */
const GAP_MAX = 1;
const PROJECTION = "/api/forecasts/season";

const RESULTS = { victoire: "win", nul: "draw", defaite: "loss" };
/** A share in %, a very small one said as such: « 0 » would say that it cannot happen. */
const likelihood = (share) => (share > 0 && share < 0.0005 ? "moins de 0,1" : percent(share));
const isInternational = (c) => /^INT/.test(c.country ?? "");
const mean = (values) => values.reduce((a, b) => a + b, 0) / values.length;

/** A match of the calendar as the replays read it. A win awarded counts as played. */
const replayed = (m) => ({
  id: m.id,
  date: m.date,
  status: m.status === "awarded" && Number.isFinite(m.score_home) && Number.isFinite(m.score_away) ? "finished" : m.status,
  rates: m.rates,
  round: m.round_name ? { name: m.round_name, playoff: m.has_playoff } : null,
  home: { id: m.home_team?.id, score: m.score_home },
  away: { id: m.away_team?.id, score: m.score_away },
  row: m,
});
const isOver = (m) => ["finished", "canceled", "abandoned"].includes(m.status);
const pairOf = (m) => `${m.home.id} ${m.away.id}`;

/**
 * The season's matches, each once. One put off and written again under another number is its new one alone, as in the
 * published projection (vega/forecast.py, _league_matches). One still without a forecast, having no date, takes what its
 * two clubs' other matches make likely: the goals its home side has at home, times those its visitor lets in away.
 */
function seasonOfMatches(rows, isPhase) {
  const all = rows.filter((m) => !m.has_playoff).map(replayed);
  // Two scheduled meetings can be real. Only unsettled copies yield to another row of the same home/away pairing.
  const isUnsettled = (m) => ["postponed", "suspended", "in_play", "awarded"].includes(m.status) ||
    (m.status === "finished" && !(Number.isFinite(m.home.score) && Number.isFinite(m.away.score)));
  const listed = new Set(all.filter((m) => !isUnsettled(m) && ["finished", "not_started"].includes(m.status)).map(pairOf));
  const matches = all.filter((m) => {
    if (!isUnsettled(m)) return true;
    const pair = pairOf(m);
    if (listed.has(pair)) return false;
    listed.add(pair);
    return true;
  });
  const kept = isPhase ? leaguePhaseMatches(matches) : matches;
  const known = kept.filter((m) => !isOver(m) && m.rates?.home > 0 && m.rates?.away > 0);
  const level = (side, of) => {
    const own = known.filter(of).map((m) => Math.log(m.rates[side]));
    return own.length ? mean(own) : mean(known.map((m) => Math.log(m.rates[side])));
  };
  const likely = (m, side) => Math.exp(level(side, (o) => o.home.id === m.home.id) + level(side, (o) => o.away.id === m.away.id) - level(side, () => true));
  return kept.map((m) => (isOver(m) || known.includes(m) || !known.length ? m : { ...m, rates: { home: likely(m, "home"), away: likely(m, "away") } }));
}

/** The league the club plays: the one that holds most of what it has left. */
export async function leagueOf(club, known, read) {
  const { label } = clubSeasonOf(known, club);
  const data = await actorSeason(read, "club", { team: club, season: label });
  const left = (c) => data.fixtures.filter((f) => f.league.id === c.id && f.status === "not_started").length;
  const [league] = data.competitions.filter((c) => !isInternational(c) && left(c)).sort((a, b) => left(b) - left(a));
  if (!league) throw new ToolRefusal("Ce club n'a plus de match de championnat à jouer cette saison.");
  return competitionOf(known, league.id);
}

/** What can be asked of a league's final table: { name of the chance: [the places that give it] }. */
function goalsOf(competitionId, count, isPhase) {
  const from = (first, last) => Array.from({ length: count }, (_, i) => i).filter((i) => i >= first && i < last);
  if (isPhase) return { huit_premiers: from(0, 8), barrages: from(8, 24), elimination: from(24, count) };
  const zones = leagueZones(competitionId, count);
  const of = (zone) => zones.flatMap((z, i) => (z === zone ? [i] : []));
  const isBelow = zones.includes("promotion");
  const goals = {
    champion: from(0, 1),
    ...(isBelow ? { montee: of("promotion"), barrage_de_montee: of("promotion-po") } : { podium: from(0, 3), quatre_premiers: from(0, 4), cinq_premiers: from(0, 5) }),
    ...(zones.includes("relegation") ? { barrage_de_relegation: of("relegation-po"), relegation: of("relegation") } : { trois_derniers: from(count - 3, count) }),
  };
  return Object.fromEntries(Object.entries(goals).filter(([, places]) => places.length));
}

const logit = (p) => Math.log(p / (1 - p));
/**
 * A published chance moved as far as the replays move theirs, in odds and not in points: 2 % never falls under zero.
 * What no replay does stays at nothing, and what they all do, sure.
 */
export function moved(published, before, after) {
  if (after === 0 || after === 1) return after;
  if (before === after) return published;
  const least = 0.5 / RUNS;
  const inside = (p) => Math.min(1 - least, Math.max(least, p));
  return 1 / (1 + Math.exp(-(logit(inside(published)) + logit(inside(after)) - logit(inside(before)))));
}

/**
 * Fit one place per club and one club per place (or the number of places in a European stage).
 * Share each small discrepancy across the finishes that moved. Alternating row and column corrections
 * also work when only a tiny share links two groups of clubs. Keep impossible and certain finishes fixed.
 */
function balance(adjusted, sizes, was, asked) {
  const unchanged = sizes.map((_, j) => was.every((row, i) => row[j] === asked[i][j]));
  // If rounding makes the fixed entries incompatible, release individual entries before whole races.
  for (const keep of [(i, j) => was[i][j] === asked[i][j], (_, j) => unchanged[j], () => false]) {
    const rows = adjusted.map((row, i) => row.map((p, j) => ({ p, fixed: asked[i][j] === 0 || asked[i][j] === 1 || keep(i, j) })));
    const columns = sizes.map((_, j) => rows.map((row) => row[j]));
    const lines = [...rows, ...columns];
    const totals = [...rows.map(() => 1), ...sizes];
    for (let pass = 0; pass < 1024; pass++) {
      let done = true;
      for (const [k, line] of lines.entries()) {
        const difference = totals[k] - line.reduce((sum, cell) => sum + cell.p, 0);
        if (Math.abs(difference) < 1e-13) continue;
        done = false;
        const free = line.filter((cell) => !cell.fixed && (difference > 0 || cell.p > 0));
        for (const cell of free) cell.p = Math.max(0, cell.p + difference / free.length);
      }
      if (done) return rows.map((row) => row.map((cell) => cell.p));
    }
  }
  return asked;
}

/** Fit disjoint places first, then add them for overlapping outcomes such as champion and podium. */
function chancesOf(teams, goals, isPhase, isLate, before, after) {
  const stage = { huit_premiers: "top8", barrages: "playoff", elimination: "out" };
  const names = Object.keys(goals);
  const columns = isPhase ? Object.values(goals) : teams.map((_, i) => [i]);
  const over = (row, places) => {
    const share = places.reduce((sum, i) => sum + row[i], 0);
    return share >= 1 - 1e-12 ? 1 : share;
  };
  const shares = (table) => teams.map((t) => columns.map((places) => over(table.get(t.id).places, places)));
  const was = shares(before), asked = shares(after);
  const published = teams.map((t, i) => columns.map((_, j) => {
    const p = isPhase ? t.stages?.[stage[names[j]]] : t.places?.[j];
    return isLate || !Number.isFinite(p) ? was[i][j] : p;
  }));
  const adjusted = published.map((row, i) => row.map((p, j) => moved(p, was[i][j], asked[i][j])));
  const fitted = isLate ? asked : balance(adjusted, columns.map((places) => places.length), was, asked);
  return teams.map((_, i) => Object.fromEntries(names.map((name, j) => {
    const places = isPhase ? [j] : goals[name];
    return [name, [over(published[i], places), over(fitted[i], places)]];
  })));
}

/** The next few forecasts are a lower bound, including any playoff forecasts outside this replay. */
function completeCalendar(teams, start, rows, matches) {
  const included = new Set(matches.map((m) => m.id));
  const outside = new Map();
  for (const m of rows) {
    if (included.has(m.id) || m.status !== "not_started" || !(m.forecast || m.rates)) continue;
    for (const id of [m.home_team?.id, m.away_team?.id]) outside.set(id, (outside.get(id) ?? 0) + 1);
  }
  return teams.every((t) => {
    const i = start.index.get(t.id);
    if (start.played[i] < t.played) return false;
    // A result in since publication moves from left to played without changing their sum.
    return start.played[i] + start.left[i] + (outside.get(t.id) ?? 0) >= t.played + (t.next?.matches ?? 0);
  });
}

/** Everything a scenario needs of a season: its matches, its table, the published projection. */
export async function seasonToReplay(chosen, known, read, club, today) {
  // A calendar-year club can already play the new league while still in last summer's European cup.
  const own = clubSeasonOf(known, club);
  const started = known.seasons.find((s) => s.id === own.label)?.chunks?.some((c) => c.leagueId === chosen.id && c.meta?.startDate <= today);
  const wanted = own.label === known.defaultSeason || started || chosen.seasons.includes(own.year) ? own : seasonOf(known, undefined, chosen);
  const edition = editionOf(chosen, wanted);
  const missing = read.missing(PROJECTION);
  const [projection, rows, standings] = await Promise.all([
    optional(read(PROJECTION, { competition: chosen.id, season: wanted.label, depth: missing ? null : "full" })),
    fixtures(read, { league: chosen.id, seasons: edition, status: "all", order: "asc" }),
    optional(read("/api/standings", { competition: chosen.id, season: edition })),
  ]);
  if (!projection?.teams?.length) throw new ToolRefusal(`Agonetic ne projette pas la fin de ${chosen.name} : seulement les championnats et la phase de ligue des coupes d'Europe.`);
  const isPhase = projection.format === "league-phase";
  const matches = seasonOfMatches(rows, isPhase);
  const start = seasonStart(matches);
  if (!start || projection.teams.some((t) => !start.index.has(t.id))) throw new ToolRefusal(`La saison de ${chosen.name} ne peut pas être rejouée ici : son calendrier est incomplet.`);
  if (!start.coming.length) throw new ToolRefusal(isPhase ? "La phase de ligue est finie : les tours à élimination directe ne se rejouent pas ici." : `${chosen.name} : plus de match à jouer cette saison.`);
  for (const [id, points] of deductionsOf(standings)) if (start.index.has(id)) start.points[start.index.get(id)] -= points;
  // An unmeasured transfer can still report a signing estimate without playing the season again.
  const replay = (change) => {
    if (!completeCalendar(projection.teams, start, rows, matches)) throw new ToolRefusal(`La saison de ${chosen.name} ne peut pas être rejouée ici : son calendrier est incomplet.`);
    return replaySeason(start, change);
  };
  return { chosen, label: wanted.label, projection, missing, isPhase, start, replay, goals: goalsOf(chosen.id, projection.teams.length, isPhase) };
}

/**
 * What a season becomes, club by club: [{ id, name, points, projected: [before, after], rank: [before, after],
 * chances: { name: [before, after] } }]. Before is the published projection. When a result came in since it was made,
 * before is our own replay of today's table, and `isLate` says so.
 */
export function compare({ projection, start, goals, isPhase, missing, chosen }, { before, after, bounds }) {
  const { teams } = projection;
  if (teams.length !== start.index.size || new Set(teams.map((t) => t.id)).size !== start.index.size)
    throw new ToolRefusal(`La saison de ${chosen.name} ne peut pas être rejouée ici : la projection et le calendrier ne comptent pas les mêmes clubs.`);
  const gap = mean(teams.map((t) => Math.abs(before.get(t.id).points - t.projectedPoints)));
  if (!(gap <= GAP_MAX)) throw new ToolRefusal(`La saison de ${chosen.name} ne peut pas être rejouée ici : son format n'est pas celui d'un championnat simple.`);
  const isLate = teams.some((t) => {
    const i = start.index.get(t.id);
    return t.played !== start.played[i] || (Number.isFinite(t.points) && t.points !== start.points[i]);
  });
  const chances = missing ? null : chancesOf(teams, goals, isPhase, isLate, before, after);
  const clubs = teams.map((t, i) => {
    const [own, asked] = [before.get(t.id), after.get(t.id)];
    const first = isLate ? own.points : t.projectedPoints;
    const [earned, maximum] = bounds.get(t.id);
    return {
      id: t.id,
      name: t.name,
      points: start.points[start.index.get(t.id)],
      earned,
      projected: [first, Math.max(earned, Math.min(maximum, first + (asked.points - own.points)))],
      chances: chances?.[i] ?? {},
    };
  });
  const rankIn = (i, replay) => {
    // Tied on points, use the replays' mean finishing place, which knows goal difference. Equal means share a rank.
    const places = new Map(clubs.map(({ id }) => [id, Math.round(RUNS * replay.get(id).places.reduce((sum, p, j) => sum + p * (j + 1), 0))]));
    return (club) => 1 + clubs.filter((other) => other.projected[i] > club.projected[i] ||
      (other.projected[i] === club.projected[i] && places.get(other.id) < places.get(club.id))).length;
  };
  const [was, is] = [rankIn(0, before), rankIn(1, after)];
  return { isLate, clubs: clubs.map((club) => ({ ...club, rank: [was(club), is(club)] })) };
}

const shift = ([before, after]) => ({ avant: before, apres: after });
const change = ([before, after]) => Math.abs(after - before);

/** The clubs of an answer, the named ones first, then those that move the most; one that does not move is left out. */
export function clubsOf({ clubs }, named, count = CLUBS_SHOWN) {
  const chance = (c) => Math.max(0, ...Object.values(c.chances).map(change));
  const weight = (c) => chance(c) + change(c.projected) / 100;
  const others = clubs
    .filter((c) => !named.includes(c.id) && (chance(c) >= 0.005 || change(c.projected) >= 0.3 || change(c.rank)))
    .sort((a, b) => weight(b) - weight(a));
  return [...named.map((id) => clubs.find((c) => c.id === id)).filter(Boolean), ...others].slice(0, Math.max(count, named.length));
}

/** One club of an answer, as the model reads it. A chance next to nothing before and after is left out, a little less so for a club named. */
export const lineOf = (c, isNamed) =>
  clean({
    id: c.id,
    club: c.name,
    points: c.points,
    points_projetes: shift(c.projected.map((p) => round(p, 1))),
    rang_projete: shift(c.rank),
    chances_pourcent: Object.fromEntries(Object.entries(c.chances).filter(([, pair]) => pair.some((p) => p >= (isNamed ? 0.0005 : 0.005))).map(([name, pair]) => [name, shift(pair.map(percent))])),
  });

/** The coming matches each wish stands for: Map(match id → { game, side, clubs }). */
function matchesOf(wishes, coming, nameOf) {
  const imposed = new Map();
  for (const wish of wishes) {
    const { club, against, prochains = 1 } = wish;
    const own = coming.filter(({ match: m }) => [m.home.id, m.away.id].includes(club) && (!against || [m.home.id, m.away.id].includes(against)));
    if (!own.length) throw new ToolRefusal(against ? `Plus de match à jouer entre ${nameOf(club)} et ${nameOf(against)} dans cette compétition.` : `Plus de match à jouer pour ${nameOf(club)} dans cette compétition.`);
    // « Deux victoires puis un nul » : a second wish for the same club goes on from the first.
    const free = own.filter(({ match }) => !imposed.get(match.id)?.clubs.has(club));
    if (!free.length) throw new ToolRefusal(`Tous les matchs restants de ${nameOf(club)} ont déjà un résultat imposé.`);
    if (prochains !== ALL_REMAINING && prochains > free.length) {
      const opponent = against ? ` contre ${nameOf(against)}` : "";
      throw new ToolRefusal(`Il reste ${free.length} match${free.length > 1 ? "s" : ""} pour ${nameOf(club)}${opponent}. Cette hypothèse en demande ${prochains}.`);
    }
    for (const game of prochains === ALL_REMAINING ? free : free.slice(0, prochains)) {
      const isHome = game.match.home.id === club;
      const side = wish.result === "draw" ? "draw" : (wish.result === "win") === isHome ? "home" : "away";
      const other = imposed.get(game.match.id);
      if (other && other.side !== side)
        throw new ToolRefusal(`Deux hypothèses se contredisent : ${nameOf(game.match.home.id)} – ${nameOf(game.match.away.id)} (${game.match.date}) ne peut pas avoir deux résultats.`);
      // The same result named from both sides advances both clubs' next wishes.
      if (other) other.clubs.add(club);
      else imposed.set(game.match.id, { game, side, clubs: new Set([club]) });
    }
  }
  return imposed;
}

export const simuler_saison = {
  title: "Et si ? La fin de saison",
  isDrawable: true,
  description:
    "« Et si Marseille gagne ses 3 prochains matchs ? » Rejoue la fin d'un championnat, ou de la phase de ligue d'une coupe d'Europe, avec des résultats imposés, et compare avant et après : points attendus, rang, chances de titre, de podium, de montée ou de relégation. Seuls les matchs de cette compétition comptent, les autres gardent leurs chances. À appeler pour toute question « et si » sur des résultats à venir. Ce sont des estimations, jamais un conseil de pari.",
  input: z.strictObject({
    hypotheses: z
      .array(
        z.strictObject({
          club: clubName,
          resultat: z.enum(["victoire", "nul", "defaite"]).describe("Résultat de ce club"),
          prochains: z.int().min(1).max(ALL_REMAINING).optional().describe(`Combien de ses prochains matchs finissent ainsi : 1 sans précision, ${ALL_REMAINING} pour tous ceux qui restent`),
          adversaire: clubName.optional().describe("Pour un match précis : son adversaire"),
        }),
      )
      .min(1)
      .max(8)
      .describe("Pour un même club, elles se suivent : 2 victoires puis 1 nul"),
    competition: competition.optional().describe("Sans elle, le championnat du premier club"),
  }),
  async run({ hypotheses, competition: text }, { read, catalogue, draw, today }) {
    const known = await catalogue(read);
    const names = [...new Set(hypotheses.flatMap((h) => [h.club, h.adversaire]).filter(Boolean))];
    const meant = new Map(await Promise.all(names.map(async (name) => [name, await clubOf(name, undefined, { read, catalogue })])));
    const idOf = (name) => meant.get(name)?.id;
    const first = idOf(names[0]);
    const season = await seasonToReplay(text ? competitionOf(known, text) : await leagueOf(first, known, read), known, read, first, today);
    const { chosen, label, projection, missing, start } = season;
    const nameOf = (id) => projection.teams.find((t) => t.id === id)?.name;
    const stranger = names.find((name) => !nameOf(idOf(name)));
    if (stranger) throw new ToolRefusal(`« ${stranger} » ne joue pas ${chosen.name} cette saison.`, { clubs: projection.teams.map((t) => t.name) });
    const coming = start.coming.toSorted((a, b) => byKickoff("asc")(a.match.row, b.match.row));
    const wishes = hypotheses.map((h) => ({ club: idOf(h.club), against: idOf(h.adversaire), prochains: h.prochains, result: RESULTS[h.resultat] }));
    const imposed = matchesOf(wishes, coming, nameOf);
    const result = compare(season, season.replay({ results: new Map([...imposed].map(([id, { side }]) => [id, side])) }));
    const named = [...new Set(wishes.map((w) => w.club))];
    const shown = clubsOf(result, named);
    const matches = [...imposed.values()].sort((a, b) => coming.indexOf(a.game) - coming.indexOf(b.game));
    const forecasts = matches.map(({ game, side }) => game.match.row.forecast?.[side]);
    draw?.(chartOfShift(season, result, named));
    return clean({
      competition: chosen.name,
      saison: label,
      matchs_imposes: matches.length,
      matchs: matches.slice(0, MATCHES_SHOWN).map(({ game: { match: m }, side }) =>
        clean({
          match: m.id,
          date: m.date,
          rencontre: `${nameOf(m.home.id)} – ${nameOf(m.away.id)}`,
          impose: side === "draw" ? "match nul" : `victoire : ${nameOf(m[side].id)}`,
          chance_publiee_pourcent: percent(m.row.forecast?.[side]),
        }),
      ),
      chance_que_tout_arrive_pourcent: forecasts.every(Number.isFinite) ? likelihood(forecasts.reduce((a, b) => a * b, 1)) : null,
      clubs: shown.map((c) => clean({ ...lineOf(c, named.includes(c.id)), points_apres_ces_matchs: named.includes(c.id) ? c.earned : null })),
      clubs_total: projection.teams.length,
      homonymes: [...meant.values()].flatMap((m) => doubtOf(m).homonymes),
      nom_approchant: [...meant.values()].map((m) => doubtOf(m).nom_approchant).find(Boolean),
      remarque: result.isLate ? "Le classement a changé depuis la dernière projection publiée. Le point de départ est recalculé avec le classement actuel." : null,
      reserve: reservedNote("Chances de titre, de podium, de montée ou de relégation", missing),
      page: pages.competition(chosen.id, label),
    });
  },
};

export const MEASURES = { champion: "champion", podium: "podium", quatre_premiers: "top4", cinq_premiers: "top5", trois_derniers: "bottom3", montee: "promotion", barrage_de_montee: "promotionPlayoff", barrage_de_relegation: "relegationPlayoff", relegation: "relegation", huit_premiers: "top8", barrages: "playoff", elimination: "out" };

/**
 * The chart of a scenario, before and after: the chance that changes most for the first club named, among the clubs that
 * have the most of it, or the points alone of those that move when the plan keeps the chances back.
 */
export function chartOfShift({ chosen, projection, missing }, result, named) {
  const first = result.clubs.find((c) => c.id === named[0]);
  const key = missing ? null : Object.keys(first.chances).toSorted((a, b) => change(first.chances[b]) - change(first.chances[a]))[0];
  const most = (c) => Math.max(...c.chances[key]);
  const race = key && result.clubs.filter((c) => !named.includes(c.id) && most(c) >= 0.005).sort((a, b) => most(b) - most(a));
  const shown = key ? [...result.clubs.filter((c) => named.includes(c.id)), ...race].slice(0, Math.max(CLUBS_SHOWN, named.length)) : clubsOf(result, named);
  const measures = [...(key ? [{ key: MEASURES[key], unit: "percent" }] : []), { key: "projectedPoints" }];
  const at = (c, i) => [...(key ? [percent(c.chances[key][i])] : []), round(c.projected[i], 1)];
  return {
    scope: [chosen.name, projection.season],
    isWhole: false,
    measures,
    rows: shown.map((c) => ({ name: c.name, page: pages.club(c.id), values: at(c, 1), before: at(c, 0) })),
  };
}
