// The homes made while the site is built: the page's own list, and the proxy's real answers for the same visitors.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { openPage } from "./support/drive-component.mjs";
import {
  React,
  renderToStaticMarkup,
  compile,
  defaultI18nStub,
} from "./support/render-component.mjs";
import * as ahead from "../dashboard/frontend/src/server/home-ahead.js";
import * as config from "../dashboard/frontend/src/i18n/config.js";
import * as engine from "../dashboard/frontend/src/i18n/engine.js";
import * as state from "../dashboard/frontend/src/services/home-bootstrap-preferences.js";

const { HOMES_AHEAD, homeBudget, homesAhead } = ahead;
const ready = async () => ({ homeReady: true, state: { season: "2027/2028" } });
const src = "../../../../../../src/";

/** The page's `generateStaticParams`, its API answering `prepare`, and the budget its reads are given. */
async function page({ prepare, env = {} }) {
  const asked = [];
  const route = await compile(
    "../app/(locale)/loc/[lang]/home/[country]/page.jsx",
    {
      [`${src}views/OverviewPage.jsx`]: { default: () => null },
      "../../../../../providers.jsx": { default: () => null },
      [`${src}server/home-ahead.js`]: {
        homesAhead: () => homesAhead({ prepare, env }),
        homeBudget: () => homeBudget(env),
      },
      [`${src}server/home-bootstrap.js`]: {
        prepareHomeBootstrap: async (search, saved, read, now, options) => {
          asked.push({ season: search.get("season"), ...options });
          return null;
        },
      },
      [`${src}services/home-bootstrap-preferences.js`]: state,
      [`${src}server/seo.js`]: { safeJsonLd: () => "", websiteJsonLd: () => "" },
      [`${src}i18n/config.js`]: config,
      [`${src}i18n/engine.js`]: engine,
    },
  );
  const made = async () => {
    const all = [];
    for (const lang of config.SUPPORTED_LANGUAGES)
      for (const params of await route.generateStaticParams({ params: { lang } }))
        all.push({ lang, ...params });
    return all;
  };
  return { route, made, asked };
}

/** The site's own modules that `file` imports, as they are: the proxy gains one now and then. */
async function siteModules(file) {
  const from = new URL(`../${file}`, import.meta.url);
  const names = [...(await readFile(from, "utf8")).matchAll(/ from "(\.\/src\/[^"]+)";/g)].map((found) => found[1]);
  return Object.fromEntries(await Promise.all(names.map(async (name) => [name, await import(new URL(name, from))])));
}

test("the homes made at build are the pages the proxy serves, on a first visit and on the next ones", async () => {
  const { proxy } = await compile("../proxy.js", {
    "next/server": {
      NextResponse: {
        rewrite: (url) => ({ url: String(url), cookies: { set() {} } }),
      },
    },
    ...(await siteModules("dashboard/frontend/proxy.js")),
  });
  const visit = (lang, country, cookies = {}) => {
    const url = "https://site.test/";
    return new URL(
      proxy({
        url,
        nextUrl: new URL(url),
        headers: new Headers({
          "x-vercel-ip-country": country,
          "accept-language": lang,
        }),
        cookies: { get: (name) => cookies[name] && { value: cookies[name] } },
      }).url,
    ).pathname;
  };
  // What the home writes once it has started (OverviewPage.jsx), nothing chosen.
  const cookie = state.encodeHomeState({
    ...state.DEFAULT_HOME_STATE,
    season: "2027/2028",
  });
  const served = Object.entries(HOMES_AHEAD).flatMap(([lang, countries]) =>
    countries.flatMap((country) => [
      visit(lang, country),
      visit(lang, country, { "vega.lang": lang, [state.HOME_STATE_COOKIE]: cookie }),
    ]),
  );
  const made = await (await page({ prepare: ready })).made();
  assert.ok(made.length > 0);
  assert.deepEqual(
    made.map(({ lang, country }) => `/loc/${lang}/home/${country}`),
    served,
  );
});

test("every language has its homes and the list stays short", async () => {
  assert.deepEqual(
    Object.keys(HOMES_AHEAD).sort(),
    [...config.SUPPORTED_LANGUAGES].sort(),
  );
  const made = await (await page({ prepare: ready })).made();
  for (const lang of config.SUPPORTED_LANGUAGES)
    assert.ok(made.some((home) => home.lang === lang), lang);
  assert.ok(made.length <= 25, `${made.length} homes`);
});

test("no home is made without its data, whatever the API does, and it is asked once", async () => {
  for (const [name, answer] of Object.entries({
    down: () => Promise.reject(new Error("503")),
    late: async () => null,
    "without the home": async () => ({ homeReady: false, state: { season: "" } }),
  })) {
    let asked = 0;
    const { made } = await page({
      prepare: () => {
        asked++;
        return answer();
      },
    });
    assert.deepEqual(await made(), [], name);
    assert.equal(asked, 1, name);
  }
});

test("a preview makes none and asks nothing; VEGA_HOMES_AHEAD decides everywhere", async () => {
  const count = async (env) => {
    let asked = 0;
    const { made } = await page({
      env,
      prepare: () => {
        asked++;
        return ready();
      },
    });
    return [(await made()).length > 0, asked];
  };
  assert.deepEqual(await count({ VERCEL_ENV: "production" }), [true, 1]);
  assert.deepEqual(await count({ VERCEL_ENV: "preview" }), [false, 0]);
  assert.deepEqual(await count({ VERCEL_ENV: "preview", VEGA_HOMES_AHEAD: "1" }), [true, 1]);
  assert.deepEqual(await count({ VERCEL_ENV: "production", VEGA_HOMES_AHEAD: "0" }), [false, 0]);
});

test("verification builds ask for no live home or standings while publication still makes its pages", async (t) => {
  const file = (name) => readFile(new URL(`../${name}`, import.meta.url), "utf8");
  const ci = (await file(".github/workflows/ci.yml")).match(/- name: Site build\n([\s\S]+?)\n      - /)?.[1];
  const local = (await file("scripts/agent/check")).match(/def build\(\):([\s\S]+?)\ndef /)?.[1];
  for (const [label, command] of [["CI", ci], ["local", local]]) {
    await t.test(label, async () => {
      assert.match(command, /bun run build/);
      const env = { VEGA_HOMES_AHEAD: command.match(/VEGA_HOMES_AHEAD\s*[:=]\s*["']?([01])/)?.[1] };
      let requests = 0;
      const { made } = await page({ env, prepare: () => { requests++; return ready(); } });
      assert.deepEqual([(await made()).length, requests], [0, 0]);
    });
  }
  const publish = await page({ env: { VERCEL_ENV: "production" }, prepare: ready });
  assert.equal((await publish.made()).length, 2 * Object.values(HOMES_AHEAD).flat().length);
});

test("a build waits for a slow API; a visitor's home keeps its own limit", async (t) => {
  globalThis.React = React; // the page does not import it
  t.after(() => delete globalThis.React);
  const params = Promise.resolve({ lang: "fr", country: "FR~_~2027-2028" });
  const building = await page({ prepare: ready, env: { NEXT_PHASE: "phase-production-build" } });
  await building.route.default({ params });
  assert.equal(building.asked[0].season, "2027/2028");
  assert.ok(building.asked[0].timeoutMs >= 5000);
  const serving = await page({ prepare: ready });
  await serving.route.default({ params });
  assert.equal(serving.asked[0].timeoutMs, undefined);
});

test("a home made hours ago is drawn with its own time, then with the visitor's at once", async (t) => {
  const made = Date.parse("2027-12-26T11:00:00Z"),
    opened = Date.parse("2027-12-26T15:20:00Z");
  t.mock.timers.enable({ apis: ["Date"], now: opened });
  const asked = [];
  const Home = await homeComponent(made, (kind, params, { clock }) => {
    if (kind === "home") asked.push(clock);
    return { loading: true };
  });
  await openPage(t).mount(Home);
  const at = (time) => Math.floor(time / 300_000);
  assert.equal(asked[0], at(made), "React needs the server's own drawing first");
  assert.equal(asked.at(-1), at(opened));
});

async function homeComponent(made, read) {
  const football = {
    season: "2027/2028",
    focus: "europe",
    filters: { league: "all" },
    preferences: { favoriteLeagueIds: [] },
    manifest: { defaultSeason: "2027/2028" },
    href: (path) => path,
  };
  // What the page imports and this test does not look at gives nothing.
  const nothing = new Proxy({}, { get: () => () => null });
  const given = {
    "../components/Layout.jsx": { __esModule: true, default: ({ children }) => children },
    "../components/UI.jsx": { ScoreCrests: ({ children }) => children, Empty: () => "empty week" },
    "../components/HomeMatchday.jsx": { HomeTicker: ({ internationals }) => internationals.map(match => match.id).join() },
    "../services/competition-identity.js": { competitionIndex: () => new Map() },
    "../services/fixtures.js": { fixtureWeek: () => ({ start: "2027-12-20" }), parisDay: () => "2027-12-26" },
    "../services/home-upcoming.js": { chooseUpcoming: () => [] },
    "../i18n/I18nProvider.jsx": { ...defaultI18nStub, I18nContext: React.createContext() },
    "../hooks/FootballContext.jsx": { FootballContext: React.createContext(), useFootball: () => football },
    "../services/resource-bootstrap.js": {
      useResourceBootstrap: () => ({ now: made, visitorCountry: "FR" }),
    },
    "../services/preference-effects.js": {
      favouriteSets: () => ({ order: {} }), titleRaceOpening: () => null,
    },
    "../hooks/useCompactRead.js": {
      __esModule: true,
      default: read,
    },
    "next/navigation": { useSearchParams: () => new URLSearchParams() },
  };
  const { default: Home } = await compile(
    "views/OverviewPage.jsx",
    new Proxy(given, {
      has: (known, name) => name !== "react",
      get: (known, name) => known[name] ?? nothing,
    }),
  );
  return Home;
}

test("a week with only international results still shows the home ticker", async () => {
  const data = { period: { start: "2027-12-20" }, internationals: [] };
  const Home = await homeComponent(Date.parse("2027-12-26T14:00:00Z"),
    kind => kind === "home" ? { value: { data } } : {});
  const render = () => renderToStaticMarkup(React.createElement(Home));
  assert.match(render(), /empty week/);
  data.internationals.push({ id: "national-result" });
  assert.match(render(), /national-result/);
  data.period.start = "2028-01-03";
  assert.match(render(), /empty week/);
});
