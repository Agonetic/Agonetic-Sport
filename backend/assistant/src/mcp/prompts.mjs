/**
 * Questions ready to pick, in the applications that list a server's prompts (Claude, in its « + » menu): the person fills in
 * a name or nothing, and the application sends the question as theirs. Each names the tools that answer it. The stores'
 * own examples are in plugins/agonetic-sport. Failure modes: FAILURE_MODES.md, M25 and M26.
 */
import { z } from "zod";

const named = (text) => z.string().trim().min(1).max(100).describe(text);
const ENDING = "Donne les chiffres d'Agonetic avec leur page, et réponds dans la langue de notre conversation, en français par défaut.";

/** `ask(given)`: the question's text, whatever was filled in. */
export const PROMPTS = Object.freeze({
  preparer_match: {
    title: "Prépare-moi le match de ce soir",
    description: "Forme des deux équipes, joueurs à suivre et chances de chacune, pour un match choisi ou pour l'affiche du soir",
    input: z.object({ match: named("Un match ou une équipe, par exemple « Arsenal - Chelsea ». Vide : l'affiche de ce soir").optional() }),
    ask: ({ match }) =>
      [
        match
          ? `Prépare-moi ce match : ${match}. Trouve-le avec calendrier ; pour une seule équipe, prends son prochain match.`
          : "Prépare-moi le match de ce soir. Cherche les matchs du jour avec calendrier et choisis l'affiche la plus intéressante, en disant pourquoi en une phrase. S'il n'y en a pas ce soir, prends la prochaine grande affiche.",
        "Lis ensuite fiche_club pour les deux équipes, ou fiche_selection pour deux sélections, et prevision_match.",
        "En quelques lignes : l'heure et l'enjeu, la forme de chacune, un ou deux joueurs à suivre de chaque côté, puis les chances de chacune selon Agonetic, présentées comme une estimation.",
        ENDING,
      ].join("\n"),
  },
  comparer_joueurs: {
    title: "Compare deux joueurs",
    description: "La saison de deux joueurs, chiffre par chiffre",
    input: z.object({ joueur_1: named("Le nom complet du premier joueur"), joueur_2: named("Le nom complet du second") }),
    ask: ({ joueur_1: one, joueur_2: other }) =>
      [
        `Compare la saison de ces deux joueurs : ${one ?? "le premier"} et ${other ?? "le second"}. Lis fiche_joueur pour chacun.`,
        "Un court tableau des chiffres qui comptent à leur poste, ramenés à 90 minutes si leurs temps de jeu sont très différents, puis ce qui les sépare en deux phrases.",
        ENDING,
      ].join("\n"),
  },
  point_equipe: {
    title: "Fais le point sur mon équipe",
    description: "Sa saison, ses derniers résultats, son prochain match et où elle peut finir",
    input: z.object({ equipe: named("Un club ou une sélection") }),
    ask: ({ equipe }) =>
      [
        `Fais le point sur la saison de ${equipe ?? "mon équipe"}. Lis fiche_club, ou fiche_selection pour une sélection, puis calendrier pour son prochain match et prevision_saison pour son championnat.`,
        "En quelques lignes : son classement, sa forme, ses joueurs les plus décisifs, son prochain match, et où elle peut finir selon Agonetic, présenté comme une estimation.",
        ENDING,
      ].join("\n"),
  },
  classer_joueurs: {
    title: "Les meilleurs joueurs d'une compétition",
    description: "Le classement d'une statistique, en graphique là où l'application sait l'afficher",
    input: z.object({ competition: named("Par exemple « Ligue 1 » ou « Ligue des champions »"), statistique: named("Buts, passes décisives, tirs, dribbles, note… Vide : les buts").optional() }),
    ask: ({ competition, statistique }) =>
      [`Qui sont les meilleurs joueurs de ${competition ?? "la compétition"} cette saison, sur cette statistique : ${statistique ?? "les buts"} ? Lis meilleurs_joueurs, puis dis ce qui ressort en deux ou trois phrases.`, ENDING].join("\n"),
  },
  fin_de_saison: {
    title: "Comment va finir le championnat ?",
    description: "Les chances de titre et de podium selon Agonetic, en graphique là où l'application sait l'afficher",
    input: z.object({ competition: named("Par exemple « Premier League »") }),
    ask: ({ competition }) =>
      [`Comment peut finir la saison de ${competition ?? "la compétition"} ? Lis prevision_saison et classement, puis dis qui est favori, qui peut encore y croire et ce qui s'est joué récemment. Ce sont des estimations d'un modèle : présente-les ainsi.`, ENDING].join("\n"),
  },
});
