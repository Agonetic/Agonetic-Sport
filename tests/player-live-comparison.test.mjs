import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate } from "node:timers/promises";
import { defaultI18nStub, React, renderToStaticMarkup } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const season = "2026/2027", game = "m_aaaaa1";
const first = "p_aaaaa1", second = "p_aaaaa2";
const h = React.createElement;

async function comparison(t, records) {
  const query = new URLSearchParams(), active = new Set(), reads = [];
  let context, card, modal, live;
  t.mock.method(globalThis, "fetch", async input => {
    const url = new URL(input, "https://site.test/");
    if (url.pathname === "/api/dashboard/manifest")
      return Response.json({
        storage: "aws-relational", publicationVersion: "41", defaultSeason: season,
        capabilities: { compactReads: { players: true, performance: true } },
        seasons: [{ id: season, chunks: [] }], competitions: [],
      });
    assert.equal(url.pathname, "/api/read/performance");
    const id = url.searchParams.get("appearance");
    const data = records.find(item => item.row.id === id);
    assert.ok(data, id);
    return Response.json({ data, meta: { generation: "41" } });
  });
  const load = tree({
    "next/navigation": { usePathname: () => "/joueurs/", useSearchParams: () => query },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "components/UI.jsx": {
      Modal: ({ children }) => children,
      AsyncState: ({ children, resource }) => resource.value ? children(resource.value) : null,
    },
    "components/Hint.jsx": { Term: ({ children }) => children },
    "components/PlayerData.jsx": () => null,
    "components/MessiGoats.jsx": () => null,
    "hooks/useLiveMatch.js": (id, enabled) => {
      React.useEffect(() => {
        if (!enabled) return;
        reads.push(id);
        assert.ok(!active.has(id), "subscribe once per match");
        active.add(id);
        return () => { active.delete(id); };
      }, [id, enabled]);
      return enabled ? live : null;
    },
  });
  const { FootballProvider, useFootball } = load("hooks/FootballContext.jsx");
  const { PlayerDialog, Comparison } = load("components/PlayerDetails.jsx");
  function Dialog() { card = PlayerDialog(); return null; }
  function Page() {
    context = useFootball();
    modal = Comparison();
    return context.player && h(Dialog);
  }
  const page = await mount(t);
  const draw = () => page.render(h(FootballProvider, null, h(Page)));
  await draw();
  await page.act(setImmediate);
  return {
    reads, active,
    update: value => { live = value; return draw(); },
    open: comparing => page.act(() => context.setComparing(comparing)),
    async select({ row }) {
      await page.act(() => context.setPlayer(row.id));
      await page.act(setImmediate);
      assert.equal(card.props.title, row.name);
      const figures = React.Children.toArray(card.props.children).at(-1).props.children[0];
      const seen = [...renderToStaticMarkup(figures).matchAll(/<dd[^>]*>(.*?)<\/dd>/g)].slice(0, 2).map(m => m[1]);
      await page.act(card.props.footer.props.children[0].props.onClick);
      await page.act(card.props.onClose);
      return seen;
    },
    figures() {
      const html = renderToStaticMarkup(modal);
      return [...html.matchAll(/<tr><th>(?:.*?)<\/th>((?:<td>.*?<\/td>)+)<\/tr>/g)]
        .slice(2, 4).map(row => [...row[1].matchAll(/<td>(.*?)<\/td>/g)].map(m => m[1]));
    },
  };
}

function performance(playerId, overrides = {}, match = {}) {
  return {
    row: { id: game + ":" + playerId, playerId, matchId: game, name: playerId, teamId: "home",
      starter: true, season, goals: null, assists: null, date: "2026-03-01", ...overrides },
    match: { id: game, season, status: "live", timeUtc: new Date().toISOString(),
      home: { id: "home", score: null }, away: { id: "away", score: null }, ...match },
    profile: { sections: [] },
  };
}

test("the open comparison follows the same goals and assists as the live cards, including a rescinded goal", async t => {
  const a = performance(first), b = performance(second);
  const page = await comparison(t, [a,b]);
  const goal = { type: "goal", player: first, relatedPlayer: second, teamId: "home" };
  const live = { match: game, status: "live", score: { home: 2, away: 0 }, events: [goal, goal] };
  await page.update(live);
  assert.deepEqual(await page.select(a), ["2", "0"]);
  assert.deepEqual(await page.select(b), ["0", "2"]);
  assert.equal(page.active.size, 0);
  assert.deepEqual(page.reads, [game,game]);
  await page.open(true);
  assert.deepEqual(page.figures(), [["2","0"], ["0","2"]]);
  assert.deepEqual([...page.active], [game]);
  const corrected = [goal, { ...goal, cancelled: true }];
  await page.update({ ...live, events: corrected });
  assert.deepEqual(page.figures(), [["—","—"], ["—","—"]]);
  await page.update({ ...live, events: corrected, score: { home: 1, away: 0 } });
  assert.deepEqual(page.figures(), [["1","0"], ["0","1"]]);
  await page.open(false);
  await page.update(live);
  assert.equal(page.active.size, 0);
  assert.deepEqual(page.reads, [game,game,game]);
});

test("a current match cannot supply a missing figure in another season sharing its key", async t => {
  const past = "2025/2026";
  const a = performance(first, { goals: 0 });
  const b = performance(second, { season: past }, { season: past, timeUtc: "2025-03-01T14:00:00Z" });
  const page = await comparison(t, [a,b]);
  await page.update({ match: game, status: "live", score: { home: 1, away: 0 },
    events: [{ type: "goal", player: first, relatedPlayer: second, teamId: "home" }] });
  assert.deepEqual(await page.select(a), ["0","0"]);
  assert.deepEqual(await page.select(b), ["—","—"]);
  await page.open(true);
  assert.deepEqual(page.figures(), [["0","—"],["0","—"]]);
});

test("comparison of two finished performances never opens a feed", async t => {
  const a = performance(first, { goals: 1 }, { status: "finished" });
  const b = performance(second, { assists: 0 }, { status: "finished" });
  const page = await comparison(t, [a,b]);
  await page.select(a);
  await page.select(b);
  await page.open(true);
  assert.deepEqual(page.figures(), [["1","—"],["—","0"]]);
  assert.deepEqual(page.reads, []);
});
