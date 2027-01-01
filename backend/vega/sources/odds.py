"""Bookmakers' odds of the coming matches (The Odds API, api.the-odds-api.com, v4), for two uses that never mix.
Both need a key (V2_ODDS_API_KEY): without one the adapter has nothing due.

The model's: the median prices of a match's result and of its goals over the European bookmakers, one row per match until
its kick-off (core.market_odds, 262). Private: vega/past_odds.py measures with them what the prices of the matches already
played would add to the forecast; no route and no page reads them.

The site's, asleep unless V2_ODDS_SHOWN is « true » too: the full-time result (1 X 2) of each bookmaker licensed in France
(LICENSED), its latest prices and the first ones read (core.match_odds, 111), which a coming match's page shows. No other
bookmaker of the answers is ever written there.

A call costs one credit per market and region, nothing when it lists no match, and the free plan has 500 credits a month.
So one reading serves both uses in the leagues of MARKET (scopes « market: », region « eu », result and goals: two
credits), and the leagues the site alone shows (LEAGUES, scopes « odds: », region « fr », result: one credit) come beside
it, every other night too: 31 credits a night, sixteen nights a month at most, 496. Every network attempt,
including immediate retries and redirects, reserves its worst-case cost against a shared monthly cap.

An event is the match of its league that kicks off within six hours of it between the two clubs its two names designate
(designated, match_of); one that is no match is counted unmatched and not written.
"""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import os
import re
from statistics import median
from urllib.parse import urlencode

from psycopg.pq import TransactionStatus

from . import SourceError, fold, lock_scope, normalize
from .sportscore import _closest, _closeness, _gender, _squad, _tokens

BASE = "https://api.the-odds-api.com/v4/sports/"
WINDOW = timedelta(hours=6)
# The source's key -> (competition name, country code) in the base. The model's leagues: the divisions its settings were
# chosen on. The site shows them too.
MARKET = {
    "soccer_epl": ("Premier League", "ENG"),
    "soccer_efl_champ": ("Championship", "ENG"),
    "soccer_england_league1": ("League One", "ENG"),
    "soccer_england_league2": ("League Two", "ENG"),
    "soccer_spain_la_liga": ("LaLiga", "ESP"),
    "soccer_spain_segunda_division": ("LaLiga2", "ESP"),
    "soccer_italy_serie_a": ("Serie A", "ITA"),
    "soccer_italy_serie_b": ("Serie B", "ITA"),
    "soccer_germany_bundesliga": ("Bundesliga", "GER"),
    "soccer_germany_bundesliga2": ("2. Bundesliga", "GER"),
    "soccer_france_ligue_one": ("Ligue 1", "FRA"),
    "soccer_france_ligue_two": ("Ligue 2", "FRA"),
    "soccer_netherlands_eredivisie": ("Eredivisie", "NED"),
    "soccer_portugal_primeira_liga": ("Liga Portugal", "POR"),
}
# The leagues the site shows and the model does not read: as many as the free plan has room for.
LEAGUES = {
    "soccer_uefa_champs_league": ("Champions League", "INT-2"),
    "soccer_belgium_first_div": ("First Division A", "BEL"),
    "soccer_saudi_arabia_pro_league": ("Saudi Pro League", "KSA"),
}
# The bookmakers a page may show: those licensed in France, by the source's key. The European region has them among others.
LICENSED = {"betclic_fr": "Betclic", "netbet_fr": "NetBet", "pmu_fr": "PMU", "unibet_fr": "Unibet", "winamax_fr": "Winamax"}
ATOMIC_RUN_STATUS = True
# Every other night, whatever the hour: the pass that reads the sources runs from 1:00 to 5:00 UTC (vega/schedule.py).
PERIOD = timedelta(hours=44)


def shown():
    return os.environ.get("V2_ODDS_SHOWN") == "true"


def scopes(now):
    if not os.environ.get("V2_ODDS_API_KEY"):
        return {}
    return dict.fromkeys([*(f"market:{sport}" for sport in MARKET), *(f"odds:{sport}" for sport in LEAGUES if shown())], PERIOD)


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _books(sent, home, away, now):
    """Keep complete markets only. Duplicate keys, conflicting outcomes and
    future or unzoned updates cannot stand for a bookmaker's price."""
    if not isinstance(sent, list):
        raise SourceError("INVALID_RESPONSE")
    parsed = [b for b in sent if isinstance(b, dict) and isinstance(b.get("key"), str)
              and b["key"].strip() and isinstance(b.get("markets"), list)]
    if sent and not parsed:
        raise SourceError("INVALID_RESPONSE")
    counts = Counter(b["key"] for b in parsed)
    for book in parsed:
        if counts[book["key"]] != 1:
            continue
        allowed = [m for m in book["markets"] if isinstance(m, dict) and m.get("key") in ("h2h", "totals")]
        kinds = Counter(m["key"] for m in allowed)
        markets = []
        for market in allowed:
            kind = market["key"]
            if kinds[kind] != 1:
                continue
            stamp = _time(market.get("last_update", book.get("last_update")))
            if ("last_update" in market or "last_update" in book) and (stamp is None or stamp > now):
                continue
            outcomes = market.get("outcomes")
            names = (home, "Draw", away) if kind == "h2h" else ("Over", "Under")
            if not isinstance(outcomes, list) or len(outcomes) != len(names):
                continue
            if not all(isinstance(o, dict) and o.get("name") in names and _price(o.get("price")) for o in outcomes):
                continue
            if len({o["name"] for o in outcomes}) != len(names):
                continue
            if kind == "totals" and not all(isinstance(o.get("point"), (int, float)) and o["point"] > 0 for o in outcomes):
                continue
            markets.append(market)
        if markets:
            yield {**book, "markets": markets}


def _events(body, sport, now):
    """[(kick-off, home, away, its bookmakers as sent)] of a sport's answer."""
    if not isinstance(body, list):
        raise SourceError("INVALID_RESPONSE")
    events, malformed = [], False
    counts = Counter(e["id"] for e in body if isinstance(e, dict) and isinstance(e.get("id"), str))
    for event in body:
        if not isinstance(event, dict) or event.get("sport_key", sport) != sport:
            continue
        ident = event.get("id")
        if not isinstance(ident, str) or not ident.strip() or counts[ident] != 1:
            continue
        home, away, kickoff = event.get("home_team"), event.get("away_team"), _time(event.get("commence_time"))
        if not all(isinstance(n, str) and n.strip() and n != "Draw" for n in (home, away)) or home == away or not kickoff:
            continue
        try:
            books = list(_books(event.get("bookmakers", []), home, away, now))
        except SourceError:
            malformed = True
            continue
        # Only an explicit empty snapshot can withdraw the final bookmaker.
        if kickoff > now and (books or event.get("bookmakers") == []):
            events.append((kickoff, home, away, books))
    if malformed and not events:
        raise SourceError("INVALID_RESPONSE")
    return events


def _price(value):
    # PostgreSQL real must still be finite and strictly above one after rounding.
    return isinstance(value, (int, float)) and 1 + 2**-24 < value <= 3.40282346e38


def licensed(sent, home, away):
    """[(bookmaker key, title, last update, home, draw, away)] of an event's licensed bookmakers; one without the three
    prices is left out."""
    books = []
    for book in sent:
        market = next((m for m in book.get("markets") or [] if m.get("key") == "h2h"), None)
        prices = {o.get("name"): o.get("price") for o in (market or {}).get("outcomes") or []}
        trio = (prices.get(home), prices.get("Draw"), prices.get(away))
        if book.get("key") in LICENSED and all(map(_price, trio)):
            stamp = _time(market.get("last_update", book.get("last_update")))
            books.append((book["key"], LICENSED[book["key"]], stamp, *map(float, trio)))
    return books


def middle_prices(sent, home, away):
    """The median prices of an event's bookmakers: (home, draw, away, how many, goals line, over, under, how many); None
    when none prices the result. Medians: the region's betting exchanges quote absurd prices until somebody plays. The
    goals are read on the half line most bookmakers quote, 2.5 when tied; without one, three None and 0."""
    results, goals = [], defaultdict(list)
    for book in sent:
        for market in book.get("markets") or []:
            outcomes = market.get("outcomes") or []
            prices = {o.get("name"): o.get("price") for o in outcomes}
            if market.get("key") == "h2h":
                trio = [prices.get(name) for name in (home, "Draw", away)]
                if all(map(_price, trio)):
                    results.append(trio)
            elif market.get("key") == "totals":
                pair, lines = [prices.get("Over"), prices.get("Under")], {o.get("point") for o in outcomes}
                line = lines.pop() if len(lines) == 1 else None
                if isinstance(line, (int, float)) and line % 1 == 0.5 and all(map(_price, pair)):
                    goals[line].append(pair)
    if not results:
        return None
    result = *map(median, zip(*results)), len(results)
    if not goals:
        return *result, None, None, None, 0
    line = min(goals, key=lambda at: (-len(goals[at]), abs(at - 2.5)))
    return *result, line, *map(median, zip(*goals[line])), len(goals[line])


def _club_words(name):
    # F.C. and FC carry the same evidence, including when a city is shared.
    return _tokens(re.sub(r"\b(?:[a-z]\s*\.\s*)+[a-z]\b", lambda m: normalize(m[0]), name, flags=re.I))


def same_club(a, b):
    """Two spellings must agree on entire distinctive words and on the squad."""
    if _squad(a) != _squad(b) or any(_gender(n) not in (None, "men") for n in (a, b)):
        return False
    x, y = normalize(a), normalize(b)
    return bool(x and y) and (x == y or ((x in y or y in x) and bool(_club_words(a) & _club_words(b))))


def coming(conn, league, now):
    """A league's matches still to play, [(match, season, kick-off, home club, away club)], and {club: every name the base
    knows it by}."""
    name, country = league
    records = conn.execute(
        """SELECT m.id, m.season_id, m.kickoff_at, m.home_team_id, m.away_team_id, cs.id FROM core.matches m
           JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
           JOIN core.competitions c ON c.id = cs.competition_id AND c.name = %s AND c.country_code = %s
           WHERE m.status = 'not_started' AND m.kickoff_at > %s""",
        (name, country, now),
    ).fetchall()
    matches = [row[:5] for row in records]
    ids = sorted({club for match in matches for club in match[3:]})
    editions = sorted({row[5] for row in records})
    # A club already out of a cup or missing from the calendar still owns its
    # name. Keep the whole roster in the name comparison.
    clubs = defaultdict(set)
    for club, canonical, short, alias in conn.execute(
        """SELECT t.id, t.name, t.short_name, n.name FROM core.teams t
           LEFT JOIN core.entity_names n ON n.entity_type = 'team' AND n.entity_id = t.id
           WHERE t.id IN (SELECT unnest(%s::integer[])
                          UNION SELECT team_id FROM core.team_seasons WHERE competition_season_id = ANY(%s))""",
        (ids, editions),
    ).fetchall():
        if _gender(canonical) in (None, "men"):
            clubs[club].update(n for n in (canonical, short, alias) if n and _squad(n) == _squad(canonical) and _gender(n) in (None, "men"))
    return matches, clubs


def _compatible(name, known):
    """Allow a local inflection or acronym, but a shared city cannot cancel contradictory club names."""
    def covers(short, long):
        initials = "".join(word[0] for word in fold(long).split())
        left, right = _club_words(short), _club_words(long)
        for token in left:
            if token in right or token == initials:
                continue
            # Rennes / Rennais and Auxerre / Auxerroise differ at the end.
            if not any(max(len(token), len(word)) / 2 <= _closeness({token}, {word}) < min(len(token), len(word))
                       for word in right):
                return False
        return bool(left and right)

    return covers(name, known) or covers(known, name)


def designated(names, clubs):
    """{name: club} of the source's names of a league's clubs ({club: its known names}): the only club one of whose names
    holds it or is held in it, else the closest by its distinctive words, as the tables' (sportscore._closest). A club two
    names designate is neither's."""
    found = {}
    for name in names:
        held = [club for club, known in clubs.items() if any(same_club(k, name) for k in known)]
        if len(held) > 1:
            exact = [club for club in held if any(normalize(k) == normalize(name) for k in clubs[club])]
            if len(exact) == 1:
                held = exact
        if len(held) == 1:
            found[name] = held[0]
    left = sorted(name for name in set(names) - set(found) if _gender(name) in (None, "men"))
    free = {club: known for club, known in clubs.items() if club not in found.values() and known}
    for name, club in _closest(left, free, {club: _squad(next(iter(known))) for club, known in free.items()}).items():
        if any(_compatible(name, known) for known in free[club]):
            found[name] = club

    def unambiguous(name, club):
        if any(normalize(k) == normalize(name) for k in clubs[club]):
            return True
        # A partial alias such as Paris cannot settle Paris FC if another club
        # shares every distinctive word, even if it is already paired elsewhere.
        words, squad = _club_words(name), _squad(name)
        return not any(words <= _club_words(k) and _squad(k) == squad and _gender(k) in (None, "men")
                       for other, known in clubs.items() if other != club for k in known)

    twice = Counter(found.values())
    return {name: club for name, club in found.items() if twice[club] == 1 and unambiguous(name, club)}


def match_of(matches, kickoff, home, away):
    """The match (id, season) of two clubs around a kick-off, or None: the only one within six hours of it. A club the
    source's name did not designate (None) may be anyone: the other one plays once in such a window."""
    if home is None and away is None:
        return None
    found = [(match, season) for match, season, start, *sides in matches
             if abs(start - kickoff) <= WINDOW and all(club in (None, side) for club, side in zip((home, away), sides))]
    return found[0] if len(found) == 1 else None


def _reserve(conn, cost):
    """Commit before the send. Even a failed read or a rolled-back write can have cost credits.

    On first use each month, detect earlier unmetered reads. A last attempt or a
    snapshot proves a read but says nothing about retries. Only the operator can
    supply that month's verified balance (backend/README.md).
    """
    if conn is None or conn.info.transaction_status != TransactionStatus.IDLE:
        raise SourceError("ODDS_BUDGET_UNAVAILABLE")
    while True:
        start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout = '3s'")
            row = conn.execute(
                """INSERT INTO ops.odds_credits AS credits(month, spent)
                   SELECT %(month)s,
                     CASE WHEN EXISTS (SELECT 1 FROM ops.odds_credits WHERE month = %(month)s) THEN %(cost)s
                          WHEN EXISTS (SELECT 1 FROM ops.source_runs WHERE source = 'oddsapi'
                                         AND greatest(last_attempt_at, last_success_at) >= %(start)s)
                            OR EXISTS (SELECT 1 FROM core.market_odds WHERE fetched_at >= %(start)s)
                            OR EXISTS (SELECT 1 FROM core.match_odds WHERE fetched_at >= %(start)s) THEN NULL
                          ELSE %(cost)s END
                   ON CONFLICT (month) DO UPDATE SET spent = credits.spent + %(cost)s
                     WHERE credits.spent + %(cost)s <= 500
                   RETURNING spent""", {"month": start.date(), "start": start, "cost": cost},
            ).fetchone()
            if row is None:
                # The cap was reached, or a previous attempt left usage unknown.
                if conn.execute("SELECT spent IS NULL FROM ops.odds_credits WHERE month = %s", (start.date(),)).fetchone()[0]:
                    raise SourceError("ODDS_USAGE_UNKNOWN")
                raise SourceError("ODDS_BUDGET_EXHAUSTED")
        if row[0] is None:
            raise SourceError("ODDS_USAGE_UNKNOWN")
        if datetime.now(timezone.utc).date().replace(day=1) == start.date():
            return
        # A lock wait straddled midnight. Reserve the new month's credits too.


def prepare(conn, get, scope, now):
    """A league's answer, read with no transaction open: the base ends a session left idle in one for 60 s, and the nightly
    pass goes on with that session. The key travels in a header: an address may be logged."""
    use, sport = scope.split(":", 1)
    region, markets = ("eu", "h2h,totals") if use == "market" else ("fr", "h2h")
    query = urlencode({"regions": region, "markets": markets, "oddsFormat": "decimal", "dateFormat": "iso",
                       "commenceTimeFrom": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    url = f"{BASE}{sport}/odds/?{query}"
    headers = {"x-api-key": os.environ["V2_ODDS_API_KEY"]}

    def reserve():
        _reserve(conn, len(markets.split(",")) * len(region.split(",")))

    if getattr(get, "counts_attempts", False) is True:
        return get(url, headers=headers, before_request=reserve), datetime.now(timezone.utc)
    reserve()  # a single-attempt injected transport
    return get(url, headers=headers), now


def _owner(conn, match, season, league, home, away, kickoff, now):
    """Recheck the candidate and keep its identity stable while both prices are written."""
    return conn.execute(
        """SELECT m.competition_season_id, m.home_team_id, m.away_team_id, m.kickoff_at
           FROM core.matches m
           JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
           JOIN core.competitions c ON c.id = cs.competition_id AND c.name = %s AND c.country_code = %s
           WHERE m.id = %s AND m.season_id = %s AND m.status = 'not_started' AND m.kickoff_at > %s
             AND m.home_team_id = %s AND m.away_team_id = %s AND m.kickoff_at BETWEEN %s AND %s
           FOR SHARE OF m""",
        (*league, match, season, now, home, away, kickoff - WINDOW, kickoff + WINDOW),
    ).fetchone()


# Both destinations bind a quote to the fixture seen at collection. A correction
# starts a new opening line. A delayed or regressing update never replaces it.
_SAME_FIXTURE = """(held.quoted_edition_id, held.quoted_home_id, held.quoted_away_id, held.quoted_kickoff_at)
                   IS NOT DISTINCT FROM
                   (excluded.quoted_edition_id, excluded.quoted_home_id, excluded.quoted_away_id, excluded.quoted_kickoff_at)"""
_FRESH = f"""excluded.fetched_at > held.fetched_at
             AND (NOT ({_SAME_FIXTURE}) OR held.updated_at IS NULL OR excluded.updated_at >= held.updated_at)"""


def write_market(conn, match, season, kickoff, prices, now, owner, updated):
    return conn.execute(
        f"""INSERT INTO core.market_odds AS held(match_id, season_id, kickoff_at, home, draw, away, bookmakers, goals_line, goals_over,
             goals_under, goals_bookmakers, fetched_at, quoted_edition_id, quoted_home_id, quoted_away_id, quoted_kickoff_at, updated_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (match_id) DO UPDATE SET season_id = EXCLUDED.season_id, kickoff_at = EXCLUDED.kickoff_at, home = EXCLUDED.home,
             draw = EXCLUDED.draw, away = EXCLUDED.away, bookmakers = EXCLUDED.bookmakers, goals_line = EXCLUDED.goals_line,
             goals_over = EXCLUDED.goals_over, goals_under = EXCLUDED.goals_under, goals_bookmakers = EXCLUDED.goals_bookmakers,
             fetched_at = EXCLUDED.fetched_at, updated_at = EXCLUDED.updated_at, quoted_edition_id = EXCLUDED.quoted_edition_id,
             quoted_home_id = EXCLUDED.quoted_home_id, quoted_away_id = EXCLUDED.quoted_away_id, quoted_kickoff_at = EXCLUDED.quoted_kickoff_at
           WHERE {_FRESH}""",
        (match, season, kickoff, *prices, now, *owner, updated),
    ).rowcount


def write_shown(conn, match, season, kickoff, books, now, owner):
    """A missing bookmaker leaves the active snapshot, keeping its opening in case it returns."""
    withdrawn = conn.execute(
        """UPDATE core.match_odds SET withdrawn_at = %s WHERE season_id = %s AND match_id = %s
             AND withdrawn_at IS NULL AND fetched_at < %s AND bookmaker <> ALL(%s::text[])""",
        (now, season, match, now, [key for key, *_ in books]),
    ).rowcount
    return withdrawn + sum(conn.execute(
        f"""INSERT INTO core.match_odds AS held(season_id, match_id, bookmaker, title, home, draw, away, first_home, first_draw, first_away,
             updated_at, fetched_at, quoted_edition_id, quoted_home_id, quoted_away_id, quoted_kickoff_at, source_kickoff_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (season_id, match_id, bookmaker) DO UPDATE SET title = EXCLUDED.title, home = EXCLUDED.home, draw = EXCLUDED.draw,
             away = EXCLUDED.away, updated_at = EXCLUDED.updated_at, fetched_at = EXCLUDED.fetched_at, withdrawn_at = NULL,
             first_home = CASE WHEN {_SAME_FIXTURE} THEN held.first_home ELSE excluded.first_home END,
             first_draw = CASE WHEN {_SAME_FIXTURE} THEN held.first_draw ELSE excluded.first_draw END,
             first_away = CASE WHEN {_SAME_FIXTURE} THEN held.first_away ELSE excluded.first_away END,
             quoted_edition_id = EXCLUDED.quoted_edition_id, quoted_home_id = EXCLUDED.quoted_home_id, quoted_away_id = EXCLUDED.quoted_away_id,
             quoted_kickoff_at = EXCLUDED.quoted_kickoff_at, source_kickoff_at = EXCLUDED.source_kickoff_at
           WHERE {_FRESH} AND (held.withdrawn_at IS NULL OR held.withdrawn_at < excluded.fetched_at)""",
        (season, match, key, title, h, d, a, h, d, a, updated, now, *owner, kickoff),
    ).rowcount for key, title, updated, h, d, a in books)


def run(conn, get, scope, now, prepared=None):
    use, sport = scope.split(":", 1)
    league = (MARKET if use == "market" else LEAGUES)[sport]
    body, received = prepared
    events = _events(body, sport, received)
    lock_scope(conn, "oddsapi", scope)
    if conn.execute(
        "SELECT 1 FROM ops.source_runs WHERE source='oddsapi' AND scope=%s AND last_success_at > %s", (scope, now)
    ).fetchone():
        raise SourceError("STALE_OBSERVATION")
    matches, known = coming(conn, league, received)
    clubs = designated({name for _, home, away, _ in events for name in (home, away)}, known)
    written = unmatched = 0
    candidates = defaultdict(list)
    for kickoff, home, away, sent in events:
        prices = middle_prices(sent, home, away)
        if prices is None and sent:
            continue
        sides = clubs.get(home), clubs.get(away)
        found = match_of(matches, kickoff, *sides) if None not in sides and sides[0] != sides[1] else None
        if found is None:
            unmatched += 1
            continue
        dates = [_time(m.get("last_update", b.get("last_update"))) for b in sent for m in b["markets"] if m["key"] == "h2h"]
        candidates[found].append((sides, kickoff, prices, max(filter(None, dates), default=None), licensed(sent, home, away)))
    for found, observations in sorted(candidates.items()):
        if len(observations) != 1:
            unmatched += len(observations)
            continue
        [(sides, kickoff, prices, updated, books)] = observations
        owner = _owner(conn, *found, league, *sides, kickoff, received)
        if not owner:
            unmatched += 1
            continue
        if use == "market" and prices is not None:
            written += write_market(conn, *found, kickoff, prices, received, owner, updated)
        if shown():
            written += write_shown(conn, *found, kickoff, books, received, owner)
    return written, unmatched
