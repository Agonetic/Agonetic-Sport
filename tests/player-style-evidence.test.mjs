import test from "node:test";
import assert from "node:assert/strict";
import {
  localizeFacedSummary,
  localizeStyleReadings,
  translateDetail,
} from "../dashboard/frontend/src/i18n/details-client.js";

const read = (style) =>
  localizeStyleReadings(style, (key, vars) => vars?.where ?? key).lines[0];

test("the goalkeeper ranking pairs its adjusted rate with the observed one and preserves the cutoff", () => {
  const reading = (shots, rank, per100, shrunkPer100) =>
    localizeFacedSummary(
      {
        shots,
        goals: 8,
        xgot: 8 + (shots * per100) / 100,
        prevented: (shots * per100) / 100,
        shrunkPer100,
        rank,
        keepers: 2,
        per100,
        minShots: 30,
      },
      (key, vars) => translateDetail({}, key, vars),
    ).reading;
  assert.match(reading(30, 2, 10, 3.3), /\+10,0.*\+3,3.*2.*30/);
  assert.match(reading(150, 1, 8, 5.7), /\+8,0.*\+5,7.*1.*30/);
  assert.match(reading(29, undefined, 0, 0), /Pas de rang sous 30/);
  assert.doesNotMatch(
    reading(30, 2, 10, undefined),
    /Pas de rang|2e|2ᵉ|undefined|\{/,
  );
});

test("both axes accept a 45% share and a ten-point lead, including recurring fractions", () => {
  const where = (counts) =>
    read({
      zones: {
        actions: counts.reduce((x, y) => x + y),
        matches: 5,
        sides: counts,
        thirds: counts,
      },
    }).title;
  assert.equal(where([56, 44, 20]), "player.style.third0, player.style.side0");
  assert.equal(where([35, 20, 45]), "player.style.third2, player.style.side2");
  for (const counts of [
    [55, 45, 20],
    [44, 32, 24],
  ])
    assert.equal(where(counts), "player.style.spreadPresence");
});

test("unknown or other shooting surfaces do not imply a majority of headers", () => {
  const heading = (header, other = 0, leftFoot = 0) =>
    read({
      shots: { shots: 10, leftFoot, rightFoot: 0, header, other, insideBox: 8 },
    }).title;
  assert.equal(heading(0), "player.x.shots");
  assert.equal(heading(0, 10), "player.x.shots");
  assert.equal(heading(5, 5), "player.x.shots");
  assert.equal(heading(6, 4), "player.style.footHeader");
  assert.equal(heading(10), "player.style.footHeader");
  assert.equal(heading(0, 0, 10), "player.style.footLeft");
});
