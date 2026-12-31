// The chart of an answer (/assistant): src/services/assistant-chart.js, over the lines of backend/assistant's chart.mjs.
//  G6 a total is also ranked by 90 minutes only when the chart holds every player; otherwise it is said, never ranked.
//  G7 raising the minutes never empties the chart, and never shows as « the best » lines that a part of a list cannot tell.
//  G8 one number of decimals for a measure; the same order at the same figure, whatever the order the lines came in.
//  G10 the shared picture: nothing written past its edge, its line of facts cut between two facts, a readable file name.
//  G11 a comparison: the highest figure of each criterion, unknown ones apart; a figure under zero has no bar elsewhere.
//  G9 every measure and round the tools can send has its words, in every language.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { ROWS_SHOWN, bestOf, digitsOf, highestOf, isComparison, linesOf, measuresOf, minutesOf, shiftOf } from "../dashboard/frontend/src/services/assistant-chart.js";
import { fileNameOf, fit, wrap } from "../dashboard/frontend/src/services/chart-image.js";
import { assistantCopy } from "../dashboard/frontend/src/i18n/assistant-server.js";
import { SUPPORTED_LANGUAGES } from "../dashboard/frontend/src/i18n/config.js";

const line = (name, minutes, ...values) => ({ name, minutes, matches: 3, values });
const goals = (rows, extra = {}) => ({ measures: [{ key: "goals", base: "total" }], isWhole: true, rows, ...extra });
const SCORERS = [line("Durand", 422, 6), line("Kern", 360, 4), line("Diaz", 359, 3), line("Kova", 437, 3), line("Havel", 144, 2)];
const names = (lines) => lines.map(({ row }) => row.name);

test("G6 by 90 minutes, only over every player", () => {
  const [total, per90] = measuresOf(goals(SCORERS));
  assert.deepEqual([per90.base, per90.isRanked], ["per90", true]);
  assert.equal(per90.valueOf(SCORERS[4]), 1.25);
  assert.deepEqual(names(linesOf(SCORERS, per90)), ["Durand", "Havel", "Kern", "Diaz", "Kova"]);
  assert.deepEqual(names(linesOf(SCORERS, total)), ["Durand", "Kern", "Diaz", "Kova", "Havel"]);
  assert.equal(measuresOf(goals(SCORERS, { isWhole: false }))[1].isRanked, false);
  // Not for a share, a figure already by 90 minutes, or a line whose minutes are unknown.
  for (const chart of [goals([...SCORERS, { name: "X", values: [1] }]), { ...goals(SCORERS), measures: [{ key: "passAccuracy", unit: "percent" }] }, { ...goals(SCORERS), measures: [{ key: "goals", base: "per90" }] }])
    assert.equal(measuresOf(chart).length, 1);
});

test("G7 the minutes a reader can ask for", () => {
  assert.deepEqual(minutesOf(goals(SCORERS, { minutes: 34 })), { min: 34, max: 360, step: 1 });
  assert.equal(linesOf(SCORERS, measuresOf(goals(SCORERS))[0], 360).length, 3);
  const many = Array.from({ length: 100 }, (_, i) => line(`J${i}`, 3000 - i * 20, 40 - i / 4));
  const range = minutesOf(goals(many, { isWhole: false }));
  assert.equal(linesOf(many, measuresOf(goals(many))[0], range.max).length, ROWS_SHOWN);
  assert.deepEqual([range.min, range.step, (range.max - range.min) % range.step], [0, 10, 0]);
  // Nothing to choose: everybody played as much, or nobody's minutes are known (a projection).
  assert.equal(minutesOf(goals([line("A", 90, 1), line("B", 90, 1), line("C", 90, 1)], { minutes: 90 })), null);
  assert.equal(minutesOf(goals([{ values: [1] }, { values: [2] }, { values: [3] }])), null);
});

test("G8 the figures of a measure are written alike, and ties keep their order", () => {
  const [total, per90] = measuresOf(goals(SCORERS));
  assert.deepEqual([digitsOf(SCORERS, total), digitsOf(SCORERS, per90)], [0, 2]);
  const share = { unit: "percent", valueOf: (row) => row.values[0] };
  assert.equal(digitsOf([line("A", 1, 61.2), line("B", 1, 9), line("C", 1, null)], share), 1);
  assert.deepEqual(names(linesOf([...SCORERS].reverse(), total)), names(linesOf(SCORERS, total)));
  assert.deepEqual(names(linesOf([line("A", 1, null), line("B", 1, 2)], share)), ["B"]);
});

test("G9 the words of every measure and round", async () => {
  const tools = await Promise.all([import("../backend/assistant/src/tools/players.mjs"), import("../backend/assistant/src/tools/inputs.mjs"), import("../backend/assistant/src/tools/recruiter.mjs")]).catch((error) => {
    if (error.code === "ERR_MODULE_NOT_FOUND") return null;
    throw error;
  });
  if (!tools) return;
  const [{ METRICS }, { round }, { CRITERIA }] = tools;
  for (const lang of SUPPORTED_LANGUAGES) {
    const { chart } = assistantCopy(lang);
    const core = JSON.parse(fs.readFileSync(new URL(`../dashboard/frontend/public/i18n/core/${lang}.json`, import.meta.url), "utf8"));
    for (const key of new Set([...Object.values(METRICS), ...Object.values(CRITERIA)])) assert.ok(chart.measures[key] ?? core[`metrics.${key}`], `${lang} ${key}`);
    assert.deepEqual(Object.keys(chart.rounds), round.options, lang);
  }
});

test("G10 the shared picture's words", () => {
  const width = (text) => [...text].length;
  assert.equal(fit("Durand", 6, width), "Durand");
  assert.equal(fit("Jean Durand", 6, width), "Jean…");
  assert.ok(width(fit("🇫🇷🇫🇷🇫🇷🇫🇷", 5, width)) <= 5);
  const plain = (lines) => lines.map((line) => line.replaceAll("\u00a0", " "));
  assert.deepEqual(plain(wrap("Ligue 1 · 2026/2027 · 34 minutes au moins", 24, width)), ["Ligue 1 · 2026/2027 ·", "34 minutes au moins"]);
  // A fact longer than the line is cut between its words.
  assert.deepEqual(plain(wrap("Ligue 1 · à partir des quarts de finale", 16, width)), ["Ligue 1 · à", "partir des", "quarts de finale"]);
  assert.deepEqual(wrap("Buts", 16, width), ["Buts"]);
  assert.equal(fileNameOf("Buts", "Ligue 1 · 2026/2027 · à partir des quarts"), "agonetic-buts-ligue-1-2026-2027-a-partir-des-quarts.png");
  assert.match(fileNameOf("Голы", "x".repeat(20), "mots ".repeat(40)), /^agonetic-голы-x{20}(-mots)+\.png$/u);
  assert.ok(fileNameOf("mots ".repeat(40)).length <= 84);
});

test("G11 a comparison", () => {
  const rows = [{ name: "A", values: [0.4, -0.1, null], ranks: [80, 20, null] }, { name: "B", values: [0.6, -0.3, null], ranks: [90, 5, null] }];
  const chart = { measures: [{ key: "goals", base: "per90" }, { key: "finishingDelta", base: "per90" }, { key: "xa", base: "per90" }], rows, isWhole: false };
  assert.deepEqual([isComparison(chart), isComparison(goals(SCORERS)), isComparison({ rows: [] })], [true, false, false]);
  assert.deepEqual(bestOf(chart), [0.6, -0.1, null]);
  // Where a comparison is drawn as bars (the applications' cards), what goes under zero is left out unless it is all there is.
  assert.deepEqual(measuresOf(chart).map((one) => one.key), ["goals", "xa"]);
  assert.equal(measuresOf({ ...chart, measures: [chart.measures[1]], rows: rows.map((row) => ({ ...row, values: [row.values[1]] })) }).length, 1);
});

test("X11 « et si »: the line of before is on the same scale as the bar, and any other chart has none", () => {
  const shift = { measures: [{ key: "champion", unit: "percent" }, { key: "projectedPoints" }], isWhole: false, rows: [{ name: "Marseille", values: [4, 62.4], before: [1.5, 57.8] }, { name: "Paris", values: [80, 82.9], before: [91, 83.2] }] };
  const [title, points] = measuresOf(shift);
  const lines = linesOf(shift.rows, title);
  assert.deepEqual(lines.map(({ row, value, was }) => [row.name, value, was]), [["Paris", 80, 91], ["Marseille", 4, 1.5]]);
  // The favourite falls: the longest is what he had.
  assert.equal(highestOf(lines), 91);
  assert.equal(highestOf(linesOf(shift.rows, points)), 83.2);
  assert.equal(highestOf(linesOf(SCORERS, measuresOf(goals(SCORERS))[0])), 6);
  assert.equal(highestOf([]), 1);
  // Two figures that read the same are one, and a whole figure after a decimal one keeps the decimal.
  const read = (value) => value.toFixed(digitsOf(shift.rows, title));
  assert.deepEqual(shift.rows.map((row) => shiftOf(title, row, read)), ["1.5 → 4.0", "91.0 → 80.0"]);
  assert.equal(shiftOf(title, { values: [100], before: [99.96] }, read), "100.0");
  assert.equal(shiftOf(measuresOf(goals(SCORERS))[0], SCORERS[0], String), String(SCORERS[0].values[0]));
  assert.ok(linesOf(SCORERS, measuresOf(goals(SCORERS))[1]).every(({ was }) => was === undefined));
});

test("G9 the words of a scenario's chances", async () => {
  const scenarios = await import("../backend/assistant/src/tools/scenarios.mjs").catch((error) => {
    if (error.code === "ERR_MODULE_NOT_FOUND") return null;
    throw error;
  });
  if (!scenarios) return;
  for (const lang of SUPPORTED_LANGUAGES) {
    const { chart } = assistantCopy(lang);
    assert.ok(chart.shift, lang);
    for (const key of Object.values(scenarios.MEASURES)) assert.ok(chart.measures[key], `${lang} ${key}`);
  }
});

test("I9 every figure of a club's chart has its name in every language", async () => {
  const investigation = await import("../backend/assistant/src/tools/investigation.mjs").catch((error) => {
    if (error.code === "ERR_MODULE_NOT_FOUND") return null;
    throw error;
  });
  if (!investigation) return;
  const { SUBJECTS } = investigation;
  for (const lang of SUPPORTED_LANGUAGES) {
    const { measures, comparison } = assistantCopy(lang).chart;
    const core = JSON.parse(fs.readFileSync(new URL(`../dashboard/frontend/public/i18n/core/${lang}.json`, import.meta.url), "utf8"));
    for (const key of Object.values(SUBJECTS).flatMap(({ drawn }) => drawn)) assert.ok(measures[key] ?? core[`metrics.${key}`], `${lang} ${key}`);
    assert.match(comparison.clubs.note, /\{count\}/, lang);
    assert.match(comparison.clubs.better, /\{share\}/, lang);
  }
});
