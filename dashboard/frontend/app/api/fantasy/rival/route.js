import { fetchFantasyRivalSquad } from "../../../../src/server/fantasy-sync.js";
import { fantasyReply } from "../../../../src/server/fantasy-http.js";

export const dynamic = "force-dynamic";

export async function GET(request) {
  const { searchParams } = new URL(request.url);
  const result = await fetchFantasyRivalSquad({
    providerId: searchParams.get("providerId") || "",
    rivalId: searchParams.get("rivalId") || "",
    gameweek: searchParams.get("gameweek") || null,
    season: searchParams.get("season") || undefined,
  });
  return fantasyReply(result);
}
