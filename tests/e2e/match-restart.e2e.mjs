// PLAYWRIGHT_CORE=… node tests/e2e/match-restart.e2e.mjs ORIGIN [screenshots]
// A change at the restart is in the second part of both timelines, even
// when the live provider omitted its period. Never infer a score from it.
import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";

const [, , origin, out] = process.argv;
const browser = await createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
).chromium.launch();
const id = "m_v9201467";
const home = { id: "t_41iFW3", name: "Domicile", score: 1 };
const away = { id: "t_0tnX1I", name: "Extérieur", score: 0 };
const host = "live.e2e.invalid";
const path = "/api/matches/" + id + "/";
const headers = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "*",
};
const send = (r, json, status = 200) => r.fulfill({ json, status, headers });
const failures = [];
try {
  if (out) await mkdir(out, { recursive: true });
  for (const width of [390, 1280]) {
    for (const playing of [true, false]) {
      const cases = ["known", "unknown", "45", "46"];
      if (playing) cases.push("first", "break");
      for (const scenario of cases) {
        const doubtful = scenario === "unknown";
        const early = scenario === "first" || scenario === "break";
        const scores = Number(scenario) || 0;
        const status =
          scenario === "break" ? "half_time" : playing ? "in_play" : "finished";
        const label = [width, status, scenario].join("-");
        const page = await browser.newPage({
          locale: "fr",
          viewport: { width, height: 900 },
        });
        await page
          .context()
          .addCookies([{ name: "vega.lang", value: "fr", url: origin }]);
        await page.addInitScript(() => {
          localStorage.setItem(
            "vega.consent.v1",
            JSON.stringify({
              measurement: false,
              at: new Date().toISOString(),
            }),
          );
        });
        page.on("pageerror", (e) => failures.push([label, e.message]));
        const timeUtc = new Date(
          Date.now() - (playing ? 68 : 150) * 60000,
        ).toISOString();
        const match = {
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
          coverage: { events: true },
          summaryVersion: 1,
        };
        // Deliberately shuffled. Both 46' changes have the same minute.
        const actions = [
          ["substitution", 46, null, "Dupont"],
          ["yellow_card", 49, "first_half", "Perrin"],
          scores
            ? ["goal", scores, "second_half", "Dupont"]
            : [
                "goal",
                doubtful ? 46 : 23,
                doubtful ? null : "first_half",
                "Roux",
              ],
          ["substitution", 46, "first_half", "Mercier"],
          ["substitution", 45, null, "Laurent", 3],
          ["yellow_card", 48, "second_half", "Girard"],
        ];
        if (early) actions.pop(); // No second-half card yet.
        const events = actions.map(
          ([type, minute, period, playerName, minuteAdded], i) => ({
            seq: i + 1,
            revision: i + 1,
            type,
            minute,
            period,
            minuteAdded: minuteAdded ?? null,
            teamId: home.id,
            player: "p_" + playerName,
            playerName,
            relatedPlayerName: type === "substitution" ? "Sortant " + i : null,
            cancelled: false,
          }),
        );
        const live = {
          match: id,
          status,
          revision: events.length,
          minute: early ? 49 : 48,
          period: early
            ? scenario === "first"
              ? "first_half"
              : null
            : "second_half",
          score: { home: 1, away: 0 },
          homeTeam: home.id,
          awayTeam: away.id,
          kickoffAt: timeUtc,
          updatedAt: new Date().toISOString(),
          families: { score: "live", events: "live", stats: "live" },
          events,
        };
        const stored = events.map((e) => ({
          team_id: e.teamId,
          event_type: e.type.replace("_", ""),
          minute: e.minute,
          minute_added: e.minuteAdded,
          period: e.period,
          player: {
            id: e.relatedPlayerName || e.playerName,
            name: e.relatedPlayerName || e.playerName,
          },
          sub_in_player: e.relatedPlayerName
            ? { id: e.playerName, name: e.playerName }
            : null,
        }));
        await page.route("**/api/rankings/match*", (r) => send(r, {}, 404));
        await page.route("**/api/forecasts/live*", (r) => send(r, {}, 404));
        await page.route("**" + path + "**", (route) => {
          const key = new URL(route.request().url()).pathname.slice(
            path.length,
          );
          if (key === "summary")
            return send(route, { data: { state: "ready", match } });
          if (key === "events")
            return send(route, { data: { match_id: id, events: stored } });
          if (key === "lineups")
            return send(route, {
              data: {
                home: {
                  confirmed: true,
                  starters: [
                    { player_id: "p_start", name: "Roux", x: 0.5, y: 0.5 },
                  ],
                  subs: ["Laurent", "Mercier", "Dupont"].map((name) => ({
                    player_id: "p_" + name,
                    name,
                  })),
                },
              },
            });
          return send(route, {}, 404);
        });
        await page.route("**/live/config*", (r) =>
          send(r, {
            enabled: playing,
            http: host,
            realtime: host,
            key: "fixture",
          }),
        );
        await page.route("**/live/scores*", (r) =>
          send(r, { matches: playing ? { [id]: live } : {} }),
        );
        await page.route("**/live/matches/" + id + "*", (r) => send(r, live));
        await page.routeWebSocket("wss://" + host + "/**", () => {});
        await page.goto(new URL("/matchs/?id=" + id, origin).href);
        if (playing)
          await page
            .locator("[data-live-timeline-toggle]")
            .click({ timeout: 10000 });
        const panel = page.locator(
          playing ? "[data-live-timeline]" : "[data-match-timeline]",
        );
        const breakRow = playing ? "[data-marker=half_time]" : "h3";
        await panel
          .locator("[data-event]")
          .nth(actions.length - 1)
          .waitFor({ timeout: 8000 });
        const rows = await panel
          .locator("[data-event], " + breakRow)
          .allTextContents();
        if (playing) rows.reverse();
        const middle = rows.findIndex((s) => /mi-temps/i.test(s));
        if (out && scenario === "known")
          await panel.screenshot({
            path: join(out, label + ".png"),
            animations: "disabled",
          });
        if (early || (playing && scenario === "known")) {
          await page.locator("[data-live-timeline-toggle]").click();
          await page.getByRole("tab", { name: "Compositions" }).click();
          const subs = page
            .locator(".match-lineups-view")
            .getByText(/^(Dupont|Laurent)$/);
          await subs.nth(1).waitFor({ timeout: 8000 });
          const order = await subs.allTextContents();
          if (order.join() !== (early ? "Dupont,Laurent" : "Laurent,Dupont"))
            failures.push([label, "line-up", order]);
        }
        if (early) {
          if (
            middle !== (scenario === "first" ? -1 : actions.length) ||
            rows.findIndex((s) => s.includes("Dupont")) >=
              rows.findIndex((s) => s.includes("Laurent"))
          )
            failures.push([label, rows]);
          await page.close();
          continue;
        }
        const first = rows.slice(0, middle).join(" ");
        const second = rows.slice(middle + 1).join(" ");
        if (
          rows.length !== actions.length + 1 ||
          middle < 0 ||
          (doubtful
            ? /\d/.test(rows[middle])
            : !rows[middle].includes(scores ? "0–0" : "1–0")) ||
          !first.includes("Mercier") ||
          !first.includes("Perrin") ||
          !first.includes("Laurent") ||
          !second.includes("Dupont") ||
          !second.includes("Girard") ||
          second.indexOf("Dupont") > second.indexOf("Girard")
        )
          failures.push([label, rows]);
        if (scores) {
          const substitutions = playing ? "substitution" : "sub";
          const kinds = await panel
            .locator("[data-event]")
            .evaluateAll((nodes) =>
              nodes
                .filter((n) => n.textContent.includes("Dupont"))
                .map((n) => n.dataset.event),
            );
          if (playing) kinds.reverse();
          if (kinds.join() !== [substitutions, "goal"].join())
            failures.push([label, kinds]);
          if (!playing) {
            await page.goto(
              new URL("/matchs/?id=" + id + "&view=board", origin).href,
            );
            const buttons = page
              .locator("li button:has(i[data-kind])")
              .filter({ hasText: "Dupont" });
            await buttons.nth(1).waitFor({ timeout: 8000 });
            const board = await buttons
              .locator("i")
              .evaluateAll((nodes) => nodes.map((i) => i.dataset.kind));
            if (board.join() !== "change,goal")
              failures.push([label, "replay", board]);
          }
        }
        await page.close();
      }
    }
  }
} finally {
  await browser.close();
}
assert.deepEqual(failures, []);
