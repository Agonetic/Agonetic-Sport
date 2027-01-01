/**
 * What the chart of an answer draws (components/AssistantChart.jsx), from the lines the read gave
 * (backend/assistant/src/tools/chart.mjs). Tests: tests/assistant-chart.test.mjs.
 */

/** The lines drawn at first, then at each « more ». */
export const ROWS_SHOWN = 10;
/** The fewest lines that raising the minutes may leave. */
const ROWS_LEFT = 3;
/** The totals that are also read by 90 minutes. */
const BY_90 = ["goals", "assists", "xg", "npxg", "xa"];

/** Whether its lines are a comparison: every measure at once, with its place (components/AssistantComparison.jsx). */
export const isComparison = ({ rows }) => Boolean(rows[0]?.ranks);

/** The highest figure of each measure of a comparison, by its place in `measures`; null when nobody has one. */
export const bestOf = ({ measures, rows }) =>
  measures.map((_, index) => {
    const known = rows
      .map((row) => row.values[index])
      .filter((value) => Number.isFinite(value));
    return known.length ? Math.max(...known) : null;
  });

/**
 * The measures of a chart, { key, base?, unit?, valueOf, wasOf, isRanked }; `wasOf`: the same figure before what was asked
 * (« et si… »), undefined in any other chart. A total is also given by 90 minutes; it ranks
 * the lines only when the chart holds every player, since the best by 90 minutes may be under the last of the best
 * totals.
 */
export function measuresOf({ measures, isWhole, rows }) {
  const all = measures.map((measure, index) => ({
    ...measure,
    isRanked: true,
    valueOf: (row) => row.values[index],
    wasOf: (row) => row.before?.[index],
  }));
  // A bar cannot say a figure under zero, which only a comparison may hold.
  const drawn = all.filter(({ valueOf }) =>
    rows.every((row) => !(valueOf(row) < 0)),
  );
  const given = drawn.length ? drawn : all;
  const [first] = given;
  const isTimed = rows.every((row) => row.minutes > 0);
  if (first.base !== "total" || !BY_90.includes(first.key) || !isTimed)
    return given;
  const valueOf = (row) => (first.valueOf(row) * 90) / row.minutes;
  return [
    ...given,
    { key: first.key, base: "per90", isRanked: isWhole, valueOf, wasOf() {} },
  ];
}

/** The minutes a reader can ask for, { min, max, step }, or null when there is nothing to choose. */
export function minutesOf({ rows, minutes: min = 0, isWhole }) {
  if (!rows.every((row) => Number.isFinite(row.minutes))) return null;
  // Under the best of a longer list, the ten lines left are still the ten best of those who played as much.
  const left = isWhole ? ROWS_LEFT : ROWS_SHOWN;
  const top = rows.map((row) => row.minutes).sort((a, b) => b - a)[left - 1];
  const step = top - min > 1000 ? 10 : 1;
  const max = min + Math.floor((top - min) / step) * step;
  return max > min ? { min, max, step } : null;
}

/** The lines of a measure, the highest first; at the same figure, first the one who played the least. */
export const linesOf = (rows, { valueOf, wasOf }, minutes = 0) =>
  rows
    .filter((row) => Number.isFinite(valueOf(row)) && !(row.minutes < minutes))
    .map((row) => ({ row, value: valueOf(row), was: wasOf?.(row) }))
    .sort((a, b) => b.value - a.value || a.row.minutes - b.row.minutes || 0);

/** A row's figure as `text` writes it, « before → after » where the two read differently. */
export const shiftOf = ({ valueOf, wasOf }, row, text) => {
  const was = wasOf?.(row);
  const [now, before] = [text(valueOf(row)), Number.isFinite(was) && text(was)];
  return before && before !== now ? `${before} → ${now}` : now;
};

/** The figure the longest bar stands for, before or after. */
export const highestOf = (lines) =>
  Math.max(...lines.map(({ value, was = 0 }) => Math.max(value, was)), 0) || 1;

/** The decimals of a measure's figures, the same on every line. */
export const digitsOf = (rows, { base, valueOf, wasOf }) =>
  rows
    .flatMap((row) => [valueOf(row), wasOf?.(row)])
    .every((value) => value == null || Number.isInteger(value))
    ? 0
    : base && base !== "total"
      ? 2
      : 1;

/** One label for the site, the shared image and the embedded chart. A small chance is still possible. */
export function chartFigure(rows, measure, row, locale) {
  const digits = digitsOf(rows, measure);
  const isShare = measure.unit === "percent";
  const number = new Intl.NumberFormat(locale, {
    style: isShare ? "percent" : "decimal",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  return shiftOf(measure, row, (value) => {
    if (!isShare) return number.format(value);
    if (value > 0 && value < 0.1) return `< ${number.format(0.001)}`;
    if (value > 99.9 && value < 100) return `> ${number.format(0.999)}`;
    return number.format(value / 100);
  });
}
