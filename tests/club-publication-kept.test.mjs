// docs/audits/2026-12-27/FAILURE_MODES_CLUB_KEPT.md, by the same numbers: a club's page across the publications that
// come while it is open.
import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate } from "node:timers/promises";
import { React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";
import * as publicationChange from "../dashboard/frontend/src/services/publication-change.js";

const h = React.createElement;
const LEAGUE = { id: "l_nowhere", name: "Elsewhere", country: "XXX" };
const [A, B, C] = ["t_aaaaa1", "t_aaaaa2", "t_aaaaa3"];
const SEASON = "2026/2027";
const match = (id, home, away, hs, as) => ({
  id,
  leagueId: LEAGUE.id,
  league: LEAGUE.name,
  date: "2026-09-01",
  timeUtc: "2026-09-01T19:00:00Z",
  status: "finished",
  home: { id: home, name: home, score: hs },
  away: { id: away, name: away, score: as },
  coverage: { teamStatsReliable: true },
  stats: [{ key: "expected_goals", home: 1.2, away: 0.7 }],
});
const BEFORE = [match("m_1", A, B, 2, 0), match("m_2", B, C, 1, 1)];
const AFTER = [...BEFORE, match("m_3", C, A, 0, 3)];

/** The page's reads: `now` is what the API answers; `asked` the reads made. */
function site(first) {
  const league = first?.league || LEAGUE;
  const now = {
      matches: BEFORE,
      version: "v1",
      fails: false,
      wait: null,
      ...first,
    },
    asked = [],
    queries = [],
    context = { season: SEASON, manifest: null, data: null };
  const club = () => ({
    matches: now.matches.filter((m) => [m.home.id, m.away.id].includes(A)),
    fixtures: [],
    appearances: [],
    teams: [],
    competitions: [league],
    meta: {
      actor: { kind: "club", id: A },
      currentSeason: SEASON,
      actorScope: "all",
      complete: true,
    },
  });
  const publish = (generation) => {
    context.manifest = {
      publicationVersion: generation,
      capabilities: {
        versionedReads: { league: true, clubs: true, club: true },
      },
    };
    context.data = club();
  };
  const scout = tree({
    "hooks/FootballContext.jsx": { useFootball: () => context },
    "services/publication-change.js": publicationChange,
    "services/public-api-fetch.js": {
      publicApiFetch: async (path) => {
        if (!String(path).includes("/api/standings?")) return Response.json({}, { status: 503 });
        asked.push("standings");
        if (now.standingsDown) return Response.json({}, { status: 503 });
        return Response.json({
          source: now.source ?? "SportScore", season: now.tableSeason ?? SEASON,
          tables: [{ rows: [
            { id: A, wins: 1, draws: 0, losses: 0, played: 1, points: 3 - now.deduction, deducted: now.confirmed },
            { id: B, wins: 0, draws: 1, losses: 1, played: 2, points: 1 },
            { id: C, wins: 0, draws: 1, losses: 0, played: 1, points: 1 },
          ].filter((r) => r.id !== now.missingClub) }],
        });
      },
    },
    "services/compact-reads.js": {
      compactGeneration: (manifest) => manifest?.publicationVersion || "",
      compactScope: (ids) => ids.join(","),
      supportsCompactRead: () => true,
      readCompactPages: async (kind, params) => {
        const { matches, version, fails, wait } = now;
        queries.push({ kind, ...params });
        asked.push(params.include ? `${kind}+${params.include}` : kind);
        await (wait || setImmediate());
        if (fails) throw new Error("no line");
        const page =
          kind === "clubs"
            ? { clubs: [A, B, C].map((id) => ({ id, name: id })) }
            : kind === "league"
              ? { matches }
              : club();
        return {
          pages: [page],
          meta: { version: version && `${kind}-${version}` },
        };
      },
    },
  })("services/club-scout.js");
  return { now, asked, queries, context, publish, scout };
}

/** The club's profile as its hook gives it: every state it was drawn with. */
async function open(t, first, options = { detail: false }) {
  const all = site(first);
  all.publish("1");
  const seen = [];
  function Profile() {
    const { status, dossier } = all.scout.useClubDossier(A, options);
    seen.push(status === "ready" ? dossier.self.record.points : status);
    return null;
  }
  const page = await mount(t);
  const draw = async () => {
    // A new element: the page is drawn again with what its context says.
    await page.render(h(Profile));
    for (let i = 0; i < 12; i++) await page.act(() => setImmediate());
  };
  await draw();
  return { ...all, seen, draw, page, act: page.act };
}

test("K1: a publication that changes nothing of the club: nothing goes grey, nothing is worked out again", async (t) => {
  const { scout, seen, draw, publish, context, asked } = await open(t);
  assert.equal(seen.at(-1), 3);
  const publication = () => scout.publicationOf(context);
  const cohort = await scout.leagueCohort(LEAGUE, publication()).promise;
  for (const generation of ["2", "3", "4"]) {
    seen.length = asked.length = 0;
    publish(generation);
    await draw();
    assert.deepEqual([...new Set(seen)], [3]);
    // The API is asked all the same: it alone knows that nothing changed.
    assert.deepEqual([...asked].sort(), ["clubs", "league"]);
    assert.equal(
      await scout.leagueCohort(LEAGUE, publication()).promise,
      cohort,
    );
  }
});

test("K3: answers without a version are worked out each time", async () => {
  const { scout, context, publish } = site({ version: null });
  publish("1");
  const first = await scout.leagueCohort(LEAGUE, scout.publicationOf(context))
    .promise;
  publish("2");
  const second = await scout.leagueCohort(LEAGUE, scout.publicationOf(context))
    .promise;
  assert.notEqual(second, first);
  assert.deepEqual(
    JSON.parse(JSON.stringify(second)),
    JSON.parse(JSON.stringify(first)),
  );
});

test("K4: two publications while the first is read: the last one's figures, one calculation", async (t) => {
  const { now, scout, seen, draw, publish, context } = await open(t);
  seen.length = 0;
  let answer;
  Object.assign(now, {
    matches: AFTER,
    version: "v2",
    wait: new Promise((resolve) => (answer = resolve)),
  });
  const cohort = () =>
    scout.leagueCohort(LEAGUE, scout.publicationOf(context)).promise;
  publish("2");
  await draw();
  const second = cohort();
  publish("3");
  await draw();
  const third = cohort();
  assert.deepEqual([...new Set(seen)], [3]);
  answer();
  await draw();
  assert.equal(seen.at(-1), 6);
  assert.equal(await second, await third);
});

test("K5: the newer publication cannot be read: the figures stay, and it is asked again each minute", async (t) => {
  const { now, asked, seen, draw, publish, act } = await open(t);
  seen.length = 0;
  t.mock.timers.enable({ apis: ["setTimeout"] });
  Object.assign(now, { matches: AFTER, version: "v2", fails: true });
  publish("2");
  await draw();
  assert.deepEqual([...new Set(seen)], [3]);
  for (const fails of [true, false]) {
    now.fails = fails;
    asked.length = 0;
    await act(() => t.mock.timers.tick(59_000));
    assert.deepEqual(asked, []);
    await act(() => t.mock.timers.tick(1_000));
    for (let i = 0; i < 12; i++) await act(() => setImmediate());
    assert.deepEqual([...asked].sort(), ["clubs", "league"]);
    assert.equal(seen.at(-1), fails ? 3 : 6);
  }
});

test("K6: with nothing read before, a failure is said as before", async (t) => {
  const { seen } = await open(t, { fails: true });
  assert.equal(seen.at(-1), "error");
});

test("K7: the tabs that need the club's detail wait for it: its summary never stands for it", async (t) => {
  const { asked, scout, page } = await open(t);
  asked.length = 0;
  const seen = [];
  function Detail() {
    seen.push(scout.useClubDossier(A, { detail: true }).status);
    return null;
  }
  await page.render(h(Detail));
  for (let i = 0; i < 12; i++) await page.act(() => setImmediate());
  assert.equal(seen[0], "loading");
  assert.equal(seen.at(-1), "ready");
  assert.ok(asked.includes("club+appearances,shots"), String(asked));
});

test("K8: a publication asked for by the link shows its own figures or none, and gives them to no other", async (t) => {
  const { now, seen, draw, publish } = await open(t);
  seen.length = 0;
  const release = publicationChange.holdExplicitPublication("0");
  Object.assign(now, { matches: AFTER, version: "v0" });
  publish("0");
  await draw();
  assert.deepEqual([...new Set(seen)], ["loading", 6]);
  seen.length = 0;
  release();
  Object.assign(now, { matches: BEFORE, version: "v1" });
  publish("5");
  await draw();
  assert.ok(!seen.includes(6), String(seen));
  assert.equal(seen.at(-1), 3);
});


test("a standings outage holds the deducted points until a healthy refresh confirms removal", async (t) => {
  const league = { id: "l_3FJFUl", name: "Ligue 1", country: "FRA" };
  const matches = BEFORE.map((m) => ({ ...m, leagueId: league.id, league: league.name }));
  const { seen, asked, draw, publish, now, act } = await open(t, { league, matches, deduction: 3 });
  t.mock.timers.enable({ apis: ["setTimeout"] });
  assert.equal(seen.at(-1), 0);
  for (const generation of ["2", "3"]) {
    now.standingsDown = generation === "3";
    seen.length = 0;
    publish(generation);
    await draw();
    assert.deepEqual([...new Set(seen)], [0]);
  }
  now.standingsDown = false;
  asked.length = 0;
  await act(() => t.mock.timers.tick(60_000));
  await draw();
  assert.ok(asked.includes("standings"));
  assert.equal(seen.at(-1), 0);
  now.deduction = 0;
  publish("4");
  await draw();
  assert.equal(seen.at(-1), 3);
});

test("the published sanction carried by a computed table survives an unrelated or incomplete refresh", async (t) => {
  const league = { id: "l_1BFfna", name: "1. Lig", country: "TUR" };
  const matches = BEFORE.map((m) => ({ ...m, leagueId: league.id, league: league.name }));
  const { seen, draw, publish, now } = await open(t, { league, matches, source: "Vega", deduction: 9, confirmed: 9 });
  assert.equal(seen.at(-1), -6);
  now.source = "SportScore";
  now.confirmed = null;
  now.deduction = 0;
  now.missingClub = A;
  publish("2");
  await draw();
  assert.equal(seen.at(-1), -6);
  now.missingClub = null;
  now.tableSeason = "2024/2025";
  publish("3");
  await draw();
  assert.equal(seen.at(-1), -6);
  now.tableSeason = SEASON;
  publish("4");
  await draw();
  assert.equal(seen.at(-1), 3);
});

test("K8: a late answer from a link cannot become the next publication's previous score", async (t) => {
  const { now, seen, draw, publish, scout, context, act } = await open(t);
  const old = Promise.withResolvers(), current = Promise.withResolvers();
  const release = publicationChange.holdExplicitPublication("41");
  t.after(release);
  Object.assign(now, { matches: AFTER, version: "v41", wait: old.promise });
  publish("41");
  await draw();
  const pending = scout.leagueCohort(LEAGUE, scout.publicationOf(context)).promise;
  release();
  seen.length = 0;
  Object.assign(now, { matches: BEFORE, version: "v42", wait: current.promise });
  publish("42");
  await draw();
  await act(async () => { old.resolve(); await pending; });
  await draw();
  await act(() => current.resolve());
  await draw();
  assert.ok(!seen.includes(6), String(seen));
  assert.equal(seen.at(-1), 3);
});

test("K8: a pinned club does not reuse an ordinary dossier or omit its generation on dependent reads", async (t) => {
  const { now, seen, queries, draw, publish } = await open(t, {}, { detail: true });
  assert.equal(seen.at(-1), 3);
  queries.length = 0;
  t.after(publicationChange.holdExplicitPublication("1"));
  Object.assign(now, { matches: AFTER, version: "v1-pinned" });
  publish("1");
  await draw();
  assert.equal(seen.at(-1), 6);
  assert.deepEqual(queries.map(q => q.kind).sort(), ["club", "clubs", "league"]);
  for (const q of queries) {
    assert.equal(q.generation, "1");
    assert.equal(q.versioned, 0, "queued reads keep the pin even after leaving the link");
  }
});

test("K8: first render of a pinned club before its provider effect never borrows points", async (t) => {
  const { now, seen, draw, publish, context } = await open(t);
  assert.equal(seen.at(-1), 3);
  seen.length = 0;
  Object.assign(now, { matches: AFTER, version: "v41" });
  publish("41");
  context.manifest.explicitPublication = true;
  await draw();
  assert.deepEqual([...new Set(seen)], ["loading", 6]);
});
