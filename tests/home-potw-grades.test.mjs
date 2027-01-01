// S078-04: the player of the week's recent grades are written out of 10, like every match grade of the site.
import { presentHome } from "../backend/api/src/home-presentation.mjs";
import test from "node:test";
import assert from "node:assert/strict";
import { React, compile, renderToStaticMarkup, src } from "./support/render-component.mjs";

const { number } = await src("services/format.js");
const grades = await src("services/grades.js");
const stub = {
  "../hooks/useImageIntent.js": { __esModule: true, ...(await src("hooks/useImageIntent.js")) },
  "next/link": { __esModule: true, default: ({ prefetch, ...props }) => React.createElement("a", props) },
  "./Icon.jsx": { __esModule: true, default: () => null },
  "../hooks/useCrestColours.js": { __esModule: true, default: () => ({}) },
  "./UI.jsx": { Media: () => null },
  "./HomeFollowing.jsx": { FollowPlayer: () => null },
  "../services/resources.js": { json: async () => null, useResource: () => ({}) },
  "./Hint.jsx": { Term: ({ children }) => children },
  "../hooks/FootballContext.jsx": { useFootballData: () => ({ href: (path) => path, season: 2026 }) },
  "../services/format.js": { number },
  "./HomeCommon.jsx": { clubLabel: String, Kicker: () => null, lastName: String, matchHref: () => "/match", shortDay: String },
  "../services/home-insights.js": { matchDay: (m) => m.date, shortCompetition: String, weekPeriodLabel: String },
  "../services/grades.js": grades,
  "./HomeGrade.jsx": { GradePill: () => null, countLabel: (t, key, n) => `${key} ${n}`, tally: () => "" },
};

async function playerCard() {
  const listed = [];
  const seen = { ...React, createElement: (type, props, ...children) => (listed.push(props), React.createElement(type, props, ...children)) };
  let bubble = null;
  const { PlayerOfTheWeek } = await compile("components/HomePlayers.jsx", {
    ...stub,
    react: seen,
    "./HoverCard.jsx": { useHoverBubble: () => ({ show: (_, content) => (bubble = content), hide() {}, bubble: null }) },
  });
  return { PlayerOfTheWeek, listed, tip: () => renderToStaticMarkup(bubble) };
}

test("the recent grades of the player of the week, under the bars and in the bubble, are out of 10", async () => {
  const { PlayerOfTheWeek, listed, tip } = await playerCard();
  const day = (n, grade) => ({ id: `m_${n}:p1`, playerId: "p1", teamId: "a", date: `2026-12-0${n}`, grade, minutes: 90,
    match: { id: `m_${n}`, date: `2026-12-0${n}`, home: { id: "a", name: "A", score: 1 }, away: { id: "b", name: "B", score: 0 } } });
  const recent = [day(1, 62.4), day(2, 84.3)];
  const html = renderToStaticMarkup(React.createElement(PlayerOfTheWeek, { performance: { ...recent[1], name: "Joueur", team: "A" }, match: recent[1].match, recent }));
  const bars = [...html.matchAll(/<b>([^<]*)<\/b>\s*<i/g)].map((m) => m[1]);
  assert.deepEqual(bars, ["6,2", "8,4"], "under the bars");

  const bar = listed.find((props) => props?.className === "home-potw-bar" && props["aria-label"].includes("8,4"));
  bar.onFocus({ currentTarget: {} });
  assert.match(tip(), /<b>8,4<\/b>/, "in the bubble");
});

test("the player of the week faced his present club before his transfer", async () => {
  const former = { id: "a", name: "Former", score: 2 };
  const current = { id: "b", name: "North", score: 0 };
  const previous = { id: "m_old", date: "2027-03-04", home: former, away: current };
  const match = { id: "m_now", date: "2027-04-04", home: current, away: former };
  const performance = { id: "m_now:p1", teamId: "b", name: "Player", team: "North", grade: 80 };
  const row = { id: "m_old:p1", grade: 61, league: "Cup", minutes: 80, goals: 2, assists: 1 };
  const read = async (before) => {
    const { PlayerOfTheWeek, listed, tip } = await playerCard();
    const { potwRecent } = presentHome({ potwRecent: [before, performance] });
    renderToStaticMarkup(React.createElement(PlayerOfTheWeek, {
      performance, match, recent: potwRecent, matchIndex: new Map([[previous.id, previous]]),
    }));
    const bar = listed.find((props) => props?.className === "home-potw-bar");
    bar.onFocus({ currentTarget: {} });
    return { label: bar["aria-label"], bubble: tip() };
  };
  const prior = await read({ ...row, teamId: "a" });
  assert.match(prior.label, /North$/);
  assert.match(prior.bubble, /Cup.*80.*common\.goal 2.*common\.assistShort 1/);
  assert.doesNotMatch((await read(row)).label, /Former|North/);
});
