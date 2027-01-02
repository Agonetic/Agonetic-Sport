// « Prochains matchs » (doc "Prochains matchs : comment on choisit"): the
// three examples of the doc, for a visitor who follows PSG and Mbappé, and the edges.
import test from "node:test";
import assert from "node:assert/strict";
import { chooseUpcoming, favouriteOrder } from "../dashboard/frontend/src/services/home-upcoming.js";

const H = 3_600_000;
const match = (id, iso, { weight, europe = false, favourites } = {}) => ({
  fixture: { id }, time: Date.parse(iso), europe, ...(weight != null && { weight }), ...(favourites && { favourites }),
});
const ids = (list) => list.map((m) => m.fixture.id);
// PSG followed (strength 1); Mbappé followed: Real, his club (2), and France (3).
const FAVOURITES = [
  { teamId: "t_psg", strength: 1 },
  { teamId: "t_real", strength: 2 },
  { teamId: "t_fra", strength: 3 },
];

test("a normal week: PSG – Lens big, Barcelone – Real, PSG – Inter, then the two biggest matches", () => {
  const now = Date.parse("2026-11-13T12:00:00Z"); // Friday
  const matches = [
    match("psg-lens", "2026-11-14T20:00:00Z", { favourites: ["t_psg"] }),
    match("barca-real", "2026-11-15T20:00:00Z", { favourites: ["t_real"] }),
    match("psg-inter", "2026-11-18T20:00:00Z", { europe: true, favourites: ["t_psg"] }),
    match("real-benfica", "2026-11-18T20:00:00Z", { europe: true, favourites: ["t_real"] }),
  ];
  const editorial = [
    match("barca-real", "2026-11-15T20:00:00Z", { weight: 7 }),
    match("liverpool-city", "2026-11-15T16:30:00Z", { weight: 6 }),
    match("bayern-dortmund", "2026-11-14T17:30:00Z", { weight: 5 }),
    match("lyon-nice", "2026-11-16T19:45:00Z", { weight: 2 }),
  ];
  const five = chooseUpcoming({ editorial, favourites: FAVOURITES, matches, now });
  assert.deepEqual(ids(five), ["psg-lens", "barca-real", "psg-inter", "liverpool-city", "bayern-dortmund"]);
  assert.equal(five.find((m) => m.fixture.id === "barca-real").weight, 7); // a favourite keeps its weight
});

test("four followed clubs: one match for each of the three playing first, the two biggest matches stay", () => {
  const now = Date.parse("2026-11-13T12:00:00Z");
  const favourites = ["a", "b", "c", "d"].map((t) => ({ teamId: t, strength: 1 }));
  const matches = [
    match("a1", "2026-11-14T15:00:00Z", { favourites: ["a"] }), match("b1", "2026-11-14T18:00:00Z", { favourites: ["b"] }),
    match("c1", "2026-11-15T15:00:00Z", { favourites: ["c"] }), match("d1", "2026-11-16T15:00:00Z", { favourites: ["d"] }),
    match("a2", "2026-11-18T20:00:00Z", { favourites: ["a"] }), match("b2", "2026-11-19T20:00:00Z", { favourites: ["b"] }),
  ];
  const editorial = [match("big1", "2026-11-15T20:00:00Z", { weight: 8 }), match("big2", "2026-11-16T20:00:00Z", { weight: 6 }), match("big3", "2026-11-17T20:00:00Z", { weight: 4 })];
  assert.deepEqual(ids(chooseUpcoming({ editorial, favourites, matches, now })), ["a1", "b1", "c1", "big1", "big2"]);
});

test("an international break: France – Allemagne big, PSG at 10 days, Real at 11, then France – Espagne", () => {
  const now = Date.parse("2026-11-11T12:00:00Z"); // Wednesday
  const matches = [
    match("fra-ger", "2026-11-12T19:45:00Z", { favourites: ["t_fra"] }),
    match("fra-esp", "2026-11-15T19:45:00Z", { favourites: ["t_fra"] }),
    match("psg-next", "2026-11-21T20:00:00Z", { favourites: ["t_psg"] }),
    match("real-next", "2026-11-22T20:00:00Z", { favourites: ["t_real"] }),
  ];
  // No big match in the scope: the favourites complete.
  assert.deepEqual(ids(chooseUpcoming({ editorial: [], favourites: FAVOURITES, matches, now })), ["fra-ger", "psg-next", "real-next", "fra-esp"]);
});

test("a match between two favourites counts once; ties: the closest, then a European cup", () => {
  const favourites = [{ teamId: "x", strength: 1 }, { teamId: "y", strength: 1 }, { teamId: "z", strength: 1 }];
  const order = favouriteOrder(favourites, [
    match("x-y", "2026-11-14T20:00:00Z", { favourites: ["x", "y"] }),
    match("z-league", "2026-11-18T20:00:00Z", { favourites: ["z"] }),
    match("z-cup", "2026-11-18T20:00:00Z", { europe: true, favourites: ["z"] }),
    match("y-next", "2026-11-17T20:00:00Z", { favourites: ["y"] }),
  ]);
  assert.deepEqual(ids(order), ["x-y", "z-cup", "y-next", "z-league"]);
});

test("the big card: the heaviest match when no favourite plays within 48 h; a match leaves at kick-off", () => {
  const now = Date.parse("2026-11-13T12:00:00Z");
  const matches = [match("psg-far", "2026-11-17T20:00:00Z", { favourites: ["t_psg"] }), match("psg-gone", "2026-11-13T11:00:00Z", { favourites: ["t_psg"] })];
  const editorial = [match("small", "2026-11-14T12:00:00Z", { weight: 1 }), match("big", "2026-11-15T12:00:00Z", { weight: 9 })];
  const five = chooseUpcoming({ editorial, favourites: FAVOURITES, matches, now, rules: { places: 5, favouritePlaces: 3, bigCardHours: 48 } });
  assert.deepEqual(ids(five), ["big", "psg-far", "small"]);
  // Without favourites: the five heaviest, the heaviest first; nothing at all, nothing.
  assert.deepEqual(ids(chooseUpcoming({ editorial, now })), ["big", "small"]);
  assert.deepEqual(chooseUpcoming({ now }), []);
  // The closest favourite match within 48 h takes the card back from the heaviest.
  const soon = [...matches, match("psg-soon", "2026-11-15T11:00:00Z", { favourites: ["t_psg"] })];
  assert.equal(now + 48 * H > soon[2].time, true);
  assert.equal(chooseUpcoming({ editorial, favourites: FAVOURITES, matches: soon, now })[0].fixture.id, "psg-soon");
});

// « À l'affiche » (VI-48, #69): the same block fed by the API's `billboard` (yesterday → today + 3, by the served
// importance v2 `weight`, clubs and national teams mixed). Written before chooseBillboard; A1, A2, A4 and A8 rewritten
// before the code on 24 Nov after the owner's review (« je vois un match fini dans une card qui affiche les futurs
// matchs »): the card is the matches to come, as before VI-48.
//
// Failure modes and expected outcomes:
//  A1 A finished match (yesterday's results, which the API still serves) shows in the card → never picked, neither
//     the big card nor a row.
//  A2 A match in play, or one whose kick-off has passed while its status still says not started, shows in the card →
//     never picked: a match leaves at kick-off, as before VI-48. The five are the heaviest of the rest (served weight),
//     the card the heaviest.
//  A3 The favourites lose their places → as today: up to three places, a favourite's match within 48 h takes the
//     card, a match the favourites and the billboard share counts once and keeps the served weight.
//  A4 A personal match already kicked off stays → it leaves, as a billboard match does.
//  A5 The API serves no `billboard` (an older publication or backend) → exactly today's choice from `highlights`.
//  A6 The API serves an empty billboard, or one with nothing left to play → today's choice too, so the block never
//     disappears while `highlights` has matches.
//  A7 The choice says where it comes from → each billboard pick carries `billboard: true` (the block's title
//     follows it); today's picks do not.
//  A8 Everything in the billboard has kicked off (finished or in play) → today's choice from `highlights`.
const entry = (id, iso, weight, status = "not_started", extra = {}) => ({
  fixture: { id, status }, time: Date.parse(iso), day: iso.slice(0, 10), weight, ...extra,
});

test("A3–A4 billboard: the favourites keep their places and the card within 48 h", () => {
  const now = Date.parse("2026-11-24T07:00:00Z");
  const billboard = [
    entry("ars-bvb", "2026-11-24T20:00:00Z", 6.9),
    entry("psg-rom", "2026-11-25T20:00:00Z", 6.4),
    entry("rma-psv", "2026-11-24T20:00:00Z", 5.8),
    entry("bre-eve", "2026-11-23T20:00:00Z", 7.1, "finished"),
    entry("live", "2026-11-24T06:30:00Z", 8.0, "in_play"),
    entry("late", "2026-11-24T06:45:00Z", 7.5),
    entry("mci-nap", "2026-11-24T20:00:00Z", 4.0),
  ];
  const matches = [
    match("psg-rom", "2026-11-25T20:00:00Z", { favourites: ["t_psg"] }),
    match("fra-next", "2026-12-01T20:00:00Z", { favourites: ["t_fra"] }),
    match("real-gone", "2026-11-24T06:00:00Z", { favourites: ["t_real"] }),
  ];
  const five = chooseUpcoming({ billboard, favourites: FAVOURITES, matches, now });
  // PSG – Roma is a favourite's, within 48 h: the card; France's next match has a place; Real's started match left;
  // Brentford – Everton, finished, never.
  assert.deepEqual(ids(five), ["psg-rom", "fra-next", "ars-bvb", "rma-psv", "mci-nap"]);
  assert.equal(five[0].weight, 6.4); // the served weight
  assert.equal(five[0].favourite, true);
  // No favourite within 48 h: the heaviest leads.
  const far = chooseUpcoming({ billboard, favourites: FAVOURITES, matches: [match("fra-next", "2026-12-01T20:00:00Z", { favourites: ["t_fra"] })], now });
  assert.deepEqual(ids(far), ["ars-bvb", "fra-next", "psg-rom", "rma-psv", "mci-nap"]);
  assert.ok(far.every((m) => m.billboard === true));
});

test("A5–A8 without a usable billboard, today's choice from highlights", () => {
  const now = Date.parse("2026-11-24T07:00:00Z");
  const editorial = [match("big", "2026-11-25T20:00:00Z", { weight: 9 }), match("small", "2026-11-26T20:00:00Z", { weight: 2 })];
  const today = chooseUpcoming({ editorial, now });
  assert.deepEqual(ids(chooseUpcoming({ editorial, now, billboard: [] })), ids(today));
  // A8: everything kicked off.
  const kicked = [entry("done", "2026-11-23T20:00:00Z", 8, "finished"), entry("live", "2026-11-24T06:30:00Z", 9, "in_play"), entry("late", "2026-11-24T06:45:00Z", 7)];
  assert.deepEqual(ids(chooseUpcoming({ editorial, now, billboard: kicked })), ids(today));
  assert.ok(today.every((m) => !m.billboard));
});

test("favourites cannot mask the highlights fallback when no common or local match remains", () => {
  const now = Date.parse("2026-11-24T07:00:00Z");
  const editorial = [entry("first", "2026-11-29T07:00:00Z", 5), entry("second", "2026-11-29T19:00:00Z", 2)];
  const matches = [match("psg", "2026-11-30T13:00:00Z", { favourites: ["t_psg"] })];
  for (const priority of ["importance", "location"]) {
    const options = { now, editorial, favourites: FAVOURITES, matches, priority };
    for (const billboard of [[], [entry("past", "2026-11-24T01:00:00Z", 8, "finished")]]) {
      const selected = chooseUpcoming({ ...options, billboard });
      assert.deepEqual(selected, chooseUpcoming(options));
      assert.deepEqual(ids(selected), ["first", "psg", "second"]);
    }
    const local = [entry("local", "2026-11-25T13:00:00Z", 1)];
    assert.deepEqual(ids(chooseUpcoming({ ...options, billboard: [], local })), ["local", "psg"]);
  }
});

test("a missing or cancelled common card cannot lend an old weight to a future favourite", () => {
  const now = Date.parse("2026-11-24T07:00:00Z");
  const other = entry("other", "2026-11-25T10:00:00Z", 2);
  const past = entry("psg", "2026-11-24T04:00:00Z", 8, "canceled");
  const favourite = match("psg", "2026-11-26T11:00:00Z", { favourites: ["t_psg"] });
  for (const source of ["billboard", "editorial"]) {
    const selected = chooseUpcoming({ now, [source]: [null, past, other], favourites: FAVOURITES, matches: [favourite] });
    assert.deepEqual(ids(selected), ["other", "psg"]);
    assert.equal(selected[1].weight, 0);
  }
});

test("outside the 48-hour window a shared favourite can be the heaviest of all selected games", () => {
  const now = Date.parse("2026-11-24T07:00:00Z");
  for (const priority of ["importance", "location"]) {
    for (const source of ["billboard", "editorial"]) {
      const common = [entry("other", "2026-11-25T11:00:00Z", 2), entry("psg", "2026-11-26T11:00:00Z", 6.52)];
      const favourite = match("psg", "2026-11-26T11:00:00Z", { favourites: ["t_psg"] });
      const options = { now, [source]: common, favourites: FAVOURITES, priority, matches: [favourite] };
      const selected = chooseUpcoming(options);
      assert.deepEqual(ids(selected), ["psg", "other"]);
      assert.equal(selected[0].weight, 6.52);
      assert.equal(selected[0].favourite, true);
      common[0].weight = 8;
      assert.deepEqual(ids(chooseUpcoming(options)), ["other", "psg"]);
      favourite.time = now + 48 * H;
      assert.deepEqual(ids(chooseUpcoming(options)), ["psg", "other"]);
    }
  }
});
