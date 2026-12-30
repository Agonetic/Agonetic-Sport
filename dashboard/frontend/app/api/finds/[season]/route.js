import { keptExample } from "../../../../src/server/kept-list.js";
import { currentSeason } from "../../../../src/server/report-data.js";

// One name, the site's choice, open to all: the rest of the tool goes with its plan.
export const dynamic = "force-static";
export const revalidate = 300;

export function generateStaticParams() {
  return [{ season: currentSeason().replace("/", "-") }];
}

export async function GET(_request, { params }) {
  return keptExample((await params).season);
}
