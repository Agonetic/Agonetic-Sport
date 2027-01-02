import { fetchFantasyMarket } from "../../../../src/server/fantasy-sync.js";
import { fantasyReply } from "../../../../src/server/fantasy-http.js";

export const dynamic = "force-dynamic";

export async function GET(request) {
  const { searchParams } = new URL(request.url);
  const result = await fetchFantasyMarket({
    providerId: searchParams.get("providerId") || "",
  });
  return fantasyReply(result, {
    cache: "public, max-age=300, stale-while-revalidate=600",
  });
}
