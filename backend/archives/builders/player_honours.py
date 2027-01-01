"""Read a player's sourced honours, for the worker (backend/vega/sources/honours.py).

Only join a PitchAPI player to Wikidata when the name and an observed team
identify exactly one footballer. The Wikipedia honours section is an incomplete
source, so an empty or unavailable section must never be interpreted as zero.
"""

import json
import re
import unicodedata
from calendar import monthrange
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


USER_AGENT = "Agonetic/1.0 (https://github.com/Agonetic/Agonetic-Sport)"
WIKIDATA = "https://www.wikidata.org/w/api.php"
WIKIPEDIA = "https://en.wikipedia.org/w/api.php"
SEASON = re.compile(r"\b(?:18|19|20)\d{2}(?:\s*[–—−/-]\s*(?:\d{4}|\d{2}))?\b")
PLACEMENT = re.compile(r"\b(?:runners?[ ‐‑–—-]?up|second place|third place|silver medal|bronze medal)\b", re.I)
VOID_ELEMENTS = frozenset("area base br col embed hr img input link meta param source track wbr".split())
IGNORED_AWARD = re.compile(
    r"\b(?:man of the match|player of the match|player of the (?:month|week)|"
    r"team of the (?:year|season|month|week)|squad of the (?:year|season)|"
    r"goal of the (?:month|week)|team of the tournament|dream team|world team|world xi|world 11)\b",
    re.I,
)


def api(url, **params):
    params.setdefault("format", "json")
    request = Request(url + "?" + urlencode(params), headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=20) as response:
        result = json.load(response)
    if "error" in result:
        raise ValueError("MediaWiki API error: " + str(result["error"].get("code")))
    return result


def normalized(value):
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch)).casefold()
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def team_names(value):
    name = normalized(value)
    # Common club suffixes vary by language; never discard a distinctive word.
    stripped = re.sub(r"(?:\s+(?:f c|fc|c f|cf|a f c|afc))+$", "", name).strip()
    return {name, stripped} - {""}


def names(entity):
    labels = [item.get("value", "") for item in entity.get("labels", {}).values()]
    aliases = [item.get("value", "") for group in entity.get("aliases", {}).values() for item in group]
    return labels + aliases


def value_id(statement):
    return statement.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("id")


def qualifier_date(statement, prop):
    values = statement.get("qualifiers", {}).get(prop, [])
    dates = []
    for item in values:
        value = item.get("datavalue", {}).get("value", {})
        match = re.match(r"^\+(\d{4})-(\d{2})-(\d{2})", value.get("time", ""))
        if not match:
            continue
        year, month, day = map(int, match.groups())
        if not month:
            month = 1 if prop == "P580" else 12
        if not day:
            day = 1 if prop == "P580" else monthrange(year, month)[1]
        dates.append(f"{year:04d}-{month:02d}-{day:02d}")
    return dates


def overlaps(statement, day):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):
        return True
    starts, ends = qualifier_date(statement, "P580"), qualifier_date(statement, "P582")
    return not ((starts and min(starts) > day) or (ends and max(ends) < day))


def entities(ids, props="labels|aliases|claims|sitelinks"):
    if not ids:
        return {}
    result = {}
    for start in range(0, len(ids), 50):
        chunk = ids[start:start + 50]
        found = api(WIKIDATA, action="wbgetentities", ids="|".join(chunk),
                    props=props, languages="en|fr|es|de|it|pt").get("entities")
        if not isinstance(found, dict) or set(found) != set(chunk):
            raise ValueError("Incomplete Wikidata entities")
        result.update(found)
    return result


def resolve_player(name, observations):
    """Return a unique Wikidata entity, or None when the join is ambiguous."""
    result = api(WIKIDATA, action="wbsearchentities", search=name, language="en", type="item", limit=50)
    search = result.get("search")
    if not isinstance(search, list) or any(not re.fullmatch(r"Q[1-9]\d*", row.get("id", "")) for row in search):
        raise ValueError("Invalid Wikidata search")
    if len(search) >= 50:
        return None
    ids = [row["id"] for row in search]
    candidates = entities(ids)
    exact = {qid: entity for qid, entity in candidates.items()
             if normalized(name) in {normalized(n) for n in names(entity)}
             and any(value_id(s) == "Q5" and s.get("rank") != "deprecated" for s in entity.get("claims", {}).get("P31", []))
             and entity.get("sitelinks", {}).get("enwiki", {}).get("title")}
    team_ids = sorted({value_id(s) for entity in exact.values()
                       for s in entity.get("claims", {}).get("P54", [])
                       if s.get("rank") != "deprecated" and value_id(s)})
    teams = entities(team_ids, props="labels|aliases")
    matched = []
    for qid, entity in exact.items():
        for statement in entity.get("claims", {}).get("P54", []):
            if statement.get("rank") == "deprecated":
                continue
            team = teams.get(value_id(statement), {})
            variants = set().union(*(team_names(n) for n in names(team))) if team else set()
            if any(team_names(item["team"]) & variants and overlaps(statement, item.get("date")) for item in observations):
                matched.append((qid, entity))
                break
    return matched[0] if len(matched) == 1 else None


class HonoursHTML(HTMLParser):
    """Read top-level award lists and their team/individual headings."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.section = None
        self.in_paragraph = False
        self.in_bold = False
        self.heading = []
        self.item = None
        self.list_depth = 0
        self.suppressed = 0
        self.items = []

    def handle_starttag(self, tag, attrs):
        if tag in VOID_ELEMENTS:
            if tag == "br":
                self.handle_data(" ")
            return
        attrs = dict(attrs)
        if self.suppressed:
            self.suppressed += 1
            return
        if tag in ("sup", "style", "script") or "mw-editsection" in attrs.get("class", ""):
            self.suppressed = 1
            return
        if tag == "p" and self.list_depth == 0:
            self.in_paragraph, self.heading = True, []
        elif tag in ("b", "strong") and self.in_paragraph:
            self.in_bold = True
        elif tag == "ul":
            self.list_depth += 1
        elif tag == "li" and self.list_depth == 1:
            self.item = []

    def handle_endtag(self, tag):
        if tag in VOID_ELEMENTS:  # HTMLParser also sends an end tag for <br/>.
            return
        if self.suppressed:
            self.suppressed -= 1
            return
        if tag in ("b", "strong"):
            self.in_bold = False
        elif tag == "p" and self.in_paragraph:
            heading = " ".join("".join(self.heading).split()).strip(" :")
            if heading:
                self.section = heading
            self.in_paragraph = False
        elif tag == "li" and self.list_depth == 1 and self.item is not None:
            self.items.append((self.section, " ".join("".join(self.item).split())))
            self.item = None
        elif tag == "ul":
            self.list_depth = max(0, self.list_depth - 1)

    def handle_data(self, text):
        if self.suppressed:
            return
        if self.in_bold and self.in_paragraph:
            self.heading.append(text)
        if self.item is not None and self.list_depth == 1:
            self.item.append(text)


def parse_honours(html):
    parser = HonoursHTML()
    parser.feed(html)
    rows = []
    for team, item in parser.items:
        if not team or ":" not in item:
            continue
        if re.search(r"\b(?:orders|decorations|honorific|honorary degrees)\b", normalized(team)):
            continue
        name, seasons_text = (part.strip() for part in item.split(":", 1))
        if not name or PLACEMENT.search(name):
            continue
        individual = normalized(team) in {"individual", "individual awards", "individual honours"}
        if individual and IGNORED_AWARD.search(name):
            continue
        if placement := PLACEMENT.search(seasons_text):
            # A trailing qualifier can refer to an earlier year. Retry rather than
            # replace an existing list with wins we cannot distinguish.
            if not seasons_text[placement.end():].lstrip().startswith(":"):
                raise ValueError("Ambiguous Wikipedia honours placement")
            seasons_text = seasons_text[:placement.start()]
        seasons = []
        for value in SEASON.findall(seasons_text):
            season = re.sub(r"\s*[—−/-]\s*", "–", value).replace(" ", "")
            full = re.fullmatch(r"(\d{4})–(\d{4})", season)
            if full and int(full.group(2)) == int(full.group(1)) + 1:
                season = full.group(1) + "–" + full.group(2)[-2:]
            if season not in seasons:
                seasons.append(season)
        if seasons:
            rows.append({"name": name, "team": None if individual else team,
                         "category": "individual" if individual else "team", "seasons": seasons})
    return rows


def collect_player(name, observations):
    identity = resolve_player(name, observations)
    if not identity:
        return None
    qid, entity = identity
    title = entity["sitelinks"]["enwiki"]["title"]
    info = api(WIKIPEDIA, action="parse", page=title, prop="sections")
    sections = info.get("parse", {}).get("sections")
    if not isinstance(sections, list) or any(not isinstance(s.get("line"), str) for s in sections):
        raise ValueError("Invalid Wikipedia sections")
    section = next((s for s in sections
                    if re.fullmatch(r"hono[u]?rs", s.get("line", ""), re.I)), None)
    if not section:
        return None
    parsed = api(WIKIPEDIA, action="parse", page=title, section=section["index"], prop="text|revid").get("parse", {})
    revision = parsed.get("revid")
    if type(revision) is not int or revision <= 0:
        raise ValueError("Invalid Wikipedia revision")
    text = parsed.get("text", {}).get("*")
    if not isinstance(text, str) or not (rows := parse_honours(text)):
        raise ValueError("Unreadable Wikipedia honours section")
    return {"available": True, "source": "Wikipédia", "identitySourceUrl": "https://www.wikidata.org/wiki/" + qid,
            "sourceUrl": "https://en.wikipedia.org/w/index.php?title=" + quote(title.replace(" ", "_"))
                         + "&oldid=" + str(revision) + "#Honours",
            "revision": revision, "fetchedAt": datetime.now(timezone.utc).isoformat(),
            "honours": rows}
