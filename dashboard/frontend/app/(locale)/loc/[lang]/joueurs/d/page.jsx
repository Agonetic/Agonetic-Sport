import "../../../../../../src/research.css";
import Page from "../../../../../../src/views/PlayerPage.jsx";
import {
  buildDynamicEntityMetadata,
  renderDynamicEntityRoute,
} from "../../../../../../src/server/entity-route.jsx";

export async function generateMetadata({ params, searchParams }) {
  return buildDynamicEntityMetadata("player", params, searchParams);
}

export default async function PlayerDynamicPage({ params, searchParams }) {
  return renderDynamicEntityRoute("player", Page, params, searchParams);
}
