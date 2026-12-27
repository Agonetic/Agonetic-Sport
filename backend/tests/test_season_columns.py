"""The season's ranking on whole columns (power.Columns) gives the bits of the row-by-row formulas: `==`, no tolerance.

The `*_by_rows` functions are those formulas, as they were before the columns (26 December 2026): the reference."""

import random
import unittest
from collections import defaultdict
from math import exp, sqrt

from vega import level, power


def group_references_by_rows(rows, key):
    by_role = defaultdict(list)
    for r in rows:
        by_role[r[key]].append(r)
    refs = {}
    for role, items in by_role.items():
        for indicators in power.blocks_of(role).values():
            for spec in indicators:
                name, kind = spec[0], spec[1]
                if kind == "volume":
                    obs = [(r[name], r["minutes_played"] / 90, r["delta"]) for r in items if r[name] is not None]
                    if len(obs) < power.MIN_REFERENCE:
                        continue
                    fit = power.fit_poisson(obs)
                    if fit is None:
                        continue
                    a, b = fit
                    params = (kind, a, b, None)
                elif kind == "conditional":
                    attempts = spec[3]
                    obs = [r for r in items if r[name] is not None and r[attempts] is not None]
                    made, tried = sum(r[name] for r in obs), sum(r[attempts] for r in obs)
                    if len(obs) < power.MIN_REFERENCE or tried <= 0:
                        continue
                    params = (kind, None, None, made / tried)
                else:
                    obs = [r for r in items if r[name] is not None]
                    if len(obs) < power.MIN_REFERENCE:
                        continue
                    params = (kind, None, None, None)
                expect = power.expectation(*params, attempts=spec[3] if kind == "conditional" else None)
                values = [r for r in items if r[name] is not None and (kind != "conditional" or r[spec[3]] is not None)]
                s = sqrt(sum((r[name] - expect(r)) ** 2 for r in values) / len(values))
                if s > 1e-9:
                    refs[(role, name)] = (expect, s)
    return refs


def volume_by_rows(obs, nf, ctx_key="situation"):
    if len(obs) < power.MIN_REFERENCE:
        return None
    own, rate, theta = {}, {}, None
    for _ in range(2):
        cells = {}
        for x, w, f, cs in obs:
            c = cells.get(f)
            if c is None:
                c = cells[f] = [0.0, 0.0]
            c[0] += x
            c[1] += w * own.get(cs, 1.0)
        fit = level.poisson(cells, nf)
        if fit is None:
            return None
        theta = fit[0]
        rate = {f: exp(theta[0] + sum(a * b for a, b in zip(theta[1:], f))) for f in cells}
        seen = {}
        for x, w, f, cs in obs:
            o = seen.get(cs)
            if o is None:
                o = seen[cs] = [0.0, 0.0]
            o[0] += x
            o[1] += w * rate[f]
        own = {cs: (o + level.COMPETITION_EVENTS) / (e + level.COMPETITION_EVENTS) for cs, (o, e) in seen.items()}
    linear = stabilised = 0.0
    for x, w, f, cs in obs:
        e = w * rate[f] * own[cs]
        linear += (x - e) ** 2
        stabilised += w * (2 * sqrt(max(x, 0.0) + 0.375) - level.stabilised_centre(e)) ** 2
    s, s_stabilised = sqrt(linear / len(obs)), sqrt(stabilised / len(obs))
    if s <= 1e-9 or s_stabilised <= 1e-9:
        return None
    def _predict(r, rate=rate, own=own, theta=theta, ck=ctx_key):
        f = r[ck]
        base = rate.get(f)
        if base is None:
            base = exp(theta[0] + sum(a * b for a, b in zip(theta[1:], f)))
        return r["minutes_played"] / 90 * base * own.get(r.get("competition_season_id"), 1.0)
    return _predict, s, s_stabilised


def conditional_by_rows(obs, attempts, ctx_key="prematch_ctx"):
    made, tried = sum(o[0] for o in obs), sum(o[1] for o in obs)
    if len(obs) < power.MIN_REFERENCE or tried <= 0 or made <= 0:
        return None
    p = made / tried
    seen = defaultdict(lambda: [0.0, 0.0])
    for m, t, g, _ in obs:
        o = seen[g]
        o[0] += m
        o[1] += t * p
    gap = {g: (o + level.COMPETITION_EVENTS) / (e + level.COMPETITION_EVENTS) for g, (o, e) in seen.items()}
    seen = defaultdict(lambda: [0.0, 0.0])
    for m, t, g, cs in obs:
        o = seen[cs]
        o[0] += m
        o[1] += t * p * gap[g]
    own = {cs: (o + level.COMPETITION_EVENTS) / (e + level.COMPETITION_EVENTS) for cs, (o, e) in seen.items()}
    s = sqrt(sum((m - min(t, t * p * gap[g] * own[cs])) ** 2 for m, t, g, cs in obs) / len(obs))
    if s <= 1e-9:
        return None
    return (
        lambda r, p=p, gap=gap, own=own, ck=ctx_key: min(
            r[attempts],
            r[attempts] * p * gap.get(level._gap(r[ck]), 1.0) * own.get(r.get("competition_season_id"), 1.0),
        )
    ), s, None


def expectations_by_rows(judged):
    groups = defaultdict(list)
    for r in judged:
        if r["position"] != level.GOALKEEPER:
            groups[r["group"]].append(r)
    out = {}
    for group, items in groups.items():
        nf_def = 4 if group == level.CENTRE_BACK else 3
        for block in level.BLOCKS:
            for spec in level.V10_OUTFIELD_BLOCKS[block]:
                name, kind, _, attempts = spec[:4]
                if kind == "execution":
                    continue
                if kind == "volume":
                    ctx_key = "situation" if block == "defence" else "prematch_ctx"
                    nf = nf_def if block == "defence" else 2
                    fit = volume_by_rows(
                        [(level.component_value(r, name), r["minutes_played"] / 90, r[ctx_key], r.get("competition_season_id"))
                         for r in items if level.component_value(r, name) is not None and level.component_value(r, name) >= 0.0],
                        nf,
                        ctx_key=ctx_key,
                    )
                    if fit:
                        out[(group, block, name)] = fit
                elif kind == "conditional":
                    fit = conditional_by_rows(
                        [(level.component_value(r, name), float(r[attempts]), level._gap(r["prematch_ctx"]), r.get("competition_season_id"))
                         for r in items if level.component_value(r, name) is not None and r.get(attempts) is not None and float(r[attempts]) > 0],
                        attempts,
                        ctx_key="prematch_ctx",
                    )
                    if fit:
                        out[(group, block, name)] = fit
    return out


def match_blocks_by_rows(r, refs, fits, comp_acc=None):
    group, out = r["group"], []
    minutes = r["minutes_played"]
    for block in level.BLOCKS:
        weighted_sum, weight_total = 0.0, 0.0
        for spec in level.V10_OUTFIELD_BLOCKS[block]:
            name, kind, direction, denom_col, weight = spec
            x = level.component_value(r, name)
            if x is None:
                continue
            if kind == "execution":
                npxg = r.get(denom_col)
                if npxg is None or float(npxg) <= 0.0:
                    continue
                npxg_f = float(npxg)
                score = direction * x / sqrt(0.85 * npxg_f + 0.25)
                if comp_acc is not None:
                    slot = comp_acc.setdefault(name, [0.0, 0.0, 0.0, 0.0])
                    slot[0] += x
                    slot[1] += npxg_f
                    slot[2] += 0.85 * npxg_f
                    slot[3] += minutes
                weighted_sum += weight * score
                weight_total += weight
                continue
            if kind == "conditional":
                tried = r.get(denom_col)
                if tried is None or float(tried) <= 0.0:
                    continue
                fit = fits.get((group, block, name))
                ref = refs.get((group, name))
                if fit is not None:
                    expected = fit[0](r)
                    score = level.deviation(x, expected, minutes, direction, fit[1], None)
                elif ref is not None:
                    expected = ref[0](r)
                    score = direction * (x - expected) / ref[1]
                else:
                    continue
                if comp_acc is not None:
                    slot = comp_acc.setdefault(name, [0.0, 0.0, 0.0, 0.0])
                    slot[0] += x
                    slot[1] += expected
                    slot[2] += float(tried)
                    slot[3] += minutes
                weighted_sum += weight * score
                weight_total += weight
                continue
            fit = fits.get((group, block, name))
            ref = refs.get((group, name))
            if fit is not None:
                expected = fit[0](r)
                score = level.deviation(x, expected, minutes, direction, fit[1], fit[2] if block == "defence" else None)
            elif ref is not None:
                expected = max(0.0, ref[0](r))
                score = direction * (x - expected) / ref[1]
            else:
                continue
            if comp_acc is not None:
                slot = comp_acc.setdefault(name, [0.0, 0.0, 0.0, 0.0])
                slot[0] += x
                slot[1] += expected
                slot[2] += expected
                slot[3] += minutes
            weighted_sum += weight * score
            weight_total += weight
        out.append(weighted_sum / weight_total if weight_total > 0.0 else None)
    return out


COUNTS = sorted({name for blocks in (power.OUTFIELD_BLOCKS, power.KEEPER_BLOCKS) for specs in blocks.values() for spec in specs for name in (spec[0], *spec[3:])}
                | {"npxg", "saves", "goals_conceded"})


def season(seed, matches=60, blank=0.08):
    """Player-matches as refresh_players hands them on: blanks, a negative count (penalties taken out of the goals), minutes
    from 1 to 120, national teams, three competitions one of which is nearly empty."""
    draw = random.Random(seed)
    roles = [role for role in power.WEIGHTS for _ in range(3 if role == "centre_back" else 2)]
    rows = []
    for match in range(matches):
        gap, competition = draw.choice([0.0, draw.gauss(0, 0.5)]), 3 if match == 0 else draw.choice([1, 2])
        for side in (0, 1):
            for i, role in enumerate(roles):
                r = {"match_id": match, "team_id": 2 * (match % 5) + side, "player_id": 100 * (2 * (match % 5) + side) + i, "role": role,
                     "minutes_played": float(draw.choice([90, 90, 90, draw.randint(1, 120)])), "delta": gap if side else -gap,
                     "competition_season_id": competition, "national": match % 11 == 10}
                for name in COUNTS:
                    r[name] = None if draw.random() < blank else round(draw.random() * draw.choice([0, 1, 4]), 3) if name in ("npxg", "xa") \
                        else float(draw.choice([0, 0, 1, 2, 3, 7]))
                r["goals_prevented"] = draw.gauss(0, 0.6)
                r["accurate_passes_total"] = None if r["accurate_passes"] is None else r["accurate_passes"] + draw.randint(0, 9)
                if draw.random() < 0.02:
                    r["np_goals"] = -1.0
                position = {"winger": draw.choice(level.ATTACK[1:]), "goalkeeper": level.GOALKEEPER}.get(role, role)
                r["position"], r["group"] = position, level.ATTACK_GROUP if position in level.ATTACK else position
                r["prematch_ctx"] = (round(r["delta"] * 20) / 20, competition / 20)
                r["situation"] = (round(r["delta"] * 20) / 20, draw.choice([-0.05, 0.0, 0.1]), draw.choice([0, 1])) + ((0,) if position == level.CENTRE_BACK else ())
                rows.append(r)
    return rows


class SeasonOnColumnsTest(unittest.TestCase):
    def assertSameReferences(self, new, old, rows, key):
        self.assertEqual({k: (expect.params, s) for k, (expect, s) in new.items()}, {k: (expect.params, s) for k, (expect, s) in old.items()})
        for (group, name), (expect, _) in old.items():
            for r in rows[:300]:
                if r[key] == group and r["dribbles_total"] is not None and None not in (r["duels_attempted"], r["aerials_total"], r["accurate_passes_total"], r["long_balls_total"]):
                    self.assertEqual(new[(group, name)][0](r), expect(r))

    def test_the_references_and_the_block_scores_keep_every_bit(self):
        for seed, matches, blank in ((1, 60, 0.08), (2, 150, 0.0), (3, 12, 0.6)):  # the last: indicators under MIN_REFERENCE
            with self.subTest(seed=seed):
                rows = season(seed, matches, blank)
                old = group_references_by_rows(rows, "role")
                columns = power.group_columns(rows, "role")
                new = power.references(rows, columns)
                self.assertTrue(old)
                self.assertSameReferences(new, old, rows, "role")
                scores = power.season_block_scores(rows, new, columns)
                self.assertEqual(scores, [power._block_scores(r, old) for r in rows])
                cov = power.block_covariances(rows, new, scores_of=scores)
                self.assertEqual(cov, power.block_covariances(rows, old))
                self.assertEqual([power.match_contribution(r, new, block_cov=cov, scores=s) for r, s in zip(rows, scores)],
                                 [power.match_contribution(r, old, block_cov=cov) for r in rows])

    def test_only_the_wanted_references_are_fitted(self):
        rows = season(4)
        whole = power.references(rows)
        wanted = {("winger", "xa"), ("goalkeeper", "saves"), ("full_back", "tackles")}
        self.assertEqual(sorted(power.group_references(rows, "role", wanted=wanted)), sorted(wanted & set(whole)))

    def test_the_level_s_expectations_and_blocks_keep_every_bit(self):
        for seed, matches, blank in ((5, 80, 0.08), (6, 200, 0.0), (7, 14, 0.7)):
            with self.subTest(seed=seed):
                outfield = [r for r in season(seed, matches, blank) if r["position"] != level.GOALKEEPER]
                refs, fits = group_references_by_rows(outfield, "group"), expectations_by_rows(outfield)
                old, components = defaultdict(list), defaultdict(dict)
                for r in outfield:
                    club = None if r["national"] else components[(r["player_id"], r["position"], r["team_id"])]
                    old[r["group"]].append(match_blocks_by_rows(r, refs, fits, comp_acc=club))
                columns = power.group_columns(outfield, "group")
                found = level.expectations(columns)
                self.assertEqual({k: fit[1:] for k, fit in found.items()}, {k: fit[1:] for k, fit in fits.items()})
                new, statistics = level.match_blocks(columns, power.group_references(outfield, "group", columns), found)
                self.assertEqual(new, dict(old))
                self.assertEqual({k: v for k, v in statistics.items() if v}, {k: v for k, v in components.items() if v})

    def test_a_nan_of_the_source_is_a_value(self):
        values, known = power.Columns([{"x": None}, {"x": float("nan")}, {"x": 2}]).field("x")
        self.assertEqual(known.tolist(), [False, True, True])
        self.assertEqual(values[2], 2.0)


if __name__ == "__main__":
    unittest.main()
