"""One match under two names, or from two sources (docs/audits/2026-12-25/FAILURE_MODES_FROZEN_CUPS.md).

A club does not play twice within a day in one competition: a club in common tells a match, whatever the other's name."""

from collections import Counter, defaultdict
from datetime import date
import re

from . import fold
from .identity import CLUB_FORMS

# A club's form, in the cups' countries too: with or without it, the same club. "1. FC" is one, "Home 1" is a number.
FORMS = CLUB_FORMS - {"1"} | {"vv", "sv", "rkvv", "rksv", "svzw", "sg", "tsv", "vfb", "vfl", "gd", "ad", "sd", "cp", "ce", "ue", "ae", "rcd"}
# Words that many clubs share: alone, they tell none.
COMMON = FORMS | {
    "utd", "united", "city", "town", "rovers", "athletic", "atletico", "atl", "wanderers", "albion", "county", "real", "sporting", "sport", "racing", "union", "dynamo",
    "deportivo", "clube", "futebol", "foot", "desportivo", "associacao", "associazione", "associate", "grupo", "academy", "school", "the", "and", "of", "de", "del", "la", "el", "los",
    "do", "da", "dos", "das", "al", "van", "republic", "san", "sao", "saint", "st"}

# Clubs that go by their initials in one source and by their name in the other (reviewed, 25 December 2026). Whole names only.
INITIALS = {"TOGB": "Tot Ons Genoegen Berkel", "DOVO": "Door Ons Vrienden Opgericht", "AFC": "Amsterdamsche FC", "AFS": "AVS Futebol"}
MIN_PREFIX = 4


def _known(*names):
    return {n for n in names if n} | {INITIALS[n] for n in names if n in INITIALS}


def _ordered(name):
    folded = fold(name)
    return [w for w in re.split(r"[^a-z0-9]+", re.sub(r"^\s*1\. ", "", folded)) if w]


def _words(name):
    return set(_ordered(name))


def alike(one, other):
    """Whether two names share a word that tells a club, or the start of one ("Czechia", "Czech Republic")."""
    a, b = _words(one), _words(other)
    if a and a == b:
        return True
    a, b = ({w for w in words - COMMON if not w.isdigit()} for words in (a, b))
    return any(x == y or (min(len(x), len(y)) >= MIN_PREFIX and (x.startswith(y) or y.startswith(x))) for x in a for y in b)


def initials(one, other):
    """Whether one of two names is the other's initials: "TEC", "sv Tielse Eendracht Combinatie"; "HFC", "Koninklijke
    Haarlemsche FC". Every word counts, in order, a form by its letters or its first; only a form, a number or a royal title
    before or after can be left out."""
    return _initials(one, other) or _initials(other, one)


def _initials(short, name):
    said = _letters(short)
    return said is not None and {w for w in _words(short) if w.isdigit()} <= {w for w in _words(name) if w.isdigit()} and said in _told(name)


def _letters(name):
    """The one word that can be a club's initials, if the name is that alone."""
    letters = [w for w in _words(name) if not w.isdigit() and w not in FORMS]
    return letters[0] if len(letters) == 1 and len(letters[0]) >= 3 else None


def _told(name):
    """The initials a name can go by."""
    words, outside, found = _ordered(name), FORMS | {"koninklijke"}, set()
    for start, end in ((i, j) for i in range(len(words)) for j in range(i + 2, len(words) + 1)):
        if all(w.isdigit() or w in outside for w in words[:start] + words[end:]):
            told = {""}
            for w in words[start:end]:
                told = {t + part for t in told for part in ({w[0], w} if w in FORMS else {w[0]})}
            found |= told
    return found


def _core(name):
    words = _words(name)
    return words - FORMS or words


def holds(one, other):
    """Whether one of two names is the other with words added ("ACV", "ACV Assen")."""
    a, b = _core(one), _core(other)
    return bool(a and b) and (a <= b or b <= a)


class Clubs:
    """The club of the base behind a name of open-matchday or a team, merges followed."""

    def __init__(self, conn, names, teams):
        self.named = dict(conn.execute(
            """SELECT p.provider_key, coalesce(t.merged_into, t.id) FROM core.provider_ids p JOIN core.teams t ON t.id = p.entity_id
               WHERE p.entity_type = 'team' AND p.provider = 'open_matchday' AND p.provider_key = ANY(%s)""", (sorted("name:" + n for n in names),)))
        self.team, self.label = {}, {}
        for ident, root, name in conn.execute("SELECT id, coalesce(merged_into, id), name FROM core.teams WHERE id = ANY(%s)", (sorted(teams),)):
            self.team[ident], self.label[ident] = root, name

    def of_file(self, row):
        """The match a row of the files names, as `find` reads it: each club is (its names, the club of the base)."""
        return {"day": date.fromisoformat(row["date"]), "round": row.get("round"), "clubs": [(_known(row[s]), self.named.get("name:" + row[s])) for s in ("home", "away")],
                "score": (row["home_score"], row["away_score"]) if row["status"] == "finished" else None}

    def of_base(self, m):
        """The same, of a stored match: each club under the name it shows and the club's own."""
        return {"day": m["match_date"] and date.fromisoformat(m["match_date"]),
                "clubs": [(_known(m[f"{s}_team_name"], self.label.get(m[f"{s}_team_id"])), self.team.get(m[f"{s}_team_id"])) for s in ("home", "away")],
                "score": (m["home_score"], m["away_score"]) if m["status"] == "finished" else None}


def _any(test, one, other):
    return any(test(a, b) for a in one[0] for b in other[0])


def _same(one, other):
    return (one[1] is not None and one[1] == other[1]) or _any(lambda a, b: a == b or bool(_core(a)) and _core(a) == _core(b), one, other)


def different_rounds(one, other):
    # Within one version, different days and rounds can mean a replay. The
    # same fixture on the same day can be listed with two round numbers.
    return one["day"] != other["day"] and one.get("round") and other.get("round") and one["round"] != other["round"]


def _rank(one, other, strangers):
    """How surely two matches a day apart at most are one: 0 the surest, 4 by names merely alike, None two matches."""
    if different_rounds(one, other):
        return None
    pairs = list(zip(one["clubs"], other["clubs"]))
    same = [_same(*pair) for pair in pairs]
    if all(same):
        return 0
    played = one["score"] is not None and other["score"] is not None
    if strangers is not None and not played and not all(s or a[0] <= strangers for s, (a, _) in zip(same, pairs)):
        return None  # a calendar moves: another match of a club the edition has
    # Initials alone only identify an unclaimed tie on that day. A known club, or
    # a shared distinctive word, remains independent evidence across midnight.
    same_day = one["day"] == other["day"]
    near = all(s or _any(alike, *pair) or (same_day and _any(initials, *pair)) for s, pair in zip(same, pairs))
    if any(same):
        return 1 if near else 2 if strangers is None or played and one["score"] == other["score"] else None
    if played and one["score"] != other["score"]:
        # Opta's score is the one after 90 minutes: a level one can have more goals in the source.
        level = other["score"][0] == other["score"][1] and all(a >= b for a, b in zip(one["score"], other["score"]))
        if strangers is not None or not level:
            return None
    return 3 if all(_any(holds, *pair) for pair in pairs) else 4 if near else None


def _hints(match, prefixes):
    """Every pair accepted by _rank shares at least one of these on the same side.

    Equal or nested nonempty cores share a word. The distinctive words in alike survive
    in the core too, and a prefix match shares at least four letters. Initials share no word
    with the name they stand for: they are a hint of their own, marked "=". Keep the original
    label when folding leaves nothing so _same can still recognise it (e.g. 東京).
    """
    for side, (names, club) in enumerate(match["clubs"]):
        if club is not None:
            yield side, club
        for name in names:
            if name not in prefixes:
                prefixes[name] = (*(word[:MIN_PREFIX] for word in _core(name)), *("=" + told for told in {_letters(name), *_told(name)} if told)) or (name,)
            for prefix in prefixes[name]:
                yield side, prefix


def find(matches, others, taken=(), strangers=None, *, shared=()):
    """{key of `matches`: key of `others`} of those that are one match. By names merely alike, only where neither has
    another candidate, and never one of `taken` (already told by its own key). `strangers`: between two rows of the source,
    the names its edition does not have yet, None between the source and Opta. Opta matches in `shared` also belong
    to the source, so they use the stricter within-source rules but compete in the same ranking."""
    if not matches or not others:
        return {}
    days = defaultdict(list)
    for key, other in others.items():
        if other["day"]:
            days[other["day"].toordinal()].append(key)
    indexes, prefixes = {}, {}

    def candidates(one, day):
        keys = days.get(day, ())
        if len(keys) < 2:
            return keys
        if day not in indexes:
            # Separate home and away so the index needn't retain a (side, hint) tuple for every entry.
            index = indexes[day] = defaultdict(list), defaultdict(list)
            for key in keys:
                for side, hint in _hints(others[key], prefixes):
                    index[side][hint].append(key)
        return {key for side, hint in _hints(one, prefixes) for key in indexes[day][side].get(hint, ())}

    found, names = {}, {}
    for key, one in matches.items():
        if one["day"] is None:
            continue
        day = one["day"].toordinal()
        ranked = sorted((rank, abs(shift), other) for shift in (0, -1, 1) for other in candidates(one, day + shift)
                        if other != key and (rank := _rank(one, others[other], set() if other in shared else strangers)) is not None)
        if len(ranked) > 1 and ranked[0][:2] == ranked[1][:2]:
            continue  # Two equally good candidates. Their identifiers say nothing about the fixture.
        if ranked and ranked[0][0] < 4:
            found[key] = ranked[0][2]
        elif len(ranked) == 1 and ranked[0][2] not in taken:
            names[key] = ranked[0][2]
    owners = Counter(names.values()) + Counter(found.values())
    found.update((key, other) for key, other in names.items() if owners[other] == 1)
    return found
