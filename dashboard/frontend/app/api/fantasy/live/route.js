import { fetchFantasyLiveGameweek } from "../../../../src/server/fantasy-sync.js";
import { fantasyReply } from "../../../../src/server/fantasy-http.js";

export const dynamic = "force-dynamic";

export async function GET(request) {
  const { searchParams } = new URL(request.url);
  const result = await fetchFantasyLiveGameweek({
    providerId: searchParams.get("providerId") || "",
    teamId: searchParams.get("teamId") || "",
    gameweek: searchParams.get("gameweek") || null,
  });
  return fantasyReply(result);
}
