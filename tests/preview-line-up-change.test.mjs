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

/** The simulator once `chosen` was picked and replaced by « sub », the line-ups now starting with `home`. */
async function simulator(home, chosen) {
  const PreviewAnalysis = await preview(home, {
    react: { ...React, useState: (first) => React.useState(first ? new Map([[chosen, { player: { id: "sub", name: "sub" }, elo: -40 }]]) : chosen) },
  });
  const html = renderToStaticMarkup(React.createElement(PreviewAnalysis, {
    match: { id: "m_1", home: { id: "h", name: "Home" }, away: { id: "a", name: "Away" } },
    answer: { forecast: { home: 0.5, draw: 0.25, away: 0.25, homeGoals: 1.6, awayGoals: 1.1 } }, clubs: {}, absents: { home: {}, away: {} },
  }));
  return { title: html.match(/id="preview-now" title="(.*?)"/)[1], home: html.match(/data-odds="home"><strong>(.*?)</)[1], pressed: html.match(/data-player="(\w+)"[^>]*aria-pressed="true"/)?.[1], changed: html.match(/data-player="(\w+)" data-changed/)?.[1] };
}

test("the simulator holds when the chosen starter leaves the line-up", async () => {
  const chosen = await simulator(["h1", "h2"], "h1");
  assert.deepEqual([chosen.title, chosen.pressed, chosen.changed], ["Sans h1", "h1", "h1"]);
  const left = await simulator(["h3", "h2"], "h1");
  assert.deepEqual([left.title, left.pressed, left.changed], ["Pronostic", undefined, undefined]);
  assert.ok(Number(left.home) > Number(chosen.home), "the forecast is the published one again");
});

const model = { home_base: 0.26, away_base: 0.31, home_slope: 0.65, away_slope: 0.61 };
const goals = [1.6, 1.1];
async function mounted(t) {
  const players = new Map(["Alpha", "Bravo", "Delta", "Echo"].map((id, i) =>
    [id, { role: "winger", rate: (3 - i) / 10, minutes: 900 }]));
  const Preview = await preview(["Alpha", "Bravo"], {
    "../hooks/useForecastModel.js": () => ({ model, elos: new Map([["h", 1670], ["a", 1600]]) }),
    "../hooks/useLineupRates.js": () => ({ value: { model: { eloPerUnit: 100 }, players } }),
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
  return { screen, given };
}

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
