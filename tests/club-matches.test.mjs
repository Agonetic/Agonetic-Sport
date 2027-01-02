import test from "node:test";
import assert from "node:assert/strict";
import { clubMatchHistory } from "../dashboard/frontend/src/services/club-matches.js";
import { normalizedFixture } from "../dashboard/frontend/src/services/club-competitions.js";

function match(id, date, home, away, homeScore, awayScore) {
  return {
    id,
    date,
    status: "finished",
    home: { id: home, name: home, score: homeScore },
    away: { id: away, name: away, score: awayScore },
  };
}

test("the history accepts a legacy finished flag only without status and keeps mixed fixture aliases", () => {
  const raw = {
    id: "m1",
    league: "League",
    leagueId: "raw",
    home_team: { id: "club", imageUrl: "home" },
    away_team: { id: "other", image_url: "away" },
    score_home: 0,
    score_away: 1,
    timeUtc: "2026-10-04T20:00:00Z",
  };
  const partial = { ...raw, home: raw.home_team, finished: true };
  const history = clubMatchHistory(
    [],
    [
      partial,
      { ...raw, id: "m2", finished: 1 },
      { ...raw, id: "m3", finished: true, status: "awarded" },
    ],
    "club",
  );
  assert.deepEqual(
    history.map((game) => game.id),
    ["m1"],
  );
  const [game] = history;
  assert.deepEqual(game.home, { ...raw.home_team, score: 0 });
  assert.deepEqual(game.away, { ...raw.away_team, imageUrl: "away", score: 1 });
  assert.equal(game.timeUtc, raw.timeUtc);
  assert.equal(game.leagueId, raw.leagueId);
  assert.equal(game.league, raw.league);
  assert.equal(normalizedFixture(partial), partial);
  assert.equal(normalizedFixture(raw).home.imageUrl, undefined);
});

test("the club history combines results from competitions and deduplicates fixtures", () => {
  const matches = [
    match("m2", "2026-10-02", "club", "opponent", 1, 0),
    match("other", "2026-10-03", "a", "b", 2, 0),
  ];
  const fixtures = [
    {
      id: "m2",
      date: "2026-10-02",
      status: "finished",
      home_team: { id: "club", name: "club" },
      away_team: { id: "opponent", name: "opponent" },
      score_home: 2,
      score_away: 0,
    },
    {
      id: "m3",
      date: "2026-10-04",
      status: "finished",
      home_team: { id: "opponent", name: "opponent" },
      away_team: { id: "club", name: "club" },
      score_home: 1,
      score_away: 3,
    },
    {
      id: "future",
      date: "2026-10-05",
      status: "not_started",
      home_team: { id: "club" },
      away_team: { id: "opponent" },
    },
  ];
  const history = clubMatchHistory(matches, fixtures, "club");
  assert.deepEqual(
    history.map((m) => m.id),
    ["m3", "m2"],
  );
  assert.equal(history[1].home.score, 2);
  assert.equal(history[0].away.score, 3);
});
