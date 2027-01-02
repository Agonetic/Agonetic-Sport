// The match the sign-in screen plays again (docs/COMPTES_SITE.md, section 13, V1 to V3). Written before
// dashboard/frontend/src/services/replay-scene.js and public/branding/vega/replays.json.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { copyFile, mkdir, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import {
  cleanReplays,
  sceneAt,
  tracks,
} from "../dashboard/frontend/src/services/replay-scene.js";

test("the replay builder verifies both final scores, including own goals, before writing", async (t) => {
  const dir = await mkdtemp(join(tmpdir(), "replay-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const out = "frontend/public/branding/vega";
  for (const path of ["scripts", "frontend/src/services", out]) await mkdir(join(dir, path), { recursive: true });
  for (const path of ["scripts/build-replays.mjs", "frontend/src/services/replay-scene.js"])
    await copyFile(new URL("../dashboard/" + path, import.meta.url), join(dir, path));
  const shots = [{ team_id: "a", is_goal: true, minute: 5 }, { team_id: "b", is_own_goal: true, minute: 28 }];
  const match = { home: { id: "a", name: "One", score: 2 }, away: { id: "b", name: "Two", score: 0 } };
  t.mock.method(globalThis, "fetch", async (url) => ({
    ok: true, json: () => url.endsWith("/summary") ? { data: { match } }
      : url.endsWith("/shots") ? { data: { periods: [{ period: "FirstHalf", shots }] } }
        : { points: Array(90).fill({ home: 0.6, draw: 0.2, away: 0.2 }) },
  }));
  const script = pathToFileURL(join(dir, "scripts/build-replays.mjs"));
  await import(script);
  const read = () => readFileSync(join(dir, out, "replays.json"), "utf8");
  const saved = read();
  assert.deepEqual(sceneAt(JSON.parse(saved).replays[0], 95).score, [2, 0]);
  shots.pop();
  await assert.rejects(import(script + "?missing"), /score/);
  assert.equal(read(), saved);
});

const points = [
  [0.4, 0.3, 0.3],
  [0.4, 0.3, 0.3],
  [0.7, 0.2, 0.1],
  [0.72, 0.18, 0.1],
  [1, 0, 0],
];
const replay = {
  home: { id: "t_a", name: "A", imageUrl: "https://x/a.webp" },
  away: { id: "t_b", name: "B", imageUrl: "https://x/b.webp" },
  goals: [{ minute: 2, side: "home", player: "P", imageUrl: "" }],
  points,
};

test("V3: the score and the chances step at the goal, and end on the result", () => {
  assert.deepEqual(sceneAt(replay, 1).score, [0, 0]);
  const before = sceneAt(replay, 1.9);
  assert.deepEqual(before.score, [0, 0]);
  assert.equal(before.home, 0.4, "nothing announces the goal");
  const goal = sceneAt(replay, 2);
  assert.deepEqual(goal.score, [1, 0]);
  assert.equal(goal.home, 0.7);
  assert.ok(Math.abs(sceneAt(replay, 2.5).home - 0.71) < 1e-9);
  const end = sceneAt(replay, 99);
  assert.deepEqual([end.home, end.away, end.over], [1, 0, true]);
  assert.equal(sceneAt(replay, -5).minute, 0);
});

test("V3: a line has both chances of a goal's minute", () => {
  const line = tracks(replay, 3).home;
  assert.deepEqual(
    line.filter(([m]) => m === 2),
    [
      [2, 0.4],
      [2, 0.7],
    ],
  );
  assert.deepEqual(line.at(-1), [3, 0.72]);
  line.forEach(([m], i) => assert.ok(!i || m >= line[i - 1][0]));
});

test("V1: a damaged file plays nothing", () => {
  for (const body of [
    null,
    {},
    { replays: "x" },
    {
      replays: [
        null,
        {},
        { ...replay, points: [] },
        // Each total is inside the rounding tolerance, but one chance is out of bounds.
        { ...replay, points: [[1.0001, 0, 0], ...points.slice(1)] },
        { ...replay, points: [[0.4, -0.0001, 0.6], ...points.slice(1)] },
        // Valid chances and outcome, but the minute-2 goal is past the last point.
        { ...replay, points: [points[0], points.at(-1)] },
        { ...replay, home: null },
      ],
    },
  ])
    assert.deepEqual(cleanReplays(body), []);
  assert.equal(cleanReplays({ replays: [replay] }).length, 1);
  const wrong = { ...replay, points: [...points.slice(0, 4), [0, 0, 1]] };
  assert.deepEqual(
    cleanReplays({ replays: [wrong] }),
    [],
    "the goals do not make the result",
  );
});

function savedReplays() {
  return JSON.parse(readFileSync(new URL("../dashboard/frontend/public/branding/vega/replays.json", import.meta.url), "utf8"));
}

for (const [label, damage] of [
  ["fractional goal minute", r => { r.goals[0].minute = 1.5; }],
  ["goal with no team", r => { r.goals[0].side = "unknown"; }],
  ["malformed goal", r => { r.goals[0] = null; }],
  ["non-array point", r => { r.points[2] = "123"; }],
  ["impossible chances", r => { r.points[10] = [1, 0, 1]; }],
  ["two winning teams", r => { r.points[r.points.length - 1] = [1, 0, 1]; }],
  ["nonzero chance of the wrong result at the whistle", r => { r.points[r.points.length - 1] = [0.0001, 0, 1]; }],
]) {
  test("V1 discard only the damaged replay: " + label, () => {
    const body = savedReplays();
    const [bad, ...rest] = body.replays;
    damage(bad);
    assert.deepEqual(cleanReplays(body).map(r => r.id), rest.map(r => r.id));
  });
}

test("the matches kept in the repository are playable", () => {
  const body = savedReplays();
  const list = cleanReplays(body);
  assert.equal(list.length, body.replays.length);
  assert.ok(list.length >= 3);
  for (const r of list) {
    assert.match(r.home.imageUrl, /^https:\/\/cdn\.pitchapi\.dev\//);
    assert.ok(r.points.length > 90);
    assert.ok(r.goals.every((g) => g.player));
  }
});
