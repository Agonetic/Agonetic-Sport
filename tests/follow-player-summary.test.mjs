// Follow reads twelve appearances at a time (including the bench), the teams and the fixtures. It never uses match statistics.
import test from "node:test";
import assert from "node:assert/strict";
import { React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const season = "2026/2027";
const id = "p_aaaaa1";
const full = `/api/read/player?season=2026%2F2027&player=${id}&leagues=all&limit=12`;
const summary = full + "&detail=summary";
const score = `/api/rankings/level/player?season=2026%2F2027&player=${id}`;
const absences = `/api/players/${id}/injuries?`;
const injuries = [{ kind: "suspension", start: "2026-12-01" }];
const team = { id: "t_old", name: "First", imageUrl: "/first.png" };

async function row(t, reply) {
  const { render } = await mount(t);
  const calls = [];
  t.mock.method(globalThis, "fetch", async (input) => {
    const path = input.slice(input.indexOf("/api/"));
    calls.push(path);
    if (path === score) return Response.json({ player: { score: 68 } });
    if (path === absences) return Response.json({ data: { injuries } });
    return reply();
  });
  const Context = React.createContext(null);
  const { usePlayerNotes } = tree({
    "hooks/FootballContext.jsx": { useFootballData: () => React.useContext(Context) },
  })("hooks/useFollowed.js");
  let notes;
  function Row({ near }) {
    notes = usePlayerNotes(id, near);
    return null;
  }
  return async (manifest, near = true) => {
    calls.length = 0;
    const value = { manifest, season };
    await render(React.createElement(Context.Provider, { value }, React.createElement(Row, { near })));
    return { calls: [...calls], notes };
  };
}

test("Follow selects summaries only on explicit support and keeps the latest club and ordered grades after a transfer", async (t) => {
  const appearance = (matchId, day, teamId, minutes, grade) => ({
    matchId, playerId: id, date: `2026-12-${day}`, teamId, minutes, grade,
  });
  const show = await row(t, () => Response.json({
    data: {
      teams: [{ id: "t_new" }, team],
      fixtures: [{ id: "m_a", home_team: team, away_team: { name: "Away" } }],
      appearances: [
        appearance("m_a", 11, team.id, 90, 72),
        appearance("m_b", 13, "t_new", 19, 50),
        appearance("m_c", 12, "t_new", 20, 69),
        appearance("m_d", 14, "t_new", 0, 98),
      ],
    },
  }));
  const current = { defaultSeason: season, publicationVersion: "7", capabilities: { actorSummary: true } };
  assert.deepEqual((await show(current, false)).calls, []);
  const { calls, notes } = await show(current);
  assert.deepEqual(calls, [summary, score, absences]);
  assert.deepEqual(notes.team, { id: "t_new" });
  assert.deepEqual(notes.grades.map((g) => [g.id, g.opponent, g.grade]), [
    ["m_a", "Away", 72], ["m_c", "", 69], ["m_b", "", null],
  ]);
  assert.equal(notes.score, 68);
  assert.deepEqual(notes.injuries, injuries);
  assert.equal(notes.settled, true);
  assert.deepEqual((await show(current, false)).notes.grades, notes.grades);
  assert.deepEqual((await show({ defaultSeason: season })).calls, [full], "a manifest that stops offering summaries uses its own key");
  assert.deepEqual((await show(current)).calls, [], "the first summary is still warm");
});

for (const actorSummary of [undefined, false, 1, "true", true]) {
  test(`Follow uses the advertised format once on refusal (actorSummary = ${JSON.stringify(actorSummary)})`, async (t) => {
    const show = await row(t, () => new Response(null, { status: 400 }));
    const { calls, notes } = await show(actorSummary === undefined ? undefined : { capabilities: { actorSummary } });
    assert.deepEqual(calls, [actorSummary === true ? summary : full, score, absences]);
    assert.deepEqual(notes.grades, []);
    assert.equal(notes.team, null);
    assert.equal(notes.settled, true);
    assert.deepEqual(notes.injuries, injuries);
  });
}
