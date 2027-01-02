// PLAYWRIGHT_CORE=... node tests/e2e/match-extra-time-curve.e2e.mjs ORIGIN OUTPUT
// The last recorded attempt is not the final whistle.
import assert from "node:assert/strict";
import { onScreens } from "./support/analysis-page.mjs";

const [, , root, out] = process.argv;
const headers = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "*",
};
const cases = [
  { title: "winner", extra: true, goal: true },
  {
    title: "event-only",
    extra: true,
    goal: true,
    noFlag: true,
    noResult: true,
  },
  { title: "scoreless", extra: true, kicks: true, noFlag: true },
  { title: "earlier-attempt", extra: true, shot: true },
  { title: "forecast-only", extra: true, noResult: true },
  { title: "direct-kicks", extra: false, kicks: true },
  { title: "stoppage", extra: false, goal: true },
];
const failures = [];
await onScreens(root, out, async ({ page, open, name, capture }) => {
  const missing = (r) => r.fulfill({ status: 404, headers, json: {} });
  await page.route("**/api/rankings/match*", missing);
  for (const [i, scenario] of cases.entries()) {
    const { title, goal, extra, shot, noResult, kicks } = scenario;
    const id = "m_v097010" + i;
    const home = { id: "t_41iFW3", name: "Domicile", score: goal ? 1 : 0 };
    const away = { id: "t_0tnX1I", name: "Extérieur", score: 0 };
    const start = new Date(Date.now() - 3 * 3600000);
    const penalties = kicks ? [5, 4] : null;
    const match = {
      id,
      home,
      away,
      status: "finished",
      timeUtc: start.toISOString(),
      date: start.toISOString().slice(0, 10),
      season: String(start.getUTCFullYear()),
      leagueId: "l_4fFAUG",
      league: "Coupe",
      coverage: { events: true, shots: !!shot },
      summaryVersion: 1,
      shots: [],
      stats: [],
      ...(!noResult && {
        extraTime: extra,
        regulation: [extra ? 0 : home.score, 0],
        penalties,
      }),
    };
    const actor = {
      player: { id: "p_roux", name: "Roux" },
      team_id: home.id,
    };
    const minute = extra ? 107 : 90;
    const events = goal
      ? [
          {
            ...actor,
            period: extra ? "ExtraTime" : "SecondHalf",
            event_type: "goal",
            minute,
            minute_added: extra ? null : 19,
          },
        ]
      : [];
    const periods = shot
      ? [
          {
            period: "FirstHalf",
            shots: [{ ...actor, id: 1, minute: 17, event_type: "Miss" }],
          },
        ]
      : [];
    const source = {
      summary: { state: "ready", match },
      events: { match_id: id, events },
      shots: { match_id: id, periods },
    };
    const path = "/api/matches/" + id + "/";
    await page.route("**" + path + "**", (r) => {
      const data =
        source[new URL(r.request().url()).pathname.slice(path.length)];
      return data ? r.fulfill({ headers, json: { data } }) : missing(r);
    });
    const end = extra ? 120 : 90;
    const points = Array.from({ length: end + 1 }, (_, minuteNow) => {
      const ahead = goal && minuteNow >= minute;
      return {
        minute: minuteNow,
        score: [ahead ? 1 : 0, 0],
        home: ahead ? 1 : 0.3,
        away: ahead ? 0 : 0.3,
        draw: ahead ? 0 : 0.4,
      };
    });
    await page.route("**/api/forecasts/live?match=" + id, (r) =>
      r.fulfill({
        headers,
        json: {
          match: id,
          status: "finished",
          points,
          extraTime: scenario.noFlag ? undefined : extra,
          penalties,
          events: goal
            ? [{ kind: "goal", side: "home", minute, added: extra ? 0 : 19 }]
            : [],
        },
      }),
    );
    await open("/matchs/", { id });
    const plot = page.locator(".ms-story [data-plot=probability]");
    await plot.waitFor({ timeout: 10000 });
    if (goal)
      await page
        .locator(".ms-banner")
        .getByText(/Roux/)
        .filter({ visible: true })
        .first()
        .waitFor({ timeout: 8000 });
    const shots = plot.locator("[data-shot]");
    if (shot) await shots.first().waitFor({ state: "attached" });
    if (title === "winner") await capture(title, { fullPage: true });
    const labels = await plot.locator("text").allTextContents();
    const d = await plot
      .locator('g[data-side="home"] path[stroke]')
      .first()
      .getAttribute("d");
    const count = await shots.count();
    try {
      assert.equal(labels.includes("105′"), extra);
      assert.equal(labels.includes("120′"), extra);
      assert.ok(labels.includes("90′"));
      // Exactly one segment per minute plus the step at any goal or switch to extra time.
      assert.equal(
        d.split("L").length,
        points.length + Number(!!goal) + Number(extra && !scenario.noFlag),
      );
      assert.equal(count, Number(!!shot));
    } catch (error) {
      failures.push([name, title, labels, count, error.message]);
    }
  }
});
assert.deepEqual(failures, []);
