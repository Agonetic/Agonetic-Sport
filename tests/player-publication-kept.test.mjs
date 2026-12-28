// docs/audits/2026-12-27/FAILURE_MODES_PLAYER_KEPT.md, by the same numbers: the blocks of a player's page and of a
// competition's across the publications that come while the page is open.
import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate } from "node:timers/promises";
import { React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const h = React.createElement;

/** One block of a page: `now` is what the API answers and what the page asks; `seen`, each state it was drawn with. */
async function block(t, first) {
  const load = tree();
  const resources = load("services/resources.js");
  const { holdExplicitPublication } = load("services/publication-change.js");
  const now = { player: "p_aaaaaa", publication: "1001", figure: 3, fails: false, wait: null, enabled: true, ...first };
  const seen = [],
    asked = [];
  function Block() {
    const { player, publication, enabled, options } = now;
    const read = resources.useResource(
      `history:${player}:${publication}:all`,
      async () => {
        asked.push(publication);
        const { figure, fails, wait } = now;
        await (wait || setImmediate());
        if (fails) throw new Error("no line");
        return { figure };
      },
      enabled,
      { publication, ...options },
    );
    seen.push(read.loading ? "grey" : read.error ? "error" : (read.value?.figure ?? "none"));
    Block.read = read;
    return null;
  }
  const page = await mount(t);
  const draw = async (change) => {
    Object.assign(now, change);
    seen.length = asked.length = 0;
    await page.render(h(Block));
    for (let i = 0; i < 8; i++) await page.act(() => setImmediate());
    return [...new Set(seen)];
  };
  await draw();
  return { now, seen, asked, draw, act: page.act, read: () => Block.read, hold: holdExplicitPublication };
}

test("P1: a publication that changes nothing: nothing goes grey, the API is asked once", async (t) => {
  const { asked, draw } = await block(t);
  for (const publication of ["1002", "1003", "1004"]) {
    assert.deepEqual(await draw({ publication }), [3]);
    assert.deepEqual(asked, [publication]);
  }
});

test("P2: a publication that changes the block: the old figure stays until the new one, which is shown", async (t) => {
  const { draw } = await block(t);
  assert.deepEqual(await draw({ publication: "1002", figure: 4 }), [3, 4]);
});

test("P3: another player starts from nothing", async (t) => {
  const { draw } = await block(t);
  assert.deepEqual(await draw({ player: "p_bbbbbb", figure: 9 }), ["grey", 9]);
  assert.deepEqual(await draw({ player: "p_cccccc", publication: "1002", figure: 7 }), ["grey", 7]);
});

test("P4: a second publication while the first is read: the figure on screen stays, then the last one's", async (t) => {
  const { draw, seen, act } = await block(t);
  let answer;
  const wait = new Promise((resolve) => (answer = resolve));
  assert.deepEqual(await draw({ publication: "1002", figure: 4, wait }), [3]);
  assert.deepEqual(await draw({ publication: "1003", figure: 5, wait }), [3]);
  answer();
  for (let i = 0; i < 8; i++) await act(() => setImmediate());
  assert.equal(seen.at(-1), 5);
  assert.ok(!seen.includes("grey") && !seen.includes(4), String(seen));
});

test("P5: the newer publication cannot be read: the figure stays, asked again each minute", async (t) => {
  const { now, asked, seen, draw, act, read } = await block(t);
  t.mock.timers.enable({ apis: ["setTimeout"] });
  assert.deepEqual(await draw({ publication: "1002", figure: 4, fails: true }), [3]);
  assert.equal(read().refreshError, "no line");
  for (const fails of [true, false]) {
    now.fails = fails;
    asked.length = 0;
    await act(() => t.mock.timers.tick(59_000));
    assert.deepEqual(asked, []);
    await act(() => t.mock.timers.tick(1_000));
    for (let i = 0; i < 8; i++) await act(() => setImmediate());
    assert.deepEqual(asked, ["1002"]);
    assert.equal(seen.at(-1), fails ? 3 : 4);
  }
});

test("P6: with nothing on screen, a failure is said as before", async (t) => {
  const { seen } = await block(t, { fails: true });
  assert.equal(seen.at(-1), "error");
});

test("P7: a publication the link asks for shows its own figure or none", async (t) => {
  const { draw, hold } = await block(t);
  const release = hold("900");
  assert.deepEqual(await draw({ publication: "900", figure: 8 }), ["grey", 8]);
  release();
});

test("P8: a block off the screen asks nothing, and keeps what it showed if told so", async (t) => {
  const { asked, draw } = await block(t, { options: { whileOff: true } });
  assert.deepEqual(await draw({ publication: "1002", figure: 4, enabled: false }), [3]);
  assert.deepEqual(asked, []);
  assert.deepEqual(await draw({ enabled: true }), [3, 4]);
  assert.deepEqual(await draw({ publication: "1003", enabled: false, options: {} }), ["grey"]);
});

test("P9: a read that names no publication is as before", async (t) => {
  const { draw } = await block(t, { options: { publication: "" } });
  assert.deepEqual(await draw({ publication: "1002" }), ["grey", 3]);
});

test("P1, P3: the club's calendar on a player's page (useActorRead) stays through a publication, not for another club", async (t) => {
  const seen = [];
  const actor = tree({
    "services/compact-reads.js": {
      compactQuery: (params) => JSON.stringify(params),
      compactGeneration: () => "",
      readCompactPages: async (_kind, params) => (await setImmediate(), params),
      mergeActorPages: ({ team }) => ({ meta: {}, team }),
    },
  })("hooks/useActorRead.js").default;
  function Calendar({ team, generation }) {
    const read = actor({}, "club", { team, season: "2026/2027", generation });
    seen.push(read.value?.team ?? "grey");
    return null;
  }
  const page = await mount(t);
  const draw = async (props) => {
    seen.length = 0;
    await page.render(h(Calendar, props));
    for (let i = 0; i < 8; i++) await page.act(() => setImmediate());
    return [...new Set(seen)];
  };
  assert.deepEqual(await draw({ team: "t_aaaaaa", generation: "1001" }), ["grey", "t_aaaaaa"]);
  assert.deepEqual(await draw({ team: "t_aaaaaa", generation: "1002" }), ["t_aaaaaa"]);
  assert.deepEqual(await draw({ team: "t_bbbbbb", generation: "1003" }), ["grey", "t_bbbbbb"]);
});
