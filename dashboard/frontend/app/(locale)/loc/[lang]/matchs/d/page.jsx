import "../../../../../../src/match-analysis.css";
import "../../../../../../src/research.css";
import "../../../../../../src/competition-selector.css";
import Page from "../../../../../../src/views/MatchPage.jsx";
import {
  buildDirectoryMetadata,
  buildDynamicEntityMetadata,
  renderDynamicEntityRoute,
  rewindsMatch,
} from "../../../../../../src/server/entity-route.jsx";

export async function generateMetadata({ params, searchParams }) {
  if (rewindsMatch(await searchParams))
    return buildDirectoryMetadata("match", params);
  return buildDynamicEntityMetadata("match", params, searchParams);
}

export default async function MatchDynamicPage({ params, searchParams }) {
  return renderDynamicEntityRoute("match", Page, params, searchParams);
}
