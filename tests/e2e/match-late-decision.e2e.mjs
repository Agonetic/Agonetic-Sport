// PLAYWRIGHT_CORE=… node tests/e2e/match-late-decision.e2e.mjs ORIGIN
// The score is published before the match's other sections. Keep the events,
// but never let a late live document reverse the decision in either banner.
import { createRequire } from "node:module";
import assert from "node:assert/strict";

const browser = await createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
).chromium.launch();
const origin = process.argv[2];
const id = "m_v9201467";
const home = { id: "t_41iFW3", name: "Domicile", score: 1 };
const away = { id: "t_0tnX1I", name: "Extérieur", score: 1 };
const host = "live.e2e.invalid";
const headers = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "*",
};
const reply = (route, json, status = 200) =>
  route.fulfill({ json, status, headers });
const failed = [];
try {
  for (const [status, pens, expected, minutes, card, pending] of [
    ["finished", [3, 4], "3–4", 90],
    ["finished", [4, 3], "4–3", 90],
    ["finished", null, "prolongation", 120],
    ["finished", null, "prolongation", 120, null, true],
    ["finished", null, "", 90],
    ["finished", null, "prolongation", 120, "recorded"],
    ["finished", null, "", 90, "cancelled"],
    ["in_play", undefined, "4–3", 120],
  ]) {
    const page = await browser.newPage({
      locale: "fr",
      viewport: { width: 390, height: 900 },
    });
    await page
      .context()
      .addCookies([{ name: "vega.lang", value: "fr", url: origin }]);
    const timeUtc = new Date(Date.now() - 150 * 60000).toISOString();
    const summary = {
      id,
      status,
      home,
      away,
      date: timeUtc.slice(0, 10),
      timeUtc,
      season: "2026/2027",
      leagueId: "l_4fFAUG",
      league: "Coupe",
      shots: [],
      stats: [],
      coverage: {},
      summaryVersion: 1,
      regulation: status === "finished" ? [1, 1] : undefined,
      extraTime: status === "finished" ? !card && minutes === 120 : undefined,
      penalties: pens,
    };
    const live = {
      match: id,
      revision: 3,
      status,
      minute: 120,
      period: "penalties",
      score: { home: pending ? 0 : 1, away: 1 },
      homeTeam: home.id,
      awayTeam: away.id,
      penalties: { home: 4, away: 3 },
      kickoffAt: timeUtc,
      updatedAt: new Date().toISOString(),
      families: {
        score: status === "finished" && !pending ? "core" : "live",
        events: "live",
        stats: "live",
      },
      events: [
        {
          seq: 1,
          revision: 1,
          type: "goal",
          playerName: "Roux",
          minute: 17,
          teamId: home.id,
          period: "first_half",
        },
        {
          seq: 2,
          revision: 2,
          type: "goal",
          playerName: "Martin",
          minute: 36,
          teamId: away.id,
          period: "first_half",
        },
        {
          seq: 3,
          revision: 3,
          type: "penalty_goal",
          playerName: "Picard",
          minute: 120,
          teamId: home.id,
          period: "penalties",
        },
      ],
    };
    // Regulation and final scores alone cannot rule out a scoreless extra
    // period. Its cards can arrive before the published list of events.
    if (card) {
      live.revision++;
      live.events.splice(2, 0, {
        seq: 3,
        revision: 3,
        type: "yellow_card",
        playerName: "Masson",
        minute: 101,
        teamId: away.id,
        period: "extra_time",
        cancelled: card === "cancelled",
      });
      live.events[3].seq = live.events[3].revision = 4;
    }
    await page.route("**/api/rankings/match*", (r) => reply(r, {}, 404));
    await page.route("**/api/matches/" + id + "/**", (route) =>
      new URL(route.request().url()).pathname.endsWith("/summary")
        ? reply(route, {
            data: { state: pending ? "pending" : "ready", match: summary },
          })
        : reply(route, {}, 404),
    );
    await page.route("**/live/config*", (r) =>
      reply(r, { enabled: true, http: host, realtime: host, key: "fixture" }),
    );
    await page.route("**/live/scores*", (r) =>
      reply(r, { matches: { [id]: live } }),
    );
    await page.route("**/live/matches/" + id + "*", (r) => reply(r, live));
    await page.route("**/api/forecasts/live*", (r) =>
      reply(r, {
        match: id,
        status,
        rates: { home: 1.6, away: 1.1 },
        rho: -0.03,
        inplay: {
          profile: [0.13, 0.14, 0.18, 0.16, 0.16, 0.16, 0.07],
          down: 0.6,
          up: 1.7,
          ahead: 0.9,
          behind: 1.1,
        },
        points: [],
        events: [],
        extraTime: true,
        penalties: [4, 3],
      }),
    );
    await page.routeWebSocket("wss://" + host + "/**", () => {});
    await page.goto(new URL("/matchs/?id=" + id, origin).href);
    await page
      .getByText("Roux", { exact: false })
      .first()
      .waitFor({ timeout: 8000 });
    const label = (
      await page.locator(".scoreboard-center").innerText()
    ).toLowerCase();
    // The pending feed displays a different score. The final curve isn't available yet.
    if (pending) {
      assert.match(label, /0\s*–\s*1/);
      if (label.includes("90′")) failed.push(["different live score", label]);
      await page.close();
      continue;
    }
    const visible = await page.locator("body").innerText();
    const span = await page
      .locator('[data-chart="win-probability"] [data-span]')
      .first()
      .getAttribute("data-span", { timeout: 8000 });
    if (Number(span) !== minutes)
      failed.push([status, expected, minutes, Number(span)]);
    if (/90′\s*1\s*–\s*1/.test(label) !== (summary.extraTime === true))
      failed.push([status, expected, "regulation", label]);
    if (
      !label.includes(expected) ||
      (!expected && /prolongation|tirs au but/.test(label)) ||
      (status === "finished" &&
        expected !== "4–3" &&
        /4\s*[–-]\s*3|Picard/.test(visible))
    ) {
      failed.push([status, expected, label, visible.includes("Picard")]);
    }
    await page.close();
  }
} finally {
  await browser.close();
}
assert.deepEqual(failed, []);
