import test from "node:test";
import assert from "node:assert/strict";
import { React, defaultI18nStub } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { openPage } from "./support/drive-component.mjs";
import * as plan from "../dashboard/frontend/src/services/plan-access.js";

test("an open player period closes when a plan or tab stops offering dates", async t => {
  const page = openPage(t);
  let level = 2;
  const { default: Filters } = tree({
    "hooks/useAccount.js": { useAccount: () => ({ status: "signed-in", level }) },
    "hooks/manifest-context.js": {},
    "services/plan-access.js": { ...plan, paywallMode: () => "on" },
    "hooks/FootballContext.jsx": { useFootball: () => ({ filters: { advanced: { from: "2026-03-01" } } }) },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "components/PlanGate.jsx": { PlanPill: ({ children }) => children },
    "components/SeasonSelect.jsx": () => null,
    "components/Icon.jsx": () => null,
    "services/player-season-ahead.js": {},
  })("components/PlayerProfileFilters.jsx");
  const view = await page.mount(Filters);
  const toggle = el => el.type === "button" && el.props["aria-controls"];
  const dates = () => view.all(el => el.type === "input").map(el => el.props.value);
  for (const [next, period] of [[1,true], [null,true], [2,false]]) {
    await view.fire(toggle);
    assert.deepEqual(dates(), ["2026-03-01", ""]);
    level = next;
    await view.render({ period });
    assert.equal(view.has(toggle), false);
    assert.deepEqual(dates(), []);
    level = 2;
    await view.render({});
    assert.equal(view.find(toggle).props["aria-expanded"], false);
    assert.deepEqual(dates(), []);
  }
  await view.fire(toggle);
  await React.act(() => page.window.document.emit("keydown", { key: "Escape" }));
  assert.deepEqual(dates(), []);
});
