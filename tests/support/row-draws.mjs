import { React } from "./render-component.mjs";

/** Keep one child for the visit. Each context change wakes only that context’s readers. */
export function rowDraws(t, now, names) {
  t.mock.timers.enable({ apis: ["Date", "setTimeout", "setInterval"], now });
  const contexts = Object.fromEntries(names.map((name) => [name, React.createContext(null)]));
  const read = (name) => () => React.useContext(contexts[name]);
  let drawn = [];
  const note = (match, score) => drawn.push([match, score]);
  function watch(page, element, state) {
    const change = async (next) => {
      drawn = [];
      state = { ...state, ...next };
      await page.render(
        Object.entries(state).reduce(
          (inner, [name, value]) => React.createElement(contexts[name].Provider, { value }, inner),
          element,
        ),
      );
      return drawn;
    };
    const act = async (work) => {
      drawn = [];
      await page.act(work);
      return drawn;
    };
    const tick = (ms) => act(() => t.mock.timers.tick(ms));
    return { change, act, tick, state: () => state };
  }
  return { read, note, watch };
}
