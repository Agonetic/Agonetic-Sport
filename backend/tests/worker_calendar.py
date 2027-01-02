"""A season calendar served to a real worker after the catalogue is ready."""

import test_worker as base


class CalendarFixture:
    setUpClass = classmethod(base.WorkerTest.setUpClass.__func__)
    tearDownClass = classmethod(base.WorkerTest.tearDownClass.__func__)
    drain, mid, at = base.WorkerTest.drain, base.WorkerTest.mid, base.WorkerTest.at

    def setUp(self):
        base.WorkerTest.setUp(self)
        # The catalogue, then the league's season calendar, as every week.
        self.at(self.now)
        self.drain()

    def season_calendar(self, *items, answers=True):
        """The league's calendar as the source gives it now, written by the worker."""
        league = {"id": self.league["id"], "name": self.league["name"]}
        self.api.routes[f"/leagues/{league['id']}/matches"] = {"league": league, "matches": list(items)}
        for item in items if answers else ():
            self.api.routes["/matches/" + item["id"]] = item
            self.api.routes.update(base.details(item["id"]))
        edition = self.db.execute("SELECT id FROM core.competition_seasons LIMIT 1").fetchone()[0]
        self.db.execute("DELETE FROM ops.fetch_jobs WHERE family='league_matches'")
        base.planner.enqueue(self.db, "reference", "league_matches", competition_season_id=edition, run_after=self.now)
        self.drain()
