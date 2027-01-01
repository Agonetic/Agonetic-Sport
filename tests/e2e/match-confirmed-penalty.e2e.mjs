// PLAYWRIGHT_CORE=... node tests/e2e/match-confirmed-penalty.e2e.mjs ORIGIN OUTPUT
// Reaching the summary by shots or by events must keep the same scored
// penalties. A shoot-out, an own goal and a miss are separate events.
import assert from "node:assert/strict";
import { onScreens } from "./support/analysis-page.mjs";

const [, , root, out] = process.argv;
const home = { id: "t_41iFW3", name: "Domicile", score: 2 };
const away = { id: "t_0tnX1I", name: "Extérieur", score: 2 };
const players = [
  ["FirstHalf", 15, home, "Perrin", false],
  ["FirstHalf", 27, home, "Durand", true, "miss"],
  ["SecondHalf", 54, home, "Perrin", true],
  ["SecondHalf", 90, home, "Laurent", true, "own"],
  ["ExtraTime", 103, away, "Boyer", true],
  ["Penalties", 120, home, "Dubois", true],
];
const entries = players.map(([period, minute, team, name, penalty, kind]) => ({
  period,
  minute,
  minute_added: kind === "own" ? 4 : null,
  player: { id: "p_" + name, name },
  team_id: team.id,
  event_type: kind === "miss" ? "missed_penalty" : "goal",
  is_own_goal: kind === "own",
  is_penalty: penalty,
}));
const periods = entries.map(({ period, ...e }, i) => ({
  period,
  shots: [
    {
      id: i + 1,
      player: e.player,
      team_id: e.team_id,
      minute: e.minute,
      minute_added: e.minute_added,
      event_type: e.is_own_goal
        ? "OwnGoal"
        : e.event_type === "goal"
          ? "Goal"
          : "Miss",
      is_goal: e.event_type === "goal",
      is_own_goal: e.is_own_goal,
      situation: e.is_penalty ? "Penalty" : "RegularPlay",
    },
  ],
}));
const failures = [];
await onScreens(root, out, async ({ page, open, name, phone }) => {
  const headers = {
    "access-control-allow-origin": "*",
    "access-control-allow-headers": "*",
  };
  const missing = (r) => r.fulfill({ status: 404, headers, json: {} });
  await page.route("**/api/rankings/match*", missing);
  await page.route("**/api/forecasts/live*", missing);
  const cases = [
    "events",
    "shots",
    "incomplete",
    "otherPlayer",
    "shootout",
    "missOnly",
    "partial",
    "untimedMiss",
    "ownExtra",
    "conflict",
    "partialRestart",
    "alignedMiss",
    "untimedGoal",
  ];
  for (const [index, scenario] of cases.entries()) {
    const id = "m_v" + (9201480 + index);
    const label = name + "-" + scenario;
    const supplied = structuredClone(periods);
    const events = structuredClone(entries);
    if (scenario === "incomplete" || scenario === "otherPlayer") {
      supplied[2].shots[0].situation = null;
      supplied[4].period = null;
      if (scenario === "otherPlayer") {
        events[2].player.id = "p_other";
        events[4].minute_added = 1;
      }
    }
    if (scenario === "partial") {
      // Only the shots say which kick was a penalty and which period Boyer scored in.
      supplied.shift();
      delete events[2].is_penalty;
      delete events[4].player.name;
      events[4].period = null;
    }
    if (scenario === "alignedMiss") supplied[1].shots[0].minute = null;
    if (scenario === "untimedGoal") supplied[4].shots[0].minute = null;
    if (scenario === "partialRestart") {
      // Scoring order and the interval depend on the missing half. Only
      // the shot identifies the second goal as a second-half penalty.
      events[0].minute = 45;
      events[0].minute_added = 3;
      events[2].period = null;
      events[2].minute = 46;
      supplied[2].shots[0].minute = 46;
      supplied.shift();
    }
    if (scenario === "untimedMiss" || scenario === "conflict") {
      if (scenario === "untimedMiss") supplied[1].shots[0].minute = null;
      else supplied.shift();
      events[2].player = { id: "p_other", name: "Other" };
    }
    if (scenario === "ownExtra") {
      events[3].period = "ExtraTime";
      supplied[3].period = null;
      for (const own of [events[3], supplied[3].shots[0]]) {
        own.minute = 101;
        own.minute_added = null;
      }
    }
    const selected =
      scenario === "events"
        ? []
        : scenario === "shootout"
          ? supplied.slice(-1)
          : scenario === "missOnly"
            ? [supplied[1]]
            : supplied;
    const byEvents = [
      "events",
      "shootout",
      "missOnly",
      "partial",
      "partialRestart",
    ].includes(scenario);
    const start = new Date(Date.now() - 3 * 3600000);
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
      coverage: { events: true, shots: selected.length > 0 },
      summaryVersion: 1,
      shots: [],
      stats: [],
    };
    const source = {
      summary: { state: "ready", match },
      events: { match_id: id, events },
      shots: { match_id: id, periods: selected },
    };
    const path = "/api/matches/" + id + "/";
    // Include nested sections such as players/display. A real network
    // retry here would make the duration depend on the host of the test.
    await page.route("**" + path + "**", (r) => {
      const key = new URL(r.request().url()).pathname.slice(path.length);
      const data = source[key];
      return r.fulfill({
        status: data ? 200 : 404,
        headers,
        json: { data },
      });
    });
    await open("/matchs/", { id });
    const panel = page.locator(".ms-banner");
    const names = panel.locator(
      phone ? ".ms-mobile-scorers" : ".ms-team-name small",
    );
    const scorers = names.locator("span");
    try {
      await scorers
        .filter({ hasText: "Boyer" })
        .first()
        .waitFor({ timeout: 5500 });
      if (scenario === "incomplete" || scenario === "ownExtra") {
        await scorers
          .filter({
            hasText:
              scenario === "incomplete" ? /Boyer.*Prol/ : /Laurent.*Prol/,
          })
          .first()
          .waitFor({ timeout: 4000 });
      }
      if (scenario === "untimedGoal")
        await scorers
          .filter({ hasText: /Boyer 103′/ })
          .first()
          .waitFor({ timeout: 5000 });
      const rows = page.locator("[data-match-timeline] [data-event=goal]");
      if (byEvents) await rows.nth(3).waitFor({ timeout: 5000 });
      await panel.screenshot({
        path: out + "/" + label + ".png",
        animations: "disabled",
      });
      const text = (await scorers.allTextContents()).map((v) => v.trim());
      assert.equal(text.length, 3);
      assert.doesNotMatch(text.join(" "), /Other/);
      if (scenario === "partialRestart") {
        assert.match(text.join(" "), /Perrin 45\+3′, 46′ \(pen\.\)/);
        assert.match(await panel.innerText(), /Mi-temps 1–0/);
        assert.match(await rows.nth(0).innerText(), /45\+3′/);
        assert.match(await rows.nth(1).innerText(), /46′/);
        continue;
      }
      if (scenario === "conflict") {
        assert.doesNotMatch(text.join(" "), /15′/);
        assert.match(text.join(" "), /Perrin 54′ \(pen\.\)/);
        assert.equal(await rows.count(), 0);
        continue;
      }
      if (scenario === "otherPlayer") {
        assert.equal(text.join(" ").match(/\(pen\.\)/g)?.length, 1);
        assert.doesNotMatch(text.join(" "), /Prol\./);
        assert.match(
          text.find((v) => v.startsWith("Perrin")),
          /15′, 54′$/,
        );
        continue;
      }
      assert.equal(
        text.join(" ").match(/Prol\./g)?.length,
        scenario === "ownExtra" ? 2 : 1,
      );
      assert.match(
        text.find((v) => v.startsWith("Boyer")),
        /Prol\./,
      );
      assert.match(
        text.find((v) => v.startsWith("Perrin")),
        /15′, 54′ \(pen\.\)$/,
      );
      assert.match(
        text.find((v) => v.startsWith("Boyer")),
        /103′ \(pen\.\)/,
      );
      assert.match(
        text.find((v) => v.startsWith("Laurent")),
        /contre son camp/,
      );
      assert.equal(text.join(" ").match(/\(pen\.\)/g)?.length, 2);
      assert.doesNotMatch(text.join(" "), /Durand|Dubois/);
      assert.equal(await panel.locator(".ms-score b").innerText(), "2–2");
      if (byEvents) {
        const events = await rows.allTextContents();
        assert.equal(events.length, 4);
        assert.deepEqual(
          events.map((v) => /penalty/i.test(v)),
          [false, true, false, true],
        );
      }
      if (scenario === "shots" || scenario === "incomplete") {
        const next = page.locator('.ms-focus [data-step="next"]');
        await next.click();
        await next.click();
        const converted = page.locator('.ms-focus[data-shot="3"] .ms-finish');
        assert.match(await converted.innerText({ timeout: 5000 }), /penalty/i);
        await next.click();
        const own = page.locator('.ms-focus[data-shot="4"] .ms-finish');
        await own.waitFor({ timeout: 5000 });
        assert.match(await own.innerText(), /Laurent/);
        assert.doesNotMatch(await own.innerText(), /penalty/i);
      }
      if (
        ["events", "partial", "alignedMiss", "untimedGoal"].includes(scenario)
      ) {
        await open("/matchs/", { id, view: "board" });
        const moment = page
          .locator("button[data-side=away]")
          .filter({ hasText: "Boyer" })
          .filter({ hasText: "103" })
          .first();
        await moment.waitFor({ timeout: 5500 });
        assert.match(await moment.innerText(), /penalty/i);
        const clock = page
          .locator('input[type="range"][aria-valuetext]')
          .first();
        assert.match(await clock.getAttribute("aria-valuetext"), /2–2$/);
        await clock.press("ArrowLeft");
        assert.match(await clock.getAttribute("aria-valuetext"), /119′, 2–2$/);
      }
    } catch (error) {
      failures.push({ label, error: error.message.slice(0, 240) });
    }
  }
});
assert.deepEqual(failures, []);
