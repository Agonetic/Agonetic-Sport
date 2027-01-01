import test from "node:test";
import assert from "node:assert/strict";
import {
  React,
  defaultI18nStub,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { aggregateSeason } from "../dashboard/frontend/src/services/season-player.js";
import * as history from "../dashboard/frontend/src/services/scouting-history.js";

const h = React.createElement;
const id = "p_000001",
  season = "2026/2027",
  team = { id: "t_000001", name: "New Club" };
const hidden = () => null;
const manifest = {
  publicationVersion: "11",
  storage: "aws-relational",
  capabilities: { compactReads: { player: true } },
};
const draw = (record = {}, scores = [], depth) => {
  const rows = scores.map((goals, index) => ({
    playerId: id,
    teamId: "t_000002",
    team: "Espagne",
    leagueId: "l_1XLtP0",
    minutes: 90,
    matchId: "m" + index,
    goals,
  }));
  const profile = aggregateSeason(rows, id);
  let request;
  const load = tree({
    "next/link": ({ children, href }) => h("a", { href }, children),
    "services/resources.js": {
      useResource(key, load, enabled, options) {
        if (!key.startsWith("player-history:")) return {};
        request = { key, enabled, subject: options.subject };
        return { value: [{ season, profile }] };
      },
    },
    "hooks/FootballContext.jsx": {
      useFootball: () => ({
        manifest: { ...manifest, depth },
        season,
        filters: {},
        href: (page, { id }) => page + id,
      }),
    },
    "hooks/useAccess.js": { useAccess: () => "open" },
    "hooks/useActorRead.js": () => ({}),
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "components/Hint.jsx": {
      Term: ({ children, hint }) => h("span", { title: hint }, children),
    },
    "components/NationalFlag.jsx": hidden,
    "components/PhoneFold.jsx": {
      usePhoneFold: () => ({}),
      PhoneFoldToggle: hidden,
    },
    "components/UI.jsx": { Media: hidden },
  });
  const { default: Rail, usePlayerScoutData } = load(
    "components/PlayerScoutRail.jsx",
  );
  function Page() {
    const data = usePlayerScoutData({ id, profile, season, team, record });
    return h(Rail, { data, team, identity: { name: "P" } });
  }
  const html = renderToStaticMarkup(h(Page));
  return { html, request };
};

test("the national-team chip links to the team without turning unknown goals into zeroes", () => {
  const { html } = draw({}, [null]);
  assert.match(html, /href="\/nations\/t_000002"/);
  assert.match(html, /[Dd]epuis 2026/);
  assert.doesNotMatch(html, /0 but/);
  assert.doesNotMatch(draw({}, [2, null]).html, /2 buts/);
  assert.match(draw({}, [0]).html, /0 but/);
  assert.match(draw({}, [1, 2]).html, /3 buts/);
});

test("only the unconfirmed expiry uses the previous club and observation in its hint", () => {
  const record = {
    observed_contract_until: "2023-06-30",
    observed_contract_on: "2026-07-06",
    observed_contract_team: "Former Club",
  };
  const { html } = draw(record);
  assert.match(html, /New Club/);
  assert.match(html, /title="Former Club · Relevé du [^"]*2026"/);
  assert.match(html, /2023/);
  assert.doesNotMatch(html, /<small[^>]*>Former Club/);
  const confirmed = draw({
    ...record,
    contract_until: "2030-07-31",
    contract_team: "New Club",
  }).html;
  assert.match(confirmed, /07\/2030/);
  assert.doesNotMatch(confirmed, /Former Club|Relevé/);
});

test("the international record cannot retain a previous plan while changing depth", () => {
  const read = draw().request,
    full = draw({}, [], "full").request;
  assert.notDeepEqual(read.subject, full.subject);
  assert.notEqual(read.key, full.key);
});

test("an upgraded match list cannot reuse its public-only season to fulfill a full career read", () => {
  const sent = {
    meta: {
      complete: true,
      currentSeason: season,
      actorScope: "all",
      generation: "11",
      actor: { kind: "player", id },
    },
    appearances: [],
  };
  const read = (depth) => {
    let request;
    const load = tree({
      "next/navigation": {
        useSearchParams: () => new URLSearchParams({ id, season }),
        usePathname: () => "/joueurs/matchs",
      },
      "components/Layout.jsx": hidden,
      "components/BackLink.jsx": hidden,
      "components/PageFeedback.jsx": hidden,
      "hooks/FootballContext.jsx": {
        useFootball: () => ({
          manifest: { ...manifest, depth },
          season,
          filters: {},
        }),
      },
      "hooks/useStaticRender.js": {
        useHydrated: () => true,
        useStaticQuery: (value) => value,
        useStaticTime: (value) => value,
      },
      "i18n/I18nProvider.jsx": defaultI18nStub,
      "services/resources.js": {
        useResource: (_, loader) => {
          request = loader;
          return { loading: true };
        },
        cachedResource: () => sent,
      },
      "services/scouting-history.js": {
        ...history,
        loadPlayerHistory: (_, __, options) => options.cachedSeason(season),
      },
    });
    renderToStaticMarkup(h(load("views/PlayerMatchesPage.jsx").default));
    return request({});
  };
  assert.equal(read()?.data, sent);
  assert.equal(read("full"), undefined);
});
