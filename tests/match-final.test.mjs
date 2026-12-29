// The end of a match, its rules (docs/audits/2026-12-26/FAILURE_MODES_FINAL_WHISTLE.md; the numbers in the names):
// what is still awaited from the base, and whether the feed shows what the final page would lose. The page itself:
// match-final-page.test.mjs.
import assert from "node:assert/strict";
import test from "node:test";
import { src } from "./support/render-component.mjs";

const { isSettled, feedAhead } = await src("services/match-final.js");

const KICKOFF = Date.parse("2026-12-26T19:00:00Z"), HOUR = 3600_000;
const match = (more) => ({
  id: "m_aaaaaa", status: "finished", timeUtc: "2026-12-26T19:00:00Z", stats: [],
  home: { id: "t_h", score: 2 }, away: { id: "t_a", score: 1 }, ...more,
});
const feed = { status: "abandoned", events: [{ seq: 1, type: "goal" }], families: { events: "live" } };

test("FW12 a finished match without a known kick-off or past the live window waits for nothing", () => {
  assert.equal(isSettled(match({ timeUtc: null }), KICKOFF), true);
  assert.equal(isSettled(match({ stats: [{ key: "totalShots", home: 9, away: 4 }] }), KICKOFF + 4.6 * HOUR, { eventsDue: true }), true);
});

test("FW8 abandoned, postponed, cancelled, awarded: settled as before, unless the summary is empty", () => {
  for (const status of ["abandoned", "postponed", "canceled", "awarded"]) {
    assert.equal(isSettled(match({ status }), KICKOFF + 2 * HOUR), true, status);
    assert.equal(isSettled(match({ status, summaryState: "pending" }), KICKOFF + 2 * HOUR), false, status);
    assert.equal(feedAhead(feed, match({ status })), false);
  }
});

test("FW11 a detail that the match did not have is asked again once the match is over; what it had is kept", async () => {
  const { FootballDataClient } = await src("services/football-client.js");
  const asked = [], client = new FootballDataClient({ data: {}, manifest: { publicationVersion: "1" } });
  client.endpointResponse = async (match, section) => {
    asked.push(`${match.id}:${section}`);
    if (section === "lineups" || asked.length > 3) return { data: { section }, source: "api" };
    throw Object.assign(new Error("HTTP 404"), { status: 404, code: "NOT_COLLECTED" });
  };
  for (const [id, section] of [["m_aaaaaa", "events"], ["m_aaaaaa", "lineups"], ["m_aaaaab", "events"], ["m_aaaaaa", "events"]])
    await client.ensureEndpoint({ id }, section);
  assert.deepEqual(asked, ["m_aaaaaa:events", "m_aaaaaa:lineups", "m_aaaaab:events"], "asked again, it would say the same");
  client.forgetAbsent("m_aaaaaa");
  assert.deepEqual([...client.payloads.keys()], ["m_aaaaaa:lineups", "m_aaaaab:events"]);
  assert.deepEqual((await client.ensureEndpoint({ id: "m_aaaaaa" }, "events")).data, { section: "events" });
});
