import test from "node:test";
import assert from "node:assert/strict";
import { compile, renderToStaticMarkup, defaultI18nContext as fr } from "./support/render-component.mjs";
import * as graph from "../dashboard/frontend/src/services/match-pass-network.js";

const { default: Paths } = await compile("components/MatchPaths.jsx", {
  "../hooks/useMatchAnalysis.js": {
    __esModule: true, default: (_, data) => data, topics: { impact: "match.styleTitle", passes: "match.network.link" },
  },
  "../services/format.js": {},
  "../services/match-pass-network.js": graph,
  "./Icon.jsx": () => null,
  "./PlanGate.jsx": { LockMark: () => null },
});

function previews(x, search = "") {
  const match = { home: { id: 1 } };
  const network = {
    team: match.home,
    nodes: ["a", "b", "c"].map((id, i) => ({
      player: { id, name: id.toUpperCase() }, avg_x: i ? i * 20 : x, avg_y: 12,
    })),
    edges: [
      { from: { id: "a" }, to: { id: "b" }, passes: 12 },
      { from: { id: "b" }, to: { id: "c" }, passes: 7 },
    ],
  };
  const review = { available: { passes: true, impact: true }, networks: [network], top: [] };
  return Paths({ match, review, search }).props.children;
}

test("A full-match preview links to its own scope, preserving unrelated navigation", () => {
  const [passes, impact] = previews(0, "id=m1&season=2026&view=summary&lo=10&hi=20&period=custom&layer=progress&passView=traces&network=x,y&outcome=goal&club=away&zone=3&finish=s1&rewind=1");
  for (const [link, topic] of [[passes, "passes"], [impact, "impact"]]) {
    const url = new URL(link.props.href, "https://example.test");
    assert.equal(url.hash, "#" + topic);
    assert.deepEqual(Object.fromEntries(url.searchParams), {
      id: "m1", season: "2026", view: "analyses", ...(topic === "passes" ? { network: "a,b" } : {}),
    });
  }
});

test("An unplaced leading pair keeps its count and link without drawing an unrelated pair", () => {
  for (const x of [null, 0]) {
    const [link] = previews(x);
    assert.equal(new URL(link.props.href, "https://example.test").searchParams.get("network"), "a,b");
    const html = renderToStaticMarkup(link);
    assert.match(html, /A ↔ B.*12/);
    if (x == null) {
      assert.doesNotMatch(html, /<svg/);
      assert.ok(html.includes(fr.td("player.posPitch.pitchEmpty")));
    } else assert.match(html, /<line x1="0" x2="20"/);
  }
});
