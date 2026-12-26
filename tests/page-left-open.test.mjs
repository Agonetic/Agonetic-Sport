// A page left open while the site publishes: the provider reads each publication and lets go of the ones before. It
// held them all, about 1 MB each: a read's `retry` held the render it came from, which held the reads before it
// (services/resources.js, ResourceRead).
import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate } from "node:timers/promises";
import v8 from "node:v8";
import vm from "node:vm";
import { defaultI18nStub, React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const h = React.createElement;
const season = "2026/2027";
const manifest = (n) => ({
  storage: "aws-relational",
  publicationVersion: String(1000 + n),
  defaultSeason: season,
  capabilities: { fixturePaginationOrder: true, compactReads: { player: true, performance: true } },
  competitions: [{ id: "l_3FJFUl", name: "Ligue 1", country: "FRA" }],
  seasons: [{ id: season, chunks: [{ leagueId: "l_3FJFUl", digest: `d${n}`, meta: { matchCount: n } }] }],
});

test("a page left open lets go of the publications before", async (t) => {
  v8.setFlagsFromString("--expose-gc");
  const collect = vm.runInNewContext("gc");
  let publication = 0;
  t.mock.method(globalThis, "fetch", async (url) => {
    if (String(url).includes("/api/dashboard/manifest")) return Response.json(manifest(publication));
    assert.match(String(url), /^\/api\/read\/player\?/);
    // The player's season comes after the manifest that names it, as on the site.
    await setImmediate();
    const generation = manifest(publication).publicationVersion;
    const row = { id: `a${publication}`, matchId: "m_abcdef" };
    return Response.json({ data: { meta: {}, matches: [], fixtures: [], appearances: [row], teams: [], competitions: [], metrics: [] }, meta: { generation }, pagination: { page: 1, limit: 25, total: 0, pages: 1, generation } });
  });
  const query = new URLSearchParams("id=p_abcdef");
  const { FootballProvider, useFootball } = tree({
    "next/navigation": { usePathname: () => "/joueurs/", useSearchParams: () => query },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "components/LoadingPage.jsx": { __esModule: true, default: () => null },
    "services/player-prefetch.js": { prefetchPlayerPage: () => () => {} },
  })("hooks/FootballContext.jsx");
  const seen = new Map();
  let shown;
  function Page() {
    const f = useFootball();
    React.useEffect(() => {
      shown = { version: f.manifest?.publicationVersion, refresh: f.refreshManifest, matches: f.matches, index: f.byAppearance };
      if (f.client) seen.set(f.manifest.publicationVersion, new WeakRef(f.client));
    });
    return null;
  }
  const page = await mount(t);
  const element = h(FootballProvider, null, h(Page));
  await page.render(element);
  const settle = async () => {
    for (let i = 0; i < 8; i++) await page.act(() => setImmediate());
  };
  await settle();
  for (publication = 1; publication <= 30; publication++) {
    await page.act(() => shown.refresh());
    await settle();
    assert.equal(shown.version, String(1000 + publication));
  }
  // What the page reads from the provider is the last publication's.
  assert.deepEqual([...shown.index.keys()], ["a30"]);
  assert.deepEqual(shown.matches, []);
  collect();
  await setImmediate();
  collect();
  const held = [...seen].filter(([, ref]) => ref.deref()).map(([version]) => version);
  assert.equal(seen.size, 31);
  assert.ok(held.length <= 4, `${held.length} of ${seen.size} publications are still held: ${held}`);
});
