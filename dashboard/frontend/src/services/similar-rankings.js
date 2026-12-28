/**
 * A cached answer can keep eight rankings of thousands of players. Store the
 * ordered IDs, scores in ten-thousandths and metric indices in three columns.
 * Each player's indices start with their count, preserving short lists too.
 * Small rankings and rows we can't represent exactly stay untouched.
 */
function compact(owner, name, maxParts) {
  const rows = owner[name];
  if (!Array.isArray(rows) || rows.length < 512) return;
  const ids = new Array(rows.length);
  const scores = new Uint32Array(rows.length);
  const stride = 1 + maxParts;
  const keys = new Uint8Array(rows.length * stride);
  for (let i = 0; i < rows.length; i++) {
    const row = rows[i];
    if (!Array.isArray(row) || row.length !== 3 || typeof row[0] !== "string")
      return;
    ids[i] = row[0];
    const score = row[1];
    if (!Number.isFinite(score) || score < 0 || score > 100) return;
    scores[i] = Math.round(score * 1e4);
    if (!Object.is(scores[i] / 1e4, score)) return;

    const parts = row[2];
    if (!Array.isArray(parts) || parts.length > maxParts) return;
    const start = i * stride;
    keys[start] = parts.length;
    for (let j = 0; j < parts.length; j++) {
      if (!Number.isInteger(parts[j])) return;
      keys[start + 1 + j] = parts[j];
      if (!Object.is(keys[start + 1 + j], parts[j])) return;
    }
  }

  // Reuse the parsed rows while they are still alive. After collection, or
  // without WeakRef, only the ranking being read needs to be restored.
  let live = typeof WeakRef === "function" ? new WeakRef(rows) : null;
  Object.defineProperty(owner, name, {
    enumerable: true,
    get() {
      const held = live?.deref();
      if (held) return held;
      const result = new Array(ids.length);
      for (let i = 0; i < ids.length; i++) {
        const start = i * stride;
        const parts = new Array(keys[start]);
        for (let j = 0; j < parts.length; j++) parts[j] = keys[start + 1 + j];
        result[i] = [ids[i], scores[i] / 1e4, parts];
      }
      if (live) live = new WeakRef(result);
      return result;
    },
  });
}

export function compactRankings(answer) {
  if (answer?.roles && typeof answer.roles === "object") {
    // The full profile compares up to fifteen metrics and a role up to three.
    compact(answer, "all", 15);
    for (const role of Object.keys(answer.roles))
      compact(answer.roles, role, 3);
  }
  return answer;
}
