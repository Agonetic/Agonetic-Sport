import assert from "node:assert/strict";
import test from "node:test";
import { parsePlayerRead } from "../backend/api/src/routes/players.mjs";
import {
  advancedChips,
  advancedQuery,
  parseAdvanced,
} from "../dashboard/frontend/src/services/advanced-filters.js";
import { openPage } from "./support/drive-component.mjs";
import { React } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";

const named = (name) => (e) => e.props["aria-label"] === "filters." + name;
const button = (name) => (e) =>
  e.type === "button" && e.props.className?.includes(name);
const input = (e) => e.type === "input";
const edit = (value) => ({ target: { value } });

// FootballContext writes the URL synchronously. Two handlers from one draw
// therefore see different URL filters even before React renders the new props.
async function panel(t, query = "") {
  const page = openPage(t);
  let params = new URLSearchParams(query);
  const scope = {
    filters: { basis: "per90", advanced: parseAdvanced(params) },
    setFilters(change) {
      const next = change({
        ...scope.filters,
        advanced: parseAdvanced(params),
      });
      const fields = Object.entries(advancedQuery(next.advanced)).filter(
        ([, value]) => value,
      );
      params = new URLSearchParams(fields);
    },
  };
  const load = tree({
    "i18n/I18nProvider.jsx": { useI18n: () => ({ t: (key) => key }) },
    "hooks/FootballContext.jsx": {
      useFootballFilters: () => scope,
      useFootballData: () => ({
        compactMode: true,
        manifest: { capabilities: { playerScoreMin: true } },
      }),
    },
    "components/PlanGate.jsx": ({ children }) => children,
    "components/SelectPill.jsx": () => null,
    "components/Icon.jsx": () => null,
  });
  const { AdvancedPanel } = load("components/AdvancedFilters.jsx");
  const controls = await page.mount(AdvancedPanel);
  return {
    ...controls,
    read: () =>
      parsePlayerRead(
        new URLSearchParams(
          "season=2026/2027&leagues=all&depth=full&" + params,
        ),
      ),
    number: async () => {
      const { type, props } = controls.find(named("statMinAria"));
      return page.mount(type, props);
    },
  };
}

test("a blank draft restores the applied minimum on blur and zero stays a real threshold", async (t) => {
  const filters = await panel(t, "stats=goals:5");
  const field = await filters.number();
  const value = () => field.find(input).props.value;
  await field.fire(input, "onChange", edit(""));
  assert.equal(value(), "");
  await React.act(() => field.find(input).props.onBlur?.());
  assert.equal(value(), "5");
  assert.deepEqual(filters.read().conditions, [{ key: "goals", min: 5 }]);
  await field.fire(input, "onChange", edit("0"));
  assert.deepEqual(filters.read().conditions, [{ key: "goals", min: 0 }]);
  await filters.fire(button("advanced-remove"));
  assert.deepEqual(filters.read().conditions, []);
});

test("date edits use the latest opposite limit, allow equality and allow clearing", async (t) => {
  const filters = await panel(t, "from=2026-10-01&to=2027-01-31");
  const change = (key, value) =>
    filters.fire(named(key + "DateAria"), "onChange", edit(value));
  const bounds = () => [filters.read().from, filters.read().to];
  await change("to", "2026-12-10");
  await change("from", "2027-01-14");
  assert.deepEqual(bounds(), ["2026-10-01", "2026-12-10"]);
  await change("from", "2026-12-10");
  await change("to", "2026-12-09");
  assert.deepEqual(bounds(), ["2026-12-10", "2026-12-10"]);
  await change("to", "");
  await change("from", "2027-01-14");
  assert.deepEqual(bounds(), ["2027-01-14", ""]);
});

test("malformed date links cannot send invalid calendar days or a reversed range to the reader", () => {
  for (const [query, expected] of [
    ["from=2027-02-29&to=2027-03-01", ["", "2027-03-01"]],
    ["from=2028-02-29&to=0000-01-01", ["2028-02-29", ""]],
    ["from=2027-01-14&to=2026-12-10", ["", ""]],
  ]) {
    const { from, to } = parseAdvanced(new URLSearchParams(query));
    assert.deepEqual([from, to], expected);
  }
});

test("batching Add clicks never repeats a metric or exceeds the three-condition reader limit", async (t) => {
  const filters = await panel(t, "stats=goals:5");
  const add = filters.find(button("advanced-add")).props.onClick;
  add();
  add();
  const expected = [
    { key: "goals", min: 5 },
    { key: "assists", min: 1 },
    { key: "xg", min: 1 },
  ];
  assert.deepEqual(filters.read().conditions, expected);
  add();
  assert.deepEqual(filters.read().conditions, expected);
});

test("a second toggle from the same draw reverses the first", async (t) => {
  const filters = await panel(t);
  const toggle = filters.find((e) => e.key === "D" && e.type === "button").props
    .onClick;
  toggle();
  assert.deepEqual(filters.read().positions, ["D"]);
  toggle();
  assert.deepEqual(filters.read().positions, []);
});

test("a rapid second removal cannot remove a different condition at the same index", async (t) => {
  const filters = await panel(t, "stats=goals:5,assists:2");
  const remove = filters.find(button("advanced-remove")).props.onClick;
  remove();
  remove();
  assert.deepEqual(filters.read().conditions, [{ key: "assists", min: 2 }]);
});

test("a stale filter chip targets its statistic after another chip is removed", () => {
  const initial = parseAdvanced(
    new URLSearchParams("stats=goals:5,assists:2,xg:1"),
  );
  const [goals, assists] = advancedChips(initial);
  const after = goals.clear(initial);
  assert.deepEqual(goals.clear(after).conditions, after.conditions);
  assert.deepEqual(assists.clear(after).conditions, [{ key: "xg", min: 1 }]);
});

test("repeated URL metrics retain both thresholds but a stale callback cannot delete both", () => {
  for (const stats of [
    "goals:5,goals:2",
    "goals:2,goals:5",
    "goals:5,goals:5",
  ]) {
    const initial = parseAdvanced(new URLSearchParams({ stats }));
    assert.equal(advancedQuery(initial).stats, stats);
    for (const [index, chip] of advancedChips(initial).entries()) {
      const after = chip.clear(initial);
      assert.deepEqual(after.conditions, [initial.conditions[1 - index]]);
      assert.deepEqual(chip.clear(after).conditions, after.conditions);
    }
  }
});

test("stale metric menus cannot rename two statistics to the same one", async (t) => {
  const filters = await panel(t, "stats=goals:5,assists:2");
  const [first, second] = filters.all(
    (e) => e.props.className === "advanced-select-pill",
  );
  first.props.onChange("xg");
  second.props.onChange("xg");
  assert.deepEqual(filters.read().conditions, [
    { key: "xg", min: 5 },
    { key: "assists", min: 2 },
  ]);
});

test("segmented filters publish independent keys and keep their original captions", async (t) => {
  const filters = await panel(t);
  const groups = filters.all((e) => !!e.props.items);
  assert.deepEqual(
    groups.map((e) => e.props.label),
    ["filters.matchStatusAria", "filters.matchVenueAria", "filters.teamResult"],
  );
  assert.deepEqual(
    groups.map((e) => e.props.items[0]),
    Array(3).fill(["all", "filters.role.all"]),
  );
  for (const [i, key] of ["starter", "away", "draw"].entries())
    groups[i].props.onChange(key);
  const { role, venue, result } = filters.read();
  assert.deepEqual([role, venue, result], ["starter", "away", "draw"]);
});
