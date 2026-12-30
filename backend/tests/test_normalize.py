import json
from pathlib import Path
import unittest
from vega.normalize import normalize_family, number, NormalizationError

P = {"id": "p_123456", "name": "Example"}
T = {"id": "t_123456", "name": "Example Team"}
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "match_m_08LEIz"


class NormalizeTest(unittest.TestCase):
    def test_numbers_strict(self):
        self.assertEqual(number(0, "smallint"), 0)
        for v in [1.1, 32768, float("nan"), float("inf"), True]:
            with self.assertRaises(NormalizationError):
                number(v, "smallint")
        with self.assertRaises(NormalizationError):
            number("3.5e38", "real")

    def test_empty_shots_and_events_are_known(self):
        for family, data in [("shots", {"periods": []}), ("events", {"events": []})]:
            result = normalize_family(family, data)
            self.assertEqual(result.coverage, "ok")
            self.assertEqual(result.rows, {})

    def test_source_gaps_seen_on_live_matches(self):
        # 2026-11-08: no shot map ("periods": null) is an unavailable family, not an error.
        self.assertEqual(normalize_family("shots", {"match_id": "m_123456", "periods": None}).coverage, "unavailable")
        # A shot without its shooter ({"id": ""}) is kept, unattributed.
        shot = {"team_id": "t_123456", "player": {"id": "", "name": "", "position_id": None, "image_url": None}, "x": 90, "y": 50}
        rows = normalize_family("shots", {"periods": [{"period": "FirstHalf", "shots": [shot]}]}).rows["core.shots"]
        self.assertEqual([r["player_id"] for r in rows], [None])
        # A blank shirt number is none; a player listed twice keeps his first entry.
        side = lambda players: {"formation": "4-3-3", "starters": players, "subs": [dict(P, player_id="p_123456", shirt_number="12")]}
        data = {"home_team": T, "away_team": {"id": "t_654321", "name": "Other"},
                "home": side([dict(P, player_id="p_123456", shirt_number="")]), "away": side([])}
        data["away"]["subs"] = []
        data["home"]["starters"][0]["pitch_x"] = 0.5
        players = normalize_family("lineups", data).rows["core.lineup_players"]
        self.assertEqual([(r["player_id"], r["is_starter"], r.get("shirt_number"), r["pitch_x"]) for r in players], [("p_123456", True, None, 0.5)])
        with self.assertRaises(NormalizationError):
            normalize_family("lineups", dict(data, home=side([dict(P, player_id="p_123456", shirt_number="x")])))

    def test_player_groups_preserve_zero_and_fraction(self):
        groups = [
            {
                "key": "top_stats",
                "stats": {
                    "passes": {
                        "key": "accurate_passes",
                        "stat": {
                            "type": "fractionWithPercentage",
                            "value": 0,
                            "total": 2,
                        },
                    },
                    "x": {
                        "key": "expected_goals",
                        "stat": {"type": "double", "value": 0},
                    },
                },
            }
        ]
        row = normalize_family(
            "players", [{"player": P, "team_id": T["id"], "stats": groups}]
        ).rows["core.player_match_stats"][0]
        self.assertEqual(
            (row["accurate_passes"], row["accurate_passes_total"], row["xg"]),
            (0, 2, 0.0),
        )

    def test_advanced_zeros_only_for_observed_breakdown(self):
        row = normalize_family(
            "advanced_players",
            {
                "players": [
                    {
                        "player": P,
                        "team_id": T["id"],
                        "creation": {
                            "sca_breakdown": {"pass_live": 3},
                            "chances_created": 4,
                        },
                    }
                ]
            },
        ).rows["core.player_match_advanced"][0]
        self.assertEqual(row["sca_pass_live"], 3)
        self.assertEqual(row["sca_shot"], 0)
        self.assertNotIn("chances_created", row)
        row = normalize_family(
            "advanced_players",
            {"players": [{"player": P, "team_id": T["id"], "creation": {}}]},
        ).rows["core.player_match_advanced"][0]
        self.assertNotIn("sca_shot", row)

    def test_heatmap_shape_and_frame(self):
        data = {
            "grid": {"length": 16, "width": 12, "frame": "acting_ltr"},
            "teams": [{"team": T, "actions": 3, "cells": [[15, 11, 3]]}],
            "players": [],
        }
        row = normalize_family("heatmaps", data).rows["core.team_heatmaps"][0]
        self.assertEqual(len(row["cells"]), 192)
        self.assertEqual(row["cells"][191], 3)
        data["grid"]["frame"] = "home_ltr"
        with self.assertRaises(NormalizationError):
            normalize_family("heatmaps", data)

    def test_source_gaps_seen_on_the_backfill(self):
        # 2026-11-12, seen on 97 line-ups of one league: a coach the source does not name ({"name": ""}) is none.
        side = lambda coach: {"formation": "4-2-3-1", "coach": coach, "starters": [dict(P, player_id="p_123456")], "subs": []}
        data = {"home_team": T, "away_team": {"id": "t_654321", "name": "Other"}, "home": side({"name": ""}), "away": side({"name": "Ana Coach"})}
        got = normalize_family("lineups", data)
        self.assertEqual([r.get("coach_id") for r in got.rows["core.lineups"]], [None, "Ana Coach"])
        self.assertEqual([r.natural_name for r in got.references if r.entity_type == "coach"], ["Ana Coach"])
        with self.assertRaises(NormalizationError):
            normalize_family("lineups", dict(data, home=side({"name": 7})))
        # A line-up not published yet names a formation and no player: unavailable, to be asked again.
        empty = {"formation": "4-3-3", "confirmed": True, "starters": None, "subs": None}
        self.assertEqual(normalize_family("lineups", dict(data, home=empty, away=empty)).coverage, "unavailable")
        # One side published: it is kept, the other has its formation and no player.
        half = normalize_family("lineups", dict(data, home=empty))
        self.assertEqual((half.coverage, len(half.rows["core.lineups"]), [r["team_id"] for r in half.rows["core.lineup_players"]]), ("ok", 2, ["t_654321"]))
        # Extra time: the statistics of its two halves are left out; the match and its halves are kept.
        item = {"key": "total_shots", "home": "9", "away": "4", "format_type": "integer"}
        stats = {"home_team": T, "away_team": {"id": "t_654321", "name": "Other"},
                 "periods": [{"period": name, "groups": [{"items": [item]}]} for name in ("All", "FirstHalf", "SecondHalf", "FirstExtraHalf", "SecondExtraHalf")]}
        rows = normalize_family("stats", stats).rows["core.team_match_stats"]
        self.assertEqual(sorted({r["period"] for r in rows}), ["all", "first_half", "second_half"])
        with self.assertRaises(NormalizationError):  # a period nobody knows is still refused
            normalize_family("stats", dict(stats, periods=[{"period": "ThirdHalf", "groups": []}]))

    def test_fields_the_collector_left_out_until_november_2026(self):
        # The source's own answers of 12 November 2026 (a Premier League match, a Serie B one).
        items = [
            {"key": "physical_metrics_distance_covered", "home": "116276", "away": "108097", "format_type": "distance"},
            {"key": "physical_metrics_number_of_sprints", "home": "96", "away": "97", "format_type": "integer"},
            {"key": "physical_metrics_running", "home": "24904", "away": "22307", "format_type": "distance"},
            {"key": "physical_metrics_sprinting", "home": "1731", "away": "1702", "format_type": "distance"},
            {"key": "poss_won_att_3rd", "home": "3", "away": "3", "format_type": "integer"},
            {"key": "poss_won_mid_3rd", "home": "19", "away": "22", "format_type": "integer"},
            {"key": "poss_won_def_3rd", "home": "18", "away": "16", "format_type": "integer"},
            {"key": "ppda", "home": "7.60", "away": "16.70", "format_type": "double"},
            {"key": "recoveries", "home": "47", "away": "46", "format_type": "integer"},
            {"key": "final_third_entries", "home": "38 (68%)", "away": "32 (55%)", "format_type": "integerWithPercentage"},
            {"key": "penalty_area_entries", "home": "13 (68%)", "away": "6 (25%)", "format_type": "integerWithPercentage"},
        ]
        stats = {"home_team": T, "away_team": {"id": "t_654321", "name": "Other"}, "periods": [{"period": "All", "groups": [{"items": items}]}]}
        got = normalize_family("stats", stats)
        self.assertEqual(got.unknown_paths, set())
        home, away = got.rows["core.team_match_stats"]
        self.assertEqual([home[k] for k in ("distance_m", "sprints", "running_m", "sprinting_m")], [116276.0, 96, 24904.0, 1731.0])
        self.assertEqual([home[k] for k in ("poss_won_att_3rd", "poss_won_mid_3rd", "poss_won_def_3rd", "recoveries")], [3, 19, 18, 47])
        self.assertEqual((home["ppda"], away["ppda"]), (7.6, 16.7))
        self.assertEqual([away[k] for k in ("final_third_entries", "final_third_entries_pct", "penalty_area_entries", "penalty_area_entries_pct")], [32, 55.0, 6, 25.0])
        # A player's walking, running and sprinting distances can carry his total distance covered.
        stat = lambda key, value: {"key": key, "stat": value}
        groups = [{"stats": {
            "Running": stat("physical_metrics_running", {"total": 12102, "type": "distanceWithPercentage", "value": 2865}),
            "Sprinting": stat("physical_metrics_sprinting", {"total": 12102, "type": "distanceWithPercentage", "value": 98}),
            "Walking": stat("physical_metrics_walking", {"type": "distance", "value": 4012}),
            "Saved penalties in shootout": stat("saved_penalties_in_shootout", {"type": "integer", "value": 2}),
        }}]
        from vega import normalize as module

        class Out:
            def __init__(self):
                self.unknown_paths = set()

        out, row = Out(), {}
        module._player_stats(out, row, groups)
        self.assertEqual(out.unknown_paths, set())
        self.assertEqual([row[k] for k in ("running_m", "sprinting_m", "distance_m", "walking_m", "shootout_penalties_saved")], [2865.0, 98.0, 12102.0, 4012.0, 2])
        # Walking sent as distanceWithPercentage maps its .total to distance_m without logging unknown_fields.
        out_walk, row_walk = Out(), {}
        module._player_stats(out_walk, row_walk, [{"stats": {
            "Walking": stat("physical_metrics_walking", {"total": 12102, "type": "distanceWithPercentage", "value": 4012}),
        }}])
        self.assertEqual(out_walk.unknown_paths, set())
        self.assertEqual((row_walk["walking_m"], row_walk["distance_m"]), (4012.0, 12102.0))

    def test_official_shot_enums_and_both_team_stat_percentages(self):
        shot = {
            "team_id": T["id"],
            "player": P,
            "event_type": "AttemptSaved",
            "shot_type": "OtherBodyParts",
            "situation": "IndividualPlay",
        }
        got = normalize_family(
            "shots", {"periods": [{"period": "FirstHalf", "shots": [shot]}]}
        ).rows["core.shots"][0]
        self.assertEqual(
            (got["outcome"], got["body_part"], got["situation"]),
            ("saved", "other", "individual_play"),
        )
        data = {
            "home_team": T,
            "away_team": {"id": "t_abcdef"},
            "periods": [
                {
                    "period": "All",
                    "groups": [
                        {
                            "items": [
                                {
                                    "key": "long_balls_accurate",
                                    "home": "3 (60%)",
                                    "away": "0 (0%)",
                                    "format_type": "integerWithPercentage",
                                }
                            ]
                        }
                    ],
                }
            ],
        }
        home, away = normalize_family("stats", data).rows["core.team_match_stats"]
        self.assertEqual(
            (
                home["long_balls_accurate"],
                home["long_balls_pct"],
                away["long_balls_pct"],
            ),
            (3, 60, 0),
        )

    def test_dates_match_identity_and_unknown_error_sanitization(self):
        match = {
            "id": "m_123456",
            "home_team": T,
            "away_team": {"id": "t_abcdef"},
            "date": "2026-01-01",
            "time_utc": "2026-01-01T12:00:00Z",
            "status": "finished",
        }
        self.assertEqual(
            str(
                normalize_family("summary", match).rows["core.matches"][0]["match_date"]
            ),
            "2026-01-01",
        )
        # The day calendar lists a match with its kick-off and no day: the day is the
        # kick-off's UTC day. A match without a kick-off says nothing about its day.
        listed = {k: v for k, v in match.items() if k != "date"}
        listed["time_utc"] = "2026-01-03T00:30:00Z"
        row = normalize_family("date", {"date": "2026-01-03", "matches": [listed]}).rows["core.matches"][0]
        self.assertEqual(str(row["match_date"]), "2026-01-03")
        listed["time_utc"] = None
        row = normalize_family("date", {"date": "2026-01-03", "matches": [listed]}).rows["core.matches"][0]
        self.assertNotIn("match_date", row)
        with self.assertRaises(NormalizationError):
            normalize_family(
                "events", {"match_id": "m_654321", "events": []}, match_id="m_123456"
            )
        # A new event kind keeps the event, type empty, reported as a path; a value that is
        # not a code word is never echoed.
        got = normalize_family("events", {"events": [{"event_type": "VarDecision", "minute": 12}, {"event_type": "<b>x</b>"},
                                                     {"event_type": "SecondYellow", "minute": 80}]})
        self.assertEqual([r["event_type"] for r in got.rows["core.match_events"]], [None, None, "second_yellow"])
        self.assertEqual(got.unknown_paths, {"event.event_type.VarDecision", "event.event_type.invalid"})

    def test_unknown_paths_only_and_bad_formats(self):
        data = {"events": [], "future_metric": {"secret": "DO_NOT_LOG"}}
        got = normalize_family("events", data)
        self.assertEqual(got.unknown_paths, {"events.future_metric"})
        self.assertNotIn("DO_NOT_LOG", str(got.unknown_paths))
        data = {
            "home_team": T,
            "away_team": {"id": "t_abcdef"},
            "periods": [
                {
                    "period": "All",
                    "groups": [
                        {
                            "items": [
                                {
                                    "key": "passes",
                                    "home": "10",
                                    "away": "11",
                                    "format_type": "unknown",
                                }
                            ]
                        }
                    ],
                }
            ],
        }
        with self.assertRaises(NormalizationError):
            normalize_family("stats", data)

    def test_official_documented_family_shapes(self):
        cases = {
            "leagues": {
                "leagues": [
                    {
                        "id": "l_123456",
                        "name": "League",
                        "country_code": "FRA",
                        "seasons": ["2025/2026"],
                    }
                ]
            },
            "league": {"id": "l_123456", "name": "League", "season": "2025/2026"},
            "league_matches": {"league": {"id": "l_123456"}, "matches": []},
            "date": {"matches": []},
            "team": T,
            "player": P,
            "summary": {
                "id": "m_123456",
                "home_team": T,
                "away_team": {"id": "t_abcdef"},
            },
            "momentum": {"points": []},
            "h2h": {"home_wins": 0, "draws": 0, "away_wins": 0, "total_matches": 0},
            "players_halves": {"players": []},
            "advanced": {"teams": []},
            "advanced_network": {"networks": []},
            "stats": {"home_team": T, "away_team": {"id": "t_abcdef"}, "periods": []},
        }
        for family, data in cases.items():
            with self.subTest(family=family):
                self.assertEqual(normalize_family(family, data).coverage, "ok")

    def test_confirmed_player_source_aliases(self):
        aliases = {
            "Offsides": "offsides",
            "clearance_off_the_line": "clearances_off_line",
            "conceded_penalties": "penalties_conceded",
            "expected_goals_on_target_faced": "xgot_faced",
            "headed_clearance": "headed_clearances",
            "keeper_diving_save": "diving_saves",
            "keeper_high_claim": "high_claims",
            "keeper_sweeper": "sweeper_actions",
            "last_man_tackle": "last_man_tackles",
            "saved_penalties": "penalties_saved",
        }
        groups = [
            {
                "stats": {
                    key: {
                        "key": key,
                        "stat": {
                            "type": "double" if target == "xgot_faced" else "integer",
                            "value": 0,
                        },
                    }
                    for key, target in aliases.items()
                }
            }
        ]
        result = normalize_family(
            "players", [{"player": P, "team_id": T["id"], "stats": groups}]
        )
        row = result.rows["core.player_match_stats"][0]
        self.assertEqual(
            {target: row[target] for target in aliases.values()},
            {target: 0 for target in aliases.values()},
        )
        self.assertFalse(result.unknown_paths)

    def test_reference_unknown_paths_and_nonstring_enum_are_safe(self):
        for family, data, key in [
            (
                "league",
                {"id": "l_123456", "name": "League", "new_prop": "dont-log"},
                "league.new_prop",
            ),
            (
                "team",
                {"id": "t_123456", "name": "Team", "new_prop": "dont-log"},
                "team.new_prop",
            ),
            (
                "player",
                {"id": "p_123456", "name": "Player", "new_prop": "dont-log"},
                "player.new_prop",
            ),
        ]:
            result = normalize_family(family, data)
            self.assertIn(key, result.unknown_paths)
            self.assertNotIn("dont-log", str(result.unknown_paths))
        with self.assertRaises(NormalizationError):
            normalize_family(
                "shots", {"periods": [{"period": ["untrusted"], "shots": []}]}
            )

    def test_pilot_source_aliases_and_fraction_totals(self):
        team_alias = {
            "big_chance_missed_title": "big_chances_missed",
            "duel_won": "duels_won",
            "expected_goals_non_penalty": "npxg",
            "Offsides": "offsides",
            "player_throws": "throw_ins",
        }
        items = [
            {
                "key": key,
                "home": "0",
                "away": "0",
                "format_type": "double" if col == "npxg" else "integer",
            }
            for key, col in team_alias.items()
        ]
        data = {
            "home_team": T,
            "away_team": {"id": "t_abcdef"},
            "periods": [{"period": "All", "groups": [{"items": items}]}],
        }
        result = normalize_family("stats", data)
        row = result.rows["core.team_match_stats"][0]
        self.assertFalse(result.unknown_paths)
        for col in team_alias.values():
            self.assertEqual(row[col], 0)
        totals = {
            "aerials_won": "aerials_total",
            "dribbles_succeeded": "dribbles_total",
            "ground_duels_won": "ground_duels_total",
            "long_balls_accurate": "long_balls_total",
        }
        entries = {
            key: {
                "key": key,
                "stat": {"type": "fractionWithPercentage", "value": 0, "total": 2},
            }
            for key in totals
        }
        entries["Shot map"] = {"key": "", "stat": {"type": "boolean", "value": True}}
        result = normalize_family(
            "players",
            [{"player": P, "team_id": T["id"], "stats": [{"stats": entries}]}],
        )
        row = result.rows["core.player_match_stats"][0]
        self.assertFalse(result.unknown_paths)
        for col in totals.values():
            self.assertEqual(row[col], 2)

    def test_match_provider_scope_is_explicit_and_validated(self):
        obj = {
            "id": "m_123456",
            "home_team": T,
            "away_team": {"id": "t_abcdef"},
            "season": "2025/2026",
            "league": {"id": "l_123456"},
        }
        result = normalize_family("summary", obj, match_id="m_123456")
        row = result.rows["core.matches"][0]
        self.assertEqual(
            (row["provider_season"], row["provider_competition_id"]),
            ("2025/2026", "l_123456"),
        )
        self.assertNotIn("match.season", result.unknown_paths)
        obj["season"] = "invalid"
        with self.assertRaises(NormalizationError):
            normalize_family("summary", obj)

    def test_physical_metrics_keep_documented_units(self):
        metrics = {
            "physical_metrics_distance_covered": ("distance_m", "distance", 10324.5),
            "physical_metrics_walking": ("walking_m", "distance", 4120.5),
            "physical_metrics_running": ("running_m", "distance", 3234.5),
            "physical_metrics_sprinting": ("sprinting_m", "distance", 523.5),
            "physical_metrics_topspeed": ("top_speed_kmh", "speed", 33.4),
            "physical_metrics_number_of_sprints": ("sprints", "integer", 17),
        }
        groups = [
            {
                "stats": {
                    key: {"key": key, "stat": {"type": kind, "value": value}}
                    for key, (column, kind, value) in metrics.items()
                }
            }
        ]
        result = normalize_family(
            "players", [{"player": P, "team_id": T["id"], "stats": groups}]
        )
        row = result.rows["core.player_match_stats"][0]
        for key, (column, kind, value) in metrics.items():
            self.assertEqual(row[column], value)
        self.assertFalse(result.unknown_paths)

    def test_accurate_passes_published_percentage_is_not_lost(self):
        data = {
            "home_team": T,
            "away_team": {"id": "t_abcdef"},
            "periods": [
                {
                    "period": "All",
                    "groups": [
                        {
                            "items": [
                                {
                                    "key": "accurate_passes",
                                    "home": "329 (82%)",
                                    "away": "0 (0%)",
                                    "format_type": "integerWithPercentage",
                                }
                            ]
                        }
                    ],
                }
            ],
        }
        home, away = normalize_family("stats", data).rows["core.team_match_stats"]
        self.assertEqual(
            (home["accurate_passes"], home["accurate_passes_pct"]), (329, 82.0)
        )
        self.assertEqual(
            (away["accurate_passes"], away["accurate_passes_pct"]), (0, 0.0)
        )


class NewProviderCodesTest(unittest.TestCase):
    def test_unknown_shot_codes_keep_the_shot(self):
        from vega.normalize import normalize_family

        batch = normalize_family(
            "shots",
            {"periods": [{"period": "FirstHalf", "shots": [
                {"id": "s_111111", "team_id": "t_111111", "minute": 3, "event_type": "Deflected", "situation": "KickOff"}
            ]}]},
        )
        self.assertEqual(len(batch.rows["core.shots"]), 1)
        self.assertNotIn("outcome", batch.rows["core.shots"][0])
        self.assertEqual(batch.unknown_paths, {"shot.event_type.Deflected", "shot.situation.KickOff"})

    def test_own_goal_shot(self):
        from vega.normalize import normalize_family

        batch = normalize_family(
            "shots",
            {"periods": [{"period": "SecondHalf", "shots": [{"id": "s_222222", "team_id": "t_111111", "minute": 70, "event_type": "OwnGoal"}]}]},
        )
        shot = batch.rows["core.shots"][0]
        self.assertEqual((shot["outcome"], shot["is_own_goal"]), ("goal", True))
        self.assertEqual(batch.unknown_paths, set())


def real(name):
    """An answer of the source for a match it followed (Orenburg – CSKA)."""
    return json.loads((FIXTURE / f"{name}.json").read_text(encoding="utf-8"))["data"]


def zeroed_sheet(sheet, periods=("All", "FirstHalf", "SecondHalf"), keep=("yellow_cards", "red_cards")):
    """The same sheet as the source sends it for a match it did not follow: no expected goals, zeros, and the cards."""
    for period in sheet["periods"]:
        if period["period"] not in periods:
            continue
        for group in period["groups"]:
            group["items"] = [item for item in group["items"] if item["key"] in keep or not item["key"].startswith("expected_goals")]
            for item in group["items"]:
                if item["key"] not in keep:
                    item.update({side: "0 (0%)" if "%" in item[side] else "0" for side in ("home", "away")})
    return sheet


def zeroed_players(entries, team=None, period=None, keep=("minutes_played", "goals", "assists")):
    """The same players, who touch no ball any more; of one team, or in one half, only."""
    for entry in entries:
        if team and entry["team_id"] != team:
            continue
        for part in entry.get("periods", [entry]):
            if period and part["period"] != period:
                continue
            for group in part["stats"]:
                for figure in group["stats"].values():
                    if figure["key"] not in keep and figure["stat"]["type"] != "boolean":
                        figure["stat"].update({name: 0 for name in ("value", "total") if name in figure["stat"]})
    return entries


def items(sheet, period, key):
    return [i for p in sheet["periods"] if p["period"] == period for g in p["groups"] for i in g["items"] if i["key"] == key]


class UnfollowedMatchTest(unittest.TestCase):
    """A match the source fills with zeros without having followed it (docs/FAILURE_MODES_MISSING_DATA.md, 5)."""

    HOME, AWAY = "t_2Mlwuk", "t_1LtiUA"

    def sheet(self, data):
        batch = normalize_family("stats", data)
        rows = batch.rows["core.team_match_stats"]
        return batch, {(row["period"], row["team_id"]): row for row in rows}

    def known(self, row):
        return {name for name, value in row.items() if value is not None}

    def test_d14_a_sheet_of_zeros_is_blank_but_its_cards(self):
        data = real("stats")
        self.assertEqual((data["home_team"]["id"], data["away_team"]["id"]), (self.HOME, self.AWAY))
        batch, rows = self.sheet(zeroed_sheet(data))
        self.assertEqual(len(rows), 6)
        for key, row in rows.items():
            self.assertEqual(self.known(row), {"team_id", "period", "yellow_cards", "red_cards"}, key)
        self.assertEqual([(rows["all", t]["yellow_cards"], rows["all", t]["red_cards"]) for t in (self.HOME, self.AWAY)], [(7, 0), (4, 0)])
        self.assertTrue(batch.blank)

    def test_d14_players_who_never_touched_the_ball_keep_their_minutes_and_goals(self):
        before = {row["player_id"]: row for row in normalize_family("players", real("players")).rows["core.player_match_stats"]}
        batch = normalize_family("players", zeroed_players(real("players")))
        self.assertTrue(batch.blank)
        rows = batch.rows["core.player_match_stats"]
        self.assertEqual(len(rows), len(before))
        for row in rows:
            self.assertLessEqual(self.known(row), {"player_id", "team_id", "minutes_played", "goals", "assists"})
            self.assertEqual([row.get(k) for k in ("minutes_played", "goals", "assists")],
                             [before[row["player_id"]].get(k) for k in ("minutes_played", "goals", "assists")])
        self.assertGreater(sum(row.get("minutes_played") or 0 for row in rows), 1900)
        halves = real("players_halves")
        zeroed_players(halves["players"])
        batch = normalize_family("players_halves", halves)
        self.assertTrue(batch.blank)
        for row in batch.rows["core.player_match_half_stats"]:
            self.assertLessEqual(self.known(row), {"player_id", "team_id", "period", "minutes_played", "goals", "assists"})

    def test_d15_a_true_zero_stays_a_zero(self):
        # The real match: no dribble for the visitors, no offside, no big chance for the hosts, no red card.
        batch, rows = self.sheet(real("stats"))
        home, away = rows["all", self.HOME], rows["all", self.AWAY]
        self.assertEqual((away["dribbles_succeeded"], away["dribbles_pct"], away["offsides"], home["big_chances"], home["red_cards"]), (0, 0, 0, 0, 0))
        self.assertFalse(batch.blank)
        # One side without a shot, as in Excelsior – Twente (0–9): 0 shots to 28, 20 % of the ball.
        data = real("stats")
        for key, figures in {"total_shots": ("0", "28"), "ShotsOnTarget": ("0", "17"), "corners": ("0", "12"), "BallPossesion": ("20", "80")}.items():
            for item in items(data, "All", key):
                item.update(home=figures[0], away=figures[1])
        batch, rows = self.sheet(data)
        home = rows["all", self.HOME]
        self.assertEqual([home[k] for k in ("total_shots", "shots_on_target", "corners", "possession_pct")], [0, 0, 0, 20])
        self.assertFalse(batch.blank)
        # A player who came on for a minute and touched nothing, in a side that was followed.
        entries = real("players")
        played = [e for e in entries if e["stats"]]
        zeroed_players(played[:1])
        batch = normalize_family("players", entries)
        row = next(r for r in batch.rows["core.player_match_stats"] if r["player_id"] == played[0]["player"]["id"])
        self.assertEqual((row["touches"], row["accurate_passes"], row["tackles"]), (0, 0, 0))
        self.assertFalse(batch.blank)

    def test_d16_expected_goals_beside_the_zeros_are_a_part_of_the_match(self):
        # Barcelona SC – Universidad Católica (1–1), 18 October 2026: two shots listed, the last one in the 7th minute.
        data = zeroed_sheet(real("stats"), keep=("yellow_cards", "red_cards", "expected_goals"))
        for item in items(data, "All", "expected_goals"):
            item.update(home="0.00", away="0.12")
        batch, rows = self.sheet(data)
        for team in (self.HOME, self.AWAY):
            self.assertEqual(self.known(rows["all", team]), {"team_id", "period", "yellow_cards", "red_cards"})
        self.assertTrue(batch.blank)
        entries = zeroed_players(real("players"), keep=("minutes_played", "goals", "assists", "expected_goals"))
        batch = normalize_family("players", entries)
        self.assertEqual({row.get("xg") for row in batch.rows["core.player_match_stats"]}, {None})
        self.assertTrue(batch.blank)

    def test_d17_only_what_was_not_followed_is_blank(self):
        # Hradec Králové – Teplice, 20 September 2026: 16 shots to 10, a possession of 0–0 and both halves at zero.
        data = zeroed_sheet(real("stats"), periods=("FirstHalf", "SecondHalf"))
        for item in items(data, "All", "BallPossesion"):
            item.update(home="0", away="0")
        for item in items(data, "All", "aerials_won"):
            item.update(home="13 (0%)", away="8 (0%)")
        batch, rows = self.sheet(data)
        for team, shots, aerials in ((self.HOME, 13, 13), (self.AWAY, 12, 8)):
            row = rows["all", team]
            self.assertEqual([row[k] for k in ("possession_pct", "aerials_pct", "total_shots", "aerials_won", "red_cards")], [None, None, shots, aerials, 0])
            self.assertEqual(self.known(rows["first_half", team]), {"team_id", "period", "yellow_cards", "red_cards"})
        self.assertEqual((rows["all", self.HOME]["dribbles_succeeded"], rows["all", self.AWAY]["dribbles_succeeded"]), (10, 0))
        self.assertFalse(batch.blank)
        # One team's players, then one half's: the others keep their zeros.
        batch = normalize_family("players", zeroed_players(real("players"), team=self.HOME))
        touches = {team: [r["touches"] for r in batch.rows["core.player_match_stats"] if r["team_id"] == team and r.get("minutes_played")]
                   for team in (self.HOME, self.AWAY)}
        self.assertEqual(set(touches[self.HOME]), {None})
        self.assertGreater(sum(touches[self.AWAY]), 300)
        self.assertFalse(batch.blank)
        halves = real("players_halves")
        zeroed_players(halves["players"], period="FirstHalf")
        batch = normalize_family("players_halves", halves)
        touched = {period: [r.get("touches") for r in batch.rows["core.player_match_half_stats"] if r["period"] == period and r.get("minutes_played")]
                   for period in ("first_half", "second_half")}
        self.assertEqual(set(touched["first_half"]), {None})
        self.assertGreater(sum(t or 0 for t in touched["second_half"]), 300)
        self.assertFalse(batch.blank)

    def test_d18_a_sheet_that_says_nothing_of_shots_nor_possession_is_unchanged(self):
        data = zeroed_sheet(real("stats"))
        for period in data["periods"]:
            for group in period["groups"]:
                group["items"] = [i for i in group["items"] if i["key"] in ("yellow_cards", "red_cards", "fouls")]
        batch, rows = self.sheet(data)
        self.assertEqual((rows["all", self.HOME]["fouls"], rows["all", self.HOME]["yellow_cards"]), (0, 7))
        self.assertFalse(batch.blank)
        # Line-ups, minutes and goals without an action (UEFA's qualifying rounds): nothing was at zero, nothing changes.
        entries = [{"player": P, "team_id": T["id"], "stats": [{"stats": {
            "Goals": {"key": "goals", "stat": {"type": "integer", "value": 0}},
            "Minutes played": {"key": "minutes_played", "stat": {"type": "integer", "value": 90}},
            "Fouls": {"key": "fouls", "stat": {"type": "integer", "value": 0}},
        }}]}]
        batch = normalize_family("players", entries)
        self.assertEqual(batch.rows["core.player_match_stats"][0]["fouls"], 0)
        self.assertFalse(batch.blank)
