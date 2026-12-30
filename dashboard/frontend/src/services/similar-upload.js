// The JSON header keeps keys, target and row IDs in order. A line feed
// separates it from one byte per percentile (0–100, or 255 for missing).
export const PERCENTILES = "application/gzip; format=percentiles-v1";
export const MAX_PLAYERS = 15_000;
export const MAX_METRICS = 60;

/** Leave other shapes and future, higher-precision scores in ordinary JSON. */
export function packPercentiles(body) {
  const question = JSON.parse(body);
  const { keys, rows } = question;
  if (
    !Array.isArray(keys) ||
    keys.length > MAX_METRICS ||
    !Array.isArray(rows) ||
    rows.length > MAX_PLAYERS
  )
    return;
  const ids = new Array(rows.length);
  const scores = new Uint8Array(rows.length * keys.length);
  let at = 0;
  for (let r = 0; r < rows.length; r++) {
    const row = rows[r];
    if (!Array.isArray(row) || row.length !== keys.length + 1) return;
    ids[r] = row[0];
    for (let i = 1; i < row.length; i++) {
      const score = row[i];
      if (
        score !== null &&
        (!Number.isInteger(score) || score < 0 || score > 100)
      )
        return;
      scores[at++] = score ?? 255;
    }
  }
  const header = new TextEncoder().encode(
    JSON.stringify({ ...question, rows: ids }) + "\n",
  );
  const bytes = new Uint8Array(header.length + scores.length);
  bytes.set(header);
  bytes.set(scores, header.length);
  return bytes;
}
