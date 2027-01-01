/** A level among the same players or clubs, in the five steps of theme.css (`--mq-*`): one scale on every page. */
export function tone(percentile) {
  if (percentile == null) return "mid";
  if (percentile >= 80) return "pos-2";
  if (percentile >= 60) return "pos-1";
  if (percentile >= 40) return "mid";
  if (percentile >= 20) return "neg-1";
  return "neg-2";
}
export const toneVar = (percentile) => `var(--mq-${tone(percentile)})`;
