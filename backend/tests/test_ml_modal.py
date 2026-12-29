"""Private workflow failures. Reject ambiguity, unfinished fixtures, changed scores,
wrong competition, a model release mismatch and partial results. The same match can
be replayed idempotently. A corrected fixture must invalidate the previous result.
"""

import tempfile
import unittest
from datetime import UTC
from pathlib import Path

from vega.ml_modal import dispatch, read_report

PINS = {m: str(n) * 64 for n, m in enumerate(("lem", "matchnet", "tacticrl"), 1)}
FIXTURE = {
    "id": "m_0vHscK",
    "date": "2026-11-25",
    "season": "2026/2027",
    "league": {"id": "l_0bfbkO"},
    "home_team": {"name": "Sporting Clube de Portugal", "id": "t_1"},
    "away_team": {"name": "Manchester United FC", "id": "t_2"},
    "score_home": 2,
    "score_away": 2,
    "status": "finished",
}
ROW = {
    "match_id": "60hbuz490ko3ybbb9wll0z4lw",
    "match_date": "2026-11-25",
    "competition": "UCL",
    "season": "2026-2027",
    "home_team": "Sporting Clube de Portugal",
    "away_team": "Manchester United FC",
    "home_score": "2",
    "away_score": "2",
    "match_status": "Played",
}


class ModalWorkflow(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.calls = []

    def score(self, model, request):
        self.calls.append((model, request))
        return {
            "model": model,
            "release": PINS[model],
            "visibility": "private",
            "mode": "archive",
            "public_eligible": False,
            "output": {"match_id": request["match_id"]},
        }

    def test_delivery(self):
        def run(f):
            return dispatch(self.root, f, [ROW], PINS, self.score)

        self.assertEqual(run(FIXTURE), "completed")
        n = len(self.calls)
        self.assertEqual({m for m, _ in self.calls}, set(PINS))
        self.assertEqual(
            {r["horizon"] for m, r in self.calls if m == "matchnet"}, {"J2", "T60"}
        )
        self.assertEqual(run(FIXTURE), "cached")
        self.assertEqual(len(self.calls), n)
        self.assertEqual(
            read_report(self.root, FIXTURE["id"], PINS)["opta_id"], ROW["match_id"]
        )
        self.assertEqual(run(dict(FIXTURE, score_home=3)), "unavailable")
        self.assertIsNone(read_report(self.root, FIXTURE["id"], PINS))

    def test_no_guessing(self):
        for f, rows in [
            (FIXTURE, [ROW, dict(ROW, match_id="other")]),
            (dict(FIXTURE, status="live"), [ROW]),
            (dict(FIXTURE, league={"id": "l_other"}), [ROW]),
            (dict(FIXTURE, away_team=FIXTURE["home_team"]), [ROW]),
            (FIXTURE, []),
        ]:
            self.assertEqual(
                dispatch(self.root, f, rows, PINS, self.score), "unavailable"
            )
        self.assertFalse(self.calls)

    def test_no_partial_results(self):
        def bad(model, request):
            out = self.score(model, request)
            if model == "tacticrl":
                out["release"] = "a" * 64
            return out

        with self.assertRaises(ValueError):
            dispatch(self.root, FIXTURE, [ROW], PINS, bad)
        self.assertIsNone(read_report(self.root, FIXTURE["id"], PINS))
        with self.assertRaises(ValueError):
            read_report(self.root, "../private", PINS)


class InferenceIntake(unittest.TestCase):
    """Deduplicate identical payloads, recheck clocks at inference, prevent unpinned
    or stale calendar delivery and preserve the original coverage document.
    """

    def test_native_calendar(self):
        from datetime import datetime

        from test_ml_matchnet_v51 import HASH, coverage, inputs
        from vega.ml_modal import inference_request

        for h in ("J2", "T60"):
            data = inputs(h)
            source = coverage(data)
            request = {
                "mode": "forecast",
                "input": data,
                "coverage": source,
                "coverage_sha256": HASH(source).hex(),
            }
            ready = datetime.fromisoformat(data["latest"])
            native = inference_request("matchnet", request, ready)
            self.assertEqual(
                native["completed_sha256"], source["history_content_sha256"]
            )
            self.assertEqual(
                native["coverage_sha256"],
                HASH(native["input"]["history_manifest"]).hex(),
            )
            self.assertNotIn("history_manifest", data)
            self.assertIn("history_content_sha256", source)
            for stamp in (
                datetime(2026, 12, 15, tzinfo=UTC),
                datetime(2027, 1, 6, tzinfo=UTC),
            ):
                with self.assertRaises(ValueError):
                    inference_request("matchnet", request, stamp)
            source["days"].clear()
            with self.assertRaises(ValueError):
                inference_request("matchnet", request, ready)

    def test_old_deferred_model_cannot_block_a_different_model_on_repeated_passes(self):
        import contextlib
        import io
        import os
        from vega.ml_modal import drain, receive

        for count in (31, 32, 90):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as d:
                pending, done = Path(d) / "pending", Path(d) / "done"
                pending.mkdir()
                def enqueue(model, request, order):
                    path = receive(pending, model, request, PINS) + ".json"
                    os.utime(pending / path, (100000 + order, 100000 + order))
                    return done / path
                stalled = [enqueue("lem", {"mode": "events", "packet": {
                    "as_of": "2024-01-01T00:00:00Z", "records": [i]}}, i) for i in range(count)]
                calls = []
                def mock_modal(model, request):
                    calls.append(model)
                    if model == "lem":
                        raise ConnectionError
                    return {"ok": True}
                for n in range(2):
                    dest = enqueue("tacticrl", dict(mode="signing", as_of_date="2024-01-01", club_id=1,
                                                    player_id=n + 1), count+n)
                    calls.clear()
                    with contextlib.redirect_stdout(io.StringIO()):
                        result = drain(pending, done, PINS, mock_modal)
                    with self.subTest(n=n, model="healthy"):
                        self.assertTrue(dest.exists(), result)
                        self.assertEqual((result["processed"], calls.count("tacticrl")), (1, 1))
                    with self.subTest(n=n, model="unavailable"):
                        self.assertEqual(result["deferred"], calls.count("lem"))
                        self.assertGreater(result["deferred"], 0)
                        self.assertLessEqual(result["deferred"], 32 // len(PINS))
                        self.assertFalse(any(path.exists() for path in stalled))
                # Recovery keeps FIFO per model and retains the ordinary eight-result cap.
                succeeded = []
                result = drain(pending, done, PINS, lambda model, request: succeeded.extend(request["packet"]["records"]))
                self.assertEqual(result, {"processed": 8, "rejected": 0, "deferred": 0})
                self.assertEqual(succeeded, list(range(8)))

    def test_intake(self):
        from vega.ml_modal import drain, receive

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pending = root / "pending"
            done = root / "done"
            pending.mkdir()
            done.mkdir()
            req = {
                "mode": "signing",
                "club_id": "club",
                "player_id": "player",
                "as_of_date": "2026-03-01",
            }
            key = receive(pending, "tacticrl", req, PINS)
            self.assertEqual(
                key, receive(pending, "tacticrl", dict(reversed(req.items())), PINS)
            )
            calls = []

            def run(model, body):
                calls.append(body)
                return {
                    "visibility": "private",
                    "release": PINS[model],
                    "model": model,
                    "output": {},
                }

            self.assertEqual(drain(pending, done, PINS, run)["processed"], 1)
            self.assertEqual(drain(pending, done, PINS, run)["processed"], 0)
            self.assertEqual(calls, [req])
            with self.assertRaises(ValueError):
                receive(pending, "lem", req, PINS)
            with self.assertRaises(ValueError):
                receive(pending, "tacticrl", dict(req, as_of_date="2999-01-01"), PINS)
