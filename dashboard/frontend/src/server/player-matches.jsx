import Providers from "../../app/providers.jsx";
import { DEFAULT_LANGUAGE, normalizeLanguage } from "../i18n/config.js";
import { loadServerDetails } from "../i18n/details-server.js";
import { playerMatchesQuery } from "../services/player-matches-page.js";
import { preparePlayerMatches } from "./player-matches-bootstrap.js";

/**
 * A player's matches of one season, in the page's HTML (services/player-matches-page.js: the part of the address it is
 * made with; proxy.js sends its documents here). Without its read (the API down or late, an unknown player), the page is
 * the one of /joueurs/matchs: the browser reads the list once the code is there.
 */
export async function renderPlayerMatches(Page, params) {
  const resolved = await params;
  const lang = normalizeLanguage(resolved?.lang) || DEFAULT_LANGUAGE;
  const query = playerMatchesQuery(resolved?.id);
  const [bootstrap, details] = await Promise.all([
    query && preparePlayerMatches(query),
    lang !== DEFAULT_LANGUAGE ? loadServerDetails(lang) : null,
  ]);
  return (
    <Providers
      scoped
      bootstrap={bootstrap}
      renderedAt={bootstrap?.now ?? Date.now()}
      staticQuery={query ? query.toString() : ""}
      details={details}
      detailsLang={details ? lang : null}
    >
      <Page />
    </Providers>
  );
}
