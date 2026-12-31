/**
 * The reading tools, the same for the site's assistant and for the MCP server (TOOLS), then Agon's own. Each reads Agonetic's public API
 * with the reader's own pass and gives a short answer. None but the alerts (alerts.mjs) writes, and none takes an address, a path or SQL.
 *
 * Left out of every tool on purpose (FAILURE_MODES.md, section 6): bookmakers' odds, Transfermarkt's values, contracts,
 * transfers and injuries, football-data.co.uk's archives, UEFA's and FIFA's coefficients, photos and crests, the
 * operators' routes, and any read in bulk.
 */
import { z } from "zod";
import { dossier_match } from "../dossier/tool.mjs";
import { ReadRefusal } from "./api.mjs";
import { chartOf } from "./chart.mjs";
import { analyser_club } from "./investigation.mjs";
import { rechercher } from "./search.mjs";
import { fiche_joueur, meilleurs_joueurs } from "./players.mjs";
import { classement, fiche_club, fiche_selection } from "./teams.mjs";
import { calendrier, match, prevision_match } from "./matches.mjs";
import { ballon_or, classement_agonetic, prevision_saison } from "./rankings.mjs";
import { chercher_joueurs, comparer_joueurs, joueurs_ressemblants } from "./recruiter.mjs";
import { simuler_saison } from "./scenarios.mjs";
import { creer_alerte, mes_alertes } from "./alerts.mjs";
import { ToolRefusal } from "./scope.mjs";
import { planName, UNNAMED } from "./shape.mjs";
import { simuler_transfert } from "./transfers.mjs";

// The order is part of the prompt's cached prefix: a new tool goes at the end.
export const TOOLS = Object.freeze({
  rechercher,
  fiche_joueur,
  fiche_club,
  fiche_selection,
  match,
  calendrier,
  classement,
  classement_agonetic,
  meilleurs_joueurs,
  prevision_match,
  prevision_saison,
  ballon_or,
  chercher_joueurs,
  joueurs_ressemblants,
  comparer_joueurs,
  simuler_saison,
  simuler_transfert,
  analyser_club,
});

/**
 * Agon's alone, never on the MCP server: they ask the model for more at our expense, or write for the reader's account.
 * They come after the others, a new one at the end.
 */
export const OWN_TOOLS = Object.freeze({
  creer_alerte,
  mes_alertes,
  dossier_match,
});

/** All that Agon has, in the order the model is given them. */
export const AGENT_TOOLS = Object.freeze({ ...TOOLS, ...OWN_TOOLS });

/** A tool's input as JSON Schema. */
export function inputSchemaOf(tool) {
  const { $schema: _, ...schema } = z.toJSONSchema(tool.input, { io: "input" });
  return schema;
}

const REFUSALS = {
  not_found: () => ({ erreur: "Agonetic n'a pas cette donnée." }),
  invalid: () => ({ erreur: "Demande refusée : vérifier les identifiants et les filtres." }),
  busy: () => ({ erreur: "Donnée momentanément indisponible. Réessayer dans un instant." }),
  changed: () => ({ erreur: "Les données viennent d'être mises à jour pendant la lecture. Réessayer dans un instant." }),
  reserved: ({ level }) => ({ erreur: level === UNNAMED ? "Donnée hors de l'offre de ce compte." : `Donnée réservée à l'offre ${planName(level)}.`, reserve: true }),
};

/**
 * Runs one tool: `{ ok, value }`, `value` being what the model reads, a refusal included. Only a fault of our own
 * code or a cancelled question is thrown. `context`: { read, catalogue, today, redistributes }, and for Agon alone `alerts` (the reader's own) and `writer` (dossier/tool.mjs). `isDrawn`: the lines are
 * for the page too, as `chart` (chart.mjs), when the read can be drawn. `tools`: those the caller offers; Agon's own
 * are unknown to a caller that does not name them. `spend(usage)`: told of what a tool asked of the model itself, as
 * the API says it, for the question's cost; a tool that needs it is one of Agon's own.
 */
export async function runTool(name, input, context, { isDrawn = false, tools = TOOLS, spend } = {}) {
  if (!Object.hasOwn(tools, name)) return { ok: false, value: { erreur: "Outil inconnu." } };
  const tool = tools[name];
  const parsed = tool.input.safeParse(input);
  if (!parsed.success)
    return { ok: false, value: { erreur: "Paramètres invalides.", details: parsed.error.issues.slice(0, 5).map((i) => `${i.path.join(".") || "entrée"} : ${i.message}`) } };
  let chart = null;
  const draw = isDrawn && tool.isDrawable ? (lines) => (chart = chartOf(lines)) : null;
  try {
    const value = await tool.run(parsed.data, { ...context, draw, spend });
    return { ok: true, value, ...(chart && { chart }) };
  } catch (error) {
    if (error instanceof ToolRefusal) return { ok: false, value: { erreur: error.message, ...error.details } };
    if (error instanceof ReadRefusal) return { ok: false, value: REFUSALS[error.kind](error) };
    throw error;
  }
}
