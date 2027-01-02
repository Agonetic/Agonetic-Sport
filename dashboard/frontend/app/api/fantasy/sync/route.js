import { syncFantasyTeam } from "../../../../src/server/fantasy-sync.js";
import { fantasyPost } from "../../../../src/server/fantasy-http.js";

export const dynamic = "force-dynamic";

const MAX_BODY_BYTES = 16 * 1024;

export async function POST(request) {
  return fantasyPost(request, MAX_BODY_BYTES, (body) =>
    syncFantasyTeam({
      providerId: body?.providerId,
      teamId: body?.teamId,
      subTeamId: body?.subTeamId,
      season: body?.season,
    }),
  );
}
