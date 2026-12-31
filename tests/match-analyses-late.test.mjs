// A match just ended, its advanced figures not there yet: a plan that opens them says so instead of hiding the topics
// (docs/FAILURE_MODES_MISSING_DATA.md: asked again 2, then 12 hours after the match).
import test from "node:test";
import assert from "node:assert/strict";
import { React, compile, renderToStaticMarkup } from "./support/render-component.mjs";
import * as lens from "../dashboard/frontend/src/services/match-lens.js";
import * as tabs from "../dashboard/frontend/src/services/match-tabs.js";

const NOW = Date.parse("2026-12-28T22:00:00Z");
const ended = (hours, more = {}) => ({ id: "m_aaaaaa", status: "finished", timeUtc: new Date(NOW - hours * 3600e3).toISOString(), home: { id: "a" }, away: { id: "b" }, ...more });

test("LA-1 the figures of a match are awaited while they are still asked for", () => {
  assert.equal(tabs.figuresAwaited(ended(2), NOW), true);
  assert.equal(tabs.figuresAwaited(ended(15), NOW), true);
  assert.equal(tabs.figuresAwaited(ended(17), NOW), false);
  assert.equal(tabs.figuresAwaited(ended(1, { status: "in_play" }), NOW), false);
  assert.equal(tabs.figuresAwaited(ended(2, { timeUtc: null }), NOW), false);
  assert.equal(tabs.figuresAwaited({ ...ended(2), timeUtc: null, time_utc: ended(2).timeUtc }, NOW), true);
});

async function analysis(match, { access = "open", teams = null, error, loading = false } = {}) {
  let result;
  const { default: useMatchAnalysis } = await compile("hooks/useMatchAnalysis.js", {
    "./useAccess.js": { useAccess: () => access },
    "./useMatchSection.js": { __esModule: true, default: () => ({ loading: false, data: null, read: { value: null } }) },
    "./useMatchTeams.js": { __esModule: true, default: () => ({ loading, data: teams && { teams }, read: { value: loading ? undefined : null, error } }) },
    "../services/match-lens.js": lens,
    "../services/match-summary.js": { replayShots: () => null, sharedActivity: () => null },
    "../services/plan-access.js": { paywallMode: () => "on" },
    "../services/match-tabs.js": { ...tabs, teamStatsByPeriod: () => ({}), styleGroups: () => null, figuresAwaited: (m) => tabs.figuresAwaited(m, NOW) },
  });
  renderToStaticMarkup(React.createElement(() => { result = useMatchAnalysis(match, { rows: [] }); return null; }));
  return [Boolean(result.sold), Boolean(result.awaited), Boolean(result.lacking)];
}

test("LA-2 the topics stay, with the reason, for a plan that opens them", async () => {
  assert.deepEqual(await analysis(ended(3)), [true, true, false]);
  assert.deepEqual(await analysis(ended(3), { loading: true }), [false, false, false]);
  assert.deepEqual(await analysis(ended(3), { error: "HTTP_500" }), [true, false, false]);
  assert.deepEqual(await analysis(ended(3), { teams: [{ team: { id: "a" } }] }), [true, false, false]);
});

test("LA-3 without the plan nothing is announced", async () => {
  assert.deepEqual(await analysis(ended(3), { access: "locked" }), [false, false, false]);
});

test("LA-4 once nobody asks for them any more, the match says that they are not available, with or without a plan", async () => {
  for (const access of ["open", "locked"]) {
    assert.deepEqual(await analysis(ended(40), { access }), [false, false, true]);
    assert.deepEqual((await analysis(ended(40), { access, teams: [{ team: { id: "a" } }] }))[2], false);
    assert.deepEqual((await analysis(ended(40), { access, loading: true }))[2], false, "not answered yet");
    assert.deepEqual((await analysis(ended(40), { access, error: "HTTP_500" }))[2], false, "a failed read proves nothing");
    assert.deepEqual((await analysis(ended(40, { status: "canceled" }), { access }))[2], false);
  }
  assert.deepEqual((await analysis(ended(40), { access: "pending" }))[2], false, "the plan is not known yet");
});

import { openPage } from "./support/drive-component.mjs";

test("LA-5 the late notice ends on an open page and stays off before kickoff", async (t) => {
  const page = openPage(t);
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: NOW });
  const { default: useAnalysis } = await compile("hooks/useMatchAnalysis.js", {
    "./useAccess.js": { useAccess: () => "open" },
    "./useMatchSection.js": { __esModule: true, default: () => ({ loading: false, data: null, read: { value: null } }) },
    "./useMatchTeams.js": { __esModule: true, default: () => ({ loading: false, data: null, read: { value: null } }) },
    "../services/match-lens.js": lens,
    "../services/match-summary.js": { replayShots: () => null, sharedActivity: () => null },
    "../services/plan-access.js": { paywallMode: () => "on" },
    "../services/match-tabs.js": tabs,
  });
  const shown = await page.mount(({ match }) => {
    const { awaited, lacking } = useAnalysis(match, { rows: [] });
    return React.createElement("span", null, awaited ? "waiting" : lacking ? "absent" : "unknown");
  }, { match: ended(15) });
  assert.match(shown.html(), /waiting/);
  await React.act(async () => t.mock.timers.tick(3600e3));
  assert.match(shown.html(), /absent/);
  await shown.render({ match: ended(-2) });
  assert.doesNotMatch(shown.html(), /waiting/);
});

test("LA-6 an old empty match explains missing figures even if it has no other analyses", async () => {
  const { tree } = await import("./support/render-tree.mjs");
  const { defaultI18nStub } = await import("./support/render-component.mjs");
  const read = { loading: false, data: null, read: { value: null } };
  const blank = () => read;
  const { default: Analyses } = tree({
    react: { ...React, useState: (first) => React.useState(first ?? "") },
    "hooks/FootballContext.jsx": { useFootballData: () => ({}) },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/useAccess.js": { useAccess: () => "locked" },
    "hooks/useMatchSection.js": { __esModule: true, default: blank },
    "hooks/useMatchPlayerStats.js": { __esModule: true, default: blank },
    "services/resources.js": { useResource: blank },
    "services/plan-access.js": { ...await import("../dashboard/frontend/src/services/plan-access.js"), paywallMode: () => "on" },
    "components/MatchPhases.jsx": { useEventWindows: blank },
    "next/navigation": { useSearchParams: () => new URLSearchParams() },
  })("components/MatchAnalyses.jsx");
  const match = ended(40, { timeUtc: "2020-03-05T13:00:00Z" });
  const html = renderToStaticMarkup(React.createElement(Analyses, { match, review: { rows: [], match, goals: [] } }));
  assert.match(html, /avancées|figuresAbsent/);
});

test("shortening the time range restarts a no-shot replay whose last pass disappeared", async (t) => {
  const { openPage } = await import("./support/drive-component.mjs");
  const { tree } = await import("./support/render-tree.mjs");
  const { defaultI18nStub } = await import("./support/render-component.mjs");
  const page = openPage(t);
  const match = ended(40, { home: { id: "a", name: "Home" }, away: { id: "b", name: "Away" } });
  const step = { kind: "pass", name: "Lee", side: "home", period: 1, chain: 1, x: 87, y: 45, ex: 90, ey: 50, complete: true };
  const actions = [{ ...step, seq: 0, at: 476 }, { ...step, seq: 1, at: 481 }];
  const data = { actions, markers: [], finishes: [] };
  const load = tree({
    "next/navigation": { useSearchParams: () => new URLSearchParams("layer=noShot&period=custom&lo=0&hi=9") },
    "hooks/FootballContext.jsx": { useFootballData: () => ({}) },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/useMatchAnalysis.js": {
      __esModule: true, topics: { sequences: "sequences" }, RESERVED: {}, TOPIC_ART: {},
      default: () => ({ pending: {}, available: {}, reads: {}, contributors: [] }),
    },
    "hooks/useMatchSection.js": () => ({ data: null }),
    "services/resources.js": { useResource: () => ({}) },
    "components/MatchPhases.jsx": { useEventWindows: () => ({ data, read: {} }) },
  });
  const { NoShot } = load("components/MatchLens.jsx");
  const head = await page.mount(load("components/MatchAnalyses.jsx").default, { match, review: { rows: [], match, goals: [] } });
  const replay = () => head.find((node) => node.type === NoShot);
  const before = replay();
  await head.fire((node) => node.props.onRange, "onRange", { mode: "custom", lo: 0, hi: 8 });
  const after = replay();
  for (const [node, count] of [[before, 2], [after, 1]]) {
    const [attack] = node.props.view.attacks;
    assert.equal(attack.dangerous, true);
    assert.equal(attack.start.seq, 0);
    assert.equal(attack.steps.length, count);
  }
  assert.notEqual(after.key, before.key, "the replay starts at the last remaining step");
});

test("the pass topic opens with only actions and draws actual attempts, even without any shots", async () => {
  const { tree } = await import("./support/render-tree.mjs");
  const { defaultI18nStub } = await import("./support/render-component.mjs");
  const blank = () => ({ loading: false, data: null, read: { value: null } });
  const step = {kind:"pass",name:"Lee",player:"p_a",side:"home",period:1,chain:1,seq:0,x:20,y:45,ex:40,ey:50,at:1,complete:true};
  let asked=false;
  let starter;
  const pack = { actions:[step,{...step,seq:1,x:40,y:50,ex:80,at:5,complete:false,player:"p_b"}], markers:[] };
  const { default: Analyses } = tree({
    react: { ...React, useState: (first) => React.useState(first === null ? "" : first) },
    "hooks/FootballContext.jsx": { useFootballData: () => ({}) },
    "i18n/I18nProvider.jsx": { ...defaultI18nStub, useI18n: () => ({ td:k=>k,t:k=>k,locale:"fr" }) },
    "hooks/useAccess.js": { useAccess: () => "open" },
    "hooks/useMatchSection.js": { __esModule: true, default: (_,section,on) => {
      if(section==="advanced/network" && starter) return {...blank(),data:{networks:[starter]}};
      if(section==="advanced/actions" && on){asked=true;return {...blank(),data:pack};}
      return blank();
    }},
    "hooks/useMatchPlayerStats.js": { __esModule: true, default: blank },
    "services/resources.js": { useResource: blank },
    "services/plan-access.js": { ...await import("../dashboard/frontend/src/services/plan-access.js"), paywallMode: () => "on" },
    "next/navigation": { useSearchParams: () => new URLSearchParams("topic=passes") },
  })("components/MatchAnalyses.jsx");
  const match = ended(40, { home:{id:"a",name:"Lyon"}, away:{id:"b",name:"Nancy"}, timeUtc:"2020-03-05T13:00:00Z" });
  const html = renderToStaticMarkup(React.createElement(Analyses, { match, review:{rows:[],match,goals:[]} }));
  assert.ok(asked);
  assert.match(html,/data-current-topic="passes"/);
  assert.match(html,/match.network.estimated/);
  assert.match(html,/match.network.traces/);
  assert.doesNotMatch(html,/NaN/);
  starter = {team:{id:"b"},nodes:[],edges:[]};
  const mixed = renderToStaticMarkup(React.createElement(Analyses, { match, review:{rows:[],match,goals:[]} }));
  assert.match(mixed,/match.networkUntilSub/);
  assert.match(mixed,/match.vx.full/);
  assert.doesNotMatch(mixed,/match.network.estimated/,"first-substitution screen must never show the opposing full-match estimate");
});

test("a pass-only match advertises the topic to a locked viewer without reading actions", async () => {
  const calls = [];
  let result;
  const { default: useAnalysis } = await compile("hooks/useMatchAnalysis.js", {
    "./useAccess.js": {useAccess:()=>"locked"},
    "./useMatchSection.js": {__esModule:true,default:(_,key,on)=>{
      if(on) calls.push(key);
      return {data:null,read:{value:null},loading:false};
    }},
    "./useMatchTeams.js": {__esModule:true,default:()=>({data:null,read:{value:null},loading:false})},
    "../services/match-lens.js": lens,
    "../services/match-summary.js": {replayShots:()=>null,sharedActivity:()=>null},
    "../services/plan-access.js": {paywallMode:()=>"on"},
    "../services/match-tabs.js": {...tabs, teamStatsByPeriod:()=>({}),styleGroups:()=>null},
  });
  const match=ended(36,{coverage:{passes:true}});
  renderToStaticMarkup(React.createElement(()=>{result=useAnalysis(match,{rows:[]});return null;}));
  assert.equal(result.available.passes,true);
  assert.equal(result.available.pressing,false);
  assert.equal(result.locked,true);
  assert.deepEqual(calls,[]);
});
