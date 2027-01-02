import assert from "node:assert/strict";
import test from "node:test";
import { explain } from "../dashboard/frontend/src/services/glossary.js";
import { playerPositionSummary } from "../dashboard/frontend/src/services/player-position-summary.js";
import { matchLoad } from "../dashboard/frontend/src/services/profile-blocks.js";
import { ROLE_PROFILES } from "../dashboard/frontend/src/services/scouting.js";
import { aggregateSeason } from "../dashboard/frontend/src/services/season-player.js";
import {
  defaultI18nStub,
  React,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const id = "p_123456";
const season = "2026/2027";
const rows = [1, -1].map((gradeZ, i) => ({
  playerId: id,
  name: "Player",
  teamId: "a",
  team: "Club",
  leagueId: "l_0ErfuF",
  league: "Liga",
  matchId: "m" + i,
  date: "2026-10-" + (10 + i),
  minutes: 90,
  positionId: 104,
  grade: i ? 36 : 64,
  gradeZ,
}));
const profile = aggregateSeason(rows, id);
const football = () => ({ manifest: {}, href: () => "/" });
const hidden = () => null;
const load = tree({
  "next/navigation": { useSearchParams: () => new URLSearchParams() },
  "next/link": ({ children }) => children,
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "hooks/FootballContext.jsx": {
    useFootball: football,
    useFootballData: football,
  },
  "hooks/useAccess.js": { useAccess: () => "open" },
  "services/resources.js": {
    useResource: (key) =>
      key.startsWith("player-history:") ? { value: [{ season, profile }] } : {},
  },
  "components/PlayerScoutRail.jsx": { usePlayerFixtures: () => [] },
  "components/PlayerCareerCards.jsx": {
    PlayerInjuries: hidden,
    VegaIndexHistory: hidden,
  },
  "components/PlayerMarketValueCard.jsx": hidden,
  "components/SelectPill.jsx": hidden,
});
const draw = (component, props) =>
  renderToStaticMarkup(React.createElement(component, props));

test("the load window ends on the last appearance, even after a month away", () => {
  const load = matchLoad([
    rows[0],
    { ...rows[1], date: "2026-11-09", minutes: 95 },
  ]);
  assert.deepEqual(load.recent, {
    matches: 1,
    minutes: 95,
    until: "2026-11-09",
  });
  assert.match(explain("28 derniers jours"), /dernier match inclus/i);
});

test("the competition column describes playing status, not the share of team minutes", () => {
  const Games = load("components/PlayerCompetitionMatches.jsx").default;
  const html = draw(Games, {
    sections: [
      {
        group: { season, team: { name: "Club" }, profile },
        entry: { competition: { id: "l_0ErfuF", name: "Liga" } },
        rows: rows.map((row, i) => ({
          row: { ...row, minutes: i ? 20 : 90 },
          status: "played",
        })),
      },
    ],
  });
  assert.equal(html.match(/>A joué</g)?.length, 2);
  assert.match(html, /statut.*feuille de match/i);
  assert.match(explain("Participation"), /part du temps de jeu/i);
});

test("the position hint also applies to a second position in the breakdown", () => {
  const appearances = [
    { ...rows[0], positionId: 93 },
    { ...rows[1], positionId: 82, minutes: 20 },
  ];
  const positions = playerPositionSummary(
    [{ season, profile: aggregateSeason(appearances, id) }],
    id,
  );
  assert.deepEqual(
    positions.map((p) => p.key),
    ["AM", "A"],
  );
  const table = draw(load("components/PlayerPositionPitch.jsx").default, {
    positions,
  });
  assert.match(table, /Poste du joueur/);
  assert.doesNotMatch(table, /plus de minutes/i);
});

test("a season or competition grade uses the minutes of qualifying games, the match log keeps each rating", () => {
  const { PlayerGames } = load("components/PlayerScoutOverview.jsx");
  const Career = load("components/PlayerScoutCareer.jsx").default;
  const results = draw(PlayerGames, { profile, matches: [] });
  const history = draw(Career, {
    id,
    record: {},
    team: { id: "a", name: "Club" },
    season,
  });
  assert.equal(profile.grade, 50);
  assert.match(results, /Note du match|Note sur 10 du match/);
  for (const html of [results, history]) {
    assert.match(html, /pondéré.*minutes.*20 minutes/i);
    assert.match(html, />5,0</);
  }
});

test("attacking, dribbling and defensive profiles name the three scored inputs", () => {
  for (const [id, keys, description] of [
    ["finishing", ["xg", "shots", "touchesBox"], /xG.*tirs.*surface/],
    [
      "dribbling",
      ["dribbles", "touchesBox", "chancesCreated"],
      /dribbles.*surface.*occasions/,
    ],
    [
      "defending",
      ["clearances", "blocks", "duelsWon"],
      /dégagements.*bloqués.*duels gagnés/,
    ],
  ]) {
    const role = ROLE_PROFILES.find((role) => role.id === id);
    assert.deepEqual(role.keys, keys);
    assert.match(explain(role.label), description);
  }
});
