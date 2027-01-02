// The simulator of a coming match keeps the starter chosen and the changes made while the page is open; the probable
// line-ups are read again meanwhile. A starter who left them: nobody is chosen and his change no longer counts, the
// page stays (it fell on its error screen).
import test from "node:test";
import assert from "node:assert/strict";
import { React, compile, renderToStaticMarkup, src } from "./support/render-component.mjs";
import { openPage } from "./support/drive-component.mjs";
import { outcomeOf, shiftRates } from "../dashboard/frontend/src/services/analysis-models.js";

const services = async (...files) => Object.fromEntries(await Promise.all(files.map(async (file) => [`../services/${file}.js`, await src(`services/${file}.js`)])));
const player = (id) => ({ player_id: id, name: id, position_id: 6, pitch_x: 0.5, pitch_y: 0.5 });

async function preview(home, overrides) {
  const { default: PreviewAnalysis } = await compile("components/PreviewAnalysis.jsx", {
    ...(await services("analysis-models", "club-analysis", "lineup-swaps", "match-tabs", "standings-zones")),
    "../services/forecasts.js": { useSeasonProjection: () => null },
    "../hooks/FootballContext.jsx": { useFootballData: () => ({ season: "2026/2027" }) },
    "../hooks/useForecastModel.js": () => ({ model: { home_slope: 0.6, away_slope: 0.6 }, elos: null, loading: false }),
    "../hooks/useLeagueSeason.js": () => ({}),
    "../hooks/useLineupRates.js": () => ({ value: { model: {}, players: new Map() } }),
    "../hooks/useAccess.js": { useAccess: () => "open" },
    "../hooks/useMatchSection.js": (_, section) => ({ loading: false, data: section === "lineups/probable" ? { home: { starters: home.map(player) }, away: { starters: [player("a1")] } } : null }),
    "./HomeCommon.jsx": { clubLabel: (name) => name }, "./Icon.jsx": () => null, "./PlanGate.jsx": { PlanLock: () => null },
    "./UI.jsx": { Missing: () => null, Skeleton: () => null },
    "./analysis-kit.jsx": {
      Analysis: ({ children }) => children, Block: ({ id, title, children }) => React.createElement("section", { id, title }, children),
      Crest: () => null, Face: () => null, Findings: () => null, Scores: () => null, Three: () => null, fmt: String, percent: (n) => n.toFixed(3), signed: (n) => n.toFixed(1), toneOf: () => undefined, scale: () => () => 0, ticks: () => [],
    },
    ...overrides,
  });
  return PreviewAnalysis;
}

function simulator(screen) {
  const html = screen.html();
  return { title: html.match(/id="preview-now" title="(.*?)"/)[1], home: html.match(/data-odds="home"><strong>(.*?)</)[1], pressed: html.match(/data-player="(\w+)"[^>]*aria-pressed="true"/)?.[1], changed: html.match(/data-player="(\w+)" data-changed/)?.[1] };
}

test("the simulator holds when the chosen starter leaves the line-up", async (t) => {
  const { screen, refresh } = await mounted(t);
  await screen.fire(el => el.props["data-out"] === "Alpha");
  const chosen = simulator(screen);
  assert.deepEqual([chosen.title, chosen.pressed, chosen.changed], ["Sans Alpha", "Alpha", "Alpha"]);
  await refresh({home:["Charlie", "Bravo"]});
  const left = simulator(screen);
  assert.deepEqual([left.title, left.pressed, left.changed], ["Pronostic", undefined, undefined]);
  assert.ok(Number(left.home) > Number(chosen.home), "the forecast is the published one again");
});

test("the pitch button names the visible reserve while keeping the starter's slot", async (t) => {
  const { screen } = await mounted(t);
  const name = () => screen.html().match(/data-player="Alpha"[^>]+aria-label="([^"]+)"/)[1];
  assert.equal(name(), "Alpha, Home");
  await screen.fire(el => el.props["data-out"] === "Alpha");
  assert.equal(name(), "Delta, Home");
  assert.equal(simulator(screen).pressed, "Alpha");
  await React.act(() => screen.find(el => el.props.id === "preview-sim").props.tools.props.onClick());
  assert.equal(name(), "Alpha, Home");
});

const model = { home_base: 0.26, away_base: 0.31, home_slope: 0.65, away_slope: 0.61 };
const goals = [1.6, 1.1];
async function mounted(t) {
  const players = new Map(["Alpha", "Bravo", "Delta", "Echo"].map((id, i) =>
    [id, { role: "winger", rate: (3 - i) / 10, minutes: 900 }]));
  const current = { home: ["Alpha", "Bravo"], away:["a1"], rates:{model:{eloPerUnit:100},players} };
  const Preview = await preview(current.home, {
    "../hooks/useForecastModel.js": () => ({ model, elos: new Map([["h", 1670], ["a", 1600]]) }),
    "../hooks/useMatchSection.js": (_, section) => ({ loading: !current.home, data: section === "lineups/probable" && current.home ? { home: { starters: current.home.map(player) }, away: { starters: current.away.map(player) } } : null }),
    "../hooks/useLineupRates.js": () => ({ value: current.rates }),
    "../services/club-analysis.js": { clubSquad: () => ({ profiles: ["Delta", "Echo"].map(id => ({ id, name: id, minutes: 900 })) }) },
  });
  const props = {
    match: { id: "m_1", home: { id: "h", name: "Home" }, away: { id: "a", name: "Away" } },
    clubs: { value: {}, home: {} }, absents: { home: {}, away: {} },
  };
  const given = (rho, neutral) => ({
    ...props, answer: { rho, neutral, forecast: { ...outcomeOf(goals, rho), homeGoals: goals[0], awayGoals: goals[1] } },
  });
  const page = openPage(t);
  page.window.document.getElementById = () => null;
  const screen = await page.mount(Preview, given(-0.13, true));
  const refresh = change => {
    Object.assign(current, change);
    return screen.render(given(-0.13, true));
  };
  return { screen, given, refresh, rates:current.rates };
}

test("a promoted reserve appears once and no longer changes the forecast", async t => {
  const { screen, refresh } = await mounted(t);
  await screen.fire(el => el.props["data-out"] === "Alpha");
  await refresh({home:["Alpha","Delta"]});
  const pitch = renderToStaticMarkup(screen.find(el=>el.props.squads));
  assert.equal((pitch.match(/>Delta<\/span>/g) || []).length,1);
  assert.equal(simulator(screen).changed,undefined);
  assert.equal(screen.find(el => el.props.odds).props.odds.home,outcomeOf(goals,-0.13).home);
});

test("a swap survives a temporary reload only with eligible players and current rates", async t => {
  const { screen, refresh, rates } = await mounted(t);
  await screen.fire(el => el.props["data-out"] === "Alpha");
  const odds=()=>screen.find(el=>el.props.odds).props.odds.home;
  const baseline=outcomeOf(goals,-0.13).home;
  assert.notEqual(odds(),baseline);
  await refresh({home:null,rates:undefined});
  await refresh({home:["Alpha", "Bravo"]});
  assert.equal(odds(),baseline);
  await refresh({rates:{...rates,model:{eloPerUnit:200}}});
  assert.equal(odds(),outcomeOf(shiftRates(goals,-40,model,true),-0.13).home);
  const players=new Map(rates.players);
  players.set("Delta",{...players.get("Delta"),minutes:150});
  await refresh({rates:{...rates,players}});
  assert.equal(odds(),baseline);
  await refresh({rates,away:["Delta"]});
  assert.equal(odds(),baseline);
});

test("the published correction applies to the opening chances, explanation, score grid and swaps", async (t) => {
  const { screen, given } = await mounted(t);
  for (const rho of [-0.13, 0]) {
    await screen.render(given(rho, true));
    const now = screen.find(el => el.props.before && el.props.odds).props;
    assert.equal(now.odds.home, outcomeOf(goals, rho).home);
    assert.equal(screen.find(el => el.props.goals).props.rho, rho);
    assert.equal(screen.find(el => el.props.steps).props.steps.some(row => row.key === "venue"), false);
  }
  await screen.render(given(-0.13, false));
  assert.ok(screen.find(el => el.props.steps).props.steps.some(row => row.key === "venue"));
  await screen.fire(el => el.props["data-out"] === "Bravo");
  assert.equal(screen.find(el => el.props.odds).props.odds.home, outcomeOf(shiftRates(goals, -10, model), -0.13).home);
});

test("the cost shortcut offers and applies the same free reserve after a swap", async (t) => {
  const { screen } = await mounted(t);
  const shortcut = name => el => el.props["data-out"] === name;
  const bravo = () => renderToStaticMarkup(screen.find(shortcut("Bravo")));
  assert.match(bravo(), /Delta/);
  await screen.fire(shortcut("Alpha"));
  assert.match(bravo(), /Echo/);
  await screen.fire(shortcut("Bravo"));
  assert.equal(screen.find(el => el.props.odds).props.odds.home, outcomeOf(shiftRates(goals, -40, model, true), -0.13).home);
});

test("cached forecasts without venue evidence make no home claim and show unrounded published chances", async (t) => {
  const { screen, given } = await mounted(t);
  const old = given(-0.13);
  delete old.answer.rho;
  old.answer.lineups = { forecast: { home: 0.4881, draw: 0.22, away: 0.2919, homeGoals: 1.65, awayGoals: 1.12 } };
  await screen.render(old);
  const now = screen.find(el => el.props.before && el.props.odds).props;
  assert.equal(now.odds.home, 0.4881);
  assert.equal(now.odds.home, now.before.home);
  assert.equal(screen.find(el => el.props.steps).props.steps.some(row => row.key === "venue"), false);
});
