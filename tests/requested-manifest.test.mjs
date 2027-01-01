import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate } from "node:timers/promises";
import { defaultI18nStub, React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

// The distribution serves the same manifest with and without ?v=. Only the page knows which version was requested.
for (const [path, requested, served] of [
  ["/clubs/", "41", "42"],
  ["/joueurs/", "42", "41"],
  ["/clubs/", "41", "41"],
  ["/joueurs/", "", "42"],
]) {
  test(`${path} requesting ${requested || "current"} receives manifest ${served}`, async (t) => {
    const query = new URLSearchParams(requested ? { v: requested } : {});
    const season = "2026/2027",
      calls = [],
      displayed = new Set();
    t.mock.method(globalThis, "fetch", async (input) => {
      const url = new URL(input, "https://site.test/");
      calls.push(url.searchParams.get("v"));
      assert.equal(url.pathname, "/api/dashboard/manifest");
      return Response.json({
        storage: "aws-relational",
        publicationVersion: served,
        defaultSeason: season,
        capabilities: { compactReads: { clubs: true, players: true } },
        seasons: [{ id: season, chunks: [] }],
        competitions: [],
      });
    });
    let failure;
    const load = tree({
      "next/navigation": {
        usePathname: () => path,
        useSearchParams: () => query,
      },
      "i18n/I18nProvider.jsx": defaultI18nStub,
      "components/LoadingPage.jsx": {
        __esModule: true,
        default: ({ children }) => {
          failure = children?.props.resource?.error;
          return children;
        },
      },
    });
    const { FootballProvider, useFootball } = load("hooks/FootballContext.jsx");
    const { cachedResource } = load("services/resources.js");
    const { isExplicitPublication, PUBLICATION_UNAVAILABLE } = load(
      "services/publication-change.js",
    );
    function Page() {
      displayed.add(useFootball().manifest.publicationVersion);
      return null;
    }
    const page = await mount(t);
    await page.render(
      React.createElement(FootballProvider, null, React.createElement(Page)),
    );
    await page.act(() => setImmediate());
    const refused = requested && served !== requested;
    assert.ok(calls.includes(requested || null));
    assert.equal(cachedResource("manifest").publicationVersion, served);
    if (requested)
      assert.equal(
        cachedResource("manifest:" + requested)?.publicationVersion,
        refused ? undefined : requested,
      );
    assert.deepEqual([...displayed], refused ? [] : [served]);
    assert.equal(isExplicitPublication(served), served === requested);
    assert.equal(failure, refused ? PUBLICATION_UNAVAILABLE : undefined);
  });
}
