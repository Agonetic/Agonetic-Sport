import { z } from "zod";
import { nationalTeamLabel } from "../../../../dashboard/frontend/src/services/national-flags.js";
import { actorSeason, byKickoff } from "./population.mjs";
import { optional } from "./players.mjs";
import { clubSeasonOf, competitionOf, editionOf, nationOf, seasonOf, ToolRefusal } from "./scope.mjs";
import { clean, fixtureOf, nationMatchOf, pages, recordOf, round, ROWS_MAX } from "./shape.mjs";
import { club as clubName, competition, edition, season } from "./inputs.mjs";
import { clubOf, doubtOf } from "./search.mjs";

const isInternational = (c) => /^INT/.test(c.country ?? "");
const mean = (values, digits = 2) => {
  const known = values.filter(Number.isFinite);
  return known.length ? round(known.reduce((a, b) => a + b, 0) / known.length, digits) : null;
};

export const fiche_club = {
  title: "Fiche d'un club",
  description:
    "La saison d'un club : bilan par compétition, moyennes par match (buts, xG, tirs, possession), cinq derniers et cinq prochains matchs, entraîneur, et sa place au Power Ranking d'Agonetic.",
  input: z.strictObject({ club: clubName, saison: season }),
  async run({ club: named, saison }, { read, catalogue }) {
    const known = await catalogue(read);
    const meant = await clubOf(named, saison, { read, catalogue });
    const club = meant.id;
    const { label } = clubSeasonOf(known, club, saison);
    const data = await actorSeason(read, "club", { team: club, season: label });
    const name = data.teams.find((t) => t.id === club)?.name ?? data.fixtures.map((f) => [f.home_team, f.away_team].find((t) => t.id === club)?.name)[0];
    if (!name) throw new ToolRefusal(`Aucun match de ce club en ${label} chez Agonetic.`);
    const own = (m) => (m.home.id === club ? m.home : m.away);
    const other = (m) => (m.home.id === club ? m.away : m.home);
    const played = data.fixtures.filter((f) => f.status === "finished").sort(byKickoff("desc"));
    const coming = data.fixtures.filter((f) => f.status === "not_started" && f.date).sort(byKickoff("asc"));
    const side = (f) => (f.home_team.id === club ? [f.score_home, f.score_away] : [f.score_away, f.score_home]);
    const measured = data.matches.filter((m) => m.status === "finished");
    // The power ranking of clubs is read beside their league's: the whole ranking stops at 200.
    const league = data.competitions.find((c) => !isInternational(c));
    const ranked = league && (await optional(read("/api/read/clubs", { leagues: league.id, season: label, page: 1, limit: 100 })));
    const power = ranked?.data?.clubs?.find((c) => c.id === club)?.power;
    return clean({
      id: club,
      nom: name,
      ...doubtOf(meant),
      saison: label,
      remarque: data.fixtures.length ? null : `Aucun match de ce club en ${label} chez Agonetic.`,
      entraineur: measured.length ? own([...measured].sort((a, b) => String(b.date).localeCompare(String(a.date)))[0]).coach : null,
      competitions: data.competitions.map((c) => ({ id: c.id, nom: c.name, bilan: recordOf(played.filter((f) => f.league.id === c.id), side) })),
      moyennes_par_match: measured.length
        ? clean({
            matchs_mesures: measured.length,
            xg: mean(measured.map((m) => own(m).xg)),
            xg_contre: mean(measured.map((m) => other(m).xg)),
            tirs: mean(measured.map((m) => own(m).shots), 1),
            tirs_contre: mean(measured.map((m) => other(m).shots), 1),
            possession: mean(measured.map((m) => own(m).possession), 1),
          })
        : null,
      derniers_matchs: played.slice(0, 5).map(fixtureOf),
      prochains_matchs: coming.slice(0, 5).map(fixtureOf),
      power_ranking: power && clean({ rang: power.rank, score: power.score, elo: power.elo, variation_elo_depuis_le_debut_de_saison: power.eloChange }),
      page: pages.club(club, saison || label !== known.defaultSeason ? label : null),
    });
  },
};

// Sources whose licence asks for a credit beside the data or the same licence for a copy: shown in the assistant with
// that credit, left out of the MCP server, which hands the data over (FAILURE_MODES.md, section 6).
const CREDITS = [
  [/^openligadb:/, "OpenLigaDB (ODbL)"],
  [/^open-cups:/, "OpenFootball ; The Fjelstul World Cup Database (© 2023 Joshua C. Fjelstul, CC BY-SA 4.0)"],
];
const creditOf = (match) => CREDITS.find(([edition]) => edition.test(match.edition ?? ""))?.[1] ?? null;

export const fiche_selection = {
  title: "Fiche d'une sélection",
  description:
    "Une équipe nationale : son bilan de la saison, son rang mondial Agonetic, ses derniers et prochains matchs, son parcours dans les grands tournois et ses joueurs de la dernière compétition. Accepte le nom de la sélection en français ou en anglais.",
  input: z.strictObject({ selection: z.string().trim().min(2).max(60).describe("Nom (« Espagne ») ou identifiant (t_…)"), saison: season }),
  async run({ selection, saison }, { read, catalogue, redistributes }) {
    const known = await catalogue(read);
    const { label } = seasonOf(known, saison);
    const listed = await read("/api/nations", { season: label });
    const nation = nationOf(listed.data.nations, selection);
    if (!nation) throw new ToolRefusal("Sélection inconnue d'Agonetic.");
    const { data } = await read(`/api/nations/${nation.id}`, { season: label });
    const matches = redistributes ? data.matches.filter((m) => !creditOf(m)) : data.matches;
    const played = matches.filter((m) => m.status === "finished").sort((a, b) => String(b.date).localeCompare(String(a.date))).slice(0, 8);
    const coming = matches.filter((m) => m.status === "not_started" && m.date).sort((a, b) => String(a.date).localeCompare(String(b.date))).slice(0, 5);
    const runs = redistributes ? [] : data.tournaments.slice(-10).reverse();
    const credits = new Set([...played, ...coming, ...runs.flatMap((t) => t.games)].map(creditOf).filter(Boolean));
    return clean({
      id: data.id,
      nom: nationalTeamLabel(data.name),
      saison: label,
      bilan_saison: data.record?.played ? { joues: data.record.played, victoires: data.record.wins, nuls: data.record.draws, defaites: data.record.losses, buts_pour: data.record.goalsFor, buts_contre: data.record.goalsAgainst } : null,
      classement_mondial_agonetic: data.ranking && clean({ rang: data.ranking.rank, sur: data.ranked, elo: round(data.ranking.elo, 0), provisoire: data.ranking.provisional || null }),
      derniers_matchs: played.map(nationMatchOf),
      prochains_matchs: coming.map(nationMatchOf),
      grands_tournois: runs.map((t) => clean({ tournoi: t.label, resultat: t.stage, matchs: t.matches })),
      joueurs: data.players?.rows?.length
        ? { competition: data.players.competition, liste: data.players.rows.slice(0, ROWS_MAX).map((p) => clean({ id: p.id, nom: p.name, club: p.club?.name, matchs: p.matches, minutes: p.minutes, buts: p.goals, passes_decisives: p.assists })) }
        : null,
      sources: [...credits],
      page: pages.nation(data.id, saison && label),
    });
  },
};

export const classement = {
  title: "Classement d'une compétition",
  description: "Le classement officiel d'un championnat ou d'une phase de ligue : points, victoires, nuls, défaites, buts. Donne tous les clubs du tableau.",
  input: z.strictObject({ competition, saison: edition }),
  async run({ competition: text, saison }, { read, catalogue }) {
    const known = await catalogue(read);
    const chosen = competitionOf(known, text);
    const wanted = seasonOf(known, saison, chosen);
    const edition = editionOf(chosen, wanted);
    const body = await read("/api/standings", { competition: chosen.id, season: edition });
    return clean({
      competition: chosen.name,
      pays: chosen.country,
      saison: body.season,
      releve_le: body.fetchedAt?.slice(0, 10),
      source: body.source,
      tableaux: body.tables.map((t) =>
        clean({
          nom: t.name,
          stage: t.stage,
          clubs: t.rows.map((r) => clean({ rang: r.position, id: r.id, club: r.name, page: saison && r.id && pages.club(r.id, wanted.label), points: r.points, joues: r.played, v: r.wins, n: r.draws, d: r.losses, bp: r.goalsFor, bc: r.goalsAgainst, diff: r.difference })),
        }),
      ),
      page: pages.competition(chosen.id, wanted.label),
    });
  },
};
