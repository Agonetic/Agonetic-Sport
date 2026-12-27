"""The play-offs of a finished season, told by their shape when no round says so
(docs/audits/2026-12-28/FAILURE_MODES_PLAYOFFS_WITHOUT_ROUND.md). No database here: `calculator.playoffs_in` reads the matches."""

from collections import Counter, namedtuple

# `named`: a league round says that the match counts. `day`: a date.
Match = namedtuple("Match", "id day home away named")
FEWEST = 3  # matches of every club before its season can have play-offs: a cup has none
REST = 10  # days without a match for the clubs that are not in the play-offs between two tournaments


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


def _nobody_out(ties):
    """How many ties let both clubs go on. Two that lead to a final and a third place, the last matches of all four, are not counted."""
    both = [tie for tie in ties if len(tie.then) == 2]
    if len(both) == 2:
        first, second = ({id(after) for after in tie.then.values()} for tie in both)
        if first == second and len(first) == 2 and not any(after.then for after in both[0].then.values()):
            return 0
    return len(both)


def _is_knockout(ties):
    return sum(len(tie.then) == 1 for tie in ties) >= 2 and _nobody_out(ties) <= 1


def _are_playoffs(ties, level):
    """A knockout phase and nothing else, or one tie beside it (who goes down) when every club is `level` without them."""
    phases = _phases(ties)
    beside = [phase for phase in phases if not _is_knockout(phase)]
    return len(beside) < len(phases) and (not beside or level and len(beside) == 1 and len(beside[0]) == 1)


def _played(matches):
    return Counter(club for match in matches for club in (match.home, match.away))


def _level(played, clubs):
    return len({played[club] for club in clubs}) == 1


def _matches(ties):
    return [match for tie in ties for match in tie.matches]


def _after_their_rounds(matches):
    """1. Every league match of these clubs has a round and comes before."""
    last = {club: match.day for match in matches if match.named for club in (match.home, match.away)}
    tail = [m for m in matches if not m.named and all(club in last and last[club] < m.day for club in (m.home, m.away))]
    phases = _phases(_ties(tail))
    found = {match for ties in phases if _is_knockout(ties) for match in _matches(ties)}
    played, others = _played(m for m in matches if m not in found), max((m.day for m in matches if m not in set(tail)), default=None)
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
    """2. The season ends with them, two days at least after everything else."""
    before, inside, found = _played(matches), set(), set()
    clubs = set(before)
    for i in range(len(matches) - 1, 0, -1):
        match = matches[i]
        inside |= {match.home, match.away}
        before.subtract((match.home, match.away))
        if match.named or len(inside) * 4 > len(clubs) * 3:
            break
        # Fewer matches than three quarters of another club's: the base misses too many to tell a shape.
        if (match.day - matches[i - 1].day).days < 2 or min(before.values()) < max(FEWEST, max(before.values()) * 3 / 4):
            continue
        if _are_playoffs(_ties(matches[i:]), _level(before, clubs)):
            found = set(matches[i:])
    return found


def playoffs(matches):
    """The ids of the matches of one edition that are its play-offs. `matches`: those its table counts, in the order they were played."""
    matches, found = list(matches), set()
    for rule in (_after_their_rounds, _between_two_tournaments, _at_the_end):
        found |= rule([match for match in matches if match not in found])
    return {match.id for match in found}
