import { asPlan, keep } from "../../../../src/server/list-routes.js";
import { keptList } from "../../../../src/server/kept-list.js";

export const dynamic = "force-dynamic";

/** The clubs of « Styles de jeu », for the plan that opens it. */
export async function GET(request, { params }) {
  const { season } = await params;
  return asPlan(request, "clubStats", (pass) =>
    keptList({ season }, { pass, keep }),
  );
}
