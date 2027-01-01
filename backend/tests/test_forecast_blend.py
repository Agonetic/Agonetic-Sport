"""Private 50/50 blend of the public forecast and MatchNet before kickoff.

Failure modes written before the code. A pair captured at or after kickoff, or more
than an hour before it, must never be scored. A rescheduled, postponed, abandoned or
shoot-out match must not count. A settled match that has left the fetched calendar must
keep its score. A missing public forecast or MatchNet row must not create a pair. All
three forecasts must be scored on the same matches. Two forecasts that share no
possible result have no blend. Matches outside the test dates must be ignored.

The line-up forecast has its own sample: a match without one still counts for the original
pair, and one issued after the observation must not count at all. All line-up rows must
compare the same matches. The fitted weights stay frozen. The in-play comparison averages a
match's own checkpoints first, so a match seen often weighs no more than another, and it
drops matches that the ledger excludes or has not settled.

The match's own forecast comes from a second public read and its goals from a third. A
failed, foreign or malformed answer must cost only what it gives, never the pair, and must
leave its cause in the log. A failed one keeps the last good read. Three goals are over 2.5
and two are not, whoever scores them. Only matches in their last hour may be read.

The site gives no grid of scores and no expected goals beside the free chances since 29
December 2026. The third read still gives the expected goals, and it may close one day: the
pair and the line-up rows must go on without the goals. It gives those of one forecast only,
the one that knows the elevens as soon as there is one. They must never be taken for the plain
forecast's, whose goals must not be lost for that. Expected goals that do not give the
published chances must be refused. So must those that no published chances can check: a wrong
number kept in silence is worse than a missing one.

The public list keeps the chances from before the confirmed line-ups. A line-up row must be
compared with the public forecast that knows the elevens, never with that list. Without it the
match leaves the line-up rows and stays in the others. A malformed one must not cost the goals
of the plain forecast. The site never withdraws it, so an older copy without it must not erase
it. When MatchNet's own line-up forecast is withdrawn, the match leaves the line-up rows. A
ledger written before this change must still be readable.
"""

import contextlib
from datetime import timedelta
import io
import json
from math import exp, factorial, log, sqrt
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from prerequisites import required
from test_forecast_trial import FIX, K, MID, ROW
from vega import forecast_blend as b
from vega.forecast import outcome, score_grid

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")

SHIFT = timedelta(days=14)
KICK = K + SHIFT
PRE = KICK - timedelta(minutes=20)
MATCH = dict(FIX, time_utc=KICK.isoformat())
PREVIEW = dict(
    ROW, kickoff=KICK.isoformat(), issued=(PRE - timedelta(minutes=3)).isoformat()
)
END = dict(MATCH, status="finished", score_home=1, score_away=0, forecast=None, rates=None)


def grid(size, cells):
    rows = [[0.0] * size for _ in range(size)]
    for (home, away), p in cells.items():
        rows[home][away] = p
    return rows


# The public forecast's expected goals, before and after the elevens, and the site's correction of the low scores.
PLAIN, ELEVENS, RHO = (1.5182, 1.0665), (1.9304, 0.8127), -0.03


def chances(home, away):
    """The three chances the site publishes for these expected goals, worked out apart from its code.

    Dixon and Coles take `low` from each of the scores 1-0 and 0-1 and give it to 0-0 and 1-1 (RHO is negative).
    """
    p = [0.0] * 3
    for i in range(30):
        for j in range(30):
            p[1 + (j > i) - (i > j)] += exp(-home - away) * home**i * away**j / factorial(i) / factorial(j)
    low = -RHO * home * away * exp(-home - away)
    return dict(home=round(p[0] - low, 4), draw=round(p[1] + 2 * low, 4), away=round(p[2] - low, 4))


def over(home, away):
    """Three goals or more. The correction moves chances between scores of two goals or fewer only."""
    return 1 - exp(-home - away) * (1 + home + away + (home + away) ** 2 / 2)


# The two free reads of a match, as the site answers them since 29 December 2026.
MATCH_READ = dict(match=MID, forecast=chances(*PLAIN), form=dict(home=4.1, away=-2.3), lineups=dict(forecast=chances(*ELEVENS)), model={})
LIVE_READ = dict(match=MID, status="not_started", rates=dict(home=ELEVENS[0], away=ELEVENS[1]), lineups=True, inplay={}, rho=RHO, points=[], events=[])
PUBLIC = dict(match=MATCH_READ, live=LIVE_READ)
# Before the elevens are known: one forecast, and its own expected goals.
EARLY = dict(
    match={k: v for k, v in MATCH_READ.items() if k != "lineups"},
    live=dict({k: v for k, v in LIVE_READ.items() if k != "lineups"}, rates=dict(home=PLAIN[0], away=PLAIN[1])),
)
FULL = dict(
    PREVIEW,
    issued=(PRE - timedelta(minutes=30)).isoformat(),
    grid=grid(17, {(2, 0): 0.25, (2, 1): 0.35, (1, 1): 0.05, (2, 2): 0.15, (0, 2): 0.1, (1, 2): 0.1}),
    lineup=dict(wdl=[0.7, 0.2, 0.1], over=0.5, issued=(PRE - timedelta(minutes=30)).isoformat()),
)
RESULT = ("matchnet", "blend")
GOALS = ("matchnet_over", "blend_over")
LINEUP = ("lineup", "lineup_blend", "lineup_fit")
LINEUP_GOALS = ("lineup_over", "lineup_blend_over")


# The site's own code: what its read API answers for a stored forecast, and the grid of scores it draws from it.
SITE = """
import { readFileSync } from "node:fs";
import { createHandler } from "./backend/api/src/handler.mjs";
import { scoreGrid } from "./dashboard/shared/inplay.js";
import { levelOfRead } from "./dashboard/shared/plan-access.js";
const fitted_at = new Date("2026-12-29T01:11:15Z"), model = { q1: 0.13, q2: 0.14, q3: 0.18, q4: 0.16, q5: 0.16, q6: 0.16, after_90: 0.07, down: 0.6, up: 1.7 };
const answer = async ({ id, plain, elevens, rho }) => {
  const forecast = { ...plain, match_key: 1, season_id: 2026, model_version: "forecast-v4", fitted_at, model_matches: 1000, model_rho: 0, terms_rho: rho,
    lineup_row: elevens && { ...elevens, home_deviation: 0.1, away_deviation: 0, home_shift: 3, away_shift: 0, computed_at: fitted_at } };
  const live = { match_key: 1, season_id: 2026, status: "not_started", home_elo: 1600, away_elo: 1600, events: [],
    has_forecast: true, home_base: 0.26, home_slope: 0.93, away_base: 0.32, away_slope: 0.91, rho: 0, terms_rho: rho,
    has_model: true, version: "inplay-v3", fitted_at, matches: 1000, ...model, forecast_home_goals: plain.home_goals, forecast_away_goals: plain.away_goals,
    ...(elevens && { has_lineups: true, home_shift: 3, away_shift: 0, home_strength: 1600, away_strength: 1600,
      lineup_home_goals: elevens.home_goals, lineup_away_goals: elevens.away_goals }) };
  const read = async (sql) => [sql.includes("FROM api.match_forecasts f") ? forecast : sql.includes("FROM api.match_strengths") ? live : { v: "1" }];
  const get = async (kind) => {
    const url = `https://api.test/api/forecasts/${kind}?match=${id}`;
    if (levelOfRead(url)) throw new Error(`${url} is no longer free`);
    return (await createHandler({ read })(new Request(url))).json();
  };
  return { match: await get("match"), live: await get("live"), grids: [plain, elevens].filter(Boolean).map((f) => scoreGrid(f.home_goals, f.away_goals, rho)) };
};
process.stdout.write(JSON.stringify(await Promise.all(JSON.parse(readFileSync(0, "utf8")).map(answer))));
"""


def site(answers):
    """The public API. `answers` gives each read's body or its error, by address or by the end of its path."""

    def opened(url, timeout):
        body = answers.get(url, answers.get(url.partition("?")[0].rpartition("/")[2], TimeoutError("timed out")))
        if isinstance(body, Exception):
            raise body
        return io.StringIO(json.dumps(body))

    return patch.object(b, "urlopen", side_effect=opened)


class Blend(unittest.TestCase):
    def play(self, state, now, match=MATCH, preview=PREVIEW, public=None):
        games = [match] if match else []
        with site(public or {}), contextlib.redirect_stdout(io.StringIO()) as self.log:
            found = b.details(games, now)
        b.observe(state, now, games, {MID: preview} if preview else {}, found)

    def counts(self, state):
        rows = self.results(state)
        return [{rows[k]["n"] for k in names} for names in (RESULT, GOALS, LINEUP, LINEUP_GOALS)]

    def results(self, state):
        return {r["model"]: r for r in b.report(state)}

    def test_even_geometric_blend(self):
        p = b.blend([0.5, 0.3, 0.2], [0.6, 0.2, 0.2])
        for got, want in zip(p, (0.55178, 0.24676, 0.20146)):
            self.assertAlmostEqual(got, want, places=4)
        self.assertAlmostEqual(sum(p), 1)
        self.assertEqual(b.blend([0.5, 0.3, 0.2], [0.5, 0.3, 0.2]), [0.5, 0.3, 0.2])
        self.assertIsNone(b.blend([1, 0, 0], [0, 1, 0]))

    def test_pair_then_settle_on_the_same_match(self):
        state = {}
        self.play(state, PRE)
        self.play(state, KICK + timedelta(hours=2), END)
        rows = self.results(state)
        self.assertEqual(set(rows), {*RESULT, *GOALS, *LINEUP, *LINEUP_GOALS})
        self.assertEqual([rows[k]["n"] for k in ("matchnet", "blend", "lineup")], [1, 1, 0])
        self.assertAlmostEqual(rows["blend"]["candidate"]["log"], -log(0.55178), places=4)
        self.assertAlmostEqual(rows["blend"]["current"]["log"], -log(0.5))
        self.assertAlmostEqual(rows["matchnet"]["candidate"]["log"], -log(0.6))
        # The match leaves the fetched dates. A later correction inside them still counts.
        self.play(state, KICK + timedelta(days=9), None)
        self.assertEqual(self.results(state)["blend"]["n"], 1)
        self.play(state, KICK + timedelta(days=2), dict(END, score_away=3))
        self.assertAlmostEqual(self.results(state)["matchnet"]["candidate"]["log"], -log(0.2))

    def test_late_or_early_pairs_are_never_scored(self):
        early = dict(PREVIEW, issued=(KICK - timedelta(hours=3)).isoformat())
        for now, preview in (
            (KICK, PREVIEW),
            (KICK + timedelta(minutes=5), PREVIEW),
            (KICK - timedelta(minutes=61), early),
            (PRE, None),
            (PRE, dict(PREVIEW, home="other")),
            (PRE, dict(PREVIEW, issued=KICK.isoformat())),
        ):
            with self.subTest(now=now, preview=bool(preview)):
                state = {}
                self.play(state, now, preview=preview)
                self.play(state, KICK + timedelta(hours=2), END)
                self.assertEqual({r["n"] for r in b.report(state)}, {0})
        state = {}
        self.play(state, PRE, dict(MATCH, forecast=None))
        self.play(state, KICK + timedelta(hours=2), END)
        self.assertEqual({r["n"] for r in b.report(state)}, {0})

    def test_matches_that_do_not_count(self):
        moved = (KICK + timedelta(hours=1)).isoformat()
        for name, last in {
            "abandoned": dict(END, status="abandoned"),
            "postponed": dict(MATCH, status="postponed"),
            "moved": dict(END, time_utc=moved),
            "shoot-out": dict(END, score_penalty_home=4, score_penalty_away=3),
            "extra time": dict(END, has_playoff=True),
            "no score": dict(END, score_home=None),
        }.items():
            with self.subTest(name):
                state = {}
                self.play(state, PRE)
                self.play(state, KICK + timedelta(hours=2), last)
                self.assertEqual({r["n"] for r in b.report(state)}, {0})
        # An excluded match stays out, even if the feed later calls it finished.
        state = {}
        self.play(state, PRE)
        self.play(state, PRE + timedelta(minutes=5), dict(MATCH, status="postponed"))
        self.play(state, KICK + timedelta(hours=2), END)
        self.assertEqual({r["n"] for r in b.report(state)}, {0})

    def test_void_without_a_kickoff_stays_excluded_after_the_fixture_returns(self):
        for status in ("postponed", "awarded", "canceled", "abandoned", "not_started"):
            with self.subTest(status=status):
                state = {}
                self.play(state, PRE)
                self.play(state, PRE + timedelta(minutes=5), dict(MATCH, time_utc=None, status=status))
                self.play(state, KICK + timedelta(hours=2), END)
                self.assertEqual(state[MID]["excluded"], status != "not_started")
                self.assertEqual(self.results(state)[RESULT[0]]["n"], int(status == "not_started"))

    def test_goals_on_the_same_match(self):
        def pool(p, q):
            return sqrt(p * q) / (sqrt(p * q) + sqrt((1 - p) * (1 - q)))

        plain, elevens = over(*PLAIN), over(*ELEVENS)
        for (home, away), side in (((2, 1), 0), ((0, 3), 0), ((4, 0), 0), ((1, 1), 1), ((1, 0), 1), ((0, 0), 1)):
            with self.subTest(home=home, away=away):
                state = {}
                self.play(state, PRE, preview=FULL, public=PUBLIC)
                self.play(state, KICK + timedelta(hours=2), dict(END, score_home=home, score_away=away))
                rows = self.results(state)
                self.assertEqual({r["n"] for r in rows.values()}, {1})
                for name, public, candidate in (
                    ("matchnet_over", plain, 0.6),
                    ("blend_over", plain, pool(plain, 0.6)),
                    ("lineup_over", elevens, 0.5),
                    ("lineup_blend_over", elevens, pool(elevens, 0.5)),
                ):
                    row, chance = rows[name], abs(side - candidate)
                    self.assertAlmostEqual(row["candidate"]["log"], -log(chance), 3, msg=name)
                    self.assertAlmostEqual(row["candidate"]["brier"], 2 * (1 - chance) ** 2, 3, msg=name)
                    self.assertAlmostEqual(row["current"]["log"], -log(abs(side - public)), 3, msg=name)
        self.assertEqual([rows[k]["reference"] for k in GOALS + LINEUP_GOALS], ["current_over"] * 2 + ["current_lineup_over"] * 2)

    def test_each_forecast_keeps_its_own_goals(self):
        """The site gives the plain forecast's expected goals until the elevens are known, then the other forecast's alone."""
        with site(EARLY):
            early = b.details([MATCH], PRE)[MID]
        self.assertEqual(set(early), {"public_at", "current_over"})
        self.assertAlmostEqual(early["current_over"][0], over(*PLAIN))
        with site(PUBLIC):
            late = b.details([MATCH], PRE)[MID]
        self.assertEqual(set(late), {*early, "current_lineup", "current_lineup_over"})
        self.assertAlmostEqual(late["current_lineup_over"][0], over(*ELEVENS))
        # From the four decimals of the chances: as close as the grid the site used to give.
        self.assertAlmostEqual(late["current_over"][0], over(*PLAIN), delta=2.5e-4)
        self.assertGreater(abs(over(*PLAIN) - over(*ELEVENS)), 0.02)
        self.assertEqual({round(sum(v), 9) for k, v in late.items() if k != "public_at"}, {1})
        # Each answer is a kept copy. Here the one of the goals does not know the elevens yet: nothing is lost.
        with site(dict(PUBLIC, live=EARLY["live"])), contextlib.redirect_stdout(io.StringIO()) as output:
            other = b.details([MATCH], PRE)[MID]
        self.assertEqual(other["current_over"], early["current_over"])
        self.assertAlmostEqual(other["current_lineup_over"][0], over(*ELEVENS), delta=2.5e-4)
        self.assertEqual(output.getvalue(), "")

    @required(NODE is not None and (ROOT / "backend/api/node_modules/pg").is_dir(), "requires node and backend/api/node_modules to run the site's read API")
    def test_the_goals_are_those_of_the_site(self):
        """Its own code answers the two free reads. One that closes or stops giving the goals must fail here first, not in the ledger.

        If it stops on purpose, the ledger goes on without goals: remove this test and say so in ML_MODAL.md.
        """
        # Expected goals of real matches, 29 to 31 December 2026: a close one, a heavy favourite, two that know their elevens.
        cases = [
            ((1.51823, 1.06648), None, -0.03),
            ((3.24051, 0.60728), None, -0.03),
            ((0.94367, 1.99618), (0.91358, 2.03772), -0.03),
            ((0.96143, 1.84209), (0.87034, 1.95147), -0.08),
        ]

        def stored(goals, rho):
            """What the night job writes for a forecast."""
            home, draw, away = outcome(score_grid(*goals, rho))
            return dict(home_win=home, draw=draw, away_win=away, home_goals=goals[0], away_goals=goals[1])

        sent = [dict(id=MID, plain=stored(plain, rho), elevens=elevens and stored(elevens, rho), rho=rho) for plain, elevens, rho in cases]
        run = subprocess.run([NODE, "--input-type=module", "-e", SITE], cwd=ROOT, input=json.dumps(sent), capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        for case, answer in zip(cases, json.loads(run.stdout), strict=True):
            with self.subTest(case), site(answer):
                found = b.details([MATCH], PRE)[MID]
                want = [sum(p for i, row in enumerate(cells) for j, p in enumerate(row) if i + j > 2) for cells in answer["grids"]]
                got = [found[k][0] for k in ("current_over", "current_lineup_over") if k in found]
                self.assertEqual(len(got), len(want), found)
                # The goals given are exact, those behind the other forecast's chances as close as four decimals allow.
                self.assertAlmostEqual(got[-1], want[-1], delta=3e-5)
                self.assertAlmostEqual(got[0], want[0], delta=2.5e-4)

    def test_an_unusable_public_read_costs_only_what_it_gives(self):
        def match(**new):
            return dict(PUBLIC, match=dict(MATCH_READ, **new))

        def live(**new):
            return dict(PUBLIC, live=dict(LIVE_READ, **new))

        def rates(home, away):
            return live(rates=dict(home=home, away=away))

        alone, no_goals = [{1}, {0}, {0}, {0}], [{1}, {0}, {1}, {0}]
        for name, public, counts in (
            ("failed", {}, alone),
            ("empty", dict(PUBLIC, match={}), alone),
            ("another match", match(match="m_other1"), alone),
            ("no chances", match(forecast=dict(chances(*PLAIN), draw=None)), alone),
            ("impossible chances", match(forecast=dict(home=0.9, draw=0.9, away=0.9)), alone),
            # The read of the goals fails, or closes: the elevens stay.
            ("goals failed", dict(PUBLIC, live=TimeoutError()), no_goals),
            *((f"goals closed {n}", dict(PUBLIC, live=HTTPError("", n, "no", None, None)), no_goals) for n in (401, 403, 404)),
            ("goals withdrawn", dict(PUBLIC, live={k: v for k, v in LIVE_READ.items() if k not in ("rates", "rho")}), no_goals),
            ("no answer", dict(PUBLIC, live=None), no_goals),
            ("goals of another match", live(match="m_other1"), no_goals),
            ("no rates", live(rates=None), no_goals),
            ("no rho", live(rho=None), no_goals),
            ("one side", live(rates=dict(home=ELEVENS[0])), no_goals),
            ("text", rates(*map(str, ELEVENS)), no_goals),
            ("nothing expected", rates(0, 0), no_goals),
            ("negative", rates(-ELEVENS[0], ELEVENS[1]), no_goals),
            ("not a number", rates(float("nan"), ELEVENS[1]), no_goals),
            ("another law", live(rho=0.03), no_goals),
            ("transposed", rates(*reversed(ELEVENS)), no_goals),
            ("goals of the plain forecast", rates(*PLAIN), no_goals),
            ("goals of an earlier computation", rates(ELEVENS[0] * 1.0008, ELEVENS[1]), no_goals),
            ("the right chance for one side only", rates(1.939, 0.82), no_goals),
            ("goals taken for the plain forecast's", live(lineups=False), no_goals),
            # The copy of the chances is older than the elevens, those of the goals is not: nothing can check them.
            ("goals without their chances", dict(PUBLIC, match=EARLY["match"]), alone),
            ("goals without their chances, another law", dict(match=EARLY["match"], live=dict(LIVE_READ, rho=-0.04)), alone),
        ):
            with self.subTest(name):
                state = {}
                self.play(state, PRE, preview=FULL, public=public)
                self.assertEqual(self.log.getvalue().count("\n"), 1)
                self.play(state, KICK + timedelta(hours=2), END)
                self.assertEqual(self.counts(state), counts)
        # A malformed line-up forecast leaves the plain one, and its goals while the site still gives them.
        for live, kept in ((EARLY["live"], 1), (LIVE_READ, 0)):
            state = {}
            self.play(state, PRE, preview=FULL, public=dict(match=dict(MATCH_READ, lineups=dict(forecast=dict(home=0.6))), live=live))
            self.assertTrue(self.log.getvalue().startswith(f"Public forecast unavailable {MID} KeyError 'draw'\n"))
            self.play(state, KICK + timedelta(hours=2), END)
            self.assertEqual(self.counts(state), [{1}, {kept}, {0}, {0}])
        # The goals also need MatchNet's own grid, and a line-up forecast that gives them.
        state = {}
        self.play(state, PRE, preview=dict(FULL, grid=None, lineup=dict(FULL["lineup"], over=None)), public=PUBLIC)
        self.play(state, KICK + timedelta(hours=2), END)
        self.assertEqual(self.counts(state), [{1}, {0}, {1}, {0}])

    def test_a_failed_read_keeps_the_last_good_one(self):
        state = {}
        first = PRE - timedelta(minutes=15)
        self.play(state, first, preview=FULL, public=PUBLIC)
        goals = {k: v for k, v in state[MID]["pre"].items() if k.endswith("_over")}
        self.assertEqual(len(goals), 6)
        self.play(state, PRE, preview=FULL, public=None)
        pre = state[MID]["pre"]
        self.assertEqual((pre["at"], pre["public_at"]), (PRE.isoformat(), first.isoformat()))
        self.assertEqual([round(v, 9) for v in pre["matchnet_rates"]], [1.65, 1.1])
        self.assertEqual(json.loads(json.dumps(state, allow_nan=False)), state)
        # An older copy from the cache, then the goals' read closed, then MatchNet's line-up forecast withdrawn.
        later = PRE + timedelta(minutes=5)
        self.play(state, later, preview=FULL, public=dict(PUBLIC, match=EARLY["match"]))
        self.assertEqual(state[MID]["pre"]["public_at"], later.isoformat())
        self.play(state, later, preview=FULL, public=dict(PUBLIC, live=HTTPError("", 403, "no", None, None)))
        self.assertEqual({k: state[MID]["pre"][k] for k in goals}, goals)
        withdrawn = json.loads(json.dumps(state))
        self.play(state, KICK + timedelta(hours=2), END)
        self.assertEqual(self.counts(state), [{1}] * 4)
        self.play(withdrawn, later, preview={k: v for k, v in FULL.items() if k != "lineup"}, public=PUBLIC)
        self.play(withdrawn, KICK + timedelta(hours=2), END)
        self.assertEqual(self.counts(withdrawn), [{1}, {1}, {0}, {0}])

    def test_a_ledger_from_before_the_goals(self):
        old = dict(at=PRE.isoformat(), current=[0.5, 0.3, 0.2], matchnet=[0.6, 0.2, 0.2], blend=[0.55, 0.25, 0.2])
        old.update(lineup=[0.7, 0.2, 0.1], lineup_blend=[0.6, 0.25, 0.15], lineup_fit=[0.6, 0.25, 0.15])
        state = {MID: dict(identity=["h", "a", KICK.isoformat()], league="Premier League", pre=old, score=None, excluded=False, absent=False)}
        self.play(state, KICK + timedelta(hours=2), END)
        self.assertEqual(self.counts(state), [{1}, {0}, {0}, {0}])

    def test_only_the_last_hour_is_read(self):
        soon = {"m_due": 20, "m_edge": 60, "m_down": 30, "m_early": 61, "m_started": 0, "m_past": -5}
        games = [dict(id=k, status="not_started", time_utc=(PRE + timedelta(minutes=v)).isoformat()) for k, v in soon.items()]
        games += [dict(games[0], id="m_off", status="postponed"), dict(games[0], id="m_undated", time_utc=None)]

        def url(read, mid):
            return b.API.removesuffix("fixtures") + f"forecasts/{read}?match={mid}"

        answers = {url(read, mid): dict(body, match=mid) for mid in ("m_due", "m_edge") for read, body in PUBLIC.items()}
        output = io.StringIO()
        with site(answers) as opened, contextlib.redirect_stdout(output):
            found = b.details(games, PRE)
        self.assertEqual({k for k, v in found.items() if v}, {"m_due", "m_edge"})
        # A dead API costs one wait a match, not two.
        self.assertEqual(sorted(c.args[0] for c in opened.call_args_list), sorted([*answers, url("match", "m_down")]))
        self.assertEqual({c.kwargs["timeout"] for c in opened.call_args_list}, {12})
        self.assertEqual(output.getvalue(), "Public forecast unavailable m_down TimeoutError timed out\n")
        closed = {**answers, url("live", "m_edge"): HTTPError("", 403, "Forbidden", None, None)}
        with site(closed), contextlib.redirect_stdout(io.StringIO()) as output:
            b.details(games[:2], PRE)
        self.assertEqual(output.getvalue(), "Public goals unavailable m_edge HTTPError HTTP Error 403: Forbidden\n")

    def test_line_up_forecast_beside_the_original_pair(self):
        issued = (PRE - timedelta(minutes=1)).isoformat()
        ready = dict(PREVIEW, lineup=dict(wdl=[0.7, 0.2, 0.1], issued=issued))
        state = {}
        self.play(state, PRE, preview=ready, public=PUBLIC)
        self.play(state, KICK + timedelta(hours=2), END)
        rows = self.results(state)
        self.assertEqual({rows[k]["n"] for k in RESULT + LINEUP}, {1})
        self.assertAlmostEqual(rows["matchnet"]["candidate"]["log"], -log(0.6))
        self.assertAlmostEqual(rows["matchnet"]["current"]["log"], -log(0.5))
        self.assertAlmostEqual(rows["lineup"]["candidate"]["log"], -log(0.7))
        # Against the public forecast that knows the elevens, not the list's (0.5).
        knows = b.published(MATCH_READ["lineups"]["forecast"])
        for name in LINEUP:
            self.assertAlmostEqual(rows[name]["current"]["log"], -log(knows[0]))
            self.assertEqual(rows[name]["reference"], "current_lineup")
        self.assertAlmostEqual(rows["lineup_blend"]["candidate"]["log"], -log(b.blend(knows, [0.7, 0.2, 0.1])[0]))
        # Fitted weights, worked by hand on log odds against the draw. They keep the input they were fitted on.
        c, m = (log(5 / 3), log(2 / 3)), (log(3.5), log(0.5))
        home = 0.654999 * c[0] + 0.351873 * c[1] + 0.585698 * m[0] - 0.15697 * m[1] - 0.199036
        away = 0.392184 * c[0] + 0.690235 * c[1] - 0.107966 * m[0] + 0.570801 * m[1] - 0.235433
        want = 2.718281828459045**home / (1 + 2.718281828459045**home + 2.718281828459045**away)
        self.assertAlmostEqual(rows["lineup_fit"]["candidate"]["log"], -log(want))
        for bad in (
            dict(wdl=[0.7, 0.2, 0.1], issued=(PRE + timedelta(minutes=1)).isoformat()),
            dict(wdl=[0.7, 0.7, 0.1], issued=issued),
            # No fitted forecast from a chance of zero. The three rows must keep the same matches.
            dict(wdl=[0.8, 0.2, 0.0], issued=issued),
            None,
        ):
            state = {}
            self.play(state, PRE, preview=dict(PREVIEW, lineup=bad), public=PUBLIC)
            self.play(state, KICK + timedelta(hours=2), END)
            self.assertEqual([self.results(state)[k]["n"] for k in ("matchnet", "lineup", "lineup_fit")], [1, 0, 0])
        self.assertIsNone(b.stack([1, 0, 0], [0.5, 0.3, 0.2]))

    def test_running_comparison_weighs_each_match_once(self):
        def match(score, **new):
            return dict(pre=None, score=score, excluded=False, absent=False, **new)

        seen = dict(current=[0.5, 0.3, 0.2], chances=[0.6, 0.2, 0.2])
        worse = dict(current=[0.5, 0.3, 0.2], chances=[0.4, 0.4, 0.2])
        state = {"a": match([1, 0]), "b": match([2, 0]), "c": match(None), "d": dict(match([1, 0]), excluded=True)}
        play = {"a": {"1": seen, "2": seen, "3": seen}, "b": {"4": worse}, "c": {"1": seen}, "d": {"1": seen}, "gone": {"1": seen}}
        out = b.running_report(state, play)
        self.assertEqual((out["n"], out["checkpoints"]), (2, 4))
        self.assertAlmostEqual(out["delta"], ((log(0.5) - log(0.6)) + (log(0.5) - log(0.4))) / 2)
        self.assertIsNone(out["interval"])
        empty = b.running_report({}, play)
        self.assertEqual((empty["n"], empty["delta"]), (0, None))
        many = {str(i): match([1, 0]) for i in range(6)}
        low, high = b.running_report(many, {k: {"1": seen} for k in many})["interval"]
        self.assertAlmostEqual(low, log(0.5) - log(0.6))
        self.assertAlmostEqual(high, low)

    def test_dates(self):
        for start in (b.START - timedelta(seconds=1), b.STOP):
            state = {}
            self.play(state, start - timedelta(minutes=20), dict(MATCH, time_utc=start.isoformat()))
            self.assertEqual(state, {})
        self.assertEqual({r["n"] for r in b.report({})}, {0})
