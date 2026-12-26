import "../../../../../../../src/research.css";
import Transfer from "../../../../../../../src/components/tools/Transfer.jsx";
import PlayersPage from "../../../../../../../src/views/PlayersPage.jsx";
import { buildDirectoryMetadata } from "../../../../../../../src/server/entity-route.jsx";
import { renderDirectoryRoute } from "../../../../../../../src/server/directory-route.jsx";

// « S'il signe là » as an address without a player, a club or a price opens it: on the site's example, in the HTML
// (services/view-pages.js, server/transfer-example.js).
export const dynamic = "force-static";
export const revalidate = 300;

const Page = () => <PlayersPage Transfer={Transfer} />;

export async function generateMetadata({ params }) {
  return buildDirectoryMetadata("player", params);
}

export default async function TransferExampleRoute({ params }) {
  const { lang } = await params;
  return renderDirectoryRoute("joueurs", Page, {
    lang,
    view: "transfer-example",
  });
}
