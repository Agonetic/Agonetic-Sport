import { searchIdentities } from "./global-search-client.js";

const normalized = (value) =>
  String(value || "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
const affixes = new Set(["fc", "cf", "afc", "sc", "ac"]);
function withoutAffixes(value) {
  const words = normalized(value).split(" ").filter(Boolean);
  while (words.length > 1 && affixes.has(words[0])) words.shift();
  while (words.length > 1 && affixes.has(words.at(-1))) words.pop();
  return words.join(" ");
}
const barcaReserve = new Set([
  "fc barcelona b",
  "barcelona b",
  "barca b",
  "fc barcelona athletic",
  "barcelona athletic",
  "barca athletic",
  "fc barcelona atletic",
  "barcelona atletic",
  "barca atletic",
]);

function matchingClubs(teams, predicate) {
  const unique = new Map();
  for (const team of teams || []) {
    if (!team?.name || !predicate(team.name)) continue;
    const key = team.id || `name:${normalized(team.name)}`;
    if (!unique.get(key)) unique.set(key, team.imageUrl || "");
  }
  return {
    count: unique.size,
    crest: unique.size === 1 ? unique.values().next().value : "",
  };
}

/** Return a source URL only when the observed club identity is unambiguous. */
export function marketClubCrest(name, teams) {
  const key = normalized(name);
  if (!key) return "";
  let match = matchingClubs(
    teams,
    (candidate) => normalized(candidate) === key,
  );
  if (!match.count) {
    const core = withoutAffixes(name);
    match = matchingClubs(
      teams,
      (candidate) => withoutAffixes(candidate) === core,
    );
  }
  if (!barcaReserve.has(key) || match.crest || match.count > 1)
    return match.crest;

  // Barcelona’s reserves may borrow the parent crest only if no reserve
  // has one and the search did not return several possible identities.
  const reserve = matchingClubs(teams, (candidate) =>
    barcaReserve.has(normalized(candidate)),
  );
  if (reserve.crest || reserve.count > 1) return reserve.crest;
  return matchingClubs(
    teams,
    (candidate) => withoutAffixes(candidate) === "barcelona",
  ).crest;
}

/** Bounded, independently recoverable reads through Agonetic's own identity search. */
export async function loadMarketClubCrests(names, season, { signal } = {}) {
  const result = new Map();
  const requests = new Map();
  const pending = [
    ...new Set(
      (names || []).filter((name) => typeof name === "string" && name.trim()),
    ),
  ];
  let cursor = 0;
  async function worker() {
    while (cursor < pending.length) {
      signal?.throwIfAborted();
      const name = pending[cursor++];
      const query = barcaReserve.has(normalized(name))
        ? "barcelona"
        : withoutAffixes(name);
      try {
        if (!requests.has(query)) {
          requests.set(query, searchIdentities(query, season, { signal }));
        }
        const matches = await requests.get(query);
        signal?.throwIfAborted();
        result.set(
          name,
          matches.clubsHasMore ? "" : marketClubCrest(name, matches.clubs),
        );
      } catch (error) {
        if (signal?.aborted) throw signal.reason || error;
        result.set(name, "");
      }
    }
  }
  await Promise.all(
    Array.from({ length: Math.min(2, pending.length) }, worker),
  );
  return Object.fromEntries(result);
}
