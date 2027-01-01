/**
 * A scout's work: a search for players on several criteria at once (/api/read/players/scout, Plus), the players whose
 * profile is the nearest to another's (/api/players/{id}/similar, Plus; with the age and the fit, Pro), and a
 * comparison on chosen criteria. Every figure is by 90 minutes and beside its place among the players of the same
 * position. Transfermarkt's values, which the second read holds, never leave this file.
 */
import { z } from "zod";
import { EUROPE_FOCUS } from "../../../../dashboard/shared/competition-scope.js";
import { club as clubName, competition, limit, player, season } from "./inputs.mjs";
import { METRICS, optional } from "./players.mjs";
import { POSITIONS } from "./rankings.mjs";
import { competitionOf, seasonOf, ToolRefusal } from "./scope.mjs";
import { clubOf, doubtOf, playerOf } from "./search.mjs";
import { clean, pages, reservedNote } from "./shape.mjs";

// Those where less is better, or that no position shares, say nothing of who is the best.
const { fautes_commises: _, fautes_subies: __, note_agonetic: ___, ...RANKED } = METRICS;
/** The criteria as people say them -> the read's own keys (backend/api/src/routes/scout.mjs, SCOUT_KEYS). */
export const CRITERIA = { ...RANKED, pourcentage_duels_gagnes: "duelRate", tirs_bloques: "blocks" };
const SHARES = new Set(["passAccuracy", "duelRate"]);

const MINUTES = 450;
const criteria = z.array(z.enum(Object.keys(CRITERIA))).min(1).max(6);
const minutes = z.int().min(90).max(6000).optional().describe(`${MINUTES} par défaut, au total sur les compétitions retenues`);
const competitions = z.array(competition).min(1).max(8).optional().describe("Sans elles, les sept grands championnats d'Europe et les coupes d'Europe");
const age = z.int().min(15).max(45).optional();

const SCOUT = "/api/read/players/scout";
const BIG = EUROPE_FOCUS.map((c) => c.id).sort().join(",");
const MEASURE = "valeurs : par 90 minutes, en % pour une précision ou des duels. mieux_que_pourcent : la part des joueurs de son poste qu'il dépasse, à minutes et compétitions égales. moyenne : celle de ces parts.";

/** What a search is made over: the read's own `leagues`, and its name. */
function scopeOf(known, asked = [], isEverywhere = false) {
  const chosen = asked.map((text) => competitionOf(known, text));
  if (chosen.length) return { leagues: chosen.map((c) => c.id).sort().join(","), names: chosen.map((c) => c.name) };
  return isEverywhere ? { leagues: "all", names: [], label: "toutes les compétitions suivies" } : { leagues: BIG, names: [], label: "sept grands championnats et coupes d'Europe", isEurope: true };
}

const pageOf = (id, given, label) => pages.player(id, given ? label : null);

/** A player of the read, his criteria under the names they were asked by. */
function lineOf(r, criteres, page) {
  const named = (figures) => clean(Object.fromEntries(criteres.map((name) => [name, figures[CRITERIA[name]]])));
  return clean({
    id: r.id, nom: r.name, age: r.age, club: r.team?.name, poste: r.position, score_agonetic: r.score, matchs: r.matches, minutes: r.minutes,
    valeurs: named(r.values), mieux_que_pourcent: named(r.ranks), moyenne: r.mean, page,
  });
}

/** What the page draws of them: a line each, every criterion with its place (components/AssistantComparison.jsx). */
function chartOf(rows, { criteres, scope, label, least, pageTo, reference }) {
  const keys = criteres.map((name) => CRITERIA[name]);
  const roles = new Set(rows.map((r) => r.role));
  return {
    scope: [...(scope?.names ?? []), label],
    isEurope: scope?.isEurope,
    position: roles.size === 1 ? rows[0].role : null,
    minutes: least,
    isWhole: false,
    measures: keys.map((key) => (SHARES.has(key) ? { key, unit: "percent" } : { key, base: "per90" })),
    rows: rows.map((r) => ({
      name: r.name, team: r.team?.name, page: pageTo(r.id), age: r.age, matches: r.matches, minutes: r.minutes,
      values: keys.map((key) => r.values[key]), ranks: keys.map((key) => r.ranks[key]), isReference: r.id === reference || null,
    })),
  };
}

/** The players named, measured over `leagues`; over every competition when one of them is not there. */
async function measured(read, ids, query) {
  const ask = async (leagues) => (await read(SCOUT, { ...query, leagues, among: ids.join(","), depth: "full" })).data.players;
  const here = await ask(query.leagues);
  if (here.length === ids.length || query.leagues === "all") return { rows: here, isWider: false };
  const everywhere = await ask("all");
  return everywhere.length > here.length ? { rows: everywhere, isWider: true } : { rows: here, isWider: false };
}
const WIDER = "Mesuré sur toutes les compétitions suivies, faute d'assez de minutes dans celles de la recherche.";

export const chercher_joueurs = {
  title: "Chercher des joueurs",
  isDrawable: true,
  description:
    "Le travail d'un recruteur : trouve les joueurs d'un poste, d'un âge et d'un niveau les meilleurs sur un ou plusieurs critères à la fois, par 90 minutes et comparés aux joueurs du même poste. « a_la_place_de » cherche un remplaçant : son poste, sans son club, avec ses propres chiffres à côté. « Bon devant le but » : buts, xg_hors_penalty, tirs_cadres et reussite_devant_le_but. « Moins de 23 ans » : age_maximum 22.",
  input: z.strictObject({
    criteres: criteria.describe("Deux à cinq qui disent ce que la question demande ; la moyenne de leurs rangs fait l'ordre"),
    postes: z.array(z.enum(Object.keys(POSITIONS))).min(1).max(4).optional(),
    a_la_place_de: player.optional(),
    age_minimum: age,
    age_maximum: age,
    score_minimum: z.number().min(0).max(100).optional().describe("Score Agonetic, le niveau sur 100"),
    minutes_minimum: minutes,
    competitions,
    partout: z.boolean().optional().describe("true : toutes les compétitions suivies, même de faible niveau"),
    sans_club: clubName.optional().describe("Le club dont écarter les joueurs"),
    saison: season,
    limite: limit,
  }),
  async run(input, { read, catalogue, draw }) {
    const { criteres, postes, a_la_place_de: named, age_minimum: from, age_maximum: to, score_minimum: score, minutes_minimum: least = MINUTES, sans_club: avoided, saison, limite = 5 } = input;
    if (from && to && from > to) throw new ToolRefusal("L'âge maximum est sous l'âge minimum.");
    if (new Set(criteres).size !== criteres.length) throw new ToolRefusal("Un critère est demandé deux fois.");
    const known = await catalogue(read);
    const { label } = seasonOf(known, saison);
    const scope = scopeOf(known, input.competitions, input.partout);
    const query = { season: label, leagues: scope.leagues, metrics: criteres.map((name) => CRITERIA[name]).join(","), minutes: least };
    const [meant, club] = await Promise.all([named && playerOf(named, saison, { read, catalogue }), avoided && clubOf(avoided, saison, { read, catalogue })]);
    const { rows: [replaced] = [], isWider } = meant ? await measured(read, [meant.id], query) : {};
    if (meant && !replaced && !postes) throw new ToolRefusal(`Ce joueur n'a pas ${least} minutes en ${label} : préciser le poste à chercher.`);
    const { data } = await read(SCOUT, {
      ...query,
      depth: "full",
      positions: (postes?.map((name) => POSITIONS[name]) ?? [replaced?.role].filter(Boolean)).join(","),
      minAge: from,
      maxAge: to,
      minScore: score,
      without: club?.id ?? replaced?.team?.id,
      // One more: the player himself, when his club is not the one left out.
      limit: limite + (meant ? 1 : 0),
    });
    const players = data.players.filter((r) => r.id !== meant?.id).slice(0, limite);
    const pageTo = (id) => pageOf(id, saison, label);
    if (players.length) draw?.(chartOf([replaced, ...players].filter(Boolean), { criteres, scope, label, least, pageTo, reference: replaced?.id }));
    return clean({
      saison: label,
      competitions: scope.names.length ? scope.names : scope.label,
      minutes_minimum: least,
      joueurs_retenus: data.total,
      mesure: MEASURE,
      a_remplacer: meant && (replaced ? clean({ ...lineOf(replaced, criteres, pageTo(replaced.id)), ...doubtOf(meant), remarque: isWider ? WIDER : null }) : clean({ id: meant.id, ...doubtOf(meant), remarque: `Moins de ${least} minutes en ${label} : pas mesuré.` })),
      joueurs: players.map((r) => lineOf(r, criteres, pageTo(r.id))),
      remarque: [
        !players.length && "Personne ne répond à tous ces critères : élargir l'âge, le poste ou les compétitions, ou baisser minutes_minimum.",
        data.unknownAges && `${data.unknownAges} joueur(s) écarté(s) faute d'âge connu.`,
        data.unmeasured && `${data.unmeasured} joueur(s) sans mesure sur l'un des critères.`,
      ].filter(Boolean).join(" "),
    });
  },
};

const AXES = { construction: "construction", creation: "creation", percussion: "percussion", defense: "defense", finishing: "finition" };

export const joueurs_ressemblants = {
  title: "Joueurs ressemblants",
  isDrawable: true,
  description:
    "Les joueurs dont le profil statistique de la saison est le plus proche de celui d'un joueur, partout où Agonetic a des données : ressemblance sur 100 et, selon l'offre du lecteur, un âge maximum, la compatibilité avec son rôle et le style de son club, et cinq axes de jeu. À croiser avec chercher_joueurs : se ressembler ne dit pas être bon.",
  input: z.strictObject({ joueur: player, club: clubName.optional().describe("Son club, si la question le dit"), age_maximum: age, saison: season, limite: limit }),
  async run({ joueur: named, club, age_maximum: to, saison, limite = 10 }, { read, catalogue, draw }) {
    const { label } = seasonOf(await catalogue(read), saison);
    const meant = await playerOf(named, saison, { read, catalogue }, club);
    const path = `/api/players/${meant.id}/similar`;
    const missing = read.missing(path, "limit=1");
    const body = await optional(read(path, { season: label, ...(!missing && { limit: limite, maxAge: to }) }));
    if (!body) throw new ToolRefusal(`Ce joueur n'a pas assez de minutes en ${label} pour être comparé.`);
    const rows = body.data.similar.slice(0, limite);
    const pageTo = (id) => pageOf(id, saison, label);
    draw?.({
      scope: [label],
      isWhole: true,
      measures: [{ key: "similarity" }, ...(missing ? [] : [{ key: "fit" }])],
      rows: rows.map((r) => ({ name: r.name, team: r.team?.name, page: pageTo(r.id), minutes: r.minutes, values: [r.similarity, ...(missing ? [] : [r.fit?.score])] })),
    });
    return clean({
      id: meant.id,
      ...doubtOf(meant),
      saison: label,
      joueurs_compares: body.data.compared,
      mesure: `ressemblance : 100 pour le même profil, 0 pour un joueur aussi éloigné que la moitié des autres.${missing ? "" : " compatibilite, qui fait l'ordre : la ressemblance, son rôle et le style de son club. profil : ses rangs sur 100, face aux joueurs de son poste."}`,
      joueurs: rows.map((r) =>
        clean({
          id: r.id, nom: r.name, age: missing ? null : r.age, club: r.team?.name, poste: r.position, ressemblance: r.similarity, compatibilite: r.fit?.score, score_agonetic: r.score, minutes: r.minutes,
          profil: r.axes && clean(Object.fromEntries(Object.entries(AXES).map(([key, name]) => [name, r.axes[key]]))), page: pageTo(r.id),
        }),
      ),
      reserve: reservedNote("Limite d'âge et compatibilité avec le club", missing),
    });
  },
};

export const comparer_joueurs = {
  title: "Comparer des joueurs",
  isDrawable: true,
  description:
    "Met deux à six joueurs côte à côte sur les critères choisis, par 90 minutes et avec leur rang parmi les joueurs de leur poste. Pour comparer des joueurs déjà nommés ou trouvés ; choisir des critères qui comptent à leur poste.",
  input: z.strictObject({ joueurs: z.array(player).min(2).max(6), criteres: criteria, minutes_minimum: minutes, competitions, saison: season }),
  async run({ joueurs: named, criteres, minutes_minimum: least = MINUTES, competitions: asked, saison }, { read, catalogue, draw }) {
    if (new Set(criteres).size !== criteres.length) throw new ToolRefusal("Un critère est demandé deux fois.");
    const known = await catalogue(read);
    const { label } = seasonOf(known, saison);
    const scope = scopeOf(known, asked);
    const meant = await Promise.all(
      named.map((text) =>
        playerOf(text, saison, { read, catalogue }).catch((error) => {
          if (error instanceof ToolRefusal) throw new ToolRefusal(`« ${text} » : ${error.message}`, error.details);
          throw error;
        }),
      ),
    );
    const ids = [...new Set(meant.map((one) => one.id))];
    if (ids.length < 2) throw new ToolRefusal("Il faut deux joueurs différents.");
    const { rows, isWider } = await measured(read, ids, { season: label, leagues: scope.leagues, metrics: criteres.map((name) => CRITERIA[name]).join(","), minutes: least });
    const pageTo = (id) => pageOf(id, saison, label);
    if (rows.length > 1) draw?.(chartOf(rows, { criteres, scope: isWider ? null : scope, label, least, pageTo }));
    const held = new Set(rows.map((r) => r.id));
    const doubts = meant.flatMap((one, i) => (one.others.length ? [{ demande: named[i], homonymes: one.others }] : []));
    return clean({
      saison: label,
      competitions: isWider ? "toutes les compétitions suivies" : scope.names.length ? scope.names : scope.label,
      minutes_minimum: least,
      mesure: MEASURE,
      joueurs: rows.map((r) => lineOf(r, criteres, pageTo(r.id))),
      sans_mesure: named.filter((_, i) => !held.has(meant[i].id)),
      autres_sens: doubts,
      remarque: held.size < ids.length ? `« sans_mesure » : moins de ${least} minutes en ${label}. fiche_joueur donne ce qu'on a d'eux.` : null,
    });
  },
};
