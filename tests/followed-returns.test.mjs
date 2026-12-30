// F14. Visit a followed player, fill the shared cache with other reads, then return to the same mounted row.
import assert from "node:assert/strict";
import test from "node:test";
import { React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";
import { createResourceCache } from "../dashboard/frontend/src/services/resource-cache.js";

const PLAYER = "p_aaaaa1";
const SEASON = "2026/2027";
const GRADES = `followed:/api/read/player?season=2026%2F2027&player=${PLAYER}&leagues=all&limit=12`;
const SCORE = `followed:/api/rankings/level/player?season=2026%2F2027&player=${PLAYER}`;
const INJURIES = `followed:/api/players/${PLAYER}/injuries?`;
const ALL = [GRADES, SCORE, INJURIES];
const profile = (player, grade) => ({
  data: {
    appearances: [{ playerId: player, teamId: "t_1", minutes: 90, grade }],
    teams: [{ id: "t_1", name: "Club" }],
    extra: "the complete answer",
  },
});

async function player(t) {
  const { act, render } = await mount(t);
  const win = new EventTarget();
  window.addEventListener = win.addEventListener.bind(win);
  window.removeEventListener = win.removeEventListener.bind(win);
  const manifest = { defaultSeason: SEASON, publicationVersion: "first" };
  const requests = [], replies = new Map();
  let time = 0, cache, notes;
  const load = tree({
    "hooks/FootballContext.jsx": { useFootballData: () => ({ manifest }) },
    "services/account-onboarding.js": {},
    "services/global-search-client.js": {},
    "data-url.js": { apiUrl: (path) => path },
    "services/resource-cache.js": {
      createResourceCache: (options) =>
        (cache = createResourceCache({ ...options, now: () => time })),
    },
    "services/public-api-fetch.js": {
      wasPublicApiThrottle: () => false,
      async publicApiFetch(path, { signal }) {
        const key = `followed:${path}`;
        requests.push(key);
        if (replies.has(key)) return replies.get(key)(signal);
        const url = new URL(path, "https://local.test");
        const id = url.searchParams.get("player");
        if (url.pathname === "/api/read/player") return Response.json(profile(id, 71));
        if (url.pathname === "/api/rankings/level/player") return Response.json({ player: { score: 68 } });
        return Response.json({ data: { injuries: [] } });
      },
    },
  });
  const { usePlayerNotes, FollowedOwner } = load("hooks/useFollowed.js");
  let owner = "one";
  function Row(props) {
    return React.createElement(FollowedOwner, { value: owner }, React.createElement(Notes, props));
  }
  function Notes({ id, near }) {
    notes = usePlayerNotes(id, near);
    return null;
  }
  const show = (near, id = PLAYER) => render(React.createElement(Row, { id, near }));
  const evict = () => {
    for (let i = 0; i < 96; i++) cache.seed(`unrelated:${i}`, i);
    assert.equal(cache.size(), 96);
    for (const key of ALL) assert.equal(cache.peek(key), undefined);
  };
  return {
    ...load("services/resources.js"),
    manifest, requests, replies, cache, act, show, evict, unmount: () => render(null),
    get notes() { return notes; },
    at(ms) { time = ms; },
    owner(id) { owner = id; },
    event: (name) => act(() => win.dispatchEvent(new Event(name))),
    async leave() {
      await show(false);
      evict();
      requests.length = 0;
    },
  };
}

test("F14 reuse after eviction lasts thirty seconds from the answer, even across a return and focus", async (t) => {
  const p = await player(t);
  await p.show(true);
  assert.deepEqual(p.requests, ALL);
  assert.equal(p.cachedResource(GRADES).data.extra, "the complete answer");
  await p.leave();
  assert.equal(p.notes.settled, false);
  p.at(29_999);
  await p.show(true);
  assert.deepEqual(p.requests, []);
  assert.equal(p.notes.settled, true);
  assert.equal(p.notes.grades[0].grade, 71);
  assert.equal(p.notes.score, 68);
  assert.deepEqual(p.notes.injuries, []);
  assert.equal(p.cachedResource(GRADES), undefined, "a row is never a full profile for another reader");
  await p.event("focus");
  assert.deepEqual(p.requests, []);
  p.at(30_000);
  await p.event("focus");
  assert.deepEqual(p.requests, ALL);
});

test("F14 an explicit re-read or replacement wins even when both answers were evicted", async (t) => {
  const p = await player(t);
  await p.show(true);
  await p.leave();
  p.rereadResources((key) => key === SCORE);
  p.updateResource(GRADES, profile(PLAYER, 90));
  p.evict();
  await p.show(true);
  assert.deepEqual(p.requests, [GRADES, SCORE]);
  await p.act(() => p.updateResource(GRADES, profile(PLAYER, 82)));
  assert.equal(p.notes.grades[0].grade, 82);
  await p.act(() => p.rereadResources((key) => key === GRADES));
  assert.equal(p.notes.grades[0].grade, 71);
  assert.deepEqual(p.requests, [GRADES, SCORE, GRADES]);
});

test("F14 an evicted 404 and an error are tried again before the other read expires", async (t) => {
  const p = await player(t);
  p.replies.set(GRADES, () => new Response(null, { status: 404 }));
  p.replies.set(SCORE, () => new Response(null, { status: 503 }));
  await p.show(true);
  assert.deepEqual(p.notes.grades, []);
  await p.leave();
  p.at(10_000);
  p.replies.clear();
  await p.show(true);
  assert.deepEqual(p.requests, [GRADES, SCORE]);
  assert.equal(p.notes.grades[0].grade, 71);
  assert.equal(p.notes.score, 68);
  await p.leave();
  p.at(30_000);
  await p.show(true);
  assert.deepEqual(p.requests, [INJURIES]);
});

test("F14 a failed read respects the short error hold, then recovers on focus", async (t) => {
  const p = await player(t);
  p.replies.set(GRADES, () => new Response(null, { status: 503 }));
  await p.show(true);
  await p.show(false);
  p.requests.length = 0;
  p.replies.clear();
  p.at(1_999);
  await p.show(true);
  assert.deepEqual(p.requests, []);
  assert.deepEqual(p.notes.grades, []);
  p.at(2_000);
  await p.event("focus");
  assert.deepEqual(p.requests, [GRADES]);
  assert.equal(p.notes.grades[0].grade, 71);
});

test("F14 a grade, score and injury can change before the next publication", async (t) => {
  const p = await player(t);
  await p.show(true);
  await p.leave();
  const injury = { label: "Right knee" };
  p.replies.set(GRADES, () => Response.json(profile(PLAYER, 21)));
  p.replies.set(SCORE, () => Response.json({ player: { score: 76 } }));
  p.replies.set(INJURIES, () => Response.json({ data: { injuries: [injury] } }));
  p.at(145_000);
  await p.show(true);
  assert.deepEqual(p.requests, ALL);
  assert.equal(p.notes.grades[0].grade, 21);
  assert.equal(p.notes.score, 76);
  assert.deepEqual(p.notes.injuries, [injury]);
});

test("F14 a replacement publication, season or player cannot reuse the previous row's reads", async (t) => {
  const p = await player(t);
  await p.show(true);
  await p.leave();
  p.manifest.publicationVersion = "second";
  await p.show(true);
  assert.deepEqual(p.requests, ALL);
  await p.leave();
  p.manifest.defaultSeason = "2027/2028";
  await p.show(true);
  assert.deepEqual(p.requests, ALL.map((key) => key.replace("2026%2F2027", "2027%2F2028")));
  await p.leave();
  await p.show(true, "p_other");
  assert.equal(p.requests.length, 3);
  assert.ok(p.requests.every((key) => key.includes("p_other")));
});

test("F14 cancelled and failed refreshes keep the last grade without renewing its lifetime", async (t) => {
  const p = await player(t);
  await p.show(true);
  await p.leave();
  p.at(300_000);
  let interrupted;
  p.replies.set(GRADES, (signal) => new Promise((_, reject) => {
    interrupted = signal;
    signal.addEventListener("abort", () => reject(signal.reason));
  }));
  await p.show(true);
  assert.deepEqual(p.requests, [GRADES]);
  assert.equal(p.notes.grades[0].grade, 71);
  assert.equal(p.notes.settled, false);
  await p.show(false);
  assert.ok(interrupted.aborted);
  p.replies.set(GRADES, () => { throw Object.assign(new TypeError("disconnected"), { final: true }); });
  await p.show(true);
  assert.equal(p.notes.grades[0].grade, 71);
  assert.equal(p.notes.settled, true);
  p.replies.set(GRADES, () => Response.json(profile(PLAYER, 81)));
  await p.event("online");
  assert.equal(p.notes.grades[0].grade, 81);
  assert.equal(p.requests.filter((key) => key === GRADES).length, 3);
});

test("F14 if a manual replacement races a shared request, the last answer wins after eviction", async (t) => {
  const p = await player(t);
  await p.show(true);
  await p.leave();
  let finish;
  const shared = p.primeResource(GRADES, () => new Promise((resolve) => { finish = resolve; }));
  await p.act(() => p.updateResource(GRADES, profile(PLAYER, 90)));
  await p.show(true);
  assert.equal(p.notes.grades[0].grade, 90);
  await p.show(false);
  finish(profile(PLAYER, 80));
  await shared;
  assert.equal(p.cachedResource(GRADES).data.appearances[0].grade, 80);
  p.evict();
  await p.show(true);
  assert.deepEqual(p.requests, [GRADES]);
  assert.equal(p.notes.grades[0].grade, 71);
});

test("F14 a warm shared answer from the previous publication cannot renew a row after eviction", async (t) => {
  const p = await player(t);
  await p.show(true);
  p.manifest.publicationVersion = "later";
  await p.show(true);
  await p.leave();
  await p.show(true);
  assert.deepEqual(p.requests, ALL);
});

test("F14 the shared cache still owns the full five minutes while it has the answer", async (t) => {
  const p = await player(t);
  p.replies.set(GRADES, () => new Response(null, { status: 404 }));
  await p.show(true);
  await p.show(false);
  p.requests.length = 0;
  p.replies.clear();
  p.at(299_999);
  await p.show(true);
  assert.deepEqual(p.requests, []);
  assert.deepEqual(p.notes.grades, []);
  p.at(300_000);
  await p.event("focus");
  assert.deepEqual(p.requests, ALL);
  assert.equal(p.notes.grades[0].grade, 71);
});

test("F14 timestamps live with the rows that actually read something", async (t) => {
  const p = await player(t);
  await p.show(false);
  assert.deepEqual([...p.cache.observers.keys()], []);
  await p.show(true);
  await p.leave();
  assert.deepEqual([...p.cache.observers.keys()], ALL);
  await p.unmount();
  assert.deepEqual([...p.cache.observers.keys()], []);
  await p.show(true);
  assert.deepEqual(p.requests, ALL);
});

test("F14 an older seed cannot borrow the time of an unseen replacement", async (t) => {
  const p = await player(t);
  await p.show(true);
  await p.leave();
  p.at(5_000);
  p.updateResource(GRADES, profile(PLAYER, 90));
  await p.show(false);
  p.evict();
  p.seedBootstrapResources({ createdAt: 1, resources: { [GRADES]: profile(PLAYER, 77) } });
  await p.show(true);
  assert.equal(p.notes.grades[0].grade, 77);
  await p.leave();
  p.at(30_001);
  await p.show(true);
  assert.deepEqual(p.requests, ALL);
  assert.equal(p.notes.grades[0].grade, 71);
});

test("F14 changing accounts retires evicted answers even after returning to the first account", async (t) => {
  const p = await player(t);
  await p.show(true);
  await p.leave();
  p.owner("two");
  await p.show(false);
  assert.equal(p.notes.grades[0].grade, 71, "the same public grade stays on display");
  assert.deepEqual([...p.cache.observers.keys()], []);
  p.owner("one");
  await p.show(true);
  assert.deepEqual(p.requests, ALL);
  await p.leave();
  p.owner("two");
  await p.show(true);
  assert.deepEqual(p.requests, ALL);
});

test("F14 switching accounts keeps the public cache but cannot inherit the first account's timestamp", async (t) => {
  const p = await player(t);
  await p.show(true);
  p.requests.length = 0;
  p.owner("two");
  await p.show(true);
  assert.deepEqual(p.requests, []);
  assert.equal(p.notes.grades[0].grade, 71);
  await p.leave();
  await p.show(true);
  assert.deepEqual(p.requests, ALL);
});

for (const evicted of [false, true]) {
  test(`F14 a clock correction expires a ${evicted ? "row-only" : "shared"} answer`, async (t) => {
    const p = await player(t);
    await p.show(true);
    assert.equal(p.notes.grades[0].grade, 71);
    if (evicted) await p.leave();
    p.requests.length = 0;
    p.replies.set(GRADES, () => Response.json(profile(PLAYER, 21)));
    p.replies.set(SCORE, () => Response.json({ player: { score: 76 } }));
    p.at(-1);
    if (evicted) await p.show(true);
    else await p.event("focus");
    assert.deepEqual(p.requests, ALL);
    assert.equal(p.notes.grades[0].grade, 21);
    assert.equal(p.notes.score, 76);
    await p.event("focus");
    assert.deepEqual(p.requests, ALL, "the new answers are fresh on the corrected clock");
  });
}

test("F14 winding the clock back cannot prolong a failed read's short hold", async (t) => {
  const p = await player(t);
  p.replies.set(GRADES, () => new Response(null, { status: 503 }));
  await p.show(true);
  p.requests.length = 0;
  p.at(-3_600_000);
  await p.event("focus");
  assert.deepEqual(p.requests, ALL);
  p.replies.clear();
  p.at(-3_598_001);
  await p.event("focus");
  assert.deepEqual(p.requests, ALL, "a repeated failure still gets the normal short hold");
  p.at(-3_598_000);
  await p.event("focus");
  assert.equal(p.notes.grades[0].grade, 71);
  assert.deepEqual(p.requests, [...ALL, GRADES]);
});
