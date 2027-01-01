"""The play-offs of a finished season, told by their shape when no round says so
(docs/audits/2026-12-28/FAILURE_MODES_PLAYOFFS_WITHOUT_ROUND.md). No database here: `calculator.playoffs_in` reads the matches."""

from collections import Counter, namedtuple

# `named`: a league round says that the match counts. `day`: a date.
Match = namedtuple("Match", "id day home away named")
FEWEST = 3  # matches of every club in a season that can have play-offs: in a cup some have fewer
REST = 10  # days without a match for the clubs that are not in the play-offs between two tournaments
LATELY = 5  # the last matches of a club that tell which clubs it still plays: the groups a league ends in


class Tie:
    """The matches of two clubs against each other, with none against another club in between."""

    def __init__(self, match):
        self.matches, self.clubs, self.then = [match], (match.home, match.away), {}  # then: the next tie of a club that goes on


def _ties(matches):
    ties, last = [], {}
    for match in matches:
        tie = last.get(match.home)
        if tie and tie is last.get(match.away):
            tie.matches.append(match)
            continue
        tie = Tie(match)
        for club in tie.clubs:
            if club in last:
                last[club].then[club] = tie
            last[club] = tie
        ties.append(tie)
    return ties


def _phases(ties):
    """The ties, together when a club links them."""
    phases = []
    for tie in ties:
        linked = [phase for phase in phases if any(set(tie.clubs) & set(other.clubs) for other in phase)]
        phases = [phase for phase in phases if phase not in linked] + [[*(other for phase in linked for other in phase), tie]]
    return phases


def _both_go_on(ties):
    return [tie for tie in ties if len(tie.then) == 2]


def _has_third_place(ties):
    """Two semi-finals lead to the same two terminal ties. An earlier play-in may also send both clubs on."""
    last = [set(tie.then.values()) for tie in _both_go_on(ties) if not any(after.then for after in tie.then.values())]
    return len(last) == 2 and last[0] == last[1] and len(last[0]) == 2


def _nobody_out(ties):
    """How many ties let both clubs go on, but for the two before a final and a third place."""
    return len(_both_go_on(ties)) - (2 if _has_third_place(ties) else 0)


def _is_knockout(ties, level=False):
    return (sum(len(tie.then) == 1 for tie in ties) >= 2 or level and _has_third_place(ties)) and _nobody_out(ties) <= 1


def _are_playoffs(ties, level):
    """A knockout phase and nothing else, or one tie beside it (who goes down) when every club is `level` without them."""
    phases = _phases(ties)
    beside = [phase for phase in phases if not _is_knockout(phase, level)]
    return len(beside) < len(phases) and (not beside or level and len(beside) == 1 and len(beside[0]) == 1)


def _played(matches):
    return Counter(club for match in matches for club in (match.home, match.away))


def _level(played, clubs):
    return len({played[club] for club in clubs}) == 1


def complete_round_robin(matches):
    """Return each club's fixture count only when every pair and return venue is accounted for."""
    clubs = set(_played(matches))
    if len(clubs) < 3 or len(matches) * 2 % (len(clubs) * (len(clubs) - 1)):
        return {}
    visits = Counter((m.home, m.away) for m in matches)
    each = len(matches) * 2 // (len(clubs) * (len(clubs) - 1))
    if any(h == a or n + visits[a, h] != each or abs(n - visits[a, h]) > 1 for (h, a), n in visits.items()):
        return {}
    return dict.fromkeys(clubs, each * (len(clubs) - 1))


def _matches(ties):
    return [match for tie in ties for match in tie.matches]


def _after_their_rounds(matches):
    """1. Every league match of these clubs has a round and comes before."""
    last = {club: match.day for match in matches if match.named for club in (match.home, match.away)}
    tail = [m for m in matches if not m.named and all(club in last and last[club] < m.day for club in (m.home, m.away))]
    if not tail:
        return set()
    candidates = set(tail)
    before = [m for m in matches if m not in candidates]
    totals = _played(matches)
    level = _level(_played(before), totals)
    ties = _ties(tail)
    if level and _are_playoffs(ties, True):
        return candidates  # a relegation decider beside a bracket counts only with the bracket removed
    # A full home-and-away calendar for at least one club, with no repeated fixture anywhere:
    # missing games elsewhere must not turn delayed league returns into a knockout bracket.
    if not level and max(totals.values()) == 2 * (len(totals) - 1) and len({(m.home, m.away) for m in matches}) == len(matches):
        return set()
    phases = _phases(ties)
    found = {match for ties in phases if _is_knockout(ties) for match in _matches(ties)}
    played, others = _played(m for m in matches if m not in found), before[-1].day
    short = set()
    for ties in phases:
        these = _matches(ties)
        if _is_knockout(ties) or _nobody_out(ties) or others > these[-1].day:
            continue
        mine = _played(these)
        rest = [n for club, n in played.items() if club not in mine]
        left = [played[club] - n for club, n in mine.items()]
        # A match alone can be a league match put off: it goes only when every club then has the same number.
        if rest and (min(left) >= min(rest) if len(these) > 1 else set(left) == set(rest)):
            short.update(these)
    return found | short


def _between_two_tournaments(matches):
    """3. The other clubs rest, then every club is level again without them."""
    clubs, found, count = set(_played(matches)), set(), FEWEST
    while matches and count < min(_played(matches).values()) and not _level(_played(matches), clubs):
        phase = _from_level(matches, clubs, count)
        found |= phase
        matches = [match for match in matches if match not in phase]
        count += 1
    return found


def _from_level(matches, clubs, count):
    """The play-offs that start when every club has played `count` matches. The first can come before another club's last league match."""
    played, taken, found = Counter(), [], set()
    for i, match in enumerate(matches):
        if max(played[match.home], played[match.away]) < count:
            played.update((match.home, match.away))
            continue
        if played[match.home] != played[match.away] or match.named:
            break
        taken.append(match)
        ties = _ties(taken)
        if _nobody_out(ties) > 1:
            break
        if not _are_playoffs(ties, True):
            continue
        inside = set(_played(taken))
        after = next((m.day for m in matches[i + 1:] if not {m.home, m.away} <= inside), None)
        if after is None or (after - taken[0].day).days < REST:
            continue
        later = Counter(played)
        for m in matches[i + 1:]:
            later.update((m.home, m.away))
            if _level(later, clubs):
                found = set(taken)
                break
    return found


def _at_the_end(matches):
    """2. The season ends with them, two days at least after everything else, or when every club has the same number of matches before."""
    before, inside, found = _played(matches), set(), set()
    clubs = set(before)
    for i in range(len(matches) - 1, 0, -1):
        match = matches[i]
        inside |= {match.home, match.away}
        before.subtract((match.home, match.away))
        if match.named or len(inside) * 4 > len(clubs) * 3:
            break
        level = _level(before, clubs)
        # Fewer matches than three quarters of another club's: the base misses too many to tell a shape.
        if not level and (match.day - matches[i - 1].day).days < 2 or min(before.values()) * 4 < max(before.values()) * 3:
            continue
        if not _are_playoffs(_ties(matches[i:]), level):
            continue
        # A few league games can be put off together. A gap alone does not distinguish
        # them from a final. Without level counts, require meetings beyond both league
        # legs or a bracket joining clubs from separate groups.
        prior = Counter(frozenset((m.home, m.away)) for m in matches[:i])
        extra = all(prior[frozenset((m.home, m.away))] >= 2 for m in matches[i:])
        if level or extra or len(_phases(_ties(matches[:i]))) > 1:
            found = set(matches[i:])
    return found


def _groups(matches):
    """{club: its group}: the clubs that still play each other in their last matches are together."""
    seen, group = Counter(), {}
    for match in reversed(matches):
        one, other = (group.setdefault(club, {club}) for club in (match.home, match.away))
        if min(seen[match.home], seen[match.away]) < LATELY and one is not other:
            one |= other
            group.update(dict.fromkeys(other, one))
        seen.update((match.home, match.away))
    return group


def _met_once_more(matches, i, group):
    """Whether the two clubs of this match met more often than any other two of their group, and more than twice."""
    clubs = frozenset((matches[i].home, matches[i].away))
    met = Counter(frozenset((match.home, match.away)) for match in matches)
    return met[clubs] > max([2, *(n for pair, n in met.items() if pair != clubs and pair <= group[matches[i].home])])


def _by_who_met(matches):
    """4. The last match of the season, between two groups or two clubs that met once more than any others; and the one that led to it."""
    *before, final = matches
    group = _groups(before)
    if final.named or final.home not in group or final.away not in group:
        return set()
    if group[final.home] is group[final.away] and not _met_once_more(matches, len(matches) - 1, group):
        return set()
    found = {final}
    for club in (final.home, final.away):
        i = max(i for i, match in enumerate(before) if club in (match.home, match.away))
        if not before[i].named and _met_once_more(before, i, group):
            found.add(before[i])
    return found


def _two_legs_between_tournaments(matches):
    """5. A final in two legs in addition to the clubs' league meetings in both tournaments."""
    found = set()
    for i, (first, second, after) in enumerate(zip(matches, matches[1:], matches[2:])):
        if first.named or second.named or (first.home, first.away) != (second.away, second.home):
            continue
        pair = {first.home, first.away}
        if ((second.day - first.day).days < REST <= (after.day - first.day).days
                and all(any({m.home, m.away} == pair for m in part) for part in (matches[:i], matches[i + 2:]))):
            found |= {first, second}
    return found


def playoffs(matches):
    """The ids of the matches of one edition that are its play-offs. `matches`: those its table counts, in the order they were played."""
    matches, found = list(matches), set()
    if min(_played(matches).values(), default=0) < FEWEST or complete_round_robin(matches):
        return found
    for rule in (_after_their_rounds, _between_two_tournaments, _two_legs_between_tournaments, _at_the_end, _by_who_met):
        found |= rule([match for match in matches if match not in found])
    return {match.id for match in found}
