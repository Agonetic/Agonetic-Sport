import { fetchFantasyLeagueStandings } from "../../../../src/server/fantasy-sync.js";
import { fantasyReply } from "../../../../src/server/fantasy-http.js";

export const dynamic = "force-dynamic";

export async function GET(request) {
  const url = new URL(request.url);
  const providerId = url.searchParams.get("providerId") || "";
  const leagueId = url.searchParams.get("leagueId") || "";
  const kind = url.searchParams.get("kind") === "h2h" ? "h2h" : "classic";
  const result = await fetchFantasyLeagueStandings({
    providerId,
    leagueId,
    kind,
  });
  return fantasyReply(result);
}
