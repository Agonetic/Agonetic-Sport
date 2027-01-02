// PLAYWRIGHT_CORE=... node tests/e2e/match-probability-goal-clock.e2e.mjs ORIGIN OUT
// A finished cup match. The events count completed minutes and the shots
// use the published scoring minutes. The model still owns its observations.
import assert from "node:assert/strict";
import { onScreens } from "./support/analysis-page.mjs";

const [, , root, out] = process.argv;
const headers = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "*",
};
const failures = [];
await onScreens(root, out, async ({ page, open, name, capture }) => {
  const missing = (r) => r.fulfill({ status: 404, headers, json: {} });
  await page.route("**/api/rankings/match*", missing);
  const played = new Date(Date.now() - 3 * 3600000);
  for (const [i, scenario] of [
    "published",
    "other-scorer",
    "other-period",
    "far-apart",
    "red",
    "wrong-score",
    "no-period",
    "own",
    "wrong-draw",
    "sent-off",
    "no-forecast-period",
    "adjacent",
    "adjacent-shift",
    "adjacent-red",
    "unknown-half",
    "pressure-only",
  ].entries()) {
    const id = "m_v0970" + String(180 + i);
    const home = { id: "t_41iFW3", name: "Domicile", score: 1 };
    const away = { id: "t_0tnX1I", name: "Extérieur", score: 2 };
    const match = {
      id,
      home,
      away,
      status: "finished",
      timeUtc: played.toISOString(),
      date: played.toISOString().slice(0, 10),
      season: String(played.getUTCFullYear()),
      leagueId: "l_4fFAUG",
      league: "Coupe",
      coverage: { events: true, shots: true },
      summaryVersion: 1,
      shots: [],
      stats: [],
      extraTime: true,
      regulation: [1, 1],
    };
    const events = ["FirstHalf", "SecondHalf", "ExtraTime"].map(
      (period, n) => ({
        period,
        team_id: n === 0 ? home.id : away.id,
        player: { id: "p_roux" + n, name: ["Blanc", "Vert", "Roux"][n] },
        event_type: "goal",
        minute: [13, 95, 104][n],
      }),
    );
    const periods = events.map(({ period, ...e }, n) => ({
      period,
      shots: [
        {
          ...e,
          id: n + 1,
          minute: e.minute + 1,
          event_type: "Goal",
          situation: "RegularPlay",
        },
      ],
    }));
    const model = [
      { kind: "goal", side: "home", minute: 13, added: 0 },
      { kind: "goal", side: "away", minute: 90, added: 5 },
      { kind: "goal", side: "away", minute: 104, added: 0 },
    ];
    if (scenario === "other-scorer")
      events[2].player = { id: "p_autre", name: "Autre" };
    if (scenario === "other-period") events[2].period = "SecondHalf";
    if (scenario === "no-period") events[2].period = null;
    if (scenario === "far-apart") periods[2].shots[0].minute = 107;
    if (scenario === "red")
      model.push({ kind: "red", side: "home", minute: 105, added: 0 });
    if (scenario === "sent-off")
      events.push({ ...events[2], event_type: "secondyellow", minute: 105 });
    if (scenario === "own")
      for (const goal of [events[2], periods[2].shots[0]])
        Object.assign(goal, { team_id: home.id, is_own_goal: true });
    if (scenario === "wrong-draw") match.regulation = [2, 2];
    if (scenario === "unknown-half")
      periods[0].period = events[0].period = "Unassigned";
    const points = Array.from({ length: 121 }, (_, minute) => ({
      minute,
      score: [
        Number(minute >= 13),
        Number(minute >= 90) + Number(minute >= 104),
      ],
      home: minute < 13 ? 0.31 : minute < 90 ? 0.62 : minute < 104 ? 0.32 : 0,
      draw: minute < 13 ? 0.29 : minute < 90 ? 0.25 : minute < 104 ? 0.35 : 0,
      away:
        minute < 13
          ? 0.4
          : minute < 90
            ? 0.13
            : minute < 104
              ? 0.33
              : minute === 104
                ? 0.81
                : 1,
    }));
    points[104].home = 0.07;
    points[104].draw = 0.12;
    if (scenario === "wrong-score") points[104].score = [2, 1];
    if (scenario === "adjacent-red")
      model.push({ kind: "red", side: "home", minute: 15, added: 0 });
    if (scenario === "adjacent" || scenario === "adjacent-shift") {
      Object.assign(model[1], { minute: 15, added: 0 });
      Object.assign(events[1], { minute: 15, period: "FirstHalf" });
      periods[1].period = "FirstHalf";
      periods[1].shots[0].minute = scenario === "adjacent" ? 15 : 16;
      Object.assign(points[14], { home: 0.66, draw: 0.21 });
      for (const p of points.slice(15, 90))
        Object.assign(p, { score: [1, 1], home: 0.32, draw: 0.35, away: 0.33 });
    }
    const answer = {
      match: id,
      status: "finished",
      extraTime: true,
      model: { version: 1 },
      points,
      events: model,
    };
    const source = {
      summary: { state: "ready", match },
      events: { match_id: id, events },
      shots: { match_id: id, periods },
    };
    if (["published", "pressure-only", "other-scorer"].includes(scenario)) {
      match.coverage.momentum = true;
      source.momentum = {
        match_id: id,
        points: [13, 14, 15, 51, 90, 90.5, 91, 104, 105, 106, 120].map(
          (minute, i) => ({ minute, value: i % 2 ? 17 : -42 }),
        ),
      };
    }
    if (scenario === "no-forecast-period") delete answer.extraTime;
    const path = "/api/matches/" + id + "/";
    const eventRead = page.waitForResponse(
      (r) => new URL(r.url()).pathname === path + "events",
    );
    let reads = 0;
    await page.route("**" + path + "**", (r) => {
      const data =
        source[new URL(r.request().url()).pathname.slice(path.length)];
      if (data === source.events && r.request().method() === "GET") reads++;
      return data ? r.fulfill({ headers, json: { data } }) : missing(r);
    });
    await page.route("**/api/forecasts/live?match=" + id, (r) =>
      scenario === "pressure-only"
        ? missing(r)
        : r.fulfill({ headers, json: answer }),
    );
    await open("/matchs/", { id });
    await eventRead;
    const zoom = page.locator(".ms-zoom");
    const pressure = async () => {
      if (scenario !== "pressure-only")
        await page.locator(".ms-chart-select").selectOption("momentum");
      await page
        .locator(".ms-story [data-plot=momentum] [data-shot]")
        .nth(2)
        .waitFor({ state: "attached" });
      await page.locator(".ms-story .ms-odds").click();
      const markers = zoom.locator("[data-chart=momentum] [data-goal] text");
      await markers.nth(2).waitFor({ state: "attached", timeout: 7000 });
      const stamps = (await markers.allTextContents()).map(
        (s) => s.trim().split("′")[0],
      );
      const expected =
        scenario === "other-scorer" ? "13/90+5/104" : "14/90+6/105";
      if (stamps.join("/") !== expected)
        failures.push([name, scenario, "pressure", stamps]);
      if (scenario === "published") await capture("clock-pressure");
      await page.keyboard.press("Escape");
      await zoom.waitFor({ state: "detached" });
    };
    if (scenario === "pressure-only") {
      await pressure();
      continue;
    }
    const plot = page.locator(".ms-story [data-plot=probability]");
    await plot
      .locator("[data-shot]")
      .nth(2)
      .waitFor({ state: "attached", timeout: 10000 });
    const banner = await page.locator(".ms-banner").innerText();
    const impacts = await plot.locator("[data-shot][data-change]").count();
    await page.locator(".ms-story .ms-odds").click();
    const goals = zoom.locator("[data-goal-list]");
    await goals.waitFor({ timeout: 5000 });
    const at = await goals.locator("b").allTextContents();
    const text = await goals.innerText();
    const changes = await zoom
      .locator("[data-goal-line]")
      .evaluateAll((lines) => lines.map((l) => Number(l.getAttribute("x1"))));
    if (scenario === "published" || scenario === "no-forecast-period") {
      if (scenario === "published") await capture("clock-zoom");
      for (const minute of ["14′", "90+6′", "105′"])
        assert.ok(banner.includes(minute), banner);
      if (at.join("/") !== "14′ 1–0/90+6′ 1–1/105′ 1–2")
        failures.push([name, "zoom", at]);
      if (!/33\s*→\s*81/.test(text)) failures.push([name, "model", text]);
      if (impacts !== 3) failures.push([name, "summary changes", impacts]);
      const relative = (changes[2] - changes[1]) / (changes[1] - changes[0]);
      if (Math.abs(relative - 15 / 76) > 0.001)
        failures.push([name, "markers", changes]);
      const svg = zoom.locator("[data-chart=win-probability]");
      const box = await svg.boundingBox();
      const tick = (changes[1] - changes[0]) / 76;
      for (const [x, label, away] of [
        [changes[1], "90+6′ · 1–1", 33],
        [changes[2] - tick, "104′ · 1–1", 33],
        [changes[2], "105′ · 1–2", 81],
      ]) {
        await svg.dispatchEvent("pointermove", {
          clientX: box.x + x,
          clientY: box.y + 60,
        });
        const readout = zoom.locator("[data-readout]");
        await readout
          .getByText(label, { exact: true })
          .waitFor({ timeout: 2500 });
        const head = await readout.locator("p").innerText();
        const value = await zoom
          .locator("[data-readout] dd")
          .last()
          .innerText();
        if (head !== label || parseInt(value, 10) !== away)
          failures.push([name, "cursor", label, head, value]);
      }
      await page.keyboard.press("Escape");
      await zoom.waitFor({ state: "detached" });
      if (scenario === "published") await pressure();
      await page.getByRole("tab", { name: "Tableau" }).click();
      await page
        .getByText("Fin du match", { exact: true })
        .waitFor({ timeout: 7000 });
      const shown = await page.locator("dd").allTextContents();
      if (!shown.some((v) => /33\s*→\s*81/.test(v)))
        failures.push([name, "board", shown]);
      await page.getByRole("tab", { name: "Analyses" }).click();
      const path = page.locator("[data-tool=check] .tool-goals");
      const models = page.locator('[data-topic="models"]');
      await models.or(path).first().waitFor({ timeout: 8500 });
      if (!(await path.isVisible())) await models.click();
      await path.waitFor({ timeout: 7500 });
      const result = await path.innerText();
      if (
        !result.includes("14′") ||
        !result.includes("90+6′") ||
        result.includes("105′") ||
        !(await page
          .locator('[data-tool=check] [data-side="draw"][data-real]')
          .count())
      )
        failures.push([name, "regulation", result]);
      assert.equal(reads, 1);
      if (scenario !== "published") continue;
      await open("/matchs/#models", { id, view: "analyses" });
      await path.waitFor({ timeout: 7500 });
      try {
        await path
          .getByText("90+6′", { exact: true })
          .waitFor({ timeout: 3000 });
      } catch {
        failures.push([name, "direct", await path.innerText(), reads]);
      }
      if (reads > 2) failures.push([name, "duplicate reads", reads]);
    } else if (scenario === "own") {
      if (at.at(-1) !== "105′ 1–2" || impacts !== 3)
        failures.push([name, "own", at, impacts]);
    } else if (at.at(-1) !== "104′ 1–2") {
      failures.push([name, scenario, at]);
    } else if (scenario === "other-scorer") {
      await page.keyboard.press("Escape");
      await zoom.waitFor({ state: "detached" });
      await pressure();
    }
  }
});
assert.deepEqual(failures, []);
