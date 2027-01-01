import test from "node:test";
import assert from "node:assert/strict";
import { openPage } from "./support/drive-component.mjs";
import { defaultI18nStub, React } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const props = { competition: "l_100001", season: "2026/2027" };
const index = {
  latest: "r8",
  rounds: ["7", "8"].map((label) => ({
    key: "r" + label,
    label,
    status: "closed",
  })),
};
const body = {
  round: index.rounds.at(-1),
  raceTotal: 75,
  race: Array.from({ length: 10 }, (_, i) => ({
    rank: i + 1,
    playerId: "p" + i,
    name: "Player " + i,
    grade: 63,
    team: "A",
    matches: 4,
    minutes: 360,
  })),
};
const stub = {
  "next/link": () => null,
  "components/UI.jsx": {
    Card: ({ children }) => children,
    Grade: () => null,
    Pager: () => null,
    Empty: () => null,
    Media: () => null,
  },
  "components/HomeCommon.jsx": { clubLabel: String },
  "components/SelectPill.jsx": () => null,
  "components/Icon.jsx": () => null,
  "hooks/FootballContext.jsx": { useFootballData: () => ({ href: () => "/" }) },
  "i18n/I18nProvider.jsx": defaultI18nStub,
};

test("a direct race visit waits for the round index, then loads each chosen race once", async (t) => {
  let rounds = { loading: true };
  const requests = [],
    cache = new Map();
  const load = tree({
    ...stub,
    "services/resources.js": {
      useResource: (key, read, enabled) => {
        if (!enabled) return {};
        if (key.startsWith("league-rounds:")) return rounds;
        if (!cache.has(key)) cache.set(key, read());
        return rounds.loading ? { loading: true } : { value: body };
      },
      json: async (url) => {
        requests.push(url);
        return body;
      },
    },
  });
  const race = load("components/LeagueRace.jsx").default;
  const view = await openPage(t).mount(race, props);
  assert.ok(view.has((e) => e.props.className === "round-skeleton"));
  rounds = { value: index };
  await view.render(props);
  await view.render(props);
  await view.fire((e) => e.type.name === "RoundSelect", "onChange", "r7");
  assert.deepEqual(
    requests.map((url) => {
      const args = new URL(url, "https://site.test").searchParams;
      return [args.get("round"), args.get("race")];
    }),
    [
      ["r8", "all"],
      ["r7", "all"],
    ],
  );
});

test("race rows return after a smaller card or the stacked layout", async (t) => {
  let measure,
    visible = () => body.race.length;
  const style = { position: "absolute", rowGap: "12px" };
  const list = {
    get childElementCount() {
      return visible();
    },
    querySelector: () => ({ getBoundingClientRect: () => ({ height: 40 }) }),
  };
  const box = { firstElementChild: list, clientHeight: 330 };
  const previous = {
    ResizeObserver: globalThis.ResizeObserver,
    getComputedStyle: globalThis.getComputedStyle,
  };
  t.after(() => Object.assign(globalThis, previous));
  globalThis.getComputedStyle = () => style;
  globalThis.ResizeObserver = class {
    constructor(callback) {
      measure = callback;
    }
    observe(element) {
      assert.equal(element, box);
    }
    disconnect() {}
  };
  const load = tree({
    ...stub,
    react: { ...React, useRef: () => React.useRef(box) },
    "services/resources.js": {
      useResource: (key) => ({
        value: key.startsWith("league-rounds:") ? index : body,
      }),
    },
  });
  const view = await openPage(t).mount(
    load("components/LeagueRoundCards.jsx").default,
    props,
  );
  visible = () => view.find((e) => e.type === "ol").props.children.length;
  assert.equal(visible(), 6);
  for (const [height, position, count] of [
    [180, "absolute", 3],
    [330, "absolute", 6],
    [330, "static", 5],
    [456, "absolute", 9],
    [1000, "absolute", 10],
  ]) {
    style.position = position;
    box.clientHeight = height;
    await React.act(measure);
    assert.equal(visible(), count);
  }
});
