// docs/audits/2026-12-26/FAILURE_MODES_AWARD_FIGURES.md (AW2 fails on main).
import test from "node:test";
import assert from "node:assert/strict";
import { compile, React } from "./support/render-component.mjs";
import { openPage } from "./support/drive-component.mjs";
import { awardPlayerSummary } from "../dashboard/frontend/src/services/award-player-summary.js";

const season = "2026/2027";
const figures = (player, minutes) =>
  Object.assign(
    awardPlayerSummary(
      [{ playerId: player, matchId: "m_1", season, date: "2026-10-01", minutes, goals: 1 }],
      player,
      season,
    ),
    { recent: [] },
  );

/** The panel on a page whose reads answer what `answers` holds, by the publication and the player they name. */
async function panel(t) {
  const answers = {};
  const f = { season, manifest: { publicationVersion: "41" }, href: () => "/matches/" };
  const { default: AwardPerformance } = await compile("components/AwardPerformance.jsx", {
    "next/link": ({ children }) => children,
    "../hooks/FootballContext.jsx": { useFootballData: () => f },
    "../services/resources.js": {
      useResource: (key) => {
        const [, year, player, publication] = key.split(":");
        const answer = year === season ? answers[`${publication}:${player}`] : undefined;
        return typeof answer === "string" ? { error: answer } : { value: answer, loading: !answer };
      },
    },
    "../services/compact-reads.js": { compactGeneration: (manifest) => manifest.publicationVersion },
    "../services/actor-reads.js": {},
    "../services/ballon-dor.js": { usePlayerPower: () => null },
    "../services/award-player-summary.js": { awardPlayerSummary },
    "../services/grades.js": { matchGrade10: () => 7 },
    "./UI.jsx": {},
    "./PowerPlayerAnalysis.jsx": {},
    "./RatingBoard.jsx": {
      Panel: ({ tools, children }) => React.createElement("div", null, tools, children),
      fmt: (value) => String(value),
    },
  });
  const players = (id) => ({ players: [{ playerId: id, name: id }] });
  const view = await openPage(t).mount(AwardPerformance, players("p_a"));
  return {
    answers,
    html: () => view.html(),
    /** What the panel says for a player, once the site holds this publication. */
    async shows(id, publication, of = season, explicitPublication = false) {
      Object.assign(f, { season: of, manifest: { publicationVersion: publication, explicitPublication } });
      await view.render(players(id));
      const html = view.html();
      return /(\d+) min/.exec(html)?.[1] ?? (html.includes('role="status"') ? "loading" : html);
    },
  };
}

test("the award header and recent grades agree when only one match was played", async (t) => {
  const page = await panel(t);
  const recent = [{ matchId: "m_1", date: "2026-10-01", minutes: 90, grade: 1 }];
  page.answers["41:p_a"] = { ...figures("p_a", 90), recent };
  await page.shows("p_a", "41");
  assert.match(page.html(), />1 match · 90 min</);
  assert.match(page.html(), /Note Agonetic · 1 match</);
});

test("AW1: the figures wait for their first answer", async (t) => {
  const page = await panel(t);
  assert.equal(await page.shows("p_a", "41"), "loading");
  page.answers["41:p_a"] = figures("p_a", 90);
  assert.equal(await page.shows("p_a", "41"), "90");
});

test("AW2: a new publication keeps the player's figures on screen until its own arrive", async (t) => {
  const page = await panel(t);
  page.answers["41:p_a"] = figures("p_a", 90);
  await page.shows("p_a", "41");
  assert.equal(await page.shows("p_a", "42"), "90");
  page.answers["42:p_a"] = "HTTP 503";
  assert.equal(await page.shows("p_a", "42"), "90");
  page.answers["42:p_a"] = figures("p_a", 180);
  assert.equal(await page.shows("p_a", "42"), "180");
});

test("AW3: another player, or another season, never shows the figures of the one before", async (t) => {
  const page = await panel(t);
  page.answers["41:p_a"] = figures("p_a", 90);
  await page.shows("p_a", "41");
  assert.equal(await page.shows("p_a", "41", "2025/2026"), "loading");
  assert.equal(await page.shows("p_a", "42", "2025/2026"), "loading");
  assert.equal(await page.shows("p_a", "42"), "90");
  assert.equal(await page.shows("p_b", "41"), "loading");
  assert.equal(await page.shows("p_b", "42"), "loading");
  page.answers["42:p_b"] = "HTTP 503";
  assert.match(await page.shows("p_b", "42"), /role="?|errors|button/);
});

test("AW4: a pinned award panel cannot borrow or lend figures during a refresh", async (t) => {
  const page = await panel(t);
  page.answers["41:p_a"] = figures("p_a", 90);
  assert.equal(await page.shows("p_a", "41"), "90");
  assert.equal(await page.shows("p_a", "42", season, true), "loading");
  page.answers["42:p_a"] = figures("p_a", 180);
  assert.equal(await page.shows("p_a", "42", season, true), "180");
  assert.equal(await page.shows("p_a", "43"), "loading");
});
