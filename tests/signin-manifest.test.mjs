// The form needs both browser stores. Only the optional club list needs a football season.
import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate } from "node:timers/promises";
import { defaultI18nStub, React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const h = React.createElement;
const season = "2027/2028";
const catalogue = {
  storage: "aws-relational",
  defaultSeason: season,
  competitions: [],
  seasons: [{ id: season, chunks: [] }],
};

async function visit(t, accounts = true) {
  let path, segment, query, shown;
  const calls = [],
    pending = [];
  t.mock.method(globalThis, "fetch", async (input, options) => {
    const url = new URL(input, "https://site.test");
    const requestedSeason = options?.body ? JSON.parse(options.body).season : url.searchParams.get("season");
    calls.push([options?.method || "GET", url.pathname, requestedSeason]);
    if (url.pathname === "/api/fantasy/sync") return Response.json({ ok: false });
    if (url.pathname === "/api/rankings/power") return Response.json({ rows: [{ id: "t_abcdef", name: "Test Club" }] });
    return new Promise((resolve) => pending.push(resolve));
  });
  const load = tree({
    "next/navigation": {
      usePathname: () => path,
      useSearchParams: () => query,
      useSelectedLayoutSegments: () => [segment],
    },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "services/account-switch.js": { accountsOn: () => accounts, accountSyncOn: () => accounts },
    "components/LoadingPage.jsx": { __esModule: true, default: ({ children }) => children ?? null },
    "shared-modules.js": {},
  });
  const Providers = load("../app/providers.jsx").default;
  const { useFootballData } = load("hooks/FootballContext.jsx");
  const { useResearch } = load("hooks/ResearchContext.jsx");
  const { useSuggestions } = load("hooks/useFollowed.js");
  function Form() {
    const f = useFootballData(),
      research = useResearch();
    const { value: clubs } = useSuggestions("clubs", "");
    const [address, type] = React.useState("");
    React.useEffect(() => {
      shown = { f, research, address, type, clubs };
      return () => {
        shown = null;
      };
    });
    return null;
  }
  const page = await mount(t);
  const saved = Object.getOwnPropertyDescriptor(globalThis, "location");
  Object.defineProperty(globalThis, "location", { configurable: true, get: () => window.location });
  t.after(() => {
    if (saved) Object.defineProperty(globalThis, "location", saved);
    else delete globalThis.location;
  });
  document.cookie = "";
  return {
    calls,
    ...page,
    shown: () => shown,
    async go(address, selected, child = Form) {
      window.location = new URL(address, "https://site.test");
      path = window.location.pathname;
      query = window.location.searchParams;
      segment = selected;
      await page.render(h(Providers, null, h(child)));
      await page.act(() => setImmediate());
    },
    async answer(response) {
      await page.act(() => pending.shift()(response));
      await page.act(() => setImmediate());
    },
  };
}

test("sign-up keeps the address and both stores through a failed catalogue and its recovery", async (t) => {
  const page = await visit(t);
  await page.go("/loc/en/connexion/?mode=creer&next=%2Fcompte", "connexion");
  const manifest = ["GET", "/api/dashboard/manifest", null];
  assert.deepEqual(page.calls, [manifest]);
  const first = page.shown();
  assert.ok(first?.f.preferencesReady && first.research.ready, "the form opens before the catalogue");
  await page.act(() => first.type("draft"));
  await page.answer(new Response(null, { status: 503 }));
  assert.equal(page.shown()?.address, "draft");
  assert.deepEqual(page.calls, [manifest]);
  await page.act(() => {
    void first.f.refreshManifest();
  });
  await page.answer(Response.json(catalogue));
  assert.equal(page.shown()?.address, "draft");
  assert.equal(page.shown().research, first.research);
  assert.equal(page.shown().clubs[0].name, "Test Club");
  assert.deepEqual(page.calls, [manifest, manifest, ["GET", "/api/rankings/power", season]]);
});

test("the account keeps settings and both stores through a football outage and recovery", async (t) => {
  const page = await visit(t);
  await page.go("/loc/en/compte/#parametres", "compte");
  const first = page.shown();
  assert.ok(first?.f.preferencesReady && first.research.ready, "open settings without a season");
  await page.act(() => first.type("draft"));
  await page.answer(new Response(null, { status: 503 }));
  assert.equal(page.shown()?.address, "draft");
  await page.act(() => { void first.f.refreshManifest(); });
  await page.answer(Response.json(catalogue));
  assert.equal(page.shown()?.address, "draft");
  assert.equal(page.shown()?.research, first.research);
  assert.equal(page.shown()?.f.manifest.defaultSeason, season);
});

test("only the selected account or sign-in page opens early, including during navigation", async (t) => {
  const page = await visit(t);
  await page.go("/compte", "rapport");
  assert.ok(!page.shown());
  await page.go("/connexion", "compte");
  assert.ok(!page.shown());
  await page.go("/connexion", "connexion");
  assert.ok(page.shown());
  await page.go("/rapport", "connexion");
  assert.ok(!page.shown());
  await page.go("/rapport", "rapport");
  assert.ok(!page.shown());
  await page.answer(Response.json(catalogue));
  assert.ok(page.shown()?.f.manifest);
});

test("accounts off leaves the not-found page outside the stores", async (t) => {
  const page = await visit(t, false);
  let drawn = false;
  await page.go("/connexion", "connexion", () => {
    drawn = true;
    return null;
  });
  assert.equal(drawn, true);
  assert.deepEqual(page.calls, []);
});

test("a stale linked squad waits for the season, even when the form opened first", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const page = await visit(t);
  window.localStorage = { getItem: (key) => (key === "vega.fantasy.v1" ? JSON.stringify({ fpl: "42" }) : null) };
  await page.go("/connexion", "connexion");
  const tick = async () => {
    await page.act(() => t.mock.timers.tick(2000));
    await page.act(() => setImmediate());
  };
  await tick();
  assert.deepEqual(page.calls, [["GET", "/api/dashboard/manifest", null]]);
  await page.answer(Response.json(catalogue));
  await tick();
  assert.deepEqual(
    page.calls.filter(([method]) => method === "POST"),
    [["POST", "/api/fantasy/sync", season]],
  );
});
