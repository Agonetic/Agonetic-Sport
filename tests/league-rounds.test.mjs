// A league's matchweeks on the site: a round's label and its Team of the Round by line.
import test from "node:test";
import assert from "node:assert/strict";
import { roundLabel, teamLines, raceRowsThatFit } from "../dashboard/frontend/src/services/league-rounds.js";

test("a round reads « Journée N », a week its first day", () => {
  assert.equal(roundLabel({ label: "11" }), "Journée 11");
  assert.equal(roundLabel({ label: "Semaine du 2026-11-10" }), "Semaine du 10/11/2026");
  assert.equal(roundLabel(null), "");
});

test("the team's lines go from the forwards down to the goalkeeper, left to right", () => {
  const players = [
    { slot: 0, line: 0, name: "Gardien" },
    { slot: 2, line: 1, name: "B" }, { slot: 1, line: 1, name: "A" },
    { slot: 3, line: 2, name: "Avant" },
  ];
  assert.deepEqual(teamLines({ players }).map((line) => line.map((p) => p.name)), [["Avant"], ["A", "B"], ["Gardien"]]);
  assert.deepEqual(teamLines(null), []);
});

test("the race fills its card: the whole rows that fit, one at least, the race kept at most", () => {
  assert.equal(raceRowsThatFit({ available: 330, rowHeight: 40, gap: 12, max: 10 }), 6); // 6 × 40 + 5 × 12 = 300
  assert.equal(raceRowsThatFit({ available: 2000, rowHeight: 40, gap: 12, max: 10 }), 10);
  assert.equal(raceRowsThatFit({ available: 10, rowHeight: 40, gap: 12, max: 10 }), 1);
  assert.equal(raceRowsThatFit({ available: Number.NaN, rowHeight: 40, gap: 12, max: 3 }), 3);
});

test("the Player of the Round: the best grade of the Team of the Round, the lowest slot on a tie", async () => {
  const { roundStar } = await import("../dashboard/frontend/src/services/league-rounds.js");
  const players = [
    { slot: 0, grade: 70 }, { slot: 4, grade: 89 }, { slot: 9, grade: 89 }, { slot: 10, grade: 81 },
  ];
  assert.equal(roundStar({ players }), 4);
  assert.equal(roundStar({ players: [{ slot: 3, grade: null }, { slot: 7, grade: 60 }] }), 7);
  assert.equal(roundStar({ players: [{ slot: 3, grade: null }] }), null);
  assert.equal(roundStar({ players: [] }), null);
  assert.equal(roundStar(null), null);
});

test("the whole race, 20 a page: the page asked for, kept inside the race", async () => {
  const { racePage, RACE_PAGE } = await import("../dashboard/frontend/src/services/league-rounds.js");
  assert.equal(RACE_PAGE, 20);
  const race = Array.from({ length: 45 }, (_, i) => ({ rank: i + 1 }));
  const first = racePage(race, 1);
  assert.deepEqual([first.page, first.pages, first.rows.length, first.rows[0].rank, first.rows.at(-1).rank], [1, 3, 20, 1, 20]);
  const last = racePage(race, 3);
  assert.deepEqual([last.page, last.rows.length, last.rows[0].rank], [3, 5, 41]);
  assert.equal(racePage(race, 9).page, 3);
  assert.equal(racePage(race, 0).page, 1);
  assert.deepEqual(racePage([], 1), { page: 1, pages: 1, rows: [] });
  assert.deepEqual(racePage(undefined, 2), { page: 1, pages: 1, rows: [] });
});

test("a round that could not be read says so in both cards, and is asked again", async () => {
  const { React, compile, renderToStaticMarkup, src } = await import("./support/render-component.mjs");
  const cards = async (round) => {
    const { default: LeagueRoundCards } = await compile("components/LeagueRoundCards.jsx", {
      "../services/league-rounds.js": { ...(await src("services/league-rounds.js")), useLeagueRounds: () => ({ loading: false, value: { latest: "11", rounds: [{ key: "11", label: "11" }] } }), useLeagueRound: () => round },
      "../services/format.js": { number: String }, "../hooks/FootballContext.jsx": { useFootballData: () => ({}) }, "next/link": () => null, "./Icon.jsx": () => null, "./SelectPill.jsx": () => null,
      "./UI.jsx": { Card: ({ title, children }) => React.createElement("section", { title }, children), Grade: () => null, Media: () => null, Missing: ({ read }) => (read === round ? `${read.error}, again` : null) },
    });
    return [...renderToStaticMarkup(React.createElement(LeagueRoundCards, { competition: "l_1", season: "2026/2027" })).matchAll(/<section[^>]*>(.*?)<\/section>/g)].map(([, card]) => card.replace(/<[^>]*>/g, ""));
  };
  assert.deepEqual(await cards({ loading: false, error: "HTTP 503", retry() {} }), ["HTTP 503, again", "HTTP 503, again"]);
  const early = await cards({ loading: false, value: { round: { label: "1" }, race: [], team: null } });
  assert.match(early[0], /Pas encore assez de matchs/);
  assert.doesNotMatch(early.join(), /again/);
});

test("a league's « Joueurs » tab says when a round has no team, in the overview's words, beside its ranking", async () => {
  const { React, compile, renderToStaticMarkup, src } = await import("./support/render-component.mjs");
  const tab = async (body, { leagueLayout = true } = {}) => {
    const { default: LeagueRace } = await compile("components/LeagueRace.jsx", {
      "../services/league-rounds.js": { ...(await src("services/league-rounds.js")), useLeagueRounds: () => ({ loading: false, value: { latest: "r8", rounds: [{ key: "r8", label: "8", status: "closed" }] } }), useLeagueRace: () => ({ loading: false, value: body }) },
      "../services/format.js": { number: String }, "../hooks/FootballContext.jsx": { useFootballData: () => ({ href: () => "#" }) }, "next/link": ({ children }) => children,
      "./HomeCommon.jsx": { clubLabel: String }, "./UI.jsx": { Empty: ({ children }) => children, Grade: () => null, Media: () => null, Pager: () => null },
      "./LeagueRoundCards.jsx": { RoundSelect: () => null, RoundPitch: ({ team, roundName }) => `[${roundName}, ${team.formation}]` },
    });
    return renderToStaticMarkup(React.createElement(LeagueRace, { competition: "l_1", season: "2026/2027", leagueLayout }));
  };
  const text = (html) => html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
  const round = { label: "8" }, race = [{ playerId: "p_1", rank: 1, name: "A", team: "T", matches: 7, minutes: 630, grade: 60 }];
  const none = /Équipe de la journée Journée 8 Pas assez de matchs notés dans cette journée pour composer une équipe\.$/;
  const without = await tab({ round, race, raceTotal: 1, team: null });
  assert.match(text(without), none);
  // The same two columns as with a team, the ranking first.
  const withTeam = await tab({ round, race, raceTotal: 1, team: { formation: "4-3-3", players: [] } });
  assert.match(text(withTeam), /Équipe de la journée Journée 8 · 4-3-3 \[Journée 8, 4-3-3\]$/);
  const frame = (html) => [...html.matchAll(/class="(ls-[a-z]+|league-race-view)"/g)].map(([, name]) => name);
  assert.deepEqual(frame(without), frame(withTeam));
  // A league nobody is graded in keeps its one sentence, and the other layout has the card of LeagueRoundCards below.
  assert.doesNotMatch(await tab({ round, race: [], raceTotal: 0, team: null }), /Équipe de la journée/);
  assert.doesNotMatch(await tab({ round, race, raceTotal: 1, team: null }, { leagueLayout: false }), /Équipe de la journée/);
});
