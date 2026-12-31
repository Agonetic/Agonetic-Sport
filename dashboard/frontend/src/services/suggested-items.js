/**
 * The clubs, nations and players of a ranking or a search, in the one shape that the onboarding popup and the followed
 * lists show. Apart from the popup's rules (account-onboarding.js), which the pages with a followed list do not need.
 * Tests: tests/account-onboarding.test.mjs.
 */
const CLUB_ID = /^t_[A-Za-z0-9]+$/;
const PLAYER_ID = /^p_[A-Za-z0-9]+$/;
const IMAGE_URL = /^https:\/\//;

const safeImage = (value) =>
  typeof value === "string" && IMAGE_URL.test(value) ? value : "";

function dedupeItems(rows, mapRow) {
  if (!Array.isArray(rows)) return [];
  const seen = new Set();
  const out = [];
  for (const row of rows) {
    const item = mapRow(row);
    if (!item || seen.has(item.id)) continue;
    seen.add(item.id);
    out.push(item);
  }
  return out;
}

/** B7: normalizes rows from /api/rankings/power?kind=clubs or /api/search (`clubs`). */
export function normalizeSuggestedClubs(body) {
  const rows = Array.isArray(body) ? body : (body?.rows ?? body?.clubs);
  return dedupeItems(rows, (row) => {
    const id = row?.teamId || row?.id;
    const name = row?.team || row?.name;
    if (
      typeof id !== "string" ||
      !CLUB_ID.test(id) ||
      typeof name !== "string" ||
      !name.trim()
    )
      return null;
    return {
      id,
      kind: "clubs",
      name: name.trim(),
      subtitle:
        typeof (row.league || row.meta || row.country) === "string"
          ? (row.league || row.meta || row.country).trim()
          : "",
      imageUrl: safeImage(row.imageUrl || row.teamImageUrl),
    };
  });
}

/** B7, B12: normalizes rows from /api/nations, which wraps them in `data`. */
export function normalizeSuggestedNations(body) {
  const own = body?.data ?? body;
  const rows = Array.isArray(own) ? own : (own?.nations ?? own?.rows);
  return dedupeItems(rows, (row) => {
    const id = row?.id || row?.teamId;
    const name = row?.name || row?.team;
    if (
      typeof id !== "string" ||
      !CLUB_ID.test(id) ||
      typeof name !== "string" ||
      !name.trim()
    )
      return null;
    return {
      id,
      kind: "nations",
      name: name.trim(),
      subtitle:
        typeof (row.confederation || row.country || row.meta) === "string"
          ? (row.confederation || row.country || row.meta).trim()
          : "",
      imageUrl: safeImage(row.imageUrl),
    };
  });
}

/** B7: normalizes rows from /api/rankings/power?kind=players or /api/search (`players`). */
export function normalizeSuggestedPlayers(body) {
  const rows = Array.isArray(body) ? body : (body?.rows ?? body?.players);
  return dedupeItems(rows, (row) => {
    const id = row?.playerId || row?.id;
    const name = row?.name;
    if (
      typeof id !== "string" ||
      !PLAYER_ID.test(id) ||
      typeof name !== "string" ||
      !name.trim()
    )
      return null;
    return {
      id,
      kind: "players",
      name: name.trim(),
      subtitle:
        typeof (row.team || row.meta) === "string"
          ? (row.team || row.meta).trim()
          : "",
      imageUrl: safeImage(row.imageUrl),
    };
  });
}
