// The « Forme » filter of /joueurs reads the list it shows (docs/audits/2026-12-26/FAILURE_MODES_PLAYER_FORM.md).
import test from "node:test";
import assert from "node:assert/strict";
import { formList, formUrl, readPlayerForm } from "../dashboard/frontend/src/services/player-form.js";

const refused = (status) => Object.assign(new Error(`HTTP ${status}`), { status });

test("the rises and the falls are one read, the playing time another", () => {
  assert.deepEqual(["up", "down", "minutes"].map(formList), ["grades", "grades", "minutes"]);
  assert.equal(formUrl("2026/2027", "l_a,l_b", "grades"), "/api/player-form?season=2026%2F2027&leagues=l_a%2Cl_b&list=grades");
  assert.equal(formUrl("2026/2027", "all", "minutes"), "/api/player-form?season=2026%2F2027&list=minutes");
});

test("an API that does not know the list yet is asked for all of them", async () => {
  const asked = [];
  const data = await readPlayerForm("2026/2027", "all", "minutes", async (url) => {
    asked.push(url);
    if (url.includes("list=")) throw refused(400);
    return { data: { up: [1], down: [2], minutes: [3] } };
  });
  assert.deepEqual(data.minutes, [3]);
  assert.deepEqual(asked, ["/api/player-form?season=2026%2F2027&list=minutes", "/api/player-form?season=2026%2F2027"]);
});

test("any other failure is said, not asked again", async () => {
  for (const status of [401, 409, 503]) {
    let asked = 0;
    await assert.rejects(readPlayerForm("2026/2027", "all", "grades", async () => { asked += 1; throw refused(status); }), { status });
    assert.equal(asked, 1, String(status));
  }
});
