import test from "node:test";
import assert from "node:assert/strict";
import { defaultI18nStub, React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const match = { home: { name: "Home" }, away: { name: "Away" } };
const view = {
  length: 120,
  added: [0, 0, 3],
  actions: [
    { side: "home", minute: 82, xt: 1 },
    { side: "home", minute: 89.999, xt: 2, entry: true },
    { side: "away", minute: 111, xt: 4 },
  ],
  markers: [
    { side: "away", minute: 111, at: 6660, period: 4, kind: "red", name: "B" },
  ],
};

async function chart(t) {
  const page = await mount(t);
  const ui = {};
  const { Momentum } = tree({
    react: {
      ...React,
      createElement(type, props, ...children) {
        if (type === "input") ui.slider = props;
        if (props?.["data-span"] === 5) ui.short = props.onClick;
        if (props?.["data-metric"] === "entries") ui.entries = props.onClick;
        if (type === "path" && props["data-club"] === "home") ui.area = props.d;
        if (props?.className === "vx-events")
          ui.events = React.Children.toArray(children);
        if (props?.title === "window")
          ui.xt = props.figures.find(([key]) => key === "xt").slice(1, 3);
        return React.createElement(type, props, ...children);
      },
    },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "components/HomeCommon.jsx": { clubLabel: (name) => name },
    "components/Hint.jsx": { Hint: () => null },
    "components/MatchStudio.jsx": { TeamKey: () => null },
    "components/MatchPhases.jsx": {},
  })("components/MatchLens.jsx");
  return {
    ui,
    act: page.act,
    show: (props) =>
      page.render(React.createElement(Momentum, { match, view, ...props })),
  };
}

test("the cursor selects a minute without scanning the match again", async (t) => {
  const { ui, show, act } = await chart(t);
  let reads = 0;
  const actions = view.actions.map(({ minute, ...action }) => ({
    ...action,
    get minute() {
      reads++;
      return minute;
    },
  }));
  await show({ view: { ...view, actions } });
  assert.ok(reads > 0);
  reads = 0;
  await act(() => ui.slider.onChange({ target: { value: "90" } }));
  assert.deepEqual(ui.xt, [3, 0]);
  await act(() => ui.events[0].props.onClick());
  assert.equal(ui.slider.value, 112);
  assert.deepEqual(ui.xt, [0, 4]);
  assert.equal(reads, 0);
});

test("the replay limit, span, metric and match data still change the curve", async (t) => {
  const { ui, show, act } = await chart(t);
  await show({ maxTime: 120 });
  assert.equal(ui.events.length, 1);
  await show({ maxTime: 90 });
  assert.equal(ui.events.length, 0);
  assert.deepEqual(ui.xt, [3, 0]);
  await act(ui.short);
  assert.deepEqual(ui.xt, [2, 0]);
  const threat = ui.area;
  await act(ui.entries);
  assert.notEqual(ui.area, threat);
  const entries = ui.area;
  await show({ view: { ...view, actions: [] }, maxTime: 90 });
  assert.notEqual(ui.area, entries);
  assert.deepEqual(ui.xt, [0, 0]);
});
