// What a finished match's page still changed after its first view, on 29 December 2026: the round, three figures of the
// summary, and a block that went away for a moment. All were in the page already.
//
// Failure modes and expected outcomes (docs/audits/2026-12-29/FAILURE_MODES_MATCH_PAGE.md, F):
//  LD-1 The round is written from the match itself, in the words of the season's list, which adds the picker alone.
//  LD-2 The three public figures are drawn from the page's own data while the plan is looked up; a plan's read replaces them.
//  LD-3 The block under the summary has its code with the page's.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import { defaultI18nStub, React, renderToStaticMarkup, root } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { matchPageResources } from "../dashboard/frontend/src/services/match-page-reads.js";
import { navMatch } from "../dashboard/frontend/src/services/match-nav.js";

const MANIFEST = { storage: "aws-relational", publicationVersion: "42" };
const club = (id, score) => ({ id, name: `Club ${id}`, score });
const MATCH = { id: "m_aaaa01", leagueId: "l_bbbb01", league: "League One", season: "2025/2026", status: "finished", timeUtc: "2025-09-06T14:00:00Z", date: "2025-09-06", home: club("t_h", 3), away: club("t_a", 0) };
const football = { manifest: MANIFEST, client: {}, statusKnown: true, href: () => "/" };
const text = (html) => html.replace(/<svg[\s\S]*?<\/svg>/g, "").replace(/<[^>]+>/g, "|").replace(/\|+/g, "|");

test("LD-1 the round of a match is there before the season's list, in the same words", () => {
  const head = (match, value) => {
    const load = tree({
      "i18n/I18nProvider.jsx": defaultI18nStub, "next/navigation": { useSearchParams: () => new URLSearchParams() }, "next/link": ({ children }) => children,
      "hooks/FootballContext.jsx": { useFootballData: () => football }, "hooks/useLiveScores.js": () => ({}),
      "services/resources.js": { useResource: () => ({ loading: !value, value }) },
    });
    return renderToStaticMarkup(React.createElement(load("components/MatchNav.jsx").default, { match, renderBanner: (picker) => picker }));
  };
  for (const [name, hasPlayoff, words] of [["7", false, "7ᵉ journée"], ["1/4", false, "Quarts de finale"], ["1/2", true, "Play-offs"], ["League Stage - Round 3", false, "Phase de ligue"]]) {
    const match = { ...MATCH, roundName: name, hasPlayoff };
    const list = [match, { ...match, id: "m_aaaa02" }].map((m) => navMatch({ ...m, round_name: name, has_playoff: hasPlayoff }));
    const [before, after] = [head(match), head(match, { matches: list, rounds: Object.fromEntries(list.map((m) => [m.id, m.round])) })];
    assert.ok(text(before).includes(words), text(before));
    assert.equal(text(before), text(after));
    // The list alone opens the picker.
    assert.deepEqual([/data-match-picker/.test(before), /data-match-picker/.test(after)], [false, true]);
  }
  assert.equal(text(head(MATCH)), "|League One|");
});

test("LD-2 the summary's two figures come with the page, whatever the visitor's plan", () => {
  const teams = (tilt) => [
    { team: { id: "t_h" }, territory: { field_tilt: tilt, box_entries: 14 }, possession_value: { xt_total: 1.04 } },
    { team: { id: "t_a" }, territory: { field_tilt: 100 - tilt, box_entries: 7 }, possession_value: { xt_total: 0.67 } },
  ];
  const path = `/api/matches/${MATCH.id}/territory`;
  const resources = matchPageResources(MANIFEST, MATCH, { [path]: { status: 200, body: { data: { teams: teams(63) } } } });
  const asked = [];
  const drawn = (access, sections = {}, bootstrap = { resources }) => {
    const load = tree({
      "i18n/I18nProvider.jsx": defaultI18nStub, "hooks/FootballContext.jsx": { useFootball: () => football, useFootballData: () => football }, "hooks/useAccess.js": { useAccess: () => access },
      "services/resource-bootstrap.js": { useResourceBootstrap: () => bootstrap },
      "hooks/useMatchSection.js": (_, section, enabled = true) => (enabled && asked.push(section), { data: (enabled && sections[section]) || null }),
    });
    return text(renderToStaticMarkup(React.createElement(load("components/MatchSummaryBoard.jsx").MatchReading, { review: { match: MATCH, rows: [], goals: [] } })));
  };
  // The entries into the box stay with the statistics, whose count is another: 32 there for 11 here.
  const shown = /\|63 %\|1,04\|[\s\S]*\|37 %\|0,67\|/;
  assert.match(drawn("pending"), shown);
  assert.ok(!asked.includes("territory") && !asked.includes("advanced"), "nothing is asked for them");
  assert.match(drawn("open"), shown);
  assert.match(drawn("open", { advanced: { teams: teams(58) } }), /\|58 %\|/);
  assert.match(drawn("locked", { territory: { teams: teams(63) } }), shown);
  // A match opened from another page brought nothing: as before.
  assert.doesNotMatch(drawn("pending", {}, null), /Field tilt/);
});

test("LD-3 the block under the summary is not in a file of its own", async () => {
  const source = await fs.readFile(path.join(root, "dashboard/frontend/src/components/MatchDetail.jsx"), "utf8");
  assert.match(source, /^import MatchHighlights from "\.\/MatchHighlights\.jsx";$/m);
  assert.doesNotMatch(source, /<Suspense[^>]*>\s*<MatchHighlights/);
});
