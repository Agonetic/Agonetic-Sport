/**
 * All that Agon has. Its own tools live here and not in tools/index.mjs: the MCP server loads that one, and would carry the
 * model's client for nothing (FAILURE_MODES.md, M35).
 */
import { dossier_match } from "../dossier/tool.mjs";
import { creer_alerte, mes_alertes } from "../tools/alerts.mjs";
import { TOOLS } from "../tools/index.mjs";

/**
 * Agon's alone, never on the MCP server: they ask the model for more at our expense, or write for the reader's account.
 * They come after the others, a new one at the end.
 */
export const OWN_TOOLS = Object.freeze({
  creer_alerte,
  mes_alertes,
  dossier_match,
});

/** In the order the model is given them. */
export const AGENT_TOOLS = Object.freeze({ ...TOOLS, ...OWN_TOOLS });
