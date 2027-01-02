import "../../../../../../src/research.css";
import "../../../../../../src/club-profile.css";
import Page from "../../../../../../src/views/ClubPage.jsx";
import {
  buildDynamicEntityMetadata,
  renderDynamicEntityRoute,
} from "../../../../../../src/server/entity-route.jsx";

export async function generateMetadata({ params, searchParams }) {
  return buildDynamicEntityMetadata("club", params, searchParams);
}

export default async function ClubDynamicPage({ params, searchParams }) {
  return renderDynamicEntityRoute("club", Page, params, searchParams);
}
