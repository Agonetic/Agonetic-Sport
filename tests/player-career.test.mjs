import test from "node:test";
import assert from "node:assert/strict";
import {
  React,
  defaultI18nStub,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { loadServerDetails } from "../dashboard/frontend/src/i18n/details-server.js";
import { translateDetail } from "../dashboard/frontend/src/i18n/details-client.js";

import { playerTeamSeasons } from "../dashboard/frontend/src/services/player-team-seasons.js";
import { playerCareerGroups } from "../dashboard/frontend/src/services/player-career.js";
import {
  aggregateSeason,
  seasonMetric,
} from "../dashboard/frontend/src/services/season-player.js";
import { playerId as id, appearance as row } from "./support/player-appearance.mjs";

function entry(season, rows) {
  return {
    season,
    data: {
      appearances: rows,
      teams: [
        { id: "club", name: "Club A", imageUrl: "crest" },
        { id: "spain", name: "Espagne" },
      ],
      competitions: [
        { id: "l_0ErfuF", name: "Liga" },
        { id: "l_1XLtP0", name: "Coupe du monde" },
        { id: "other", name: "Autre" },
      ],
    },
    profile: aggregateSeason(rows, id),
  };
}
test("career groups keep exact played rows and partial metrics across seasons", () => {
  const one = row("m1", "club", "l_0ErfuF", { goals: 1 });
  const groups = playerCareerGroups(
    [
      entry("2025/2026", [
        one,
        one,
        row("m2", "spain", "l_1XLtP0", { goals: 0 }),
      ]),
      entry("2026/2027", [
        row("m3", "club", "l_0ErfuF", { goals: null }),
        row("m4", "spain", "l_1XLtP0", { minutes: null }),
        row("m5", "club", "l_0ErfuF", { minutes: 0 }),
      ]),
    ],
    id,
  );
  assert.equal(groups.clubs.length, 1);
  assert.equal(groups.selections.length, 1);
  assert.equal(groups.competitions.length, 2);
  assert.deepEqual(
    groups.clubs[0].profile.rows.map((x) => x.matchId),
    ["m1", "m3"],
  );
  assert.equal(groups.clubs[0].profile.rows[0], one);
  assert.equal(seasonMetric(groups.clubs[0].profile, "goals").count, 1);
  assert.equal(groups.selections[0].profile.unknownMinutes, 1);
  assert.deepEqual(groups.clubs[0].seasons, ["2026/2027", "2025/2026"]);
});
test("unknown or conflicting identities remain unclassified instead of guessing", () => {
  const groups = playerCareerGroups(
    [
      entry("2026/2027", [
        row("x", "unknown", "other"),
        row("y", "mixed", "l_0ErfuF"),
        row("z", "mixed", "l_1XLtP0"),
      ]),
    ],
    id,
  );
  assert.equal(groups.clubs.length, 0);
  assert.equal(groups.selections.length, 0);
  assert.deepEqual(
    new Set(groups.unknown.map((x) => x.key)),
    new Set(["unknown", "mixed"]),
  );
  assert.equal(groups.competitions.length, 3);
});
test("MLS and Saudi domestic leagues classify clubs using published country codes", () => {
  const rows = [
    row("mls", "miami", "l_0eg6C9"),
    row("saudi", "jeddah", "l_0Lpz1f"),
  ];
  const history = entry("2026", rows);
  history.data.competitions.push(
    { id: "l_0eg6C9", name: "MLS", country: "USA" },
    { id: "l_0Lpz1f", name: "Saudi Pro League", providerCountry: "KSA" },
  );
  const clubs = playerTeamSeasons([history]).filter(
    (item) => item.kind === "club",
  );
  assert.equal(
    clubs.reduce((sum, item) => sum + item.profile.matches, 0),
    2,
  );
  assert.equal(
    clubs.reduce((sum, item) => sum + item.profile.minutes, 0),
    180,
  );
  const groups = playerCareerGroups([history], id);
  assert.deepEqual(
    new Set(groups.clubs.map((x) => x.key)),
    new Set(["miami", "jeddah"]),
  );
});
test("one player match across seasons belongs to one group and prefers a played observation", () => {
  const first = entry("2025/2026", [
    row("duplicate", "wrong", "other", { minutes: null }),
  ]);
  const second = entry("2026", [
    row("duplicate", "miami", "l_0eg6C9", { goals: 1 }),
  ]);
  second.data.competitions.push({
    id: "l_0eg6C9",
    name: "MLS",
    country: "USA",
  });
  const groups = playerCareerGroups([first, second], id);
  assert.deepEqual(
    groups.clubs.map((x) => x.key),
    ["miami"],
  );
  assert.equal(groups.unknown.length, 0);
  assert.deepEqual(
    groups.competitions.map((x) => x.key),
    ["l_0eg6C9"],
  );
  assert.equal(groups.clubs[0].profile.matches, 1);
});

function careerPage(history, record, overrides = {}) {
  const hidden = () => null;
  const load = tree({
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/FootballContext.jsx": { useFootballData: () => ({ manifest: {} }) },
    "hooks/useAccess.js": { useAccess: () => "open" },
    "services/resources.js": {
      useResource: (key) => (key.startsWith("player-history:") ? history : {}),
    },
    "components/Hint.jsx": { Term: ({ children }) => children },
    "components/PlayerCareerCards.jsx": {
      PlayerInjuries: hidden,
      VegaIndexHistory: hidden,
    },
    "components/SelectPill.jsx": hidden,
    "components/PlayerMarketValueCard.jsx": hidden,
    "components/UI.jsx": { AsyncState: hidden, Segments: hidden },
    ...overrides,
  });
  const Career = load("components/PlayerScoutCareer.jsx").default;
  return renderToStaticMarkup(
    React.createElement(Career, {
      id,
      record,
      season: "2030/2031",
      team: { id: "club", name: "Club A" },
    }),
  );
}

function careerKpis(history, record) {
  const html = careerPage(history, record);
  return [...html.matchAll(/<strong[^>]*>([^<]*)<\/strong>/g)].map((m) => m[1]);
}

test("career totals and per-90 cells distinguish zero from an incomplete pair of matches", () => {
  const value = [
    entry("2025/2026", [row("a", "club", "l_0ErfuF", { goals: 0, assists: 1, league: "Liga", gradeZ: 0 })]),
    entry("2026/2027", [
      row("b", "club", "l_0ErfuF", { goals: 1, assists: 0, league: "Liga" }),
      row("c", "club", "l_0ErfuF", { goals: null, assists: 0, league: "Liga" }),
      row("d", "unknown", "other", { goals: 4, assists: 2 }),
    ]),
  ];
  const html = careerPage({ value }, null, {
    "components/UI.jsx": { AsyncState: ({ children }) => children(), Segments: () => null, Media: () => null },
  });
  assert.equal((html.match(/<th>2025\/2026<\/th><th>2026\/2027<\/th>/g) ?? []).length, 2);
  assert.match(html, /<td>0,00<\/td><td>—<\/td>/);
  assert.match(html, /Club A · Liga \/ Club A · Liga/);
  assert.match(html, /unknown<\/span>/);
  assert.match(html, /<td class="num">5,0<\/td>/);
  const [, totals] = html.split('<tr class="totalRow">');
  assert.deepEqual([...totals.matchAll(/<td class="num">([^<]+)<\/td>/g)].map(m => m[1]), ["3", "270", "—", "1"]);
});

test("the club choice beside national appearances uses the current language", async () => {
  const details = await loadServerDetails("pt");
  const value = ["2025/2026", "2026/2027"].map((season, i) => entry(season, [
    row("club" + i, "club", "l_0ErfuF"),
    row("nation" + i, "spain", "l_1XLtP0"),
  ]));
  let options;
  careerPage({ value }, null, {
    "i18n/I18nProvider.jsx": { useI18n: () => ({
      ...defaultI18nStub.useI18n(), td: (key, vars) => translateDetail(details, key, vars),
    }) },
    "components/UI.jsx": {
      AsyncState: () => null,
      Segments: ({ items }) => {
        if (items[0][0] === "club") options = items;
        return null;
      },
    },
  });
  assert.equal(options[0][1], "Clube");
});

test("a failed history read leaves totals unknown and does not erase the confirmed club", () => {
  const record = { contract_until: "2031-06-30", contract_team: "Club A" };
  const failed = careerKpis({ error: "failed" }, record);
  assert.equal(failed[0], "Club A");
  assert.deepEqual(failed.slice(3, 5), ["—", "—"]);
  assert.deepEqual(careerKpis({ value: [] }, record).slice(3, 5), ["0", "0"]);
});

test("current club requires a confirmed team, not a minutes leader, last appearance or past observation", () => {
  const season = entry("2030/2031", [
    row("a", "club", "l_0ErfuF", { date: "2030-08-03" }),
    row("b", "club", "l_0ErfuF", { date: "2030-08-10" }),
    row("c", "new", "l_0ErfuF", { date: "2030-09-10", team: "New" }),
    row("d", "spain", "l_1XLtP0", { date: "2030-09-23" }),
  ]);
  const history = { value: [season] };
  assert.equal(
    careerKpis(history, {
      contract_until: "2031-06-30",
      contract_team: "Confirmed",
    })[0],
    "Confirmed",
  );
  assert.equal(careerKpis(history, { observed_contract_team: "Past" })[0], "—");
  assert.deepEqual(careerKpis({ ...history, error: "refresh" }).slice(3, 5), [
    "3",
    "270",
  ]);
});
