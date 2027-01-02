import Page from "../views/OverviewPage.jsx";
import Providers from "../../app/providers.jsx";
import { homeBootstrapGuardScript } from "../services/home-bootstrap-preferences.js";
import { safeJsonLd, websiteJsonLd } from "./seo.js";

/** Only the two routes that prepare a home seed emit the scope guard. */
export async function renderSeededHome(lang, prepare, page) {
  let bootstrap = null;
  try {
    bootstrap = await prepare();
  } catch {
    // The browser keeps its usual retry on a failed server read.
  }
  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{
          __html: safeJsonLd(websiteJsonLd(lang)),
        }}
      />
      <script
        id="vega-home-scope"
        dangerouslySetInnerHTML={{
          __html: homeBootstrapGuardScript(bootstrap),
        }}
      />
      <Providers home bootstrap={bootstrap}>
        <Page {...page} />
      </Providers>
    </>
  );
}
