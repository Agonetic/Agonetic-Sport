import assert from "node:assert/strict";
import test from "node:test";
import { useReservedAnalysis } from "../dashboard/frontend/src/services/reserved-analysis.js";
import { useMatchPlan } from "../dashboard/frontend/src/services/match-plan.js";
import { similarShown } from "../dashboard/frontend/src/services/similar-profiles.js";
import { neighbourRows } from "../dashboard/frontend/src/services/player-neighbours.js";
import { STYLE_KEYS } from "../dashboard/frontend/src/services/scouting.js";
import { compile, React } from "./support/render-component.mjs";
import { openPage, says } from "./support/drive-component.mjs";

function echo(t) {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url, { body }) => {
    const data = { url, body: JSON.parse(body) };
    calls.push(data);
    return { ok: true, json: async () => ({ data }) };
  });
  return calls;
}

test("a reserved question is encoded once across read updates and local choices", async (t) => {
  const calls = echo(t);
  let encoded = 0,
    read;
  const question = {
    toJSON() {
      encoded++;
      return { target: "p_a" };
    },
  };
  const Probe = ({ question }) => {
    read = useReservedAnalysis("similar-profiles", question);
    return null;
  };
  const tab = await openPage(t).mount(Probe, { question });
  await tab.render({ question });
  assert.equal(encoded, 1);
  assert.equal(calls.length, 1);
  assert.equal(read.value.body.target, "p_a");
  // A refresh still goes through the resource and fetches a fresh answer.
  const before = read.value;
  await React.act(async () => {
    await read.revalidate();
  });
  assert.notEqual(read.value, before);
  assert.deepEqual(read.value, before);
  assert.equal(encoded, 1);
  await tab.render({ question: { target: "p_b" } });
  assert.equal(read.value.body.target, "p_b");
  await tab.render({ question: null });
  assert.equal(read.value, undefined);
  assert.equal(calls.length, 3);
});

test("a changed match plan still reads the new fixtures and appearances, and a locked plan asks nothing", async (t) => {
  const calls = echo(t);
  const club = (id, match) => ({ id, forms: [{ side: "home", match: { id: match } }] });
  const away = club("b", "m_b"),
    home = club("a", "m_a");
  let read;
  const tab = await openPage(t).mount(
    ({ home, rows, enabled }) => {
      read = useMatchPlan({ home, away }, rows, enabled);
      return null;
    },
    { home, enabled: false },
  );
  assert.equal(calls.length, 0);
  await tab.render({ home, enabled: true });
  assert.equal(read.value.url, "/api/analyses/match-plan");
  const rows = [{ teamId: "a", playerId: "p_a", matchId: "m_a", minutes: 45 }];
  await tab.render({ home, rows, enabled: true });
  assert.equal(read.value.body.appearances.home[0][2], 45);
  await tab.render({ home: club("a", "m_next"), rows, enabled: true });
  assert.equal(read.value.body.clubs.home.forms[0].match.id, "m_next");
  assert.deepEqual(read.value.body.appearances.home, []);
  await tab.render({ home, enabled: false });
  assert.equal(read.value, undefined);
  assert.equal(calls.length, 3);
});

test("a choice keeps the ranking, and a late global neighbour gets his local figures even outside the first eight", async (t) => {
  let visits = 0,
    answer;
  const profiles = Array.from({ length: 20 }, (_, i) => ({
    get id() {
      if (i > 8) visits++;
      return "p_" + i;
    },
    name: "Player " + i,
    role: { group: "D" },
  }));
  const props = { profile: profiles[0], cohorts: { groups: new Map([["D", { profiles }]]) } };
  const all = profiles.slice(1).map(({ id }) => [id, 80, [0, 1, 2]]);
  const value = { all, roles: { build: [...all].reverse() } };
  const Details = () => null,
    Picker = () => null,
    Segments = () => null;
  const { default: Similarity } = await compile("components/PlayerSimilarity.jsx", {
    "../hooks/FootballContext.jsx": { useFootballData: () => ({}) },
    "../services/scouting.js": { roleAssessments: () => [{ id: "build", value: 1 }] },
    "../services/similar-profiles.js": { similarShown, useSimilarProfiles: () => ({ value }) },
    "../services/player-neighbours.js": { neighbourRows, usePlayerNeighbours: () => ({ value: answer }) },
    "./UI.jsx": { Segments },
    "./PlayerNeighbours.jsx": Details,
    "./SelectPill.jsx": Picker,
  });
  const tab = await openPage(t).mount(Similarity, props);
  const active = () => tab.find((el) => el.type === Details).props.active;
  const ids = () => tab.all((el) => el.type === "tr" && el.key).map((el) => el.key);
  const choose = (name) => tab.fire((el) => el.type === "button" && says(name)(el));
  assert.deepEqual(
    ids(),
    all.slice(0, 8).map(([id]) => id),
  );
  const before = visits;
  await choose("Player 3");
  assert.equal(active().id, "p_3");
  assert.equal(visits, before, "choosing a row must not revisit the cohort");
  answer = { similar: [profiles[3], profiles[17], { id: "guest", name: "Guest" }] };
  await tab.render(props);
  assert.equal(active().id, "p_3");
  assert.equal(active().both, true);
  assert.deepEqual(ids().slice(8), ["p_17", "guest"]);
  await choose("Player 17");
  assert.equal(active().local.rank, 17);
  assert.equal(active().both, false);
  await choose("Guest");
  assert.equal(active().local, undefined);
  await tab.fire((el) => el.type === Segments, "onChange", "both");
  assert.deepEqual(ids(), ["p_3"]);
  await tab.fire((el) => el.type === Picker, "onChange", "build");
  assert.deepEqual(ids(), ["p_17"]);
  assert.equal(active().local.rank, 3);
});

for (const failed of ["overall", "position"]) {
  test(failed + " failure keeps the other comparison and only retries the failed request", async (t) => {
    const profile = { id: "p_1", role: { group: "D" } }, other = { id: "p_2", name: "Player 2" };
    const props = { profile, cohorts: { groups: new Map([["D", { profiles: [other] }]]) } };
    const ready = {
      overall: { value: { similar: [{ ...other, similarity: 76 }] } },
      position: { value: { all: [[other.id, 80, [0, 1, 2]]] } },
    };
    const opposite = failed === "overall" ? "position" : "overall";
    const answers = { ...ready, [failed]: { loading: true } };
    const attempts = [];
    const Missing = () => null, Details = () => null;
    const { default: Similarity } = await compile("components/PlayerSimilarity.jsx", {
      "../hooks/FootballContext.jsx": { useFootballData: () => ({}) },
      "../services/scouting.js": { roleAssessments: () => [] },
      "../services/similar-profiles.js": { similarShown, useSimilarProfiles: () => answers.position },
      "../services/player-neighbours.js": { neighbourRows, usePlayerNeighbours: () => answers.overall },
      "./UI.jsx": { Missing },
      "./PlayerNeighbours.jsx": Details,
      "./SelectPill.jsx": () => null,
    });
    const tab = await openPage(t).mount(Similarity, props);
    const cells = () => tab.all((el) => el.type === "td").slice(0, 2).map((el) => el.props.children);
    const errors = () => tab.all((el) => el.type === Missing && el.props.read.error).map((el) => el.props.read);
    const index = failed === "overall" ? 0 : 1;
    assert.equal(cells()[index], "…");
    assert.equal(Boolean(tab.find((el) => el.type === Details).props.pending), failed === "position");
    const failure = (name) => ({ loading: false, error: "503", retry: () => attempts.push(name) });
    answers[failed] = failure(failed);
    await tab.render(props);
    assert.equal(tab.find((el) => el.type === Details).props.active.id, other.id);
    assert.equal(cells()[index], "—");
    assert.match(cells()[1 - index], index ? /76/ : /80/);
    assert.equal(errors().length, 1);
    errors()[0].retry();
    assert.deepEqual(attempts, [failed]);
    answers[opposite] = { value: null };
    await tab.render(props);
    assert.deepEqual(errors(), [answers[failed]]);
    answers[opposite] = failure(opposite);
    await tab.render(props);
    assert.deepEqual(errors(), [answers.overall, answers.position]);
    answers[failed] = answers[opposite] = { value: null };
    await tab.render(props);
    assert.equal(errors().length, 0);
    assert.ok(tab.has((el) => el.type === Missing && el.props.children));
  });
}

test("the first eight eligible profiles and global extras keep every part, without decoding hidden profiles", () => {
  const profiles = Array.from({ length: 30 }, (_, i) => ({ id: "p_" + i, role: { group: "D" } }));
  const cohorts = { groups: new Map([["D", { profiles }]]) };
  let decoded = 0;
  const parts = [2, 1, 0];
  Object.defineProperty(parts, 0, {
    get() {
      decoded++;
      return 2;
    },
  });
  const all = profiles.slice(1).map(({ id }) => [id, 80, parts]);
  all.unshift(["absent", 90, [1]]);
  const rows = similarShown({ all }, "", profiles[0], cohorts, 8, ["p_29", "guest"]);
  assert.equal(decoded, 9);
  assert.deepEqual(
    rows.map((r) => r.rank),
    [1, 2, 3, 4, 5, 6, 7, 8, 29],
  );
  assert.equal(rows.at(-1).profile.id, "p_29");
  assert.deepEqual(rows.at(-1).parts, STYLE_KEYS.slice(0, 3).reverse());
});

test("an absent answer is empty and duplicate IDs keep their original ranks across the cutoff", () => {
  const profile = { id: "p", role: { group: "D" } };
  const profiles = Array.from({ length: 10 }, (_, i) => ({ id: "p_" + i }));
  const cohorts = { groups: new Map([["D", { profiles }]]) };
  const shown = (answer) => similarShown(answer, "", profile, cohorts, 8, ["p_9"]);
  for (const answer of [null, undefined, { all: [] }]) assert.deepEqual(shown(answer), []);
  const all = [1, 1, 2, 3, 4, 5, 6, 7, 8, 1, 9].map((n, i) => ["p_" + n, 99 - i, [0]]);
  const rows = shown({ all });
  assert.deepEqual(
    rows.map((r) => r.rank),
    [1, 2, 3, 4, 5, 6, 7, 8, 10, 11],
  );
  assert.deepEqual(
    rows.slice(-2).map((r) => [r.profile.id, r.similarity]),
    [
      ["p_1", 90],
      ["p_9", 89],
    ],
  );
});
