export const RANKINGS = "application/json; rankings=v1";

/**
 * A cached answer can keep eight rankings of thousands of players. Store the
 * ordered IDs, scores in ten-thousandths and metric indices in three columns.
 * Each player's indices start with their count, preserving short lists too.
 * Small rankings and rows we can't represent exactly stay untouched.
 */
export function rankingColumns(rows, maxParts) {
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
    // Only exact unsigned integers round-trip through the typed columns.
    if (typeof score !== "number" || score > 100) return;
    scores[i] = Math.round(score * 1e4);
    if (!Object.is(scores[i] / 1e4, score)) return;

    const parts = row[2];
    if (!Array.isArray(parts) || parts.length > maxParts) return;
    const start = i * stride;
    keys[start] = parts.length;
    for (let j = 0; j < parts.length; j++) {
      if (typeof parts[j] !== "number") return;
      keys[start + 1 + j] = parts[j];
      if (!Object.is(keys[start + 1 + j], parts[j])) return;
    }
  }

  return { ids, scores, keys };
}

function compact(owner, name, maxParts, metrics) {
  const rows = owner[name];
  const packed = rows?.format === RANKINGS;
  const columns = packed ? rows : rankingColumns(rows, maxParts);
  if (!columns) return;
  let { ids, scores } = columns;
  const keys = packed ? Uint8Array.fromBase64(columns.keys) : columns.keys;
  const stride = 1 + maxParts;
  if (
    packed &&
    (!metrics ||
      !Array.isArray(ids) ||
      !Array.isArray(scores) ||
      ids.length !== scores.length ||
      keys.length !== ids.length * stride)
  )
    throw new Error();

  // Own the two JSON arrays just like the decoded keys. A later read after
  // collection can use these dense copies without consulting the response.
  if (packed) {
    ids = ids.slice();
    scores = scores.slice();
  }

  // Validate incoming columns while expanding them. Subsequent reads use
  // only our private, already checked arrays.
  const restore = (check) => {
    const result = new Array(ids.length);
    for (let i = 0; i < ids.length; i++) {
      const start = i * stride;
      const parts = new Array(keys[start]);
      const score = scores[i];
      if (
        check &&
        (typeof ids[i] !== "string" ||
          !ids[i] ||
          !Number.isInteger(score) ||
          score < 0 ||
          score > 1e6 ||
          !parts.length ||
          parts.length > maxParts)
      )
        throw new Error();
      for (let j = 0; j < parts.length; j++) {
        const part = keys[start + 1 + j];
        if (check && part >= metrics) throw new Error();
        parts[j] = part;
      }
      result[i] = [ids[i], score / 1e4, parts];
    }
    return result;
  };

  // Materialize the complete ranking before returning it. As with ordinary
  // rows, only the columns have to survive a collection.
  let live;
  const keep = (result) => {
    if (globalThis.WeakRef) live = new WeakRef(result);
    return result;
  };
  keep(packed ? restore(true) : rows);
  Object.defineProperty(owner, name, {
    enumerable: true,
    get: () => live?.deref() ?? keep(restore()),
  });
}

export function compactRankings(answer, metrics) {
  if (answer?.roles && typeof answer.roles === "object") {
    // The full profile compares up to fifteen metrics and a role up to three.
    compact(answer, "all", 15, metrics);
    for (const role of Object.keys(answer.roles))
      compact(answer.roles, role, 3, metrics);
  }
  return answer;
}
