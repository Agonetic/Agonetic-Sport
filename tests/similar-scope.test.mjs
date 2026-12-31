import assert from "node:assert/strict";
import test from "node:test";
import { handleReservedAnalysis } from "../dashboard/frontend/src/server/reserved-analyses.js";
import {
  buildCohorts,
  rankMetric,
  roleAssessments,
  ROLE_PROFILES,
  SCOUT_METRICS,
} from "../dashboard/frontend/src/services/scouting.js";
import {
  similarQuestion,
  similarShown,
  useSimilarProfiles,
} from "../dashboard/frontend/src/services/similar-profiles.js";
import { openPage } from "./support/drive-component.mjs";

const route = (question) =>
  handleReservedAnalysis(
    new Request("https://site.test/api/analyses/similar-profiles", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(question),
    }),
    "similar-profiles",
    { mode: "off" },
  );

function comparison(group) {
  const players = Array.from({ length: 40 }, (_, i) => {
    const stats = {},
      ratios = {};
    for (const [j, key] of Object.keys(SCOUT_METRICS).entries()) {
      // Give some players identical figures, and some incomplete ones.
      if (i === 1 && j % 3 === 0) continue;
      const sum = (Math.floor(i / 2) * (j + 1)) % 17;
      stats[key] = { sum, count: 10, minutes: 900 };
      ratios[key] = {
        numerator: sum,
        denominator: 20,
        count: 10,
        minutes: 900,
      };
    }
    return {
      id: "p_" + String(i).padStart(6, "0"),
      matches: 10,
      minutes: 900,
      role: { group },
      stats,
      ratios,
    };
  });
  return { profile: players[0], cohorts: buildCohorts(players) };
}

test("changing position with identical figures keeps complete, distinct rankings for each role the page can offer", async (t) => {
  const requests = [];
  t.mock.method(globalThis, "fetch", async (_, { body }) => {
    requests.push(JSON.parse(body));
    return route(requests.at(-1));
  });
  const first = comparison("D");
  const canonical = similarQuestion(first.profile, first.cohorts);
  let read;
  const tab = await openPage(t).mount(({ profile, cohorts }) => {
    read = useSimilarProfiles(profile, cohorts);
    return null;
  }, first);
  const groups = new Set(ROLE_PROFILES.flatMap((role) => role.groups));
  for (const group of [...groups, "D"]) {
    const { profile, cohorts } = comparison(group);
    await tab.render({ profile, cohorts });
    const question = similarQuestion(profile, cohorts);
    assert.deepEqual(question, canonical);
    const full = (await (await route(question)).json()).data;
    assert.deepEqual(
      Object.keys(full.roles),
      ROLE_PROFILES.map(({ id }) => id),
    );
    const roles = roleAssessments(profile, cohorts).map(({ id }) => id);
    assert.deepEqual(Object.keys(read.value.roles).sort(), [...roles].sort());
    assert.deepEqual(read.value.all, full.all);
    for (const role of ["", ...roles]) {
      const expected = role ? full.roles[role] : full.all;
      if (role) assert.deepEqual(read.value.roles[role], expected);
      assert.ok(expected.length > 8);
      const last = expected.at(-1)[0];
      for (const ids of [[], [last, "absent"]]) {
        const shown = (answer) =>
          similarShown(answer, role, profile, cohorts, 8, ids);
        assert.deepEqual(shown(read.value), shown(full));
        if (ids.length)
          assert.equal(shown(read.value).at(-1).rank, expected.length);
      }
    }
  }
  assert.equal(requests.length, groups.size);
});

test("only a known position can narrow the role rankings", async () => {
  const { profile, cohorts } = comparison("M");
  const question = similarQuestion(profile, cohorts);
  const full = await (await route(question)).text();
  for (const rolesFor of [null, 0, "?", ["M"], {}])
    assert.equal(await (await route({ ...question, rolesFor })).text(), full);
  const response = await route({ ...question, rolesFor: "M" });
  assert.equal(response.status, 200);
  assert.ok((await response.text()).length < full.length);
  assert.equal(
    (await route({ ...question, rolesFor: "M", rows: [[]] })).status,
    400,
  );
});

test("the position hint fits at the player cap and stays off questions with unusual IDs", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (_, { body }) => {
    calls.push(JSON.parse(body));
    return Response.json({ data: { all: [], roles: {} } });
  });
  const first = comparison("D");
  first.profile.id = "p_v1234567";
  const tab = await openPage(t).mount(({ profile, cohorts }) => {
    useSimilarProfiles(profile, cohorts);
    return null;
  }, first);
  const question = calls[0];
  assert.equal(question.rolesFor, "D");
  // The longest site ID and longest rounded percentile in every column.
  const longest = ["p_v1234567", ...question.keys.map(() => 99.99)];
  const full = {
    ...question,
    target: longest[0],
    rows: Array(15_000).fill(longest),
  };
  assert.ok(Buffer.byteLength(JSON.stringify(full)) <= 2 * 1024 * 1024);

  const other = comparison("D");
  other.cohorts.groups.get("D").profiles.at(-1).id = "å".repeat(40);
  await tab.render(other);
  assert.deepEqual(calls[1], similarQuestion(other.profile, other.cohorts));
});

test("each ranking reads the needed figures without copying every player for every role", async (t) => {
  const { profile, cohorts } = comparison("D");
  const question = { ...similarQuestion(profile, cohorts), rolesFor: "D" };
  const expected = await (await route(question)).json();
  let iterated = 0, copied = 0;
  const parse = JSON.parse;
  t.mock.method(JSON, "parse", (...args) => {
    const data = parse(...args);
    for (const row of data?.rows ?? []) {
      row.slice = function (...args) {
        copied++;
        return Array.prototype.slice.apply(this, args);
      };
      row[Symbol.iterator] = function () {
        iterated++;
        return Array.prototype[Symbol.iterator].call(this);
      };
    }
    return data;
  });
  assert.deepEqual(await (await route(question)).json(), expected);
  assert.ok(copied <= 1, "validation must not make a spare copy of every player");
  assert.ok(iterated <= question.rows.length, `${iterated} row copies for ${question.rows.length} players`);
});

test("the comparison page locates a position once for the complete question", async (t) => {
  const { profile, cohorts } = comparison("D");
  // Use a question not already answered by another mounted comparison.
  profile.id = "p_new001";
  const peers = cohorts.groups.get("D").profiles;
  const get = t.mock.method(cohorts.groups, "get");
  let sent;
  t.mock.method(globalThis, "fetch", async (_, { body }) => {
    sent = JSON.parse(body);
    return route(sent);
  });
  let read;
  await openPage(t).mount(() => {
    read = useSimilarProfiles(profile, cohorts);
    return null;
  }, {});
  assert.ok(read.value.all.length > 8);
  const count = get.mock.callCount();
  get.mock.restore();
  assert.deepEqual(sent.rows, peers.map((peer) => [
    peer.id,
    ...sent.keys.map((key) => rankMetric(peer, key, cohorts).percentile),
  ]));
  assert.equal(count, 1, "all candidates share the selected position");
});
