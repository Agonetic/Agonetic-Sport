// Failure modes: future or substitute leakage, missing metrics imputed as
// zero, mixed positions, ambiguous identities and unrelated later shots.
import test from "node:test";
import assert from "node:assert/strict";
import { compile, React, renderToStaticMarkup, src } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { openPage } from "./support/drive-component.mjs";
import {
  matchReference,
  followActions,
  passOrigins,
  stripFor,
} from "../dashboard/frontend/src/services/player-match-reading.js";

const row = (n, v = {}) => ({
  matchId: String(n),
  date: "2026-10-0" + n,
  positionId: 85,
  starter: true,
  minutes: 90,
  shots: 4,
  ...v,
});
const target = row(6, { minutes: 45, shots: 1 });
test("a substitute keeper has the same save sequences as a starting keeper when saves are measured", async () => {
  const { default: Reading } = await compile("components/PlayerMatchReading.jsx", {
    "next/link": () => null,
    "../hooks/FootballContext.jsx": { useFootball: () => ({}) },
    "../hooks/useMatchSection.js": { __esModule: true, default: () => ({}) },
    "../services/player-match-reading.js": await src("services/player-match-reading.js"),
    "../i18n/I18nProvider.jsx": { useI18n: () => ({ td: key => key, locale: "en" }) },
    "./UI.jsx": { Segments: () => null },
  });
  for (const [positionId, saves, expected] of [[11,3,"saves"], [0,3,"saves"], [0,null,"donePasses"], [85,0,"donePasses"]]) {
    const appearance = row(7, { positionId, saves, teamId:"home", starter:positionId === 11 });
    const html = renderToStaticMarkup(React.createElement(Reading, {
      row:appearance, rows:[appearance], group:"G", profile:{rows:[appearance]}, match:{ status:"finished", home:{id:"home"} },
      nameOf:String, opponent:()=>null, onChoose:()=>{},
    }));
    assert.ok(html.includes("player.x.after · player.x." + expected), String(positionId));
  }
});
const prior = [
  row(1),
  row(2, { shots: 2, minutes: 45 }),
  row(3),
  row(4, { positionId: 105 }),
  row(5, { starter: false }),
  target,
  row(7),
];
test("same position uses earlier comparable starts and exposure-weighted rates", () => {
  const a = matchReference(prior, target, "position");
  assert.equal(a.count, 3);
  assert.equal(a.minutes, 225);
  assert.equal(a.expected("shots"), 2);
  assert.equal(matchReference(prior, target, "season").count, 4);
  assert.equal(matchReference(prior, target, "last").count, 4);
  assert.equal(
    matchReference(prior, { ...target, starter: false }, "season").expected(
      "shots",
    ),
    null,
  );
  assert.equal(
    matchReference(prior, { ...target, positionId: null }, "position").count,
    0,
  );
});
test("no rate from partial data or small reference", () => {
  assert.equal(matchReference(prior, target, "position").expected("xg"), null);
  assert.equal(
    matchReference(prior.slice(0, 2), target, "position").expected("shots"),
    null,
  );
  assert.equal(
    matchReference(
      [row(1), row(2), row(3, { shots: null })],
      target,
      "position",
    ).expected("shots"),
    null,
  );
});
const action = (seq, name = "L. Yamal", kind = "dribble", chain = 2) => ({
  name,
  kind,
  seq,
  chain,
  side: "home",
  ok: true,
  at: seq * 5,
  period: 1,
  x: 50,
  y: 45,
});
const actions = [
  action(0),
  action(1, "Pedri", "pass"),
  action(2, "Pedri", "shot"),
  action(3),
  action(4, "Other", "shot", 3),
];
test("the selected play keeps padded elapsed times and a missed pass keeps its missing value", async (t) => {
  const passes = [true, false].map((complete, i) => ({
    ...action(i, "L. Yamal", "pass"), complete, ok: complete, ex: 80, ey: 52,
    localValue: complete ? 0.1 : null, at: 59 + 3 * i,
  }));
  const loaded = { actions: [...passes, { ...action(2, "Pedri", "shot"), at: 63 }] };
  const { default: Reading, PlayerPassOrigins } = tree({
    "hooks/FootballContext.jsx": { useFootball: () => ({}) },
    "hooks/useAccess.js": { useAccess: () => "open" },
    "hooks/useMatchSection.js": () => ({ data: loaded, read: { value: loaded } }),
    "components/UI.jsx": {}, "components/PlanGate.jsx": () => null,
    "i18n/I18nProvider.jsx": { useI18n: () => ({ td: String, locale: "en" }) },
  })("components/PlayerMatchReading.jsx");
  const page = openPage(t);
  const appearance = row(6, { teamId: "home", passesAccurate: 1 });
  const props = { row: appearance, rows: [appearance], profile: { rows: [appearance], name: "Lamine Yamal" },
    match: { status: "finished", home: { id: "home" } }, nameOf: String };
  const open = async (component, pick) => {
    const region = (await page.mount(component, props)).find(pick);
    const panel = await page.mount(region.type, region.props);
    await panel.fire(el => el.type === "details", "onToggle", { currentTarget: { open: true } });
    return panel;
  };
  const sequence = await open(Reading, el => el.props.player === props.profile.name);
  await sequence.fire(el => el.type === "button");
  assert.match(sequence.html(), /<time>00:59<\/time>/);
  assert.match(sequence.html(), /01:02 L\. Yamal → 01:03 Pedri/);
  const origins = await open(PlayerPassOrigins, el => el.props.row === appearance);
  for (const [i, color] of ["var(--ps-blue)", "var(--ps-gold)"].entries()) {
    const group = origins.find(el => el.type === "g" && el.key === String(i));
    assert.equal(group.props.fill, color);
    assert.equal(group.props.children[0].props.stroke, color);
  }
  assert.deepEqual(origins.all(el => el.type === "td").map(el => el.props.children), ["—", "—"]);
});
test("follow completed dribbles in the same possession for an unambiguous player", () => {
  const result = followActions(actions, "home", "Lamine Yamal", "dribble");
  assert.equal(result.length, 2);
  assert.equal(result[0].shot.name, "Pedri");
  assert.equal(result[0].next.name, "Pedri");
  assert.ok(!result[1].shot);
  assert.equal(
    followActions(actions, "away", "Lamine Yamal", "dribble").length,
    0,
  );
  assert.equal(
    followActions(
      [...actions, action(5, "Louis Yamal", "pass", 4)],
      "home",
      "Lamine Yamal",
      "dribble",
    ).length,
    0,
  );
  assert.equal(
    followActions(
      [{ ...action(0), ok: false }],
      "home",
      "Lamine Yamal",
      "dribble",
    ).length,
    0,
  );
  assert.equal(
    followActions(
      [{ ...action(0), chain: null }],
      "home",
      "Lamine Yamal",
      "dribble",
    ).length,
    0,
  );
});
test("the first four measures depend on the position", () => {
  assert.ok(stripFor("D").includes("duelsWon"));
  assert.ok(stripFor("M").includes("passesFinalThird"));
  assert.ok(stripFor("O").includes("xg"));
});

// A failed pass has an attempted destination and a value of its own. Never
// silently discard it, credit a missing valuation as zero or mix two players.
test("pass zones include losses and exclude other actors, missing endpoints and ambiguous names", () => {
  const pass = (seq, x, extra = {}) => ({
    ...action(seq, "L. Yamal", "pass"),
    x,
    y: 50,
    ex: 83,
    ey: 41,
    localValue: 0.03,
    complete: true,
    ...extra,
  });
  const source = [
    pass(0, 0),
    pass(1, 100, { ok: false, complete: false, localValue: -0.02 }),
    pass(2, 83, { name: "Pedri" }),
    pass(3, 60, { ex: null }),
  ];
  const group = passOrigins(source, "home", "Lamine Yamal");
  assert.equal(group.length, 2);
  assert.equal(group[0].zone, 3);
  assert.equal(group[1].zone, 5);
  assert.equal(group[1].localValue, -0.02);
  assert.equal(
    passOrigins(
      [...source, pass(4, 77, { name: "Luis Yamal" })],
      "home",
      "Lamine Yamal",
    ).length,
    0,
  );
});
