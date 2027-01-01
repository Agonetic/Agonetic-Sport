"""Players' birth dates and heights from Wikidata, read club by club.

A name alone never links a player. A player of the base is linked to a Wikidata person
only inside a club where both sides place him: Wikidata lists the person as a member of
the club (P54) without an end date before the base's first seasons (an end date given as
unknown counts as none), and the base has the player in that club's line-ups. Inside that club the player's name must designate
one person on Wikidata and that person one player of the base, and the birth date must
give him a footballer's age at his first and last line-ups. Anything else stays
unlinked: a missing age is shown as missing, a wrong one would be shown as a fact.
A person who left the club years ago is often listed without an end date: the date of a
player whom the base or Transfermarkt already dates is never replaced by a namesake's
(docs/audits/2026-12-28/FAILURE_MODES_NAMESAKE_BIRTH_DATES.md).

Each run reads BATCH clubs, the ones never read first and the best ranked first among
them; a club is read again after PERIOD.
"""

from collections import Counter, defaultdict
from datetime import date, timedelta
import re
from urllib.parse import quote

from . import SourceError, failure_once, normalize

ENDPOINT = "https://query.wikidata.org/sparql?format=json&query="
AGENT = {"User-Agent": "football-facts-reader/1.0"}
BATCH = 20
PERIOD = timedelta(days=30)
RETRY = timedelta(days=1)
MIN_NAME = 4
MIN_AGE, MAX_AGE = 15, 45
MIN_HEIGHT, MAX_HEIGHT = 150, 215
BORN_FROM = "1976-01-01"
MEMBER_UNTIL = "2020-07-01"
LANGUAGES = ("en", "fr", "es", "pt", "de", "it", "nl", "mul")
QID = re.compile(r"^Q[1-9]\d{0,11}$")
ENTITY = re.compile(r"^https?://www\.wikidata\.org/entity/(Q[1-9]\d{0,11})$")
METRE, CENTIMETRE = "Q11573", "Q174728"

QUERY = """SELECT ?p ?birth ?prec ?height ?unit (GROUP_CONCAT(DISTINCT ?name; separator="|") AS ?names) WHERE {
  ?p p:P54 ?member ; wdt:P31 wd:Q5 .
  ?member ps:P54 wd:%(club)s .
  OPTIONAL { ?member pq:P582 ?end }
  FILTER(!BOUND(?end) || !isLiteral(?end) || ?end >= "%(until)sT00:00:00Z"^^xsd:dateTime)
  OPTIONAL { ?p p:P569/psv:P569 ?b . ?b wikibase:timeValue ?birth ; wikibase:timePrecision ?prec }
  FILTER(!BOUND(?birth) || ?birth >= "%(born)sT00:00:00Z"^^xsd:dateTime)
  OPTIONAL { ?p p:P2048/psv:P2048 ?h . ?h wikibase:quantityAmount ?height ; wikibase:quantityUnit ?unit }
  { ?p rdfs:label ?name } UNION { ?p skos:altLabel ?name }
  FILTER(LANG(?name) IN (%(languages)s))
} GROUP BY ?p ?birth ?prec ?height ?unit"""


def query(club):
    if not QID.match(club or ""):
        raise ValueError(club)
    return QUERY % {"club": club, "until": MEMBER_UNTIL, "born": BORN_FROM, "languages": ", ".join(f'"{code}"' for code in LANGUAGES)}


def _value(row, key):
    cell = row.get(key)
    return cell.get("value") if isinstance(cell, dict) else None


def _height(row):
    try:
        amount = float(_value(row, "height"))
        unit = (_value(row, "unit") or "").rsplit("/", 1)[-1]
        centimetres = round(amount * 100) if unit == METRE else round(amount) if unit == CENTIMETRE else None
    except (TypeError, ValueError, OverflowError):
        return None
    return centimetres if centimetres is not None and MIN_HEIGHT <= centimetres <= MAX_HEIGHT else None


def people(bindings):
    """{qid: (names, birth date or None, height in cm or None)} of one club's answer.

    A birth date is kept when Wikidata gives one day and one only; a height when its
    statements agree on one value. Two different values are not averaged: none is kept.
    """
    found = {}
    if not isinstance(bindings, list):
        raise SourceError("INVALID_RESPONSE")
    for row in bindings:
        if (not isinstance(row, dict) or "p" not in row or "names" not in row
                or any(not isinstance(_value(row, key), str) for key in row)):
            raise SourceError("INVALID_RESPONSE")
        entity = ENTITY.match(_value(row, "p") or "")
        if not entity:
            continue
        names, days, heights = found.setdefault(entity.group(1), (set(), set(), set()))
        for name in (_value(row, "names") or "").split("|"):
            key = normalize(name)
            if len(key) >= MIN_NAME:
                names.add(key)
        birth = _value(row, "birth")
        if birth and _value(row, "prec") == "11":
            try:
                days.add(date.fromisoformat(birth[:10]))
            except ValueError:
                pass
        height = _height(row)
        if height:
            heights.add(height)
    return {
        qid: (names, next(iter(days)) if len(days) == 1 else None, next(iter(heights)) if len(heights) == 1 else None)
        for qid, (names, days, heights) in found.items()
    }


def pair(squad, found):
    """{player: qid}: the players whose name designates one person, who is no one else's.

    squad: {player: set of normalized names}; found: the result of `people`.
    """
    by_name = defaultdict(set)
    for qid, (names, _, _) in found.items():
        for name in names:
            by_name[name].add(qid)
    candidates = {player: set().union(*(by_name.get(name, ()) for name in names)) for player, names in squad.items()}
    claims = Counter(qid for persons in candidates.values() for qid in persons)
    return {
        player: qid
        for player, persons in candidates.items()
        if len(persons) == 1
        for qid in persons
        if claims[qid] == 1
    }


def years_between(birth, day):
    return day.year - birth.year - ((day.month, day.day) < (birth.month, birth.day))


def plausible(birth, first, last):
    """A footballer's age at his first and last line-ups in the base."""
    return bool(birth and first and last) and years_between(birth, first) >= MIN_AGE and years_between(birth, last) <= MAX_AGE


def career_dates(conn, players):
    """First and last appearance across clubs and nations, only for the proposed identities."""
    if not players:
        return {}
    rows = conn.execute(
        """SELECT player_id, min(first_day), max(last_day)
           FROM (SELECT p.player_id, min(m.match_date) AS first_day, max(m.match_date) AS last_day
                 FROM core.lineup_players p JOIN core.matches m ON m.season_id = p.season_id AND m.id = p.match_id
                 WHERE p.player_id = ANY(%(players)s) AND m.match_date IS NOT NULL GROUP BY p.player_id
                 UNION ALL
                 SELECT s.player_id, min(m.match_date), max(m.match_date)
                 FROM core.player_match_stats s JOIN core.matches m ON m.season_id = s.season_id AND m.id = s.match_id
                 WHERE s.player_id = ANY(%(players)s) AND s.minutes_played > 0 AND m.match_date IS NOT NULL GROUP BY s.player_id) appearances
           GROUP BY player_id ORDER BY player_id""",
        {"players": list(players)},
    ).fetchall()
    return {player: (first, last) for player, first, last in rows}


def two_people(birth, other):
    """Two birth dates too far apart to be one man's, as two sources write them: another day of the year, and over two years."""
    return abs((birth - other).days) > 730 and (birth.month, birth.day) != (other.month, other.day)


def _due(conn, now):
    # Among the clubs never read, the best placed of a current ranking first: their players
    # are the most looked at.
    return conn.execute(
        """SELECT t.id, w.provider_key FROM core.teams t
           JOIN core.provider_ids w ON w.entity_type='team' AND w.entity_id=t.id AND w.provider='wikidata' AND w.is_current
           WHERE t.is_national IS NOT TRUE AND (t.wikidata_players_at IS NULL OR t.wikidata_players_at < %s)
           ORDER BY t.wikidata_players_at NULLS FIRST,
             (SELECT min(r.position) FROM core.ranking_rows r JOIN core.ranking_editions e ON e.id=r.edition_id AND e.is_current
              WHERE r.team_id=t.id) NULLS LAST, t.id
           LIMIT %s""",
        (now - PERIOD, BATCH),
    ).fetchall()


def squad_of(conn, team):
    """{player: (names, first line-up, last line-up)} of the club's line-ups in the base."""
    rows = conn.execute(
        """SELECT p.id, p.name, min(m.match_date), max(m.match_date) FROM core.matches m
           JOIN core.lineup_players lp ON lp.season_id=m.season_id AND lp.match_id=m.id AND lp.team_id=%(team)s
           JOIN core.players p ON p.id=lp.player_id
           WHERE (m.home_team_id=%(team)s OR m.away_team_id=%(team)s) AND m.match_date IS NOT NULL
           GROUP BY p.id, p.name""",
        {"team": team},
    ).fetchall()
    squad = {}
    for player, name, first, last in rows:
        key = normalize(name)
        if len(key) >= MIN_NAME:
            squad[player] = ({key}, first, last)
    return squad


def save(conn, squad, found):
    """Link and write one club's players; returns (players written, players left without a link)."""
    return _save_clubs(conn, [(None, squad, found)], None)


def _save_clubs(conn, clubs, now):
    proposed = []
    players = set()
    for team, squad, found in clubs:
        pairs = pair({player: names for player, (names, _, _) in squad.items()}, found)
        proposed.append((team, squad, found, pairs))
        players.update(pairs)
    written = unmatched = 0
    with conn.transaction():
        # Transfermarkt settles namesakes in player order. Lock in that order across
        # the whole batch, then read dates and key ownership afresh after any wait.
        if players:
            conn.execute("SELECT id FROM core.players WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE", (sorted(players),))
        for team, squad, found, pairs in proposed:
            done, left = _save_players(conn, squad, found, pairs)
            if team is not None:
                conn.execute("UPDATE core.teams SET wikidata_players_at=%s WHERE id=%s", (now, team))
            written += done
            unmatched += left
    return written, unmatched


def _save_players(conn, squad, found, pairs):
    held = {player: (birth, url, dated) for player, birth, url, dated in conn.execute(
        """SELECT p.id, p.birth_date, p.birth_date_source_url, t.birth_date FROM core.players p
           LEFT JOIN core.provider_ids i ON i.entity_type='player' AND i.provider='transfermarkt' AND i.entity_id=p.id AND i.is_current
           LEFT JOIN core.provider_players t ON t.provider=i.provider AND t.provider_key=i.provider_key
           WHERE p.id = ANY(%s)""", (list(pairs),)).fetchall()}
    linked = dict(conn.execute(
        "SELECT entity_id, provider_key FROM core.provider_ids WHERE entity_type='player' AND provider='wikidata' AND is_current AND entity_id = ANY(%s)",
        (list(squad),),
    ).fetchall())
    written = 0
    careers = career_dates(conn, pairs)
    for player, qid in sorted(pairs.items()):
        _, birth, height = found[qid]
        first, last = careers.get(player, squad[player][1:])
        if player not in held or linked.get(player) not in (None, qid) or not plausible(birth, first, last):
            continue
        stored, url, dated = held[player]
        conflict = next((day for day in (stored, dated) if day is not None and two_people(day, birth)), None)
        if conflict is not None:
            failure_once(conn, "BIRTH_DATE_CONFLICT", f"player {player}: {conflict}; wikidata {qid}: {birth}, a namesake's")
            continue
        if player not in linked:
            owner = conn.execute(
                "SELECT entity_id FROM core.provider_ids WHERE entity_type='player' AND provider='wikidata' AND provider_key=%s", (qid,)
            ).fetchone()
            if owner:  # this person is already another player of the base: not linked twice
                continue
            conn.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('player','wikidata',%s,%s)", (qid, player))
            linked[player] = qid
        if url is not None and stored is not None and stored != birth:
            # A date with a recorded provenance (the Transfermarkt snapshot) keeps its value and its URL; Wikidata's
            # other date is traced once, never written under that URL (FAILURE_MODES.md §44, 40w).
            failure_once(conn, "BIRTH_DATE_CONFLICT", f"player {player}: {stored} ({url}); wikidata {qid}: {birth}")
            birth = stored
        # A date Wikidata changes loses a provenance that was not its own.
        written += conn.execute(
            """UPDATE core.players SET birth_date=%(birth)s, height_cm=coalesce(%(height)s, height_cm),
                 birth_date_source_url=CASE WHEN birth_date IS DISTINCT FROM %(birth)s THEN NULL ELSE birth_date_source_url END, updated_at=now()
               WHERE id=%(player)s AND (birth_date IS DISTINCT FROM %(birth)s OR (%(height)s::smallint IS NOT NULL AND height_cm IS DISTINCT FROM %(height)s))""",
            {"birth": birth, "height": height, "player": player},
        ).rowcount
    return written, sum(player not in linked for player in squad)


def prepare(conn, get, now):
    """Fetch Wikidata SPARQL player bindings outside any DB transaction (#169 B6)."""
    clubs = _due(conn, now)
    fetched = []
    failed_teams = {}
    for team, qid in clubs:
        try:
            answer = get(ENDPOINT + quote(query(qid)), headers=AGENT)
            results = answer.get("results") if isinstance(answer, dict) else None
            found = people(results.get("bindings") if isinstance(results, dict) else None)
        except SourceError as error:
            failed_teams[team] = error.code
            continue
        fetched.append((team, found))
    return {"fetched": fetched, "failed_teams": failed_teams}


def run(conn, get, now, prepared=None):
    data = prepared if prepared is not None else prepare(conn, get, now)
    for team in data["failed_teams"]:
        # A club the service fails on (a time-out on a very large squad) is tried again
        # tomorrow, and does not stop the others.
        conn.execute("UPDATE core.teams SET wikidata_players_at=%s WHERE id=%s", (now - PERIOD + RETRY, team))
    clubs = ((team, squad_of(conn, team), found) for team, found in data["fetched"])
    written, unmatched = _save_clubs(conn, clubs, now)
    if data["failed_teams"] and not data["fetched"]:
        # Return the scope error so run_due commits the per-club retry stamps.
        return written, unmatched, SourceError(next(iter(data["failed_teams"].values())))
    return written, unmatched
