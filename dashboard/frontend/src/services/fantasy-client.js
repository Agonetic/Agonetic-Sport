/**
 * Browser client for same-origin /api/fantasy/* endpoints.
 * All external fantasy API traffic stays server-side (zero CORS issues, cached bootstraps).
 */

async function postJson(url, body, { signal } = {}) {
  let res = null,
    data = null;
  try {
    res = await fetch(url, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        accept: "application/json",
      },
      body: JSON.stringify(body),
      cache: "no-store",
      signal,
    });
    data = await res.json();
  } catch {}
  if (!res?.ok || !data?.ok) {
    return {
      ok: false,
      status: res?.status ?? 0,
      code: data?.code || "UPSTREAM_UNAVAILABLE",
      message: data?.message || "",
    };
  }
  return data;
}

export function syncFantasyProvider(
  { providerId, teamId, subTeamId = "", season = "" },
  options,
) {
  return postJson(
    "/api/fantasy/sync",
    { providerId, teamId, subTeamId, season },
    options,
  );
}

export function resolveFantasyRoster(
  { providerId, text = "", names = null, season = "" },
  options,
) {
  return postJson(
    "/api/fantasy/resolve",
    { providerId, text, names, season },
    options,
  );
}

async function fantasyGet(path, query, empty, signal) {
  try {
    const res = await fetch(
      `/api/fantasy/${path}?${new URLSearchParams(query)}`,
      {
        headers: { accept: "application/json" },
        ...(path === "market" ? {} : { cache: "no-store" }),
        signal,
      },
    );
    const data = await res.json();
    if (res.ok && data?.ok) return data;
  } catch {
    // All callers render the same unavailable state for a rejected or invalid reply.
  }
  return { ok: false, ...empty };
}

export async function searchCartolaTeams(query, { signal } = {}) {
  const q = String(query || "").trim();
  if (q.length < 2) return { ok: true, teams: [] };
  return fantasyGet(
    "search",
    { provider: "cartola", q },
    { teams: [] },
    signal,
  );
}

export function fetchFantasyStandings(
  { providerId, leagueId, kind = "classic" },
  { signal } = {},
) {
  return fantasyGet(
    "standings",
    { providerId, leagueId, kind },
    { rows: [] },
    signal,
  );
}

export function fetchFantasyRival(
  { providerId, rivalId, gameweek, season },
  { signal } = {},
) {
  return fantasyGet(
    "rival",
    {
      providerId,
      rivalId,
      ...(gameweek && { gameweek }),
      ...(season && { season }),
    },
    { players: [] },
    signal,
  );
}

export function fetchFantasyHistory({ providerId, teamId }, { signal } = {}) {
  return fantasyGet(
    "history",
    { providerId, teamId },
    { rounds: [], chips: [] },
    signal,
  );
}

export function fetchFantasyLive(
  { providerId, teamId, gameweek },
  { signal } = {},
) {
  return fantasyGet(
    "live",
    { providerId, teamId, ...(gameweek && { gameweek }) },
    { players: [] },
    signal,
  );
}

export function fetchFantasyMarket({ providerId }, { signal } = {}) {
  return fantasyGet("market", { providerId }, { players: [] }, signal);
}
