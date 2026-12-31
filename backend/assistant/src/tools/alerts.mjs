/**
 * The alerts a reader asks Agon for: « préviens-moi quand un jeune explose en Ligue 2 ». Agon's alone: they write for the
 * reader's account, through `context.alerts` (agent/handler.mjs), which knows neither another account nor another address
 * than the session's. What is watched is the account API's (backend/account/src/alert-rules.mjs, alert-watch.mjs), read here
 * once so that the reader is told who is there already. Failure modes: backend/account/FAILURE_MODES.md, section 22.
 */
import { z } from "zod";
import { ALERT_TITLE_MAX } from "../../../../dashboard/shared/assistant-plans.js";
import { AGES, LEAGUES_MAX, STATS } from "../../../account/src/alert-rules.mjs";
import { createBirths, findsOf, RISE, STARTER } from "../../../account/src/alert-watch.mjs";
import { club, competition, player } from "./inputs.mjs";
import { METRICS } from "./players.mjs";
import { competitionOf, ToolRefusal } from "./scope.mjs";
import { playerOf } from "./search.mjs";
import { clean, pages } from "./shape.mjs";

const KINDS = { explose: "rise", s_impose: "starter", statistique: "stat", joueur: "player" };
const EVENTS = { match: "match", but: "goal", but_ou_passe: "involved" };
const LINES = { gardien: "G", defenseur: "D", milieu: "M", attaquant: "A" };
/** The statistics an alert waits on, as people say them. */
const FIGURES = Object.keys(METRICS).filter((name) => STATS.includes(METRICS[name]));
/** The fields each kind takes, beside its title. */
const FIELDS = {
  explose: ["competitions", "age_min", "age_max", "poste"],
  s_impose: ["competitions", "age_min", "age_max", "poste"],
  statistique: ["statistique", "seuil", "competitions", "age_min", "age_max", "poste", "minutes_minimum"],
  joueur: ["joueur", "club", "evenement"],
};
/** The most people named of those who are there already. */
const NAMED = 5;
const birthOf = createBirths();

const hasNone = () => new ToolRefusal("Les alertes ne sont pas disponibles ici.");
const age = (what) => z.int().min(AGES[0]).max(AGES[1]).optional().describe(what);

/** The rule of a question, its names turned into identifiers. */
async function ruleOf({ quoi, ...asked }, context) {
  const extra = Object.keys(asked).filter((key) => asked[key] !== undefined && !FIELDS[quoi].includes(key));
  if (extra.length) throw new ToolRefusal(`Une alerte « ${quoi} » ne prend pas : ${extra.join(", ")}.`);
  if (quoi === "joueur") {
    if (!asked.joueur) throw new ToolRefusal("Préciser le joueur.");
    const { id } = await playerOf(asked.joueur, undefined, context, asked.club);
    const { data } = await context.read(`/api/players/${id}`);
    return { kind: "player", player: { id, name: data.name }, on: EVENTS[asked.evenement ?? "match"] };
  }
  const known = await context.catalogue(context.read);
  const leagues = [...new Map((asked.competitions ?? []).map((text) => competitionOf(known, text)).map(({ id, name }) => [id, { id, name }])).values()];
  if (asked.age_min > asked.age_max) throw new ToolRefusal("L'âge minimum dépasse l'âge maximum.");
  const people = clean({ leagues, ageMin: asked.age_min, ageMax: asked.age_max, line: asked.poste && LINES[asked.poste] });
  if (quoi !== "statistique") {
    if (!leagues.length) throw new ToolRefusal(`Préciser une ou plusieurs compétitions, ${LEAGUES_MAX} au plus.`);
    return { kind: KINDS[quoi], ...people };
  }
  if (!asked.statistique || !asked.seuil) throw new ToolRefusal("Préciser la statistique et le seuil à atteindre.");
  return { kind: "stat", stat: METRICS[asked.statistique], min: asked.seuil, ...people, ...clean({ minutes: asked.minutes_minimum }) };
}

const MEANINGS = {
  rise: `Note Agonetic moyenne des cinq derniers matchs à ${RISE.last} ou plus (50 : un joueur ordinaire), en hausse d'au moins ${RISE.gain} points sur les cinq d'avant, hors retour de blessure.`,
  starter: `Au moins ${STARTER.last} minutes sur les cinq derniers matchs de son équipe (450 au plus), et ${STARTER.gain} de plus que sur les cinq d'avant.`,
  stat: "Total de la saison, dans les compétitions suivies ; une note est celle de la saison.",
  player: "Un e-mail après chaque match concerné, une fois les chiffres arrivés.",
};
const personOf = ({ detail: d }) => clean({ id: d.id, nom: d.name, age: d.age, club: d.team, chiffre: d.value ?? d.last, avant: d.before, page: pages.player(d.id) });

export const creer_alerte = {
  title: "Créer une alerte",
  description:
    "Crée une alerte pour le lecteur : Agonetic surveille toutes les heures et lui écrit par e-mail quand c'est vrai pour un nouveau joueur, ou après un nouveau match. « explose » : un joueur dont la note monte nettement ; « s_impose » : un joueur qui passe du banc au onze ; « statistique » : un joueur qui atteint un seuil au total de la saison ; « joueur » : les matchs, les buts ou les buts et passes d'un joueur précis. Elle ne sait surveiller rien d'autre : ni un club, ni un transfert, ni une blessure, ni un match à venir. Seulement quand le lecteur demande d'être prévenu.",
  input: z.strictObject({
    quoi: z.enum(Object.keys(KINDS)),
    titre: z.string().trim().min(3).max(ALERT_TITLE_MAX).regex(/^\P{C}+$/u).describe("Ce que dit l'alerte, en quelques mots et dans la langue du lecteur : « Un jeune explose en Ligue 2 »"),
    competitions: z.array(competition).min(1).max(LEAGUES_MAX).optional().describe("Obligatoire pour « explose » et « s_impose »"),
    age_min: age("Âge minimum, compris"),
    age_max: age("Âge maximum, compris : 22 pour « un jeune » sans autre précision"),
    poste: z.enum(Object.keys(LINES)).optional(),
    statistique: z.enum(FIGURES).optional(),
    seuil: z.number().positive().max(100_000).optional().describe("Le total de la saison à atteindre ; de 0 à 100 pour une note"),
    minutes_minimum: z.int().min(1).max(6000).optional(),
    joueur: player.optional(),
    club: club.optional().describe("Le club du joueur, si la question le dit : départage les homonymes"),
    evenement: z.enum(Object.keys(EVENTS)).optional().describe("Pour « joueur » ; match par défaut"),
  }),
  async run({ titre, ...asked }, context) {
    if (!context.alerts) throw hasNone();
    const rule = await ruleOf(asked, context);
    const { finds, undated, isWhole } = await findsOf(rule, { ...context, birthOf });
    if (!isWhole) throw new ToolRefusal("Trop de joueurs remplissent déjà cette condition pour qu'une alerte serve : demander au lecteur un seuil plus haut, une compétition ou un âge.");
    const { alert, isNew, left } = await context.alerts.create({ title: titre, rule, known: finds });
    const isPlayer = rule.kind === "player";
    return clean({
      alerte: { id: alert.id, titre: alert.title },
      existait_deja: isNew ? null : true,
      surveille: clean({ competitions: rule.leagues?.map(({ name }) => name), age_min: rule.ageMin, age_max: rule.ageMax, joueur: rule.player?.name, page: rule.player && pages.player(rule.player.id) }),
      condition: MEANINGS[rule.kind],
      envoi: "E-mail à l'adresse de son compte, au plus une fois par joueur et par saison, ou par match. Vérifiée toutes les heures.",
      deja_vrai: isPlayer ? null : { nombre: finds.length, joueurs: finds.slice(0, NAMED).map(personOf), remarque: finds.length ? "Déjà là : pas d'e-mail pour eux." : null },
      age_inconnu: undated.length ? { nombre: undated.length, joueurs: undated.slice(0, NAMED), remarque: "Agonetic n'a pas leur âge : l'alerte ne les prend pas." } : null,
      alertes_restantes: left,
    });
  },
};

export const mes_alertes = {
  title: "Ses alertes",
  description: "Les alertes du lecteur, et ce qu'elles ont trouvé. Avec « arreter », supprime celle de cet identifiant, seulement s'il le demande.",
  input: z.strictObject({ arreter: z.uuid().optional().describe("Identifiant donné par cet outil ou par creer_alerte") }),
  async run({ arreter }, { alerts }) {
    if (!alerts) throw hasNone();
    if (arreter && !(await alerts.stop(arreter))) throw new ToolRefusal("Aucune alerte avec cet identifiant : la liste donne les siennes.");
    const { alerts: held, max } = await alerts.list();
    return clean({
      arretee: arreter,
      nombre: held.length,
      maximum: max,
      alertes: held.map((one) => clean({ id: one.id, titre: one.title, creee_le: one.createdAt.slice(0, 10), trouvailles: one.found, dernieres: one.last?.names, dernier_jour: one.last?.at.slice(0, 10) })),
    });
  },
};
