import test from "node:test";
import assert from "node:assert/strict";
import { React, defaultI18nStub } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";

const season = "2026/2027";
async function following(t, request, select) {
  const page = await mount(t);
  const hooks = tree({
    "hooks/FootballContext.jsx": {
      useFootballData: () => ({
        manifest: {
          defaultSeason: season,
          capabilities: { actorSummary: true },
        },
      }),
    },
    "hooks/useAccess.js": { useDepth: () => ({ open: false, depth: "" }) },
    "services/account-onboarding.js": {},
    "services/global-search-client.js": {},
    "data-url.js": { apiUrl: (path) => path },
    "services/public-api-fetch.js": {
      wasPublicApiThrottle: () => false,
      async publicApiFetch(path, { signal }) {
        const { pathname, searchParams } = new URL(path, "https://local.test");
        const answer = await request(pathname, searchParams, signal);
        return answer instanceof Response ? answer : Response.json(answer);
      },
    },
  })("hooks/useFollowed.js");
  let value;
  function Row() {
    value = select(hooks);
    return null;
  }
  await page.render(React.createElement(Row));
  return {
    ...page,
    get value() {
      return value;
    },
  };
}

const teams = [
  ...Array.from({ length: 100 }, (_, i) => "t_" + String(i).padStart(6, "0")),
  "t_v1234567",
];
const match = (id, time, home, away = "t_other") => ({
  fixture: { id, home_team: { id: home }, away_team: { id: away } },
  time,
});

test("the only game of 101 followed teams belongs to the last team", async (t) => {
  const requests = [];
  const page = await following(
    t,
    (path, params) => {
      const ids = params.get("personalTeams").split(",");
      requests.push({ path, ids, season: params.get("season") });
      return {
        data: {
          upcoming: ids.includes(teams[100])
            ? [match("m_1", 100, teams[100])]
            : [],
        },
      };
    },
    ({ useUpcoming }) =>
      useUpcoming([...teams, teams[0], "invalid", "t_x", "t_1234567"]),
  );
  assert.deepEqual(
    page.value.matches.map((m) => m.id),
    ["m_1"],
  );
  assert.ok(page.value.settled);
  assert.deepEqual(
    requests.map((r) => r.ids),
    [teams.slice(0, 100), teams.slice(100)],
  );
  assert.ok(
    requests.every(
      (r) => r.path === "/api/read/home-favourites" && r.season === season,
    ),
  );
});

test("a fixture crossing two requests appears once after both answers, in kickoff order", async (t) => {
  const shared = match("m_2", 200, teams[0], teams[100]);
  const last = Promise.withResolvers();
  const page = await following(
    t,
    (_, params) =>
      params.get("personalTeams") === teams[100]
        ? last.promise
        : { data: { upcoming: [shared] } },
    ({ useUpcoming }) => useUpcoming(teams),
  );
  assert.equal(page.value.settled, false);
  await page.act(() =>
    last.resolve({ upcoming: [shared, match("m_1", 100, teams[100])] }),
  );
  assert.equal(page.value.settled, true);
  assert.deepEqual(
    page.value.matches.map((m) => m.id),
    ["m_1", "m_2"],
  );
  assert.equal(page.value.matches[1].home.own, true);
  assert.equal(page.value.matches[1].away.own, true);
});

test("a club can get its first figures from the official table alone", async (t) => {
  const standing = Promise.withResolvers();
  const page = await following(
    t,
    (path) => {
      if (path === "/api/clubs/europe")
        return { data: { clubs: [{ id: teams[0], leagueId: "l_1" }] } };
      if (path === "/api/standings") return standing.promise;
      return {};
    },
    ({ useClubSeason }) => useClubSeason(teams[0]),
  );
  assert.equal(page.value.figures, null);
  assert.equal(page.value.settled, false);
  await page.act(() =>
    standing.resolve({
      tables: [{ rows: [{ id: teams[0], position: 3, points: 21 }] }],
    }),
  );
  assert.equal(page.value.settled, true);
  assert.equal(page.value.figures.rank, 3);
  assert.equal(page.value.figures.points, 21);
});

const playerId = "p_000001";
for (const [a, b] of [
  ["m_a", "m_z"],
  ["m_z", "m_a"],
])
  test(
    "a transferred player's crest follows the latest club appearance, newest key " +
      b,
    async (t) => {
      const recent = {
        playerId,
        minutes: 90,
        date: "2026-12-10",
        grade: 74,
        teamId: teams[1],
      };
      const earlier = {
        ...recent,
        date: "2026-09-10",
        grade: 59,
        teamId: teams[0],
      };
      const appearances = [
        { ...earlier, matchId: a },
        { ...recent, matchId: b },
      ].sort((a, b) => a.matchId.localeCompare(b.matchId));
      const page = await following(
        t,
        (path) =>
          path === "/api/read/player"
            ? { data: { appearances, teams: teams.map((id) => ({ id })) } }
            : {},
        ({ usePlayerNotes }) => usePlayerNotes(playerId, true),
      );
      assert.deepEqual(
        page.value.grades.map((g) => g.grade),
        [59, 74],
      );
      assert.equal(page.value.team.id, teams[1]);
    },
  );

const appearance = (n, minutes) => ({
  playerId,
  matchId: "m_" + n,
  teamId: teams[0],
  minutes,
  grade: 80,
  date: new Date(Date.UTC(2026, 11, 31 - n)).toISOString().slice(0, 10),
});
for (const benches of [6, 7, 12, 48])
  test(`six recent games after ${benches} unused selections, same publication and summary detail`, async (t) => {
    const requests = [];
    const page = await following(
      t,
      (path, params) => {
        if (path.endsWith("injuries"))
          return {
            data: { injuries: [{ kind: "injury", start: "2026-10-01" }] },
          };
        if (path !== "/api/read/player") return {};
        const number = Number(params.get("page") || 1);
        requests.push([
          number,
          params.get("generation"),
          params.get("limit"),
          params.get("detail"),
        ]);
        const appearances = Array.from({ length: 12 }, (_, i) => {
          const n = (number - 1) * 12 + i;
          return appearance(n, n < benches ? 0 : 90);
        });
        const fixtures = appearances.map((a) => ({
          id: a.matchId,
          home_team: { id: a.teamId },
          away_team: { name: a.matchId },
        }));
        return {
          data: { appearances, fixtures },
          pagination: { pages: 6, generation: "47" },
        };
      },
      ({ usePlayerNotes }) => usePlayerNotes(playerId, true),
    );
    assert.deepEqual(
      page.value.grades.map((g) => g.opponent),
      Array.from({ length: 6 }, (_, i) => "m_" + (benches + 5 - i)),
    );
    assert.deepEqual(
      requests,
      Array.from({ length: Math.ceil((benches + 6) / 12) }, (_, i) => [
        i + 1,
        i ? "47" : null,
        "12",
        "summary",
      ]),
    );
    const { absenceNow } = tree({})("services/followed.js");
    assert.equal(
      absenceNow(page.value.injuries, page.value.grades, "2027-01-02"),
      null,
    );
  });

test("a changed publication between player pages starts over without mixing grades", async (t) => {
  const requests = [];
  const page = await following(
    t,
    (path, params) => {
      if (path !== "/api/read/player") return {};
      const generation = params.get("generation");
      requests.push(generation);
      if (generation === "3") return new Response(null, { status: 409 });
      return {
        data: { appearances: [appearance(requests.length, 90)] },
        meta: { generation: requests.length === 1 ? "3" : "4" },
        pagination: { pages: 2 },
      };
    },
    ({ usePlayerNotes }) => usePlayerNotes(playerId, true),
  );
  assert.deepEqual(requests, [null, "3", null, "4"]);
  assert.deepEqual(
    page.value.grades.map((g) => g.id),
    ["m_4", "m_3"],
  );
});

test("tomorrow is the next local date on both short and long clock-change days", () => {
  const { relativeDay, shortDay } = tree({
    "i18n/I18nProvider.jsx": defaultI18nStub,
  })("components/HomeCommon.jsx");
  const label = (now, when, zone) =>
    relativeDay(Date.parse(when), Date.parse(now), "fr", (key) => key, zone);
  for (const zone of [undefined, "Europe/Paris"]) {
    assert.equal(
      label("2026-03-28T22:30Z", "2026-03-29T13:00Z", zone),
      "common.tomorrow",
    );
    assert.equal(
      label("2026-03-28T22:30Z", "2026-03-30T13:00Z", zone),
      "lundi",
    );
    assert.equal(
      label("2026-10-24T22:30Z", "2026-10-25T18:00Z", zone),
      "common.today",
    );
    assert.equal(
      label("2026-10-24T22:30Z", "2026-10-26T14:00Z", zone),
      "common.tomorrow",
    );
  }
  assert.equal(
    label("2026-03-08T04:30Z", "2026-03-08T17:00Z", "America/New_York"),
    "common.tomorrow",
  );
  assert.equal(
    label("2026-11-01T04:30Z", "2026-11-02T17:00Z", "America/New_York"),
    "common.tomorrow",
  );
  assert.match(shortDay("2026-12-10", "en"), /10/);
});
