// The coloured bar of a European or relegation place is a shadow on the row's first cell (styles.css). On a match page,
// the first row after « … » had its shadows replaced by its separating line: Atlético, 3rd, had no bar between two that do.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { sectionStyles } from "../dashboard/frontend/src/components/match-section-styles.js";

const css = readFileSync(new URL("../dashboard/frontend/src/styles.css", import.meta.url), "utf8") + sectionStyles;
const rules = [...css.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{([^{}]*)\}/g)].flatMap(([, selectors, body]) => {
  const shadow = /(?:^|;)\s*box-shadow\s*:\s*([^;]+)/.exec(body)?.[1].trim();
  return shadow ? selectors.split(",").map((selector) => ({ selector: selector.trim(), shadow })) : [];
});

const PART = /\.([\w-]+)|\[([\w-]+)(?:="?([^"\]]*)"?)?\]|:([\w-]+)|\*|^[a-z]+/g;
const is = (step, node) =>
  step.replace(PART, "") === "" &&
  [...step.matchAll(PART)].every(([part, name, attribute, value, pseudo]) =>
    name ? node.class === name
      : attribute ? attribute in node && (value === undefined || node[attribute] === value)
        : pseudo ? pseudo === "first-child" && node.first
          : part === "*" || part === node.tag);
/** Whether a selector made of tags, classes, attributes, spaces and « > » reaches the last of `line`, a cell under its parents. */
function reaches(selector, line) {
  const steps = selector.replace(/\s*>\s*/g, " > ").split(/\s+/);
  const from = (step, at) => {
    if (step < 0) return true;
    if (steps[step] === ">") return at >= 0 && is(steps[step - 1], line[at]) && from(step - 2, at - 1);
    for (let i = at; i >= 0; i--) if (is(steps[step], line[i]) && from(step - 1, i - 1)) return true;
    return false;
  };
  return is(steps.at(-1), line.at(-1)) && from(steps.length - 2, line.length - 2);
}
const weight = (selector) => (selector.match(/[.[:]/g) || []).length * 100 + (selector.match(/(?:^|[\s>])[a-z]+/g) || []).length;
/** The shadow a browser keeps for the first cell of a row of a match page's standings: the heaviest rule, the last at equal weight. */
const drawn = (row) => {
  const line = [{ tag: "div", class: "match-detail", "data-summary": "" }, { tag: "table", class: "standings-table" }, { tag: "tbody" }, { tag: "tr", ...row }, { tag: "td", first: true }];
  return rules.filter(({ selector }) => reaches(selector, line)).reduce((best, rule) => (weight(rule.selector) >= weight(best.selector) ? rule : best), { selector: "", shadow: "" }).shadow;
};

test("the row after a gap keeps the bar of its zone beside its separating line", () => {
  const bar = drawn({ "data-zone": "cl" });
  assert.match(bar, /^inset 3px 0 0 var\(--zone\)$/);
  const line = drawn({ "data-rank-gap": "true" });
  assert.match(line, /var\(--ms-line\)/);
  for (const more of [{}, { "data-followed": "true" }, { "data-match-team": "true" }]) {
    const both = drawn({ "data-zone": "cl", "data-rank-gap": "true", ...more });
    assert.ok(both.includes(bar) && both.includes(line), `${JSON.stringify(more)}: ${both}`);
  }
});
