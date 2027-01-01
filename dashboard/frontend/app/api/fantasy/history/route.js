import { fetchFantasyHistory } from "../../../../src/server/fantasy-sync.js";
import { fantasyReply } from "../../../../src/server/fantasy-http.js";

export const dynamic = "force-dynamic";

export async function GET(request) {
  const { searchParams } = new URL(request.url);
  const result = await fetchFantasyHistory({
    providerId: searchParams.get("providerId") || "",
    teamId: searchParams.get("teamId") || "",
  });
  return fantasyReply(result);
}
