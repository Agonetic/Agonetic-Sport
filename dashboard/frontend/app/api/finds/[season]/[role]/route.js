import { asPlan, keep } from "../../../../../src/server/list-routes.js";
import { keptList } from "../../../../../src/server/kept-list.js";

export const dynamic = "force-dynamic";

/** The players of « Pépites », for the plan that opens it. */
export async function GET(request, { params }) {
  const asked = await params;
  return asPlan(request, "finds", (pass) => keptList(asked, { pass, keep }));
}
