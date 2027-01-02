import test from "node:test";
import assert from "node:assert/strict";
import { React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { openPage, lateReads } from "./support/drive-component.mjs";
import { rulesetForProvider, scoreFantasyPlayer } from "../dashboard/frontend/src/services/fantasy-scoring.js";
import pt from "../dashboard/frontend/src/i18n/messages-extra/pt.js";

const player = { playerId: "p_217YMB", externalId: "8", name: "Kevin De Bruyne", nextFixtures: [] };
const rivals = lateReads();
const load = tree({
  "next/link": ({ children }) => children,
  "services/fantasy-client.js": { fetchFantasyRival: rivals.read },
});
const render = (Component, props) => renderToStaticMarkup(React.createElement(Component, props));
const props = { ruleset: rulesetForProvider("fpl"), href: String, t: String };
const pane = name => load("components/fantasy/Fantasy" + name + ".jsx").default;

function checkPortraits(html, sizes) {
  const fallbacks = [...html.matchAll(/<span class="([^"]*)"[^>]*data-media-kind="(\w+)"[^>]*data-media-state="fallback"><span[^>]*>([^<]*)<\/span>/g)];
  assert.deepEqual(fallbacks.map(([, classes, kind, initials]) => [
    classes.split(" ").filter(word => word === "face" || word.startsWith("fc-av")).join(" "),
    kind, initials,
  ]), sizes.map(size => [size, "player", "KD"]));
}

test("an analysis portrait uses the player's initials while the crest keeps a club's initials", () => {
  const { Face, Crest } = load("components/analysis-kit.jsx");
  assert.match(render(Crest, { team: player }), /data-media-kind="club"[^>]*>.*>KB</);
  checkPortraits(render(Face, player), ["face"]);
});

test("the live lineup shows a player's initials when the matched portrait is absent", () => {
  checkPortraits(render(pane("LivePane"), { ...props, liveData: { players: [player] } }), ["fc-av"]);
});

test("the planner keeps separate captain, team and differential portrait sizes", () => {
  const planner = { captainPicks: [player], benchOrder: [], rows: [player], differentials: [player], starterFlags: [] };
  checkPortraits(render(pane("PlannerPane"), { ...props, planner }), ["fc-av fc-av--lg", "fc-av", "fc-av"]);
});

test("the upgrade shows portraits for both outgoing and suggested players", () => {
  checkPortraits(render(pane("UpgradeDrawer"), { ...props, outgoing: player, upgrades: [{ ...player, playerId: "p_2" }] }), ["fc-av", "fc-av"]);
});

test("a rival squad uses player initials in the differences list", async t => {
  const squad = { players: [], standings: [{ teamName: "Rival", teamId: "9", rank: 1 }] };
  const provider = { id: "fpl", engine: "pulselive", syncMode: "live_api" };
  const page = await openPage(t).mount(pane("LeaguePane"), { ...props, provider, squad });
  await page.fire(el => el.type === "tr" && el.props.onClick);
  await rivals.answer(0, { ok: true, players: [player] });
  checkPortraits(page.html(), ["fc-av"]);
});

test("the Portuguese Cartola estimate includes the on-target bonus even when the shot goes in", () => {
  const rules = rulesetForProvider("cartola");
  assert.ok(rules.criteriaKeys.includes("carFD"));
  const score = (goals, shots) => scoreFantasyPlayer("cartola", { position: "F" }, {
    matches: 1, profile: { stats: { goals: { sum: goals }, shotsOnTarget: { sum: shots } } },
  }).perMatch;
  assert.deepEqual([score(0, 0), score(0, 1), score(1, 1)], [0, 1.2, 9.2]);
  assert.equal(pt["fantasyClub.criteria.carFD"], "FD Finaliz. no alvo (+1,2)");
});
