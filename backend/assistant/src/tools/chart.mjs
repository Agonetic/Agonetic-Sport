/**
 * What the site's page draws of a read (components/AssistantChart.jsx), beside what the model reads of it: the figures
 * go from the read to the page, and the model never types them again. FAILURE_MODES.md, section 7.
 *
 *   { scope, isEurope?, position?, round?, from?, to?, minutes?, isWhole, measures: [{ key, base?, unit? }],
 *     rows: [{ name, team?, page?, age?, matches?, minutes?, values, ranks?, isReference?, before? }] }
 *
 * `scope`: names, shown as they are; `isEurope`: over the Top 7 and the UEFA cups, which the page names in its own language. `values`: one per measure, null when unknown, in % when its `unit` is "percent".
 * `ranks`: with them the lines are a comparison (components/AssistantComparison.jsx), every measure at once, in the order
 * given: the place of each value from 0 to 100 among the players of `position`. `isReference`: the one the others are compared to.
 * `before`: the same figures before what was asked (scenarios.mjs), on every line or on none.
 * `isWhole`: false when there are lines below the last one, so the page offers no other order of a list it holds a part of.
 */
import { clean } from "./shape.mjs";

/** The most rows a chart is given: the read's own page. */
export const CHART_ROWS = 100;
/** The most when the chart leaves the site, in the reader's own application (the MCP server): a hundred names a call is a copy. */
export const CHART_ROWS_OUTSIDE = 50;
/** Fewer lines than this are a sentence, not a chart. */
const ROWS_MIN = 3;

/**
 * The chart, or null when there is too little to draw or a figure is below zero, which a bar cannot say; a comparison
 * draws the places, so it takes two lines and any figure.
 */
export function chartOf({ rows, ...rest }) {
  if (rows[0]?.ranks) return rows.length > 1 ? clean({ ...rest, rows: rows.map(clean) }) : null;
  const isDrawn = ({ values, before }) => Number.isFinite(values[0]) && values.every((v) => !(v < 0)) && (!before || before.every((v) => v >= 0));
  const drawn = rows.filter(isDrawn);
  if (drawn.length < ROWS_MIN || drawn.length !== rows.length) return null;
  return clean({ ...rest, rows: rows.map(clean) });
}
