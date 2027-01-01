import assert from "node:assert/strict";
import test from "node:test";
import { openPage } from "./support/drive-component.mjs";
import { React, renderToStaticMarkup } from "./support/render-component.mjs";
import { translate } from "../dashboard/frontend/src/i18n/engine.js";
import extra from "../dashboard/frontend/src/i18n/messages-extra/fr.js";
import { tree } from "./support/render-tree.mjs";

const season = "2027/2028";
const missing = () => new Response(null, { status: 503 });
const club = { id: "t_abc123", name: "Racing" };

test("the selected club's place and point count vary independently", () => {
  const figures = { rank: 8, points: 1, next: [] };
  const Choice = tree({
    "i18n/I18nProvider.jsx": { useI18n: () => ({ t: (key, vars) => translate(extra, key, vars) }) },
    "hooks/useFollowed.js": { useClubSeason: () => ({ figures, settled: true }), useUpcoming: () => ({ matches: [] }) },
    "hooks/useCrestColours.js": () => null,
    "components/UI.jsx": { ClubCrest: () => null },
    "components/HomeCommon.jsx": { clubLabel: String },
  })("components/ClubChoice.jsx").default;
  const draw = () => renderToStaticMarkup(React.createElement(Choice, { club }));
  assert.match(draw(), />8e, 1 point</);
  figures.points = 2;
  assert.match(draw(), />8e, 2 points</);
});

async function picker(t, read) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const page = openPage(t);
  const load = tree({
    "i18n/I18nProvider.jsx": { useI18n: () => ({ t: key => key }) },
    "hooks/FootballContext.jsx": { useFootballData: () => ({ season }) },
    "hooks/useAccess.js": {},
    "hooks/useCrestColours.js": () => null,
    "components/HomeCommon.jsx": { clubLabel: String },
    "services/public-api-fetch.js": { publicApiFetch: read, wasPublicApiThrottle: () => false },
    "data-url.js": { apiUrl: url => url },
  });
  const Choice = load("components/ClubChoice.jsx").default;
  const { type, props } = Choice({});
  const tab = await page.mount(type, props);
  return {
    html: tab.html,
    type: word => tab.fire(e => e.type === "input", "onChange", { target: { value: word } }),
    tick: ms => React.act(async () => t.mock.timers.tick(ms)),
    async askAgain() {
      const read = tab.find(e => e.props.read?.error).props.read;
      await React.act(async () => { void read.retry(); });
    },
  };
}

for (const status of [404, 503]) test(`A missing suggested ranking (${status}) can be retried before typing`, async t => {
  let tries = 0;
  const panel = await picker(t, async () => ++tries === 1 ? new Response(null, {status}) : Response.json({ rows: [club] }));
  assert.match(panel.html(), /errors\.retry/);
  assert.doesNotMatch(panel.html(), /signin\.noClub/);
  await panel.askAgain();
  assert.match(panel.html(), /Racing/);
  assert.equal(tries, 2);
});

test("Typed club searches keep pending, unavailable and empty results distinct", async t => {
  const calls = [];
  const panel = await picker(t, async url => {
    if (url.startsWith("/api/rankings/")) return Response.json({ rows: [club] });
    calls.push(url);
    return calls.length === 1 ? missing() : Response.json({ clubs: [], players: [] });
  });
  assert.match(panel.html(), /Racing/);
  await panel.type("Ma");
  await panel.type("Madrid");
  await panel.tick(179);
  assert.equal(calls.length, 0);
  assert.doesNotMatch(panel.html(), /signin\.noClub|errors\.retry/);
  await panel.tick(1);
  assert.equal(calls.length, 1);
  assert.match(calls[0], /q=madrid/);
  assert.match(panel.html(), /errors\.retry/);
  await panel.askAgain();
  await panel.tick(180);
  assert.match(panel.html(), /signin\.noClub/);
  assert.doesNotMatch(panel.html(), /errors\.retry/);
  await panel.type("");
  assert.match(panel.html(), /Racing/);
  assert.deepEqual(calls, [calls[0], calls[0]]);
});
