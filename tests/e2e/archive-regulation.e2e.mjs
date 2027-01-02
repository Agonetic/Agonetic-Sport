// PLAYWRIGHT_CORE=... node tests/e2e/archive-regulation.e2e.mjs ORIGIN OUT
import assert from "node:assert/strict";
import { onScreens } from "./support/analysis-page.mjs";

const [, , root, out] = process.argv;
const year = new Date().getUTCFullYear() + 1;
const season = `${year}/${year + 1}`;
const meta = { version: "b".repeat(64) };
const common = {
  competitionId: "cup",
  competition: "Coupe",
  date: `${year}-10-17`,
  team1: "Weston-super-Mare AFC",
  team2: "Gainsborough Trinity",
  score: [2, 1],
  extra_time: [2, 1],
  notes: ["après prolongation"],
  hasGoals: true,
  goalCount: 3,
};
const games = [
  { key: "winner", regulation: [1, 1] },
  {
    key: "level",
    score: [0, 0],
    regulation: [0, 0],
    extra_time: [0, 0],
    notes: ["après prolongation", "tirs au but 10 – 9"],
    hasGoals: false,
    goalCount: 0,
  },
  { key: "unknown" },
  { key: "incomplete", regulation: [1, null] },
  { key: "conflict", regulation: [1, 2] },
  { key: "different-final", regulation: [1, 1], extra_time: [3, 1] },
  {
    key: "direct-kicks",
    score: [1, 1],
    regulation: [1, 1],
    extra_time: null,
    notes: ["tirs au but 3 – 2"],
  },
  { key: "ordinary", extra_time: null, notes: [] },
].map((game) => ({ ...common, ...game }));
const goals = [
  { minute: 17, team: common.team1, score: [1, 0] },
  { minute: 82, team: common.team2, score: [1, 1] },
  { minute: 109, team: common.team1, score: [2, 1] },
];
const failures = [];
await onScreens(root, out, async ({ page, open, $, name, act, capture }) => {
  const reply = (route, json) =>
    route.fulfill({
      headers: {
        "access-control-allow-origin": "*",
        "access-control-allow-headers": "*",
      },
      json,
    });
  await page.route("**/api/archives/index?*", (route) =>
    reply(route, { seasons: [{ id: season }] }),
  );
  await page.route("**/api/read/archive?*", (route) => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get("match") === "winner")
      return reply(route, {
        data: { season, match: { ...games[0], goals } },
        meta,
      });
    return reply(route, {
      data: { season, competitions: [], matches: games },
      pagination: { page: 1, pages: 1, total: games.length },
      meta,
    });
  });
  const clean = (s) => s.replace(/\s+/gu, " ").trim();
  const expect = (ok, text) => {
    if (!ok) failures.push(`${name} ${text}`);
  };
  await open("/archives/", { as: season.replace("/", "-") });
  const row = (key) => $(`[data-archive-match="${key}"]`);
  await row("winner").waitFor();
  await page.evaluate(() => document.fonts.ready);
  await capture("season");
  for (const [i, match] of games.entries()) {
    const result = row(match.key);
    assert.equal(
      clean(await result.locator(".archive-line-score-pill").innerText()),
      match.score.join(" – "),
    );
    const note = clean(
      (await result.locator(".historical-score-note").allInnerTexts()).join(
        " ",
      ),
    );
    for (const text of match.notes) assert.ok(note.includes(text), note);
    if (i < 2) {
      expect(
        note.includes(`90′ ${match.regulation.join(" – ")}`),
        `${match.key} missing regulation score in ${note}`,
      );
    } else assert.ok(!note.includes("90′"), match.key);
  }
  assert.equal(await row("level").locator("a").count(), 0);
  const clipped = await $(
    ".archive-line-team, .historical-score-note",
  ).evaluateAll((spans) =>
    spans
      .filter(
        (e) =>
          e.scrollWidth > e.clientWidth + 1 ||
          e.scrollHeight > e.clientHeight + 1,
      )
      .map((e) => e.innerText),
  );
  expect(!clipped.length, `clipped ${[...new Set(clipped)].join(", ")}`);
  for (const [selector, pattern] of [
    [".historical-score-note", "10\\s*–\\s*9"],
    [".archive-line-away", "Gainsborough"],
  ]) {
    const lines = await row("level")
      .locator(selector)
      .evaluate((element, source) => {
        const text = element.firstChild;
        const part = new RegExp(source).exec(text.textContent);
        const range = document.createRange();
        range.setStart(text, part.index);
        range.setEnd(text, part.index + part[0].length);
        return new Set([...range.getClientRects()].map((rect) => rect.top))
          .size;
      }, pattern);
    expect(lines === 1, `${pattern} split across lines`);
  }
  await act(row("winner").locator("a"));
  await $(".archive-match-notes").waitFor();
  await capture("match");
  assert.equal(
    clean(await $(".archive-scoreboard-score").innerText()),
    "2 – 1",
  );
  const notes = clean(await $(".archive-match-notes").innerText());
  assert.ok(notes.includes("après prolongation"));
  expect(
    notes.includes("90′ 1 – 1"),
    `detail missing regulation score in ${notes}`,
  );
  assert.deepEqual(await $(".archive-goal-minute").allTextContents(), [
    "17′",
    "82′",
    "109′",
  ]);
  assert.equal(new URL(page.url()).searchParams.get("av"), meta.version);
});
assert.deepEqual(failures, []);
