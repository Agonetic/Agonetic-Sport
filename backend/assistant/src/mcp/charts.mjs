/**
 * The chart of a read, drawn in the conversation by the applications that show MCP Apps (Claude, ChatGPT): a tool that can be
 * drawn names a page (`ui://`), the application opens it in a frame of its own and hands it the tool's result. Claude asks
 * for the server's list of resources after the call, and never for a page this list does not name (M33). The figures
 * travel in the result's `_meta`, which the model does not read: it has the same ones in the text, only those it asked for.
 * An application without MCP Apps shows neither. Failure modes: FAILURE_MODES.md, M27 to M33.
 */
import { createHash } from "node:crypto";
import { ResourceTemplate } from "@modelcontextprotocol/server";
import { CHART_VIEW } from "./chart-view.mjs";

export const CHART_MIME = "text/html;profile=mcp-app";
/** An application keeps the page of an address: a page changed has a new one. */
export const CHART_URI = `ui://agonetic-sport/chart-${createHash("sha256").update(CHART_VIEW).digest("hex").slice(0, 8)}.html`;

/** On the tool; the second name is for the hosts of before the specification. */
export const drawnTool = { ui: { resourceUri: CHART_URI }, "ui/resourceUri": CHART_URI };
/** On its result: the chart (view/chart.js reads it), and its page again, for an application that kept the tool without its `_meta`. */
export const withChart = (chart) => ({ ...drawnTool, "agonetic/chart": chart });
/** What the server says it does beside the protocol itself. */
export const CHART_EXTENSION = { "io.modelcontextprotocol/ui": {} };

/** The page: today's in the list, an older one for the conversation that asks for it. It loads nothing, and opens the site's pages alone. */
export function registerChartView(server, siteOrigin) {
  // `ui.domain` is left out: each application wants another form of it, and Claude refuses the page of one that is not its own.
  const _meta = {
    ui: { csp: {}, prefersBorder: false },
    "openai/widgetDomain": siteOrigin,
    "openai/widgetCSP": { connect_domains: [], resource_domains: [], redirect_domains: [siteOrigin] },
  };
  const about = { title: "Graphique", description: "La page qui dessine le graphique d'un résultat dans la conversation.", mimeType: CHART_MIME, _meta };
  const read = ({ href }) => ({ contents: [{ uri: href, mimeType: CHART_MIME, text: CHART_VIEW, _meta }] });
  server.registerResource("chart", CHART_URI, about, read);
  server.registerResource("chart-before", new ResourceTemplate("ui://agonetic-sport/chart-{version}.html", { list: undefined }), about, read);
}
