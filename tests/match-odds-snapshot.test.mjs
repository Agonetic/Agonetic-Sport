import assert from "node:assert/strict";
import test from "node:test";
import { setImmediate as turn } from "node:timers/promises";
import { React } from "./support/render-component.mjs";
import { drawn } from "./support/react-draw.mjs";
import { isUpcomingForOdds, useMatchOdds } from "../dashboard/frontend/src/services/forecasts.js";

const fixture = (id) => ({
  id, status: "not_started", timeUtc: new Date(Date.now() + 3600000).toISOString(),
  home: { id: "t_aaaaa1" }, away: { id: "t_aaaaa2" },
});
const prices = (match, price = 2) => ({
  match: match.id, homeId: match.home.id, awayId: match.away.id, kickoffAt: match.timeUtc,
  expiresAt: match.timeUtc, bookmakers: [{ key: "betclic_fr", home: price }],
});

// Drive a mounted preview through the shared client resource cache and HTTP transport.
function preview(t, first, answer) {
  const reads = [], draws = [];
  t.mock.method(globalThis, "fetch", async (url) => {
    reads.push(String(url));
    return Response.json(answer(reads.length));
  });
  function Preview({ match }) {
    const odds = useMatchOdds(match, isUpcomingForOdds(match));
    draws.push([match, odds?.bookmakers[0]?.home ?? null]);
    return null;
  }
  const element = (match) => React.createElement(Preview, { match });
  const { page, errors } = drawn(t, element(first));
  async function until(predicate) {
    const end = performance.now() + 1500;
    do {
      await turn();
      if (errors.length) throw errors[0];
      if (predicate()) return;
    } while (performance.now() < end);
    assert.fail(JSON.stringify({ reads, draws }));
  }
  return { reads, draws, until, show: (match) => page.render(element(match)) };
}

test("a corrected owner or kickoff never inherits prices from the page's warm cache", async (t) => {
  const first = fixture("m_aaaaa1");
  const second = { ...first, home: first.away, away: first.home };
  const third = { ...second, timeUtc: new Date(Date.parse(first.timeUtc) + 3600000).toISOString() };
  const { reads, draws, until, show } = preview(t, first, (n) => prices([first, second, third][n - 1], n + 1));
  await until(() => draws.at(-1)?.[1] === 2);
  for (const [fixture, price] of [[second, 3], [third, 4]]) {
    show(fixture);
    await until(() => draws.at(-1)?.[0] === fixture);
    assert.ok(draws.every(([m, shown]) => m !== fixture || shown === null || shown === price));
    await until(() => draws.at(-1)?.[1] === price);
  }
  assert.equal(reads.length, 3);
});

test("an open match loses its quote at the source kickoff, before the site's later one", async (t) => {
  const match = fixture("m_aaaaa2");
  const quoted = prices(match);
  const start = Date.now();
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: start });
  quoted.expiresAt = new Date(start + 30000).toISOString();
  const { draws, until } = preview(t, match, () => quoted);
  await until(() => draws.at(-1)?.[1] === 2);
  await turn();
  t.mock.timers.tick(30001);
  await until(() => draws.at(-1)?.[1] === null);
});

test("a match with no known kickoff asks for no odds, a different owner's response stays hidden", async (t) => {
  const match = fixture("m_aaaaa3"), missing = { ...match, timeUtc: null };
  const { reads, draws, until, show } = preview(t, missing, () => ({ ...prices(match), homeId: "t_aaaaa3" }));
  await until(() => draws.length > 0);
  await turn();
  assert.equal(reads.length, 0);
  show(match);
  await until(() => reads.length && draws.filter(([m]) => m === match).length >= 2);
  assert.ok(draws.every(([, price]) => price === null));
});
