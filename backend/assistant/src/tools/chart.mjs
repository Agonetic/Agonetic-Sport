/**
 * What the site's page draws of a read (components/AssistantChart.jsx), beside what the model reads of it: the figures
 * go from the read to the page, and the model never types them again. FAILURE_MODES.md, section 7.
 *
 *   { scope, round?, from?, to?, minutes?, isWhole, measures: [{ key, base?, unit? }], rows: [{ name, team?, page?, matches?, minutes?, values, before? }] }
 *
 * `scope`: names, shown as they are. `values`: one per measure, null when unknown, in % when its `unit` is "percent".
 * `before`: the same figures before what was asked (scenarios.mjs), on every line or on none.
 * `isWhole`: false when there are lines below the last one, so the page offers no other order of a list it holds a part of.
 */
import { clean } from "./shape.mjs";

/** The most rows a chart is given: the read's own page. */
export const CHART_ROWS = 100;
/** Fewer lines than this are a sentence, not a chart. */
const ROWS_MIN = 3;

/** The chart, or null when there is too little to draw or a figure is below zero, which a bar cannot say. */
export function chartOf({ rows, ...rest }) {
  const isWhole = ({ values, before }) => Number.isFinite(values[0]) && values.every((v) => !(v < 0)) && (!before || before.every((v) => v >= 0));
  const drawn = rows.filter(isWhole);
  if (drawn.length < ROWS_MIN || drawn.length !== rows.length) return null;
  return clean({ ...rest, rows: rows.map(clean) });
}
