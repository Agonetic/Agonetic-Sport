import "../../../../../../../../src/research.css";
import Page from "../../../../../../../../src/views/PlayerMatchesPage.jsx";
import { renderPlayerMatches } from "../../../../../../../../src/server/player-matches.jsx";

export { generateMetadata } from "../../page.jsx";

// One season of a player's matches (or one club's, one competition's): the same page, with its list in the HTML.
export const dynamic = "force-static";
export const revalidate = 300;
export const dynamicParams = true;

export function generateStaticParams() {
  return [];
}

export default function PlayerMatchesRoute({ params }) {
  return renderPlayerMatches(Page, params);
}
