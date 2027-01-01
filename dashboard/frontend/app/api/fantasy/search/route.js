import { searchCartolaTeams } from "../../../../src/server/fantasy-sync.js";
import { fantasyReply } from "../../../../src/server/fantasy-http.js";

export const dynamic = "force-dynamic";

export async function GET(request) {
  const url = new URL(request.url);
  const provider = url.searchParams.get("provider") || "";
  const q = (url.searchParams.get("q") || "").trim();
  if (provider !== "cartola") {
    return fantasyReply({ ok: false, code: "INVALID_PROVIDER", teams: [] });
  }
  if (q.length < 2 || q.length > 64) {
    return fantasyReply({ ok: true, teams: [] });
  }
  const result = await searchCartolaTeams(q);
  return fantasyReply(result, { fallback: 502 });
}
