import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { defaultI18nStub, React } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { openPage } from "./support/drive-component.mjs";

const source = (path) =>
  readFileSync(
    new URL(`../dashboard/frontend/src/${path}`, import.meta.url),
    "utf8",
  );

// Safari throws past 100 address changes in 10 seconds: one drag of « Intervalle » took the match page down.
test("LK-4 moving the interval of an analysis writes the address once the hand has stopped", async (t) => {
  const page = openPage(t);
  const match = {
    id: "m_aaaaaa",
    status: "finished",
    home: { id: "a" },
    away: { id: "b" },
  };
  let writes = 0;
  page.window.location.search = "?period=first&layer=inPlay";
  page.window.history.replaceState = (_, __, url) => {
    writes++;
    page.window.location.href = url.href;
  };
  const load = tree({
    "next/navigation": {
      useSearchParams: () => page.window.location.searchParams,
    },
    "hooks/FootballContext.jsx": { useFootballData: () => ({}) },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/useMatchAnalysis.js": {
      __esModule: true,
      topics: { threat: "threat" },
      RESERVED: {},
      TOPIC_ART: {},
      default: () => ({
        pending: {},
        available: {},
        reads: {},
        contributors: [],
      }),
    },
    "hooks/useMatchSection.js": () => ({ data: null }),
    "services/resources.js": { useResource: () => ({}) },
    "components/MatchPhases.jsx": {
      useEventWindows: () => ({
        data: {
          actions: [],
          markers: [],
          finishes: [],
          surface: Array(96).fill(0),
        },
        read: {},
      }),
    },
  });
  const props = { match, review: { rows: [], match, goals: [] } };
  const panel = await page.mount(
    load("components/MatchAnalyses.jsx").default,
    props,
  );
  const selected = () => panel.find((e) => e.props.onRange).props.range.mode;
  const ask = (range) => panel.fire((e) => e.props.onRange, "onRange", range);
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const wait = (ms) => React.act(() => t.mock.timers.tick(ms));
  const navigate = async () => {
    page.window.location.search = "?period=first&layer=inPlay";
    await React.act(() => page.window.emit("popstate"));
    await panel.render(props);
  };
  assert.equal(selected(), "first");
  const slider = (e) => e.props.onRange && !e.props.onLayer;
  await panel.fire(slider, "onRange", { lo: 1, hi: 15 });
  await wait(300);
  await panel.fire(slider, "onRange", { lo: 5, hi: 15 });
  await wait(300);
  assert.deepEqual(panel.find(slider).props.range, {
    mode: "custom",
    lo: 5,
    hi: 15,
  });
  assert.equal(writes, 0);
  await wait(100);
  assert.equal(writes, 1);
  assert.equal(
    page.window.location.search,
    "?period=custom&layer=inPlay&lo=5&hi=15",
  );
  await navigate();
  await ask({ mode: "second" });
  await wait(399);
  assert.equal(selected(), "second");
  assert.equal(page.window.location.searchParams.get("period"), "first");
  await wait(1);
  assert.equal(page.window.location.searchParams.get("period"), "second");
  assert.equal(writes, 2);
  await navigate();
  assert.equal(selected(), "first");
  await ask({ mode: "custom", lo: 5, hi: 15 });
  await navigate();
  await wait(400);
  assert.equal(selected(), "first");
  assert.equal(page.window.location.search, "?period=first&layer=inPlay");
  assert.equal(writes, 2);
});

test("both handles of the interval show: the upper slider has no box of its own", () => {
  const rule = source("match-analysis.css").match(
    /^\.vx-range input\[type="range"\]:is\(\*, :focus-visible\) \{([^}]*)\}/m,
  )?.[1];
  assert.match(rule ?? "", /background: transparent/);
  assert.match(rule ?? "", /border: 0/);
});
