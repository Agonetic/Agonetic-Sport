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
from statistics import median
from urllib.parse import urlencode

from psycopg.pq import TransactionStatus

from . import SourceError, normalize
from .sportscore import _closest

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
LICENSED = frozenset({"betclic_fr", "netbet_fr", "pmu_fr", "unibet_fr", "winamax_fr"})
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
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _events(body):
    """[(kick-off, home, away, its bookmakers as sent)] of a sport's answer."""
    if not isinstance(body, list):
        raise SourceError("INVALID_RESPONSE")
    events = []
    for event in body:
        if not isinstance(event, dict):
            continue
        home, away, kickoff = event.get("home_team"), event.get("away_team"), _time(event.get("commence_time"))
        if isinstance(home, str) and isinstance(away, str) and kickoff:
            events.append((kickoff, home, away, event.get("bookmakers") or []))
    return events


def _price(value):
    return isinstance(value, (int, float)) and value > 1


def licensed(sent, home, away):
    """[(bookmaker key, title, last update, home, draw, away)] of an event's licensed bookmakers; one without the three
    prices is left out."""
    books = []
    for book in sent:
        market = next((m for m in book.get("markets") or [] if m.get("key") == "h2h"), None)
        prices = {o.get("name"): o.get("price") for o in (market or {}).get("outcomes") or []}
        trio = (prices.get(home), prices.get("Draw"), prices.get(away))
        if book.get("key") in LICENSED and all(map(_price, trio)):
            title = str(book.get("title") or book["key"]).removesuffix(" (FR)")
            books.append((book["key"], title, _time(book.get("last_update")), *map(float, trio)))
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


def same_club(a, b):
    """Two spellings of one club: normalized, one inside the other (« Paris Saint Germain » and
    « Paris Saint-Germain FC »)."""
    x, y = normalize(a), normalize(b)
    return bool(x and y) and (x in y or y in x)


def coming(conn, league, now):
    """A league's matches still to play, [(match, season, kick-off, home club, away club)], and {club: every name the base
    knows it by}."""
    name, country = league
    matches = conn.execute(
        """SELECT m.id, m.season_id, m.kickoff_at, m.home_team_id, m.away_team_id FROM core.matches m
           JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
           JOIN core.competitions c ON c.id = cs.competition_id AND c.name = %s AND c.country_code = %s
           WHERE m.status = 'not_started' AND m.kickoff_at > %s""",
        (name, country, now),
    ).fetchall()
    ids = sorted({club for match in matches for club in match[3:]})
    clubs = defaultdict(set)
    for club, known in conn.execute(
        """SELECT id, name FROM core.teams WHERE id = ANY(%s)
           UNION SELECT entity_id, name FROM core.entity_names WHERE entity_type = 'team' AND entity_id = ANY(%s)""",
        (ids, ids),
    ).fetchall():
        clubs[club].add(known)
    return matches, clubs


def designated(names, clubs):
    """{name: club} of the source's names of a league's clubs ({club: its known names}): the only club one of whose names
    holds it or is held in it, else the closest by its distinctive words, as the tables' (sportscore._closest). A club two
    names designate is neither's."""
    found = {}
    for name in names:
        held = [club for club, known in clubs.items() if any(same_club(k, name) for k in known)]
        if len(held) == 1:
            found[name] = held[0]
    left = sorted(set(names) - set(found))
    found |= _closest(left, {club: known for club, known in clubs.items() if club not in found.values()})
    twice = Counter(found.values())
    return {name: club for name, club in found.items() if twice[club] == 1}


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
        return get(url, headers=headers, before_request=reserve)
    reserve()  # a single-attempt injected transport
    return get(url, headers=headers)


def write_market(conn, match, season, kickoff, prices, now):
    """The model's row of a match (262): its median prices."""
    return conn.execute(
        """INSERT INTO core.market_odds(match_id, season_id, kickoff_at, home, draw, away, bookmakers, goals_line, goals_over,
             goals_under, goals_bookmakers, fetched_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (match_id) DO UPDATE SET season_id = EXCLUDED.season_id, kickoff_at = EXCLUDED.kickoff_at, home = EXCLUDED.home,
             draw = EXCLUDED.draw, away = EXCLUDED.away, bookmakers = EXCLUDED.bookmakers, goals_line = EXCLUDED.goals_line,
             goals_over = EXCLUDED.goals_over, goals_under = EXCLUDED.goals_under, goals_bookmakers = EXCLUDED.goals_bookmakers,
             fetched_at = EXCLUDED.fetched_at""",
        (match, season, kickoff, *prices, now),
    ).rowcount


def write_shown(conn, match, season, books, now):
    """The site's rows of a match (111): each licensed bookmaker's latest prices, its first ones kept."""
    return sum(conn.execute(
        """INSERT INTO core.match_odds(season_id, match_id, bookmaker, title, home, draw, away, first_home, first_draw, first_away, updated_at, fetched_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (season_id, match_id, bookmaker) DO UPDATE SET title = EXCLUDED.title, home = EXCLUDED.home, draw = EXCLUDED.draw,
             away = EXCLUDED.away, updated_at = EXCLUDED.updated_at, fetched_at = EXCLUDED.fetched_at""",
        (season, match, key, title, h, d, a, h, d, a, updated, now),
    ).rowcount for key, title, updated, h, d, a in books)


def run(conn, get, scope, now, prepared=None):
    use, sport = scope.split(":", 1)
    try:
        events = [(kickoff, home, away, middle_prices(sent, home, away), licensed(sent, home, away))
                  for kickoff, home, away, sent in _events(prepared)]
    except (AttributeError, TypeError) as error:
        raise SourceError("INVALID_RESPONSE") from error
    matches, known = coming(conn, (MARKET if use == "market" else LEAGUES)[sport], now)
    clubs = designated({name for _, home, away, *_ in events for name in (home, away)}, known)
    written = unmatched = 0
    for kickoff, home, away, prices, books in events:
        # The source lists the matches under way too: their prices know the score.
        if kickoff <= now or prices is None:
            continue
        found = match_of(matches, kickoff, clubs.get(home), clubs.get(away))
        if found is None:
            unmatched += 1
            continue
        if use == "market":
            written += write_market(conn, *found, kickoff, prices, now)
        if shown():
            written += write_shown(conn, *found, books, now)
    return written, unmatched
