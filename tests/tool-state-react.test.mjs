// A tool opened by a link of the site (docs/FAILURE_MODES_TOOLS.md, LK-1 and LK-2), on a real React root. Next draws
// the new page first and writes its address in an insertion effect of the same commit: the tool's first render still
// reads the address of the page just left. Found on 24 December 2026: a second club's style map showed the default
// club, then took the club's name out of the address.
import assert from "node:assert/strict";
import test from "node:test";
import { compile, React } from "./support/render-component.mjs";
import { openPage } from "./support/drive-component.mjs";
import { tree } from "./support/render-tree.mjs";
import * as toolState from "../dashboard/frontend/src/services/tool-state.js";
import { EUROPE_FOCUS } from "../dashboard/shared/competition-scope.js";

const h = React.createElement;
const SHAPE = { equipe: "", minute: [60, 0, 90] };

function open(t, address) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const page = openPage(t);
  const go = (to) => { page.window.location = new URL(to, "https://site.example"); };
  go(address);
  page.window.history.replaceState = (_state, _title, to) => go(to);
  return {
    ...page, go,
    here: () => page.window.location.pathname + page.window.location.search,
    wait: () => React.act(() => t.mock.timers.tick(400)),
  };
}

async function site(t, address) {
  const page = open(t, address);
  const { default: useToolState } = await compile("hooks/useToolState.js", { "../services/tool-state.js": toolState });
  const render = page.place();
  let tool;
  const Tool = () => ((tool = useToolState(SHAPE)), null);
  // As next/dist/client/components/app-router.js, HistoryUpdater.
  const Router = ({ to, children }) => {
    React.useInsertionEffect(() => page.go(to), [to]);
    return children;
  };
  const visit = (to) => render(h(Router, { to }, to.startsWith("/analyses") ? h(Tool) : null));
  return { ...page, visit, state: () => tool[0], patch: (change) => React.act(() => tool[1](change)) };
}

test("LK-1 LK-2 opened from a second club, the map is that club's and its address keeps it", async (t) => {
  const { visit, state, here, wait } = await site(t, "/clubs/fiorentina");
  await visit("/clubs/fiorentina");
  await visit("/analyses?outil=carte&equipe=t_fiorentina");
  assert.equal(state().equipe, "t_fiorentina");
  await visit("/clubs/milan");
  await visit("/analyses?outil=carte&equipe=t_milan");
  assert.equal(state().equipe, "t_milan");
  await wait();
  assert.equal(here(), "/analyses?outil=carte&equipe=t_milan");
});

test("LK-1 the settings of the page just left are not taken for the tool's", async (t) => {
  const { visit, state, here, wait } = await site(t, "/clubs/milan?minute=75");
  await visit("/clubs/milan?minute=75");
  await visit("/analyses?outil=banc");
  assert.deepEqual(state(), { equipe: "", minute: 60 });
  await wait();
  assert.equal(here(), "/analyses?outil=banc");
});

test("LK-2 a choice made on the tool is still written once the hand has stopped", async (t) => {
  const { visit, state, here, wait, patch } = await site(t, "/");
  await visit("/analyses?outil=carte&equipe=t_milan");
  await patch({ equipe: "t_inter", minute: 30 });
  assert.equal(here(), "/analyses?outil=carte&equipe=t_milan");
  await wait();
  assert.equal(here(), "/analyses?outil=carte&equipe=t_inter&minute=30");
  assert.deepEqual(state(), { equipe: "t_inter", minute: 30 });
});

const sample = [
  { id: "m1", date: "2025-08-03", result: 0, goals: [1, 0], chances: [0.94, 0.03, 0.03] },
  { id: "m2", date: "2026-09-10", result: 1, goals: [0, 0], chances: [0.5, 0.3, 0.2] },
].map((game, i) => ({ ...game, league: EUROPE_FOCUS[i].id, home: "h", away: "a" }));

async function accuracy(t, query, resource = { value: { list: sample } }) {
  const page = open(t, "/matchs?tab=record" + query);
  const { default: Record } = tree({
    "i18n/tools.js": { useTools: () => ({ tl: key => key }) },
    "i18n/I18nProvider.jsx": { useI18n: () => ({ t: key => key }) },
    "i18n/details-client.js": { formatDayMonthIso: String },
    "hooks/FootballContext.jsx": { useFootballData: () => ({ href: String }) },
    "services/resources.js": { useResource: () => resource },
    "components/HomeCommon.jsx": { clubLabel: String },
    "components/ToolView.jsx": () => null,
    "components/SelectPill.jsx": "select",
    "components/UI.jsx": { Empty: "aside", Skeleton: "progress", Segments: "nav" },
    "components/SeasonTip.jsx": () => null,
  })("components/tools/ForecastRecord.jsx");
  const tool = await page.mount(Record().props.children.type);
  return { ...page, ...tool };
}

test("unknown accuracy filters open the full record and leave the link usable", async t => {
  const tool = await accuracy(t, "&ligue=missing&saison=other");
  assert.equal(tool.find(el => el.props.label === "home.seasonLabel")?.props.value, "all");
  assert.equal(tool.find(el => el.props.label === "nav.competitions")?.props.value, "all");
  await tool.wait();
  assert.equal(tool.here(), "/matchs?tab=record");
});

test("an empty selection keeps the controls once accuracy data has loaded", async t => {
  const read = { loading: true };
  const tool = await accuracy(t, "&saison=now&ligue=" + EUROPE_FOCUS[0].id, read);
  assert.ok(tool.has(el => el.props.label === "ui.loading"));
  Object.assign(read, { loading: false, value: { list: sample } });
  await tool.render({});
  assert.ok(tool.has(el => el.props.children === "ui.noData"));
  await tool.fire(el => el.props.label === "home.seasonLabel", "onChange", "all");
  assert.ok(tool.has(el => el.props.bands));
});

test("the calibration legend distinguishes single intervals from the overall result", async t => {
  const tool = await accuracy(t, "");
  const caption = () => tool.find(el => el.props.className === "an-card").props.children;
  assert.match(String(caption()), /record\.intervals/);
  assert.match(String(caption()), /record\.(true|off)/);
});
