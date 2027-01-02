import { resolveManualRoster } from "../../../../src/server/fantasy-sync.js";
import { fantasyPost } from "../../../../src/server/fantasy-http.js";

export const dynamic = "force-dynamic";

const MAX_BODY_BYTES = 32 * 1024;

export async function POST(request) {
  return fantasyPost(request, MAX_BODY_BYTES, (body) =>
    resolveManualRoster({
      providerId: body?.providerId,
      text: body?.text,
      names: body?.names,
      season: body?.season,
    }),
  );
}
