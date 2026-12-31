"""Deterministic, zero-duplicate multi-provider reconciliation for competitions, teams, matches, and players."""

from collections import Counter, defaultdict
import contextlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import random
import re
import sys
import time
import unicodedata

import psycopg
from psycopg import sql

from .. import match_reports
from ..league_meetings import ReviewedMeetings
from ..period_scores import combine
from ..seasons import SPRINTS
from ..sources import alias_seed, normalize, team_name_key
from ..sources.curated import CLUB_ALIASES
from ..sources.identity import NATION_SPELLINGS, club_parts
from ..store import FAMILY_TABLES, dirty_scope_order
from .catalog import COMPETITIONS, competition_meta, parse_date, resolve_season_id, safe_smallint, safe_str
from .halves import seat_events, uncredit_own_goals
from .identity_guard import guarded_repair

# Bidirectional normalized alias lookup built from the unified legacy seed (`data/team_aliases_seed.json`).
# At runtime, `core.entity_names` (including `kind='historical'` and `kind='alias'`) is also loaded from DB
# so newly renamed clubs / aliases work immediately without editing code or JSON.
_ALIAS_GROUPS: dict[str, set[str]] = defaultdict(set)
for _src, _dst in (*CLUB_ALIASES.items(), *NATION_SPELLINGS.items(), *alias_seed.pairs("opta_pitchapi_aliases")):
    _a, _b = normalize(_src), normalize(_dst)
    if _a and _b:
        _ALIAS_GROUPS[_a].add(_b)
        _ALIAS_GROUPS[_b].add(_a)


_PRE_TRANSLITERATE = str.maketrans({
    "ß": "ss", "ẞ": "ss",
    "ø": "o", "Ø": "o",
    "ł": "l", "Ł": "l",
    "đ": "d", "Đ": "d",
    "ð": "d", "Ð": "d",
    "æ": "ae", "Æ": "ae",
    "œ": "oe", "Œ": "oe",
    "þ": "th", "Þ": "th",
    "ı": "i", "İ": "i",
    "ħ": "h", "Ħ": "h",
})


_INVISIBLE_CHARS_RE = re.compile(r"[\u00ad\u200b\u200c\u200d\ufeff]")


def _strip_invisible_chars(name: str | None) -> str:
    return _INVISIBLE_CHARS_RE.sub("", name or "")


def _name_tokens(name: str) -> list[str]:
    pre = _strip_invisible_chars(name).casefold().translate(_PRE_TRANSLITERATE)
    folded = unicodedata.normalize("NFKD", pre).encode("ascii", "ignore").decode()
    return [t for t in re.split(r"[^a-z0-9]+", folded) if t]


def _surname_skeleton(tok: str) -> str:
    """Phonetic transliteration skeleton for context-gated surname matching (Hegazy/Hegazi, Laabidi/Labidi, Youssif/Youssef, Khaybulaev/Xaybulaev)."""
    if len(tok) < 4:
        return tok
    s = re.sub(r"(.)\1+", r"\1", tok)
    s = s.replace("kh", "x").replace("ph", "f").replace("ck", "k").replace("q", "k")
    s = s.replace("y", "i").replace("e", "i").replace("o", "u")
    return re.sub(r"(.)\1+", r"\1", s)


_GENERIC_CLUB_FORMS = frozenset({"fc", "fk", "cf"})


def _name_keys(name: str) -> tuple[set[str], str, frozenset[str]]:
    """Return (expanded normalized name keys including aliases, club_core, club_forms)."""
    norm = normalize(name)
    keys = {norm} if norm else set()
    if norm in _ALIAS_GROUPS:
        keys.update(_ALIAS_GROUPS[norm])
    core, forms = club_parts(name)
    # Never expand core-only aliases when a club carries a distinguishing non-generic prefix/form
    # (e.g. "SC Wolves" must NOT alias into "Wolverhampton Wanderers", nor "AFC Liverpool" into "Liverpool FC").
    if core in _ALIAS_GROUPS and (not forms or forms <= _GENERIC_CLUB_FORMS):
        keys.update(_ALIAS_GROUPS[core])
    return keys, core, forms


def _names_compatible(name_a: str, name_b: str) -> bool:
    keys_a, core_a, forms_a = _name_keys(name_a)
    keys_b, core_b, forms_b = _name_keys(name_b)
    if keys_a & keys_b:
        return True
    if core_a and core_a == core_b:
        return not forms_a or not forms_b or forms_a <= forms_b or forms_b <= forms_a
    return False


_ABBREV_NAME_RE = re.compile(r"^[^\W\d_]\.\s+", re.UNICODE)


def _is_abbreviated_player_name(name: str | None) -> bool:
    return bool(_ABBREV_NAME_RE.match((name or "").strip()))


def _valid_same_shirt(shirt_a: int | None, shirt_b: int | None) -> bool:
    """Return True only for matching positive shirt numbers (0 means missing/unknown in qualifiers)."""
    return bool(shirt_a is not None and shirt_b is not None and shirt_a > 0 and shirt_b > 0 and shirt_a == shirt_b)


def _first_names_compatible(fa: str, fb: str) -> bool:
    """True only if tokens are equal OR one is a 1-letter initial matching a >=2-char token's first letter."""
    if fa == fb:
        return True
    if not fa or not fb or fa[0] != fb[0]:
        return False
    if len(fa) == 1 and len(fb) == 1:
        return False
    return (len(fa) == 1 and len(fb) >= 2) or (len(fb) == 1 and len(fa) >= 2)


def _tokens_match_injective(short: list[str], long: list[str], *, allow_skeleton: bool = False) -> bool:
    """Order-preserving injective token-subset match with >= 1 exact/skeleton anchor (>= 3 chars),
    plus explicit 3-token East Asian family-first cyclic rotations (PN-46 / PN-63).

    Rejects reversed Arabic patronymic subsets ('Mohamed Salah' vs 'Salah Mohsen Mohamed Shalabi',
    'Mohamed Ben Ali' vs 'Mohamed Ali Ben Romdhane'), 2-token swaps ('Ahmed Hassan' vs 'Hassan Ahmed'),
    and 3-token transpositions ('Mohamed Ben Ali' vs 'Mohamed Ali Ben'), while preserving Western,
    Spanish, Portuguese, and Arabic order-preserving subsets and 3-token CJK rotations
    ('Son Heung-Min' <-> 'Heung-Min Son', 'H. Son' <-> 'Son Heung-Min', 'Kim Min-Jae' <-> 'Min-jae Kim').
    """
    n_s, n_l = len(short), len(long)
    if n_s == 0 or n_s > n_l:
        return False

    def _tok_match(ts: str, tl: str) -> str | None:
        if ts == tl or (
            allow_skeleton and len(ts) >= 4 and len(tl) >= 4 and _surname_skeleton(ts) == _surname_skeleton(tl)
        ):
            return "exact"
        # PN-76: Ukrainian/Cyrillic leading G/H transliteration on long surnames (e.g. Glushchenko <-> Hlushchenko)
        if (
            allow_skeleton
            and len(ts) >= 7
            and len(ts) == len(tl)
            and {ts[0], tl[0]} == {"g", "h"}
            and ts[1:] == tl[1:]
        ):
            return "exact"
        if _first_names_compatible(ts, tl):
            return "init"
        return None

    def _ordered_subseq(s_toks: list[str], l_toks: list[str]) -> bool:
        ns, nl = len(s_toks), len(l_toks)

        def _bt(idx: int, start_j: int, has_full_anchor: bool) -> bool:
            if idx == ns:
                return has_full_anchor
            ts = s_toks[idx]
            limit = nl - (ns - idx) + 1
            for j in range(start_j, limit):
                kind = _tok_match(ts, l_toks[j])
                if kind == "exact":
                    if _bt(idx + 1, j + 1, has_full_anchor or len(ts) >= 3):
                        return True
                elif kind == "init":
                    if _bt(idx + 1, j + 1, has_full_anchor):
                        return True
            return False

        return _bt(0, 0, False)

    if _ordered_subseq(short, long):
        return True

    # 3-token East Asian family-first <-> given-first cyclic rotations ONLY (n_l == 3):
    if n_l == 3:
        if n_s == 3:
            if _ordered_subseq(short, long[1:] + long[:1]) or _ordered_subseq(short, long[-1:] + long[:-1]):
                return True
        elif n_s == 2:
            # Initial + Family against [Family, Given1, Given2] (e.g. 'H. Son' vs 'Son Heung-Min')
            if (
                len(short[0]) == 1
                and _tok_match(short[0], long[1]) in ("exact", "init")
                and _tok_match(short[1], long[0]) == "exact"
                and len(short[1]) >= 3
            ):
                return True
            # Family + Initial against [Given1, Given2, Family] (e.g. 'Son H.' vs 'Heung-Min Son')
            if (
                len(short[1]) == 1
                and _tok_match(short[0], long[2]) == "exact"
                and len(short[0]) >= 3
                and _tok_match(short[1], long[0]) in ("exact", "init")
            ):
                return True

    return False


def _player_names_compatible(
    name_a: str,
    name_b: str,
    *,
    same_shirt: bool = False,
    allow_skeleton: bool = False,
) -> bool:
    """Compare two player names using Unicode transliteration and injective token-subset matching (PN-46)."""
    ta, tb = _name_tokens(name_a), _name_tokens(name_b)
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    short, long = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    skel = bool(same_shirt or allow_skeleton)

    # Single-token mononym / nickname (e.g. "Beni" vs "Beni Mukendi", "Jair" vs "Jair Cunha")
    if len(short) == 1:
        tok = short[0]
        if len(tok) < 3:
            return False
        if tok == long[0] or tok == long[-1]:
            return True
        if skel and len(tok) >= 4 and (
            _surname_skeleton(tok) == _surname_skeleton(long[0])
            or _surname_skeleton(tok) == _surname_skeleton(long[-1])
        ):
            return True
        if same_shirt and len(tok) >= 4 and any(
            len(lt) >= 4 and (lt.startswith(tok) or tok.startswith(lt)) for lt in long
        ):
            return True
        return False

    # Multi-token injective subset rule: EVERY token of the shorter name matches a distinct token of the longer name.
    # Preserves "L. Díaz" / "Luis Díaz Marulanda" and "H. Son" / "Son Heung-Min";
    # REJECTS "Kim Min-Jae" / "Kim Kyeong-Min", "Salah Mohsen" / "Mohamed Salah", "Abdulelah" / "Abdulmalik".
    return _tokens_match_injective(short, long, allow_skeleton=skel)


def _native_compatible_spellings(observed, full, aliases):
    """Only independent aliases may agree. A contrary full name vetoes the owner."""
    def complete(name):
        return name and not _is_abbreviated_player_name(name) and len(_name_tokens(name)) >= 2

    reference = full if complete(full) else observed
    if complete(reference) and any(
        complete(alias) and not _player_names_compatible(reference, alias, same_shirt=False, allow_skeleton=True)
        for alias in aliases
    ):
        return []
    return [
        alias for alias in aliases
        if _player_names_compatible(observed, alias, same_shirt=True, allow_skeleton=True)
        and (not full or _is_abbreviated_player_name(full)
             or _player_names_compatible(full, alias, same_shirt=False, allow_skeleton=True))
    ]


def _is_weak_player_name(name_a: str, name_b: str) -> bool:
    """True when either name is a single-token mononym or carries a 1-letter initial (e.g. 'M. Sangaré')."""
    ta, tb = _name_tokens(name_a), _name_tokens(name_b)
    if len(ta) <= 1 or len(tb) <= 1:
        return True
    return any(len(t) == 1 for t in ta) or any(len(t) == 1 for t in tb)


def ensure_country(conn, code: str | None, cache: set[str]):
    if not code or code in cache:
        return
    conn.execute("INSERT INTO core.countries(code) VALUES (%s) ON CONFLICT DO NOTHING", (code,))
    cache.add(code)


def ensure_season(conn, season_id: int, cache: set[int]) -> int:
    if season_id in cache:
        return season_id
    label = f"{season_id}/{season_id + 1}"
    conn.execute("INSERT INTO core.seasons(id, label) VALUES (%s, %s) ON CONFLICT (id) DO NOTHING", (season_id, label))
    conn.execute("SELECT core.ensure_season_partitions(%s)", (season_id,))
    cache.add(season_id)
    return season_id


def record_review(
    conn,
    entity_type: str,
    provider: str,
    provider_key: str,
    provider_name: str,
    candidates: list[int],
    reason: str,
    context: str | None = None,
):
    conn.execute(
        """INSERT INTO ops.identity_review
             (entity_type, provider, provider_key, provider_name, context, candidate_entity_ids, reason, status, updated_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', now())
           ON CONFLICT (entity_type, provider, provider_key) DO UPDATE
           SET provider_name = EXCLUDED.provider_name,
               context = EXCLUDED.context,
               candidate_entity_ids = EXCLUDED.candidate_entity_ids,
               reason = EXCLUDED.reason,
               updated_at = now()
           WHERE ops.identity_review.status = 'pending'""",
        (entity_type, provider, provider_key, provider_name or provider_key, context, sorted(set(candidates)), reason),
    )


_TOP10_EURO_COUNTRIES = frozenset({"ENG", "ESP", "GER", "ITA", "FRA", "NED", "POR", "BEL", "TUR", "SCO"})
_EUROPEAN_COUNTRIES = frozenset({
    "ALB", "AND", "ARM", "AUT", "AZE", "BEL", "BGR", "BIH", "BLR", "CHE", "CYP", "CZE", "DEU", "DEN",
    "DNK", "ENG", "ESP", "EST", "FIN", "FRA", "FRO", "GBR", "GEO", "GER", "GIB", "GRC", "GRE", "HRV",
    "HUN", "IRL", "ISL", "ISR", "ITA", "KAZ", "KOS", "LIE", "LTU", "LUX", "LVA", "MDA", "MKD", "MLT",
    "MNE", "NED", "NIR", "NLD", "NOR", "POL", "POR", "PRT", "ROU", "RUS", "SCO", "SMR", "SRB", "SUI",
    "SVK", "SVN", "SWE", "TUR", "UKR", "WAL",
})
_YOUTH_RESERVE_RE = re.compile(
    r"(?:\b(?:u-?1[5-9]|u-?2[0-3]|espoirs?|reserves?|castilla|jong|b|ii|juvenil|primavera|next\s*gen)\b)",
    re.IGNORECASE,
)
_WOMENS_NAME_RE = re.compile(
    r"(?:\b(?:women'?s?|woman|ladies|wfc|fcw|femminile|f[eé]minines?|f[eé]minin|frauen|femenino|femenina|femenil|feminino|damer|vrouwen)\b|\(w\))",
    re.IGNORECASE,
)
_CONTINENTAL_INTL_PREFIXES = (
    "UEFA_", "CAF_", "AFC_", "CONMEBOL_", "CONCACAF_", "Concacaf_", "Gulf_", "FIFA_", "Intl_",
)
_CONTINENTAL_INTL_EXACT = frozenset({
    "UCL", "UEL", "Conference_League", "World_Cup", "Club_World_Cup", "Copa_America",
    "Gold_Cup", "Asian_Cup", "Africa_Cup", "Arab_Cup",
})
_DOMESTIC_CUP_RE = re.compile(
    r"(?:cup|coupe|copa|pokal|pokalen|beker|taca|kupa|coppa|supercopa|trophee|shield|trophy|cupa|cupen)",
    re.IGNORECASE,
)
_WOMENS_COMP_RE = re.compile(
    r"(?:^(?:WSL|NWSL|Liga_F|Arkema|Frauen_Bundesliga|Serie_A_Femminile)$|women|femmin|frauen|femin)",
    re.IGNORECASE,
)


def _is_domestic_cup_comp(comp: str) -> bool:
    if not comp or comp in _CONTINENTAL_INTL_EXACT or comp.startswith(_CONTINENTAL_INTL_PREFIXES):
        return False
    if comp in COMPETITIONS and COMPETITIONS[comp][5]:
        return False
    return bool(_DOMESTIC_CUP_RE.search(comp))


def _is_domestic_cup_only(comps: set[str]) -> bool:
    return bool(comps) and all(_is_domestic_cup_comp(c) for c in comps)


def _is_womens_only(comps: set[str]) -> bool:
    return bool(comps) and all(bool(_WOMENS_COMP_RE.search(c)) for c in comps)


def _is_non_euro_comp(comps: set[str]) -> bool:
    return bool(comps) and all(
        c.startswith(("CAF_", "AFC_", "CONMEBOL_", "Concacaf_", "CONCACAF_", "Gulf_", "NZ_")) for c in comps
    )


def _is_youth_name(name: str | None) -> bool:
    from .reep import extract_team_age_band

    return extract_team_age_band(name) != "senior"


def _record_ignored(
    conn,
    entity_type: str,
    provider: str,
    provider_key: str,
    provider_name: str,
    candidates: list[int],
    reason: str,
    context: str | None = None,
):
    conn.execute(
        """INSERT INTO ops.identity_review
             (entity_type, provider, provider_key, provider_name, context, candidate_entity_ids,
              reason, status, resolved_by, resolved_at, updated_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, 'ignored', 'auto-rule-pn35', now(), now())
           ON CONFLICT (entity_type, provider, provider_key) DO UPDATE
           SET provider_name = EXCLUDED.provider_name,
               context = EXCLUDED.context,
               candidate_entity_ids = EXCLUDED.candidate_entity_ids,
               reason = EXCLUDED.reason,
               status = 'ignored',
               resolved_by = 'auto-rule-pn35',
               resolved_at = now(),
               updated_at = now()
           WHERE ops.identity_review.status = 'pending'""",
        (entity_type, provider, provider_key, provider_name or provider_key, context, sorted(set(candidates)), reason),
    )

_CONTINENTAL_CLUB_EXACT = frozenset({"UCL", "UEL", "Conference_League", "Club_World_Cup"})
_NAT_COMP_EXACT = _CONTINENTAL_INTL_EXACT - _CONTINENTAL_CLUB_EXACT
_CONTINENTAL_CLUB_PREFIXES = ("UEFA_", "CAF_", "AFC_", "CONMEBOL_", "CONCACAF_", "Concacaf_", "Gulf_")
_PRO_WOMENS_LEAGUES = frozenset({"WSL", "NWSL", "Liga_F", "Arkema", "Frauen_Bundesliga", "Serie_A_Femminile"})
_LOWER_DIV_COMP_RE = re.compile(
    r"(?:league_?two|regionalliga|oberliga|serie_?d|tercera|segunda_?rfef|national_?league|national_?[23]|division_?[4-9]|non_?league|amateur)",
    re.IGNORECASE,
)
_PRO_LEAGUE_SLUG_RE = re.compile(
    r"(?:premier|super|liga|ligue|bundesliga|serie_[abc]|division_[123ab]|first_division|second_division|championship|eredivisie|ekstraklasa|pro_league|challenger|1_lig|2_lig|nb_i|primeira|allsvenskan|eliteserien|superliga|a_league|j_?league|k_?league|mls|brasileirao)",
    re.IGNORECASE,
)


def _is_pro_or_continental_club_comp(comp: str) -> bool:
    """Return True if `comp` is a continental club competition, pro women's league, or D1-D3 club league (PN-106, P1-7, P2-5)."""
    if not comp or _is_domestic_cup_comp(comp) or comp in _NAT_COMP_EXACT:
        return False
    if comp in COMPETITIONS:
        _, _, kind, tier, _, is_nat, _ = COMPETITIONS[comp]
        if is_nat:
            return False
        if kind == "league":
            return tier is not None and tier <= 3
        return comp in _CONTINENTAL_CLUB_EXACT or comp.startswith(_CONTINENTAL_CLUB_PREFIXES)
    if comp in _PRO_WOMENS_LEAGUES or comp in _CONTINENTAL_CLUB_EXACT:
        return True
    _, _, kind, _, _, is_nat, _ = competition_meta(comp)
    if is_nat:
        return False
    if comp.startswith(_CONTINENTAL_CLUB_PREFIXES):
        return True
    if _LOWER_DIV_COMP_RE.search(comp):
        return False
    return kind == "league" and bool(_PRO_LEAGUE_SLUG_RE.search(comp))


def _parse_review_context(context: str | None) -> tuple[set[str], str | None]:
    comps: set[str] = set()
    country: str | None = None
    for part in (context or "").split(";"):
        part = part.strip()
        if part.startswith("comps="):
            comps.update(c.strip() for c in part[6:].split(",") if c.strip())
        elif part.startswith("country="):
            val = part[8:].strip()
            if val and val != "?":
                country = val
    return comps, country


def _claim_review_key(conn, entity_type, provider, key, target, *, current=True):
    """Keep the key, any new entity and the decision in the same savepoint."""
    claimed = conn.execute(
        """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
           VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING entity_id""",
        (entity_type, provider, key, target, current),
    ).fetchone()
    if not claimed:
        raise psycopg.Rollback()


@guarded_repair
def resolve_pending_team_reviews(conn, *, provider: str = "opta", resolved_by: str = "hugo-rule-20261129") -> dict:
    """Apply deterministic arbitration rules (PN-34) to pending team reviews and materialize linked/created rows."""
    rows = conn.execute(
        """SELECT id, provider_key, provider_name, candidate_entity_ids, context, xmin::text
           FROM ops.identity_review
           WHERE entity_type = 'team' AND provider = %s AND status = 'pending'
             AND reason NOT LIKE 'REEP\\_%%' ESCAPE '\\'
           ORDER BY id""",
        (provider,),
    ).fetchall()
    if not rows:
        return {"linked": 0, "created": 0, "ignored": 0, "applied": 0, "decisions": []}

    used_opta = {
        r[0]
        for r in conn.execute(
            "SELECT entity_id FROM core.provider_ids WHERE entity_type='team' AND provider=%s AND is_current",
            (provider,),
        )
    }
    pitch_bound = {
        r[0]
        for r in conn.execute(
            "SELECT entity_id FROM core.provider_ids WHERE entity_type='team' AND provider='pitchapi' AND is_current"
        )
    }
    all_cand_ids = sorted({cid for _rid, _pk, _pn, cands, _ctx, _version in rows for cid in (cands or ())})
    team_meta: dict[int, tuple[str | None, str | None, bool]] = {}
    match_counts: Counter = Counter()
    tier3_cand_ids: set[int] = set()
    if all_cand_ids:
        for tid, tname, tcountry, tnat in conn.execute(
            "SELECT id, name, country_code, coalesce(is_national, false) FROM core.teams WHERE id = ANY(%s) AND merged_into IS NULL",
            (all_cand_ids,),
        ):
            team_meta[tid] = (tname, tcountry, tnat)
        for tid, cnt in conn.execute(
            """SELECT team_id, count(*) FROM (
                 SELECT home_team_id AS team_id FROM core.matches WHERE season_id >= 2021 AND home_team_id = ANY(%s)
                 UNION ALL
                 SELECT away_team_id AS team_id FROM core.matches WHERE season_id >= 2021 AND away_team_id = ANY(%s)
               ) t GROUP BY 1""",
            (all_cand_ids, all_cand_ids),
        ):
            match_counts[tid] = cnt
        tier3_cand_ids = {
            r[0]
            for r in conn.execute(
                """SELECT DISTINCT tid FROM (
                     SELECT m.home_team_id AS tid FROM core.matches m
                     JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                     JOIN core.competitions c ON c.id = cs.competition_id
                     WHERE m.season_id >= 2021 AND m.home_team_id = ANY(%s)
                       AND (
                         (coalesce(c.kind::text, 'league') <> 'cup' AND coalesce(c.tier, 99) <= 3)
                         OR c.country_code IS NULL
                         OR EXISTS (
                           SELECT 1 FROM core.provider_ids pc
                           WHERE pc.entity_type = 'competition' AND pc.provider = 'pitchapi'
                             AND pc.entity_id = c.id AND pc.is_current
                         )
                       )
                     UNION
                     SELECT m.away_team_id AS tid FROM core.matches m
                     JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                     JOIN core.competitions c ON c.id = cs.competition_id
                     WHERE m.season_id >= 2021 AND m.away_team_id = ANY(%s)
                       AND (
                         (coalesce(c.kind::text, 'league') <> 'cup' AND coalesce(c.tier, 99) <= 3)
                         OR c.country_code IS NULL
                         OR EXISTS (
                           SELECT 1 FROM core.provider_ids pc
                           WHERE pc.entity_type = 'competition' AND pc.provider = 'pitchapi'
                             AND pc.entity_id = c.id AND pc.is_current
                         )
                       )
                   ) t""",
                (all_cand_ids, all_cand_ids),
            )
        }

    stats = {"linked": 0, "created": 0, "ignored": 0, "applied": 0, "decisions": []}
    with conn.transaction():
        for rid, pkey, pname, cands, ctx, version in rows:
            comps, country = _parse_review_context(ctx)
            is_non_euro_comp = _is_non_euro_comp(comps)
            is_nat_comp = bool(comps) and all((c in _NAT_COMP_EXACT) or competition_meta(c)[5] for c in comps)
            is_womens = _is_womens_only(comps) or bool(_WOMENS_NAME_RE.search(pname or ""))
            is_top10_youth = not is_nat_comp and country in _TOP10_EURO_COUNTRIES and _is_youth_name(pname)
            is_pro_or_continental = bool(comps) and (not is_nat_comp) and any(_is_pro_or_continental_club_comp(c) for c in comps)
            is_domestic_cup = _is_domestic_cup_only(comps)
            owner = conn.execute(
                """SELECT entity_id, is_current FROM core.provider_ids
                   WHERE entity_type='team' AND provider=%s AND provider_key=%s""",
                (provider, pkey),
            ).fetchone()
            if owner and not owner[1]:
                continue

            def _pick_candidates(*, require_national: bool = False, require_women: bool = False, require_tier3_or_pitch: bool = False) -> list[int]:
                out_c = []
                for cid in cands or ():
                    if cid not in team_meta or (cid in used_opta and (not owner or cid != owner[0])):
                        continue
                    _cname, ccountry, cnat = team_meta[cid]
                    if require_national:
                        if not cnat:
                            continue
                    else:
                        if cnat:
                            continue
                        cand_w = bool(_WOMENS_NAME_RE.search(_cname or ""))
                        if require_women != cand_w:
                            continue
                        if _is_youth_name(_cname):
                            continue
                    if country and ccountry and ccountry != country:
                        continue
                    if (not require_national) and is_non_euro_comp and ccountry in _EUROPEAN_COUNTRIES:
                        continue
                    if require_tier3_or_pitch and (cid not in tier3_cand_ids and cid not in pitch_bound):
                        continue
                    out_c.append(cid)
                out_c.sort(key=lambda cid: (1 if cid in pitch_bound else 0, match_counts[cid], -cid), reverse=True)
                return out_c

            can_create = is_nat_comp or is_pro_or_continental or (is_top10_youth and not is_womens)
            if is_nat_comp:
                valid = _pick_candidates(require_national=True)
            elif is_womens:
                valid = _pick_candidates(require_women=True)
            elif is_top10_youth:
                valid = []
            elif is_pro_or_continental:
                valid = _pick_candidates()
            elif is_domestic_cup:
                valid = _pick_candidates(require_tier3_or_pitch=True)
            else:
                valid = []

            chosen = valid[0] if valid else None
            # A stale NO_MATCH for a national side can already have its own current key.
            bound_nation = is_nat_comp and not cands and owner is not None
            if bound_nation:
                chosen = owner[0]
            if owner and chosen != owner[0]:
                continue
            action = "linked" if chosen is not None else "created" if can_create else "ignored"

            # Lock team and key before the review, in the same order as resolve-item.
            # A lost key or changed review rolls back only this tentative decision.
            with conn.transaction():
                if chosen is not None:
                    team = conn.execute(
                        """SELECT name, country_code, coalesce(is_national, false)
                           FROM core.teams WHERE id=%s AND merged_into IS NULL FOR NO KEY UPDATE""",
                        (chosen,),
                    ).fetchone()
                    if bound_nation:
                        if not team or not team[2] or team[0] != pname or (country and team[1] and country != team[1]):
                            continue
                    elif team != team_meta[chosen]:
                        continue
                elif can_create:
                    chosen = conn.execute(
                        "INSERT INTO core.teams(name, is_national) VALUES (%s, %s) RETURNING id",
                        (pname, True if is_nat_comp else None),
                    ).fetchone()[0]

                if owner:
                    if not conn.execute(
                        """SELECT 1 FROM core.provider_ids WHERE entity_type='team' AND provider=%s
                           AND provider_key=%s AND entity_id=%s AND is_current FOR SHARE""",
                        (provider, pkey, chosen),
                    ).fetchone():
                        continue
                elif chosen is not None:
                    _claim_review_key(conn, "team", provider, pkey, chosen)

                if not conn.execute(
                    """UPDATE ops.identity_review
                       SET status=%s, resolved_entity_id=%s, resolved_by=%s, resolved_at=now(), updated_at=now()
                       WHERE id=%s AND status='pending' AND xmin::text=%s RETURNING id""",
                    (action, chosen, resolved_by, rid, version),
                ).fetchone():
                    raise psycopg.Rollback()

                stats[action] += 1
                if chosen is not None:
                    used_opta.add(chosen)
                    stats["applied"] += int(owner is None)
                    stats["decisions"].append({"id": rid, "name": pname, "action": action, "entity_id": chosen})
        stats["applied"] += apply_resolved_reviews(conn, provider)
    return stats


def apply_resolved_reviews(conn, provider: str = "opta") -> int:
    """Apply manually resolved ops.identity_review rows into core.provider_ids / core.*."""
    from .identity_cli import _resolve_active_root

    rows = conn.execute(
        """SELECT id, entity_type::text, provider_key, provider_name, status, resolved_entity_id, xmin::text
           FROM ops.identity_review
           WHERE provider = %s AND status IN ('linked', 'created')
           ORDER BY id""",
        (provider,),
    ).fetchall()
    applied = 0
    has_native_aliases = bool(
        provider == "pitchapi"
        and conn.execute("SELECT to_regclass('core.player_native_aliases') IS NOT NULL").fetchone()[0]
    )
    for rid, etype, pkey, pname, status, target_id, version in rows:
        existing = conn.execute(
            "SELECT entity_id FROM core.provider_ids WHERE entity_type=%s AND provider=%s AND provider_key=%s",
            (etype, provider, pkey),
        ).fetchone()
        if existing:
            continue
        with conn.transaction():
            if target_id is None:
                if status != "created" or etype not in ("team", "player"):
                    continue
                table = "teams" if etype == "team" else "players"
                active_id = conn.execute(
                    sql.SQL("INSERT INTO core.{} (name) VALUES (%s) RETURNING id").format(sql.Identifier(table)),
                    (pname,),
                ).fetchone()[0]
            elif etype in ("team", "player"):
                try:
                    active_id, _, _ = _resolve_active_root(conn, etype, target_id, lock=True)
                except ValueError:  # Missing entity or a merge cycle.
                    continue
            else:
                active_id = target_id

            has_cur_key = conn.execute(
                """SELECT 1 FROM core.provider_ids
                   WHERE entity_type = %s AND provider = %s AND entity_id = %s AND is_current""",
                (etype, provider, active_id),
            ).fetchone()
            # Preserve a previously issued native handle only on the original active player.
            if has_native_aliases and etype == "player" and active_id == target_id and not has_cur_key:
                conn.execute(
                    "INSERT INTO core.player_native_aliases(player_id) VALUES (%s) ON CONFLICT DO NOTHING",
                    (active_id,),
                )
            _claim_review_key(conn, etype, provider, pkey, active_id, current=not has_cur_key)
            if target_id is not None:
                unchanged = conn.execute(
                    "SELECT 1 FROM ops.identity_review WHERE id=%s AND xmin::text=%s FOR UPDATE",
                    (rid, version),
                ).fetchone()
            else:
                unchanged = conn.execute(
                    """UPDATE ops.identity_review SET resolved_entity_id=%s, updated_at=now()
                       WHERE id=%s AND xmin::text=%s RETURNING id""",
                    (active_id, rid, version),
                ).fetchone()
            if not unchanged:
                raise psycopg.Rollback()
            if provider == "pitchapi" and etype == "competition":
                conn.execute(
                    """INSERT INTO ops.resource_versions(resource_kind, resource_id)
                       VALUES ('home', 1)
                       ON CONFLICT (resource_kind, resource_id) DO UPDATE
                       SET version = ops.resource_versions.version + 1, updated_at = now()"""
                )
            applied += 1
    return applied


# The country of the two national cups open-matchday wrote first and whose code does not say it: a cup with no country is
# never linked to a country's, so a new base would hold each twice (FAILURE_MODES §97m).
CUP_CODE_COUNTRIES = {"KNVB_Beker": "NED", "Taca_de_Portugal": "POR"}


def _competition_names(*names: str) -> set[str]:
    # Retain exact non-Latin spellings when the ASCII comparison has no letters.
    return {key for name in names if (key := team_name_key(name)) and any(c.isalnum() for c in key)}


def _womens_competition(name: str) -> bool:
    return bool(_WOMENS_COMP_RE.search(name) or _WOMENS_NAME_RE.search(name))


def _competition_index(conn):
    rows = {
        cid: (name, country, kind, women or _womens_competition(name))
        for cid, name, country, kind, women in conn.execute(
            """SELECT id, name, country_code, kind::text, is_women OR gender='women'
               FROM core.competitions ORDER BY id"""
        )
    }
    keys = {cid: _competition_names(name) for cid, (name, *_) in rows.items()}
    for cid, name in conn.execute("SELECT entity_id, name FROM core.entity_names WHERE entity_type='competition'"):
        if cid in keys:
            keys[cid].update(_competition_names(name))
    return rows, keys


def _competition_match_counts(conn) -> dict[int, int]:
    return dict(conn.execute(
        """SELECT cs.competition_id, count(*)::int
           FROM core.matches m
           JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
           WHERE m.season_id >= 2021
           GROUP BY 1"""
    ))


def reconcile_competitions(conn, comp_codes: set[str], country_cache: set[str]) -> dict[str, int]:
    """Map every Opta competition code to a single core.competitions.id (PN-41: deterministic ranking, zero duplicates)."""
    from .native_identity import native_holds, undisputed_keys
    from .reep import load_retired_native_keys

    excluded = {k for provider, k in load_retired_native_keys(conn, "competition") if provider == "opta"}
    native = native_holds(conn, "competition")
    undisputed = undisputed_keys(conn, "competition") if native else set()
    # Load ALL Opta competition mappings (including non-current aliases like Saudi_League alongside Saudi_Pro_League)
    linked: dict[str, int] = {}
    used_comp_ids: set[int] = set()
    for pkey, eid, is_cur in conn.execute(
        "SELECT provider_key, entity_id, is_current FROM core.provider_ids WHERE entity_type='competition' AND provider='opta' ORDER BY is_current DESC"
    ).fetchall():
        if pkey in excluded:
            continue
        if is_cur:
            used_comp_ids.add(eid)
        if native and native.blocked(pkey, eid) and not (is_cur and pkey in undisputed):
            excluded.add(pkey)
            continue
        linked[pkey] = eid
    missing = sorted(c for c in comp_codes if c and c not in linked and c not in excluded
                     and not (native and c in native.blocked_keys))
    if not missing:
        return linked

    competitions, names_by_id = _competition_index(conn)
    pitch_comp_ids = {
        r[0]
        for r in conn.execute(
            "SELECT entity_id FROM core.provider_ids WHERE entity_type='competition' AND provider='pitchapi' AND is_current"
        )
    }
    comp_match_counts = _competition_match_counts(conn)

    for code in missing:
        name, country, kind, tier, cal_year, national, aliases = competition_meta(code)
        country = country or CUP_CODE_COUNTRIES.get(code)
        target_names = _competition_names(name, code.replace("_", " "), *aliases)
        target_womens = _womens_competition(code) or _womens_competition(name)
        target_youth = bool(_YOUTH_RESERVE_RE.search(name))
        unused_hits = []
        alias_hits = []
        for cid, (cname, ccountry, ckind, cwomen) in competitions.items():
            if not (target_names & names_by_id[cid]):
                continue
            if kind and ckind and ckind != kind:
                continue
            if target_womens != cwomen:
                continue
            if target_youth != _is_youth_name(cname):
                continue
            if country and ccountry and country != ccountry:
                continue
            if not country and kind in ("cup", "international") and ccountry and not ccountry.startswith("INT") and ccountry not in ("EUR", "WLD"):
                continue
            exact_country = 1 if (country and ccountry == country) or (not country and (ccountry is None or ccountry.startswith("INT"))) else 0
            score = (
                exact_country,
                1 if cid in pitch_comp_ids else 0,
                comp_match_counts.get(cid, 0),
                -cid,
                cid,
            )
            if cid in used_comp_ids:
                # Allow an alias Opta code (e.g. Saudi_League alongside Saudi_Pro_League) to attach as non-current
                # instead of spawning a duplicate competition row.
                if exact_country == 1:
                    alias_hits.append(score)
            else:
                unused_hits.append(score)
        is_current_link = True
        if unused_hits:
            unused_hits.sort(reverse=True)
            cid = unused_hits[0][4]
            if native and cid in native.blocked_entities:
                # Defer the proposed claim without creating a duplicate league.
                continue
        elif alias_hits:
            if native:
                # The native ledger accepts current additions only. A review
                # with candidates is captured privately by the guard trigger.
                record_review(conn, "competition", "opta", code, name,
                              [hit[4] for hit in alias_hits], "COMPETITION_ALIAS")
                continue
            alias_hits.sort(reverse=True)
            cid = alias_hits[0][4]
            is_current_link = False
        else:
            ensure_country(conn, country, country_cache)
            cid = None

        with conn.transaction():
            if cid is None:
                international = (
                    national or kind == "international" or (country or "").startswith("INT")
                    or code in _CONTINENTAL_INTL_EXACT or code.startswith(_CONTINENTAL_INTL_PREFIXES)
                    or code in {"Intercontinental_Cup", "Copa_Libertadores", "Finalissima"}
                )
                cid = conn.execute(
                    """INSERT INTO core.competitions(name, country_code, kind, tier, calendar_year,
                                                     is_international, is_women, gender)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                    (name, country, kind, tier, cal_year, international, target_womens,
                     "women" if target_womens else "men"),
                ).fetchone()[0]
            if not conn.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                   VALUES ('competition', 'opta', %s, %s, %s) ON CONFLICT DO NOTHING RETURNING entity_id""",
                (code, cid, is_current_link),
            ).fetchone():
                raise psycopg.Rollback()
            if cid not in competitions:
                competitions[cid] = (name, country, kind, target_womens)
                names_by_id[cid] = target_names
            linked[code] = cid
            if is_current_link:
                used_comp_ids.add(cid)
    return linked


_DIRECT_PITCH_RESULTS_SQL = """
    SELECT m.id, m.match_date, m.home_team_id, m.away_team_id, m.home_score, m.away_score,
           p.provider_key, o.provider_key
    FROM core.matches m
    JOIN core.provider_ids p ON p.entity_type='match' AND p.entity_id=m.id
        AND p.provider='pitchapi' AND p.is_current
    LEFT JOIN core.provider_ids o ON o.entity_type='match' AND o.entity_id=m.id
        AND o.provider='opta' AND o.is_current
    WHERE m.season_id=%(season)s::smallint AND m.source='pitchapi' AND m.status='finished'
      AND m.match_date IS NOT NULL AND m.home_team_id<>m.away_team_id
      AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
      AND (%(days)s::date[] IS NULL OR m.match_date=ANY(%(days)s::date[]))
      AND NOT EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.old_match_id=m.id)
    ORDER BY m.match_date DESC,m.id DESC LIMIT %(limit)s
"""


def direct_pitch_results(conn, season, *, limit=None, days=None, holds=None):
    """Unheld direct observations. Only the retry signal can sample recent rows.

    Voting requests every result on the selected days, including conflicting
    ones, so neither the row order nor a partial day can choose a winner.
    """
    from .native_identity import _identity_holds

    if days is None and limit is None:
        raise ValueError("A direct schedule read requires days or a row limit")
    if days is not None and not days:
        return []
    holds = holds or _identity_holds(conn, "match")
    params = dict(season=season, days=sorted(days) if days is not None else None, limit=limit)
    return [
        (mid, day, home, away, hs, vs)
        for mid, day, home, away, hs, vs, pitch, opta in conn.execute(_DIRECT_PITCH_RESULTS_SQL, params)
        if not holds.blocked(opta, mid) and ("pitchapi", pitch) not in holds.provider_keys
    ]


def reconcile_teams(
    conn,
    fixtures: list[dict],
    country_cache: set[str],
    *,
    dry_run: bool = False,
    reep_index=None,
) -> tuple[dict[str, int], dict]:
    """Reconcile all Opta team IDs in `fixtures` against core.teams (PN-35, PN-42, PN-58: Stage 0 + schedule-first & anti-hijack)."""
    from .reep import is_womens_text, load_quarantined_reep_keys, team_age_band_from_names
    from .native_identity import _bindings, hold_candidates, native_claims, native_holds, undisputed_keys

    from .native_schedule import add_result, confirmed_schedule, meeting_key

    native = native_holds(conn, "team")
    undisputed = undisputed_keys(conn, "team") if native else set()
    if not dry_run and native is None:
        apply_resolved_reviews(conn, "opta")

    quarantined_reep_tids = load_quarantined_reep_keys(conn, "team", "opta")
    merged_team_map = dict(conn.execute("SELECT id, merged_into FROM core.teams WHERE merged_into IS NOT NULL").fetchall())

    def _active_team_root(tid: int) -> int:
        seen: set[int] = set()
        cur = tid
        while cur in merged_team_map and cur not in seen:
            seen.add(cur)
            cur = merged_team_map[cur]
        return cur

    # Load BOTH current AND non-quarantined retired (is_current=false) Opta team keys (PN-105),
    # ordered `is_current DESC, updated_at DESC` to match ingest._opta_team_map(), while scoping
    # `used_vega_ids` to teams holding an active `is_current=true` Opta key.
    linked: dict[str, int] = {}
    # A club held back because of another key keeps its own: no evidence for a claim, but its matches are read (PN-201).
    held_back: dict[str, int] = {}
    used_vega_ids: set[int] = set()
    for pkey, raw_tid, is_cur in conn.execute(
        """SELECT provider_key, entity_id, is_current
           FROM core.provider_ids
           WHERE entity_type='team' AND provider='opta'
           ORDER BY is_current DESC, updated_at DESC"""
    ).fetchall():
        if pkey in quarantined_reep_tids:
            continue
        root_tid = _active_team_root(raw_tid)
        if native and native.blocked(pkey, root_tid):
            native.blocked_keys.add(pkey)
            if is_cur and pkey in undisputed:
                held_back.setdefault(pkey, root_tid)
            continue
        linked.setdefault(pkey, root_tid)
        if is_cur:
            used_vega_ids.add(root_tid)
    ignored_keys = {
        r[0]
        for r in conn.execute(
            "SELECT provider_key FROM ops.identity_review WHERE entity_type='team' AND provider='opta' AND status='ignored'"
        )
    }

    # Collect metadata & schedule observations per Opta team ID
    team_names: dict[str, Counter] = defaultdict(Counter)
    team_comps: dict[str, set[str]] = defaultdict(set)
    team_schedule: dict[str, list[tuple]] = defaultdict(list)

    reported = {}
    for fx in fixtures:
        row = tuple(fx[k] for k in ("match_date", "home_team_id", "away_team_id", "home_score", "away_score"))
        if None not in row:
            add_result(reported, row)
    seen_reports = set()
    for fx in fixtures:
        comp = fx["competition"]
        day = fx["match_date"]
        hs, as_ = fx["home_score"], fx["away_score"]
        hid, aid = fx["home_team_id"], fx["away_team_id"]
        hname, aname = fx["home_team"], fx["away_team"]
        if day and hid and aid and reported.get(meeting_key(day, hid, aid), True) is None:
            continue
        observation = day, hid, aid, hs, as_, hname, aname, comp
        if observation in seen_reports:
            continue
        seen_reports.add(observation)
        if hid:
            if hname:
                team_names[hid][hname] += 1
            if comp:
                team_comps[hid].add(comp)
            if day:
                team_schedule[hid].append((day, True, aid, aname, hs, as_))
        if aid:
            if aname:
                team_names[aid][aname] += 1
            if comp:
                team_comps[aid].add(comp)
            if day:
                team_schedule[aid].append((day, False, hid, hname, hs, as_))

    stats = {"already_linked": 0, "newly_linked": 0, "auto_created": 0, "ambiguous": 0, "ignored": 0}
    unlinked = []
    # Nameless keys cannot win a native claim but can still dispute a fixture.
    team_keys = team_names.keys() | team_schedule.keys() if native else team_names.keys()
    for opta_tid in sorted(team_keys):
        if opta_tid in quarantined_reep_tids:
            stats["ambiguous"] += 1
        elif opta_tid in linked or opta_tid in held_back:
            stats["already_linked"] += 1
        elif opta_tid in ignored_keys or (native and opta_tid in native.blocked_keys):
            stats["ignored"] += 1
        else:
            unlinked.append(opta_tid)

    if not unlinked:
        return {**held_back, **linked}, stats

    # Load all active non-merged Agonetic teams + entity_names
    vega_teams = {}
    name_to_teams: dict[str, set[int]] = defaultdict(set)
    core_to_teams: dict[str, list[tuple[int, frozenset[str]]]] = defaultdict(list)

    for tid, tname, tcountry, tnat in conn.execute(
        "SELECT id, name, country_code, coalesce(is_national, false) FROM core.teams WHERE merged_into IS NULL"
    ):
        vega_teams[tid] = {"name": tname, "country": tcountry, "is_national": tnat, "all_names": {tname}}
        keys, core, forms = _name_keys(tname)
        for k in keys:
            name_to_teams[k].add(tid)
        if core:
            core_to_teams[core].append((tid, forms))

    independent_names = defaultdict(set)
    if native:
        days = {day for key in unlinked for day, _, opp, _, hs, vs in team_schedule[key]
                if opp in linked and hs is not None and vs is not None}
        meetings = confirmed_schedule(conn, datetime.now(timezone.utc).date(), vote_days=days, spellings=independent_names)
        # A provider's own calendar spelling must participate in the whole
        # ambiguity check, even when another feed supplied the display name.
        for tid, spellings in independent_names.items():
            if tid not in vega_teams:
                continue
            for name in sorted(spellings):
                vega_teams[tid]["all_names"].add(name)
                keys, core, forms = _name_keys(name)
                for k in keys:
                    name_to_teams[k].add(tid)
                if core:
                    core_to_teams[core].append((tid, forms))
    for tid, ename, source in conn.execute("SELECT entity_id, name, source FROM core.entity_names WHERE entity_type='team'"):
        if tid in vega_teams:
            if native and source == "pitchapi":
                independent_names[tid].add(ename)
            vega_teams[tid]["all_names"].add(ename)
            keys, core, forms = _name_keys(ename)
            for k in keys:
                name_to_teams[k].add(tid)
            if core:
                core_to_teams[core].append((tid, forms))

    # Load existing Agonetic matches (season >= 2021) following merged_into for schedule corroboration,
    # plus active PitchAPI bindings and D1-D3 / continental team history for PN-35/PN-42 rules.
    vega_matches_by_day: dict[date, list[tuple[int, int, int | None, int | None]]] = defaultdict(list)
    vega_team_matches_by_day: dict[int, dict[date, list[tuple[bool, int, int | None, int | None]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    if native:
        for day, home, away, hs, vs in meetings:
            vega_matches_by_day[day].append((home, away, hs, vs))
    else:
        for mday, htid, atid, hs, as_ in conn.execute(
            """SELECT m.match_date,
                      coalesce(th.merged_into, m.home_team_id),
                      coalesce(ta.merged_into, m.away_team_id),
                      m.home_score, m.away_score
               FROM core.matches m
               LEFT JOIN core.teams th ON th.id = m.home_team_id
               LEFT JOIN core.teams ta ON ta.id = m.away_team_id
               WHERE m.season_id >= 2021 AND m.match_date IS NOT NULL"""
        ):
            if htid and atid:
                vega_matches_by_day[mday].append((htid, atid, hs, as_))
                vega_team_matches_by_day[htid][mday].append((True, atid, hs, as_))
                vega_team_matches_by_day[atid][mday].append((False, htid, hs, as_))
    pitch_bound = {
        direct if native else root
        for root, direct in conn.execute(
            """SELECT coalesce(t.merged_into, p.entity_id), p.entity_id
               FROM core.provider_ids p
               LEFT JOIN core.teams t ON t.id = p.entity_id
               WHERE p.entity_type='team' AND p.provider='pitchapi' AND p.is_current"""
        )
    }
    if native:
        # A historical alias can still read facts, but only current, independent
        # endpoints can corroborate an unbound team on the other side.
        opponents = {opp for key in unlinked for _, _, opp, *_ in team_schedule[key] if opp in linked}
        trusted_opponents = {
            key for key, binding in _bindings(conn, "team", opponents, holds=native).items()
            if binding.entity == linked[key] and binding.entity in pitch_bound
            and not (binding.blocked or binding.legacy or binding.pitch_held)
        }
    tier3_team_ids: set[int] = set()
    if not native:  # read only by the phases that the native mode does not reach
        tier3_team_ids = {
            r[0]
            for r in conn.execute(
                """SELECT DISTINCT tid FROM (
                     SELECT coalesce(th.merged_into, m.home_team_id) AS tid FROM core.matches m
                     LEFT JOIN core.teams th ON th.id = m.home_team_id
                     JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                     JOIN core.competitions c ON c.id = cs.competition_id
                     WHERE m.season_id >= 2021 AND m.home_team_id IS NOT NULL
                       AND (
                         (coalesce(c.kind::text, 'league') <> 'cup' AND coalesce(c.tier, 99) <= 3)
                         OR c.country_code IS NULL
                         OR EXISTS (
                           SELECT 1 FROM core.provider_ids pc
                           WHERE pc.entity_type = 'competition' AND pc.provider = 'pitchapi' AND pc.entity_id = c.id AND pc.is_current
                         )
                       )
                     UNION
                     SELECT coalesce(ta.merged_into, m.away_team_id) AS tid FROM core.matches m
                     LEFT JOIN core.teams ta ON ta.id = m.away_team_id
                     JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                     JOIN core.competitions c ON c.id = cs.competition_id
                     WHERE m.season_id >= 2021 AND m.away_team_id IS NOT NULL
                       AND (
                         (coalesce(c.kind::text, 'league') <> 'cup' AND coalesce(c.tier, 99) <= 3)
                         OR c.country_code IS NULL
                         OR EXISTS (
                           SELECT 1 FROM core.provider_ids pc
                           WHERE pc.entity_type = 'competition' AND pc.provider = 'pitchapi' AND pc.entity_id = c.id AND pc.is_current
                         )
                       )
                   ) t"""
            )
        }
        for opta_tid, vega_tid in linked.items():
            if any(
                not _is_domestic_cup_comp(c) and (competition_meta(c)[3] or 99) <= 3
                for c in team_comps.get(opta_tid, ())
            ):
                tier3_team_ids.add(vega_tid)

    def _infer_team_traits(opta_tid: str) -> tuple[str | None, bool | None]:
        comps = team_comps[opta_tid]
        domestic_countries = set()
        strict_nat_comps = 0
        club_comps = 0
        for c in comps:
            _, ccountry, ckind, _, _, cis_nat, _ = competition_meta(c)
            if c == "Intl_Friendlies":
                continue
            if cis_nat or ckind == "international":
                strict_nat_comps += 1
            else:
                club_comps += 1
                if ccountry:
                    domestic_countries.add(ccountry)
        if club_comps > 0:
            is_nat = False
        elif strict_nat_comps > 0:
            is_nat = True
        else:
            is_nat = None
        country = next(iter(domestic_countries)) if len(domestic_countries) == 1 else None
        return country, is_nat

    def _name_candidates(
        canonical_name: str,
        country: str | None,
        is_nat: bool | None,
        *,
        is_youth: bool = False,
        womens_only: bool = False,
        non_euro_comp: bool = False,
    ) -> set[int]:
        keys, core, forms = _name_keys(canonical_name)
        raw_hits = set()
        for k in keys:
            raw_hits.update(name_to_teams.get(k, ()))
        if core:
            for tid, tforms in core_to_teams.get(core, ()):
                if not forms or not tforms or forms <= tforms or tforms <= forms:
                    raw_hits.add(tid)
        filtered = set()
        for tid in raw_hits:
            if tid in used_vega_ids:
                continue
            info = vega_teams[tid]
            if is_nat is not None and info["is_national"] != is_nat:
                continue
            if not info["is_national"] and country and info["country"] and info["country"] != country:
                continue
            if non_euro_comp and info["country"] in _EUROPEAN_COUNTRIES:
                continue
            cand_is_youth = _is_youth_name(info["name"])
            if is_youth != cand_is_youth:
                continue
            if womens_only != any(is_womens_text(name) for name in info["all_names"]):
                # Never merge a women's league club into an unmarked men's team
                continue
            filtered.add(tid)
        return filtered

    def _schedule_votes(
        opta_tid: str,
        is_nat: bool | None,
        *,
        is_youth: bool = False,
        womens_only: bool = False,
        non_euro_comp: bool = False,
        age_band: str | None = None,
    ) -> Counter:
        votes: Counter = Counter()
        seen_opponents = set()
        for mday, is_home, opp_id, opp_name, hs, as_ in team_schedule[opta_tid]:
            opp_linked = linked.get(opp_id) if opp_id else None
            if native and (hs is None or as_ is None or opp_id not in trusted_opponents):
                continue
            for delta in ((0,) if native else (0, -1, 1, -2, 2)):
                for vm_h, vm_a, vm_hs, vm_as in vega_matches_by_day.get(mday + timedelta(days=delta), ()):
                    if hs is not None and as_ is not None and vm_hs is not None and vm_as is not None:
                        if (hs, as_) != (vm_hs, vm_as):
                            continue
                    cand_self, cand_opp = (vm_h, vm_a) if is_home else (vm_a, vm_h)
                    if cand_self in used_vega_ids or cand_self not in vega_teams:
                        continue
                    info = vega_teams[cand_self]
                    if is_nat is not None and info["is_national"] != is_nat:
                        continue
                    if non_euro_comp and info["country"] in _EUROPEAN_COUNTRIES:
                        continue
                    cand_names = info.get("all_names") or {info["name"]}
                    if age_band is not None:
                        if team_age_band_from_names(cand_names) != age_band:
                            continue
                    elif is_youth != (team_age_band_from_names(cand_names) != "senior"):
                        continue
                    if womens_only != any(is_womens_text(n) for n in cand_names if n):
                        continue
                    opp_ok = False
                    if opp_linked is not None:
                        opp_ok = cand_opp == opp_linked
                    elif opp_name and cand_opp in vega_teams:
                        opp_ok = any(_names_compatible(opp_name, vn) for vn in vega_teams[cand_opp]["all_names"])
                    if opp_ok:
                        vote = (cand_self, cand_opp, None if native else mday)
                        if vote not in seen_opponents:
                            seen_opponents.add(vote)
                            votes[cand_self] += 1
        return votes

    def _is_top10_tier3_youth(canonical_name: str, country: str | None) -> bool:
        if country not in _TOP10_EURO_COUNTRIES or not _is_youth_name(canonical_name):
            return False
        parent_raw = _YOUTH_RESERVE_RE.sub("", canonical_name).strip(" -/()")
        if not parent_raw:
            return False
        p_keys, p_core, _ = _name_keys(parent_raw)
        parent_cands: set[int] = set()
        for k in p_keys:
            parent_cands.update(name_to_teams.get(k, ()))
        if p_core:
            parent_cands.update(tid for tid, _ in core_to_teams.get(p_core, ()))
        return any(
            tid in tier3_team_ids
            and vega_teams.get(tid, {}).get("country") in (country, None)
            and not _is_youth_name(vega_teams.get(tid, {}).get("name"))
            for tid in parent_cands
        )

    def _commit_team_link(opta_tid: str, chosen: int, canonical_name: str, *, allow_rename: bool = True):
        if not dry_run:
            inserted = conn.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                   VALUES ('team', 'opta', %s, %s, true) ON CONFLICT DO NOTHING RETURNING entity_id""",
                (opta_tid, chosen),
            ).fetchone()
            if not inserted:
                stats["ambiguous"] += 1
                return
            old_name = vega_teams[chosen]["name"]
            if allow_rename and old_name and old_name != canonical_name:
                conn.execute(
                    """INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source)
                       VALUES ('team', %s, %s, %s, 'source_spelling', 'pitchapi') ON CONFLICT DO NOTHING""",
                    (chosen, old_name, team_name_key(old_name)),
                )
                conn.execute(
                    "UPDATE core.teams SET name=%s, updated_at=now() WHERE id=%s",
                    (canonical_name, chosen),
                )
                vega_teams[chosen]["name"] = canonical_name
            conn.execute(
                """INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source)
                   VALUES ('team', %s, %s, %s, 'official', 'opta') ON CONFLICT DO NOTHING""",
                (chosen, canonical_name, team_name_key(canonical_name)),
            )

        stats["newly_linked"] += 1
        linked[opta_tid] = chosen
        used_vega_ids.add(chosen)

    # Precompute traits & competition priority for every unlinked Opta team (PN-42)
    traits: dict[str, dict] = {}
    for opta_tid in unlinked:
        names = team_names[opta_tid]
        canonical_name = min(names, key=lambda n: (-names[n], n), default="")
        comps = team_comps[opta_tid]
        country, is_nat = _infer_team_traits(opta_tid)
        is_youth = _is_youth_name(canonical_name)
        min_tier = min((competition_meta(c)[3] or 99 for c in comps if not _is_domestic_cup_comp(c)), default=99)
        traits[opta_tid] = {
            "name": canonical_name,
            "comps": comps,
            "country": country,
            "is_nat": is_nat,
            "is_youth": is_youth,
            "is_top10_youth": not native and _is_top10_tier3_youth(canonical_name, country),
            "womens_only": _is_womens_only(comps),
            "non_euro_comp": _is_non_euro_comp(comps),
            "cup_only": _is_domestic_cup_only(comps),
            "min_tier": min_tier,
            "n_matches": len(team_schedule[opta_tid]),
        }

    def _schedule_contradiction(opta_tid: str, vega_tid: int) -> bool:
        """True when vega_tid played a different opponent or contradicting score on the same day ±1d (PN-58)."""
        team_days = vega_team_matches_by_day.get(vega_tid)
        if not team_days:
            return False
        for mday, is_home, opp_id, opp_name, hs, as_ in team_schedule[opta_tid]:
            opp_linked = linked.get(opp_id) if opp_id else None
            for delta in (0, -1, 1):
                for vm_is_home, vm_opp, vm_hs, vm_as in team_days.get(mday + timedelta(days=delta), ()):
                    if opp_linked is not None:
                        same_opp = vm_opp == opp_linked
                    elif opp_name and vm_opp in vega_teams:
                        same_opp = any(_names_compatible(opp_name, vn) for vn in vega_teams[vm_opp]["all_names"])
                    else:
                        same_opp = True
                    if not same_opp:
                        return True
                    if (
                        hs is not None
                        and as_ is not None
                        and vm_hs is not None
                        and vm_as is not None
                        and (hs, as_) != ((vm_hs, vm_as) if vm_is_home == is_home else (vm_as, vm_hs))
                    ):
                        return True
        return False

    if native:
        # A name alone, a competing claimant, or a schedule with no known
        # opponent stays provisional. Never create a duplicate in Phase B.
        possible = {}
        votes_by_key = {}
        proposals = {}
        for key in unlinked:
            tr = traits[key]
            flags = dict(is_youth=tr["is_youth"], womens_only=tr["womens_only"], non_euro_comp=tr["non_euro_comp"])
            names = _name_candidates(tr["name"], tr["country"], tr["is_nat"], **flags)
            votes = _schedule_votes(key, tr["is_nat"], **flags)
            possible[key] = set(votes) | names
            votes_by_key[key] = votes
            if len(votes) == 1 and len(names) == 1 and set(votes) == names:
                target = next(iter(names))
                # All names can dispute a claim. Only a PitchAPI spelling
                # may confirm it, for both direct and historical results.
                if (votes[target] >= 2 and target in pitch_bound and target not in native.blocked_entities
                        and tr["name"] and any(_names_compatible(tr["name"], n) for n in independent_names[target])):
                    proposals[key] = target
        counts = Counter(target for targets in possible.values() for target in targets)
        claims = [(k,t,votes_by_key[k][t]) for k,t in proposals.items() if counts[t] == 1]
        accepted = {k:t for k,t,_ in claims} if dry_run else native_claims(conn, "team", claims)
        linked.update(accepted)
        pending = [(k,ids,"unconfirmed_schedule") for k,ids in possible.items() if k not in accepted]
        if not dry_run:
            hold_candidates(conn, "team", pending)
        stats.update(newly_linked=len(accepted), ambiguous=len(pending))
        return {**held_back, **linked}, stats

    # Phase 0 (PN-58/PN-59): Reep v1 deterministic Stage 0 team bridge (schedule-first, stub-safe, zero Stage 0 renames).
    remaining = list(unlinked)
    if reep_index is not None and remaining:
        from .reep import claim_reep_link, propose_forward_teams

        reep_team_props = propose_forward_teams(
            conn,
            reep_index,
            remaining,
            traits,
            vega_teams,
            pitch_bound,
            used_vega_ids,
            _schedule_votes,
            _schedule_contradiction,
            only_batch_keys=True,
        )
        # Emit UEFA/FIFA stub merge candidate reviews (preserving PitchAPI club linking in Phase A/B!)
        if not dry_run:
            for aprob, akey, stub_name, stub_tid, pitch_cands, opta_tid in reep_team_props.stub_merge_candidates:
                record_review(
                    conn,
                    "team",
                    aprob,
                    akey,
                    stub_name,
                    sorted({stub_tid, *pitch_cands}),
                    "REEP_STUB_MERGE_CANDIDATE",
                    context=f"opta_key={opta_tid};stub_team_id={stub_tid};pitch_team_ids={','.join(map(str, pitch_cands))}",
                )
        # Hard vetoes (e.g. REEP_ANCHOR_DISAGREEMENT, REEP_SCHEDULE_CONTRADICTION) block heuristic fallback!
        vetoed_stage0: set[str] = set()
        for opta_tid, (v_reason, v_cands, v_ctx) in sorted(reep_team_props.vetoed_opta_tids.items()):
            vetoed_stage0.add(opta_tid)
            stats["ambiguous"] += 1
            if not dry_run:
                record_review(
                    conn,
                    "team",
                    "opta",
                    opta_tid,
                    traits[opta_tid]["name"],
                    v_cands,
                    v_reason,
                    context=v_ctx,
                )
        stage0_done: set[str] = set(vetoed_stage0)
        ordered_props = sorted(
            reep_team_props.proposals.values(),
            key=lambda p: (not p.schedule_confirmed, -p.schedule_votes, p.opta_tid),
        )
        # PN-102: Resolve priority & deduplicate target vega_tid first, THEN execute claim_reep_link
        # in strictly ascending core.teams.id (vega_tid) lock order!
        selected_props = []
        planned_vega_ids: set[int] = set(used_vega_ids)
        for prop in ordered_props:
            if prop.opta_tid in stage0_done or prop.vega_tid in planned_vega_ids:
                continue
            planned_vega_ids.add(prop.vega_tid)
            selected_props.append(prop)
        selected_props.sort(key=lambda p: (int(p.vega_tid), p.opta_tid))
        for prop in selected_props:
            opta_tid = prop.opta_tid
            if opta_tid in stage0_done or prop.vega_tid in used_vega_ids:
                continue
            cname = traits[opta_tid]["name"]
            if dry_run:
                stats["newly_linked"] += 1
                stats["reep_stage0"] = stats.get("reep_stage0", 0) + 1
                linked[opta_tid] = prop.vega_tid
                used_vega_ids.add(prop.vega_tid)
                stage0_done.add(opta_tid)
                continue
            profile = vega_teams[prop.vega_tid]
            claim = claim_reep_link(
                conn,
                entity_type="team",
                target_provider="opta",
                target_key=opta_tid,
                entity_id=prop.vega_tid,
                reep_id=prop.reep_id,
                release_stamp=reep_index.stamp,
                release_sha256=reep_index.release_sha256,
                direction="forward",
                anchor_tier=prop.anchor_tier,
                anchor_provider=prop.anchor_provider,
                anchor_key=prop.anchor_key,
                evidence=max(1, prop.schedule_votes),
                entity_name=cname,
                check_pn55_team=True,
                expected_team=(profile["name"], profile["country"], profile["is_national"]),
            )
            # A refusal under lock can invalidate the cached team for other keys too.
            # Leave both sides out of ordinary matching until the next fresh read.
            stage0_done.add(opta_tid)
            used_vega_ids.add(prop.vega_tid)
            if claim.claimed:
                stats["newly_linked"] += 1
                stats["reep_stage0"] = stats.get("reep_stage0", 0) + 1
                linked[opta_tid] = prop.vega_tid
                # Zero Stage 0 renames: preserve core.teams.name; record Opta spelling in entity_names only on confirmed claim!
                conn.execute(
                    """INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source)
                       VALUES ('team', %s, %s, %s, 'official', 'opta') ON CONFLICT DO NOTHING""",
                    (prop.vega_tid, cname, team_name_key(cname)),
                )
            else:
                if claim.reason == "already_claimed_same_entity" and claim.entity_id == prop.vega_tid:
                    linked[opta_tid] = prop.vega_tid
                    stats["already_linked"] += 1
                else:
                    stats["ambiguous"] += 1
        if stage0_done:
            remaining = [t for t in remaining if t not in stage0_done]

    # Phase A (PN-42): Iterative schedule-corroborated pass FIRST in descending vote order.
    # Amateur cup clubs (0 schedule votes) can NEVER hijack D1-D3 clubs with corroborated matches.
    for _pass in range(3):
        scored_links: list[tuple[int, bool, int, int, str, int]] = []
        for opta_tid in remaining:
            tr = traits[opta_tid]
            votes = _schedule_votes(
                opta_tid, tr["is_nat"],
                is_youth=tr["is_youth"], womens_only=tr["womens_only"], non_euro_comp=tr["non_euro_comp"],
            )
            if not votes:
                continue
            top_votes = votes.most_common(2)
            best_tid, best_cnt = top_votes[0]
            second_cnt = top_votes[1][1] if len(top_votes) > 1 else 0
            if best_cnt <= second_cnt:
                continue
            if best_cnt < 2:
                cands = _name_candidates(
                    tr["name"], tr["country"], tr["is_nat"],
                    is_youth=tr["is_youth"], womens_only=tr["womens_only"], non_euro_comp=tr["non_euro_comp"],
                )
                if best_tid not in cands:
                    continue
            scored_links.append((-best_cnt, tr["cup_only"], tr["min_tier"], -tr["n_matches"], opta_tid, best_tid))
        if not scored_links:
            break
        scored_links.sort()
        linked_this_pass: set[str] = set()
        for _neg_cnt, _cup, _tier, _neg_m, opta_tid, best_tid in scored_links:
            if best_tid in used_vega_ids or _schedule_contradiction(opta_tid, best_tid):
                continue
            _commit_team_link(opta_tid, best_tid, traits[opta_tid]["name"], allow_rename=True)
            linked_this_pass.add(opta_tid)
        if not linked_this_pass:
            break
        remaining = [t for t in remaining if t not in linked_this_pass]

    # Phase B (PN-42): Priority name / tier resolution for remaining unlinked teams (league/high-tier before cup-only).
    remaining.sort(key=lambda tid: (traits[tid]["cup_only"], traits[tid]["min_tier"], -traits[tid]["n_matches"], tid))
    for opta_tid in remaining:
        tr = traits[opta_tid]
        canonical_name = tr["name"]
        comps = tr["comps"]
        country = tr["country"]
        is_nat = tr["is_nat"]
        is_youth = tr["is_youth"]
        is_top10_youth = tr["is_top10_youth"]
        womens_only = tr["womens_only"]
        non_euro_comp = tr["non_euro_comp"]
        cup_only = tr["cup_only"]

        votes = _schedule_votes(
            opta_tid, is_nat,
            is_youth=is_youth, womens_only=womens_only, non_euro_comp=non_euro_comp,
        )
        low_div_or_cup = cup_only or tr["min_tier"] > 3
        cands = _name_candidates(
            canonical_name, country, is_nat,
            is_youth=is_youth, womens_only=womens_only, non_euro_comp=non_euro_comp,
        )
        # PN-42 anti-hijack guard (per-candidate!): a cup_only or D4+ club with 0 schedule votes for `tid`
        # can NEVER match a tier <= 3 club `tid` by name alone, even if it has votes for some other team.
        if low_div_or_cup:
            cands = {tid for tid in cands if not (tid in tier3_team_ids and votes.get(tid, 0) == 0)}

        chosen = None
        if votes:
            top_votes = votes.most_common(2)
            best_tid, best_cnt = top_votes[0]
            second_cnt = top_votes[1][1] if len(top_votes) > 1 else 0
            if best_cnt > second_cnt and (best_cnt >= 2 or best_tid in cands):
                chosen = best_tid
        if chosen is None and len(cands) == 1:
            chosen = next(iter(cands))
        if chosen is None and (len(cands) > 1 or len(votes) > 1):
            all_cands_set = cands | set(votes.keys())
            active_tier3 = [cid for cid in all_cands_set if cid in pitch_bound and cid in tier3_team_ids]
            if len(active_tier3) == 1 and not (low_div_or_cup and votes.get(active_tier3[0], 0) == 0):
                chosen = active_tier3[0]

        if chosen is not None and _schedule_contradiction(opta_tid, chosen):
            stats["ambiguous"] += 1
            if not dry_run:
                record_review(conn, "team", "opta", opta_tid, canonical_name, [chosen],
                              "AMBIGUOUS_TEAM_CANDIDATES", context="schedule conflict")
            continue
        if chosen is not None:
            allow_rename = not (low_div_or_cup and votes.get(chosen, 0) == 0 and chosen in pitch_bound)
            _commit_team_link(opta_tid, chosen, canonical_name, allow_rename=allow_rename)
        elif len(cands) > 1 or len(votes) > 1:
            all_cands = sorted(cands | set(votes.keys()))
            ctx = f"comps={','.join(sorted(comps))}; country={country or '?'}"
            if cup_only and not is_top10_youth and not (set(all_cands) & tier3_team_ids):
                stats["ignored"] += 1
                if not dry_run:
                    _record_ignored(
                        conn, "team", "opta", opta_tid, canonical_name, all_cands,
                        "DOMESTIC_CUP_LOWER_DIV_IGNORED", context=ctx,
                    )
            else:
                stats["ambiguous"] += 1
                if not dry_run:
                    record_review(
                        conn, "team", "opta", opta_tid, canonical_name, all_cands,
                        "AMBIGUOUS_TEAM_CANDIDATES", context=ctx,
                    )
        else:
            if cup_only and not is_top10_youth and not womens_only:
                stats["ignored"] += 1
                if not dry_run:
                    ctx = f"comps={','.join(sorted(comps))}; country={country or '?'}"
                    _record_ignored(
                        conn, "team", "opta", opta_tid, canonical_name, [],
                        "DOMESTIC_CUP_LOWER_DIV_IGNORED", context=ctx,
                    )
            else:
                stats["auto_created"] += 1
                if not dry_run:
                    ensure_country(conn, country, country_cache)
                    new_tid = conn.execute(
                        "INSERT INTO core.teams(name, country_code, is_national) VALUES (%s, %s, %s) RETURNING id",
                        (canonical_name, country, bool(is_nat) if is_nat is not None else False),
                    ).fetchone()[0]
                    conn.execute(
                        """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                           VALUES ('team', 'opta', %s, %s, true) ON CONFLICT DO NOTHING""",
                        (opta_tid, new_tid),
                    )
                    linked[opta_tid] = new_tid
                    used_vega_ids.add(new_tid)
                    vega_teams[new_tid] = {
                        "name": canonical_name, "country": country,
                        "is_national": bool(is_nat) if is_nat is not None else False,
                        "all_names": {canonical_name},
                    }

    return {**held_back, **linked}, stats


def _fixture_identity(conn, kind, source_id, name, cache, lat=None, lon=None):
    """Only real Opta keys can disambiguate a name. Old generated name aliases cannot."""
    from .reep import load_retired_native_keys

    if not source_id and not name:
        return None
    key = source_id or f"name:{normalize(name)}"
    independent = not key.startswith("name:")
    if independent and key in cache:
        return cache[key]
    found = conn.execute(
        """SELECT entity_id, is_current FROM core.provider_ids
           WHERE entity_type=%s AND provider='opta' AND provider_key=%s""", (kind, key)
    ).fetchone()
    if found:
        if not found[1] and ("opta", key) in load_retired_native_keys(conn, kind):
            cache[key] = None
            return None
        if independent:
            cache[key] = found[0]
            return found[0]
    if not name or not name.strip():
        return None

    if kind == "venue":
        # Compare the same precision as the stored coordinates. Partial locations
        # can contradict a unique name, but cannot distinguish two namesakes.
        rows = conn.execute(
            """SELECT id, latitude=%s::real, longitude=%s::real
               FROM core.venues WHERE lower(name)=lower(%s)""", (lat, lon, name)
        ).fetchall()
        if len(rows) > 1:
            candidates = [ident for ident, same_lat, same_lon in rows if same_lat and same_lon]
        else:
            candidates = [ident for ident, same_lat, same_lon in rows if same_lat is not False and same_lon is not False]
    else:
        rows = conn.execute("SELECT id FROM core.referees WHERE lower(name)=lower(%s) LIMIT 2", (name,)).fetchall()
        candidates = [row[0] for row in rows]
    if rows:
        if len(candidates) != 1:
            return None
        ident = candidates[0]
    elif found:
        return None
    elif kind == "venue":
        ident = conn.execute(
            "INSERT INTO core.venues(name, latitude, longitude) VALUES (%s, %s, %s) RETURNING id", (name, lat, lon)
        ).fetchone()[0]
    else:
        ident = conn.execute("INSERT INTO core.referees(name) VALUES (%s) RETURNING id", (name,)).fetchone()[0]

    if independent:
        claimed = conn.execute(
            """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
               VALUES (%s,'opta',%s,%s,true) ON CONFLICT DO NOTHING RETURNING entity_id""",
            (kind, key, ident),
        ).fetchone()
        if not claimed:  # an existing key on this entity, or this key on another
            return None
        cache[key] = ident
    if kind == "venue" and rows and lat is not None and lon is not None:
        conn.execute(
            """UPDATE core.venues SET latitude=coalesce(latitude,%s), longitude=coalesce(longitude,%s), updated_at=now()
               WHERE id=%s AND (latitude IS NULL OR longitude IS NULL)""", (lat, lon, ident)
        )
    return ident


def _resolve_venue(conn, venue_id: str | None, venue_name: str | None, lat: float | None, lon: float | None, cache: dict[str, int | None]) -> int | None:
    return _fixture_identity(conn, "venue", venue_id, venue_name, cache, lat, lon)


def _resolve_referee(conn, ref_id: str | None, ref_name: str | None, cache: dict[str, int | None]) -> int | None:
    return _fixture_identity(conn, "referee", ref_id, ref_name, cache)


_RECOGNIZED_UNPLAYED_RAW_STATUSES = frozenset({
    "", "fixture", "scheduled", "not_started", "not started", "upcoming", "pre-match", "prematch", "tbd", "postponed",
})


def _map_status(raw: str | None) -> str:
    s = (raw or "").strip().lower()
    if s in ("played", "finished", "ft", "full time", "aet", "pen"):
        return "finished"
    if s in ("playing", "live", "in play", "in_play", "ht"):
        return "in_play"
    if s in ("postponed",):
        return "postponed"
    if s in ("cancelled", "canceled", "abandoned"):
        return "canceled"
    if s in ("suspended", "interrupted"):
        return "suspended"
    if s in ("awarded",):
        return "awarded"
    return "not_started"


def _is_recognized_unplayed_raw(raw: str | None) -> bool:
    return (raw or "").strip().lower() in _RECOGNIZED_UNPLAYED_RAW_STATUSES


_NON_REGULAR_ROUND = (
    r"play[\s-]?offs?|championship\s+group|relegation\s+group|promotion|knockout|quarter[\s-]?finals?|"
    r"semi[\s-]?finals?|finals?|1/16|1/8|1/4|1/2|round\s+of\s+\d+|group\s+[a-z0-9]|liguilla"
)
# A split-season round can describe a single played match, but cannot prove a regular calendar.
_PLAYOFF_ROUND_RE = re.compile(rf"\b({_NON_REGULAR_ROUND}|apertura|clausura|torneo)\b", re.IGNORECASE)
_SAME_DAY_KNOCKOUT_ROUND_RE = re.compile(rf"\b({_NON_REGULAR_ROUND}|leg\s*[12])\b", re.IGNORECASE)

_AET_KNOCKOUT_STAGES = frozenset({"playoff", "knockout", "final"})
_AET_SHARED_CROSS_PROVIDER_TABLES = frozenset({
    "lineups",
    "lineup_players",
    "team_match_stats",
    "player_match_stats",
    "player_match_advanced",
})
# PN-69: Confirmed duplicate-match rules where canonical c_mid's published first_z wins
# (strictly when forecasts=0 on both endpoints AND round_teams conflicts=0).
_DUPLICATE_MATCH_FIRST_Z_CANON_WINS_RULES = frozenset({
    "knockout_aet_same_day",
    "pitch_same_day_result",
    "one_match_two_sources",
})
# The rules whose loser is a date and nothing else: what was prepared for it (forecast, probable eleven, head-to-head) goes
# with it and holds nothing (docs/audits/2026-12-26/FAILURE_MODES_LEAGUE_MATCH_DOUBLES.md, LD-12).
_DATE_ONLY_RULES = frozenset({"moved_same_round", "moved_known_once"})
_PREPARED_GHOST_RULES = _DATE_ONLY_RULES | {"team_rotation_ghost"}
# PN-69: The exact 11 stat/derived tables with minor PitchAPI recalibration diffs on
# pitch_same_day_result duplicates (Liga Pro 5/5); canonical c_mid non-NULL facts win via
# coalesce(c, d) while non-coalescible tables (momentum, odds, physical, events, shots, etc.) stay guarded.
_PITCH_DUP_COALESCIBLE_TABLES = frozenset({
    "lineups",
    "lineup_players",
    "team_match_stats",
    "team_match_advanced",
    "player_match_stats",
    "player_match_advanced",
    "player_match_half_stats",
    "player_heatmaps",
    "team_heatmaps",
    "pass_network_nodes",
    "match_h2h",
})


def _is_aet_knockout_eligible(
    round_stage: str | None,
    round_name: str | None,
    comp_kind: str | None,
    comp_name: str | None,
) -> bool:
    """True when a fixture belongs to a knockout/playoff/final/cup/international context that can go to extra time (PN-67)."""
    comp_low = (comp_name or "").lower()
    if "friendly" in comp_low or "friendlies" in comp_low:
        return False
    if round_stage is not None:
        if round_stage in _AET_KNOCKOUT_STAGES:
            return True
        if round_stage in ("regular", "group"):
            return False
        # 'qualifying' rounds in cups/international/playoff brackets can go to ET
        return bool(
            comp_kind in ("cup", "international")
            or _is_domestic_cup_comp(comp_name or "")
            or _SAME_DAY_KNOCKOUT_ROUND_RE.search(round_name or "")
        )
    if round_name:
        r_low = round_name.lower()
        if "group" in r_low and not any(k in r_low for k in ("play-off", "playoff", "knockout", "final")):
            return False
        if _SAME_DAY_KNOCKOUT_ROUND_RE.search(round_name):
            return True
    return bool(comp_kind in ("cup", "international") or _is_domestic_cup_comp(comp_name or ""))


def _aet_scores_compatible(
    pa_hs: int | None,
    pa_as: int | None,
    opta_hs: int | None,
    opta_as: int | None,
    *,
    pa_hht: int | None = None,
    pa_aht: int | None = None,
    opta_hht: int | None = None,
    opta_aht: int | None = None,
    pa_h90: int | None = None,
    pa_a90: int | None = None,
    opta_h90: int | None = None,
    opta_a90: int | None = None,
    pa_het: int | None = None,
    pa_aet: int | None = None,
    opta_het: int | None = None,
    opta_aet: int | None = None,
    pa_hpen: int | None = None,
    pa_apen: int | None = None,
    opta_hpen: int | None = None,
    opta_apen: int | None = None,
) -> bool:
    """True when PitchAPI (120-min post-ET) and Opta (90-min regular-time) scores satisfy strict AET monotonicity (PN-67)."""
    if pa_hs is None or pa_as is None or opta_hs is None or opta_as is None:
        return False
    # A score that has already gone to extra time or penalties is not evidence
    # of the earlier result, even if the two lineups and the half time agree.
    if any(v is not None for v in (opta_het, opta_aet, opta_hpen, opta_apen)):
        return False
    if any((a is None) != (b is None) for a, b in (
        (opta_h90, opta_a90), (pa_h90, pa_a90), (opta_hht, opta_aht), (pa_hht, pa_aht)
    )):
        return False
    if (pa_het is not None or pa_aet is not None) and (pa_het, pa_aet) != (pa_hs, pa_as):
        return False
    if (pa_hpen is not None or pa_apen is not None) and (pa_hpen is None or pa_apen is None or pa_hpen == pa_apen):
        return False
    if pa_hpen is not None and pa_hs - pa_as != opta_hs - opta_as:
        return False
    if pa_hs < opta_hs or pa_as < opta_as or (pa_hs + pa_as) <= (opta_hs + opta_as):
        return False
    if (pa_hht is not None and opta_hht is not None and pa_hht != opta_hht) or (
        pa_aht is not None and opta_aht is not None and pa_aht != opta_aht
    ):
        return False
    if (opta_hht is not None and opta_hht > opta_hs) or (opta_aht is not None and opta_aht > opta_as):
        return False
    if (pa_hht is not None and pa_hht > opta_hs) or (pa_aht is not None and pa_aht > opta_as):
        return False
    if (pa_h90 is not None and pa_h90 != opta_hs) or (pa_a90 is not None and pa_a90 != opta_as):
        return False
    if (opta_h90 is not None and opta_h90 != opta_hs) or (opta_a90 is not None and opta_a90 != opta_as):
        return False
    return True


def _lineup_players_match_aet(
    rows_a: list[tuple[int, int, int | None, str | None]],
    rows_b: list[tuple[int, int, int | None, str | None]],
    home_tid: int,
    away_tid: int,
    *,
    ht_parity: bool = False,
) -> bool:
    """Corroborate cross-provider AET match equivalence via lineup overlap across BOTH teams (PN-67).

    Matches by exact player_id first, then by exact positive shirt_number + symmetric compatible player name
    (`_player_names_compatible(..., same_shirt=True, allow_skeleton=True)`, rejecting blank names)
    so unmerged PitchAPI/Opta player profiles (including mononyms & initials) corroborate the same match.
    Requires >= 5 matches on EACH team (>= 10 total), or >= 3 each (>= 6 total) when HT scores match.
    """
    side_counts: list[int] = []
    for tid in (home_tid, away_tid):
        a_side = [(pid, sh, name) for t, pid, sh, name in rows_a if t == tid]
        b_side = [(pid, sh, name) for t, pid, sh, name in rows_b if t == tid]
        matched = 0
        used_b: set[int] = set()
        rem_a: list[tuple[int, int | None, str | None]] = []
        b_by_pid: dict[int, int] = {}
        for idx_b, (b_pid, _b_sh, _b_name) in enumerate(b_side):
            b_by_pid.setdefault(b_pid, idx_b)
        for a_pid, a_sh, a_name in a_side:
            idx_b = b_by_pid.get(a_pid)
            if idx_b is not None and idx_b not in used_b:
                matched += 1
                used_b.add(idx_b)
            else:
                rem_a.append((a_pid, a_sh, a_name))
        for _a_pid, a_sh, a_name in rem_a:
            if not a_sh or a_sh <= 0 or not a_name:
                continue
            for idx_b, (_b_pid, b_sh, b_name) in enumerate(b_side):
                if idx_b in used_b or b_sh != a_sh or not b_name:
                    continue
                if _player_names_compatible(a_name, b_name, same_shirt=True, allow_skeleton=True):
                    matched += 1
                    used_b.add(idx_b)
                    break
        side_counts.append(matched)
    return min(side_counts) >= (3 if ht_parity else 5)


def _find_played_fact_mids(
    conn,
    sid_mid_pairs: list[tuple[int, int]],
    *,
    ignore_pre_match: bool = False,
) -> set[int]:
    """Partition-pruned (season_id, match_id) EXISTS check across ALL played-fact tables (never scans 119M match_actions!).

    When `ignore_pre_match=True` (PN-110 team-key rotation ghost detection), excludes `core.lineup_players` and
    `core.match_h2h` because the planner pre-fetches h2h (7d before kickoff) and forecast lineups (48h before kickoff)
    on unplayed ghosts.
    """
    if not sid_mid_pairs:
        return set()
    sids = [int(s) for s, _m in sid_mid_pairs]
    mids = [int(m) for _s, m in sid_mid_pairs]
    pre_match_clauses = (
        ""
        if ignore_pre_match
        else """EXISTS (SELECT 1 FROM core.lineup_players x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.match_h2h x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR """
    )
    return {
        r[0]
        for r in conn.execute(
            f"""SELECT c.mid
               FROM unnest(%s::smallint[], %s::integer[]) AS c(sid, mid)
               WHERE {pre_match_clauses}EXISTS (SELECT 1 FROM core.team_match_stats x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.team_match_advanced x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.team_heatmaps x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.pass_network_teams x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.player_match_stats x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.player_match_advanced x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.player_match_half_stats x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.player_physical_match x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.player_heatmaps x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.pass_network_nodes x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.pass_network_edges x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.match_events x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.shots x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.match_actions x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.match_momentum x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.opta_lineup_details x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.opta_player_match_extra x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.opta_player_xmetrics x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.opta_shot_aggregates x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.fbref_player_match_stats x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.fbref_shots x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.understat_match_stats x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.understat_player_match_stats x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.understat_shots x WHERE x.season_id = c.sid AND x.match_id = c.mid)
                  OR EXISTS (SELECT 1 FROM core.international_goals x WHERE x.match_id = c.mid)""",
            (sids, mids),
        )
    }


def _starters_match_both_teams(
    starters_a: set[tuple[int, int]],
    starters_b: set[tuple[int, int]],
    home_tid: int,
    away_tid: int,
) -> bool:
    """Require BOTH home AND away teams observed on BOTH matches (>= 5 starters each AND >= 80% overlap on each side)."""
    for tid in (home_tid, away_tid):
        ta = {pid for t, pid in starters_a if t == tid}
        tb = {pid for t, pid in starters_b if t == tid}
        if len(ta) < 5 or len(tb) < 5:
            return False
        if (len(ta & tb) / max(len(ta), len(tb))) < 0.80:
            return False
    return True


def _rescheduled_survivor(mid, status, home, away, pitch, opta):
    return (mid in pitch and mid in opta) or (status == "finished" and home is not None and away is not None)


def _complete_home_and_away(pairs):
    """T × (T−1) different directed meetings exhaust the schedule if no club plays itself."""
    clubs, seen = set(), set()
    for home, away in pairs:
        if home is None or away is None or home == away or (home, away) in seen:
            return False
        clubs.update((home, away))
        seen.add((home, away))
    return len(clubs) >= 6 and len(seen) == len(clubs) * (len(clubs) - 1)


def _friendly_editions(conn, editions):
    if not editions:
        return set()
    return {ed for ed, in conn.execute(
        """SELECT cs.id FROM core.competition_seasons cs JOIN core.competitions c ON c.id=cs.competition_id
           WHERE cs.id=ANY(%s) AND (
             c.name ~* 'friendl(y|ies)' OR EXISTS (
               SELECT 1 FROM core.provider_ids p WHERE p.entity_type='competition' AND p.provider='opta'
                 AND p.provider_key='Intl_Friendlies' AND p.is_current AND p.entity_id=c.id
             )
           )""", (sorted(editions),),
    )}


def _find_playoff_editions(conn, ed_ids: list[int]) -> set[int]:
    """Evaluate non-regular stage & playoff/knockout/split round guards in Python (avoids PostgreSQL POSIX regex \\b trap!)."""
    if not ed_ids:
        return set()
    out: set[int] = set()
    for ed_id, stage, rname in conn.execute(
        "SELECT competition_season_id, stage::text, name FROM core.rounds WHERE competition_season_id = ANY(%s)",
        (ed_ids,),
    ):
        if (stage is not None and stage != "regular") or _PLAYOFF_ROUND_RE.search(rname or ""):
            out.add(ed_id)
    return out


def _reschedule_metadata(conn, editions):
    playoffs = _find_playoff_editions(conn, editions)
    return {
        ed: (kind, name, ed in playoffs)
        for ed, kind, name in conn.execute(
            """SELECT cs.id, c.kind::text, c.name FROM core.competition_seasons cs
               JOIN core.competitions c ON c.id=cs.competition_id WHERE cs.id=ANY(%s)""", (editions,),
        )
    }


def _find_regular_edition_reschedules(
    ed_meta: dict[int, tuple[str | None, str | None, bool]],
    pitch_rows_by_ed: dict[int, list[tuple]],
    opta_rows_by_ed: dict[int, list[tuple]],
    linked_pitch_mids: set[int],
    linked_opta_ids: set,
) -> list[tuple]:
    """Pure data-driven Tier 5 regularity sweep for long-range unplayed reschedules (> 21d, PN-49).

    Row tuple format: (row_id, season_id, home_team_id, away_team_id, match_date, status, home_score, away_score, has_played_facts).
    Returns [(opta_id, pitch_mid, season_id, edition_id), ...].
    """
    unplayed = {"not_started", "postponed"}
    matches_out: list[tuple] = []

    for ed_id in sorted(set(pitch_rows_by_ed) & set(opta_rows_by_ed)):
        comp_kind, comp_name, has_playoff = ed_meta.get(ed_id, (None, None, True))
        if comp_kind == "cup" or _is_domestic_cup_comp(comp_name or "") or has_playoff:
            continue

        p_rows = pitch_rows_by_ed[ed_id]
        o_rows = opta_rows_by_ed[ed_id]
        if any(row[4] is None for rows in (p_rows, o_rows) for row in rows):
            continue

        unlinked_p = [r for r in p_rows if r[0] not in linked_pitch_mids]
        unlinked_o = [r for r in o_rows if r[0] not in linked_opta_ids]
        if not unlinked_p or not unlinked_o or len(unlinked_p) != len(unlinked_o):
            continue

        p_teams = {r[2] for r in p_rows} | {r[3] for r in p_rows}
        o_teams = {r[2] for r in o_rows} | {r[3] for r in o_rows}
        if p_teams != o_teams or len(p_teams) < 6:
            continue
        n_teams = len(p_teams)
        expected_pairs = n_teams * (n_teams - 1)

        p_pair_counts = Counter((r[2], r[3]) for r in p_rows if r[2] != r[3])
        o_pair_counts = Counter((r[2], r[3]) for r in o_rows if r[2] != r[3])
        if len(p_pair_counts) != expected_pairs or len(o_pair_counts) != expected_pairs:
            continue
        k_vals = set(p_pair_counts.values()) | set(o_pair_counts.values())
        if len(k_vals) != 1:
            continue
        k = next(iter(k_vals))
        if k not in (1, 2):
            continue
        if len(p_rows) != expected_pairs * k or len(o_rows) != expected_pairs * k:
            continue

        # All-or-nothing 1-to-1 pairing of unlinked unplayed fixtures (must empty BOTH providers' unlinked sets!)
        up_by_pair: dict[tuple[int, int], list[tuple]] = defaultdict(list)
        uo_by_pair: dict[tuple[int, int], list[tuple]] = defaultdict(list)
        for r in unlinked_p:
            up_by_pair[(r[2], r[3])].append(r)
        for r in unlinked_o:
            uo_by_pair[(r[2], r[3])].append(r)

        if set(up_by_pair) != set(uo_by_pair):
            continue

        ed_pairs: list[tuple] = []
        valid_ed = True
        for pair_key in sorted(up_by_pair):
            plist = up_by_pair[pair_key]
            olist = uo_by_pair[pair_key]
            if len(plist) != 1 or len(olist) != 1:
                valid_ed = False
                break
            pr, orow = plist[0], olist[0]
            if any(row[5] not in unplayed or row[6] is not None or row[7] is not None or row[8] for row in (pr, orow)):
                valid_ed = False
                break
            ed_pairs.append((orow[0], pr[0], pr[1], ed_id))

        if valid_ed:
            matches_out.extend(ed_pairs)

    return matches_out


@dataclass
class FixtureCoverage:
    """Evidence for a whole import, independent of changes made by each chunk."""
    current_matches: int = 0
    confirmed_unchanged: bool = False


def reconcile_matches(
    conn,
    fixtures: list[dict],
    comp_map: dict[str, int],
    team_map: dict[str, int],
    season_cache: set[int],
    *,
    coverage: FixtureCoverage | None = None,
) -> tuple[dict[str, tuple[int, int]], dict]:
    """Reconcile eligible Opta fixtures into core.matches using shared slot locks, tiered windows, and Tier 5 regularity sweep (PN-43/PN-48/PN-49)."""
    from .native_identity import native_holds
    from .replaced_ties import replaced

    # Preload merged team redirects (PN-43)
    team_merged = dict(
        conn.execute("SELECT id, merged_into FROM core.teams WHERE merged_into IS NOT NULL").fetchall()
    )

    def _canon_team(tid: int | None) -> int | None:
        seen = set()
        while tid is not None and tid in team_merged and tid not in seen:
            seen.add(tid)
            tid = team_merged[tid]
        return tid

    # Preload competition_seasons, UEFA club competitions (for summer qualifying isolation, GH #379), & venues/referees
    editions: dict[tuple[int, int], int] = {}
    ed_comp_id: dict[int, int] = {}
    for eid, cid, sid in conn.execute("SELECT id, competition_id, season_id FROM core.competition_seasons"):
        editions[(cid, sid)] = eid
        ed_comp_id[eid] = cid
    uefa_comp_ids: set[int] = {
        int(r[0])
        for r in conn.execute(
            """SELECT DISTINCT entity_id
               FROM core.provider_ids
               WHERE entity_type = 'competition'
                 AND (
                   (provider = 'pitchapi' AND provider_key IN ('l_0bfbkO', 'l_38d9HA', 'l_2WZ2tt'))
                   OR (provider = 'opta' AND provider_key IN ('UCL', 'UEL', 'Conference_League'))
                 )"""
        ).fetchall()
    }
    qual_round_cache: dict[int, int] = {}

    def _is_uefa_summer_qualifying(edition_id: int | None, match_sid: int | None, match_day: date | None) -> bool:
        return bool(
            edition_id is not None
            and match_sid is not None
            and match_sid >= 2021
            and match_day is not None
            and ed_comp_id.get(edition_id) in uefa_comp_ids
            and date(match_sid, 6, 1) <= match_day < date(match_sid, 9, 5)
        )

    def _qualifying_round_id(edition_id: int) -> int:
        cached = qual_round_cache.get(edition_id)
        if cached is not None:
            return cached
        existing = conn.execute(
            "SELECT id FROM core.rounds WHERE competition_season_id = %s AND name = 'Qualifying' AND stage = 'qualifying'",
            (edition_id,),
        ).fetchone()
        if existing:
            qual_round_cache[edition_id] = int(existing[0])
            return int(existing[0])
        rid_q = conn.execute(
            """INSERT INTO core.rounds(competition_season_id, name, seq, stage)
               VALUES (%s, 'Qualifying', 0, 'qualifying')
               ON CONFLICT (competition_season_id, name) DO UPDATE
               SET stage = 'qualifying', updated_at = now()
               WHERE core.rounds.stage IS DISTINCT FROM 'qualifying'
               RETURNING id""",
            (edition_id,),
        ).fetchone()
        if rid_q is None:
            rid_q = conn.execute(
                "SELECT id FROM core.rounds WHERE competition_season_id = %s AND name = 'Qualifying'",
                (edition_id,),
            ).fetchone()
        qual_round_cache[edition_id] = int(rid_q[0])
        return int(rid_q[0])
    venue_cache: dict[str, int | None] = dict(
        conn.execute(
            "SELECT provider_key, entity_id FROM core.provider_ids WHERE entity_type='venue' AND provider='opta' AND is_current"
        ).fetchall()
    )
    ref_cache: dict[str, int | None] = dict(
        conn.execute(
            "SELECT provider_key, entity_id FROM core.provider_ids WHERE entity_type='referee' AND provider='opta' AND is_current"
        ).fetchall()
    )

    stats = {"matched_existing": 0, "created": 0, "skipped_quarantined_team": 0, "quarantined_match": 0, "updated": 0, "sprint_not_open": 0}
    seen_opta_mids: set[str] = set()
    # A league's Sprint Season is a competition of its own (seasons.SPRINTS): its matches never open the league's next season.
    keys = [key for league, sprint in SPRINTS.items() for key in (league, sprint.key)]
    held = dict(conn.execute(
        "SELECT provider_key, entity_id FROM core.provider_ids WHERE entity_type='competition' AND provider='pitchapi' AND provider_key = ANY(%s)", (keys,)
    ).fetchall())
    sprints = {held[league]: (sprint, held.get(sprint.key)) for league, sprint in SPRINTS.items() if league in held}
    unplayed_statuses = {"not_started", "postponed"}

    # A match that has its key keeps it whatever is asked about its clubs: their sides are then those of our row (PN-201).
    unsided = {fx["match_id"] for fx in fixtures if comp_map.get(fx["competition"])
               and not (_canon_team(team_map.get(fx["home_team_id"])) and _canon_team(team_map.get(fx["away_team_id"])))}
    known_sides = {
        key: (_canon_team(home), _canon_team(away), pitch)
        for key, home, away, pitch in conn.execute(
            """SELECT p.provider_key, m.home_team_id, m.away_team_id,
                      EXISTS (SELECT 1 FROM core.provider_ids x WHERE x.entity_type = 'match' AND x.entity_id = m.id
                              AND x.provider = 'pitchapi' AND x.is_current)
               FROM core.provider_ids p JOIN core.matches m ON m.id = p.entity_id
               WHERE p.entity_type = 'match' AND p.provider = 'opta' AND p.is_current AND p.provider_key = ANY(%s)""",
            (sorted(unsided),),
        )
    } if unsided else {}

    def _sides(key, home, away):
        """The two clubs of a fixture, those not known taken from our row of it. A row PitchAPI has too can be the other way
        round: only a club that is known says so."""
        if (home and away) or key not in known_sides:
            return home, away
        ours, theirs, pitch = known_sides[key]
        if (home == ours or away == theirs) if home or away else not pitch:
            return ours, theirs
        if home == theirs or away == ours:
            return (theirs, ours) if home or away else (home, away)
        return home, away

    # Prepare deduplicated eligible fixtures first so we can acquire shared edition locks in deterministic order!
    prepared: list[dict] = []
    slot_keys: set[int] = set()
    for fx in fixtures:
        opta_mid = fx["match_id"]
        if opta_mid in seen_opta_mids:
            continue
        seen_opta_mids.add(opta_mid)
        status = _map_status(fx["match_status"])
        score = fx["home_score"], fx["away_score"]
        if (status == "awarded" and None in score) or (status == "finished" and score.count(None) == 1):
            # A result must arrive as a pair. Mixing the old and new sides can
            # reverse the winner and leave a different score after extra time.
            stats["quarantined_match"] += 1
            continue
        sid = fx["season_id"]
        comp_id = comp_map.get(fx["competition"])
        if comp_id in sprints:
            sprint, own = sprints[comp_id]
            if fx["match_date"] is not None and sprint.first <= fx["match_date"] < sprint.until:
                if own is None:
                    stats["sprint_not_open"] += 1
                    continue
                comp_id = own
        htid, atid = _sides(opta_mid, _canon_team(team_map.get(fx["home_team_id"])), _canon_team(team_map.get(fx["away_team_id"])))
        if not comp_id or not htid or not atid:
            stats["skipped_quarantined_team"] += 1
            continue
        if htid == atid:
            record_review(
                conn, "match", "opta", opta_mid, f"{fx['home_team']} vs {fx['away_team']}",
                [htid], "SELF_MATCH", context=f"date={fx['match_date']} comp={fx['competition']}"
            )
            stats["quarantined_match"] += 1
            continue
        ensure_season(conn, sid, season_cache)
        ed_key = (comp_id, sid)
        if ed_key not in editions:
            ed_id = conn.execute(
                """INSERT INTO core.competition_seasons(competition_id, season_id, native_label)
                   VALUES (%s, %s, %s)
                   ON CONFLICT (competition_id, season_id) DO UPDATE SET native_label = coalesce(core.competition_seasons.native_label, EXCLUDED.native_label)
                   RETURNING id""",
                (comp_id, sid, fx["season_raw"] or f"{sid}/{sid + 1}"),
            ).fetchone()[0]
            editions[ed_key] = ed_id
            ed_comp_id[ed_id] = comp_id
        ed_id = editions[ed_key]
        slot_keys.add(ed_id)
        prepared.append({
            "fx": fx,
            "opta_mid": opta_mid,
            "sid": sid,
            "ed_id": ed_id,
            "htid": htid,
            "atid": atid,
            "status": status,
            "mday": fx["match_date"],
            "hs": fx["home_score"],
            "as_": fx["away_score"],
            "hs_ht": fx["home_score_ht"],
            "as_ht": fx["away_score_ht"],
            "att": fx["attendance"],
            "vid": _resolve_venue(conn, fx.get("venue_id"), fx.get("venue_name"), fx.get("venue_latitude"), fx.get("venue_longitude"), venue_cache),
            "rid": _resolve_referee(conn, fx.get("referee_id"), fx.get("referee_name"), ref_cache),
        })

    # A discarded draw is not a candidate for another day's match, even if the clubs agree.
    never_played = replaced(prepared)
    if never_played:
        prepared = [item for item in prepared if item["opta_mid"] not in never_played]

    # PN-48 + R2-P1-2: Acquire bounded, sorted EDITION-level advisory locks covering BOTH incoming editions AND
    # existing editions of already-linked Opta match keys (so cross-edition updates cannot race PitchAPI finishing!).
    incoming_omids = sorted({str(p["opta_mid"]) for p in prepared if p.get("opta_mid")})
    existing_eds_to_lock: set[int] = set(slot_keys)
    if incoming_omids:
        for (ex_ed,) in conn.execute(
            """SELECT DISTINCT m.competition_season_id
               FROM core.provider_ids p
               JOIN core.matches m ON m.id = p.entity_id
               WHERE p.entity_type = 'match' AND p.provider = 'opta'
                 AND p.provider_key = ANY(%s)
                 AND m.competition_season_id IS NOT NULL""",
            (incoming_omids,),
        ).fetchall():
            existing_eds_to_lock.add(int(ex_ed))
    for ed_id in sorted(existing_eds_to_lock):
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{ed_id}",))

    # Preload ALL Opta-linked matches (current AND historical is_current=false aliases so demoted keys never recreate duplicates!)
    linked: dict[str, tuple[int, int]] = {}
    alias_opta_keys: set[str] = set()
    existing_rows: dict[int, tuple] = {}
    opta_keys_by_ed: dict[int, dict[str, tuple]] = defaultdict(dict)
    for (
        pkey, is_cur, mid, sid, status, mday, hs, as_, hs_ht, as_ht, vid, rid, att, src, ed_id, htid, atid, fin_at,
        round_id, h90, a90, het, aet, hpen, apen
    ) in conn.execute(
        """SELECT p.provider_key, p.is_current, m.id, m.season_id, m.status::text, m.match_date,
                  m.home_score, m.away_score, m.home_score_ht, m.away_score_ht,
                  m.venue_id, m.referee_id, m.attendance, m.source::text, m.competition_season_id,
                  m.home_team_id, m.away_team_id, m.first_finished_at,
                  m.round_id, m.home_score_90, m.away_score_90, m.home_score_et, m.away_score_et,
                  m.home_penalty_score, m.away_penalty_score
           FROM core.provider_ids p
           JOIN core.matches m ON m.id = p.entity_id
           WHERE p.entity_type='match' AND p.provider='opta'
           ORDER BY p.is_current DESC, p.updated_at DESC"""
    ):
        if pkey not in linked:
            linked[pkey] = (mid, sid)
            if not is_cur:
                alias_opta_keys.add(pkey)
        chtid, catid = _canon_team(htid), _canon_team(atid)
        if mid not in existing_rows:
            existing_rows[mid] = (
                status, mday, hs, as_, hs_ht, as_ht, vid, rid, att, src, ed_id, sid, chtid, catid,
                round_id, h90, a90, het, aet, hpen, apen,
            )
        if is_cur and ed_id and chtid and catid and pkey not in opta_keys_by_ed[ed_id]:
            opta_keys_by_ed[ed_id][pkey] = (
                pkey, sid, chtid, catid, mday, status, hs, as_,
                any(v is not None for v in (fin_at, hs_ht, as_ht, h90, a90, het, aet, hpen, apen)),
            )
    opta_linked_mids: set[int] = {mid for pkey, (mid, _) in linked.items() if pkey not in alias_opta_keys}
    if coverage is not None:
        # Each chunk sees the same registry. Never add its size across chunks.
        coverage.current_matches = max(coverage.current_matches, len(opta_linked_mids))

    pitch_mids: set[int] = {
        r[0]
        for r in conn.execute(
            "SELECT entity_id FROM core.provider_ids WHERE entity_type='match' AND provider='pitchapi' AND is_current"
        )
    }

    # Governed half-time scores (core.match_score_selections, 186): never overwrite selected arbitration cells.
    governed_ht_mids: set[int] = {
        r[0]
        for r in conn.execute("SELECT match_id FROM core.match_score_selections WHERE score_phase = 'half_time'")
    }

    # Preload all Agonetic matches (season >= 2021) for O(1) schedule lookup & Tier 5 regularity sweep
    # A dated ruling owns the result even when a file still has the on-field
    # score. Do not feed these meetings to the fuzzy date / reversed-side passes.
    reviewed = ReviewedMeetings(conn)
    by_teams: dict[tuple[int, int], list[tuple[int, int, int, date | None, int | None, int | None, str]]] = defaultdict(list)
    pitch_rows_by_ed: dict[int, list[tuple]] = defaultdict(list)
    for (
        mid, sid, htid, atid, mday, hs, as_, status, hs_ht, as_ht, vid, rid, att, src, ed_id, fin_at,
        round_id, h90, a90, het, aet, hpen, apen
    ) in conn.execute(
        """SELECT id, season_id, home_team_id, away_team_id, match_date, home_score, away_score,
                  status::text, home_score_ht, away_score_ht, venue_id, referee_id, attendance,
                  source::text, competition_season_id, first_finished_at,
                  round_id, home_score_90, away_score_90, home_score_et, away_score_et,
                  home_penalty_score, away_penalty_score
           FROM core.matches WHERE season_id >= 2021"""
    ):
        chtid, catid = _canon_team(htid), _canon_team(atid)
        if mid not in reviewed.ids and chtid and catid:
            by_teams[(chtid, catid)].append((mid, sid, ed_id, mday, hs, as_, status))
            if mid in pitch_mids and ed_id:
                pitch_rows_by_ed[ed_id].append((
                    mid, sid, chtid, catid, mday, status, hs, as_,
                    any(v is not None for v in (fin_at, hs_ht, as_ht, h90, a90, het, aet, hpen, apen)),
                ))
        if mid not in existing_rows:
            existing_rows[mid] = (
                status, mday, hs, as_, hs_ht, as_ht, vid, rid, att, src, ed_id, sid, chtid, catid,
                round_id, h90, a90, het, aet, hpen, apen,
            )

    new_links: list[tuple[str, int]] = []
    updates: dict[int, tuple] = {}
    inserts: list[tuple] = []
    insert_opta_keys: list[tuple[str, int, int, int, int, date | None, int | None, int | None, str]] = []
    bound_opta_collision_cands: list[tuple[str, int, int, int, int, date, int | None, int | None, str]] = []
    coverage_pairs: set[tuple[int, int]] = set()
    prov_mids: set[int] = set()
    team_seasons_pairs: set[tuple[int, int]] = set()
    dirty_matches: set[int] = set()
    dirty_editions: set[int] = set()
    dirty_team_editions: set[tuple[int, int]] = set()
    metadata_teams: set[tuple[int, int]] = set()

    def _scores_ok(hs, as_, em_hs, em_as) -> bool:
        return (
            (hs is None or em_hs is None or hs == em_hs)
            and (as_ is None or em_as is None or as_ == em_as)
        )

    quarantined_opta_mids: set[str] = set()
    prepared_by_key = {it["opta_mid"]: it for it in prepared}

    def _resolve_two_way_match_pass(proposals: dict[str, list[tuple[int, int, int]]]) -> set[int]:
        """Two-directional ambiguity check (Astra P1 #4): record ALL minimum-distance edges at BOTH ends BEFORE
        filtering left-ambiguous Opta keys so an ambiguous left fixture still blocks a contested right target!"""
        linked_vmids: set[int] = set()
        left_ambiguous: set[str] = set()
        by_vega: dict[int, list[tuple[int, str, int]]] = defaultdict(list)
        for opta_mid, cands in proposals.items():
            cands.sort(key=lambda x: (x[0], x[1]))
            min_dd = cands[0][0]
            # Record ALL minimum-distance candidates on the reverse side before quarantining left-ambiguous Opta keys!
            for dd, vmid, esid in cands:
                if dd == min_dd:
                    by_vega[vmid].append((dd, opta_mid, esid))
            if len(cands) > 1:
                left_ambiguous.add(opta_mid)
                it = prepared_by_key[opta_mid]
                fx = it["fx"]
                record_review(
                    conn, "match", "opta", opta_mid, f"{fx['home_team']} vs {fx['away_team']}",
                    [c[1] for c in cands], "AMBIGUOUS_MATCH_CANDIDATES", context=f"date={it['mday']}"
                )
                stats["quarantined_match"] += 1
                quarantined_opta_mids.add(opta_mid)

        for vmid, ops in by_vega.items():
            ops.sort(key=lambda x: (x[0], x[1]))
            distance, opta_mid, esid = ops[0]
            if opta_mid not in left_ambiguous and (len(ops) == 1 or distance < ops[1][0]):
                new_links.append((opta_mid, vmid))
                linked[opta_mid] = (vmid, esid)
                opta_linked_mids.add(vmid)
                linked_vmids.add(vmid)
                stats["matched_existing"] += 1
                continue
            # A tie or a disputed nearest candidate still blocks the farther claimants in later passes.
            for _dd, opta_mid, _esid in ops:
                if opta_mid in quarantined_opta_mids:
                    continue
                it = prepared_by_key[opta_mid]
                fx = it["fx"]
                record_review(
                    conn, "match", "opta", opta_mid, f"{fx['home_team']} vs {fx['away_team']}",
                    [vmid], "AMBIGUOUS_MATCH_CANDIDATES", context=f"date={it['mday']};tie_target={vmid}"
                )
                stats["quarantined_match"] += 1
                quarantined_opta_mids.add(opta_mid)
        return linked_vmids

    # Reserve both ends before comparing scores. A second key on the page
    # must not claim a return leg while it waits for the extra-time check.
    exact_days = {}
    reserved = set()
    for item in prepared:
        key, day = item["opta_mid"], item["mday"]
        if key in linked or not day or item["status"] != "finished":
            continue
        h, a = item["htid"], item["atid"]
        hits = [(c, reverse) for pair, reverse in (((h, a), False), ((a, h), True))
                for c in by_teams.get(pair, ())
                if c[2] == item["ed_id"] and c[3] == day and c[6] in ("finished", "awarded")]
        if hits:
            exact_days[key] = hits
    claims = Counter(c[0] for hits in exact_days.values() for c, _ in hits)
    for key in list(exact_days):
        hits = exact_days[key]
        (mid, _, _, _, home, away, state), reverse = hits[0]
        item = prepared_by_key[key]
        if (len(hits) == claims[mid] == 1 and not reverse and mid not in opta_linked_mids and state == "finished"
                and _scores_ok(item["hs"], item["as_"], home, away)):
            # Keep the existing two-way ambiguity checks for ordinary score matches.
            del exact_days[key]
            continue
        reserved.update(c[0] for c, _ in hits)

    # Pass 1 (Global Tier 1: ±2d same edition, or ±1d cross-edition with exact scores/same day) — two-directional!
    p1_proposals: dict[str, list[tuple[int, int, int]]] = {}
    for item in prepared:
        opta_mid = item["opta_mid"]
        if opta_mid in linked:
            continue
        htid, atid, sid, ed_id = item["htid"], item["atid"], item["sid"], item["ed_id"]
        mday, hs, as_, status = item["mday"], item["hs"], item["as_"], item["status"]
        sheet, conflicts = reviewed.find(ed_id, mday, htid, atid, status, hs, as_)
        if sheet is not None and not reviewed.permits(conn, "opta", opta_mid, sheet):
            # Do not turn a withheld proposal into a second fixture, or reopen a dismissed one.
            stats["quarantined_match"] += 1
            quarantined_opta_mids.add(opta_mid)
            continue
        if sheet is not None and sheet not in opta_linked_mids:
            p1_proposals[opta_mid] = [(0, sheet, sid)]
            continue
        if sheet is not None or conflicts:
            record_review(conn, "match", "opta", opta_mid, f"{item['fx']['home_team']} vs {item['fx']['away_team']}",
                          conflicts or [sheet], "MATCH_LINK_CONFLICT", context=f"reviewed result on {mday}")
            stats["quarantined_match"] += 1
            quarantined_opta_mids.add(opta_mid)
            continue
        if not mday:
            continue
        if opta_mid in exact_days:
            hits = exact_days[opta_mid]
            (mid, season, _, _, home, away, state), reverse = hits[0]
            # A reversal needs a positive neutral-venue flag and the exact reversed score.
            if (len(hits) == claims[mid] == 1 and reverse and mid not in opta_linked_mids and state == "finished"
                    and item["fx"].get("venue_neutral") is True and None not in (hs, as_)
                    and (home, away) == (as_, hs)):
                p1_proposals[opta_mid] = [(0, mid, season)]
            continue
        pool = [c for c in by_teams.get((htid, atid), ()) if c[0] not in opta_linked_mids and c[0] not in reserved]
        cands = [
            (abs((mday - em_day).days), mid, m_sid)
            for mid, m_sid, em_ed_id, em_day, em_hs, em_as, _em_st in pool
            if em_ed_id == ed_id and em_day and abs((mday - em_day).days) <= 2 and _scores_ok(hs, as_, em_hs, em_as)
        ]
        if not cands:
            cands = [
                (abs((mday - em_day).days), mid, m_sid)
                for mid, m_sid, _em_ed_id, em_day, em_hs, em_as, em_st in pool
                if m_sid == sid and em_day and abs((mday - em_day).days) <= 1
                and (
                    (hs is not None and as_ is not None and (em_hs, em_as) == (hs, as_))
                    or (em_day == mday and status in unplayed_statuses and em_st in unplayed_statuses)
                )
            ]
        if cands:
            p1_proposals[opta_mid] = cands
    _resolve_two_way_match_pass(p1_proposals)

    # Pass 2 (Tiers 2-4 on remaining unlinked fixtures) — two-directional!
    p2_proposals: dict[str, list[tuple[int, int, int]]] = {}
    for item in prepared:
        opta_mid = item["opta_mid"]
        if opta_mid in quarantined_opta_mids or opta_mid in linked or opta_mid in exact_days or not item["mday"]:
            continue
        fx = item["fx"]
        sid, ed_id, htid, atid = item["sid"], item["ed_id"], item["htid"], item["atid"]
        status, mday, hs, as_ = item["status"], item["mday"], item["hs"], item["as_"]
        pool = [c for c in by_teams.get((htid, atid), ()) if c[0] not in opta_linked_mids and c[0] not in reserved]
        candidates: list[tuple[int, int, int]] = []
        # Tier 2 (PN-43): same edition, ±14 days with exact matching non-NULL scores
        if hs is not None and as_ is not None:
            candidates = [
                (abs((mday - em_day).days), mid, m_sid)
                for mid, m_sid, em_ed_id, em_day, em_hs, em_as, _em_st in pool
                if em_ed_id == ed_id and em_day and abs((mday - em_day).days) <= 14 and (em_hs, em_as) == (hs, as_)
            ]
        # Tier 3 (PN-43): same edition, ±21 days when BOTH sides are unplayed/postponed (never attach future fixture to finished match!)
        if not candidates and status in unplayed_statuses:
            candidates = [
                (abs((mday - em_day).days), mid, m_sid)
                for mid, m_sid, em_ed_id, em_day, em_hs, em_as, em_st in pool
                if em_ed_id == ed_id and em_day and abs((mday - em_day).days) <= 21
                and em_st in unplayed_statuses and _scores_ok(hs, as_, em_hs, em_as)
            ]
        # Tier 4 (PN-43): neutral-venue swapped home/away within ±2 days with exact reversed scores
        if not candidates and fx.get("venue_neutral") is True and hs is not None and as_ is not None:
            for mid, m_sid, em_ed_id, em_day, em_hs, em_as, _em_st in by_teams.get((atid, htid), ()):
                if mid not in reserved and mid not in opta_linked_mids and em_ed_id == ed_id and em_day and abs((mday - em_day).days) <= 2 and (em_hs, em_as) == (as_, hs):
                    candidates.append((abs((mday - em_day).days), mid, m_sid))
        if candidates:
            p2_proposals[opta_mid] = candidates
    _resolve_two_way_match_pass(p2_proposals)

    # Pass 2b (PN-67): Knockout AET same-day linking — Opta stores 90-min score while PitchAPI stores 120-min post-ET score!
    aet_linked_mids: set[int] = set()
    p2b_raw_cands: list[tuple[dict, list[tuple[int, int]]]] = []
    p2b_ed_ids: set[int] = set()
    p2b_round_ids: set[int] = set()
    for item in prepared:
        opta_mid = item["opta_mid"]
        if opta_mid in quarantined_opta_mids or opta_mid in linked or not item["mday"]:
            continue
        if len(exact_days.get(opta_mid, ())) != 1 or item["hs"] is None or item["as_"] is None:
            continue
        (mid, m_sid, ed_id, _, em_hs, em_as, em_st), reverse = exact_days[opta_mid][0]
        if claims[mid] != 1 or reverse or mid in opta_linked_mids or mid not in pitch_mids or em_st != "finished":
            continue
        hs, as_ = item["hs"], item["as_"]
        ex = existing_rows[mid]
        if ex[15:19] != (hs, as_, em_hs, em_as) or not _aet_scores_compatible(
            em_hs, em_as, hs, as_,
            pa_hht=ex[4], pa_aht=ex[5], opta_hht=item["hs_ht"], opta_aht=item["as_ht"],
            pa_h90=ex[15], pa_a90=ex[16], pa_het=ex[17], pa_aet=ex[18],
            pa_hpen=ex[19], pa_apen=ex[20],
        ):
            continue
        p2b_raw_cands.append((item, [(mid, m_sid)]))
        p2b_ed_ids.add(ed_id)
        if ex[14] is not None:
            p2b_round_ids.add(ex[14])
    if p2b_raw_cands:
        p2b_comp_meta = {
            r[0]: (r[1], r[2])
            for r in conn.execute(
                """SELECT cs.id, c.kind::text, c.name
                   FROM core.competition_seasons cs
                   JOIN core.competitions c ON c.id = cs.competition_id
                   WHERE cs.id = ANY(%s)""",
                (sorted(p2b_ed_ids),),
            ).fetchall()
        }
        p2b_round_meta = (
            {
                r[0]: (r[1], r[2])
                for r in conn.execute(
                    "SELECT id, stage::text, name FROM core.rounds WHERE id = ANY(%s)",
                    (sorted(p2b_round_ids),),
                ).fetchall()
            }
            if p2b_round_ids
            else {}
        )
        p2b_proposals: dict[str, list[tuple[int, int, int]]] = {}
        for item, hits in p2b_raw_cands:
            c_kind, c_name = p2b_comp_meta.get(item["ed_id"], (None, None))
            elig: list[tuple[int, int, int]] = []
            for mid, m_sid in hits:
                ex_rid = existing_rows[mid][14]
                r_stage, r_name = p2b_round_meta.get(ex_rid, (None, None)) if ex_rid is not None else (None, None)
                if _is_aet_knockout_eligible(r_stage, r_name, c_kind, c_name):
                    elig.append((0, mid, m_sid))
            if elig:
                p2b_proposals[item["opta_mid"]] = elig
        if p2b_proposals:
            aet_linked_mids = _resolve_two_way_match_pass(p2b_proposals)

    # No safe same-day link. Keep this key out of every later pass, including insertion.
    for key, hits in exact_days.items():
        if key in linked or key in quarantined_opta_mids:
            continue
        item = prepared_by_key[key]
        record_review(conn, "match", "opta", key, f"{item['fx']['home_team']} vs {item['fx']['away_team']}",
                      sorted(c[0] for c, _ in hits), "MATCH_LINK_CONFLICT",
                      context=f"same-day fixture on {item['mday']}")
        stats["quarantined_match"] += 1
        quarantined_opta_mids.add(key)

    # Pass 3 (Tier 5, PN-49): Data-driven edition regularity sweep for long-range unplayed reschedules (> 21 days)
    tier5_linked_mids: set[int] = set()
    tier5_cand_eds = sorted({
        item["ed_id"]
        for item in prepared
        if item["opta_mid"] not in linked
        and item["opta_mid"] not in quarantined_opta_mids
        and item["status"] in unplayed_statuses
        and _is_recognized_unplayed_raw(item["fx"].get("match_status"))
        and item["ed_id"] in pitch_rows_by_ed
    })
    if tier5_cand_eds:
        # Pre-filter to structurally regular editions BEFORE querying DB fact tables!
        ed_meta = _reschedule_metadata(conn, tier5_cand_eds)

        t5_opta_by_ed: dict[int, list[tuple]] = {}
        for ed_id in tier5_cand_eds:
            merged_opta = dict(opta_keys_by_ed.get(ed_id, {}))
            for item in prepared:
                if item["ed_id"] == ed_id and item["opta_mid"] not in quarantined_opta_mids and item["opta_mid"] not in alias_opta_keys:
                    # Unknown raw status string (e.g. 'Interrupted') is treated as non-unplayed for Tier 5!
                    eff_t5_status = item["status"] if (item["status"] not in unplayed_statuses or _is_recognized_unplayed_raw(item["fx"].get("match_status"))) else "unknown"
                    merged_opta[item["opta_mid"]] = (
                        item["opta_mid"], item["sid"], item["htid"], item["atid"],
                        item["mday"], eff_t5_status, item["hs"], item["as_"],
                        bool(item["hs_ht"] is not None or item["as_ht"] is not None),
                    )
            t5_opta_by_ed[ed_id] = list(merged_opta.values())

        # First pass in-memory regularity filter (cheap!) so we only probe played facts on actually qualifying editions
        pre_pairs = _find_regular_edition_reschedules(
            ed_meta,
            {ed_id: pitch_rows_by_ed[ed_id] for ed_id in tier5_cand_eds},
            t5_opta_by_ed,
            opta_linked_mids,
            set(linked.keys()) - alias_opta_keys,
        )
        if pre_pairs:
            qual_eds = sorted({ed_id for _om, _pm, _sid, ed_id in pre_pairs})
            cand_sid_mids = [(sid, pm) for _om, pm, sid, _ed in pre_pairs]
            played_fact_mids = _find_played_fact_mids(conn, cand_sid_mids)
            t5_pitch_checked = {
                ed_id: [(*r[:8], bool(r[8] or r[0] in played_fact_mids)) for r in pitch_rows_by_ed[ed_id]]
                for ed_id in qual_eds
            }
            for opta_mid, vega_mid, existing_sid, _ed_id in _find_regular_edition_reschedules(
                ed_meta, t5_pitch_checked, {ed_id: t5_opta_by_ed[ed_id] for ed_id in qual_eds},
                opta_linked_mids, set(linked.keys()) - alias_opta_keys,
            ):
                new_links.append((opta_mid, vega_mid))
                linked[opta_mid] = (vega_mid, existing_sid)
                opta_linked_mids.add(vega_mid)
                tier5_linked_mids.add(vega_mid)
                stats["matched_existing"] += 1

    def locked_rows(mids):
        """The summary used to decide a link or change, under the same row lock as the write."""
        if not mids:
            return {}
        return {
            mid: (*row[:12], _canon_team(row[12]), _canon_team(row[13]), *row[14:])
            for mid, *row in conn.execute(
                """SELECT id, status::text, match_date, home_score, away_score, home_score_ht, away_score_ht,
                          venue_id, referee_id, attendance, source::text, competition_season_id, season_id,
                          home_team_id, away_team_id,
                          round_id, home_score_90, away_score_90, home_score_et, away_score_et,
                          home_penalty_score, away_penalty_score
                   FROM core.matches WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE""",
                (sorted(mids),),
            )
        }

    native = native_holds(conn, "match")
    # A withheld claim still counts in the reverse ambiguity check above.
    fresh = ({k for k, _ in new_links} | (prepared_by_key.keys() - linked.keys())) - quarantined_opta_mids
    on_hold = set()
    if native:
        on_hold = (fresh & native.blocked_keys) | {k for k, mid in new_links if mid in native.blocked_entities}
    elif fresh:
        # Replaying a different calendar cannot reverse an approved withdrawal.
        # Only the latest correction counts, so a later reassignment still works.
        on_hold = {key for key, in conn.execute(
            """SELECT provider_key FROM ops.identity_review
               WHERE entity_type='match' AND provider='opta' AND provider_key=ANY(%(keys)s)
                 AND status='pending' AND reason='MATCH_LINK_CONFLICT'
               UNION ALL
               SELECT provider_key FROM ops.identity_corrected_keys
               WHERE entity_type='match' AND provider='opta' AND provider_key=ANY(%(keys)s)
                 AND entity_id IS NULL""",
            {"keys": sorted(fresh)},
        )}
    if on_hold:
        stats["quarantined_match"] += len(on_hold)
        stats["matched_existing"] -= sum(k in on_hold for k, _ in new_links)
        new_links = [link for link in new_links if link[0] not in on_hold]
        quarantined_opta_mids |= on_hold
        for k in on_hold:
            linked.pop(k, None)

    # A first cross-competition link can name an edition outside the locks acquired at the start.
    # Never wait for another edition out of order. Defer a busy or corrected candidate until the next import.
    outside = {mid: existing_rows[mid][10] for _, mid in new_links if existing_rows[mid][10] not in existing_eds_to_lock}
    if outside:
        for ed_id in sorted(set(outside.values()) - {None}):
            if conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{ed_id}",)).fetchone()[0]:
                existing_eds_to_lock.add(ed_id)
        checked = locked_rows([mid for mid, ed_id in outside.items() if ed_id in existing_eds_to_lock])
        for key, mid in new_links:
            if mid in outside and checked.get(mid) != existing_rows[mid]:
                linked.pop(key)
                stats["matched_existing"] -= 1
                stats["quarantined_match"] += 1
                quarantined_opta_mids.add(key)
        new_links = [(k, mid) for k, mid in new_links if k not in quarantined_opta_mids]

    # Flush new_links FIRST with RETURNING verification (Astra P1 #9) so updates only run on confirmed bindings!
    if new_links:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                   SELECT 'match'::core.entity_type, 'opta'::core.provider, k, i, true
                   FROM unnest(%s::text[], %s::integer[]) AS t(k, i)
                   ON CONFLICT DO NOTHING
                   RETURNING provider_key, entity_id""",
                ([p[0] for p in new_links], [p[1] for p in new_links]),
            )
            confirmed_keys = {k for k, _ in cur.fetchall()}
            missed = [k for k, _ in new_links if k not in confirmed_keys]
            if missed:
                stats["matched_existing"] -= len(missed)
                actual_rows = {
                    pkey: (amid, asid, ais_cur)
                    for pkey, amid, asid, ais_cur in cur.execute(
                        """SELECT p.provider_key, m.id, m.season_id, p.is_current
                           FROM core.provider_ids p
                           JOIN core.matches m ON m.id = p.entity_id
                           WHERE p.entity_type = 'match' AND p.provider = 'opta' AND p.provider_key = ANY(%s)""",
                        (missed,),
                    ).fetchall()
                }
                need_load_mids: list[int] = []
                for k in missed:
                    if k in actual_rows:
                        amid, asid, ais_cur = actual_rows[k]
                        linked[k] = (amid, asid)
                        if not ais_cur:
                            alias_opta_keys.add(k)
                        elif amid not in existing_rows:
                            need_load_mids.append(amid)
                    else:
                        # Lost 008 partial unique race (target match already holds another current Opta key) -> quarantine!
                        bad_mid = linked.pop(k, (None, None))[0]
                        it = prepared_by_key.get(k)
                        if it:
                            fx = it["fx"]
                            record_review(
                                conn, "match", "opta", k, f"{fx['home_team']} vs {fx['away_team']}",
                                [bad_mid] if bad_mid else [], "MATCH_LINK_CONFLICT", context=f"date={it['mday']}"
                            )
                            stats["quarantined_match"] += 1
                            quarantined_opta_mids.add(k)
                existing_rows.update(locked_rows(need_load_mids))

    # Pass 4: Build updates & inserts from confirmed links (historical Opta aliases resolve only, NEVER overwrite!)
    # Preload competition/round metadata for any PitchAPI-backed finished match with a potential AET score gap so
    # subsequent daily Opta sync replays NEVER clobber PitchAPI post-ET scores back to Opta's 90-min score (PN-67)!
    aet_replay_eds: set[int] = set()
    aet_replay_rids: set[int] = set()
    for item in prepared:
        opta_mid = item["opta_mid"]
        if opta_mid in quarantined_opta_mids or opta_mid in alias_opta_keys or opta_mid not in linked:
            continue
        vmid = linked[opta_mid][0]
        if vmid not in pitch_mids or vmid in aet_linked_mids or item["status"] != "finished":
            continue
        cur_r = existing_rows.get(vmid)
        if not cur_r or cur_r[0] != "finished" or cur_r[2] is None or cur_r[3] is None or item["hs"] is None or item["as_"] is None:
            continue
        rev = (cur_r[12] == item["atid"] and cur_r[13] == item["htid"])
        e_hs, e_as = (item["as_"], item["hs"]) if rev else (item["hs"], item["as_"])
        if cur_r[2] >= e_hs and cur_r[3] >= e_as and (cur_r[2] + cur_r[3]) > (e_hs + e_as):
            if cur_r[10] is not None:
                aet_replay_eds.add(cur_r[10])
            if cur_r[14] is not None:
                aet_replay_rids.add(cur_r[14])
    aet_replay_comp_meta = (
        {
            r[0]: (r[1], r[2])
            for r in conn.execute(
                """SELECT cs.id, c.kind::text, c.name
                   FROM core.competition_seasons cs
                   JOIN core.competitions c ON c.id = cs.competition_id
                   WHERE cs.id = ANY(%s)""",
                (sorted(aet_replay_eds),),
            ).fetchall()
        }
        if aet_replay_eds
        else {}
    )
    aet_replay_round_meta = (
        {
            r[0]: (r[1], r[2])
            for r in conn.execute(
                "SELECT id, stage::text, name FROM core.rounds WHERE id = ANY(%s)",
                (sorted(aet_replay_rids),),
            ).fetchall()
        }
        if aet_replay_rids
        else {}
    )

    rescheduled_watch_updates: list[tuple[date, int]] = []

    # A verified match may come back with either its 90-minute or its full score.
    # Inferred results must still yield to a corrected file (PN-153).
    from . import reviewed_results
    result_keys = reviewed_results.reports().keys() & linked.keys()
    confirmed_results = reviewed_results.applied(conn, [linked[key][0] for key in result_keys])

    def summary_metadata(mid, row, preserve_source):
        coverage_pairs.add((row[11], mid))
        if not preserve_source:
            prov_mids.add(mid)
        team_seasons_pairs.update((team, row[10]) for team in row[12:14])

    for item in prepared:
        opta_mid = item["opta_mid"]
        if opta_mid in quarantined_opta_mids or opta_mid in alias_opta_keys:
            continue
        sid, ed_id, htid, atid = item["sid"], item["ed_id"], item["htid"], item["atid"]
        status, mday, hs, as_, hs_ht, as_ht, att, vid, rid = (
            item["status"], item["mday"], item["hs"], item["as_"],
            item["hs_ht"], item["as_ht"], item["att"], item["vid"], item["rid"],
        )
        vega_mid = linked[opta_mid][0] if opta_mid in linked else None

        if vega_mid in reviewed.ids:
            # Keep the link for detail imports without republishing the old calendar.
            continue
        if vega_mid is not None:
            cur = existing_rows[vega_mid]
            # Normalize score orientation whenever the canonical match stores home/away reversed (neutral venue!)
            reversed_orient = (cur[12] == atid and cur[13] == htid)
            if not reversed_orient and cur[12:14] != (htid, atid):
                fx = item["fx"]
                record_review(conn, "match", "opta", opta_mid, f"{fx['home_team']} vs {fx['away_team']}",
                              [vega_mid], "MATCH_LINK_CONFLICT", context=f"clubs changed on {mday}")
                stats["quarantined_match"] += 1
                linked.pop(opta_mid)
                continue
            eff_hs, eff_as = (as_, hs) if reversed_orient else (hs, as_)
            eff_hs_ht, eff_as_ht = (as_ht, hs_ht) if reversed_orient else (hs_ht, as_ht)
            if vega_mid in governed_ht_mids:
                eff_hs_ht, eff_as_ht = cur[4], cur[5]
            new_day = mday or cur[1]
            # PN-81 / OP-04 + P0-6:
            # 1. Monotonic lifecycle guard: a stale Opta Fixture/in_play snapshot MUST NEVER rewind
            #    an already-finished (or in_play) match back to an earlier status, nor steal source/provenance!
            # 2. Never claim summary authority on unplayed/in_play PitchAPI-linked matches; Opta takes
            #    historical summary authority ONLY once the match is finished (or Opta-only).
            # Keep the link for detail imports, but a preliminary report has no authority
            # over the actual venue, attendance, referee or final result.
            if cur[0] in ("finished", "awarded") and status in ("not_started", "postponed", "suspended", "in_play"):
                continue
            is_lifecycle_rewind = cur[0] == "in_play" and status in ("not_started", "postponed", "suspended")
            eff_status = cur[0] if is_lifecycle_rewind else status
            preserve_source = is_lifecycle_rewind or (
                vega_mid in pitch_mids
                and eff_status in ("not_started", "postponed", "suspended", "in_play")
                and cur[0] in ("not_started", "postponed", "suspended", "in_play")
            )
            eff_source = cur[9] if preserve_source else "opta"
            if is_lifecycle_rewind:
                eff_hs, eff_as = cur[2], cur[3]
                eff_hs_ht, eff_as_ht = cur[4], cur[5]
                new_day = cur[1] or mday
            # PN-67: Preserve PitchAPI 120-min post-ET score and fill home_score_90/away_score_90 when Opta carries 90-min score!
            preserve_aet_score = False
            cur_rid, cur_h90, cur_a90, cur_het, cur_aet, cur_hpen, cur_apen = cur[14:21]
            if (
                not is_lifecycle_rewind
                and vega_mid in pitch_mids
                and eff_status == "finished"
                and cur[0] == "finished"
                and _aet_scores_compatible(
                    cur[2], cur[3], eff_hs, eff_as,
                    pa_hht=cur[4], pa_aht=cur[5], opta_hht=eff_hs_ht, opta_aht=eff_as_ht,
                    pa_h90=cur_h90, pa_a90=cur_a90, pa_het=cur_het, pa_aet=cur_aet,
                    pa_hpen=cur_hpen, pa_apen=cur_apen,
                )
            ):
                if (
                    vega_mid in aet_linked_mids
                    or (cur_h90 == eff_hs and cur_a90 == eff_as)
                    or cur_het is not None or cur_aet is not None
                    or cur_hpen is not None or cur_apen is not None
                ):
                    preserve_aet_score = True
                elif cur[9] == "pitchapi":
                    # A second provider may have supplied only a blank calendar.
                    # A later correction to Opta's own total is not an earlier
                    # phase just because both providers now have a match key.
                    rm_r = aet_replay_round_meta.get(cur_rid, (None, None)) if cur_rid is not None else (None, None)
                    cm_r = aet_replay_comp_meta.get(cur[10], (None, None))
                    if _is_aet_knockout_eligible(rm_r[0], rm_r[1], cm_r[0], cm_r[1]):
                        preserve_aet_score = True
            # Scores deduced from Opta's own goals and kicks (PN-153, PN-196) stand as long as the file gives the same
            # 90-minute score. A new one, or a decision that replaces the result, leaves nothing of them.
            corrected = False
            if not is_lifecycle_rewind and any(v is not None for v in cur[15:21]):
                if eff_status == "awarded":
                    corrected = True
                elif cur[0] == eff_status == "finished" and None not in (eff_hs, eff_as):
                    if (vega_mid not in pitch_mids and None not in (cur_h90, cur_a90)
                            and (None not in (cur_het, cur_aet) or None not in (cur_hpen, cur_apen))):
                        preserve_aet_score = (cur_h90, cur_a90) == (eff_hs, eff_as) or (
                            vega_mid in confirmed_results and opta_mid in result_keys and new_day == cur[1]
                            and ed_id == cur[10] and cur[2:4] == (eff_hs, eff_as))
                        corrected = not preserve_aet_score
                    elif not preserve_aet_score and (eff_hs, eff_as) != cur[2:4]:
                        # The strict test for joining two independent records
                        # can fail on a partial half or penalty tally. That is
                        # not a new regulation score on an already linked match.
                        known = (cur_h90, cur_a90)
                        if (vega_mid in pitch_mids and any(v is not None for v in cur[17:21])
                                and None not in cur[2:4] and eff_hs <= cur[2] and eff_as <= cur[3]
                                and all(v is None or v == given for v, given in zip(known, (eff_hs, eff_as)))):
                            eff_hs, eff_as = cur[2:4]
                        else:
                            corrected = True
            if corrected:
                cur = (*cur[:15], None, None, None, None, None, None)
            final_hs = cur[2] if preserve_aet_score else (eff_hs if eff_hs is not None else cur[2])
            final_as = cur[3] if preserve_aet_score else (eff_as if eff_as is not None else cur[3])
            final_h90 = (cur[15] if cur[15] is not None else eff_hs) if preserve_aet_score else cur[15]
            final_a90 = (cur[16] if cur[16] is not None else eff_as) if preserve_aet_score else cur[16]
            final_half = (eff_hs_ht if eff_hs_ht is not None else cur[4],
                          eff_as_ht if eff_as_ht is not None else cur[5])
            if vega_mid not in governed_ht_mids and eff_status == "finished":
                limits = (final_h90 if final_h90 is not None else final_hs,
                          final_a90 if final_a90 is not None else final_as)
                if None in (eff_hs_ht, eff_as_ht) or any(
                        limit is not None and half > limit for half, limit in zip(final_half, limits)):
                    # The prior half can survive an omission, but not a corrected
                    # regulation score now below it. Never mix the two reports.
                    final_half = cur[4:6]
                    if any(half is not None and limit is not None and half > limit
                           for half, limit in zip(final_half, limits)):
                        final_half = (None, None)
            final_round_id = (
                _qualifying_round_id(cur[10])
                if (cur[14] is None and vega_mid not in pitch_mids and _is_uefa_summer_qualifying(cur[10], cur[11], new_day))
                else cur[14]
            )
            new_vals = (
                eff_status,
                new_day,
                final_hs,
                final_as,
                *final_half,
                vid if vid is not None else cur[6],
                rid if rid is not None else cur[7],
                att if att is not None else cur[8],
                eff_source,
            )
            counted = (corrected or new_vals[:6] != cur[:6] or eff_source != cur[9]
                       or final_h90 != cur[15] or final_a90 != cur[16] or final_round_id != cur[14])
            if counted or new_vals != cur[:10]:
                updates[vega_mid] = (opta_mid, new_vals, final_h90, final_a90, final_round_id, counted, corrected, preserve_source)
            else:
                # A confirmed, unchanged fixture proves calendar coverage even
                # though it contributes no writes. Never count unrelated keys,
                # retired aliases, excluded results or a different edition.
                if (coverage is not None and cur[10] == ed_id and linked[opta_mid][1] == sid
                        and mday is not None and cur[1] == mday):
                    coverage.confirmed_unchanged = True
                summary_metadata(vega_mid, cur, preserve_source)
            # PN-109 prevention: detect already-bound Opta-only match that converged onto a PitchAPI-only fixture
            if vega_mid not in pitch_mids and cur[10] is not None and new_day is not None:
                c_ht = cur[12] or htid
                c_at = cur[13] or atid
                if c_ht and c_at and any(
                    em_mid != vega_mid
                    and em_mid in pitch_mids
                    and em_mid not in opta_linked_mids
                    and em_ed == cur[10]
                    and em_day is not None
                    and abs((new_day - em_day).days) <= 2
                    and _scores_ok(final_hs, final_as, em_hs, em_as)
                    for em_mid, _em_sid, em_ed, em_day, em_hs, em_as, _em_st in by_teams.get((c_ht, c_at), ())
                ):
                    fx_i = item["fx"]
                    bound_opta_collision_cands.append((
                        opta_mid, vega_mid, int(cur[10]), int(c_ht), int(c_at),
                        new_day, final_hs, final_as, f"{fx_i['home_team']} vs {fx_i['away_team']}",
                    ))
        else:
            ins_round_id = _qualifying_round_id(ed_id) if _is_uefa_summer_qualifying(ed_id, sid, mday) else None
            inserts.append((ed_id, sid, ins_round_id, mday, status, htid, atid, hs, as_, hs_ht, as_ht, vid, rid, att, status))
            insert_opta_keys.append((opta_mid, sid, ed_id, htid, atid, mday, hs, as_, status))

    # Flush bulk updates, bulk inserts (via TEMP COPY -> INSERT RETURNING), and deduplicated metadata
    with conn.cursor() as cur:
        if updates:
            locked = locked_rows(updates)
            # Match locks precede provider locks. A review may have retired the key during matching.
            active = dict(cur.execute(
                """SELECT provider_key, entity_id FROM core.provider_ids
                   WHERE entity_type='match' AND provider='opta' AND is_current AND entity_id = ANY(%s)
                   ORDER BY entity_id FOR SHARE""",
                (sorted(updates),),
            ).fetchall())
            writes = []
            for mid, (key, values, h90, a90, round_id, counted, corrected, preserve_source) in updates.items():
                previous = existing_rows[mid]
                if locked.get(mid) != previous or active.get(key) != mid:
                    linked.pop(key, None)
                    stats["quarantined_match"] += 1
                    continue
                status, day = values[:2]
                # Changing one regulation draw to another leaves an independently
                # reported shoot-out valid. Calculated kicks need fresh evidence.
                keep_draw_kicks = (mid not in pitch_mids and previous[9] == "opta"
                                   and status == previous[0] == "finished"
                                   and previous[2] == previous[3] and previous[2] is not None
                                   and values[2] == values[3] and values[2] is not None
                                   and None not in previous[19:21])
                writes.append((status, day, corrected, keep_draw_kicks, *values[2:], h90, a90, round_id, counted, mid))
                if day is not None and day != previous[1] and status in unplayed_statuses:
                    rescheduled_watch_updates.append((day, mid))
                stats["updated"] += 1
                dirty_matches.add(mid)
                summary_metadata(mid, previous, preserve_source)
                if counted:
                    dirty_editions.add(previous[10])
                teams = dirty_team_editions if counted else metadata_teams
                teams.update((previous[10], team) for team in previous[12:14])

            cur.executemany(
                """WITH incoming AS (SELECT %s::core.match_status AS status, %s::date AS day, %s::boolean AS reset_phases,
                                          %s::boolean AS keep_draw_kicks)
                   UPDATE core.matches
                   SET status=i.status, match_date=i.day, home_score=%s, away_score=%s,
                       home_score_ht = CASE WHEN EXISTS (SELECT 1 FROM core.match_score_selections s
                             WHERE s.match_id = core.matches.id AND s.score_phase = 'half_time') THEN home_score_ht ELSE %s END,
                       away_score_ht = CASE WHEN EXISTS (SELECT 1 FROM core.match_score_selections s
                             WHERE s.match_id = core.matches.id AND s.score_phase = 'half_time') THEN away_score_ht ELSE %s END,
                       venue_id=%s, referee_id=%s, attendance=%s, source=%s,
                       home_score_90=%s, away_score_90=%s,
                       home_score_et = CASE WHEN i.reset_phases THEN NULL ELSE home_score_et END,
                       away_score_et = CASE WHEN i.reset_phases THEN NULL ELSE away_score_et END,
                       computed_extra_time = CASE WHEN i.reset_phases THEN NULL ELSE computed_extra_time END,
                       (home_penalty_score, away_penalty_score) = (
                           SELECT home_penalty_score, away_penalty_score
                           WHERE NOT i.reset_phases OR (i.keep_draw_kicks AND
                                 computed_shootout IS DISTINCT FROM ARRAY[home_penalty_score, away_penalty_score])),
                       computed_shootout = CASE WHEN i.reset_phases THEN NULL ELSE computed_shootout END,
                       kickoff_at = CASE WHEN kickoff_at IS NOT NULL AND match_date IS DISTINCT FROM i.day
                            AND (kickoff_at AT TIME ZONE 'UTC')::date <> i.day THEN NULL ELSE kickoff_at END,
                       first_finished_at = CASE WHEN i.status = 'finished' THEN coalesce(first_finished_at, now()) ELSE first_finished_at END,
                       round_id = coalesce(round_id, %s),
                       -- A venue, referee or attendance alone moves the revision without recalculating the season.
                       revision = revision + 1, updated_at = CASE WHEN %s THEN now() ELSE updated_at END
                   FROM incoming i WHERE id=%s""",
                writes,
            )
        if rescheduled_watch_updates:
            # Move any existing ops.match_watch to the rescheduled match_date so live polling tracks the new date (Astra P2 #1)!
            cur.executemany(
                """UPDATE ops.match_watch
                   SET kickoff_at = %s::date::timestamp AT TIME ZONE 'UTC',
                       next_check_at = least(next_check_at, %s::date::timestamp AT TIME ZONE 'UTC'),
                       updated_at = now()
                   WHERE match_id = %s""",
                [(d, d, m) for d, m in rescheduled_watch_updates],
            )
        if inserts:
            cur.execute("DROP TABLE IF EXISTS pg_temp._panna_new_matches")
            cur.execute(
                """CREATE TEMP TABLE _panna_new_matches (
                     idx integer PRIMARY KEY,
                     competition_season_id integer NOT NULL,
                     season_id smallint NOT NULL,
                     round_id integer,
                     match_date date,
                     status core.match_status,
                     home_team_id integer,
                     away_team_id integer,
                     home_score smallint,
                     away_score smallint,
                     home_score_ht smallint,
                     away_score_ht smallint,
                     venue_id integer,
                     referee_id integer,
                     attendance integer,
                     is_fin boolean
                   ) ON COMMIT DROP"""
            )
            with cur.copy(
                """COPY pg_temp._panna_new_matches (
                     idx, competition_season_id, season_id, round_id, match_date, status, home_team_id, away_team_id,
                     home_score, away_score, home_score_ht, away_score_ht, venue_id, referee_id, attendance, is_fin
                   ) FROM STDIN"""
            ) as copy:
                for idx, r in enumerate(inserts):
                    copy.write_row((idx, *r[:14], r[14] == "finished"))
            # Ordered INSERT with RETURNING gives 1:1 correspondence with insert_opta_keys!
            cur.execute(
                """INSERT INTO core.matches
                     (competition_season_id, season_id, round_id, match_date, status, home_team_id, away_team_id,
                      home_score, away_score, home_score_ht, away_score_ht, venue_id, referee_id, attendance,
                      source, first_finished_at)
                   SELECT competition_season_id, season_id, round_id, match_date, status, home_team_id, away_team_id,
                          home_score, away_score, home_score_ht, away_score_ht, venue_id, referee_id, attendance,
                          'opta', CASE WHEN is_fin THEN now() END
                   FROM pg_temp._panna_new_matches ORDER BY idx
                   RETURNING id"""
            )
            new_ids = [row[0] for row in cur.fetchall()]
            created_by_key = {
                meta[0]: (vega_mid, meta)
                for vega_mid, meta in zip(new_ids, insert_opta_keys)
            }
            # Claim provider_ids WITH RETURNING (Astra P1 match_claim_created): delete any orphan newly created row that lost a race!
            cur.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                   SELECT 'match'::core.entity_type, 'opta'::core.provider, k, i, true
                   FROM unnest(%s::text[], %s::integer[]) AS t(k, i)
                   ON CONFLICT DO NOTHING
                   RETURNING provider_key, entity_id""",
                ([meta[0] for meta in insert_opta_keys], new_ids),
            )
            claimed_created = dict(cur.fetchall())
            lost_created_keys = [meta[0] for meta in insert_opta_keys if meta[0] not in claimed_created]
            for opta_mid, vega_mid in claimed_created.items():
                _, sid, ed_id, htid, atid, *_ = created_by_key[opta_mid][1]
                linked[opta_mid] = (vega_mid, sid)
                coverage_pairs.add((sid, vega_mid))
                prov_mids.add(vega_mid)
                team_seasons_pairs.add((htid, ed_id))
                team_seasons_pairs.add((atid, ed_id))
                dirty_matches.add(vega_mid)
                dirty_editions.add(ed_id)
                dirty_team_editions.add((ed_id, htid))
                dirty_team_editions.add((ed_id, atid))
            stats["created"] += len(claimed_created)
            if lost_created_keys:
                orphan_mids = [created_by_key[k][0] for k in lost_created_keys]
                cur.execute("DELETE FROM core.matches WHERE id = ANY(%s)", (orphan_mids,))
                for pkey, amid, asid in cur.execute(
                    """SELECT p.provider_key, m.id, m.season_id
                       FROM core.provider_ids p
                       JOIN core.matches m ON m.id = p.entity_id
                       WHERE p.entity_type = 'match' AND p.provider = 'opta' AND p.provider_key = ANY(%s)""",
                    (lost_created_keys,),
                ).fetchall():
                    linked[pkey] = (amid, asid)

        if coverage_pairs:
            cur.execute(
                "INSERT INTO core.match_coverage(season_id, match_id) SELECT * FROM unnest(%s::smallint[], %s::integer[]) ON CONFLICT DO NOTHING",
                ([p[0] for p in coverage_pairs], [p[1] for p in coverage_pairs]),
            )
        if prov_mids:
            mids_list = sorted(prov_mids)
            cur.execute(
                """INSERT INTO ops.family_provenance(match_id, family, provider, updated_at)
                   SELECT m, 'summary'::ops.fetch_family, 'opta'::core.provider, now() FROM unnest(%s::integer[]) AS m
                   ON CONFLICT (match_id, family) DO UPDATE SET provider='opta', updated_at=now()
                   WHERE ops.family_provenance.provider IS DISTINCT FROM 'opta'""",
                (mids_list,),
            )
        if team_seasons_pairs:
            cur.execute(
                "INSERT INTO core.team_seasons(team_id, competition_season_id) SELECT * FROM unnest(%s::integer[], %s::integer[]) ON CONFLICT DO NOTHING",
                ([p[0] for p in team_seasons_pairs], [p[1] for p in team_seasons_pairs]),
            )
        if bound_opta_collision_cands:
            stats["bound_match_collisions_flagged"] = _flag_bound_opta_match_collisions(
                conn, [row for row in bound_opta_collision_cands if row[0] in linked]
            )
        if dirty_matches or dirty_editions:
            # Astra R5 P1-2: Universal lock order — ops.dirty_scopes (sorted by edition) BEFORE ops.resource_versions!
            scope_rows = sorted(
                ({(e, "competition_season", None, None) for e in dirty_editions}
                 | {(e, "team_season", None, t) for e, t in dirty_team_editions if e and t}),
                key=lambda x: (x[0], x[1], x[2] or 0, x[3] or 0),
            )
            if scope_rows:
                cur.execute(
                    """INSERT INTO ops.dirty_scopes(scope_kind, player_id, team_id, competition_season_id)
                       SELECT k::ops.scope_kind, p, t, e
                       FROM unnest(%s::text[], %s::integer[], %s::integer[], %s::integer[]) AS x(k, p, t, e)
                       ON CONFLICT (scope_kind, player_id, team_id, competition_season_id, cohort_id) DO UPDATE
                       SET revision = ops.dirty_scopes.revision + 1, queued_at = now()""",
                    (
                        [r[1] for r in scope_rows],
                        [r[2] for r in scope_rows],
                        [r[3] for r in scope_rows],
                        [r[0] for r in scope_rows],
                    ),
                )
            dirty_editions.update(e for e, _t in metadata_teams if e)
            dirty_teams = sorted({t for _e, t in dirty_team_editions | metadata_teams if t})
            ver_pairs = sorted(
                {("home", 1)}
                | {("match", m) for m in dirty_matches}
                | {("competition_season", e) for e in dirty_editions}
                | {("team", t) for t in dirty_teams}
            )
            cur.execute(
                """INSERT INTO ops.resource_versions(resource_kind, resource_id)
                   SELECT k::ops.resource_kind, i FROM unnest(%s::text[], %s::integer[]) AS t(k, i)
                   ON CONFLICT (resource_kind, resource_id) DO UPDATE
                   SET version = ops.resource_versions.version + 1, updated_at = now()""",
                ([k for k, _ in ver_pairs], [i for _, i in ver_pairs]),
            )

    return linked, stats


def _flag_bound_opta_match_collisions(
    conn,
    candidates: list[tuple[str, int, int, int, int, date, int | None, int | None, str]],
) -> int:
    """Queue deduplicated ops.identity_review rows when an already-bound Opta-only match collides
    unambiguously (same edition, canonical home/away, ±2d, compatible scores) with a PitchAPI-only match (PN-109).
    """
    if not candidates:
        return 0
    flagged = 0
    seen_keys: set[str] = set()
    for opta_mid, opta_vega_mid, ed_id, htid, atid, mday, hs, as_, label in candidates:
        if opta_mid in seen_keys or not mday or not ed_id or not htid or not atid:
            continue
        seen_keys.add(opta_mid)
        rows = conn.execute(
            """SELECT m.id, m.match_date, m.home_score, m.away_score
               FROM core.matches m
               JOIN core.provider_ids pa
                 ON pa.entity_type = 'match' AND pa.provider = 'pitchapi' AND pa.entity_id = m.id AND pa.is_current
               LEFT JOIN core.teams th ON th.id = m.home_team_id
               LEFT JOIN core.teams ta ON ta.id = m.away_team_id
               WHERE m.competition_season_id = %s
                 AND m.id <> %s
                 AND coalesce(th.merged_into, m.home_team_id) = %s
                 AND coalesce(ta.merged_into, m.away_team_id) = %s
                 AND m.match_date IS NOT NULL
                 AND abs(m.match_date - %s::date) <= 2
                 AND NOT EXISTS (
                   SELECT 1 FROM core.provider_ids op
                   WHERE op.entity_type = 'match' AND op.provider = 'opta' AND op.entity_id = m.id AND op.is_current
                 )""",
            (ed_id, opta_vega_mid, htid, atid, mday),
        ).fetchall()
        hits = [
            int(mid)
            for mid, _em_day, em_hs, em_as in rows
            if (hs is None or em_hs is None or hs == em_hs)
            and (as_ is None or em_as is None or as_ == em_as)
        ]
        if len(hits) == 1:
            p_mid = hits[0]
            record_review(
                conn,
                "match",
                "opta",
                opta_mid,
                label,
                [p_mid, int(opta_vega_mid)],
                "CROSS_PROVIDER_DUPLICATE_MATCH",
                context=f"edition={ed_id};date={mday};pitchapi_mid={p_mid};opta_mid={opta_vega_mid}",
            )
            flagged += 1
    return flagged


def _load_opta_player_links(conn) -> tuple[dict[str, int], set[int]]:
    """Load current and historical Opta aliases, excluding explicit batch rollbacks."""
    from .reep import load_retired_native_keys

    retired = load_retired_native_keys(conn, "player")
    merged_map = dict(
        conn.execute("SELECT id, merged_into FROM core.players WHERE merged_into IS NOT NULL").fetchall()
    )

    def _root_pid(pid: int) -> int:
        seen = set()
        while pid in merged_map and pid not in seen:
            seen.add(pid)
            pid = merged_map[pid]
        return pid

    linked: dict[str, int] = {}
    for pkey, eid in conn.execute(
        """SELECT provider_key, entity_id
           FROM core.provider_ids
           WHERE entity_type = 'player' AND provider = 'opta'
           ORDER BY is_current DESC, updated_at DESC"""
    ):
        if pkey not in linked and ("opta", pkey) not in retired:
            linked[pkey] = _root_pid(eid)
    return linked, set(linked.values())


_DIMINUTIVE_SUFFIXES = ("zinho", "zinha", "inho", "inha", "ito", "ita")


def _is_diminutive_first_name(nick_name: str, full_name: str) -> bool:
    """True when nick_name's first token is a diminutive of full_name's first token (e.g. Vitinha -> Vitor)."""
    ntoks = _name_tokens(nick_name)
    ftoks = _name_tokens(full_name)
    if not ntoks or not ftoks:
        return False
    nfirst, ffirst = ntoks[0], ftoks[0]
    for suf in _DIMINUTIVE_SUFFIXES:
        if nfirst.endswith(suf):
            stem = nfirst[: -len(suf)]
            if len(stem) >= 3 and ffirst.startswith(stem):
                return True
    return False


_TX_RETRY_MAX_ATTEMPTS = 6
_TX_RETRY_BASE_SLEEP = 0.05
_TX_RETRY_MAX_SLEEP = 1.0


def _in_transaction(conn) -> bool:
    """Return True when `conn` already has an open caller-managed transaction."""
    info = getattr(conn, "info", None)
    status = getattr(info, "transaction_status", None)
    return status is not None and status != psycopg.pq.TransactionStatus.IDLE


def _run_tx_with_retry(
    conn,
    fn,
    *,
    label: str = "panna_tx",
    max_attempts: int = _TX_RETRY_MAX_ATTEMPTS,
    base_sleep: float = _TX_RETRY_BASE_SLEEP,
    max_sleep: float = _TX_RETRY_MAX_SLEEP,
    sleep_fn=time.sleep,
):
    """Execute `fn()` inside a fresh `conn.transaction()` with bounded jittered exponential
    backoff on `(psycopg.errors.DeadlockDetected, psycopg.errors.SerializationFailure)` (PN-85).

    - Each attempt runs inside its own `with conn.transaction():` so psycopg automatically rolls back
      the transaction/savepoint on failure before retrying (zero partial writes leak).
    - Non-retryable errors propagate immediately without retry; exhausting `max_attempts` re-raises
      the final deadlock/serialization error cleanly.
    """
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        try:
            with conn.transaction():
                return fn()
        except (psycopg.errors.DeadlockDetected, psycopg.errors.SerializationFailure) as exc:
            if getattr(conn, "closed", False):
                raise
            if attempt + 1 < attempts:
                base = min(float(base_sleep) * (2 ** attempt), float(max_sleep))
                jitter = random.uniform(0.0, base * 0.5) if base > 0 else 0.0
                sleep_fn(base + jitter)
                continue
            print(
                json.dumps({
                    "event": "panna_tx_lock_retry_exhausted",
                    "label": label,
                    "attempts": attempts,
                    "error": type(exc).__name__,
                }),
                file=sys.stderr,
                flush=True,
            )
            raise


def _player_bio_needs_core_update(
    cur_row: tuple[str | None, date | None, str | None, int | None] | None,
    name: str | None,
    dob: date | None,
    country: str | None,
    height: int | None,
    *,
    skip_name_check: bool = False,
) -> bool:
    """Return True iff `_enrich_player_bio` could mutate `core.players` (avoids locking unchanged rows, PN-85)."""
    if cur_row is None:
        return True
    cur_name, cur_dob, cur_country, cur_height = cur_row
    if dob is not None and cur_dob is not None and abs((dob - cur_dob).days) > 1:
        return False
    name_compat = not (name and cur_name) or _player_names_compatible(name, cur_name, same_shirt=False, allow_skeleton=True)
    if not name_compat and not skip_name_check:
        return False
    if not cur_name and name:
        return True
    if name and cur_name and name_compat and _is_abbreviated_player_name(cur_name) and not _is_abbreviated_player_name(name):
        return True
    if cur_dob is None and dob is not None:
        return True
    if cur_country is None and country is not None:
        return True
    if cur_height is None and height is not None:
        return True
    return False


def _player_bio_needs_any_db_work(
    cur_row: tuple[str | None, date | None, str | None, int | None] | None,
    name: str | None,
    dob: date | None,
    country: str | None,
    height: int | None,
    *,
    skip_name_check: bool = False,
    include_core: bool = True,
) -> bool:
    """Return True iff `_enrich_player_bio` needs a DB write (core update, entity_names insert, or conflict review)."""
    if cur_row is None:
        return True
    cur_name, cur_dob, cur_country, cur_height = cur_row
    if dob is not None and cur_dob is not None and abs((dob - cur_dob).days) > 1:
        return True
    if name and cur_name and not skip_name_check and not _player_names_compatible(name, cur_name, same_shirt=False, allow_skeleton=True):
        return True
    if name and cur_name and name != cur_name:
        return True
    return include_core and _player_bio_needs_core_update(
        cur_row, name, dob, country, height, skip_name_check=skip_name_check,
    )


def _lock_players_for_bio_enrichment(
    conn,
    pids,
) -> dict[int, tuple[str | None, date | None, str | None, int | None]]:
    """Batch-lock `core.players` rows in strictly ascending PK order with `FOR NO KEY UPDATE` (PN-85).

    `FOR NO KEY UPDATE` is lock-compatible with PostgreSQL FK `FOR KEY SHARE` locks taken by
    Transfermarkt (`core.player_contracts`, `core.player_market_values`, `core.player_transfers`,
    `core.player_injuries`, `core.player_suspensions`) and PitchAPI child writes, while still
    serializing cleanly against `Store.entity`, `player_facts`, and `merged_into` / `FOR UPDATE`.
    """
    ordered = sorted({int(p) for p in pids if p is not None})
    if not ordered:
        return {}
    return {
        int(r[0]): (r[1], r[2], r[3], r[4])
        for r in conn.execute(
            """SELECT id, name, birth_date, country_code, height_cm
               FROM core.players
               WHERE id = ANY(%s) AND merged_into IS NULL
               ORDER BY id
               FOR NO KEY UPDATE""",
            (ordered,),
        ).fetchall()
    }


def _unambiguous_bios(rows):
    """Keep one copy of each biography. A disputed key must not depend on file order."""
    unique = {}
    disputed = set()
    for row in rows:
        key = row["player_id"]
        if unique.setdefault(key, row) != row:
            disputed.add(key)
    for key in disputed:
        del unique[key]
    return unique


def _player_snapshot(conn, used_vega_ids):
    players = {}
    dob_index = defaultdict(list)
    for pid, pname, dob, country, height in conn.execute(
        "SELECT id, name, birth_date, country_code, height_cm FROM core.players WHERE merged_into IS NULL"
    ):
        players[pid] = (pname, dob, country, height)
        if pid not in used_vega_ids and pname and dob:
            dob_index[dob].append((pid, pname))
    return players, dob_index


def _bio_fields(row):
    return row.get("player_name"), row.get("dob"), row.get("country_code"), row.get("height_cm")


def _lock_bio_updates(conn, items, players, claims=()):
    # New links depend on the name and birthday even when no field needs filling.
    return _lock_players_for_bio_enrichment(conn, [
        pid for pid, key, row in items
        if key in claims or _player_bio_needs_core_update(players.get(pid), *_bio_fields(row))
    ])


def _plan_bio_reconciliation(
    bio_rows: list[dict],
    linked: dict[str, int],
    used_vega_ids: set[int],
    quarantined_reep_opids: set[str],
    unverified_reep_opids: set[str],
    dob_index: dict[date, list[tuple[int, str]]],
) -> tuple[list[tuple[int, str, dict]], list[tuple[int, str, dict]], list[tuple[str, str, list[int], date]]]:
    """Pure read-only planner for `reconcile_players_from_bios` returning:
    - `dob_links`: sorted by `(cand_pid, opta_pid)` ascending
    - `already_linked_enrich`: sorted by `(vega_pid, opta_pid)` ascending
    - `ambiguous_dob`: `(opta_pid, name, cands, dob)`
    """
    compatible = {}
    demand = Counter()
    dob_links: list[tuple[int, str, dict]] = []
    already_linked_enrich: list[tuple[int, str, dict]] = []
    ambiguous_dob: list[tuple[str, str, list[int], date]] = []

    for row in _unambiguous_bios(bio_rows).values():
        opta_pid = row["player_id"]
        if opta_pid in quarantined_reep_opids:
            continue
        name = row.get("player_name")
        bio_full_name = row.get("full_name") or name
        dob = row.get("dob")

        vega_pid = linked.get(opta_pid)
        if vega_pid is None and name and dob:
            bio_is_full = bool(
                bio_full_name
                and not _is_abbreviated_player_name(bio_full_name)
                and len(_name_tokens(bio_full_name)) >= 2
            )
            check_name = bio_full_name if (_is_abbreviated_player_name(name) and bio_is_full) else name

            def _bio_cand_ok(vn: str) -> bool:
                if not _player_names_compatible(check_name, vn, same_shirt=False, allow_skeleton=True):
                    return False
                vn_is_full = bool(
                    vn
                    and not _is_abbreviated_player_name(vn)
                    and len(_name_tokens(vn)) >= 2
                )
                if bio_is_full and vn_is_full:
                    if _player_names_compatible(bio_full_name, vn, same_shirt=False, allow_skeleton=True):
                        return True
                    return _is_diminutive_first_name(name, bio_full_name)
                return True

            cands = [
                p for p, vn in dob_index.get(dob, ())
                if p not in used_vega_ids and _bio_cand_ok(vn)
            ]
            if cands:
                compatible[opta_pid] = (row, cands)
                demand.update(cands)
        elif vega_pid is not None and opta_pid not in unverified_reep_opids:
            already_linked_enrich.append((vega_pid, opta_pid, row))

    # A unique candidate in one direction may still fit a second provider key.
    for key, (row, cands) in compatible.items():
        if len(cands) == 1 and demand[cands[0]] == 1:
            dob_links.append((cands[0], key, row))
        else:
            ambiguous_dob.append((key, row["player_name"], sorted(cands), row["dob"]))

    dob_links.sort(key=lambda x: (x[0], x[1]))
    already_linked_enrich.sort(key=lambda x: (x[0], x[1]))
    return dob_links, already_linked_enrich, ambiguous_dob


def reconcile_players_from_bios(conn, bio_rows: list[dict], country_cache: set[str]) -> tuple[dict[str, int], dict]:
    """Keep the caller's reconciliation atomic, with a single ordered batch."""
    with conn.transaction():
        return reconcile_players_from_bios_chunked(conn, bio_rows, country_cache)


def reconcile_players_from_bios_chunked(
    conn,
    bio_rows: list[dict],
    country_cache: set[str],
    *,
    chunk_size: int = 500,
) -> tuple[dict[str, int], dict]:
    """Check links and enrich under the same ordered locks. Retry only transactions we own."""
    from .reep import load_quarantined_reep_keys, load_unverified_reep_opta_players

    caller_owns = _in_transaction(conn)
    step = max(1, len(bio_rows) if caller_owns else int(chunk_size))

    def write(fn, label):
        return fn() if caller_owns else _run_tx_with_retry(conn, fn, label=label)

    write(lambda: apply_resolved_reviews(conn, "opta"), "players_bio_reviews")
    linked, used = _load_opta_player_links(conn)
    blocked = load_quarantined_reep_keys(conn, "player", "opta")
    for key in blocked:
        linked.pop(key, None)
    unverified = load_unverified_reep_opta_players(conn)
    players, dob_index = _player_snapshot(conn, used)
    proposals, existing, ambiguous = _plan_bio_reconciliation(
        bio_rows, linked, used, blocked, unverified, dob_index,
    )
    stats = {"enriched": 0, "linked_by_dob": 0, "ambiguous_dob": 0}
    for start in range(0, len(ambiguous), step):
        def review(items=ambiguous[start:start+step]):
            for key, name, candidates, dob in items:
                record_review(conn, "player", "opta", key, name, candidates, "AMBIGUOUS_PLAYER_DOB", context=f"dob={dob}")
            return len(items)

        stats["ambiguous_dob"] += write(review, f"players_bio_amb:{start}")

    claims = {key for _, key, _ in proposals}
    queue = list(proposals)
    queue.extend((pid, key, row) for pid, key, row in existing
                 if _player_bio_needs_any_db_work(players.get(pid), *_bio_fields(row)))
    queue.sort(key=lambda item: item[:2])

    def publish(items):
        # A retry starts with the last committed caches, including country rows.
        countries = set(country_cache)
        current = {pid: players[pid] for pid, _, _ in items if pid in players}
        locked = _lock_bio_updates(conn, items, current, claims)
        held = load_quarantined_reep_keys(conn, "player", "opta")
        unconfirmed = load_unverified_reep_opta_players(conn)
        resolved = {}
        created = enriched = 0
        winners = None
        for pid, key, row in items:
            if key in held or key in unconfirmed:
                continue
            if key in claims:
                live = locked.get(pid)
                if live is None or live[:2] != current[pid][:2]:
                    continue
                inserted = conn.execute(
                    """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                       VALUES ('player', 'opta', %s, %s, true)
                       ON CONFLICT DO NOTHING RETURNING entity_id""",
                    (key, pid),
                ).fetchone()
                if inserted:
                    resolved[key] = pid
                    created += 1
                else:
                    # Follow the same redirects as the initial lookup. A different
                    # winner needs its own ordered enrichment on the next import.
                    if winners is None:
                        winners, _ = _load_opta_player_links(conn)
                    if key in winners:
                        resolved[key] = winners[key]
                    if winners.get(key) != pid:
                        continue
            if _enrich_player_bio(conn, pid, *_bio_fields(row), current, countries, opta_pid=key, locked_rows=locked):
                enriched += 1
        return resolved, held, created, enriched, current, countries

    for start in range(0, len(queue), step):
        chunk = queue[start:start+step]
        resolved, held, created, enriched, current, countries = write(
            lambda: publish(chunk), f"players_bio:{start}",
        )
        for key in held:
            linked.pop(key, None)
        linked.update(resolved)
        players.update(current)
        country_cache.update(countries)
        stats["linked_by_dob"] += created
        stats["enriched"] += enriched
    return linked, stats


def _enrich_player_bio(
    conn,
    vega_pid,
    name,
    dob,
    country,
    height,
    vega_players,
    country_cache,
    *,
    opta_pid: str | None = None,
    skip_name_check: bool = False,
    locked_rows: dict[int, tuple[str | None, date | None, str | None, int | None]] | None = None,
):
    """Strict non-destructive bio enrichment (PN-46/PN-85): fresh FOR NO KEY UPDATE read (or pre-locked ascending-PK row), SQL COALESCE-only fields, upgrade abbreviated->full only, review on conflicts."""
    if locked_rows is not None and vega_pid in locked_rows:
        live = locked_rows[vega_pid]
    elif locked_rows is not None:
        snap = vega_players.get(vega_pid)
        if snap is None or _player_bio_needs_core_update(
            snap, name, dob, country, height, skip_name_check=skip_name_check,
        ):
            live = conn.execute(
                "SELECT name, birth_date, country_code, height_cm FROM core.players WHERE id = %s AND merged_into IS NULL FOR NO KEY UPDATE",
                (vega_pid,),
            ).fetchone()
            if live is not None:
                locked_rows[vega_pid] = live
        else:
            # Non-mutating path on core.players: verify live values without taking any row lock on core.players
            # if we are about to record a conflict or entity_names spelling; skip DB completely on exact no-op!
            if not _player_bio_needs_any_db_work(
                snap, name, dob, country, height, skip_name_check=skip_name_check, include_core=False,
            ):
                return
            live = conn.execute(
                "SELECT name, birth_date, country_code, height_cm FROM core.players WHERE id = %s AND merged_into IS NULL",
                (vega_pid,),
            ).fetchone()
            if live is not None and _player_bio_needs_core_update(
                live, name, dob, country, height, skip_name_check=skip_name_check,
            ):
                live = conn.execute(
                    "SELECT name, birth_date, country_code, height_cm FROM core.players WHERE id = %s AND merged_into IS NULL FOR NO KEY UPDATE",
                    (vega_pid,),
                ).fetchone()
                if live is not None:
                    locked_rows[vega_pid] = live
    else:
        live = conn.execute(
            "SELECT name, birth_date, country_code, height_cm FROM core.players WHERE id = %s AND merged_into IS NULL FOR NO KEY UPDATE",
            (vega_pid,),
        ).fetchone()
    if live is None:
        return
    cur_name, cur_dob, cur_country, cur_height = live
    vega_players[vega_pid] = (cur_name, cur_dob, cur_country, cur_height)
    review_key = opta_pid or f"pid:{vega_pid}"

    # Hard guard 1: never overwrite or write through a conflicting DOB (> 1 day difference)
    if dob is not None and cur_dob is not None and abs((dob - cur_dob).days) > 1:
        record_review(
            conn, "player", "opta", review_key, name or cur_name or review_key,
            [vega_pid], "PLAYER_BIO_CONFLICT", context=f"cur_dob={cur_dob};incoming_dob={dob}",
        )
        return

    # Hard guard 2: never overwrite or write through an incompatible name (unless binding was corroborated by multi-match shirt nickname consensus!)
    name_compat = not (name and cur_name) or _player_names_compatible(name, cur_name, same_shirt=False, allow_skeleton=True)
    if not name_compat and not skip_name_check:
        record_review(
            conn, "player", "opta", review_key, name,
            [vega_pid], "PLAYER_BIO_CONFLICT", context=f"cur_name={cur_name};incoming_name={name}",
        )
        return

    # Persist distinct compatible Opta spelling (or corroborated nickname) if not yet stored (avoids write amplification via WHERE NOT EXISTS)
    spelling_added = False
    if name and cur_name and name != cur_name:
        spelling_added = conn.execute(
            """INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source)
               SELECT 'player'::core.entity_type, %s, %s, lower(%s), 'source_spelling'::core.name_kind, 'opta'::core.provider
               WHERE NOT EXISTS (
                 SELECT 1 FROM core.entity_names
                 WHERE entity_type = 'player' AND entity_id = %s AND normalized = lower(%s)
               )
               ON CONFLICT DO NOTHING""",
            (vega_pid, name, name, vega_pid, name),
        ).rowcount > 0

    # Upgrade display name ONLY from empty or abbreviated initial ("A. Güler") -> compatible full name ("Arda Güler")
    upgrade = name and name_compat and _is_abbreviated_player_name(cur_name or "") and not _is_abbreviated_player_name(name)
    new_name = name if not cur_name or upgrade else cur_name

    # Strict COALESCE-only for bio fields (never overwrite existing DOB, country_code, or height_cm)
    new_dob = cur_dob or dob
    new_country = cur_country or country
    new_height = cur_height or height

    if (new_name, new_dob, new_country, new_height) == (cur_name, cur_dob, cur_country, cur_height):
        return spelling_added

    if new_country:
        ensure_country(conn, new_country, country_cache)
    updated = conn.execute(
        """UPDATE core.players
           SET name = %s,
               birth_date = coalesce(birth_date, %s),
               country_code = coalesce(country_code, %s),
               height_cm = coalesce(height_cm, %s),
               updated_at = now()
           WHERE id = %s AND merged_into IS NULL
           RETURNING name, birth_date, country_code, height_cm""",
        (new_name, dob, country, height, vega_pid),
    ).fetchone()
    if updated:
        vega_players[vega_pid] = updated
        if locked_rows is not None:
            locked_rows[vega_pid] = updated
    return bool(updated) or spelling_added


def _conflicting_appearances(rows):
    by_game = {}
    for row in rows:
        mid = row.get("vega_match_id")
        if not mid:
            continue
        signature = (row.get("vega_team_id"), row.get("player_name"), row.get("shirt_number"), row.get("played"))
        if row.get("conflicting_copy") or by_game.setdefault(mid, signature) != signature:
            return True
    return False


def _opposing_appearance(rows, player, teams_by_match):
    # An opposing lineup is evidence even when no teammate of the proposed
    # player was observed on the side reported in the file.
    for row in rows:
        team = row.get("vega_team_id")
        sides = teams_by_match.get(row.get("vega_match_id"), {}).get(player, ())
        if team and sides and sides != {team}:
            return True
    return False


def reconcile_players_for_appearances(
    conn,
    appearances: list[dict],
    bio_map: dict[str, dict],
    country_cache: set[str],
    *,
    state: dict | None = None,
    reep_index=None,
) -> dict[str, int]:
    """Resolve Opta player IDs using Stage 0 Reep proposals, non-greedy mutual-best lineup corroboration, DOB veto, coverage check, claim-before-enrich, or batched creation (PN-36/PN-46/PN-58/PN-61)."""
    from .ownership import _names_match_strict
    from .native_identity import (
        hold_candidates, independent_lineup_rows, native_claims, native_holds, pitch_player_spellings, roster_vetoes,
    )
    from .reep import (
        RULE_REEP_BRIDGE,
        ForwardPlayerEvidence,
        _has_reep_links_table,
        _player_full_names_contradict,
        claim_reep_link,
        forward_lineups,
        infer_gender_signal,
        load_quarantined_reep_keys,
        load_unverified_reep_opta_players,
        mark_reep_player_lineup_verified,
        propose_forward_players,
        reep_player_gender_compatible,
        validate_player_proposal_path_b,
    )

    native = native_holds(conn, "player")
    if state is None or "linked" not in state:
        if native is None:
            apply_resolved_reviews(conn, "opta")
        linked, used_vega_ids = _load_opta_player_links(conn)
        vega_players, dob_index = _player_snapshot(conn, used_vega_ids)
        if state is not None:
            state["linked"] = linked
            state["used_vega_ids"] = used_vega_ids
            state["dob_index"] = dob_index
            state["vega_players"] = vega_players
            state["enriched_pids"] = set()
    else:
        linked = state["linked"]
        used_vega_ids = state["used_vega_ids"]
        dob_index = state["dob_index"]
        vega_players = state["vega_players"]
    enriched_pids = state["enriched_pids"] if state is not None else set()

    # Load quarantined and active Reep Opta player keys (PN-61: quarantined keys halt fact writes & never spawn duplicates!)
    quarantined_reep_opids = load_quarantined_reep_keys(conn, "player", "opta")
    if native:
        quarantined_reep_opids.update(key for key,pid in linked.items() if native.blocked(key,pid))
    for q_opid in quarantined_reep_opids:
        linked.pop(q_opid, None)

    has_reep_tbl = _has_reep_links_table(conn)
    reep_active_opids: set[str] = {
        r[0]
        for r in conn.execute(
            """SELECT provider_key FROM ops.provider_links
               WHERE entity_type = 'player' AND provider = 'opta'
                 AND rule = %s AND quarantined_at IS NULL""",
            (RULE_REEP_BRIDGE,),
        )
    }
    if has_reep_tbl:
        reep_active_opids.update(
            r[0]
            for r in conn.execute(
                """SELECT target_key FROM ops.reep_links
                   WHERE entity_type = 'player' AND target_provider = 'opta' AND status = 'active'"""
            )
        )

    # Group appearances by unlinked Opta player_id — ALSO check bio-first & ops.reep_links pre-linked players for hard
    # positive shirt or opposing-team conflicts against PitchAPI lineups when the player has ZERO prior core.opta_lineup_details (Astra P1 / PN-61)!
    by_opta_pid: dict[str, list[dict]] = defaultdict(list)
    linked_apps_by_opid: dict[str, list[dict]] = defaultdict(list)
    all_pids = set()
    for app in appearances:
        opid = app["player_id"]
        if not opid or opid in quarantined_reep_opids:
            continue
        if native and opid not in linked and opid in native.blocked_keys:
            continue
        all_pids.add(opid)
        if opid not in linked:
            by_opta_pid[opid].append(app)
        else:
            linked_apps_by_opid[opid].append(app)

    conflicting_copies = {
        key for group in (by_opta_pid, linked_apps_by_opid)
        for key, rows in group.items() if _conflicting_appearances(rows)
    }
    reep_unverified_opids = load_unverified_reep_opta_players(conn)
    reep_unverified_skip_enrich: set[str] = set()
    native_contradictions = []
    if linked_apps_by_opid:
        linked_check_mids = sorted({
            a["vega_match_id"]
            for rows in linked_apps_by_opid.values()
            for a in rows
            if a.get("vega_match_id")
        })
        linked_vpids = sorted({linked[opid] for opid in linked_apps_by_opid})
        has_opta_hist: set[int] = set()
        if linked_vpids:
            has_opta_hist = {
                r[0]
                for r in conn.execute(
                    "SELECT DISTINCT player_id FROM core.opta_lineup_details WHERE player_id = ANY(%s)",
                    (linked_vpids,),
                ).fetchall()
            }
        if linked_check_mids and linked_vpids:
            # R2-P0-3: Load ONLY pre-existing un-overwritten PitchAPI core.lineup_players rows (NEVER bare provider='pitchapi'
            # calendar-only matches and NEVER rows already written/touched by Opta's core.opta_lineup_details)!
            pitch_shirt_by_mtp: dict[tuple[int, int, int], int | None] = {}
            pitch_teams_by_mp: dict[tuple[int, int], set[int]] = defaultdict(set)
            for mid, tid, pid, sh in conn.execute(
                """SELECT lp.match_id, lp.team_id, lp.player_id, lp.shirt_number
                   FROM core.lineup_players lp
                   WHERE lp.match_id = ANY(%s) AND lp.player_id = ANY(%s)
                     AND NOT EXISTS (
                       SELECT 1 FROM core.opta_lineup_details o
                       WHERE o.season_id = lp.season_id AND o.match_id = lp.match_id AND o.player_id = lp.player_id
                     )
                     AND (
                       EXISTS (
                         SELECT 1 FROM ops.family_state fs
                         WHERE fs.match_id = lp.match_id AND fs.family = 'lineups' AND fs.status = 'ok'
                       )
                       OR EXISTS (
                         SELECT 1 FROM ops.family_provenance fp
                         WHERE fp.match_id = lp.match_id AND fp.family = 'lineups' AND fp.provider <> 'opta'
                       )
                     )""",
                (linked_check_mids, linked_vpids),
            ).fetchall():
                if tid:
                    pitch_shirt_by_mtp[(mid, tid, pid)] = sh
                    pitch_teams_by_mp[(mid, pid)].add(tid)

            suspect_opids: list[tuple[str, int, str]] = []
            verified_reep_opids: list[tuple[str, int, int]] = []
            for opid, rows in linked_apps_by_opid.items():
                vpid = linked[opid]
                is_reep_link = opid in reep_active_opids
                is_reep_unverified = opid in reep_unverified_opids
                same_sh = 0
                diff_sh = 0
                same_team = 0
                same_team_shirt_checked = 0
                opp_team = 0
                sample_detail = "conflicting copies" if opid in conflicting_copies else ""
                for a in rows:
                    mid, tid, sh = a.get("vega_match_id"), a.get("vega_team_id"), a.get("shirt_number")
                    if not mid or not tid:
                        continue
                    pteams = pitch_teams_by_mp.get((mid, vpid))
                    if pteams:
                        if pteams == {tid}:
                            same_team += 1
                            psh = pitch_shirt_by_mtp.get((mid, tid, vpid))
                            if psh is None or psh <= 0:
                                # PitchAPI lineup had no positive shirt -> same_team verifies it
                                same_team_shirt_checked += 1
                            elif sh is not None and sh > 0:
                                if psh == sh:
                                    same_sh += 1
                                    same_team_shirt_checked += 1
                                else:
                                    diff_sh += 1
                                    sample_detail = f"pitch_shirt={psh};opta_shirt={sh}"
                        else:
                            opp_team += 1
                            sample_detail = f"opposing_team={sorted(pteams)[0]};opta_team={tid}"
                if is_reep_link and is_reep_unverified:
                    # P0-2 / R2-P0-3: Strict parity with Path A — ANY positive shirt or opposing-team conflict quarantines!
                    if diff_sh > 0 or opp_team > 0 or opid in conflicting_copies:
                        suspect_opids.append((opid, vpid, sample_detail))
                    elif same_team_shirt_checked >= 1:
                        verified_reep_opids.append((opid, vpid, same_team_shirt_checked))
                    else:
                        # Defer bio enrichment & keep lineup_verified=false until actually shirt-checked on PitchAPI!
                        reep_unverified_skip_enrich.add(opid)
                elif not is_reep_link and (opp_team or opid in conflicting_copies or (diff_sh and not same_sh)):
                    suspect_opids.append((opid, vpid, sample_detail))

            if native is None:
                for opid, vpid, ver_cnt in verified_reep_opids:
                    mark_reep_player_lineup_verified(conn, opid, vpid, ver_cnt)

            for opid, vpid, detail in suspect_opids:
                if opid not in reep_active_opids and vpid in has_opta_hist:
                    continue
                if native:
                    # Keep early contradictions atomic with the late claims.
                    native_contradictions.append((opid, [vpid], "contradictory_lineup"))
                    linked.pop(opid, None)
                    quarantined_reep_opids.add(opid)
                    continue
                b = bio_map.get(opid) or {}
                cname = b.get("player_name") or next((r.get("player_name") for r in linked_apps_by_opid[opid] if r.get("player_name")), opid)
                if opid in reep_active_opids:
                    # PN-61 / PN-62: NEVER DELETE FROM core.provider_ids for Reep links! Quarantine & halt fact writes!
                    if has_reep_tbl:
                        conn.execute(
                            """UPDATE ops.reep_links
                               SET status = 'quarantined', status_reason = 'reep_shirt_conflict', updated_at = now()
                               WHERE entity_type = 'player' AND target_provider = 'opta' AND target_key = %s""",
                            (opid,),
                        )
                    conn.execute(
                        """INSERT INTO ops.provider_links
                             (entity_type, provider, provider_key, entity_id, rule, quarantined_at, quarantine_reason)
                           VALUES ('player', 'opta', %s, %s, %s, now(), 'reep_shirt_conflict')
                           ON CONFLICT (entity_type, provider, provider_key) DO UPDATE
                           SET quarantined_at = coalesce(ops.provider_links.quarantined_at, now()),
                               quarantine_reason = coalesce(ops.provider_links.quarantine_reason, 'reep_shirt_conflict')""",
                        (opid, vpid, RULE_REEP_BRIDGE),
                    )
                    linked.pop(opid, None)
                    quarantined_reep_opids.add(opid)
                    record_review(
                        conn, "player", "opta", opid, cname, [vpid],
                        "REEP_SHIRT_CONFLICT", context=detail,
                    )
                else:
                    # The first independent lineup contradicts the bio-only link.
                    conn.execute(
                        "DELETE FROM core.provider_ids WHERE entity_type = 'player' AND provider = 'opta' AND provider_key = %s AND entity_id = %s",
                        (opid, vpid),
                    )
                    linked.pop(opid, None)
                    used_vega_ids.discard(vpid)
                    record_review(
                        conn, "player", "opta", opid, cname, [vpid],
                        "BIO_LINEUP_SHIRT_CONFLICT", context=detail,
                    )
        else:
            for opid in linked_apps_by_opid:
                if opid in reep_unverified_opids:
                    reep_unverified_skip_enrich.add(opid)

    # Enrich already-linked players once per sync in strictly ascending core.players.id order (PN-85; skip unverified Reep links!)
    if bio_map and native is None:
        already_enrich = sorted(
            (
                (linked[opid], opid, bio_map[opid])
                for opid in all_pids
                if opid in linked and opid in bio_map and opid not in enriched_pids and opid not in reep_unverified_skip_enrich
            ),
            key=lambda x: (x[0], x[1]),
        )
        if already_enrich:
            locked_rows = _lock_bio_updates(conn, already_enrich, vega_players)
            for vpid, opid, b in already_enrich:
                _enrich_player_bio(
                    conn, vpid, *_bio_fields(b),
                    vega_players, country_cache, opta_pid=opid, locked_rows=locked_rows,
                )
                enriched_pids.add(opid)

    def unchanged_lineup_claims(claims):
        if not claims:
            return []
        # Store.save_family takes the match FOR UPDATE before replacing a
        # lineup. Lock only the proposed players' games, in the same order.
        games = {key: {a["vega_match_id"] for a in by_opta_pid[key] if a.get("vega_match_id")}
                 for key, _, _ in claims}
        mids = {mid for ids in games.values() for mid in ids}
        ordered = sorted(mids)
        conn.execute("SELECT id FROM core.matches WHERE id=ANY(%s::int[]) ORDER BY id FOR SHARE", (ordered,))

        # A new rival can invalidate uniqueness even if the chosen player's
        # shirt is unchanged. Check both sides, including removed appearances.
        remaining = {side: len(rows) for side, rows in match_lineups.items() if side[0] in mids}
        changed = set()
        for mid, tid, pid, shirt, played in independent_lineup_rows(conn, ordered, with_minutes=True):
            if ((pid, "", shirt) not in match_lineups.get((mid, tid), ())
                    or played != pitch_played.get((mid, tid, pid))):
                changed.add(mid)
            else:
                remaining[mid, tid] -= 1
        changed.update(mid for (mid, _), n in remaining.items() if n)
        return [row for row in claims if games[row[0]].isdisjoint(changed)]

    def publish_native(claims, possible):
        # No writes or open transaction during the whole-file comparison.
        # Re-read roster conflicts and live ownership on each write attempt.
        def write():
            contested = roster_vetoes(conn, claims, bio_map=bio_map)
            eligible = unchanged_lineup_claims([row for row in claims if row[0] not in contested])
            accepted = native_claims(conn, "player", eligible)
            hold_candidates(conn, "player", native_contradictions + [
                (k,ids,"provider_disagreement" if k in contested else "unconfirmed_lineup")
                for k,ids in possible.items() if k not in accepted
            ])
            return accepted

        accepted = write() if _in_transaction(conn) else _run_tx_with_retry(
            conn, write, label="reconcile_players_appearances",
        )
        linked.update(accepted)
        used_vega_ids.update(accepted.values())
        return linked

    if not by_opta_pid:
        if native_contradictions:
            return publish_native([], {})
        return linked

    # Fetch existing active core.lineup_players on the matched Agonetic matches touched by unlinked players
    touched_mids = sorted({a["vega_match_id"] for rows in by_opta_pid.values() for a in rows if a.get("vega_match_id")})
    match_lineups: dict[tuple[int, int], list[tuple[int, str, int | None]]] = defaultdict(list)
    match_player_teams: dict[int, dict[int, set[int]]] = defaultdict(lambda: defaultdict(set))
    if native:
        # A display name can originate in Opta. Leave the legacy name slot
        # empty and use only independently sourced aliases for new claims.
        actors = set()
        pitch_played = {}
        for mid, tid, pid, shirt, played in independent_lineup_rows(conn, touched_mids, with_minutes=True):
            if pid in vega_players:
                actors.add(pid)
                if played is not None:
                    pitch_played[mid, tid, pid] = played
                match_lineups[mid, tid].append((pid, "", shirt))
                match_player_teams[mid][pid].add(tid)
        pitch_names = pitch_player_spellings(conn, actors, holds=native)
    elif touched_mids:
        for i in range(0, len(touched_mids), 5000):
            chunk = touched_mids[i : i + 5000]
            for mid, tid, pid, pname, shirt in conn.execute(
                """SELECT lp.match_id, lp.team_id, lp.player_id, p.name, lp.shirt_number
                   FROM core.lineup_players lp
                   JOIN core.players p ON p.id = lp.player_id AND p.merged_into IS NULL
                   WHERE lp.match_id = ANY(%s)
                     AND NOT EXISTS (
                       SELECT 1 FROM ops.family_provenance fp
                       WHERE fp.match_id = lp.match_id AND fp.family = 'lineups' AND fp.provider = 'opta'
                     )
                     AND NOT EXISTS (
                       SELECT 1 FROM core.opta_lineup_details o
                       WHERE o.season_id = lp.season_id AND o.match_id = lp.match_id AND o.player_id = lp.player_id
                     )
                     AND (
                       EXISTS (
                         SELECT 1 FROM ops.family_provenance fp
                         WHERE fp.match_id = lp.match_id AND fp.family = 'lineups' AND fp.provider <> 'opta'
                       )
                       OR EXISTS (
                         SELECT 1 FROM ops.family_state fs
                         WHERE fs.match_id = lp.match_id AND fs.family = 'lineups' AND fs.status = 'ok'
                       )
                     )""",
                (chunk,),
            ):
                if tid and pname:
                    match_lineups[(mid, tid)].append((pid, pname, shirt))
                    match_player_teams[mid][pid].add(tid)

    # Extract per-opid metadata and build ALL candidate (opid, vpid) edges globally (non-greedy!)
    opta_meta: dict[str, tuple[str | None, str | None, date | None, str | None, int | None, str | None]] = {}
    name_edges: dict[str, dict[int, int]] = defaultdict(dict)       # opid -> {vpid: score}
    shirt_edges: dict[str, dict[int, int]] = defaultdict(dict)      # opid -> {vpid: shirt_only_cnt}
    global_vetoed_pairs: set[tuple[str, int]] = set()               # retained across ALL stages including DOB fallback (Astra P1 #8)!
    quarantined_opids: set[str] = set()
    uncertain: dict[str, set[int]] = defaultdict(set)

    # Stage 0 (PN-58/PN-61): Appearance-gated Reep v1 proposals BEFORE heuristic stages!
    corroboration = {}
    if native is None and reep_index is not None and by_opta_pid:
        # R2-P0-3 (Case 3C): Stage 0 Path A reads un-overwritten PitchAPI core.lineup_players rows on family_state='ok'
        # matches EVEN WHEN another player already set ops.family_provenance(mid,'lineups','opta')!
        stage0_games = forward_lineups(conn, touched_mids)
        stage0_sides = {(mid, tid) for mid, game in stage0_games.items() for tid, _ in game.values()}
        match_comp_names: dict[int, str] = {}
        if touched_mids:
            for mid_c, cname_c in conn.execute(
                """SELECT m.id, c.name
                   FROM core.matches m
                   JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                   JOIN core.competitions c ON c.id = cs.competition_id
                   WHERE m.id = ANY(%s)""",
                (touched_mids,),
            ):
                if cname_c:
                    match_comp_names[mid_c] = cname_c
        reep_player_props = propose_forward_players(
            conn, reep_index, sorted(by_opta_pid.keys()), bio_map, vega_players, used_vega_ids,
            only_batch_keys=True,
        )
        # Hard vetoes (e.g. inverted Hugo Alvarez REEP_ANCHOR_DISAGREEMENT) quarantine opid so Stage 4 cannot create a duplicate!
        for v_opid, (v_reason, v_cands, v_ctx) in sorted(reep_player_props.vetoed_opta_pids.items()):
            bio_v = bio_map.get(v_opid) or {}
            obs_v = next((r["player_name"] for r in by_opta_pid.get(v_opid, ()) if r.get("player_name")), None)
            cname_v = bio_v.get("player_name") or obs_v or v_opid
            record_review(conn, "player", "opta", v_opid, cname_v, v_cands, v_reason, context=v_ctx)
            quarantined_opids.add(v_opid)

        stage0_claimed_opids: set[str] = set()
        # PN-85: Process Stage 0 Reep proposals in strictly ascending core.players.id order!
        for opid, prop in sorted(reep_player_props.proposals.items(), key=lambda kv: (kv[1].vega_pid, kv[0])):
            if opid in quarantined_opids or prop.vega_pid in used_vega_ids or opid not in by_opta_pid:
                continue
            rows_p = by_opta_pid[opid]
            bio_p = bio_map.get(opid) or {}
            bio_name = bio_p.get("player_name")
            bio_full_name = bio_p.get("full_name") or bio_name
            obs_fallback = next((r["player_name"] for r in rows_p if r.get("player_name")), None)
            canonical_name = bio_name or obs_fallback or opid
            dob_p = bio_p.get("dob")
            country_p = bio_p.get("country_code")
            height_p = bio_p.get("height_cm")

            mt_obs_p: dict[tuple[int, int], tuple[str, int | None]] = {}
            for r in rows_p:
                mid, tid = r.get("vega_match_id"), r.get("vega_team_id")
                if not mid or not tid or (mid, tid) in mt_obs_p:
                    continue
                mt_obs_p[(mid, tid)] = (r.get("player_name") or canonical_name or "", r.get("shirt_number"))

            # Enforce full tri-state player gender parity (R2-P1-1: vega_gender=None with 0 prior matches is valid!)
            opta_comps_p = {match_comp_names[m] for m, _t in mt_obs_p if m in match_comp_names}
            opta_g_p = infer_gender_signal([canonical_name, bio_full_name], opta_comps_p)
            pitch_mts_p = [mt for mt in mt_obs_p if mt in stage0_sides]
            opposing = any(
                prop.vega_pid in stage0_games.get(mid, {}) and stage0_games[mid][prop.vega_pid][0] != tid
                for mid, tid in mt_obs_p
            )
            if opid in conflicting_copies or opposing:
                record_review(conn, "player", "opta", opid, canonical_name, [prop.vega_pid],
                              "REEP_SHIRT_CONFLICT", context="conflicting copies or opposing team")
                quarantined_opids.add(opid)
                continue
            path_a_verified = False
            commit_ok = False
            evidence_cnt = 0

            # Always verify observed lineup name compatibility against prop.vega_names even when bio_map lacks opid (P1-4)!
            obs_names_p = [n for n in ({bio_full_name, bio_name, *(r.get("player_name") for r in rows_p)} - {None, ""})]
            if obs_names_p and prop.vega_names:
                if any(_player_full_names_contradict(on, vn) for on in obs_names_p for vn in prop.vega_names):
                    global_vetoed_pairs.add((opid, prop.vega_pid))
                    continue
                if not any(_names_match_strict(on, vn) for on in obs_names_p for vn in prop.vega_names):
                    continue

            if pitch_mts_p:
                # Path A (Shared PitchAPI Lineups Exist): require >= 1 shared (match, team), 0 shirt conflicts, 0 opposing-team co-appearances!
                shared_same = 0
                shared_shirt_checked = 0
                sh_conflict = 0
                sample_ctx = ""
                for mid, tid in pitch_mts_p:
                    _on, sh = mt_obs_p[(mid, tid)]
                    game = stage0_games[mid]
                    if prop.vega_pid not in game:
                        continue
                    _, vsh = game[prop.vega_pid]
                    shared_same += 1
                    if vsh is None or vsh <= 0:
                        shared_shirt_checked += 1
                    elif sh is not None and sh > 0:
                        if sh == vsh:
                            shared_shirt_checked += 1
                        else:
                            sh_conflict += 1
                            sample_ctx = f"pitch_shirt={vsh};opta_shirt={sh}"
                if sh_conflict > 0:
                    record_review(
                        conn, "player", "opta", opid, canonical_name, [prop.vega_pid],
                        "REEP_SHIRT_CONFLICT", context=sample_ctx,
                    )
                    quarantined_opids.add(opid)
                    global_vetoed_pairs.add((opid, prop.vega_pid))
                    continue
                if shared_same >= 1:
                    commit_ok = True
                    path_a_verified = shared_shirt_checked >= 1
                    evidence_cnt = shared_shirt_checked
            else:
                # Path B (Zero Shared PitchAPI Lineups): exact non-placeholder DOB + strong unabbreviated multi-token full name (NEVER NULL DOB!)
                ok_b, _reason_b = validate_player_proposal_path_b(prop, bio_full_name, canonical_name, dob_p)
                if ok_b:
                    commit_ok = True
                    path_a_verified = False
                    evidence_cnt = 0

            if commit_ok:
                g_ok, g_hard_conflict = reep_player_gender_compatible(
                    prop.reep_gender, opta_g_p, prop.vega_gender, corroborated=commit_ok,
                )
                if not g_ok:
                    commit_ok = False
                    if g_hard_conflict:
                        global_vetoed_pairs.add((opid, prop.vega_pid))

            if commit_ok:
                claim = claim_reep_link(
                    conn,
                    entity_type="player",
                    target_provider="opta",
                    target_key=opid,
                    entity_id=prop.vega_pid,
                    reep_id=prop.reep_id,
                    release_stamp=reep_index.stamp,
                    release_sha256=reep_index.release_sha256,
                    direction="forward",
                    anchor_tier=prop.anchor_tier,
                    anchor_provider=prop.anchor_provider,
                    anchor_key=prop.anchor_key,
                    evidence=evidence_cnt,
                    entity_name=canonical_name,
                    lineup_verified=path_a_verified,
                    expected_forward=ForwardPlayerEvidence(
                        vega_players[prop.vega_pid][:2], {mid: stage0_games.get(mid, {}) for mid, _ in mt_obs_p},
                    ),
                )
                if claim.claimed:
                    linked[opid] = prop.vega_pid
                    used_vega_ids.add(prop.vega_pid)
                    stage0_claimed_opids.add(opid)
                    # Enrich core.players ONLY after Stage 0 claim is BOTH confirmed AND lineup-verified (Path A)!
                    if path_a_verified and bio_p:
                        _enrich_player_bio(
                            conn, prop.vega_pid, bio_name or canonical_name, dob_p, country_p, height_p,
                            vega_players, country_cache, opta_pid=opid,
                        )
                        enriched_pids.add(opid)
                elif claim.reason in ("ownership_discrepancy", "retired_key_conflict", "entity_already_has_provider",
                                      "quarantined_or_conflicted_entity", "merged_or_missing",
                                      "forward_evidence_changed"):
                    quarantined_opids.add(opid)

        for opid in stage0_claimed_opids:
            by_opta_pid.pop(opid, None)

        if not by_opta_pid:
            return linked

    for opid, rows in by_opta_pid.items():
        if opid in quarantined_opids:
            continue
        bio = bio_map.get(opid)
        bio_name = bio["player_name"] if bio and bio.get("player_name") else None
        bio_full_name = (bio.get("full_name") or bio_name) if bio else None
        obs_fallback = next((r["player_name"] for r in rows if r.get("player_name")), None)
        canonical_name = bio_name or obs_fallback
        dob = bio.get("dob") if bio and native is None else None
        country = bio.get("country_code") if bio else None
        height = bio.get("height_cm") if bio else None
        opta_meta[opid] = (canonical_name, bio_name, dob, country, height, bio_full_name)
        if native is None and opid in conflicting_copies:
            record_review(conn, "player", "opta", opid, canonical_name, [], "AMBIGUOUS_PLAYER_LINEUP",
                          context="conflicting copies of one appearance")
            quarantined_opids.add(opid)
            continue

        # Deduplicate appearances per (match_id, team_id)
        mt_obs: dict[tuple[int, int], tuple[str, int | None]] = {}
        participation = {}
        for r in rows:
            mid, tid = r.get("vega_match_id"), r.get("vega_team_id")
            if not mid or not tid:
                continue
            observation = (r.get("player_name") or canonical_name or "", r.get("shirt_number"))
            mt_obs.setdefault((mid, tid), observation)
            if native and r.get("played") is not None:
                participation[mid, tid] = r["played"]

        pitch_mts = [mt for mt in mt_obs if mt in match_lineups]
        if not pitch_mts:
            continue

        cand_shared: Counter = Counter()
        cand_same_shirt: Counter = Counter()
        cand_shirt_conflict: Counter = Counter()
        cand_name_score: Counter = Counter()
        cand_shirt_only: Counter = Counter()
        cand_vetoed: set[int] = set()
        cand_vname: dict[int, str] = {}
        exact_alias = set()

        for mt in pitch_mts:
            obs_name, shirt = mt_obs[mt]
            for vpid, vname, vshirt in match_lineups[mt]:
                if native:
                    aliases = pitch_names.get(vpid, ())
                    same = _valid_same_shirt(shirt, vshirt)
                    # A weaker rival still disputes the claim, even when
                    # the other player already owns a different Opta key.
                    if same or any(_names_match_strict(obs_name, n) for n in aliases):
                        uncertain[opid].add(vpid)
                    if vpid in used_vega_ids:
                        continue
                    cand_shared[vpid] += 1
                    if mt in participation and pitch_played.get((*mt, vpid), participation[mt]) != participation[mt]:
                        cand_vetoed.add(vpid)
                        continue
                    if not same:
                        if shirt and vshirt and shirt > 0 and vshirt > 0:
                            cand_vetoed.add(vpid)
                        continue
                    compatible = _native_compatible_spellings(obs_name, bio_full_name, aliases)
                    if not compatible:
                        cand_vetoed.add(vpid)
                        continue
                    # Multiple spellings in one game are a single observation.
                    cand_same_shirt[vpid] += 1
                    if (not _is_abbreviated_player_name(canonical_name)
                            and len(_name_tokens(canonical_name or "")) >= 2
                            and any(normalize(canonical_name) == normalize(n) for n in compatible)):
                        exact_alias.add(vpid)
                    continue
                if vpid in used_vega_ids:
                    continue
                cand_vname[vpid] = vname
                cand_shared[vpid] += 1
                # Hard DOB veto (> 1 day difference)
                v_info = vega_players.get(vpid)
                v_dob = v_info[1] if v_info else None
                if dob is not None and v_dob is not None and abs((dob - v_dob).days) > 1:
                    cand_vetoed.add(vpid)
                    global_vetoed_pairs.add((opid, vpid))
                    continue
                # Hard full-name contradiction veto (Astra P1: carries across shirt-only, name, AND DOB paths!)
                if (
                    bio_full_name
                    and not _is_abbreviated_player_name(bio_full_name)
                    and len(_name_tokens(bio_full_name)) >= 2
                    and vname
                    and not _is_abbreviated_player_name(vname)
                    and len(_name_tokens(vname)) >= 2
                    and not _player_names_compatible(bio_full_name, vname, same_shirt=False, allow_skeleton=True)
                ):
                    cand_vetoed.add(vpid)
                    global_vetoed_pairs.add((opid, vpid))
                    continue
                # Track positive shirt conflicts; ratio-vetoed below (allows 1 noisy shirt out of 9 agreements, blocks 0/1 or 1/1!)
                if shirt is not None and vshirt is not None and shirt > 0 and vshirt > 0 and shirt != vshirt:
                    cand_shirt_conflict[vpid] += 1
                    continue
                same_shirt = _valid_same_shirt(shirt, vshirt)
                if same_shirt:
                    cand_same_shirt[vpid] += 1
                obs_compat = _player_names_compatible(obs_name, vname, same_shirt=same_shirt, allow_skeleton=same_shirt)
                bio_compat = (
                    True
                    if not bio_full_name or _is_abbreviated_player_name(bio_full_name)
                    else _player_names_compatible(bio_full_name, vname, same_shirt=same_shirt, allow_skeleton=same_shirt)
                )
                if obs_compat and bio_compat:
                    cand_name_score[vpid] += 3 if same_shirt else 1
                elif same_shirt:
                    cand_shirt_only[vpid] += 1

        n_pitch_mts = len(pitch_mts)
        for vpid, shared_cnt in cand_shared.items():
            if vpid in cand_vetoed or (opid, vpid) in global_vetoed_pairs:
                continue
            # Shirt-conflict ratio veto (Fable P2): tolerate isolated noisy shirt only with >= 3 same-shirt matches & <= 20% conflict rate!
            sh_conf = cand_shirt_conflict.get(vpid, 0)
            sh_same = cand_same_shirt.get(vpid, 0)
            if native:
                if (opid in conflicting_copies or vpid in native.blocked_entities or not sh_same
                        or (sh_same < 2 and vpid not in exact_alias) or shared_cnt * 4 < n_pitch_mts * 3
                        or _opposing_appearance(rows, vpid, match_player_teams)):
                    continue
                name_edges[opid][vpid] = sh_same
                corroboration[opid,vpid] = sh_same
                continue
            if sh_conf > 0 and (sh_same < 3 or (sh_conf / (sh_same + sh_conf)) > 0.20):
                global_vetoed_pairs.add((opid, vpid))
                continue
            # Coverage check (PN-46): when Opta player has >= 2 PitchAPI-covered matches, candidate must appear on >= 75%
            if n_pitch_mts >= 2 and (shared_cnt / n_pitch_mts) < 0.75:
                continue
            if _opposing_appearance(rows, vpid, match_player_teams):
                continue
            v_info = vega_players.get(vpid)
            v_dob = v_info[1] if v_info else None
            dob_eq = dob is not None and v_dob is not None and abs((dob - v_dob).days) <= 1
            vname_cur = cand_vname.get(vpid, "")
            ref_name = canonical_name or ""
            if cand_name_score.get(vpid, 0) > 0:
                weak = _is_weak_player_name(ref_name, vname_cur)
                if weak and not (
                    dob_eq
                    or sh_same >= 2
                    or shared_cnt >= 3
                    or (sh_same >= 1 and n_pitch_mts == 1)
                ):
                    continue
                name_edges[opid][vpid] = cand_name_score[vpid] + (5 if dob_eq else 0)
            elif cand_shirt_only.get(vpid, 0) >= 2:
                # Shirt-only nickname consensus (e.g. "Koke" <-> "Jorge Resurrección"): only allowed when DOB agrees
                # OR at least one side is a mononym/nickname/abbreviated name — NEVER override two distinct incompatible full names (Astra P1 #8)!
                t_ref, t_v = _name_tokens(ref_name), _name_tokens(vname_cur)
                both_full_multi = (
                    len(t_ref) >= 2 and len(t_v) >= 2
                    and not _is_abbreviated_player_name(ref_name)
                    and not _is_abbreviated_player_name(vname_cur)
                )
                if dob_eq or not both_full_multi:
                    shirt_edges[opid][vpid] = cand_shirt_only[vpid]

    chosen_map: dict[str, int] = {}
    shirt_only_chosen: set[str] = set()

    def _assign_mutual_best(edge_dict: dict[str, dict[int, int]], *, record_ties: bool, mark_shirt_only: bool = False):
        while True:
            active: dict[str, dict[int, int]] = {}
            by_vpid: dict[int, list[tuple[int, str]]] = defaultdict(list)
            for opid, targets in edge_dict.items():
                if opid in chosen_map or opid in quarantined_opids:
                    continue
                rem = {vpid: sc for vpid, sc in targets.items() if vpid not in used_vega_ids}
                if rem:
                    active[opid] = rem
                    for vpid, sc in rem.items():
                        by_vpid[vpid].append((sc, opid))
            if not active:
                break

            best_op_for_vpid: dict[int, str] = {}
            tied_vpids: dict[int, list[str]] = {}
            for vpid, ops in by_vpid.items():
                ops.sort(key=lambda x: (-x[0], x[1]))
                if len(ops) == 1 or ops[0][0] > ops[1][0]:
                    best_op_for_vpid[vpid] = ops[0][1]
                else:
                    tied_vpids[vpid] = [op for sc, op in ops if sc == ops[0][0]]

            progressed = False
            for opid in sorted(active):
                targets = sorted(active[opid].items(), key=lambda x: (-x[1], x[0]))
                if len(targets) > 1 and targets[0][1] == targets[1][1]:
                    if record_ties:
                        cname = opta_meta[opid][0] or opid
                        record_review(
                            conn, "player", "opta", opid, cname,
                            [v for v, _ in targets[:2]], "AMBIGUOUS_PLAYER_LINEUP",
                        )
                        quarantined_opids.add(opid)
                        progressed = True
                    continue
                best_vpid = targets[0][0]
                if best_op_for_vpid.get(best_vpid) == opid:
                    chosen_map[opid] = best_vpid
                    if mark_shirt_only:
                        shirt_only_chosen.add(opid)
                    used_vega_ids.add(best_vpid)
                    progressed = True
            if not progressed:
                # Quarantine competing Opta IDs tied for the same Agonetic player rather than creating duplicates (Fable P2)!
                if record_ties:
                    for vpid, tied_ops in sorted(tied_vpids.items()):
                        for opid in tied_ops:
                            if opid not in chosen_map and opid not in quarantined_opids:
                                cname = opta_meta[opid][0] or opid
                                record_review(
                                    conn, "player", "opta", opid, cname,
                                    [vpid], "AMBIGUOUS_PLAYER_LINEUP", context=f"tied_vpid={vpid}",
                                )
                                quarantined_opids.add(opid)
                break

    if native:
        # Require mutual uniqueness, even if a different player has a weaker
        # name or shirt signal. Never fall through to Opta-only creation.
        possible = {k: uncertain[k] | set(name_edges.get(k, {})) for k in by_opta_pid}
        counts = Counter(pid for targets in possible.values() for pid in targets)
        claims = [(k,pid,corroboration[k,pid]) for k,edges in name_edges.items() for pid in edges
                  if possible[k] == {pid} and counts[pid] == 1]
        return publish_native(claims, possible)

    # Pass 2a: Name+lineup mutual-best assignment (order-independent!)
    _assign_mutual_best(name_edges, record_ties=True)
    # Pass 2b: Multi-match exact positive shirt consensus for nicknames (e.g. Koke <-> Jorge Resurrección); quarantine ties too!
    _assign_mutual_best(shirt_edges, record_ties=True, mark_shirt_only=True)

    # Stage 3: Global (birth_date, compatible name) match for remaining unlinked, non-quarantined players (honoring global_vetoed_pairs!)
    dob_cands_by_op: dict[str, list[int]] = {}
    dob_ops_by_vp: dict[int, list[str]] = defaultdict(list)
    for opid in sorted(by_opta_pid):
        if opid in chosen_map or opid in quarantined_opids:
            continue
        canonical_name, _bio_name, dob, _country, _height, bio_full_name = opta_meta[opid]
        if not canonical_name or not dob:
            continue
        dob_check_name = bio_full_name if (bio_full_name and not _is_abbreviated_player_name(bio_full_name)) else canonical_name
        cands = [
            p for p, vn in dob_index.get(dob, ())
            if p not in used_vega_ids
            and (opid, p) not in global_vetoed_pairs
            and _player_names_compatible(dob_check_name, vn, same_shirt=False, allow_skeleton=True)
            and not _opposing_appearance(by_opta_pid[opid], p, match_player_teams)
        ]
        if len(cands) == 1:
            dob_cands_by_op[opid] = cands
            dob_ops_by_vp[cands[0]].append(opid)
        elif len(cands) > 1:
            record_review(conn, "player", "opta", opid, canonical_name, cands, "AMBIGUOUS_PLAYER_DOB")
            quarantined_opids.add(opid)

    for opid, cands in sorted(dob_cands_by_op.items()):
        vpid = cands[0]
        if len(dob_ops_by_vp[vpid]) == 1 and vpid not in used_vega_ids:
            chosen_map[opid] = vpid
            used_vega_ids.add(vpid)
        else:
            cname = opta_meta[opid][0] or opid
            record_review(conn, "player", "opta", opid, cname, [vpid], "AMBIGUOUS_PLAYER_DOB")
            quarantined_opids.add(opid)

    existing_links: list[tuple[str, int]] = []
    to_create: list[tuple[str, str | None, date | None, str | None, int | None]] = []

    for opid in sorted(by_opta_pid):
        if opid in quarantined_opids:
            continue
        canonical_name, _bio_name, dob, country, height, _bio_full = opta_meta[opid]
        chosen = chosen_map.get(opid)
        if chosen is not None:
            existing_links.append((opid, chosen))
        else:
            # Stage 4: queue truly new Opta-only player for bulk TEMP COPY insert
            ensure_country(conn, country, country_cache)
            to_create.append((opid, canonical_name, dob, country, height))

    created_by_opid: dict[str, int] = {}
    with conn.cursor() as cur:
        new_links = list(existing_links)
        if to_create:
            cur.execute("DROP TABLE IF EXISTS pg_temp._panna_new_players")
            cur.execute(
                """CREATE TEMP TABLE _panna_new_players (
                     idx integer PRIMARY KEY,
                     name text,
                     birth_date date,
                     country_code text,
                     height_cm smallint
                   ) ON COMMIT DROP"""
            )
            with cur.copy("COPY pg_temp._panna_new_players (idx, name, birth_date, country_code, height_cm) FROM STDIN") as copy:
                for idx, (_opid, cname, dob, country, height) in enumerate(to_create):
                    copy.write_row((idx, cname, dob, country, height))
            cur.execute(
                """INSERT INTO core.players(name, birth_date, country_code, height_cm)
                   SELECT name, birth_date, country_code, height_cm
                   FROM pg_temp._panna_new_players ORDER BY idx
                   RETURNING id"""
            )
            new_pids = [row[0] for row in cur.fetchall()]
            for new_pid, (opid, cname, dob, country, height) in zip(new_pids, to_create):
                new_links.append((opid, new_pid))
                created_by_opid[opid] = new_pid
                vega_players[new_pid] = (cname, dob, country, height)

        # Claim provider_ids BEFORE enriching or populating linked[] (Astra P1 #9, Fable P1 #10; sorted by entity_id for PN-85)!
        if new_links:
            new_links_ordered = sorted(new_links, key=lambda p: (p[1], p[0]))
            cur.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                   SELECT 'player'::core.entity_type, 'opta'::core.provider, k, i, true
                   FROM unnest(%s::text[], %s::integer[]) AS t(k, i)
                   ON CONFLICT DO NOTHING
                   RETURNING provider_key, entity_id""",
                ([p[0] for p in new_links_ordered], [p[1] for p in new_links_ordered]),
            )
            confirmed = dict(cur.fetchall())
            confirmed_ordered = sorted(confirmed.items(), key=lambda kv: (kv[1], kv[0]))
            confirm_pids_to_lock = sorted({
                eid
                for k, eid in confirmed_ordered
                if k not in created_by_opid and _player_bio_needs_core_update(
                    vega_players.get(eid),
                    opta_meta[k][0],
                    opta_meta[k][2],
                    opta_meta[k][3],
                    opta_meta[k][4],
                    skip_name_check=(k in shirt_only_chosen),
                )
            })
            confirm_locked = _lock_players_for_bio_enrichment(conn, confirm_pids_to_lock)
            for k, eid in confirmed_ordered:
                linked[k] = eid
                used_vega_ids.add(eid)
                if k not in created_by_opid:
                    cname, _bn, dob, country, height, _bf = opta_meta[k]
                    _enrich_player_bio(
                        conn, eid, cname, dob, country, height, vega_players, country_cache,
                        opta_pid=k, skip_name_check=(k in shirt_only_chosen), locked_rows=confirm_locked,
                    )
                enriched_pids.add(k)

            missed_keys = [k for k, _ in new_links_ordered if k not in confirmed]
            if missed_keys:
                found_actual, _ = _load_opta_player_links(conn)
                orphan_new_pids = []
                for k in missed_keys:
                    if k in created_by_opid:
                        orphan_new_pids.append(created_by_opid[k])
                    if k in found_actual:
                        actual_eid = found_actual[k]
                        linked[k] = actual_eid
                        used_vega_ids.add(actual_eid)
                    else:
                        # Lost 008 unique-current race on target entity_id -> NEVER return unpersisted binding; quarantine!
                        cname = opta_meta[k][0] or k
                        bad_target = chosen_map.get(k)
                        record_review(
                            conn, "player", "opta", k, cname,
                            [bad_target] if bad_target else [], "PLAYER_LINK_CONFLICT",
                        )
                if orphan_new_pids:
                    ordered_orphans = sorted(set(orphan_new_pids))
                    cur.execute("SELECT id FROM core.players WHERE id = ANY(%s) ORDER BY id FOR UPDATE", (ordered_orphans,))
                    cur.execute("DELETE FROM core.players WHERE id = ANY(%s)", (ordered_orphans,))

    return linked


# ---------------------------------------------------------------------------
# PN-37 / PN-40: Deterministic production repair of duplicate Opta players
# ---------------------------------------------------------------------------

def _load_player_fks(conn) -> list[tuple[str, str, str]]:
    """Return (schema, table, column) for every non-partition FK referencing core.players."""
    return [
        (r[0], r[1], r[2])
        for r in conn.execute(
            """SELECT ns.nspname, cl.relname, a.attname
               FROM pg_constraint c
               JOIN pg_class cl ON cl.oid = c.conrelid
               JOIN pg_namespace ns ON ns.oid = cl.relnamespace
               JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
               WHERE c.confrelid = 'core.players'::regclass AND c.contype = 'f'
                 AND NOT EXISTS (SELECT 1 FROM pg_inherits i WHERE i.inhrelid = c.conrelid)
               ORDER BY 1, 2, 3"""
        ).fetchall()
    ]


def _find_player_appearance_conflicts(conn, pairs):
    """PD-4: never join opponents, or players with minutes in different matches on one day."""
    ids = sorted({player for pair in pairs for player in pair})
    if not ids:
        return set()
    # A conflict in an older edition still rules the pair out.
    seasons = [sid for (sid,) in conn.execute("SELECT DISTINCT season_id FROM core.competition_seasons")]
    rows = conn.execute(
        """SELECT a.player_id, m.match_date, m.id, a.team_id, a.minutes_played
           FROM (
             SELECT player_id, season_id, match_id, team_id, minutes_played FROM core.player_match_stats
             WHERE season_id = ANY(%(seasons)s) AND player_id = ANY(%(ids)s)
             UNION ALL
             SELECT d.player_id, d.season_id, d.match_id, d.team_id, d.minutes_played
             FROM core.opta_lineup_details d JOIN core.matches game
               ON game.id = d.match_id AND game.season_id = d.season_id AND game.source = 'opta'
             WHERE d.season_id = ANY(%(seasons)s) AND d.player_id = ANY(%(ids)s)
             UNION ALL
             SELECT player_id, season_id, match_id, team_id, NULL FROM core.lineup_players
             WHERE season_id = ANY(%(seasons)s) AND player_id = ANY(%(ids)s)
           ) a JOIN core.matches m ON m.id = a.match_id AND m.season_id = a.season_id""",
        {"ids": ids, "seasons": seasons},
    )
    sides, played = defaultdict(lambda: defaultdict(set)), defaultdict(lambda: defaultdict(set))
    for player, day, match, team, minutes in rows:
        if team is not None:
            sides[player][match].add(team)
        if day is not None and minutes and minutes > 0:
            played[player][day].add(match)
    return {
        (a, b) for a, b in pairs
        if any(len(sides[a][m] | sides[b][m]) > 1 for m in sides[a].keys() & sides[b].keys())
        or any(len(played[a][d] | played[b][d]) > 1 for d in played[a].keys() & played[b].keys())
    }


def _find_opta_colisted_pairs(conn, cand_pairs: set[tuple[int, int]]) -> set[tuple[int, int]]:
    """Return the subset of (a, b) player-ID pairs that EVER co-appeared in core.opta_lineup_details on the same match.

    Uses ONE batch query across the distinct candidate player IDs instead of correlated SQL self-joins.
    """
    if not cand_pairs:
        return set()
    cand_pids = sorted({p for a, b in cand_pairs for p in (a, b)})
    matches_by_pid: dict[int, set[tuple[int, int]]] = defaultdict(set)
    for pid, sid, mid in conn.execute(
        "SELECT player_id, season_id, match_id FROM core.opta_lineup_details WHERE player_id = ANY(%s)",
        (cand_pids,),
    ).fetchall():
        matches_by_pid[pid].add((sid, mid))
    return {
        (a, b)
        for a, b in cand_pairs
        if matches_by_pid.get(a) and (matches_by_pid[a] & matches_by_pid.get(b, set()))
    }


def _find_shirt_conflict_pairs(conn, cand_pairs: set[tuple[int, int]]) -> set[tuple[int, int]]:
    """Return (a, b) pairs that ever appeared in the same (season_id, match_id) with distinct positive shirt numbers."""
    if not cand_pairs:
        return set()
    cand_pids = sorted({p for a, b in cand_pairs for p in (a, b)})
    shirts_by_pid: dict[int, dict[tuple[int, int], set[int]]] = defaultdict(lambda: defaultdict(set))
    for pid, sid, mid, sh in conn.execute(
        "SELECT player_id, season_id, match_id, shirt_number FROM core.lineup_players WHERE player_id = ANY(%s) AND shirt_number > 0",
        (cand_pids,),
    ).fetchall():
        shirts_by_pid[pid][(sid, mid)].add(sh)
    conflicts: set[tuple[int, int]] = set()
    for a, b in cand_pairs:
        sa = shirts_by_pid.get(a)
        sb = shirts_by_pid.get(b)
        if not sa or not sb:
            continue
        for mk in sa.keys() & sb.keys():
            if any(x != y for x in sa[mk] for y in sb[mk]):
                conflicts.add((a, b))
                break
    return conflicts


# The scorer of an own goal and the goalkeeper play against the credited side.
# Keep the actor's side for the season/club test without changing the score.
_SPLIT_APPEARANCES = sql.SQL("""
    SELECT DISTINCT f.season_id, f.match_id,
           CASE WHEN NOT f.opposite THEN f.team_id
                WHEN f.team_id=m.home_team_id THEN m.away_team_id
                WHEN f.team_id=m.away_team_id THEN m.home_team_id END,
           m.competition_season_id
    FROM ({facts}) f JOIN core.matches m ON m.id=f.match_id AND m.season_id=f.season_id
    LEFT JOIN ops.family_provenance own ON own.match_id=m.id AND own.family::text=f.family
    WHERE f.family IS NULL OR own.provider='opta'
       OR (own.provider IS NULL AND m.source='opta' AND NOT EXISTS (
            SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match'
              AND p.entity_id=m.id AND p.provider='pitchapi' AND p.is_current))
""").format(facts=sql.SQL(" UNION ALL ").join(
    sql.SQL("""SELECT season_id, match_id, team_id, {opposite} AS opposite, {family}::text AS family
               FROM core.{table} WHERE season_id=ANY(%(years)s) AND {column}=%(player)s""").format(
        table=sql.Identifier(table), column=sql.Identifier(column), family=sql.Literal(family),
        opposite=sql.SQL("is_own_goal IS TRUE") if table == "match_events" else sql.Literal(column == "keeper_id"),
    )
    for table, column, family in (
        ("opta_lineup_details", "player_id", None),
        ("opta_player_match_extra", "player_id", None),
        ("opta_player_xmetrics", "player_id", None),
        ("opta_shot_aggregates", "player_id", None),
        ("match_actions", "player_id", None),
        ("lineup_players", "player_id", "lineups"),
        ("player_match_stats", "player_id", "player_stats"),
        ("player_match_advanced", "player_id", "advanced_players"),
        ("player_match_half_stats", "player_id", "player_halves"),
        ("player_heatmaps", "player_id", "heatmaps"),
        ("match_events", "player_id", "events"),
        ("shots", "player_id", "shots"),
        ("shots", "keeper_id", "shots"),
    )
))


_PLAYER_CLEANUP = "_player_agg_pending"


def pending_player_cleanup(conn):
    """Only the committed redirects whose statistics have not been retired yet."""
    pending = {}
    for key, keeper, current in conn.execute(
        """SELECT s.asset_name, p.merged_into, survivor.id
           FROM ops.panna_sync_state s
           LEFT JOIN core.players p ON p.id=split_part(s.asset_name, ':', 1)::int
           LEFT JOIN core.players survivor ON survivor.id=p.merged_into AND survivor.merged_into IS NULL
           WHERE s.release_tag=%s AND s.status='pending' ORDER BY s.asset_name""", (_PLAYER_CLEANUP,)
    ):
        player, expected = map(int, key.split(":"))
        if current != expected or keeper != expected:
            raise ValueError("the owner of a pending player cleanup has changed")
        pending[player] = expected
    return pending


@guarded_repair
def repair_duplicate_players(conn, *, calc_conn=None, dry_run: bool = False, only: dict[int, int] | None = None, nightly: bool = False) -> dict:
    """Detect and repair hijacked (Step 2.4) and duplicate Opta-only core.players rows into canonical PitchAPI players (PN-37/PN-40/PN-47).

    `only` {record to leave: record to keep}: the pairs a person has checked, or that the night proves (player_doubles). Nothing else that the search finds is written."""
    got_lock = False
    if not dry_run:
        got_lock = bool(
            conn.execute("SELECT pg_try_advisory_lock(hashtextextended('vega_v2_panna_sync', 0))").fetchone()[0]
        )
        if not got_lock:
            return {"status": "locked", "dry_run": False, "pairs_found": 0, "players_merged": 0}
    try:
        return _repair_duplicate_players_impl(conn, calc_conn=calc_conn, dry_run=dry_run, only=only, nightly=nightly)
    finally:
        if got_lock:
            try:
                conn.execute("SELECT pg_advisory_unlock(hashtextextended('vega_v2_panna_sync', 0))")
            except Exception:
                pass


def _repair_duplicate_players_impl(conn, *, calc_conn=None, dry_run: bool = False, only: dict[int, int] | None = None, nightly: bool = False) -> dict:
    # Hard same-provider co-listing veto: players who EVER co-appear in core.opta_lineup_details on the same match
    # are distinct people (e.g. brothers/teammates Abdulelah #8 vs Abdulmalik Al Khaibari #33) and must NEVER merge!
    # Step 1: Identify Opta-only players sharing (match_id, team_id) appearances with unlinked PitchAPI players.
    lineup_votes: dict[int, Counter] = defaultdict(Counter)
    lineup_shirt_votes: dict[int, Counter] = defaultdict(Counter)
    lineup_shirt_conflict: set[tuple[int, int]] = set()
    player_names: dict[int, str] = {}

    step1_lp_rows = conn.execute(
        """WITH opta_only AS (
             SELECT pi.entity_id AS pid, p.name, p.birth_date
             FROM core.provider_ids pi
             JOIN core.players p ON p.id = pi.entity_id AND p.merged_into IS NULL
             WHERE pi.entity_type = 'player' AND pi.provider = 'opta' AND pi.is_current
               AND NOT EXISTS (
                 SELECT 1 FROM core.provider_ids pa
                 WHERE pa.entity_type = 'player' AND pa.provider = 'pitchapi' AND pa.is_current AND pa.entity_id = pi.entity_id
               )
           ),
           pitch_unlinked AS (
             SELECT pi.entity_id AS pid, p.name, p.birth_date
             FROM core.provider_ids pi
             JOIN core.players p ON p.id = pi.entity_id AND p.merged_into IS NULL
             WHERE pi.entity_type = 'player' AND pi.provider = 'pitchapi' AND pi.is_current
               AND NOT EXISTS (
                 SELECT 1 FROM core.provider_ids op
                 WHERE op.entity_type = 'player' AND op.provider = 'opta' AND op.is_current AND op.entity_id = pi.entity_id
               )
           )
           SELECT lp1.player_id, oo.name, oo.birth_date, lp1.shirt_number,
                  lp2.player_id, pu.name, pu.birth_date, lp2.shirt_number,
                  count(*)::int
           FROM core.lineup_players lp1
           JOIN opta_only oo ON oo.pid = lp1.player_id
           JOIN core.lineup_players lp2
             ON lp2.season_id = lp1.season_id AND lp2.match_id = lp1.match_id
            AND lp2.team_id = lp1.team_id AND lp2.player_id <> lp1.player_id
           JOIN pitch_unlinked pu ON pu.pid = lp2.player_id
           WHERE lp1.season_id >= 2021
             AND (oo.birth_date IS NULL OR pu.birth_date IS NULL OR abs(oo.birth_date - pu.birth_date) <= 1)
           GROUP BY 1, 2, 3, 4, 5, 6, 7, 8"""
    ).fetchall()
    step1_pms_rows = conn.execute(
        """WITH opta_only AS (
             SELECT pi.entity_id AS pid, p.name, p.birth_date
             FROM core.provider_ids pi
             JOIN core.players p ON p.id = pi.entity_id AND p.merged_into IS NULL
             WHERE pi.entity_type = 'player' AND pi.provider = 'opta' AND pi.is_current
               AND NOT EXISTS (
                 SELECT 1 FROM core.provider_ids pa
                 WHERE pa.entity_type = 'player' AND pa.provider = 'pitchapi' AND pa.is_current AND pa.entity_id = pi.entity_id
               )
           ),
           pitch_unlinked AS (
             SELECT pi.entity_id AS pid, p.name, p.birth_date
             FROM core.provider_ids pi
             JOIN core.players p ON p.id = pi.entity_id AND p.merged_into IS NULL
             WHERE pi.entity_type = 'player' AND pi.provider = 'pitchapi' AND pi.is_current
               AND NOT EXISTS (
                 SELECT 1 FROM core.provider_ids op
                 WHERE op.entity_type = 'player' AND op.provider = 'opta' AND op.is_current AND op.entity_id = pi.entity_id
               )
           )
           SELECT s1.player_id, oo.name, s2.player_id, pu.name, count(*)::int
           FROM core.player_match_stats s1
           JOIN opta_only oo ON oo.pid = s1.player_id
           JOIN core.player_match_stats s2
             ON s2.season_id = s1.season_id AND s2.match_id = s1.match_id
            AND s2.team_id = s1.team_id AND s2.player_id <> s1.player_id
           JOIN pitch_unlinked pu ON pu.pid = s2.player_id
           WHERE s1.season_id >= 2021 AND s1.minutes_played > 0 AND s2.minutes_played > 0
             AND (oo.birth_date IS NULL OR pu.birth_date IS NULL OR abs(oo.birth_date - pu.birth_date) <= 1)
           GROUP BY 1, 2, 3, 4"""
    ).fetchall()

    step1_colisted = _find_opta_colisted_pairs(
        conn,
        {(r[0], r[4]) for r in step1_lp_rows} | {(r[0], r[2]) for r in step1_pms_rows},
    )

    for dup_pid, dup_name, dup_dob, dup_shirt, canon_pid, canon_name, canon_dob, canon_shirt, cnt in step1_lp_rows:
        if (dup_pid, canon_pid) in step1_colisted:
            continue
        player_names[dup_pid] = dup_name or ""
        player_names[canon_pid] = canon_name or ""
        if dup_shirt is not None and canon_shirt is not None and dup_shirt > 0 and canon_shirt > 0 and dup_shirt != canon_shirt:
            lineup_shirt_conflict.add((dup_pid, canon_pid))
            continue
        same_shirt = _valid_same_shirt(dup_shirt, canon_shirt)
        if _player_names_compatible(dup_name or "", canon_name or "", same_shirt=same_shirt, allow_skeleton=same_shirt):
            lineup_votes[dup_pid][canon_pid] += (3 if same_shirt else 1) * cnt
        elif same_shirt:
            # Allow nickname shirt consensus (e.g. 'Koke' vs 'Jorge Resurrección'), but block two distinct incompatible
            # multi-token full names unless DOB agrees (prevents unrelated players sharing a shirt from merging!)
            dob_agree = dup_dob is not None and canon_dob is not None and abs((dup_dob - canon_dob).days) <= 1
            ta = _name_tokens(dup_name or "")
            tb = _name_tokens(canon_name or "")
            if dob_agree or not (len(ta) >= 2 and len(tb) >= 2 and not _is_abbreviated_player_name(dup_name or "") and not _is_abbreviated_player_name(canon_name or "")):
                lineup_shirt_votes[dup_pid][canon_pid] += cnt

    # Also check shared core.player_match_stats appearances (catches matches missing lineup_players)
    for dup_pid, dup_name, canon_pid, canon_name, cnt in step1_pms_rows:
        if (dup_pid, canon_pid) in step1_colisted:
            continue
        player_names[dup_pid] = dup_name or ""
        player_names[canon_pid] = canon_name or ""
        if (dup_pid, canon_pid) in lineup_shirt_conflict:
            continue
        if _player_names_compatible(dup_name or "", canon_name or "", same_shirt=False):
            lineup_votes[dup_pid][canon_pid] += cnt

    # Resolve unambiguous 1:1 winners from lineup/stats corroboration (highest score wins if two dups target one canon)
    merge_map: dict[int, int] = {}
    claimed_canon: set[int] = set()

    def claim_unique_targets(proposals: list[tuple[int, int, int]]) -> set[int]:
        by_target: dict[int, Counter] = defaultdict(Counter)
        for score, dup_pid, canon_pid in proposals:
            if dup_pid not in merge_map and canon_pid not in claimed_canon:
                by_target[canon_pid][dup_pid] = score
        winners = set()
        for canon_pid, bids in sorted(by_target.items()):
            # A tie must not be decided by player ID or by a weaker fallback.
            claimed_canon.add(canon_pid)
            top = bids.most_common(2)
            if len(top) == 1 or top[0][1] > top[1][1]:
                dup_pid = top[0][0]
                merge_map[dup_pid] = canon_pid
                winners.add(dup_pid)
        return winners

    scored_pairs: list[tuple[int, int, int]] = []
    for dup_pid in set(lineup_votes) | set(lineup_shirt_votes):
        v = Counter({cp: sc for cp, sc in lineup_votes.get(dup_pid, {}).items() if (dup_pid, cp) not in lineup_shirt_conflict})
        if v:
            top = v.most_common(2)
            if len(top) == 1 or top[0][1] > top[1][1]:
                scored_pairs.append((top[0][1], dup_pid, top[0][0]))
                continue
        sv = Counter({cp: sc for cp, sc in lineup_shirt_votes.get(dup_pid, {}).items() if (dup_pid, cp) not in lineup_shirt_conflict})
        if sv:
            top = sv.most_common(2)
            if top[0][1] >= 2 and (len(top) == 1 or top[0][1] > top[1][1]):
                scored_pairs.append((top[0][1], dup_pid, top[0][0]))

    by_lineup = len(claim_unique_targets(scored_pairs))

    # Step 2: Global DOB + compatible name for remaining Opta-only players (e.g. Opta-only cup players)
    # MUST also obey Opta co-listing veto AND positive shirt-conflict veto!
    opta_dob: list[tuple[int, str, date]] = conn.execute(
        """SELECT pi.entity_id, p.name, p.birth_date
           FROM core.provider_ids pi
           JOIN core.players p ON p.id = pi.entity_id AND p.merged_into IS NULL
           WHERE pi.entity_type = 'player' AND pi.provider = 'opta' AND pi.is_current
             AND p.birth_date IS NOT NULL AND p.name IS NOT NULL
             AND NOT EXISTS (
               SELECT 1 FROM core.provider_ids pa
               WHERE pa.entity_type = 'player' AND pa.provider = 'pitchapi' AND pa.is_current AND pa.entity_id = pi.entity_id
             )"""
    ).fetchall()
    pitch_by_dob: dict[date, list[tuple[int, str]]] = defaultdict(list)
    for pid, pname, dob in conn.execute(
        """SELECT pi.entity_id, p.name, p.birth_date
           FROM core.provider_ids pi
           JOIN core.players p ON p.id = pi.entity_id AND p.merged_into IS NULL
           WHERE pi.entity_type = 'player' AND pi.provider = 'pitchapi' AND pi.is_current
             AND p.birth_date IS NOT NULL AND p.name IS NOT NULL
             AND NOT EXISTS (
               SELECT 1 FROM core.provider_ids op
               WHERE op.entity_type = 'player' AND op.provider = 'opta' AND op.is_current AND op.entity_id = pi.entity_id
             )"""
    ).fetchall():
        if pid not in claimed_canon:
            pitch_by_dob[dob].append((pid, pname))
            player_names[pid] = pname

    dob_raw_cands: dict[int, list[int]] = {}
    dob_all_pairs: set[tuple[int, int]] = set()
    for dup_pid, dup_name, dob in opta_dob:
        if dup_pid in merge_map:
            continue
        cands = [
            cpid for cpid, cname in pitch_by_dob.get(dob, ())
            if cpid not in claimed_canon and _player_names_compatible(dup_name, cname, same_shirt=False, allow_skeleton=True)
        ]
        if cands:
            dob_raw_cands[dup_pid] = cands
            for cpid in cands:
                dob_all_pairs.add((dup_pid, cpid))

    dob_vetoed = _find_opta_colisted_pairs(conn, dob_all_pairs) | _find_shirt_conflict_pairs(conn, dob_all_pairs) | lineup_shirt_conflict
    # Two-directional ambiguity check (Astra P1 reverse_dob_repair): if 2+ Opta-only players propose the SAME canon_pid, skip ALL!
    dob_surviving: dict[int, int] = {}
    dob_canon_votes: dict[int, list[int]] = defaultdict(list)
    for dup_pid, dup_name, _dob in opta_dob:
        if dup_pid in merge_map or dup_pid not in dob_raw_cands:
            continue
        cands = [cpid for cpid in dob_raw_cands[dup_pid] if cpid not in claimed_canon and (dup_pid, cpid) not in dob_vetoed]
        if len(cands) == 1:
            dob_surviving[dup_pid] = cands[0]
            dob_canon_votes[cands[0]].append(dup_pid)
            player_names[dup_pid] = dup_name

    by_dob = 0
    for dup_pid, cpid in sorted(dob_surviving.items()):
        if len(dob_canon_votes[cpid]) != 1 or cpid in claimed_canon or dup_pid in merge_map:
            continue
        merge_map[dup_pid] = cpid
        claimed_canon.add(cpid)
        by_dob += 1

    # Step 2.4 (PN-47): Player Un-Hijack (true distinct-person hijack isolation) + Same-Person 2-Opta-Key Alias Collapse.
    # Aggregated in SQL with shirt_number > 0 so memory stays bounded on 4 GB Fargate!
    uh_stats: dict[tuple[int, int], dict] = {}
    uh_meta: dict[int, tuple[str | None, date | None, str]] = {}  # pid -> (name, dob, current_opta_key)
    uh_raw_rows = conn.execute(
        """WITH opta_only AS (
             SELECT pi.entity_id AS pid, pi.provider_key AS opta_key, p.name, p.birth_date
             FROM core.provider_ids pi
             JOIN core.players p ON p.id = pi.entity_id AND p.merged_into IS NULL
             WHERE pi.entity_type = 'player' AND pi.provider = 'opta' AND pi.is_current
               AND NOT EXISTS (
                 SELECT 1 FROM core.provider_ids pa
                 WHERE pa.entity_type = 'player' AND pa.provider = 'pitchapi' AND pa.is_current AND pa.entity_id = pi.entity_id
               )
           ),
           pitch_linked AS (
             SELECT pi.entity_id AS pid, op.provider_key AS opta_key, p.name, p.birth_date
             FROM core.provider_ids pi
             JOIN core.provider_ids op
               ON op.entity_type = 'player' AND op.provider = 'opta' AND op.is_current AND op.entity_id = pi.entity_id
             JOIN core.players p ON p.id = pi.entity_id AND p.merged_into IS NULL
             WHERE pi.entity_type = 'player' AND pi.provider = 'pitchapi' AND pi.is_current
           )
           SELECT lp1.player_id, oo.name, oo.birth_date, oo.opta_key,
                  lp2.player_id, pl.name, pl.birth_date, pl.opta_key,
                  count(*) FILTER (WHERE lp1.shirt_number = lp2.shirt_number)::int AS same_shirt,
                  count(*) FILTER (WHERE lp1.shirt_number <> lp2.shirt_number)::int AS shirt_conflict,
                  count(*) FILTER (
                    WHERE lp1.shirt_number = lp2.shirt_number
                      AND lp1.is_starter IS NOT NULL AND lp2.is_starter IS NOT NULL
                      AND coalesce(s1.minutes_played, old1.minutes_played) IS NOT NULL
                      AND s2.minutes_played IS NOT NULL
                  )::int AS slot_checked,
                  count(*) FILTER (
                    WHERE lp1.shirt_number = lp2.shirt_number
                      AND lp1.is_starter = lp2.is_starter
                      AND abs(coalesce(s1.minutes_played, old1.minutes_played) - s2.minutes_played) <= 3
                  )::int AS slot_matched,
                  array_agg(DISTINCT lp1.team_id) FILTER (
                    WHERE lp1.shirt_number = lp2.shirt_number AND lp1.team_id IS NOT NULL
                  ) AS shared_teams,
                  array_agg(DISTINCT (lp1.season_id::text || ':' || lp1.team_id::text)) FILTER (
                    WHERE lp1.shirt_number = lp2.shirt_number AND lp1.team_id IS NOT NULL
                  ) AS shared_st
           FROM core.lineup_players lp1
           JOIN opta_only oo ON oo.pid = lp1.player_id
           JOIN core.lineup_players lp2
             ON lp2.season_id = lp1.season_id AND lp2.match_id = lp1.match_id
            AND lp2.team_id = lp1.team_id AND lp2.player_id <> lp1.player_id
           JOIN pitch_linked pl ON pl.pid = lp2.player_id
           LEFT JOIN core.player_match_stats s1
             ON s1.season_id = lp1.season_id AND s1.match_id = lp1.match_id AND s1.player_id = lp1.player_id
           LEFT JOIN core.opta_lineup_details old1
             ON old1.season_id = lp1.season_id AND old1.match_id = lp1.match_id AND old1.player_id = lp1.player_id
            AND EXISTS (
              SELECT 1 FROM core.matches m
              WHERE m.season_id=old1.season_id AND m.id=old1.match_id
                AND (m.source='opta' OR EXISTS (
                  SELECT 1 FROM core.provider_ids p
                  WHERE p.entity_type='match' AND p.entity_id=m.id AND p.provider='opta' AND p.is_current))
            )
           LEFT JOIN core.player_match_stats s2
             ON s2.season_id = lp2.season_id AND s2.match_id = lp2.match_id AND s2.player_id = lp2.player_id
           WHERE lp1.season_id >= 2021
             AND lp1.shirt_number > 0 AND lp2.shirt_number > 0
             AND NOT EXISTS (
               SELECT 1 FROM core.opta_lineup_details oc
               WHERE oc.season_id = lp2.season_id AND oc.match_id = lp2.match_id AND oc.player_id = lp2.player_id
             )
           GROUP BY 1, 2, 3, 4, 5, 6, 7, 8
           HAVING count(*) FILTER (WHERE lp1.shirt_number = lp2.shirt_number) >= 2"""
    ).fetchall()

    uh_pairs = {(r[0], r[4]) for r in uh_raw_rows}
    uh_vetoed = _find_opta_colisted_pairs(conn, uh_pairs) | _find_shirt_conflict_pairs(conn, uh_pairs)
    for (
        d_pid, d_name, d_dob, k_d, c_pid, c_name, c_dob, k_h,
        same_sh, conflict_sh, slot_chk, slot_mat, shared_t_arr, shared_st_arr,
    ) in uh_raw_rows:
        if (d_pid, c_pid) in uh_vetoed:
            continue
        if d_pid in merge_map or c_pid in claimed_canon:
            continue
        player_names[d_pid] = d_name or ""
        player_names[c_pid] = c_name or ""
        uh_meta[d_pid] = (d_name, d_dob, k_d)
        uh_meta[c_pid] = (c_name, c_dob, k_h)
        st_pairs = set()
        for item in (shared_st_arr or ()):
            s_part, t_part = item.split(":", 1)
            st_pairs.add((int(s_part), int(t_part)))
        uh_stats[(d_pid, c_pid)] = {
            "same_shirt": same_sh,
            "shirt_conflict": conflict_sh,
            "slot_checked": slot_chk,
            "slot_matched": slot_mat,
            "shared_teams": set(shared_t_arr or ()),
            "shared_st": st_pairs,
            "k_d": k_d,
            "k_h": k_h,
        }

    # Prefilter candidate canon_pids for entity_names & opta_lineup_details club checks (ALL seasons!)
    uh_cand_cids = sorted({
        c_pid for (_d_pid, c_pid), st in uh_stats.items()
        if st["shirt_conflict"] == 0 and st["same_shirt"] >= 3
    })
    canon_enames_map: dict[int, list[tuple[str, str | None]]] = defaultdict(list)
    canon_opta_teams: dict[int, set[tuple[int, int]]] = defaultdict(set)
    canon_opta_cnt: Counter = Counter()
    if uh_cand_cids:
        for cid, ename, esrc in conn.execute(
            "SELECT entity_id, name, source::text FROM core.entity_names WHERE entity_type = 'player' AND entity_id = ANY(%s)",
            (uh_cand_cids,),
        ):
            if ename:
                canon_enames_map[cid].append((ename, esrc))
        for cid, sid, tid, cnt in conn.execute(
            """SELECT player_id, season_id, team_id, count(*)::int
               FROM core.opta_lineup_details
               WHERE player_id = ANY(%s) AND team_id IS NOT NULL
               GROUP BY 1, 2, 3""",
            (uh_cand_cids,),
        ):
            canon_opta_teams[cid].add((sid, tid))
            canon_opta_cnt[cid] += cnt

    def prior_targets(candidates):
        # A previous merge combined the lineups. Once the original vote counts
        # are gone, neither an alias nor a reclaim can outrank the winning key.
        ids = sorted(set(candidates))
        if not ids:
            return set()
        return {r[0] for r in conn.execute(
            "SELECT DISTINCT merged_into FROM core.players WHERE merged_into=ANY(%s)", (ids,)
        )}

    prior_owners = prior_targets(uh_cand_cids)
    uh_by_dup: dict[int, list[tuple[int, int, int, dict, str]]] = defaultdict(list)
    uh_by_canon: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    step24_quarantined: set[tuple[int, int]] = set()
    for (d_pid, c_pid), st in uh_stats.items():
        if st["shirt_conflict"] > 0 or st["same_shirt"] < 3:
            continue
        # Ensure C has ZERO opta_lineup_details on the shared (season_id, team_id) club pairs!
        if st["shared_st"] & canon_opta_teams.get(c_pid, set()):
            continue
        d_name, d_dob, _kd = uh_meta[d_pid]
        c_name, c_dob, _kh = uh_meta[c_pid]
        c_enames = canon_enames_map.get(c_pid, [])
        name_incompat = bool(d_name and c_name and not _player_names_compatible(d_name, c_name, same_shirt=True, allow_skeleton=True))
        dob_conflict = bool(d_dob is not None and c_dob is not None and abs((d_dob - c_dob).days) > 1)
        has_other_club_opta = any(tid not in st["shared_teams"] for _s, tid in canon_opta_teams.get(c_pid, set()))
        # Failed slot evidence cannot turn an unresolved namesake into a simple reclaim.
        if st["slot_checked"] < 3 or st["slot_matched"] < 0.80 * st["slot_checked"]:
            if has_other_club_opta and (d_dob is None or c_dob is None) and not name_incompat:
                step24_quarantined.add((d_pid, c_pid))
            continue
        slot_ratio = st["slot_matched"] / st["slot_checked"]
        ename_matches_d = any(
            _player_names_compatible(d_name or "", en, same_shirt=True, allow_skeleton=True)
            for en, _src in c_enames
        )
        c_name_matches_d = bool(d_name and c_name and _player_names_compatible(d_name, c_name, same_shirt=True, allow_skeleton=True))
        dob_confirmed_same = bool(d_dob is not None and c_dob is not None and abs((d_dob - c_dob).days) <= 1)

        if dob_conflict or (name_incompat and not dob_confirmed_same and (has_other_club_opta or canon_opta_cnt.get(c_pid, 0) > 0)):
            # TRUE DISTINCT-PERSON HIJACK: corroborate victim identity via preserved name OR >=5 >=90% physical slot proof!
            if not (c_name_matches_d or ename_matches_d or (st["same_shirt"] >= 5 and st["slot_matched"] >= 5 and slot_ratio >= 0.90)):
                continue
            mode = "isolate_hijack"
        elif dob_confirmed_same or (not has_other_club_opta and canon_opta_cnt.get(c_pid, 0) == 0):
            # Same person (matching DOB like Koke/Jorge Resurrección, OR zero displaced-key appearances!) -> NEVER invent a 2nd row H!
            # Collapse D -> C directly keeping BOTH Opta keys as aliases!
            if name_incompat and not (dob_confirmed_same or ename_matches_d or (st["same_shirt"] >= 5 and st["slot_matched"] >= 5 and slot_ratio >= 0.90)):
                continue
            mode = "alias_collapse"
        else:
            # Compatible name + missing DOB on one side + other-club Opta rows: inconclusive homonym vs transfer -> quarantine!
            step24_quarantined.add((d_pid, c_pid))
            continue

        score = st["same_shirt"] * 10 + st["slot_matched"]
        uh_by_dup[d_pid].append((score, c_pid, d_pid, st, mode))
        uh_by_canon[c_pid].append((score, d_pid, c_pid))

    unhijack_map: dict[int, tuple[int, dict]] = {}  # dup_pid -> (canon_pid, stats_dict) [TRUE HIJACKS ONLY!]
    alias_collapse_dups: set[int] = set()  # dup_pid where D -> C preserves BOTH Opta keys (D promoted to current, C's old key historical)
    uh_candidates = []
    for d_pid, clist in uh_by_dup.items():
        clist.sort(key=lambda x: (-x[0], x[1]))
        if len(clist) > 1 and clist[0][0] == clist[1][0]:
            continue
        score, c_pid, _dp, st, mode = clist[0]
        c_ops = sorted(uh_by_canon[c_pid], key=lambda x: (-x[0], x[1]))
        if len(c_ops) > 1 and c_ops[0][0] == c_ops[1][0]:
            continue
        if c_ops[0][1] != d_pid:
            continue
        uh_candidates.append((-score, d_pid, c_pid, st, mode))
    uh_candidates.sort()
    by_alias_collapse = 0
    for _neg, d_pid, c_pid, st, mode in uh_candidates:
        if d_pid in merge_map or c_pid in claimed_canon:
            continue
        if mode == "isolate_hijack":
            unhijack_map[d_pid] = (c_pid, st)
        else:
            if c_pid in prior_owners:
                continue
            alias_collapse_dups.add(d_pid)
            by_alias_collapse += 1
        merge_map[d_pid] = c_pid
        claimed_canon.add(c_pid)

    # Step 2.5: Same (season_id, team_id) + compatible name + non-conflicting DOB (catches players who only met across different comps of the same club-season)
    ts_raw_rows = conn.execute(
        """WITH opta_only AS (
             SELECT pi.entity_id AS pid, p.name, p.birth_date
             FROM core.provider_ids pi
             JOIN core.players p ON p.id = pi.entity_id AND p.merged_into IS NULL
             WHERE pi.entity_type = 'player' AND pi.provider = 'opta' AND pi.is_current
               AND NOT EXISTS (
                 SELECT 1 FROM core.provider_ids pa
                 WHERE pa.entity_type = 'player' AND pa.provider = 'pitchapi' AND pa.is_current AND pa.entity_id = pi.entity_id
               )
           ),
           pitch_unlinked AS (
             SELECT pi.entity_id AS pid, p.name, p.birth_date
             FROM core.provider_ids pi
             JOIN core.players p ON p.id = pi.entity_id AND p.merged_into IS NULL
             WHERE pi.entity_type = 'player' AND pi.provider = 'pitchapi' AND pi.is_current
               AND NOT EXISTS (
                 SELECT 1 FROM core.provider_ids op
                 WHERE op.entity_type = 'player' AND op.provider = 'opta' AND op.is_current AND op.entity_id = pi.entity_id
               )
           ),
           opta_ts AS (
             SELECT DISTINCT lp.season_id, lp.team_id, lp.player_id, lp.shirt_number, oo.name, oo.birth_date
             FROM core.lineup_players lp
             JOIN opta_only oo ON oo.pid = lp.player_id
             WHERE lp.season_id >= 2021 AND lp.team_id IS NOT NULL
           ),
           pitch_ts AS (
             SELECT DISTINCT lp.season_id, lp.team_id, lp.player_id, lp.shirt_number, pu.name, pu.birth_date
             FROM core.lineup_players lp
             JOIN pitch_unlinked pu ON pu.pid = lp.player_id
             WHERE lp.season_id >= 2021 AND lp.team_id IS NOT NULL
           )
           SELECT o.player_id, o.name, o.birth_date, o.shirt_number,
                  p.player_id, p.name, p.birth_date, p.shirt_number,
                  count(*)::int
           FROM opta_ts o
           JOIN pitch_ts p
             ON p.season_id = o.season_id AND p.team_id = o.team_id AND p.player_id <> o.player_id
           WHERE (o.birth_date IS NULL OR p.birth_date IS NULL OR abs(o.birth_date - p.birth_date) <= 1)
           GROUP BY 1, 2, 3, 4, 5, 6, 7, 8"""
    ).fetchall()
    ts_colisted = _find_opta_colisted_pairs(conn, {(r[0], r[4]) for r in ts_raw_rows})
    ts_votes: dict[int, Counter] = defaultdict(Counter)
    for dup_pid, dup_name, dup_dob, dup_shirt, canon_pid, canon_name, canon_dob, canon_shirt, cnt in ts_raw_rows:
        if (dup_pid, canon_pid) in ts_colisted or (dup_pid, canon_pid) in lineup_shirt_conflict:
            continue
        if dup_pid in merge_map or canon_pid in claimed_canon:
            continue
        same_shirt = _valid_same_shirt(dup_shirt, canon_shirt)
        if _player_names_compatible(dup_name or "", canon_name or "", same_shirt=same_shirt, allow_skeleton=same_shirt):
            ts_votes[dup_pid][canon_pid] += (3 if same_shirt else 1) * cnt
            player_names[dup_pid] = dup_name or ""
            player_names[canon_pid] = canon_name or ""

    ts_scored = []
    for dup_pid, v in ts_votes.items():
        top = v.most_common(2)
        if len(top) == 1 or top[0][1] > top[1][1]:
            ts_scored.append((top[0][1], dup_pid, top[0][0]))
    by_team_season = len(claim_unique_targets(ts_scored))

    # Step 2.6: Reclaim homonym mis-links (e.g. Marquinhos, Bruno Fernandes, Koke) where an Opta-only duplicate shares an
    # exact (match_id, team_id) lineup with a canonical PitchAPI player that already carries another 'opta' key from
    # a different club (zero core.opta_lineup_details rows for canon_pid on that season/team, never Opta co-listed).
    reclaim_raw_rows = conn.execute(
        """WITH opta_only AS (
             SELECT pi.entity_id AS pid, p.name, p.birth_date
             FROM core.provider_ids pi
             JOIN core.players p ON p.id = pi.entity_id AND p.merged_into IS NULL
             WHERE pi.entity_type = 'player' AND pi.provider = 'opta' AND pi.is_current
               AND NOT EXISTS (
                 SELECT 1 FROM core.provider_ids pa
                 WHERE pa.entity_type = 'player' AND pa.provider = 'pitchapi' AND pa.is_current AND pa.entity_id = pi.entity_id
               )
           ),
           pitch_linked AS (
             SELECT pi.entity_id AS pid, p.name, p.birth_date
             FROM core.provider_ids pi
             JOIN core.players p ON p.id = pi.entity_id AND p.merged_into IS NULL
             WHERE pi.entity_type = 'player' AND pi.provider = 'pitchapi' AND pi.is_current
               AND EXISTS (
                 SELECT 1 FROM core.provider_ids op
                 WHERE op.entity_type = 'player' AND op.provider = 'opta' AND op.is_current AND op.entity_id = pi.entity_id
               )
           )
           SELECT lp1.player_id, oo.name, lp1.shirt_number,
                  lp2.player_id, pl.name, lp2.shirt_number,
                  count(*)::int
           FROM core.lineup_players lp1
           JOIN opta_only oo ON oo.pid = lp1.player_id
           JOIN core.lineup_players lp2
             ON lp2.season_id = lp1.season_id AND lp2.match_id = lp1.match_id
            AND lp2.team_id = lp1.team_id AND lp2.player_id <> lp1.player_id
           JOIN pitch_linked pl ON pl.pid = lp2.player_id
           WHERE lp1.season_id >= 2021
             AND (oo.birth_date IS NULL OR pl.birth_date IS NULL OR abs(oo.birth_date - pl.birth_date) <= 1)
             AND NOT EXISTS (
               SELECT 1 FROM core.opta_lineup_details old
               WHERE old.season_id = lp1.season_id AND old.team_id = lp1.team_id AND old.player_id = lp2.player_id
             )
           GROUP BY 1, 2, 3, 4, 5, 6"""
    ).fetchall()
    prior_owners = prior_targets(r[3] for r in reclaim_raw_rows)
    reclaim_pairs = {(r[0], r[3]) for r in reclaim_raw_rows if r[3] not in prior_owners}
    reclaim_vetoed = _find_opta_colisted_pairs(conn, reclaim_pairs) | _find_shirt_conflict_pairs(conn, reclaim_pairs)
    reclaim_votes: dict[int, Counter] = defaultdict(Counter)
    reclaim_shirt_ok: set[tuple[int, int]] = set()
    reclaim_shirt_conflict: set[tuple[int, int]] = set()
    reclaim_cnt: dict[tuple[int, int], int] = defaultdict(int)
    for dup_pid, dup_name, dup_shirt, canon_pid, canon_name, canon_shirt, cnt in reclaim_raw_rows:
        if canon_pid in prior_owners or (dup_pid, canon_pid) in reclaim_vetoed or (dup_pid, canon_pid) in step24_quarantined:
            continue
        if dup_pid in merge_map or canon_pid in claimed_canon:
            continue
        if dup_shirt is not None and canon_shirt is not None and dup_shirt > 0 and canon_shirt > 0 and dup_shirt != canon_shirt:
            reclaim_shirt_conflict.add((dup_pid, canon_pid))
            continue
        same_shirt = _valid_same_shirt(dup_shirt, canon_shirt)
        if _player_names_compatible(dup_name or "", canon_name or "", same_shirt=same_shirt, allow_skeleton=same_shirt):
            reclaim_votes[dup_pid][canon_pid] += (3 if same_shirt else 1) * cnt
            reclaim_cnt[(dup_pid, canon_pid)] += cnt
            if same_shirt:
                reclaim_shirt_ok.add((dup_pid, canon_pid))
            player_names[dup_pid] = dup_name or ""
            player_names[canon_pid] = canon_name or ""

    rec_scored = []
    for dup_pid, v in reclaim_votes.items():
        filtered = Counter({cp: sc for cp, sc in v.items() if (dup_pid, cp) not in reclaim_shirt_conflict})
        if not filtered:
            continue
        top = filtered.most_common(2)
        cp = top[0][0]
        if (len(top) == 1 or top[0][1] > top[1][1]) and ((dup_pid, cp) in reclaim_shirt_ok or reclaim_cnt[(dup_pid, cp)] >= 2):
            rec_scored.append((top[0][1], dup_pid, cp))
    reclaim_dups = claim_unique_targets(rec_scored)
    by_reclaim = len(reclaim_dups)

    for dp, cp in _find_player_appearance_conflicts(conn, set(merge_map.items())):
        del merge_map[dp]
    not_found: list[list[int]] = []
    if only is not None:
        # A record that holds two persons is no plain pair: it is reported as not found, never joined here.
        merge_map = {dp: cp for dp, cp in merge_map.items() if only.get(dp) == cp and dp not in unhijack_map}
        not_found = [[dp, cp] for dp, cp in sorted(only.items()) if dp not in merge_map]
        unhijack_map, step24_quarantined = {}, set()

    # PN-39 deals with empty bench imports. A missing minute count alone
    # says nothing about the rest of a partial player sheet.
    stat_fields = [name for (name,) in conn.execute(
        """SELECT column_name FROM information_schema.columns
           WHERE table_schema='core' AND table_name='player_match_stats'
             AND column_name NOT IN ('season_id','match_id','player_id','updated_at')
           ORDER BY ordinal_position"""
    )]
    empty_stats = sql.SQL(" AND ").join(
        sql.SQL("coalesce(p.{},0)=0" if name in {"xg", "xa", "xgot", "npxg", "xgot_faced", "goals_prevented"}
                else "p.{} IS NULL").format(sql.Identifier(name))
        for name in stat_fields if name not in {"team_id", "position_id"}
    )
    empty_bench = sql.SQL("""({}) AND NOT EXISTS (
        SELECT 1 FROM core.lineup_players l
        WHERE l.season_id=p.season_id AND l.match_id=p.match_id AND l.player_id=p.player_id
          AND l.is_starter
    )""").format(empty_stats)
    phantom_pms_found = conn.execute(
        sql.SQL("SELECT count(*)::int FROM core.player_match_stats p WHERE p.season_id >= 2021 AND {}").format(empty_bench)
    ).fetchone()[0] if only is None else 0

    sample_unhijacks = [
        {
            "dup_id": dp,
            "dup_name": uh_meta[dp][0],
            "dup_dob": str(uh_meta[dp][1]) if uh_meta[dp][1] else None,
            "canon_id": cp,
            "canon_name": uh_meta[cp][0],
            "canon_dob": str(uh_meta[cp][1]) if uh_meta[cp][1] else None,
            "canon_entity_names": [en for en, _s in canon_enames_map.get(cp, [])],
            "shared_positive_shirt_matches": st["same_shirt"],
            "slot_checked": st["slot_checked"],
            "slot_matched": st["slot_matched"],
            "hijacker_opta_matches": canon_opta_cnt.get(cp, 0),
        }
        for dp, (cp, st) in list(unhijack_map.items())[:40]
    ]
    sample = [
        {"dup_id": dp, "dup_name": player_names.get(dp), "canon_id": cp, "canon_name": player_names.get(cp)}
        for dp, cp in list(merge_map.items())[:40]
    ]

    # Dry-run diagnostic for remaining stuck Opta-only duplicates sharing >= 2 positive-shirt matches with any PitchAPI player
    stuck_opta_players: list[dict] = []
    if dry_run:
        for (dp, cp), st in sorted(uh_stats.items(), key=lambda x: (-x[1]["same_shirt"], x[0])):
            if dp in merge_map or st["same_shirt"] < 2:
                continue
            d_name, d_dob, _kd = uh_meta.get(dp, (None, None, ""))
            c_name, c_dob, _kh = uh_meta.get(cp, (None, None, ""))
            if st["shirt_conflict"] > 0:
                reason = "shirt_conflict"
            elif st["slot_checked"] < 3:
                reason = "insufficient_slot_evidence"
            elif st["shared_st"] & canon_opta_teams.get(cp, set()):
                reason = "canon_has_opta_on_same_club"
            elif (dp, cp) in step24_quarantined:
                reason = "ambiguous_other_club_missing_dob"
            elif d_dob and c_dob and abs((d_dob - c_dob).days) > 1:
                reason = "dob_conflict"
            elif d_name and c_name and not _player_names_compatible(d_name, c_name, same_shirt=True, allow_skeleton=True):
                reason = "name_incompatible"
            else:
                reason = "canon_has_opta_key"
            stuck_opta_players.append({
                "dup_id": dp, "dup_name": d_name, "canon_id": cp, "canon_name": c_name,
                "shared_same_shirt": st["same_shirt"], "slot_checked": st["slot_checked"],
                "slot_matched": st["slot_matched"], "reason": reason,
            })
            if len(stuck_opta_players) >= 30:
                break

    # The collector and calculator commit separately. The redirect, not the
    # last search, determines whether a targeted recovery is still safe.
    prior = dict(conn.execute(
        """SELECT p.id,p.merged_into FROM core.players p JOIN core.players k ON k.id=p.merged_into
           WHERE p.id=ANY(%s) AND k.merged_into IS NULL ORDER BY p.id""", (sorted(only),)
    ).fetchall()) if only else {}
    confirmed = {p: keeper for p, keeper in prior.items() if only[p] == keeper}
    not_found = [pair for pair in not_found if pair[0] not in confirmed]
    summary = {
        "pairs_found": len(merge_map),
        "already_merged": [[p, keeper] for p, keeper in confirmed.items()],
        "by_lineup": by_lineup,
        "by_dob": by_dob,
        "by_team_season": by_team_season,
        "by_reclaim": by_reclaim,
        "by_alias_collapse": by_alias_collapse,
        "unhijack_found": len(unhijack_map),
        "unhijack_repaired": 0,
        "merged": 0,
        "phantom_pms_found": phantom_pms_found,
        "phantom_pms_deleted": 0,
        "agg_rows_deleted": 0,
        "match_actions_repointed": 0,
        "sample_unhijacks": sample_unhijacks,
        "sample_pairs": sample,
        "stuck_opta_players": stuck_opta_players,
        "not_found": not_found,
    }
    if dry_run:
        return summary


    # Persist quarantine reviews for inconclusive Step 2.4 cases (compatible name + missing DOB + other-club Opta rows)
    if step24_quarantined:
        with conn.transaction():
            for dp, cp in sorted(step24_quarantined):
                d_name, _dd, kd = uh_meta[dp]
                c_name, _cd, kh = uh_meta[cp]
                record_review(
                    conn, "player", "opta", kd, d_name or f"Opta {kd}", [cp, dp],
                    "UNHIJACK_INCONCLUSIVE_OTHER_CLUB",
                    context=f"canon={cp}({c_name}) canon_opta={kh} missing_dob",
                )

    if only is not None:
        # A retry may finish a previous commit, but only where the stored
        # redirect still points to the exact survivor the operator chose.
        merged_existing_ids = sorted(confirmed)
        recently_touched_players = sorted({only[p] for p in merged_existing_ids} | set(merge_map.values()))
    else:
        merged_existing_ids = [
            r[0] for r in conn.execute("SELECT id FROM core.players WHERE merged_into IS NOT NULL").fetchall()
        ]
        recently_touched_players = [
            r[0]
            for r in conn.execute(
                """SELECT DISTINCT id FROM (
                     SELECT merged_into AS id FROM core.players WHERE merged_into IS NOT NULL AND updated_at >= now() - interval '7 days'
                     UNION
                     SELECT id FROM core.players WHERE merged_into IS NULL AND updated_at >= now() - interval '1 day'
                   ) x WHERE id IS NOT NULL"""
            ).fetchall()
        ]
    if not merge_map and phantom_pms_found == 0 and not merged_existing_ids and not recently_touched_players:
        return summary


    def _rlog(step: str, **kw):
        print(json.dumps({"event": "repair_progress", "step": step, **kw}, default=str), file=sys.stderr, flush=True)

    def _bump_player_invalidation(cur, dirty_ed_ids: set[int], dirty_m_ids: set[int], dirty_p_ids: set[int], dirty_spells=()):
        # Astra R5 P1-2: Universal lock order — ops.dirty_scopes (store.dirty_scope_order in each edition) BEFORE ops.resource_versions!
        # A recent season can also be partial. Keep each player request
        # and every version bump even when a full pass would erase a club.
        complete = filter_safe_rebuild_editions(conn, dirty_ed_ids, agg_conn=calc_conn)
        scopes = sorted(
            [(e, "competition_season", None, None) for e in complete] + [(e, "player_season", p, t) for p, t, e in dirty_spells],
            key=lambda scope: (scope[0], dirty_scope_order(*scope[1:])),
        )
        if scopes:
            cur.execute(
                """INSERT INTO ops.dirty_scopes(scope_kind, player_id, team_id, competition_season_id)
                   SELECT q.kind::ops.scope_kind, q.player, q.team, q.edition
                   FROM unnest(%s::integer[], %s::text[], %s::integer[], %s::integer[]) WITH ORDINALITY AS q(edition, kind, player, team, n) ORDER BY q.n
                   ON CONFLICT (scope_kind, player_id, team_id, competition_season_id, cohort_id) DO UPDATE
                   SET revision = ops.dirty_scopes.revision + 1, queued_at = now()""",
                [list(column) for column in zip(*scopes)],
            )
        ver_pairs = sorted(
            {("home", 1)}
            | {("competition_season", e) for e in dirty_ed_ids if e}
            | {("match", m) for m in dirty_m_ids if m}
            | {("player", p) for p in dirty_p_ids if p}
        )
        if ver_pairs:
            cur.execute(
                """INSERT INTO ops.resource_versions(resource_kind, resource_id)
                   SELECT k::ops.resource_kind, i FROM unnest(%s::text[], %s::integer[]) AS t(k, i)
                   ON CONFLICT (resource_kind, resource_id) DO UPDATE
                   SET version = ops.resource_versions.version + 1, updated_at = now()""",
                ([k for k, _ in ver_pairs], [i for _, i in ver_pairs]),
            )

    # Step 2.4 Execution (PN-47): Atomically isolate each TRUE hijacker onto a clean new player row H and restore victim C's identity
    # BEFORE Steps 3-7 merge D -> C! Re-verifies merged_into IS NULL AND expected (k_h, k_d) under FOR UPDATE locks!
    isolated_hijacker_ids: list[int] = []
    hijacker_touched_matches: list[tuple[int, int, int]] = []
    skipped_unhijack_dups: set[int] = set()
    if unhijack_map:
        from .ownership import _move_match_scoped_player_facts

        t_uh = time.monotonic()
        split_seasons = [sid for sid, in conn.execute("SELECT DISTINCT season_id FROM core.competition_seasons")]
        for d_pid, (c_pid, uh_st) in sorted(unhijack_map.items()):
            shared_clubs = uh_st["shared_st"]
            exp_kh = uh_st["k_h"]
            exp_kd = uh_st["k_d"]
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL lock_timeout = '10s'")
                    cur.execute("SET LOCAL vega.allow_history_delete = 'on'")
                    # Keep the same match -> player lock order as Store.save_family.
                    c_opta_slices = cur.execute(
                        _SPLIT_APPEARANCES, {"years": split_seasons, "player": c_pid},
                    ).fetchall()
                    uh_match_ids = sorted({r[1] for r in c_opta_slices})
                    if uh_match_ids:
                        cur.execute("SELECT id FROM core.matches WHERE id=ANY(%s) ORDER BY id FOR NO KEY UPDATE", (uh_match_ids,))

                    pair_ids = sorted((c_pid, d_pid))
                    locked = {pid: profile for pid, *profile in cur.execute(
                        """SELECT id, name, birth_date, country_code, height_cm, birth_date_source_url,
                                  preferred_foot, preferred_foot_source_url
                           FROM core.players WHERE id = ANY(%s) AND merged_into IS NULL ORDER BY id FOR UPDATE""",
                        (pair_ids,),
                    )}
                    if any(pid not in locked or tuple(locked[pid][:2]) != uh_meta[pid][:2] for pid in pair_ids):
                        skipped_unhijack_dups.add(d_pid)
                        continue
                    c_name, c_dob, *c_facts = locked[c_pid]
                    d_name, d_dob, *d_facts = locked[d_pid]

                    current = {(pid, provider): key for pid, provider, key in cur.execute(
                        """SELECT entity_id, provider, provider_key FROM core.provider_ids
                           WHERE entity_type='player' AND entity_id=ANY(%s) AND is_current
                           ORDER BY entity_id, provider, provider_key FOR UPDATE""", (pair_ids,),
                    )}
                    if (current.get((c_pid, "opta")) != exp_kh or current.get((d_pid, "opta")) != exp_kd
                            or (d_pid, "pitchapi") in current or (c_pid, "pitchapi") not in current):
                        skipped_unhijack_dups.add(d_pid)
                        continue
                    k_h = exp_kh
                    for relation in ("lineup_players", "player_match_stats"):
                        cur.execute(sql.SQL("""SELECT 1 FROM core.{} WHERE season_id=ANY(%s) AND player_id=ANY(%s)
                                               ORDER BY season_id, match_id, player_id FOR UPDATE""").format(
                            sql.Identifier(relation)
                        ), (split_seasons, pair_ids))
                    old_details = cur.execute(
                        """SELECT d.player_id, d.season_id, d.team_id, d.opta_player_key
                           FROM core.opta_lineup_details d
                           JOIN core.matches m ON m.season_id=d.season_id AND m.id=d.match_id
                           WHERE d.season_id=ANY(%s) AND d.player_id=ANY(%s)
                             AND (m.source='opta' OR EXISTS (
                               SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match'
                                 AND p.entity_id=m.id AND p.provider='opta' AND p.is_current))
                           ORDER BY d.season_id, d.match_id, d.player_id FOR UPDATE OF d""",
                        (split_seasons, pair_ids),
                    ).fetchall()
                    pair = {(d_pid, c_pid)}
                    if (any((sid, tid) in shared_clubs or (key and key != k_h)
                            for pid, sid, tid, key in old_details if pid == c_pid)
                            or _find_opta_colisted_pairs(conn, pair) or _find_shirt_conflict_pairs(conn, pair)
                            or _find_player_appearance_conflicts(conn, pair)):
                        skipped_unhijack_dups.add(d_pid)
                        continue

                    # Determine victim C's restored canonical name from PitchAPI entity_names or D's bio
                    c_enames = cur.execute(
                        "SELECT name, source::text FROM core.entity_names WHERE entity_type='player' AND entity_id=%s",
                        (c_pid,),
                    ).fetchall()
                    compat_pitch_names = [
                        en for en, src in c_enames
                        if en and src == "pitchapi" and _player_names_compatible(d_name or "", en, same_shirt=True, allow_skeleton=True)
                    ]
                    compat_full_pitch = [en for en in compat_pitch_names if not _is_abbreviated_player_name(en)]
                    if compat_full_pitch:
                        restored_name = compat_full_pitch[0]
                    elif d_name and not _is_abbreviated_player_name(d_name):
                        restored_name = d_name
                    elif compat_pitch_names:
                        restored_name = compat_pitch_names[0]
                    else:
                        restored_name = d_name or c_name

                    name_was_hijacked = bool(
                        c_name and restored_name and not _player_names_compatible(c_name, restored_name, same_shirt=True, allow_skeleton=True)
                    )
                    dob_was_hijacked = bool(d_dob is not None and c_dob is not None and abs((d_dob - c_dob).days) > 1)
                    if not (name_was_hijacked or dob_was_hijacked):
                        skipped_unhijack_dups.add(d_pid)
                        continue

                    # 1. Create clean hijacker row H with C's hijacked Opta bio
                    h_name = c_name if name_was_hijacked else (c_name or f"Opta {k_h}")
                    h_pid = cur.execute(
                        """INSERT INTO core.players(name, birth_date, country_code, height_cm, birth_date_source_url,
                                                     preferred_foot, preferred_foot_source_url)
                           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                        (h_name, c_dob, *c_facts),
                    ).fetchone()[0]
                    isolated_hijacker_ids.append(h_pid)

                    # 2. Move hijacker's Opta provider_id K_h from C -> H (frees C's Opta is_current slot!)
                    cur.execute(
                        """UPDATE core.provider_ids
                           SET entity_id = %s, updated_at = now()
                           WHERE entity_type = 'player' AND provider = 'opta' AND provider_key = %s AND entity_id = %s
                             AND is_current""",
                        (h_pid, k_h, c_pid),
                    )
                    if cur.rowcount != 1:
                        raise RuntimeError("The displaced Opta player changed during repair")
                    from .reep import rebind_reep_link_key

                    rebind_reep_link_key(
                        cur, "player", "opta", k_h, h_pid, is_current=True, reason="player_unhijacked",
                    )
                    # Astra P1 external_key: clear Transfermarkt/Wikidata link ONLY if its source profile in core.provider_players
                    # does NOT identify victim restored_name (preserves verified victim external keys like Marcus West's 490024!)
                    ext_rows = cur.execute(
                        """SELECT pi.provider::text, pi.provider_key, pp.name
                           FROM core.provider_ids pi
                           LEFT JOIN core.provider_players pp
                             ON pp.provider = pi.provider AND pp.provider_key = pi.provider_key
                           WHERE pi.entity_type = 'player' AND pi.entity_id = %s
                             AND pi.provider IN ('transfermarkt', 'wikidata')""",
                        (c_pid,),
                    ).fetchall()
                    for ext_prov, ext_key, ext_name in ext_rows:
                        if ext_name and restored_name and _player_names_compatible(ext_name, restored_name, same_shirt=True, allow_skeleton=True):
                            continue
                        cur.execute(
                            "DELETE FROM core.provider_ids WHERE entity_type='player' AND provider=%s::core.provider AND provider_key=%s AND entity_id=%s",
                            (ext_prov, ext_key, c_pid),
                        )
                        rebind_reep_link_key(
                            cur, "player", ext_prov, ext_key, None, is_current=False, reason="unhijack_ext_key_deleted",
                        )

                    # One provider can own lineups while another owns events.
                    # Use the same family checks as the dedicated ownership repair.
                    joint = {(sid, mid) for sid, mid in cur.execute(
                        """SELECT season_id, match_id FROM core.lineup_players
                           WHERE season_id=ANY(%s) AND player_id=%s""", (split_seasons, d_pid),
                    )}
                    joint.update((sid, mid) for sid, mid, tid, _ in c_opta_slices if (sid, tid) in shared_clubs)
                    separate = [(sid, mid, tid, ed) for sid, mid, tid, ed in c_opta_slices if (sid, mid) not in joint]
                    games = sorted({(sid, mid) for sid, mid, _, _ in separate})
                    _move_match_scoped_player_facts(cur, c_pid, h_pid, games, [], opta_key=k_h)
                    hijacker_touched_matches.extend((sid, mid, ed) for sid, mid, _, ed in separate)
                    uh_local_eds = {ed for sid, _, _, ed in separate if ed and sid >= 2025}
                    uh_local_mids = {mid for _, mid, _, _ in separate}

                    # 5. Clean hijacker entity_names off C (moving incompatible aliases onto H) and restore C's canonical bio!
                    for en, esrc in c_enames:
                        if en and restored_name and not _player_names_compatible(en, restored_name, same_shirt=True, allow_skeleton=True):
                            cur.execute(
                                """INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source)
                                   VALUES ('player', %s, %s, lower(%s), 'source_spelling', coalesce(%s::core.provider, 'opta'::core.provider))
                                   ON CONFLICT DO NOTHING""",
                                (h_pid, en, en, esrc),
                            )
                            cur.execute(
                                "DELETE FROM core.entity_names WHERE entity_type='player' AND entity_id=%s AND name=%s",
                                (c_pid, en),
                            )
                    cur.execute(
                        """UPDATE core.players
                           SET name=%s, birth_date=%s, country_code=%s, height_cm=%s, birth_date_source_url=%s,
                               preferred_foot=%s, preferred_foot_source_url=%s, updated_at=now()
                           WHERE id=%s""",
                        (restored_name, d_dob, *d_facts, c_pid),
                    )
                    _bump_player_invalidation(
                        cur, uh_local_eds, uh_local_mids, {c_pid, h_pid},
                        {(player, tid, ed_id) for _, _, tid, ed_id in separate
                         if tid and ed_id in uh_local_eds for player in (c_pid, h_pid)},
                    )
                    summary["unhijack_repaired"] += 1
        _rlog("step2_4_unhijack_done", repaired=summary["unhijack_repaired"], seconds=round(time.monotonic() - t_uh, 1))

    # Drop any Step 2.4 pair whose lock recheck failed (concurrent repair already processed it!)
    for dp in skipped_unhijack_dups:
        merge_map.pop(dp, None)
        unhijack_map.pop(dp, None)

    # Discover all FKs referencing core.players across agg.*, core.*, ops.*
    all_fks = _load_player_fks(conn)
    agg_fks = [(s, t, c) for s, t, c in all_fks if s == "agg"]
    handled_core = {
        ("core", "players", "merged_into"),
        ("core", "lineup_players", "player_id"),
        ("core", "player_match_stats", "player_id"),
        ("core", "player_match_advanced", "player_id"),
        ("core", "player_match_half_stats", "player_id"),
        ("core", "player_physical_match", "player_id"),
        ("core", "player_heatmaps", "player_id"),
        ("core", "pass_network_nodes", "player_id"),
        ("core", "pass_network_edges", "from_player_id"),
        ("core", "pass_network_edges", "to_player_id"),
        ("core", "match_events", "player_id"),
        ("core", "match_events", "related_player_id"),
        ("core", "shots", "player_id"),
        ("core", "shots", "keeper_id"),
        ("core", "international_goals", "player_id"),
        ("core", "league_player_seasons", "player_id"),
    }
    other_core_ops_fks = [(s, t, c) for s, t, c in all_fks if s in ("core", "ops") and (s, t, c) not in handled_core]

    pairs = sorted(merge_map.items())
    touched_matches = list(hijacker_touched_matches)

    def match_scopes(dup_ids_all):
        if dup_ids_all:
            touched_matches.extend(
                conn.execute(
                    """SELECT DISTINCT x.season_id, x.match_id, m.competition_season_id
                       FROM (
                         SELECT season_id, match_id FROM core.lineup_players WHERE season_id=ANY(%s) AND player_id=ANY(%s)
                         UNION
                         SELECT season_id, match_id FROM core.player_match_stats WHERE season_id=ANY(%s) AND player_id=ANY(%s)
                       ) x
                       JOIN core.matches m ON m.id = x.match_id AND m.season_id = x.season_id""",
                    (seasons_2021, dup_ids_all, seasons_2021, dup_ids_all),
                ).fetchall()
            )
        # Each season and club of a record that leaves: the sums of the player who stays are asked for there. A past edition gets no
        # whole pass: its table can hold clubs whose matches the base no longer has (calculator.TABLE_BEHIND_SQL).
        return conn.execute(
            """SELECT DISTINCT x.player_id, x.team_id, m.competition_season_id
               FROM (
                 SELECT season_id, match_id, player_id, team_id FROM core.lineup_players WHERE season_id = ANY(%(seasons)s) AND player_id = ANY(%(left)s)
                 UNION
                 SELECT season_id, match_id, player_id, team_id FROM core.player_match_stats WHERE season_id = ANY(%(seasons)s) AND player_id = ANY(%(left)s)
               ) x
               JOIN core.matches m ON m.id = x.match_id AND m.season_id = x.season_id
               JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
               WHERE x.team_id IS NOT NULL""",
            {"left": dup_ids_all, "seasons": sorted({season for season, _, _ in touched_matches})},
        ).fetchall() if dup_ids_all else []

    # Step 3: Single-pass per season partition on core.match_actions (119M rows) using partial index (player_id IS NOT NULL)
    seasons_2021 = [r[0] for r in conn.execute("SELECT id FROM core.seasons WHERE id >= 2021 ORDER BY id").fetchall()]
    def repoint_actions(proved):
        for sid in seasons_2021:
            t_s = time.monotonic()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("DROP TABLE IF EXISTS pg_temp._panna_ma_map")
                    cur.execute("CREATE TEMP TABLE _panna_ma_map (dup_pid integer PRIMARY KEY, canon_pid integer NOT NULL) ON COMMIT DROP")
                    with cur.copy("COPY pg_temp._panna_ma_map (dup_pid, canon_pid) FROM STDIN") as copy:
                        for dp, cp in proved:
                            copy.write_row((dp, cp))
                    cur.execute("ANALYZE pg_temp._panna_ma_map")
                    cur.execute(
                        """UPDATE core.match_actions a
                           SET player_id = m.canon_pid
                           FROM pg_temp._panna_ma_map m
                           WHERE a.season_id = %s AND a.player_id IS NOT NULL AND a.player_id = m.dup_pid""",
                        (sid,),
                    )
                    n_upd = cur.rowcount or 0
                    summary["match_actions_repointed"] += n_upd
            _rlog("step4_match_actions_season", season_id=sid, repointed=n_upd, seconds=round(time.monotonic() - t_s, 1))

    live_pairs = []
    # Step 4: Repoint all remaining core.* tables, provider_ids, entity_names, mark duplicate core.players merged_into,
    # AND bump ops.resource_versions + ops.dirty_scopes IN THIS SAME COMMIT (Astra P1 #7)!
    if pairs:
        t_s = time.monotonic()
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("SET LOCAL lock_timeout = '10s'")
                # Lock all involved core.players in ascending ID order and keep only pairs where both are still active
                all_pair_pids = sorted({p for dp, cp in pairs for p in (dp, cp)})
                active = {pid: (dob, revision, fetched) for pid, dob, revision, fetched in cur.execute(
                    """SELECT id, birth_date, honours_revision, honours_fetched_at
                       FROM core.players WHERE id=ANY(%s) AND merged_into IS NULL ORDER BY id FOR UPDATE""",
                    (all_pair_pids,),
                )}
                providers = defaultdict(set)
                for pid, provider in cur.execute(
                    """SELECT entity_id, provider FROM core.provider_ids
                       WHERE entity_type='player' AND entity_id=ANY(%s) AND is_current
                       ORDER BY entity_id, provider, provider_key FOR UPDATE""",
                    (all_pair_pids,),
                ):
                    providers[pid].add(provider)
                for dp, cp in pairs:
                    if dp not in active or cp not in active:
                        continue
                    d_dob, d_revision, d_published = active[dp]
                    c_dob, c_revision, c_published = active[cp]
                    if d_dob and c_dob and abs((d_dob - c_dob).days) > 1:
                        continue
                    if "opta" not in providers[dp] or "pitchapi" in providers[dp] or "pitchapi" not in providers[cp]:
                        continue
                    if "opta" in providers[cp] and dp not in reclaim_dups and dp not in alias_collapse_dups:
                        continue
                    # Distinct published lists cannot safely share one revision or one Wikidata key.
                    if d_published and c_published and (d_revision != c_revision or not d_revision):
                        continue
                    if d_published and "wikidata" in providers[dp] and "wikidata" in providers[cp]:
                        continue
                    live_pairs.append((dp, cp))
                if live_pairs:
                    # Re-evaluate the disqualifying evidence after locking the players.
                    for relation in ("lineup_players", "player_match_stats", "opta_lineup_details"):
                        cur.execute(sql.SQL("""SELECT 1 FROM core.{} WHERE season_id=ANY(%s) AND player_id=ANY(%s)
                                               ORDER BY season_id, match_id, player_id FOR UPDATE""").format(
                            sql.Identifier(relation)
                        ), (seasons_2021, all_pair_pids))
                    possible = set(live_pairs)
                    refused = (_find_opta_colisted_pairs(conn, possible)
                               | _find_shirt_conflict_pairs(conn, possible)
                               | _find_player_appearance_conflicts(conn, possible))
                    live_pairs = [pair for pair in live_pairs if pair not in refused]
                if nightly and live_pairs:
                    from .player_doubles import find_player_doubles

                    current, _ = find_player_doubles(conn)
                    live_pairs = [(dp, cp) for dp, cp in live_pairs if current.get(dp) == cp]
                if only is not None:
                    lost = set(pairs) - set(live_pairs)
                    summary["not_found"].extend([dp, cp] for dp, cp in sorted(lost))
                if not live_pairs:
                    summary["merged"] = 0
                else:
                    spells_left = match_scopes([dp for dp, _ in live_pairs])
                    # An action belongs to the redirect. Roll it back on any later veto.
                    repoint_actions(live_pairs)
                    cur.execute("DROP TABLE IF EXISTS pg_temp._panna_merge_map")
                    cur.execute(
                        """CREATE TEMP TABLE _panna_merge_map (
                             dup_pid integer PRIMARY KEY,
                             canon_pid integer NOT NULL,
                             reclaim_opta boolean NOT NULL DEFAULT false,
                             promote_opta_alias boolean NOT NULL DEFAULT false
                           ) ON COMMIT DROP"""
                    )
                    with cur.copy("COPY pg_temp._panna_merge_map (dup_pid, canon_pid, reclaim_opta, promote_opta_alias) FROM STDIN") as copy:
                        for dp, cp in live_pairs:
                            copy.write_row((dp, cp, dp in reclaim_dups, dp in alias_collapse_dups))
                    cur.execute("ANALYZE pg_temp._panna_merge_map")

                    # 5a-pre: Preserve demonstrably issued native p_v* markers BEFORE rebinding provider_ids (PN-52/PN-56l)!
                    if cur.execute("SELECT to_regclass('core.player_native_aliases') IS NOT NULL").fetchone()[0]:
                        cur.execute(
                            """INSERT INTO core.player_native_aliases(player_id)
                               SELECT m.dup_pid FROM pg_temp._panna_merge_map m
                               WHERE NOT EXISTS (
                                 SELECT 1 FROM core.provider_ids pi
                                 WHERE pi.entity_type = 'player' AND pi.provider = 'pitchapi' AND pi.entity_id = m.dup_pid AND pi.is_current
                               )
                               UNION
                               SELECT m.canon_pid FROM pg_temp._panna_merge_map m
                               WHERE NOT EXISTS (
                                 SELECT 1 FROM core.provider_ids pi
                                 WHERE pi.entity_type = 'player' AND pi.provider = 'pitchapi' AND pi.entity_id = m.canon_pid AND pi.is_current
                               )
                                 AND EXISTS (
                                   SELECT 1 FROM core.provider_ids pd
                                   WHERE pd.entity_type = 'player' AND pd.provider = 'pitchapi' AND pd.entity_id = m.dup_pid AND pd.is_current
                                 )
                               ON CONFLICT DO NOTHING"""
                        )

                    # 5a. core.provider_ids:
                    # - For homonym reclaims & same-person 2-Opta-key alias collapse: DEMOTE canon_pid's prior Opta key
                    #   to is_current=false (NEVER delete it — preserves Morgan Bell's prior key as a historical resolving alias!),
                    #   so dup_pid's active key becomes is_current=true on canon_pid!
                    # - For all other merges: demote conflicting dup_pid keys to is_current=false before repointing entity_id.
                    t_sub = time.monotonic()
                    cur.execute(
                        """UPDATE core.provider_ids c
                           SET is_current = false, updated_at = now()
                           FROM pg_temp._panna_merge_map m
                           WHERE (m.reclaim_opta OR m.promote_opta_alias)
                             AND c.entity_type = 'player' AND c.provider = 'opta'
                             AND c.entity_id = m.canon_pid AND c.is_current"""
                    )
                    cur.execute(
                        """UPDATE core.provider_ids d
                           SET is_current = false, updated_at = now()
                           FROM pg_temp._panna_merge_map m
                           WHERE d.entity_type = 'player' AND d.entity_id = m.dup_pid AND d.is_current
                             AND EXISTS (
                               SELECT 1 FROM core.provider_ids c
                               WHERE c.entity_type = 'player' AND c.provider = d.provider AND c.entity_id = m.canon_pid AND c.is_current
                             )"""
                    )
                    cur.execute(
                        """UPDATE core.provider_ids p
                           SET entity_id = m.canon_pid, updated_at = now()
                           FROM pg_temp._panna_merge_map m
                           WHERE p.entity_type = 'player' AND p.entity_id = m.dup_pid"""
                    )
                    rebound = cur.rowcount
                    for dp_r, cp_r in live_pairs:
                        _rebind_reep_links_safe(cur, "player", int(dp_r), int(cp_r), reason="player_merged")
                    _rlog("step5a_provider_ids", rebound=rebound, seconds=round(time.monotonic() - t_sub, 1))

                    # 5b. core.entity_names: keep distinct duplicate spellings as aliases on canon_pid
                    t_sub = time.monotonic()
                    cur.execute(
                        """INSERT INTO core.entity_names
                           (entity_type, entity_id, name, normalized, kind, valid_from, valid_to, source)
                           SELECT n.entity_type, m.canon_pid, n.name, n.normalized, n.kind,
                                  n.valid_from, n.valid_to, n.source
                           FROM pg_temp._panna_merge_map m
                           JOIN core.entity_names n ON n.entity_type='player' AND n.entity_id=m.dup_pid
                           ON CONFLICT DO NOTHING"""
                    )
                    cur.execute(
                        """INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source)
                           SELECT 'player'::core.entity_type, m.canon_pid, dp.name, lower(dp.name), 'source_spelling', 'opta'
                           FROM pg_temp._panna_merge_map m
                           JOIN core.players dp ON dp.id = m.dup_pid
                           JOIN core.players cp ON cp.id = m.canon_pid
                           WHERE dp.name IS NOT NULL AND dp.name <> coalesce(cp.name, '')
                           ON CONFLICT DO NOTHING"""
                    )
                    cur.execute(
                        """DELETE FROM core.entity_names e
                           USING pg_temp._panna_merge_map m
                           WHERE e.entity_type = 'player' AND e.entity_id = m.dup_pid"""
                    )
                    _rlog("step5b_entity_names", seconds=round(time.monotonic() - t_sub, 1))

                    # PitchAPI zeros are measurements. Fill only missing values,
                    # including minutes and actions that came in on the second sheet.
                    t_sub = time.monotonic()
                    fields = [sql.Identifier(field) for field in stat_fields]
                    cur.execute(
                        sql.SQL("""UPDATE core.player_match_stats c SET {fill}
                            FROM pg_temp._panna_merge_map m
                            JOIN core.player_match_stats d ON d.player_id=m.dup_pid
                            WHERE c.season_id=ANY(%s) AND d.season_id=ANY(%s)
                              AND c.season_id=d.season_id AND c.match_id=d.match_id
                              AND c.player_id=m.canon_pid AND ({missing})""").format(
                            fill=sql.SQL(", ").join(sql.SQL("{f}=coalesce(c.{f},d.{f})").format(f=f) for f in fields),
                            missing=sql.SQL(" OR ").join(sql.SQL("(c.{f} IS NULL AND d.{f} IS NOT NULL)").format(f=f)
                                                         for f in fields),
                        ),
                        (seasons_2021, seasons_2021),
                    )
                    for tbl in (
                        "lineup_players",
                        "player_match_stats",
                        "player_match_advanced",
                        "player_physical_match",
                        "player_heatmaps",
                        "pass_network_nodes",
                    ):
                        cur.execute(
                            sql.SQL(
                                """DELETE FROM core.{t} d
                                   USING pg_temp._panna_merge_map m
                                   WHERE d.player_id = m.dup_pid
                                     AND EXISTS (
                                       SELECT 1 FROM core.{t} c
                                       WHERE c.season_id = d.season_id AND c.match_id = d.match_id AND c.player_id = m.canon_pid
                                     )"""
                            ).format(t=sql.Identifier(tbl))
                        )
                        cur.execute(
                            sql.SQL(
                                """UPDATE core.{t} d
                                   SET player_id = m.canon_pid
                                   FROM pg_temp._panna_merge_map m
                                   WHERE d.player_id = m.dup_pid"""
                            ).format(t=sql.Identifier(tbl))
                        )
                    # player_match_half_stats has PK (season_id, match_id, player_id, period)
                    cur.execute(
                        """DELETE FROM core.player_match_half_stats d
                           USING pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid
                             AND EXISTS (
                               SELECT 1 FROM core.player_match_half_stats c
                               WHERE c.season_id = d.season_id AND c.match_id = d.match_id
                                 AND c.player_id = m.canon_pid AND c.period = d.period
                             )"""
                    )
                    cur.execute(
                        """UPDATE core.player_match_half_stats d
                           SET player_id = m.canon_pid
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid"""
                    )
                    # pass_network_edges has PK (season_id, match_id, from_player_id, to_player_id)
                    cur.execute(
                        """DELETE FROM core.pass_network_edges d
                           USING pg_temp._panna_merge_map m
                           WHERE d.from_player_id = m.dup_pid
                             AND (
                               d.to_player_id = m.canon_pid
                               OR EXISTS (
                                 SELECT 1 FROM core.pass_network_edges c
                                 WHERE c.season_id = d.season_id AND c.match_id = d.match_id
                                   AND c.from_player_id = m.canon_pid AND c.to_player_id = d.to_player_id
                               )
                             )"""
                    )
                    cur.execute(
                        """UPDATE core.pass_network_edges d
                           SET from_player_id = m.canon_pid
                           FROM pg_temp._panna_merge_map m
                           WHERE d.from_player_id = m.dup_pid"""
                    )
                    cur.execute(
                        """DELETE FROM core.pass_network_edges d
                           USING pg_temp._panna_merge_map m
                           WHERE d.to_player_id = m.dup_pid
                             AND (
                               d.from_player_id = m.canon_pid
                               OR EXISTS (
                                 SELECT 1 FROM core.pass_network_edges c
                                 WHERE c.season_id = d.season_id AND c.match_id = d.match_id
                                   AND c.from_player_id = d.from_player_id AND c.to_player_id = m.canon_pid
                               )
                             )"""
                    )
                    cur.execute(
                        """UPDATE core.pass_network_edges d
                           SET to_player_id = m.canon_pid
                           FROM pg_temp._panna_merge_map m
                           WHERE d.to_player_id = m.dup_pid"""
                    )
                    _rlog("step5c_pitch_tables", seconds=round(time.monotonic() - t_sub, 1))

                    # 5d. Opta/FBref/Understat per-match tables: keep Opta/FBref/Understat data on canon_pid
                    t_sub = time.monotonic()
                    for tbl in (
                        "opta_player_match_extra",
                        "opta_player_xmetrics",
                        "opta_lineup_details",
                        "opta_shot_aggregates",
                        "fbref_player_match_stats",
                        "understat_player_match_stats",
                    ):
                        cur.execute(
                            sql.SQL(
                                """DELETE FROM core.{t} d
                                   USING pg_temp._panna_merge_map m
                                   WHERE d.player_id = m.dup_pid
                                     AND EXISTS (
                                       SELECT 1 FROM core.{t} c
                                       WHERE c.season_id = d.season_id AND c.match_id = d.match_id AND c.player_id = m.canon_pid
                                     )"""
                            ).format(t=sql.Identifier(tbl))
                        )
                        cur.execute(
                            sql.SQL(
                                """UPDATE core.{t} d
                                   SET player_id = m.canon_pid
                                   FROM pg_temp._panna_merge_map m
                                   WHERE d.player_id = m.dup_pid"""
                            ).format(t=sql.Identifier(tbl))
                        )
                    _rlog("step5d_opta_tables", seconds=round(time.monotonic() - t_sub, 1))

                    # 5e. Events, shots, international_goals & league_player_seasons (repoint, never drop history!)
                    t_sub = time.monotonic()
                    for tbl, col in (
                        ("match_events", "player_id"),
                        ("match_events", "related_player_id"),
                        ("shots", "player_id"),
                        ("shots", "keeper_id"),
                        ("fbref_shots", "player_id"),
                        ("understat_shots", "player_id"),
                    ):
                        cur.execute(
                            sql.SQL(
                                """UPDATE core.{t} d
                                   SET {c} = m.canon_pid
                                   FROM pg_temp._panna_merge_map m
                                   WHERE d.{c} = m.dup_pid"""
                            ).format(t=sql.Identifier(tbl), c=sql.Identifier(col))
                        )
                    cur.execute(
                        """UPDATE core.international_goals d
                           SET player_id = m.canon_pid, updated_at = now()
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid"""
                    )
                    cur.execute(
                        """UPDATE core.league_player_seasons d
                           SET player_id = m.canon_pid
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid"""
                    )
                    _rlog("step5e_events_shots", seconds=round(time.monotonic() - t_sub, 1))

                    # 5f. Preserve non-conflicting player history onto canon_pid (Transfermarkt + injuries/suspensions/honours/caps/nationalities/career),
                    # then clean remaining conflicts & core/ops FKs (Astra P0 injury_history!)
                    t_sub = time.monotonic()
                    cur.execute(
                        """UPDATE core.player_injuries d
                           SET player_id = m.canon_pid, updated_at = now()
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid"""
                    )
                    cur.execute(
                        """UPDATE core.player_suspensions d
                           SET player_id = m.canon_pid, updated_at = now()
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid"""
                    )
                    cur.execute(
                        """UPDATE core.player_honours d
                           SET player_id = m.canon_pid
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid
                             AND NOT EXISTS (
                               SELECT 1 FROM core.player_honours c
                               WHERE c.player_id = m.canon_pid AND c.competition_id = d.competition_id
                                 AND c.season_id = d.season_id AND c.honour = d.honour
                             )"""
                    )
                    cur.execute(
                        """UPDATE core.players c
                           SET honours_source_url=d.honours_source_url, honours_revision=d.honours_revision,
                               honours_fetched_at=d.honours_fetched_at, honours_checked_at=d.honours_checked_at
                           FROM pg_temp._panna_merge_map m JOIN core.players d ON d.id=m.dup_pid
                           WHERE c.id=m.canon_pid AND d.honours_fetched_at IS NOT NULL
                             AND c.honours_fetched_at IS NULL"""
                    )
                    cur.execute(
                        """UPDATE core.player_honour_titles d
                           SET player_id = m.canon_pid
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid
                             AND NOT EXISTS (
                               SELECT 1 FROM core.player_honour_titles c
                               WHERE c.player_id = m.canon_pid AND c.seq = d.seq
                             )"""
                    )
                    cur.execute(
                        """UPDATE core.player_national_caps d
                           SET player_id = m.canon_pid
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid
                             AND NOT EXISTS (
                               SELECT 1 FROM core.player_national_caps c
                               WHERE c.player_id = m.canon_pid AND c.team_id = d.team_id AND c.as_of = d.as_of
                             )"""
                    )
                    cur.execute(
                        """UPDATE core.player_nationalities d
                           SET player_id = m.canon_pid
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid
                             AND NOT EXISTS (
                               SELECT 1 FROM core.player_nationalities c
                               WHERE c.player_id = m.canon_pid AND c.country_code = d.country_code
                             )"""
                    )
                    cur.execute(
                        """UPDATE core.player_career_seasons d
                           SET player_id = m.canon_pid
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid
                             AND NOT EXISTS (
                               SELECT 1 FROM core.player_career_seasons c
                               WHERE c.player_id = m.canon_pid AND c.season_label = d.season_label
                                 AND c.team_id = d.team_id AND c.competition_name = d.competition_name
                             )"""
                    )
                    cur.execute(
                        """UPDATE core.player_contracts d
                           SET player_id = m.canon_pid, updated_at = now()
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid
                             AND NOT EXISTS (
                               SELECT 1 FROM core.player_contracts c
                               WHERE c.player_id = m.canon_pid AND c.team_id = d.team_id AND c.start_date = d.start_date
                             )"""
                    )
                    cur.execute(
                        """UPDATE core.player_market_values d
                           SET player_id = m.canon_pid, updated_at = now()
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid
                             AND NOT EXISTS (
                               SELECT 1 FROM core.player_market_values c
                               WHERE c.player_id = m.canon_pid AND c.valued_at = d.valued_at AND c.source = d.source
                             )"""
                    )
                    from .ownership import _copy_transfer_absences

                    _copy_transfer_absences(cur, live_pairs)
                    cur.execute(
                        """UPDATE core.player_transfers d
                           SET player_id = m.canon_pid, updated_at = now()
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid
                             AND NOT (
                               d.source = 'transfermarkt' AND d.source_key IS NOT NULL AND EXISTS (
                                 SELECT 1 FROM core.player_transfers c
                                 WHERE c.player_id = m.canon_pid AND c.source = 'transfermarkt' AND c.source_key = d.source_key
                               )
                             )"""
                    )
                    cur.execute(
                        """UPDATE core.player_fact_observations d
                           SET player_id = m.canon_pid
                           FROM pg_temp._panna_merge_map m
                           WHERE d.player_id = m.dup_pid
                             AND NOT EXISTS (
                               SELECT 1 FROM core.player_fact_observations c
                               WHERE c.source = d.source AND c.player_id = m.canon_pid
                             )"""
                    )
                    cur.execute("SET LOCAL vega.allow_history_delete = 'on'")
                    for schema, tbl, col in other_core_ops_fks:
                        if (schema, tbl) == ("core", "player_native_aliases"):
                            continue
                        cur.execute(
                            sql.SQL("DELETE FROM {}.{} d USING pg_temp._panna_merge_map m WHERE d.{} = m.dup_pid").format(
                                sql.Identifier(schema), sql.Identifier(tbl), sql.Identifier(col)
                            )
                        )
                    _rlog("step5f_other_fks", tables=len(other_core_ops_fks), seconds=round(time.monotonic() - t_sub, 1))

                    # 5g. Enrich canonical bio where NULL (never touch photo_asset_id, position_id, or fuller name)
                    t_sub = time.monotonic()
                    cur.execute(
                        """UPDATE core.players c
                           SET birth_date = coalesce(c.birth_date, d.birth_date),
                               country_code = coalesce(c.country_code, d.country_code),
                               height_cm = coalesce(c.height_cm, d.height_cm),
                               updated_at = now()
                           FROM pg_temp._panna_merge_map m
                           JOIN core.players d ON d.id = m.dup_pid
                           WHERE c.id = m.canon_pid"""
                    )
                    _rlog("step5g_bio_enrich", seconds=round(time.monotonic() - t_sub, 1))

                    # 5h. Mark duplicate core.players rows merged_into canon_pid (193_player_merges.sql, mirroring 094 for teams)
                    t_sub = time.monotonic()
                    cur.execute(
                        """UPDATE core.players p
                           SET merged_into = m.canon_pid, updated_at = now()
                           FROM pg_temp._panna_merge_map m
                           WHERE p.merged_into = m.dup_pid"""
                    )
                    cur.execute(
                        """UPDATE core.players p
                           SET merged_into = m.canon_pid, updated_at = now()
                           FROM pg_temp._panna_merge_map m
                           WHERE p.id = m.dup_pid"""
                    )
                    summary["merged"] = cur.rowcount or 0
                    _rlog("step5h_merged_into", merged=summary["merged"], seconds=round(time.monotonic() - t_sub, 1))

                    # 5i. Atomically bump resource versions & dirty scopes INSIDE core commit so crash before agg never loses invalidation!
                    dirty_editions = {ed for s, _, ed in touched_matches if ed and s >= 2025}
                    dirty_mids = {m for _, m, _ in touched_matches}
                    joined = dict(live_pairs)
                    if dirty_mids:
                        # The historical power and grade jobs watch finished matches, not the dirty list.
                        cur.execute("""UPDATE core.matches SET updated_at=now()
                                       WHERE id=ANY(%s) AND status='finished'""", (sorted(dirty_mids),))
                    _bump_player_invalidation(
                        cur, dirty_editions, dirty_mids, set(joined.values()) | set(isolated_hijacker_ids),
                        {(joined[dp], team, ed) for dp, team, ed in spells_left if dp in joined},
                    )
                    if only is not None:
                        # Commit the cleanup request with the redirect. A dead worker
                        # cannot leave the next night with no candidate to finish.
                        cur.execute(
                            """INSERT INTO ops.panna_sync_state(release_tag, asset_name, status, updated_at)
                               SELECT %s, dup_pid || ':' || canon_pid, 'pending', now()
                               FROM pg_temp._panna_merge_map
                               ON CONFLICT (release_tag,asset_name) DO NOTHING""", (_PLAYER_CLEANUP,)
                        )
                        confirmed.update(joined)
        _rlog("step5_core_done", merged=summary["merged"], seconds=round(time.monotonic() - t_s, 1))

    # Step 5: Delete phantom bench rows in core.player_match_stats (PN-39) per season partition
    for sid in seasons_2021 if only is None else ():
        t_s = time.monotonic()
        with conn.transaction():
            del_res = conn.execute(
                sql.SQL("DELETE FROM core.player_match_stats p WHERE p.season_id=%s AND {}").format(empty_bench),
                (sid,),
            )
            n_del = del_res.rowcount or 0
            summary["phantom_pms_deleted"] += n_del
        if n_del:
            _rlog("step6_phantom_season", season_id=sid, deleted=n_del, seconds=round(time.monotonic() - t_s, 1))

    # Step 6: Self-healing agg.* cleanup AFTER core.* commits (runs for newly merged, un-hijacked victims/hijackers,
    # prior merged_into rows, AND orphan grades on recently touched players if a previous run crashed between core & calc!)
    unhijacked_canon_ids = [cp for cp, _st in unhijack_map.values()]
    removed = {dp for dp, cp in live_pairs} | set(merged_existing_ids)
    agg_cleanup_ids = sorted(removed | set(unhijacked_canon_ids) | set(isolated_hijacker_ids))
    orphan_check_ids = sorted((set(recently_touched_players) - set(merge_map.values()))
                              | {cp for _, cp in live_pairs} | set(unhijacked_canon_ids))
    if only is not None:
        agg_cleanup_ids = sorted(confirmed)
        orphan_check_ids = sorted(set(confirmed.values()))
    can_del_agg = False
    agg_target = calc_conn or conn
    if agg_cleanup_ids or orphan_check_ids:
        has_agg_schema = agg_target.execute(
            "SELECT has_schema_privilege(current_user, 'agg', 'USAGE')"
        ).fetchone()[0]
        can_del_agg = bool(has_agg_schema) and agg_target.execute(
            "SELECT has_table_privilege(current_user, 'agg.player_match_grades', 'DELETE')"
        ).fetchone()[0]
    if (agg_cleanup_ids or orphan_check_ids) and can_del_agg:
        t_s = time.monotonic()
        from .ownership import (
            _merge_player_grades_tx, _pending_grade_holds, _pk_order_sql,
            _project_player_rounds, _run_agg_tx_with_retry,
        )

        def clean_statistics():
            # Match the calculator's order. Take the edition locks *before*
            # deleting any list or season row, even on a cleanup-only replay.
            deleted = 0
            editions = {ed for _, _, ed in touched_matches if ed}
            if agg_cleanup_ids:
                editions.update(ed for ed, in agg_target.execute(
                    """SELECT competition_season_id FROM agg.player_season_stats WHERE player_id=ANY(%s)
                       UNION SELECT competition_season_id FROM agg.player_list_editions WHERE player_id=ANY(%s)""",
                    (agg_cleanup_ids, agg_cleanup_ids),
                ))
            for ed in sorted(editions):
                agg_target.execute("SELECT pg_advisory_xact_lock(92002, %s)", (ed,))
            stale_arrival_mids: list[tuple[int, int]] = []
            if agg_cleanup_ids:
                stale_arrival_mids.extend(
                    agg_target.execute(
                        """SELECT DISTINCT season_id, match_id
                           FROM agg.player_match_grades
                           WHERE season_id >= 2025 AND player_id = ANY(%s)""",
                        (agg_cleanup_ids,),
                    ).fetchall()
                )
                if redirects:
                    players = sorted(set(redirects) | set(redirects.values()))
                    _, discarded = _merge_player_grades_tx(
                        agg_target, sorted(redirects), redirects, _pending_grade_holds(conn), {},
                        {"graded_at", "first_z"}, _pk_order_sql(["season_id", "match_id", "player_id"], "g"),
                    )
                    deleted += len(discarded)
                    for table, field in (("round_teams", "slot"), ("round_season_race", "rank")):
                        deleted += len(_project_player_rounds(
                            agg_target, players, sql.Identifier(table), sql.Identifier(field),
                            _pk_order_sql(["competition_season_id", "round_key", field], "t"),
                        ))
                for schema, tbl, col in agg_fks:
                    if tbl in {"player_match_grades", "round_teams", "round_season_race"}:
                        continue
                    res = agg_target.execute(
                        sql.SQL("DELETE FROM {}.{} WHERE {} = ANY(%s)").format(
                            sql.Identifier(schema), sql.Identifier(tbl), sql.Identifier(col)
                        ),
                        (agg_cleanup_ids,),
                    )
                    deleted += res.rowcount or 0
            # Retry-safe self-healing (Astra P1 #7): purge any stale match grade OR edition grade on a recently touched
            # canonical player after an interruption between core commit and calc cleanup!
            if orphan_check_ids:
                orphan_rows = agg_target.execute(
                    """DELETE FROM agg.player_match_grades pmg
                       WHERE pmg.season_id >= 2021
                         AND pmg.player_id = ANY(%s)
                         AND NOT EXISTS (
                           SELECT 1 FROM core.lineup_players lp
                           WHERE lp.season_id = pmg.season_id AND lp.match_id = pmg.match_id AND lp.player_id = pmg.player_id
                         )
                         AND NOT EXISTS (
                           SELECT 1 FROM core.player_match_stats pms
                           WHERE pms.season_id = pmg.season_id AND pms.match_id = pmg.match_id AND pms.player_id = pmg.player_id
                         )
                       RETURNING pmg.season_id, pmg.match_id""",
                    (orphan_check_ids,),
                ).fetchall()
                deleted += len(orphan_rows)
                stale_arrival_mids.extend((s, m) for s, m in orphan_rows if s >= 2025)

                # Also purge stale agg.player_grade_editions for recently touched players on queued dirty editions!
                dirty_cs_ids = [
                    r[0]
                    for r in conn.execute(
                        "SELECT DISTINCT competition_season_id FROM ops.dirty_scopes WHERE scope_kind = 'competition_season' AND competition_season_id IS NOT NULL"
                    ).fetchall()
                ]
                if dirty_cs_ids:
                    res_ed = agg_target.execute(
                        """DELETE FROM agg.player_grade_editions
                           WHERE player_id = ANY(%s) AND competition_season_id = ANY(%s)""",
                        (orphan_check_ids, dirty_cs_ids),
                    )
                    deleted += res_ed.rowcount or 0

            recent_mids = sorted(
                {(s, m) for s, m, _ in touched_matches if s >= 2025}
                | {(int(s), int(m)) for s, m in stale_arrival_mids}
            )
            if recent_mids:
                arrivals = agg_target.execute(
                    """DELETE FROM agg.match_grade_arrivals
                       WHERE (season_id, match_id) IN (SELECT * FROM unnest(%s::smallint[], %s::integer[]))""",
                    ([x[0] for x in recent_mids], [x[1] for x in recent_mids]),
                )
                deleted += arrivals.rowcount
            return deleted

        # Only the collector can lock core identities. Keep the redirects
        # stable until the calculator commits and the recovery request clears.
        with conn.transaction():
            # Re-read committed redirects on retries. Active players in a split
            # can have unrelated closed rounds and grades that must stay frozen.
            redirects = dict(conn.execute(
                """SELECT p.id, k.id FROM core.players p JOIN core.players k ON k.id=p.merged_into
                   WHERE p.id=ANY(%s) AND k.merged_into IS NULL ORDER BY p.id FOR SHARE OF p,k""",
                (agg_cleanup_ids,),
            ).fetchall())
            if only is not None and redirects != confirmed:
                raise ValueError("the owner of a pending player cleanup has changed")
            ok, deleted = _run_agg_tx_with_retry(agg_target, clean_statistics, label="player_merge_statistics")
            if not ok:
                raise RuntimeError("player statistics cleanup could not commit after retries")
            summary["agg_rows_deleted"] += deleted
            if confirmed:
                conn.execute(
                    """DELETE FROM ops.panna_sync_state WHERE release_tag=%s AND asset_name=ANY(%s) AND status='pending'""",
                    (_PLAYER_CLEANUP, [f"{p}:{keeper}" for p, keeper in confirmed.items()]),
                )
        _rlog("step7_agg_done", deleted=summary["agg_rows_deleted"], seconds=round(time.monotonic() - t_s, 1))

    return summary



def _incompatible_player_merges(conn, rows):
    """Undo only a contradiction. A merge consolidates the two lineups into one."""
    disputed = []
    possible_aliases = {}
    for pair in rows:
        duplicate, old_name, born, keeper, name, birthday = pair
        if born and birthday and abs((born - birthday).days) > 1:
            disputed.append(pair)
        elif not _player_names_compatible(old_name, name):
            disputed.append(pair)
            # A spelling recorded during the merge can be a transliteration or
            # a single-name nickname. A conflicting date always wins above.
            if (_player_names_compatible(old_name, name, same_shirt=True)
                    or min(len(_name_tokens(old_name)), len(_name_tokens(name))) == 1):
                possible_aliases[duplicate] = (keeper, old_name)
    if not possible_aliases:
        return disputed
    keepers, spellings = zip(*possible_aliases.values())
    seasons = [sid for sid, in conn.execute("SELECT DISTINCT season_id FROM core.competition_seasons")]
    retained = set(conn.execute(
        """SELECT DISTINCT n.entity_id, n.name
           FROM core.entity_names n
           JOIN unnest(%s::integer[],%s::text[]) AS v(player, alias)
             ON n.entity_id=v.player AND n.name=v.alias
           WHERE n.entity_type='player' AND n.kind='source_spelling' AND n.source='opta'
             AND EXISTS (
               SELECT 1 FROM core.lineup_players l
               WHERE l.season_id=ANY(%s) AND l.player_id=n.entity_id AND l.shirt_number>0
               GROUP BY l.team_id, l.shirt_number HAVING count(DISTINCT l.match_id)>=2
             )""", (list(keepers), list(spellings), seasons)).fetchall())
    return [pair for pair in disputed if possible_aliases.get(pair[0]) not in retained]


@guarded_repair
def unmerge_incompatible_merges(
    conn,
    *,
    since: str = "2026-11-30T10:00:00Z",
    dry_run: bool = False,
    opta_players_path: Path | None = None,
) -> dict:
    """Safely unmerge rows with incompatible names or conflicting birth_date merged after `since` (PN-46 / Claude R5 P1-2).

    Identifies wrongly merged Opta keys from real production sources (`opta_players.parquet` bios,
    `core.opta_lineup_details.opta_player_key`, `ops.identity_review`, with `core.provider_players` as fallback)
    while NEVER wiping unrelated current or historical Opta keys on `canon_pid`.
    """
    got_lock = False
    if not dry_run:
        got_lock = bool(
            conn.execute("SELECT pg_try_advisory_lock(hashtextextended('vega_v2_panna_sync', 0))").fetchone()[0]
        )
        if not got_lock:
            return {"since": since, "checked": 0, "found": 0, "unmerged": 0, "opta_links_reset": 0, "sample_pairs": [], "status": "locked"}
    try:
        rows = conn.execute(
            """SELECT dp.id, dp.name, dp.birth_date, cp.id, cp.name, cp.birth_date
               FROM core.players dp
               JOIN core.players cp ON cp.id = dp.merged_into
               WHERE dp.merged_into IS NOT NULL AND dp.updated_at >= %s::timestamptz
               ORDER BY dp.id""",
            (since,),
        ).fetchall()
        bad = _incompatible_player_merges(conn, rows)
        summary = {
            "since": since,
            "checked": len(rows),
            "found": len(bad),
            "unmerged": 0,
            "opta_links_reset": 0,
            "sample_pairs": [
                {"dup_id": dp_id, "dup_name": dp_name, "canon_id": cp_id, "canon_name": cp_name}
                for dp_id, dp_name, _dd, cp_id, cp_name, _cd in bad[:30]
            ],
        }
        if dry_run or not bad:
            return summary

        # Load optional opta_players.parquet bios outside the write transaction (Claude R5 P1-2)
        opta_bio_by_key: dict[str, tuple[list[str], date | None]] = {}
        if opta_players_path is not None and Path(opta_players_path).exists():
            import pyarrow.parquet as pq

            pf = pq.ParquetFile(opta_players_path)
            avail = set(pf.schema_arrow.names)
            cols = [c for c in ("player_id", "player_name", "first_name", "last_name", "dob") if c in avail]
            if "player_id" in cols:
                for batch in pf.iter_batches(batch_size=100_000, columns=cols):
                    d = batch.to_pydict()
                    n = len(d["player_id"])
                    for i in range(n):
                        okey = safe_str(d["player_id"][i])
                        if not okey:
                            continue
                        names: list[str] = []
                        pn = safe_str(d["player_name"][i]) if "player_name" in d else None
                        fn = safe_str(d["first_name"][i]) if "first_name" in d else None
                        ln = safe_str(d["last_name"][i]) if "last_name" in d else None
                        if pn:
                            names.append(pn)
                        if fn and ln:
                            full = f"{fn} {ln}".strip()
                            if full and full not in names:
                                names.append(full)
                        bdob = parse_date(d["dob"][i]) if "dob" in d else None
                        if names or bdob is not None:
                            opta_bio_by_key[okey] = (names, bdob)

        lock_pids = sorted({pid for dp_id, _dn, _dd, cp_id, _cn, _cd in bad for pid in (dp_id, cp_id)})
        with conn.transaction():
            with conn.cursor() as cur:
                locked = cur.execute(
                    """WITH players AS (
                         SELECT id, name, birth_date, merged_into FROM core.players
                         WHERE id = ANY(%s) ORDER BY id FOR UPDATE
                       )
                       SELECT d.id,d.name,d.birth_date,c.id,c.name,c.birth_date
                       FROM players d JOIN players c ON d.merged_into=c.id
                       WHERE c.merged_into IS NULL ORDER BY d.id""",
                    (lock_pids,),
                ).fetchall()
                expected = {(row[0], row[3]) for row in bad}
                live_bad = _incompatible_player_merges(cur, [row for row in locked if (row[0], row[3]) in expected])
                if not live_bad:
                    return summary
                bad_dup_ids = [r[0] for r in live_bad]
                bad_canon_ids = sorted({r[3] for r in live_bad})
                bad_aliases = [(r[3], r[1]) for r in live_bad if r[1]]
                # The provider trigger cannot see a redirect-only change. The
                # same precedence as ops.keep_legacy_identity applies here.
                held = cur.execute(
                    """SELECT k.entity_id,k.provider_key,
                              CASE WHEN c.id IS NOT NULL THEN c.entity_id ELSE coalesce(b.entity_id,a.entity_id) END
                       FROM core.provider_ids k
                       LEFT JOIN LATERAL (
                         SELECT id,entity_id FROM ops.identity_corrections
                         WHERE entity_type=k.entity_type AND provider=k.provider AND provider_key=k.provider_key
                         ORDER BY id DESC LIMIT 1
                       ) c ON true
                       LEFT JOIN ops.identity_baseline_keys b USING(entity_type,provider,provider_key)
                       LEFT JOIN ops.native_identity_additions a USING(entity_type,provider,provider_key)
                       WHERE k.entity_type='player' AND k.provider='opta' AND k.entity_id=ANY(%s)
                       ORDER BY k.provider_key FOR UPDATE OF k""", (bad_canon_ids,),
                ).fetchall()
                redirects = {(row[0], row[3]) for row in live_bad}
                if any((original, current) in redirects for current, _, original in held):
                    return {**summary, "status": "identity_approval_required",
                            "action": "Review the key with a supported identity command."}
                canon_opta_keys = [(current, key) for current, key, _ in held]
                # 1. Restore merged_into = NULL on locked, verified falsely merged rows
                cur.execute(
                    "UPDATE core.players SET merged_into = NULL, updated_at = now() WHERE id = ANY(%s)",
                    (bad_dup_ids,),
                )
                summary["unmerged"] = cur.rowcount or 0
                # 2. Remove erroneous opta source_spelling aliases added onto canon_pid
                if bad_aliases:
                    cur.execute(
                        """DELETE FROM core.entity_names e
                           WHERE e.entity_type = 'player' AND e.kind = 'source_spelling' AND e.source = 'opta'
                             AND (e.entity_id, e.name) IN (SELECT * FROM unnest(%s::integer[], %s::text[]))""",
                        ([x[0] for x in bad_aliases], [x[1] for x in bad_aliases]),
                    )
                # 3. Detach ONLY Opta provider_ids on canon_pids positively attributable to the unmerged dup
                #    via production sources (opta_players.parquet bios, core.opta_lineup_details.opta_player_key,
                #    ops.identity_review, or core.provider_players fallback), NEVER wiping unrelated keys!
                dup_info_by_cid: dict[int, list[tuple[int, str, date | None, str, date | None]]] = defaultdict(list)
                for dp_id, dp_name, dp_dob, cp_id, cp_name, cp_dob in live_bad:
                    dup_info_by_cid[cp_id].append((dp_id, dp_name or "", dp_dob, cp_name or "", cp_dob))

                all_cand_okeys = sorted({okey for _cid, okey in canon_opta_keys})

                # Production source B: core.opta_lineup_details.opta_player_key stamped on dup_id OR moved onto canon_id (Migration 197)
                stamped_dup_keys: set[tuple[int, str]] = set()
                stamped_canon_keys: set[tuple[int, str]] = set()
                has_opk_col = bool(
                    cur.execute(
                        """SELECT 1 FROM information_schema.columns
                           WHERE table_schema = 'core' AND table_name = 'opta_lineup_details' AND column_name = 'opta_player_key'"""
                    ).fetchone()
                )
                if has_opk_col and all_cand_okeys:
                    if bad_dup_ids:
                        for dp_id, okey in cur.execute(
                            """SELECT DISTINCT player_id, opta_player_key
                               FROM core.opta_lineup_details
                               WHERE player_id = ANY(%s) AND opta_player_key = ANY(%s)""",
                            (bad_dup_ids, all_cand_okeys),
                        ).fetchall():
                            stamped_dup_keys.add((dp_id, okey))
                    if bad_canon_ids:
                        for cp_id, okey in cur.execute(
                            """SELECT DISTINCT player_id, opta_player_key
                               FROM core.opta_lineup_details
                               WHERE player_id = ANY(%s) AND opta_player_key = ANY(%s)""",
                            (bad_canon_ids, all_cand_okeys),
                        ).fetchall():
                            stamped_canon_keys.add((cp_id, okey))

                # Production source C: ops.identity_review player Opta names; fallback D: core.provider_players
                db_names_by_okey: dict[str, list[str]] = defaultdict(list)
                if all_cand_okeys:
                    for okey, rname in cur.execute(
                        """SELECT provider_key, provider_name
                           FROM ops.identity_review
                           WHERE entity_type = 'player' AND provider = 'opta'
                             AND provider_key = ANY(%s) AND provider_name IS NOT NULL""",
                        (all_cand_okeys,),
                    ).fetchall():
                        if rname and rname not in db_names_by_okey[okey]:
                            db_names_by_okey[okey].append(rname)
                    for okey, pp_name in cur.execute(
                        """SELECT provider_key, name
                           FROM core.provider_players
                           WHERE provider = 'opta' AND provider_key = ANY(%s) AND name IS NOT NULL""",
                        (all_cand_okeys,),
                    ).fetchall():
                        if pp_name and pp_name not in db_names_by_okey[okey]:
                            db_names_by_okey[okey].append(pp_name)

                def _bio_confirms_canon(
                    cand_names: list[str],
                    cand_dob: date | None,
                    cp_name: str,
                    cp_dob: date | None,
                ) -> bool:
                    if cand_dob is not None and cp_dob is not None and cand_dob != cp_dob:
                        return False
                    name_hits_canon = bool(
                        cp_name and any(_player_names_compatible(nm, cp_name, same_shirt=False) for nm in cand_names)
                    )
                    if name_hits_canon:
                        return True
                    if cand_dob is not None and cp_dob is not None and cand_dob == cp_dob:
                        return True
                    return False

                def _matches_dup_not_canon(
                    cand_names: list[str],
                    cand_dob: date | None,
                    dp_name: str,
                    dp_dob: date | None,
                    cp_name: str,
                    cp_dob: date | None,
                ) -> bool:
                    if cand_dob is not None and dp_dob is not None and cand_dob != dp_dob:
                        return False
                    name_hits_dup = bool(
                        dp_name and any(_player_names_compatible(nm, dp_name, same_shirt=False) for nm in cand_names)
                    )
                    name_hits_canon = bool(
                        cp_name and any(_player_names_compatible(nm, cp_name, same_shirt=False) for nm in cand_names)
                    )
                    if name_hits_dup and not name_hits_canon:
                        return True
                    if cand_dob is not None and dp_dob is not None and cand_dob == dp_dob and cp_dob is not None and cand_dob != cp_dob and not name_hits_canon:
                        return True
                    return False

                keys_to_detach: list[tuple[int, int, str]] = []
                for cp_id, okey in canon_opta_keys:
                    candidates = dup_info_by_cid[cp_id]
                    stamped = {pid for pid, *_ in candidates if (pid, okey) in stamped_dup_keys}
                    bio = opta_bio_by_key.get(okey)
                    if bio is not None:
                        names, dob = bio
                        if _bio_confirms_canon(names, dob, *candidates[0][3:]):
                            continue
                        matches = {pid for pid, *info in candidates if _matches_dup_not_canon(names, dob, *info)}
                        dated = {pid for pid, _, born, *_ in candidates if dob and born == dob and pid in matches}
                        matches = dated or (matches & stamped) or matches
                    elif stamped:
                        matches = stamped
                    else:
                        names = db_names_by_okey.get(okey, [])
                        matches = {pid for pid, *info in candidates if _matches_dup_not_canon(names, None, *info)}
                    if len(matches) == 1:
                        keys_to_detach.append((cp_id, matches.pop(), okey))

                if keys_to_detach:
                    cur.execute(
                        """DELETE FROM core.provider_ids
                           WHERE entity_type = 'player' AND provider = 'opta'
                             AND (entity_id, provider_key) IN (SELECT * FROM unnest(%s::integer[], %s::text[]))""",
                        ([x[0] for x in keys_to_detach], [x[2] for x in keys_to_detach]),
                    )
                    summary["opta_links_reset"] = cur.rowcount or 0
                    from .reep import rebind_reep_link_key

                    for _cp_id, _dp_id, okey in keys_to_detach:
                        rebind_reep_link_key(
                            cur, "player", "opta", okey, None, is_current=False, reason="incompatible_merge_detached",
                        )
                    # Claude R6 P1-A: Restore stamped core.opta_lineup_details rows moved onto canon back to dup!
                    if has_opk_col and stamped_canon_keys:
                        for cp_id, dp_id, okey in keys_to_detach:
                            if (cp_id, okey) in stamped_canon_keys:
                                cur.execute(
                                    """UPDATE core.opta_lineup_details d
                                       SET player_id = %s, updated_at = now()
                                       WHERE d.player_id = %s AND d.opta_player_key = %s
                                         AND NOT EXISTS (
                                           SELECT 1 FROM core.opta_lineup_details c
                                           WHERE c.season_id = d.season_id AND c.match_id = d.match_id AND c.player_id = %s
                                         )""",
                                    (dp_id, cp_id, okey, dp_id),
                                )
        return summary
    finally:
        if got_lock:
            try:
                conn.execute("SELECT pg_advisory_unlock(hashtextextended('vega_v2_panna_sync', 0))")
            except Exception:
                pass



def _load_fk_refs(conn, target_regclass: str, schema_name: str) -> list[tuple[str, str, str]]:
    """Return (schema, table, column) for every FK in `schema_name` referencing `target_regclass(id)`."""
    return [
        (r[0], r[1], r[2])
        for r in conn.execute(
            """SELECT DISTINCT n.nspname, c.relname, a.attname
               FROM pg_constraint con
               JOIN pg_class c ON c.oid = con.conrelid
               JOIN pg_namespace n ON n.oid = c.relnamespace
               JOIN unnest(con.conkey) WITH ORDINALITY u(attnum, ord) ON true
               JOIN unnest(con.confkey) WITH ORDINALITY f(fattnum, ord) ON f.ord = u.ord
               JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = u.attnum
               JOIN pg_attribute fa ON fa.attrelid = con.confrelid AND fa.attnum = f.fattnum
               WHERE con.contype = 'f'
                 AND con.confrelid = %s::regclass
                 AND con.conparentid = 0
                 AND fa.attname = 'id'
                 AND n.nspname = %s
               ORDER BY 1, 2, 3""",
            (target_regclass, schema_name),
        ).fetchall()
    ]


_PER_MATCH_TEAM_PK_TABLES = (
    ("lineups", ()),
    ("team_match_stats", ("period",)),
    ("team_match_advanced", ()),
    ("team_heatmaps", ()),
    ("pass_network_teams", ()),
)

_PER_MATCH_TEAM_COL_TABLES = (
    "lineup_players",
    "player_match_stats",
    "player_match_advanced",
    "player_match_half_stats",
    "player_physical_match",
    "player_heatmaps",
    "pass_network_nodes",
    "pass_network_edges",
    "match_events",
    "shots",
    "match_actions",
    "opta_lineup_details",
    "opta_player_match_extra",
    "opta_player_xmetrics",
    "opta_shot_aggregates",
    "fbref_player_match_stats",
    "fbref_shots",
    "understat_player_match_stats",
    "understat_shots",
)


def _shared_fixture_count(candidates: dict[int, set[int]]) -> int:
    """Each provider fixture can corroborate at most one fixture on the other calendar."""
    assigned: dict[int, int] = {}

    def place(opta_id, visited):
        for pitch_id in sorted(candidates[opta_id]):
            if pitch_id in visited:
                continue
            visited.add(pitch_id)
            if pitch_id not in assigned or place(assigned[pitch_id], visited):
                assigned[pitch_id] = opta_id
                return True
        return False

    for opta_id in sorted(candidates):
        place(opta_id, set())
    return len(assigned)


def _club_identities(db, pair=None):
    """Compare the planned identities with current rows under the club locks."""
    args = (pair,) if pair else None
    team_scope = " AND t.id = ANY(%s) ORDER BY t.id FOR UPDATE" if pair else ""
    entity_scope = " AND entity_id = ANY(%s) FOR SHARE" if pair else ""
    teams = {
        tid: {"name": name, "country": country, "is_national": national, "women": women,
              "all_names": {name} if name else set(), "pitch_spelling": None}
        for tid, name, country, national, women in db.execute(
            """SELECT t.id, t.name, t.country_code, coalesce(t.is_national,false),
                      t.is_women OR t.gender='women' OR EXISTS (
                          SELECT 1 FROM core.team_seasons ts
                          JOIN core.competition_seasons cs ON cs.id=ts.competition_season_id
                          JOIN core.competitions c ON c.id=cs.competition_id
                          WHERE ts.team_id=t.id AND (c.is_women OR c.gender='women')
                      )
               FROM core.teams t WHERE t.merged_into IS NULL""" + team_scope, args,
        )
    }
    for tid, name, kind, source in db.execute(
        """SELECT entity_id, name, kind::text, source::text FROM core.entity_names
           WHERE entity_type='team'""" + entity_scope, args,
    ):
        if tid in teams and name:
            teams[tid]["all_names"].add(name)
            if kind == "source_spelling" and source == "pitchapi":
                teams[tid]["pitch_spelling"] = min(name, teams[tid]["pitch_spelling"] or name)
    for tid, provider, key in db.execute(
        """SELECT entity_id, provider::text, provider_key FROM core.provider_ids
           WHERE entity_type='team' AND provider IN ('pitchapi','opta') AND is_current""" + entity_scope, args,
    ):
        if tid in teams:
            teams[tid][provider] = key
    return teams


def _repoint_team_on_matches(cur, from_tid: int, to_tid: int, matches_by_season: dict[int, list[int]]):
    """Repoint a team across matches and their reports using indexed (season_id, match_id) lookups."""
    if not matches_by_season:
        return
    all_mids = [mid for mids in matches_by_season.values() for mid in mids]
    cur.execute(
        """UPDATE core.matches
           SET home_team_id = CASE WHEN home_team_id = %(old)s THEN %(new)s ELSE home_team_id END,
               away_team_id = CASE WHEN away_team_id = %(old)s THEN %(new)s ELSE away_team_id END,
               revision = revision + 1, updated_at = now()
           WHERE id = ANY(%(matches)s) AND %(old)s IN (home_team_id, away_team_id) AND %(old)s <> %(new)s""",
        {"old": from_tid, "new": to_tid, "matches": all_mids},
    )

    def move(table, season, matches):
        cur.execute(
            sql.SQL("UPDATE core.{t} SET team_id = %s WHERE season_id = %s AND match_id = ANY(%s) AND team_id = %s")
               .format(t=sql.Identifier(table)),
            (to_tid, season, matches, from_tid),
        )

    for sid, mids in sorted(matches_by_season.items()):
        for tbl, extra_pk in _PER_MATCH_TEAM_PK_TABLES:
            extra_cond = sql.SQL("").join(
                sql.SQL(" AND c.{col} = d.{col}").format(col=sql.Identifier(col))
                for col in extra_pk
            )
            cur.execute(
                sql.SQL(
                    """DELETE FROM core.{t} d
                       WHERE d.season_id = %s AND d.match_id = ANY(%s) AND d.team_id = %s
                         AND EXISTS (
                           SELECT 1 FROM core.{t} c
                           WHERE c.season_id = d.season_id AND c.match_id = d.match_id AND c.team_id = %s{extra}
                         )"""
                ).format(t=sql.Identifier(tbl), extra=extra_cond),
                (sid, mids, from_tid, to_tid),
            )
            move(tbl, sid, mids)
        for tbl in _PER_MATCH_TEAM_COL_TABLES:
            move(tbl, sid, mids)
        cur.execute(
            "UPDATE ops.opta_goal_figures SET team_id = %s WHERE season_id = %s AND match_id = ANY(%s) AND team_id = %s",
            (to_tid, sid, mids, from_tid),
        )
        cur.execute(
            "UPDATE core.match_h2h_meetings SET home_team_id = %s WHERE season_id = %s AND match_id = ANY(%s) AND home_team_id = %s",
            (to_tid, sid, mids, from_tid),
        )
        cur.execute(
            "UPDATE core.match_h2h_meetings SET away_team_id = %s WHERE season_id = %s AND match_id = ANY(%s) AND away_team_id = %s",
            (to_tid, sid, mids, from_tid),
        )


def _can_use_agg(conn):
    return bool(conn.execute("SELECT has_schema_privilege(to_regnamespace('agg'), 'USAGE')").fetchone()[0])


def _can_delete_agg(target_conn, *, require_grade_write: bool = False) -> bool:
    if not _can_use_agg(target_conn):
        return False
    for tbl in ("agg.editions", "agg.league_levels", "agg.team_elo", "agg.match_grade_arrivals"):
        if not target_conn.execute("SELECT to_regclass(%s) IS NOT NULL", (tbl,)).fetchone()[0]:
            continue
        if not target_conn.execute("SELECT has_table_privilege(current_user, %s, 'DELETE')", (tbl,)).fetchone()[0]:
            return False
    if require_grade_write:
        for tbl in ("agg.player_match_grades", "agg.round_teams"):
            if not target_conn.execute("SELECT to_regclass(%s) IS NOT NULL", (tbl,)).fetchone()[0]:
                continue
            for priv in ("UPDATE", "DELETE"):
                if not target_conn.execute("SELECT has_table_privilege(current_user, %s, %s)", (tbl, priv)).fetchone()[0]:
                    return False
    return True


def _merge_entity_names(conn, kind: str, dup_id: int, canon_id: int):
    """Retain the surviving spelling and the known dates of a name shared by both records."""
    names = conn.execute(
        """SELECT name, normalized, kind, source, valid_from, valid_to FROM core.entity_names
           WHERE entity_type = %s AND entity_id = %s ORDER BY normalized""",
        (kind, dup_id),
    ).fetchall()
    for name, key, name_kind, source, start, end in names:
        conn.execute(
            """INSERT INTO core.entity_names AS n
                   (entity_type, entity_id, name, normalized, kind, source, valid_from, valid_to)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (entity_type, entity_id, normalized) DO UPDATE
               SET valid_from = least(n.valid_from, EXCLUDED.valid_from),
                   valid_to = greatest(n.valid_to, EXCLUDED.valid_to),
                   updated_at = now()
               WHERE EXCLUDED.valid_from IS NOT NULL OR EXCLUDED.valid_to IS NOT NULL""",
            (kind, canon_id, name, team_name_key(name) if kind == "team" else key, name_kind, source, start, end),
        )
    conn.execute("DELETE FROM core.entity_names WHERE entity_type = %s AND entity_id = %s", (kind, dup_id))


def _merge_team_history(conn, d_id: int, c_id: int):
    """Keep the newest official table and combine complementary season and player records."""
    conn.execute(
        """INSERT INTO core.team_seasons(team_id, competition_season_id)
           SELECT %s, competition_season_id FROM core.team_seasons WHERE team_id = %s
           ON CONFLICT DO NOTHING""",
        (c_id, d_id),
    )
    conn.execute("DELETE FROM core.team_seasons WHERE team_id = %s", (d_id,))

    st_collisions = conn.execute(
        """SELECT d.id, c.id, d.as_of, c.as_of,
                  (d.position, d.played, d.won, d.drawn, d.lost, d.goals_for, d.goals_against, d.points, d.basis),
                  (c.position, c.played, c.won, c.drawn, c.lost, c.goals_for, c.goals_against, c.points, c.basis)
           FROM core.standings_official d
           JOIN core.standings_official c
             ON c.competition_season_id = d.competition_season_id
            AND c.stage IS NOT DISTINCT FROM d.stage
            AND c.group_name IS NOT DISTINCT FROM d.group_name
            AND c.source = d.source
            AND c.team_id = %s
           WHERE d.team_id = %s FOR UPDATE OF d, c""",
        (c_id, d_id),
    ).fetchall()
    for d_sid_row, c_sid_row, d_asof, c_asof, d_pay, c_pay in st_collisions:
        if d_asof is not None and (c_asof is None or d_asof > c_asof):
            conn.execute("DELETE FROM core.standings_official WHERE id = %s", (c_sid_row,))
        elif c_asof is not None and (d_asof is None or c_asof > d_asof):
            conn.execute("DELETE FROM core.standings_official WHERE id = %s", (d_sid_row,))
        elif d_pay != c_pay:
            raise ValueError(
                f"CONFLICTING_STANDINGS_OFFICIAL_AT_SAME_AS_OF: dup row={d_sid_row} vs canon row={c_sid_row}"
            )
        else:
            conn.execute("DELETE FROM core.standings_official WHERE id = %s", (d_sid_row,))
    conn.execute("UPDATE core.standings_official SET team_id = %s WHERE team_id = %s", (c_id, d_id))
    conn.execute("UPDATE core.league_player_seasons SET team_id = %s WHERE team_id = %s", (c_id, d_id))
    conn.execute("UPDATE core.player_market_values SET team_id = %s WHERE team_id = %s", (c_id, d_id))
    conn.execute("UPDATE core.player_transfers SET from_team_id = %s WHERE from_team_id = %s", (c_id, d_id))
    conn.execute("UPDATE core.player_transfers SET to_team_id = %s WHERE to_team_id = %s", (c_id, d_id))

    # Move season detail first. Deleting a ranking row cascades to both child tables.
    if conn.execute("SELECT to_regclass('core.ranking_season_points') IS NOT NULL").fetchone()[0]:
        conn.execute(
            """INSERT INTO core.ranking_season_points(
                 edition_id, row_no, season_year, points, association_points, teams_still_playing
               )
               SELECT c.edition_id, c.row_no, sp.season_year,
                      sp.points, sp.association_points, sp.teams_still_playing
               FROM core.ranking_rows d
               JOIN core.ranking_rows c
                 ON c.edition_id = d.edition_id AND c.team_id = %s
               JOIN core.ranking_season_points sp
                 ON sp.edition_id = d.edition_id AND sp.row_no = d.row_no
               WHERE d.team_id = %s
               ON CONFLICT (edition_id, row_no, season_year) DO UPDATE
               SET points = coalesce(core.ranking_season_points.points, EXCLUDED.points),
                   association_points = coalesce(core.ranking_season_points.association_points, EXCLUDED.association_points),
                   teams_still_playing = coalesce(core.ranking_season_points.teams_still_playing, EXCLUDED.teams_still_playing)""",
            (c_id, d_id),
        )
    if conn.execute("SELECT to_regclass('core.ranking_row_seasons') IS NOT NULL").fetchone()[0]:
        conn.execute(
            """INSERT INTO core.ranking_row_seasons(edition_id, row_no, season_id, points)
               SELECT c.edition_id, c.row_no, rs.season_id, rs.points
               FROM core.ranking_rows d
               JOIN core.ranking_rows c
                 ON c.edition_id = d.edition_id AND c.team_id = %s
               JOIN core.ranking_row_seasons rs
                 ON rs.edition_id = d.edition_id AND rs.row_no = d.row_no
               WHERE d.team_id = %s
               ON CONFLICT (edition_id, row_no, season_id) DO UPDATE
               SET points = coalesce(core.ranking_row_seasons.points, EXCLUDED.points),
                   updated_at = now()""",
            (c_id, d_id),
        )

    # The expiry is either an exact day or a competition season. Never combine both, or
    # attribute a second source's evidence to an active or superseded contract.
    clash = conn.execute(
        """SELECT d.player_id, d.start_date FROM core.player_contracts d
           JOIN core.player_contracts c USING (player_id, start_date)
           WHERE c.team_id = %s AND d.team_id = %s
             AND (c.source <> d.source OR c.superseded_on IS DISTINCT FROM d.superseded_on
                  OR c.source_url <> d.source_url OR c.end_date <> d.end_date
                  OR c.end_season_year <> d.end_season_year OR c.end_season_competition <> d.end_season_competition)
           LIMIT 1""",
        (c_id, d_id),
    ).fetchone()
    if clash:
        raise ValueError(f"CONFLICTING_PLAYER_CONTRACT: player={clash[0]} start={clash[1]}")
    conn.execute(
        """UPDATE core.player_contracts c
           SET end_date = d.end_date, end_season_year = d.end_season_year,
               end_season_competition = d.end_season_competition, updated_at = now()
           FROM core.player_contracts d
           WHERE c.team_id = %s AND d.team_id = %s AND c.player_id = d.player_id AND c.start_date = d.start_date
             AND c.end_date IS NULL AND (d.end_date IS NOT NULL
                  OR (c.end_season_year IS NULL AND d.end_season_year IS NOT NULL))""",
        (c_id, d_id),
    )
    for tbl, key_cols, coalesce_cols in (
        ("player_career_seasons", ("player_id", "season_label", "competition_name"), ("appearances", "goals")),
        ("player_contracts", ("player_id", "start_date"), ("release_clause_eur", "agent", "source_url")),
        ("player_national_caps", ("player_id", "as_of"), ("caps", "goals", "debut_date")),
        ("ranking_rows", ("edition_id",),
         ("position", "previous_position", "points", "provider_key", "entity_name", "earned_points",
          "teams_still_playing", "confederation", "image_asset_id")),
        ("team_coach_tenures", ("coach_id", "start_date"), ("end_date",)),
    ):
        cond = sql.SQL(" AND ").join(
            sql.SQL("c.{col} = d.{col}").format(col=sql.Identifier(col)) for col in key_cols
        )
        set_clauses = sql.SQL(", ").join(
            sql.SQL("{col} = coalesce(c.{col}, d.{col})").format(col=sql.Identifier(col))
            for col in coalesce_cols
        )
        missing = sql.SQL(" OR ").join(
            sql.SQL("(c.{col} IS NULL AND d.{col} IS NOT NULL)").format(col=sql.Identifier(col))
            for col in coalesce_cols
        )
        conn.execute(
            sql.SQL(
                """UPDATE core.{t} c
                   SET {sets}, updated_at = now()
                   FROM core.{t} d
                   WHERE c.team_id = %s AND d.team_id = %s AND {cond} AND ({missing})"""
            ).format(t=sql.Identifier(tbl), sets=set_clauses, cond=cond, missing=missing),
            (c_id, d_id),
        )
        conn.execute(
            sql.SQL(
                """DELETE FROM core.{t} d
                   WHERE d.team_id = %s
                     AND EXISTS (SELECT 1 FROM core.{t} c WHERE c.team_id = %s AND {cond})"""
            ).format(t=sql.Identifier(tbl), cond=cond),
            (d_id, c_id),
        )
        conn.execute(
            sql.SQL("UPDATE core.{t} SET team_id = %s WHERE team_id = %s").format(t=sql.Identifier(tbl)),
            (c_id, d_id),
        )


def _rebind_provider_ids(cur, entity_type: str, dup_id: int, canon_id: int):
    """Move all provider keys from dup_id -> canon_id while preserving historical is_current=false keys.

    Uses TWO separate SQL statements (demote conflicting current keys FIRST, then repoint entity_id)
    so partial unique index provider_ids_current (008) is satisfied at every statement boundary.
    """
    cur.execute(
        """WITH ranked AS (
             SELECT p.provider, p.provider_key,
                    row_number() OVER (PARTITION BY p.provider ORDER BY p.provider_key) AS rn
             FROM core.provider_ids p
             WHERE p.entity_type = %s AND p.entity_id = %s AND p.is_current
           )
           UPDATE core.provider_ids p
           SET is_current = false, updated_at = now()
           FROM ranked r
           WHERE p.entity_type = %s AND p.provider = r.provider AND p.provider_key = r.provider_key
             AND (
               r.rn > 1
               OR EXISTS (
                 SELECT 1 FROM core.provider_ids c
                 WHERE c.entity_type = %s AND c.entity_id = %s
                   AND c.provider = r.provider AND c.is_current
               )
             )""",
        (entity_type, dup_id, entity_type, entity_type, canon_id),
    )
    cur.execute(
        """UPDATE core.provider_ids
           SET entity_id = %s, updated_at = now()
           WHERE entity_type = %s AND entity_id = %s""",
        (canon_id, entity_type, dup_id),
    )


_FIXTURE_AGG_PENDING_TAG = "_fixture_agg_pending"

_REBUILDABLE_AGG_MATCH_TABLES = (
    "match_forecasts",
    "match_grade_arrivals",
    "match_probable_lineup_players",
    "match_probable_lineups",
    "match_zeros",
    "player_grade_exclusions",
    "player_power_matches",
    "shot_xg",
    "team_elo",
)


def _record_fixture_agg_pending_tx(
    cur,
    asset_name: str,
    *,
    pairs: list[tuple[int, int, int]],
    canon_recent: list[tuple[int, int]],
    eds: list[int] | set[int],
    first_z_canon_wins_pairs: list[tuple[int, int, int]] | None = None,
) -> None:
    """Persist durable pending fixture-merge aggregate transfers in ops.panna_sync_state inside Step B (Astra R5 P0-4 + PN-69)."""
    payload_dict: dict = {
        "pairs": [[int(d), int(c), int(s)] for d, c, s in pairs],
        "canon_recent": [[int(s), int(c)] for s, c in sorted({(int(s), int(c)) for s, c in canon_recent})],
        "eds": sorted({int(e) for e in eds if e is not None}),
    }
    if first_z_canon_wins_pairs:
        payload_dict["first_z_canon_wins"] = [[int(d), int(c), int(s)] for d, c, s in first_z_canon_wins_pairs]
    payload = json.dumps(payload_dict, separators=(",", ":"))
    cur.execute(
        """INSERT INTO ops.panna_sync_state(release_tag, asset_name, status, checkpoint, updated_at)
           VALUES (%s, %s, 'pending', %s, now())
           ON CONFLICT (release_tag, asset_name) DO UPDATE
           SET status = 'pending', checkpoint = EXCLUDED.checkpoint, updated_at = now()""",
        (_FIXTURE_AGG_PENDING_TAG, asset_name, payload),
    )


def _drain_fixture_agg_pending(conn, agg_target, summary: dict) -> int:
    """Idempotently drain ALL pending `_fixture_agg_pending` journals (Astra R5 P0-4 + Claude R5 P1-1 + PN-69)."""
    pending = conn.execute(
        """SELECT asset_name, checkpoint
           FROM ops.panna_sync_state
           WHERE release_tag = %s
           ORDER BY asset_name""",
        (_FIXTURE_AGG_PENDING_TAG,),
    ).fetchall()
    if not pending:
        return 0

    all_pairs: list[tuple[int, int, int]] = []
    all_canon_wins_raw: set[tuple[int, int, int]] = set()
    all_canon_recent: set[tuple[int, int]] = set()
    all_eds: set[int] = set()
    asset_names: list[str] = []
    for aname, ckpt in pending:
        asset_names.append(aname)
        if not ckpt:
            continue
        data = json.loads(ckpt)
        for d, c, s in data.get("pairs", ()):
            all_pairs.append((int(d), int(c), int(s)))
        for d, c, s in data.get("first_z_canon_wins", ()):
            all_canon_wins_raw.add((int(d), int(c), int(s)))
        for s, c in data.get("canon_recent", ()):
            all_canon_recent.add((int(s), int(c)))
        for e in data.get("eds", ()):
            all_eds.add(int(e))

    # Follow core.match_redirects transitively so multi-hop interrupted merges target the final surviving fixture!
    redir_map: dict[int, int] = {}
    if all_pairs or all_canon_recent:
        redir_map = dict(conn.execute("SELECT old_match_id, match_id FROM core.match_redirects").fetchall())

    def _final_mid(mid: int) -> int:
        seen: set[int] = set()
        cur_m = mid
        while cur_m in redir_map and cur_m not in seen:
            seen.add(cur_m)
            cur_m = redir_map[cur_m]
        return cur_m

    resolved_pairs = list(dict.fromkeys(
        (d_mid, final, sid)
        for d_mid, c_mid, sid in all_pairs
        if (final := _final_mid(c_mid)) != d_mid
    ))
    resolved_canon_wins: set[tuple[int, int, int]] = {
        (d_mid, _final_mid(c_mid), sid) for d_mid, c_mid, sid in all_canon_wins_raw
    }
    dup_mids = sorted({d for d, _c, _s in resolved_pairs})
    dup_sid_mid = sorted({(s, d) for d, _c, s in resolved_pairs})
    canon_recent = sorted({(s, _final_mid(c)) for s, c in all_canon_recent})

    agg_existing_tables = {
        r[0]
        for r in agg_target.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'agg' AND table_type = 'BASE TABLE'"
        )
    }
    agg_tables_with_season = {
        r[0]
        for r in agg_target.execute(
            "SELECT table_name FROM information_schema.columns WHERE table_schema = 'agg' AND column_name = 'season_id'"
        )
    }

    late_grade_conflicts: list[tuple[int, int, int, int]] = []
    late_rt_conflicts: list[tuple[int, int, str, int]] = []

    # PN-83 / P1-11: Harden _drain_fixture_agg_pending with 200-item chunks, PK-ordered FOR UPDATE
    # locking (_delete_agg_pk_ordered), and 6-attempt jittered retry on 40P01/40001 (_run_agg_tx_with_retry)!
    from .ownership import (
        _chunked as _agg_chunked,
        _delete_agg_pk_ordered,
        _load_agg_table_pks,
        _run_agg_tx_with_retry,
    )

    agg_pks = _load_agg_table_pks(agg_target)
    all_chunks_ok = True

    for pair_chunk in _agg_chunked(resolved_pairs, 200):
        def _do_pair_chunk(chunk=pair_chunk):
            chunk_grade_conf: list[tuple[int, int, int, int]] = []
            chunk_rt_conf: list[tuple[int, int, str, int]] = []
            # P1-12b: Lock ALL affected (season_id, match_id) rows across the ENTIRE 200-pair chunk in ONE
            # deterministic PK-sorted query BEFORE mutating any pair (prevents cross-pair AB-BA deadlocks!).
            all_sm_chunk = sorted({(sid, m) for d_mid, c_mid, sid in chunk for m in (d_mid, c_mid)})
            if all_sm_chunk and "player_match_grades" in agg_existing_tables:
                agg_target.execute(
                    """SELECT season_id, match_id, player_id
                       FROM agg.player_match_grades
                       WHERE (season_id, match_id) IN (SELECT * FROM unnest(%s::smallint[], %s::integer[]))
                       ORDER BY season_id, match_id, player_id
                       FOR UPDATE""",
                    ([s for s, _m in all_sm_chunk], [m for _s, m in all_sm_chunk]),
                )
            all_mids_chunk = sorted({m for d_mid, c_mid, _sid in chunk for m in (d_mid, c_mid)})
            if all_mids_chunk and "round_teams" in agg_existing_tables:
                agg_target.execute(
                    """SELECT competition_season_id, round_key, slot
                       FROM agg.round_teams
                       WHERE match_id = ANY(%s)
                       ORDER BY competition_season_id, round_key, slot
                       FOR UPDATE""",
                    (all_mids_chunk,),
                )
            for d_mid, c_mid, sid in chunk:
                if "player_match_grades" in agg_existing_tables:
                    canon_fz_wins = (d_mid, c_mid, sid) in resolved_canon_wins
                    if canon_fz_wins:
                        # PN-69: Canonical c_mid's published first_z wins (coalescing NULLs only and deleting d_mid duplicates).
                        agg_target.execute(
                            """UPDATE agg.player_match_grades c
                               SET first_z = coalesce(c.first_z, d.first_z),
                                   graded_at = CASE
                                     WHEN c.first_z IS NULL OR d.first_z IS NULL OR c.first_z = d.first_z
                                       THEN least(c.graded_at, d.graded_at)
                                     ELSE c.graded_at
                                   END
                               FROM agg.player_match_grades d
                               WHERE c.season_id = %s AND c.match_id = %s
                                 AND d.season_id = %s AND d.match_id = %s
                                 AND d.player_id = c.player_id""",
                            (sid, c_mid, sid, d_mid),
                        )
                        agg_target.execute(
                            """DELETE FROM agg.player_match_grades d
                               USING agg.player_match_grades c
                               WHERE d.season_id = %s AND d.match_id = %s
                                 AND c.season_id = %s AND c.match_id = %s
                                 AND c.player_id = d.player_id""",
                            (sid, d_mid, sid, c_mid),
                        )
                    else:
                        agg_target.execute(
                            """UPDATE agg.player_match_grades c
                               SET first_z = coalesce(c.first_z, d.first_z),
                                   graded_at = least(c.graded_at, d.graded_at)
                               FROM agg.player_match_grades d
                               WHERE c.season_id = %s AND c.match_id = %s
                                 AND d.season_id = %s AND d.match_id = %s
                                 AND d.player_id = c.player_id
                                 AND (c.first_z IS NULL OR d.first_z IS NULL OR c.first_z = d.first_z)""",
                            (sid, c_mid, sid, d_mid),
                        )
                        agg_target.execute(
                            """DELETE FROM agg.player_match_grades d
                               USING agg.player_match_grades c
                               WHERE d.season_id = %s AND d.match_id = %s
                                 AND c.season_id = %s AND c.match_id = %s
                                 AND c.player_id = d.player_id
                                 AND (c.first_z IS NULL OR d.first_z IS NULL OR c.first_z = d.first_z)""",
                            (sid, d_mid, sid, c_mid),
                        )
                    agg_target.execute(
                        """UPDATE agg.player_match_grades d
                           SET match_id = %s
                           WHERE d.season_id = %s AND d.match_id = %s
                             AND NOT EXISTS (
                               SELECT 1 FROM agg.player_match_grades c
                               WHERE c.season_id = d.season_id AND c.match_id = %s AND c.player_id = d.player_id
                             )""",
                        (c_mid, sid, d_mid, c_mid),
                    )
                    # Astra R6 fixtures.py #3: Detect any late conflicting first_z published onto c_mid AFTER Step B committed!
                    for (rem_pid,) in agg_target.execute(
                        "SELECT player_id FROM agg.player_match_grades WHERE season_id = %s AND match_id = %s",
                        (sid, d_mid),
                    ).fetchall():
                        chunk_grade_conf.append((sid, d_mid, c_mid, int(rem_pid)))
                if "round_teams" in agg_existing_tables:
                    agg_target.execute(
                        """UPDATE agg.round_teams d
                           SET match_id = %s
                           WHERE d.match_id = %s
                             AND NOT EXISTS (
                               SELECT 1 FROM agg.round_teams c
                               WHERE c.competition_season_id = d.competition_season_id
                                 AND c.round_key = d.round_key
                                 AND c.player_id = d.player_id
                                 AND c.match_id = %s
                             )""",
                        (c_mid, d_mid, c_mid),
                    )
                    for rem_rk, rem_pid in agg_target.execute(
                        "SELECT round_key, player_id FROM agg.round_teams WHERE match_id = %s",
                        (d_mid,),
                    ).fetchall():
                        chunk_rt_conf.append((d_mid, c_mid, str(rem_rk), int(rem_pid)))
                if "league_round_matches" in agg_existing_tables:
                    if "league_rounds" in agg_existing_tables:
                        agg_target.execute(
                            """INSERT INTO agg.league_round_matches(competition_season_id, round_key, match_id)
                               SELECT d.competition_season_id, d.round_key, %s
                               FROM agg.league_round_matches d
                               JOIN agg.league_rounds lr
                                 ON lr.competition_season_id = d.competition_season_id
                                AND lr.round_key = d.round_key
                               JOIN core.matches cm ON cm.id = %s
                               WHERE d.match_id = %s
                                 AND (lr.round_id IS NULL OR lr.round_id = cm.round_id)
                                 AND NOT EXISTS (
                                   SELECT 1 FROM agg.league_round_matches x
                                   WHERE x.competition_season_id = d.competition_season_id
                                     AND x.match_id = %s
                                 )
                               ON CONFLICT DO NOTHING""",
                            (c_mid, c_mid, d_mid, c_mid),
                        )
                    else:
                        agg_target.execute(
                            """INSERT INTO agg.league_round_matches(competition_season_id, round_key, match_id)
                               SELECT d.competition_season_id, d.round_key, %s
                               FROM agg.league_round_matches d
                               WHERE d.match_id = %s
                                 AND NOT EXISTS (
                                   SELECT 1 FROM agg.league_round_matches x
                                   WHERE x.competition_season_id = d.competition_season_id
                                     AND x.match_id = %s
                                 )
                               ON CONFLICT DO NOTHING""",
                            (c_mid, d_mid, c_mid),
                        )
                    agg_target.execute(
                        "DELETE FROM agg.league_round_matches WHERE match_id = %s",
                        (d_mid,),
                    )
            return chunk_grade_conf, chunk_rt_conf

        ok, res_pair = _run_agg_tx_with_retry(agg_target, _do_pair_chunk, label="fixture_agg_pairs")
        if not ok:
            all_chunks_ok = False
            break
        if res_pair:
            late_grade_conflicts.extend(res_pair[0])
            late_rt_conflicts.extend(res_pair[1])

    if all_chunks_ok:
        for tbl in _REBUILDABLE_AGG_MATCH_TABLES:
            if tbl not in agg_existing_tables or not dup_mids:
                continue
            tbl_id = sql.Identifier(tbl)
            pk_cols = agg_pks.get(tbl)
            if tbl in agg_tables_with_season:
                for sm_chunk in _agg_chunked(dup_sid_mid, 200):
                    c_sids = [x[0] for x in sm_chunk]
                    c_mids = [x[1] for x in sm_chunk]

                    def _do_del_sm(t_id=tbl_id, pk=pk_cols, s_=c_sids, m_=c_mids):
                        return _delete_agg_pk_ordered(
                            agg_target,
                            sql.Identifier("agg"),
                            t_id,
                            "a",
                            pk,
                            sql.SQL("(a.season_id, a.match_id) IN (SELECT * FROM unnest(%s::smallint[], %s::integer[]))"),
                            (s_, m_),
                        )

                    ok, cnt = _run_agg_tx_with_retry(agg_target, _do_del_sm, label=f"fixture_agg_del:{tbl}")
                    if not ok:
                        all_chunks_ok = False
                        break
                    summary["agg_rows_deleted"] += int(cnt or 0)
            else:
                for m_chunk in _agg_chunked(dup_mids, 200):
                    def _do_del_m(t_id=tbl_id, pk=pk_cols, m_=m_chunk):
                        return _delete_agg_pk_ordered(
                            agg_target,
                            sql.Identifier("agg"),
                            t_id,
                            "a",
                            pk,
                            sql.SQL("a.match_id = ANY(%s)"),
                            (m_,),
                        )

                    ok, cnt = _run_agg_tx_with_retry(agg_target, _do_del_m, label=f"fixture_agg_del:{tbl}")
                    if not ok:
                        all_chunks_ok = False
                        break
                    summary["agg_rows_deleted"] += int(cnt or 0)
            if not all_chunks_ok:
                break

    if all_chunks_ok and canon_recent and "match_grade_arrivals" in agg_existing_tables:
        arr_pk = agg_pks.get("match_grade_arrivals")
        for r_chunk in _agg_chunked(canon_recent, 200):
            r_sids = [x[0] for x in r_chunk]
            r_mids = [x[1] for x in r_chunk]

            def _do_del_arr(pk=arr_pk, s_=r_sids, m_=r_mids):
                return _delete_agg_pk_ordered(
                    agg_target,
                    sql.Identifier("agg"),
                    sql.Identifier("match_grade_arrivals"),
                    "a",
                    pk,
                    sql.SQL("(a.season_id, a.match_id) IN (SELECT * FROM unnest(%s::smallint[], %s::integer[]))"),
                    (s_, m_),
                )

            ok, cnt = _run_agg_tx_with_retry(agg_target, _do_del_arr, label="fixture_agg_del:match_grade_arrivals")
            if not ok:
                all_chunks_ok = False
                break
            summary["agg_rows_deleted"] += int(cnt or 0)

    if not all_chunks_ok:
        summary["status"] = "incomplete"
        return 0

    # Clear drained journals, record durable reviews for any late Step C conflicts, & re-queue existing editions atomically
    with conn.transaction():
        for sid, d_mid, c_mid, rem_pid in late_grade_conflicts:
            record_review(
                conn,
                "match",
                "pitchapi",
                f"late_conflict_first_grade:{d_mid}:{rem_pid}",
                f"late conflicting first_z grade on match {d_mid} -> {c_mid} player {rem_pid}",
                [c_mid, d_mid],
                "CONFLICTING_PUBLISHED_FIRST_GRADE",
            )
        for d_mid, c_mid, rem_rk, rem_pid in late_rt_conflicts:
            record_review(
                conn,
                "match",
                "pitchapi",
                f"late_conflict_round_team:{d_mid}:{rem_rk}:{rem_pid}",
                f"late conflicting round_teams on match {d_mid} -> {c_mid} round {rem_rk} player {rem_pid}",
                [c_mid, d_mid],
                "CONFLICTING_ROUND_TEAM_SELECTION",
            )
        _queue_repair_editions(conn, filter_safe_rebuild_editions(conn, all_eds, agg_conn=agg_target))
        conn.execute(
            "DELETE FROM ops.panna_sync_state WHERE release_tag = %s AND asset_name = ANY(%s)",
            (_FIXTURE_AGG_PENDING_TAG, asset_names),
        )
    return len(asset_names)


# Module-scope match table definitions & FK conflict helper shared by _execute_match_merges and
# identity_cli._preflight_match_merge_pairs (GH #418 / PN-109 / PN-110).
_KEYED_MATCH_TABLES: tuple[tuple[str, tuple[str, ...], str | None, bool], ...] = (
    # (table, pk_cols_beyond_season_match, coverage_family, preserve_conflicts_no_fk)
    ("lineups", ("team_id",), "lineups", False),
    ("lineup_players", ("player_id",), "lineups", False),
    ("team_match_stats", ("team_id", "period"), "team_stats", False),
    ("team_match_advanced", ("team_id",), "advanced", False),
    ("team_heatmaps", ("team_id",), "heatmaps", False),
    ("pass_network_teams", ("team_id",), "network", False),
    ("player_match_stats", ("player_id",), "player_stats", False),
    ("player_match_advanced", ("player_id",), "advanced_players", False),
    ("player_match_half_stats", ("player_id", "period"), "player_halves", False),
    ("player_physical_match", ("player_id",), None, False),
    ("player_heatmaps", ("player_id",), "heatmaps", False),
    ("pass_network_nodes", ("player_id",), "network", False),
    ("pass_network_edges", ("from_player_id", "to_player_id"), "network", False),
    ("match_momentum", ("minute",), "momentum", False),
    ("match_h2h", (), "h2h", False),
    ("match_odds", ("bookmaker",), None, False),
    ("opta_lineup_details", ("player_id",), None, True),
    ("opta_player_match_extra", ("player_id",), None, True),
    ("opta_player_xmetrics", ("player_id",), None, True),
    ("opta_shot_aggregates", ("player_id",), None, True),
    ("fbref_player_match_stats", ("player_id",), None, True),
    ("understat_player_match_stats", ("player_id",), None, True),
    ("understat_match_stats", (), None, True),
)

# Astra R5 P1-5: Keep fbref_match_key / understat_match_key inside factual payload comparisons
# so distinct external source keys are NEVER silently discarded on equal stats!
_NON_FACTUAL_META_COLS = frozenset({"updated_at", "fetched_at", "as_of", "source"})

# Pre-match planner tables discarded on retired `team_rotation_ghost` losers before keyed merge (PN-110).
_PRE_MATCH_GHOST_TABLES = frozenset({"lineups", "lineup_players", "match_h2h"})
def _league_excess_goals(goals, teams, final, half, normal, penalties):
    """One view of the goals at a time. A partial feed can omit a goal,
    but cannot have more than either side scored in the known intervals."""
    for i, team in enumerate(teams):
        first, second = goals[team, "first_half"], goals[team, "second_half"]
        extra = goals[team, "extra_time"]
        played = sum(n for (side, period), n in goals.items() if side == team and period != "penalties")
        if played and (final[i] is None or played > final[i]):
            return True
        if half[i] is not None and (first > half[i] or second + extra > final[i] - half[i]):
            return True
        if normal[i] is not None and (first + second > normal[i] or extra > final[i] - normal[i]
                                      or (half[i] is not None and second > normal[i] - half[i])):
            return True
        if penalties[i] is not None and goals[team, "penalties"] > penalties[i]:
            return True
    return False


def _compare_opta_credits(cur, sid, loser, keeper, left, right, opposite):
    """Compare the same Opta goal before and after the own-goal correction (PN-146).

    Only the comparison changes. The merge seats the events again once
    the shots and figures are on the surviving fixture.
    """
    decisions = seat_events(cur, sid, [loser, keeper], appended=False, dry_run=True)
    if len(decisions) != 2:  # Both event families must belong to Opta.
        return left, right

    def credit(rows, other, decision):
        if decision.proof not in ("shots", "figures") or any(
            (old.team, old.own) != (new.team, new.own) for old, new in decision.changes
        ):
            return rows
        confirmed = {(r[0], r[4], r[3]) for r in other
                     if r[5] and r[6] == "goal" and r[2] != "penalties" and None not in (r[0], r[3], r[4])}
        counts = Counter((r[0], r[4]) for r in rows if r[6] == "goal")
        result = []
        for r in rows:
            minute, _, period, team, player, own, kind = r[:7]
            if (kind == "goal" and not own and period != "penalties" and counts[minute, player] == 1
                    and (minute, player, opposite.get(team)) in confirmed):
                r = (*r[:3], opposite[team], player, True, *r[6:])
            result.append(r)
        return result

    return credit(left, right, decisions[keeper]), credit(right, left, decisions[loser])


def _pending_lineup_votes(cur, sid, loser, keeper, aliases):
    """The calendar repair precedes the player repair, which needs both lineup identities.

    Keep the Opta voter only where its own measurements still need that identity.
    Nothing here authorises a player merge.
    """
    pairs = cur.execute(
        """SELECT a.old_id, a.kept_id
           FROM unnest(%s::integer[], %s::integer[]) a(old_id, kept_id)
           JOIN core.players d ON d.id=a.old_id AND d.merged_into IS NULL
           JOIN core.players c ON c.id=a.kept_id AND c.merged_into IS NULL
           JOIN core.opta_player_xmetrics x ON x.player_id=d.id AND x.season_id=%s AND x.match_id=%s
           WHERE d.name=c.name AND (d.birth_date IS NULL OR c.birth_date IS NULL OR abs(d.birth_date-c.birth_date)<=1)
             AND NOT EXISTS (SELECT 1 FROM core.opta_player_xmetrics y
                             WHERE y.season_id=x.season_id AND y.match_id IN (x.match_id, %s)
                               AND y.player_id IN (d.id, c.id) AND (y.match_id<>x.match_id OR y.player_id<>d.id))
           FOR UPDATE OF d, c, x""",
        (list(aliases), list(aliases.values()), sid, loser, keeper),
    ).fetchall()
    if not pairs:
        return set()
    providers = defaultdict(set)
    for player, provider in cur.execute(
        """SELECT entity_id, provider FROM core.provider_ids WHERE entity_type='player'
           AND provider IN ('opta','pitchapi') AND is_current AND entity_id=ANY(%s) FOR UPDATE""",
        ([player for pair in pairs for player in pair],),
    ).fetchall():
        providers[player].add(provider)
    return {old for old, kept in pairs if providers[old] == {"opta"} and providers[kept] == {"pitchapi"}}


def _league_coverage_conflict(cur, departing, retained, *, lock=False, plan=None, team_id_remap=None,
                              allow_missing_leg=False, retain_player_votes=False):
    """LD-2 / CD-5. Inspect both feeds against the combined score. Only
    align corroborated aliases and one-to-one observations. A populated
    family never authorises dropping the other feed's unrelated keys."""
    loser, sid, keeper = departing[0], departing[1], retained[0]
    remap = team_id_remap or {}
    teams = tuple(remap.get(t, t) for t in retained[4:6])
    from .fixture_doubles import _Row
    if not _Row(departing, (), {}).valid_result(_Row(retained, (), {}), allow_missing_leg=allow_missing_leg):
        return "result"
    # Two sources may cover different families. Check even a family absent
    # from its peer against the fixture, including the final score. A player
    # named in a probable lineup before kick-off is not evidence of play.
    unplayed = [(sid, rec[0]) for rec in (departing, retained) if rec[8] in ("not_started", "postponed")]
    if unplayed and _find_played_fact_mids(cur, unplayed, ignore_pre_match=True):
        return "unplayed"

    def phase(start):
        return retained[start:start + 2] if retained[start] is not None else departing[start:start + 2]

    final, half, normal, penalties = map(phase, (6, 11, 14, 18))
    opposite = {teams[0]: teams[1], teams[1]: teams[0]}
    sides = {}

    def wrong_side(team):
        return team is not None and team not in teams

    def disputed_side(player, team):
        return team is not None and (wrong_side(team) or (player is not None and sides.setdefault(player, team) != team))

    def rows(table, columns):
        query = sql.SQL("SELECT match_id, {} FROM core.{} WHERE season_id = %s AND match_id IN (%s, %s)").format(
            sql.SQL(", ").join(map(sql.Identifier, columns)), sql.Identifier(table))
        if lock:
            query += sql.SQL(" FOR UPDATE")
        result = {loser: [], keeper: []}
        for mid, *values in cur.execute(query, (sid, loser, keeper)).fetchall():
            if remap and "team_id" in columns:
                index = columns.index("team_id")
                values[index] = remap.get(values[index], values[index])
            result[mid].append(tuple(values))
        return result[loser], result[keeper]

    # Different IDs for the same shirt are corroborated only by a unique shirt
    # on the same side, the same role and matching names. Never merge players.
    aliases = {}
    left, right = rows("lineup_players", ("player_id", "team_id", "shirt_number", "is_starter"))
    if any(disputed_side(r[0], r[1]) for r in left + right):
        return "lineup_players"
    if left and right:
        common = {r[0] for r in left} & {r[0] for r in right}
        if len(common) != len(left):
            names = dict(cur.execute("SELECT id, name FROM core.players WHERE id = ANY(%s)",
                                     ([r[0] for r in left + right if r[0] not in common],)).fetchall())
            for player, team, shirt, starts in left:
                if player in common:
                    continue
                choices = [p for p, t, n, s in right if (t, n, s) == (team, shirt, starts)]
                if shirt and not any(t == team and n == shirt for _, t, n, _ in right):
                    continue
                if (not team or not shirt or shirt < 1 or len(choices) != 1 or choices[0] in common
                        or sum(r[1:3] == (team, shirt) for r in left) != 1
                        or sum(r[1:3] == (team, shirt) for r in right) != 1
                        or not _player_names_compatible(names.get(player), names.get(choices[0]), same_shirt=True)):
                    return "lineup_players"
                aliases[player] = choices[0]

    pending = _pending_lineup_votes(cur, sid, loser, keeper, aliases) if aliases and retain_player_votes else set()
    starters = [
        {(player if player in pending else aliases.get(player, player), team) for player, team, _, starts in lineup if starts and team is not None}
        for lineup in (left, right)
    ]
    if any(n > 11 for n in Counter(team for _, team in starters[0] | starters[1]).values()):
        return "lineup_players"
    if len(unplayed) == 1:
        predicted, reported = starters if unplayed[0][1] == loser else reversed(starters)
        if predicted - reported:
            return "lineup_players"

    for table, keys, _family, beside in _KEYED_MATCH_TABLES:
        if beside:
            # There is no FK for provider detail. A conflicting row left on
            # the retired id is not reachable by following the redirect.
            query = sql.SQL("""SELECT d.match_id, to_jsonb(d) - %s::text[]
                               FROM core.{} d WHERE d.season_id=%s AND d.match_id IN (%s,%s)""").format(sql.Identifier(table))
            if lock:
                query += sql.SQL(" FOR UPDATE")
            details = {loser: {}, keeper: {}}
            for mid, facts in cur.execute(query, (list(_NON_FACTUAL_META_COLS) + ["match_id"], sid, loser, keeper)).fetchall():
                if "team_id" in facts:
                    facts["team_id"] = remap.get(facts["team_id"], facts["team_id"])
                player = facts.get("player_id")
                if disputed_side(player, facts.get("team_id")):
                    return table
                if player in aliases and not (table == "opta_player_xmetrics" and player in pending and mid == loser):
                    return table
                details[mid][tuple(facts[k] for k in keys)] = facts
            if any(details[loser][k] != details[keeper][k] for k in details[loser].keys() & details[keeper].keys()):
                return table
            continue
        if not keys or table == "lineup_players":
            continue
        player_keys = [i for i, key in enumerate(keys) if key.endswith("player_id")]
        figures = table in ("player_match_stats", "player_match_half_stats")
        if figures:
            if table == "player_match_stats":
                keys = (*keys, "minutes_played")
            keys = (*keys, "team_id", "goals", "own_goals")
        elif player_keys:
            keys = (*keys, "team_id")
        left, right = rows(table, keys)
        if table == "player_match_stats":
            # Only the departing feed changes IDs. A retained row under that
            # same ID would become a second full appearance for one shirt.
            if any(row[0] in aliases for row in right):
                return table
            left = [(aliases.get(p, p), *rest) for p, *rest in left]
            if len({r[0] for r in left}) != len(left):
                return table
        elif aliases and any(r[i] in aliases for r in left + right for i in player_keys):
            return table
        # A player can have minutes in one feed and only advanced figures
        # in the other. Compare sides before coalescing any overlapping rows.
        if "team_id" in keys:
            side = keys.index("team_id")
            if player_keys:
                if any(disputed_side(r[i], r[side]) for r in left + right for i in player_keys):
                    return table
            elif any(wrong_side(r[side]) for r in left + right):
                return table
        if figures:
            # Count each player / period exactly once in the union.
            union = {}
            for row in left + right:
                key = row[:2] if table == "player_match_half_stats" else row[:1]
                prior = union.get(key, row)
                union[key] = tuple(a if a is not None else b for a, b in zip(prior, row))
            goals = Counter()
            for player, part, team, scored, own in union.values():
                if team is None and (scored or own):
                    return table
                period = part if table == "player_match_half_stats" else "all"
                if scored:
                    goals[team, period] += scored
                if own:
                    goals[opposite[team], period] += own
            if _league_excess_goals(goals, teams, final, half, normal, penalties):
                return table
    if aliases:
        # A shirt match does not establish a replacement for the Opta
        # player behind an independently recorded goal.
        if cur.execute(
            """SELECT 1 FROM ops.opta_goal_figures
               WHERE season_id=%s AND match_id IN (%s,%s) AND player_id=ANY(%s) LIMIT 1""",
            (sid, loser, keeper, sorted(aliases)),
        ).fetchone():
            return "opta_goal_figures"
        # The ordinary keyed conflict check joins on player_id. Check the
        # two differently numbered copies of this shirt before aligning them.
        for table in ("lineup_players", "player_match_stats"):
            for old, kept in cur.execute(sql.SQL("""
                    SELECT to_jsonb(d), to_jsonb(c)
                    FROM unnest(%s::integer[], %s::integer[]) pair(old_id, kept_id)
                    JOIN core.{t} d ON d.season_id=%s AND d.match_id=%s AND d.player_id=pair.old_id
                    JOIN core.{t} c ON c.season_id=d.season_id AND c.match_id=%s AND c.player_id=pair.kept_id
                    """).format(t=sql.Identifier(table)), (list(aliases), list(aliases.values()), sid, loser, keeper)).fetchall():
                for field in old.keys() - _NON_FACTUAL_META_COLS - {"match_id", "player_id"}:
                    if field == "team_id":
                        old[field], kept[field] = remap.get(old[field], old[field]), remap.get(kept[field], kept[field])
                    if old[field] is not None and kept[field] is not None and old[field] != kept[field]:
                        return table
        if plan is not None:
            plan["shirts"] = aliases
            plan["pending_votes"] = pending

    # One action feed moves wholesale. Combining two different sets can
    # count a corrected event twice, even if its provider id did not change.
    left, right = rows("match_actions", ("player_id", "event_id", "type_code", "period_code", "minute", "second",
                                        "team_id", "x", "y", "end_x", "end_y", "outcome_code", "qualifiers",
                                        "source_team_key", "source_player_key"))
    if any(r[0] in aliases and (r[0] not in pending or right or disputed_side(r[0], r[6])) for r in left):
        return "match_actions"
    if any(r[0] in aliases for r in right) or any(wrong_side(r[6]) for r in left + right) or (left and right and Counter(left) != Counter(right)):
        return "match_actions"

    for table, fields in (
        ("match_events", ("event_type", "related_player_id", "is_penalty", "score_home", "score_away",
                          "player_name", "source_minute", "score_disagreement")),
        ("shots", ("outcome", "keeper_id", "situation", "body_part", "is_blocked", "is_on_target",
                   "xg", "xgot", "goal_crossed_y", "goal_crossed_z", "is_inside_box", "blocked_x", "blocked_y",
                   "is_saved_off_line", "x", "y", "second")),
    ):
        columns = ("minute", "minute_added", "period", "team_id", "player_id", "is_own_goal", *fields)
        columns += ("provider_shot_key", "shot_no") if table == "shots" else ("seq",)
        left, right = rows(table, columns)
        if aliases and any(r[4] in aliases or r[7] in aliases for r in left + right):
            return table
        if table == "match_events" and left and right and any(r[5] for r in left + right):
            left, right = _compare_opta_credits(cur, sid, loser, keeper, left, right, opposite)
        pairs = _timeline_pairs(left, right, columns)
        if pairs is None:
            return table
        if plan is not None and pairs:
            plan[table] = (columns, sorted(pairs, key=lambda pair: pair[0][-1]))
        kept = {new[-1]: old for old, new in pairs}
        leaving = {old[-1] for old, _ in pairs}
        merged = [old for old in left if old[-1] not in leaving]
        for new in right:
            old = kept.get(new[-1], new)
            merged.append(tuple(x if x is not None else y for x, y in zip(new, old)))
        goals = Counter()
        for _, _, period, team, player, own, outcome, *detail in merged:
            if wrong_side(team):
                return table
            if table == "match_events" and period != "penalties":
                _, _, home, away, *_ = detail
                limit = final
                if period in ("first_half", "second_half") and normal[0] is not None:
                    limit = normal
                if period == "first_half" and half[0] is not None:
                    limit = half
                if any(value is not None and (end is None or value < 0 or value > end)
                       for value, end in zip((home, away), limit)):
                    return table
            # Events credit the beneficiary. Own-goal shots can name
            # the defender's side instead. Do not infer a goal from them.
            if outcome == "goal" and not (table == "shots" and own):
                if team is None or (not own and disputed_side(player, team)):
                    return table
                goals[team, period] += 1
        if _league_excess_goals(goals, teams, final, half, normal, penalties):
            return table
    return None


def _league_shot_annotations(calc, sid, loser):
    """These measurements are keyed by the source's shot numbers. Even
    matching timelines do not establish the corresponding shot number."""
    return calc.execute("""
        SELECT EXISTS (SELECT 1 FROM agg.shot_trajectories WHERE season_id=%s AND match_id=%s)
            OR EXISTS (SELECT 1 FROM agg.shot_xg WHERE season_id=%s AND match_id=%s)
    """, (sid, loser, sid, loser)).fetchone()[0]


def _different_forecasts(calc, sid, loser, keeper):
    """Two published histories may share one address only if their full payload agrees."""
    for table in ("match_forecast_log", "match_lineup_forecasts"):
        if calc.execute(sql.SQL("""
                SELECT 1 FROM agg.{t} d JOIN agg.{t} c ON c.season_id = d.season_id AND c.match_id = %s
                WHERE d.season_id = %s AND d.match_id = %s AND
                      to_jsonb(d) - 'match_id' <> to_jsonb(c) - 'match_id'""").format(t=sql.Identifier(table)),
                        (keeper, sid, loser)).fetchone():
            return True
    return False


def _timeline_pairs(left, right, columns):
    """Match observations, never row numbers or IDs from unrelated providers.

    A feed may cover only a strict subset of the other (including regular
    time followed by extra time and penalties). Ambiguous enrichment or
    two different accounts of the same period keep the fixtures separate.
    """
    if not left or not right:
        return []
    def compatible(a, b):
        named_goal = a[4] is not None and a[4] == b[4] and a[6] == b[6] == "goal"
        if a[0] is None or b[0] is None:
            return False
        for key, x, y in zip(columns[:-1], a, b):
            if key == "provider_shot_key" or x is None or y is None or x == y:
                continue
            if named_goal and key in ("minute", "x", "y") and abs(x - y) <= 1:
                continue
            return False
        return True

    # Identical observations can repeat in one minute. Their multiplicity
    # must agree. Pair only indistinguishable copies at this stage.
    def by_fact(items):
        groups = defaultdict(list)
        for row in items:
            key = row[:-2] if "provider_shot_key" in columns else row[:-1]
            groups[key].append(row)
        return groups

    a, b = by_fact(left), by_fact(right)
    shared = []
    for key in a.keys() & b.keys():
        if len(a[key]) != len(b[key]):
            return None
        shared.extend(zip(a.pop(key), b.pop(key)))
    unmatched_a, unmatched_b = [], {item[-1]: item for rows in b.values() for item in rows}
    used = set()
    for rows in a.values():
        for old in rows:
            choices = [item for item in unmatched_b.values() if compatible(old, item)]
            if not choices:
                unmatched_a.append(old)
            elif len(choices) > 1 or choices[0][-1] in used:
                return None
            else:
                used.add(choices[0][-1])
                shared.append((old, choices[0]))
    if unmatched_a:
        if "provider_shot_key" in columns:
            # Alignment removes the exact copy before the general shot merge.
            # Do not let another attempt reuse the same retained observation.
            key = columns.index("provider_shot_key")
            for old in unmatched_a:
                for paired, kept in shared:
                    combined = tuple(a if a is not None else b for a, b in zip(kept, paired))
                    if (combined[key] is None or old[key] in (None, combined[key])) and compatible(old, combined):
                        return None
        for new_id, item in unmatched_b.items():
            if new_id not in used and any(not item[2] or not old[2] or item[2] == old[2] for old in unmatched_a):
                return None
    return shared


def _align_match_details(cur, sid, loser, keeper, plan, moved_families):
    """Fill only null measurements on proven matches, then remove only
    those observations. Unmatched periods and all remaining keyed rows
    go through the ordinary lossless merge."""
    shirts = plan.get("shirts")
    if shirts:
        for table in ("lineup_players", "player_match_stats"):
            remap = shirts if table == "player_match_stats" else {
                old: kept for old, kept in shirts.items() if old not in plan["pending_votes"]
            }
            if not remap:
                continue
            cur.execute(sql.SQL("""
                UPDATE core.{t} d SET player_id=pair.kept_id
                FROM unnest(%s::integer[], %s::integer[]) pair(old_id, kept_id)
                WHERE d.season_id=%s AND d.match_id=%s AND d.player_id=pair.old_id""").format(t=sql.Identifier(table)),
                (list(remap), list(remap.values()), sid, loser))
    for table in ("match_events", "shots"):
        if table not in plan:
            continue
        columns, pairs = plan[table]
        numbered = sql.Identifier(columns[-1])
        updates = [sql.Identifier(field) for i, field in enumerate(columns[:-1])
                   if any(old[i] is not None and kept[i] is None for old, kept in pairs)]
        if updates:
            cur.execute(sql.SQL("""
                UPDATE core.{t} c SET {fill}, updated_at=now()
                FROM unnest(%s::smallint[], %s::smallint[]) pair(old_id, kept_id)
                JOIN core.{t} d ON d.season_id=%s AND d.match_id=%s AND d.{n}=pair.old_id
                WHERE c.season_id=%s AND c.match_id=%s AND c.{n}=pair.kept_id AND ({missing})
            """).format(t=sql.Identifier(table), n=numbered,
                fill=sql.SQL(", ").join(sql.SQL("{f}=coalesce(c.{f},d.{f})").format(f=f) for f in updates),
                missing=sql.SQL(" OR ").join(sql.SQL("(c.{f} IS NULL AND d.{f} IS NOT NULL)").format(f=f) for f in updates)),
                ([a[-1] for a, _ in pairs], [b[-1] for _, b in pairs], sid, loser, sid, keeper))
            if cur.rowcount:
                moved_families.add("shots" if table == "shots" else "events")
        cur.execute(sql.SQL("DELETE FROM core.{} WHERE season_id=%s AND match_id=%s AND {}=ANY(%s)").format(
            sql.Identifier(table), numbered), (sid, loser, [a[-1] for a, _ in pairs]))


def _load_core_match_table_cols(conn) -> dict[str, list[str]]:
    cols: dict[str, list[str]] = defaultdict(list)
    for tname, cname in conn.execute(
        """SELECT table_name, column_name
           FROM information_schema.columns
           WHERE table_schema = 'core' AND table_name = ANY(%s)
           ORDER BY table_name, ordinal_position""",
        ([t for t, _pk, _fam, _pc in _KEYED_MATCH_TABLES],),
    ).fetchall():
        cols[tname].append(cname)
    return cols


def _find_fk_table_conflict(
    cur,
    sid: int,
    d_mid: int,
    c_mid: int,
    *,
    core_table_cols: dict[str, list[str]] | None = None,
    skip_tables: frozenset[str] = frozenset(),
    team_id_remap: dict[int, int] | None = None,
    lock_figures: bool = False,
) -> str | None:
    """Astra R5 P0-5: Preflight ALL FK-cascading keyed match tables for conflicting non-NULL payloads on PK collisions.

    When `team_id_remap={dup_tid: canon_tid}` is supplied (pre-repoint team-key rotation preflight), normalizes
    `team_id` references before joining and comparing so expected `dup_id -> canon_id` substitutions neither
    hide collisions nor trigger false `CONFLICTING_*_PAYLOAD` blocks on tables like `pass_network_edges` or
    `player_physical_match`.
    """
    if core_table_cols is None:
        core_table_cols = _load_core_match_table_cols(cur)

    # Each nonempty file is the whole report, including players with no
    # minutes. Combining different files could invent an extra own goal.
    figures = sql.SQL("""SELECT match_id, player_id, team_id, goals, own_goals FROM ops.opta_goal_figures
                         WHERE season_id=%s AND match_id IN (%s,%s) ORDER BY match_id, player_id""")
    if lock_figures:
        figures += sql.SQL(" FOR UPDATE")
    reports = defaultdict(set)
    for mid, player, team, goals, own in cur.execute(figures, (sid, d_mid, c_mid)):
        reports[mid].add((player, (team_id_remap or {}).get(team, team), goals, own))
    if len(reports) == 2 and reports[d_mid] != reports[c_mid]:
        return "opta_goal_figures"

    def _norm_expr(alias: str, col: str) -> sql.Composable:
        col_ref = sql.SQL("{a}.{c}").format(a=sql.SQL(alias), c=sql.Identifier(col))
        if team_id_remap and col == "team_id":
            cases = sql.SQL(" ").join(sql.SQL("WHEN {} THEN {}").format(sql.Literal(d), sql.Literal(c))
                                      for d, c in team_id_remap.items())
            return sql.SQL("(CASE {ref} {cases} ELSE {ref} END)").format(ref=col_ref, cases=cases)
        return col_ref

    for tbl, pk_cols, _fam, preserve_conflicts in _KEYED_MATCH_TABLES:
        if preserve_conflicts or tbl in skip_tables:
            continue
        all_cols = core_table_cols.get(tbl)
        if not all_cols:
            continue
        pk_set = {"season_id", "match_id", *pk_cols}
        compare_cols = [col for col in all_cols if col not in pk_set and col not in _NON_FACTUAL_META_COLS]
        if not compare_cols:
            continue
        pk_join = (
            sql.SQL(" AND ").join(
                sql.SQL("{c_expr} = {d_expr}").format(c_expr=_norm_expr("c", k), d_expr=_norm_expr("d", k))
                for k in pk_cols
            )
            if pk_cols
            else sql.SQL("TRUE")
        )
        diff_cond = sql.SQL(" OR ").join(
            sql.SQL("(c.{col} IS NOT NULL AND d.{col} IS NOT NULL AND {c_expr} <> {d_expr})").format(
                col=sql.Identifier(col),
                c_expr=_norm_expr("c", col),
                d_expr=_norm_expr("d", col),
            )
            for col in compare_cols
        )
        has_conflict = cur.execute(
            sql.SQL(
                """SELECT EXISTS (
                     SELECT 1
                     FROM core.{t} d
                     JOIN core.{t} c
                       ON c.season_id = d.season_id AND c.match_id = %s AND {pk_join}
                     WHERE d.season_id = %s AND d.match_id = %s
                       AND ({diff_cond})
                   )"""
            ).format(t=sql.Identifier(tbl), pk_join=pk_join, diff_cond=diff_cond),
            (c_mid, sid, d_mid),
        ).fetchone()[0]
        if has_conflict:
            return tbl
    return None


def _merge_missing_requests(cur, sid, loser, keeper):
    """Both matches are locked and all facts have moved. A family marked OK can
    still have returned an empty answer. Check only the families in the retry list."""
    missing = cur.execute(
        """SELECT match_id, family::text FROM ops.missing_match_data
           WHERE match_id=ANY(%s) ORDER BY match_id, family FOR UPDATE""", ([loser, keeper],)
    ).fetchall()
    if not missing:
        return
    filled = [
        family for family in sorted({family for _, family in missing})
        if any(cur.execute(
            sql.SQL("SELECT 1 FROM core.{} WHERE season_id=%s AND match_id=%s LIMIT 1").format(sql.Identifier(table)),
            (sid, keeper),
        ).fetchone() for table in FAMILY_TABLES.get(family, ()))
    ]
    if filled:
        cur.execute("DELETE FROM ops.missing_match_data WHERE match_id=ANY(%s) AND family=ANY(%s::ops.fetch_family[])",
                    ([keeper, loser], filled))
    if any(mid == loser and family not in filled for mid, family in missing):
        # A transport error delegates the retry date to its job. A pending
        # job on the retired ID is deleted below. Keep its due date here.
        cur.execute(
            """INSERT INTO ops.missing_match_data
                 (match_id, family, reason, requests, first_missing_at, last_request_at, next_request_at)
               SELECT %s, d.family, d.reason, d.requests, d.first_missing_at, d.last_request_at,
                      coalesce(d.next_request_at, (
                          SELECT min(j.run_after) FROM ops.fetch_jobs j
                          WHERE d.reason='error' AND j.lane='details' AND j.state='pending'
                            AND j.entity_type='match' AND j.entity_id=d.match_id AND j.family=d.family))
               FROM ops.missing_match_data d WHERE d.match_id=%s ON CONFLICT (match_id, family) DO NOTHING""",
            (keeper, loser),
        )


def _occupied_fixture_days(cur, pairs):
    """Recheck only the two dates of proposed shifts, under their edition locks."""
    shifted = sorted({mid for d, c, _, rule, dr, cr in pairs
                      if rule in ("date_2d", "score_14d") and dr[3] != cr[3] for mid in (d, c)})
    if not shifted:
        return set()
    return {mid for (mid,) in cur.execute(
        """SELECT m.id FROM core.matches m
           JOIN LATERAL (
               SELECT 1 FROM core.matches other
               JOIN core.teams h ON h.id=other.home_team_id
               JOIN core.teams a ON a.id=other.away_team_id
               WHERE other.competition_season_id=m.competition_season_id AND other.season_id=m.season_id
                 AND other.match_date=m.match_date AND other.id<>m.id AND other.status IN ('finished','awarded')
                 AND (coalesce(h.merged_into,h.id),coalesce(a.merged_into,a.id))
                     IN ((m.home_team_id,m.away_team_id),(m.away_team_id,m.home_team_id))
               LIMIT 1
           ) collision ON true WHERE m.id=ANY(%s)""",
        (shifted,),
    )}


def _matching_fixture_reports(reports):
    """Two departing records can disagree even when each fills a blank in the survivor."""
    from itertools import combinations

    rounds, legs, scores = zip(*reports, strict=True)
    return (len(set(rounds) - {None}) <= 1 and len(set(legs) - {None}) <= 1
            and all(combine(left, right) for left, right in combinations(scores, 2)))


def _disputed_pitch_groups(pairs, matches, pitch, opta):
    groups = defaultdict(set)
    for departing, kept, _, rule, *_ in pairs:
        if rule in ("pitch_same_day", "pitch_close_2d", "pitch_same_day_result", "pitch_postponed_replacement"):
            groups[kept].update((departing, kept))
    disputed = set()
    for kept, group in groups.items():
        owners = group & opta
        if len(owners) > 1 or not owners.issubset(pitch) or any(mid not in matches for mid in group):
            disputed.add(kept)
        elif len(group) > 2:
            locked = (matches[mid] for mid in group)
            if not _matching_fixture_reports((row[11], row[12], row[7:11] + row[13:19]) for row in locked):
                disputed.add(kept)
    return disputed


def _past_fixture_rebuilds(conn, calc, pairs, locked):
    """Check coverage while both games still explain the published counts.

    A complete table can lose the second copy of a result. In an incomplete
    edition update only the players on those sheets and their club totals.
    """
    games = defaultdict(dict)
    for old, kept, season, *_ in pairs:
        if season < 2025 and locked[old][4] in ("finished", "awarded"):
            games[season].update((mid, locked[mid][1]) for mid in (old, kept))
    editions = {ed for matches in games.values() for ed in matches.values()}
    rebuild = set(filter_safe_rebuild_editions(conn, editions, agg_conn=calc))
    players = set()
    for season, matches in games.items():
        mids = sorted(mid for mid, ed in matches.items() if ed not in rebuild)
        if mids:
            players.update((matches[mid], pid, team) for mid, pid, team in conn.execute(
                """SELECT match_id, player_id, team_id FROM core.player_match_stats
                   WHERE season_id=%s AND match_id=ANY(%s)
                   UNION ALL
                   SELECT match_id, player_id, team_id FROM core.lineup_players
                   WHERE season_id=%s AND match_id=ANY(%s)""", (season, mids, season, mids),
            ))
    return editions, rebuild, players


def _execute_match_merges(
    conn,
    agg_target,
    match_merge_pairs: list[tuple[int, int, int, str, tuple, tuple]],
    governed_ht_mids: set[int],
    touched_matches: set[int],
    touched_editions: set[int],
    touched_teams: set[int],
    summary: dict,
    *,
    adopt_opta_date: bool = False,
    opta_3c_fx_keys_by_ed: dict[int, set[str]] | None = None,
    opta_3c_withdrawn_mids: set[int] | None = None,
    in_existing_tx: bool = False,
    allow_loser_forecasts: bool = False,
    require_opta_to_pitchapi: bool = False,
    recheck_league=None,
) -> int:
    """Execute atomic, zero-loss match merge:
    Step B (conn, SINGLE atomic tx): sorted fixture_ed locks -> FOR UPDATE parent matches -> recheck protected/scores/rounds,
      published forecasts, conflicting first_z grades & round_teams selections -> move core facts row-by-row by actual PK
      (preserving conflicting non-FK external/Opta payloads with review, disjoint player halves/heatmaps/physical/networks,
      bidirectional 1-to-1 shot facts, match_actions & international_goals) -> non-leased fetch_jobs cleanup ->
      rebind provider_ids -> core.match_redirects (mandatory 195) -> DELETE losers -> bump resource_versions & dirty_scopes!
    Step C (agg_target): transfer frozen published history (agg.player_match_grades first_z, agg.round_teams,
      agg.league_round_matches) onto keepers and purge genuinely rebuildable agg rows for losing fixtures.
    When `in_existing_tx=True`, participates in caller's active `conn` transaction and skips Step C drain (caller drains post-commit).
    """
    if not match_merge_pairs:
        return 0

    # Astra P1 #2: migration 195 (core.match_redirects) is MANDATORY before deleting duplicate matches!
    if not conn.execute("SELECT to_regclass('core.match_redirects') IS NOT NULL").fetchone()[0]:
        raise RuntimeError("MIGRATION_195_REQUIRED: core.match_redirects must exist before merging matches")

    unplayed_statuses = {"not_started", "postponed"}
    dup_mids_all = [d for d, _c, _s, _r, _dr, _cr in match_merge_pairs]
    all_parent_mids = sorted(set(dup_mids_all).union(c for _d, c, *_ in match_merge_pairs))
    ed_lock_ids = sorted(
        {ed for _d, _c, _s, _r, dr, cr in match_merge_pairs for ed in (dr[2], cr[2]) if ed is not None}
    )

    keyed_match_tables = _KEYED_MATCH_TABLES
    core_table_cols = _load_core_match_table_cols(conn)

    def _merge_match_keyed_table(
        cur,
        tbl: str,
        pk_cols: tuple[str, ...],
        fam: str | None,
        preserve_conflicts: bool,
        sid: int,
        d_mid: int,
        c_mid: int,
        moved_families: set[str],
    ) -> None:
        all_cols = core_table_cols.get(tbl)
        if not all_cols:
            return
        d_has = cur.execute(
            sql.SQL("SELECT EXISTS (SELECT 1 FROM core.{t} WHERE season_id = %s AND match_id = %s)").format(
                t=sql.Identifier(tbl)
            ),
            (sid, d_mid),
        ).fetchone()[0]
        if not d_has:
            return
        canon_had = cur.execute(
            sql.SQL("SELECT EXISTS (SELECT 1 FROM core.{t} WHERE season_id = %s AND match_id = %s)").format(
                t=sql.Identifier(tbl)
            ),
            (sid, c_mid),
        ).fetchone()[0]
        if not canon_had:
            upd = cur.execute(
                sql.SQL("UPDATE core.{t} SET match_id = %s WHERE season_id = %s AND match_id = %s").format(
                    t=sql.Identifier(tbl)
                ),
                (c_mid, sid, d_mid),
            )
            if fam and (upd.rowcount or 0) > 0:
                moved_families.add(fam)
            return

        pk_set = {"season_id", "match_id", *pk_cols}
        coalesce_cols = [col for col in all_cols if col not in pk_set and col not in ("updated_at", "fetched_at", "as_of")]
        compare_cols = [col for col in coalesce_cols if col not in _NON_FACTUAL_META_COLS]
        pk_join = (
            sql.SQL(" AND ").join(
                sql.SQL("c.{k} = d.{k}").format(k=sql.Identifier(k))
                for k in pk_cols
            )
            if pk_cols
            else sql.SQL("TRUE")
        )
        set_parts = [
            sql.SQL("{col} = coalesce(c.{col}, d.{col})").format(col=sql.Identifier(col))
            for col in coalesce_cols
        ]
        if "updated_at" in all_cols:
            set_parts.append(sql.SQL("updated_at = now()"))

        if preserve_conflicts:
            compat_cond = (
                sql.SQL(" AND ").join(
                    sql.SQL("(c.{col} IS NULL OR d.{col} IS NULL OR c.{col} = d.{col})").format(col=sql.Identifier(col))
                    for col in compare_cols
                )
                if compare_cols
                else sql.SQL("TRUE")
            )
            if set_parts:
                cur.execute(
                    sql.SQL(
                        """UPDATE core.{t} c
                           SET {sets}
                           FROM core.{t} d
                           WHERE c.season_id = %s AND c.match_id = %s
                             AND d.season_id = %s AND d.match_id = %s
                             AND {pk_join}
                             AND ({compat})"""
                    ).format(
                        t=sql.Identifier(tbl),
                        sets=sql.SQL(", ").join(set_parts),
                        pk_join=pk_join,
                        compat=compat_cond,
                    ),
                    (sid, c_mid, sid, d_mid),
                )
            cur.execute(
                sql.SQL(
                    """DELETE FROM core.{t} d
                       USING core.{t} c
                       WHERE d.season_id = %s AND d.match_id = %s
                         AND c.season_id = %s AND c.match_id = %s
                         AND {pk_join}
                         AND ({compat})"""
                ).format(t=sql.Identifier(tbl), pk_join=pk_join, compat=compat_cond),
                (sid, d_mid, sid, c_mid),
            )
            cur.execute(
                sql.SQL(
                    """UPDATE core.{t} d
                       SET match_id = %s
                       WHERE d.season_id = %s AND d.match_id = %s
                         AND NOT EXISTS (
                           SELECT 1 FROM core.{t} c
                           WHERE c.season_id = %s AND c.match_id = %s AND {pk_join}
                         )"""
                ).format(t=sql.Identifier(tbl), pk_join=pk_join),
                (c_mid, sid, d_mid, sid, c_mid),
            )
            rem = cur.execute(
                sql.SQL("SELECT count(*) FROM core.{t} WHERE season_id = %s AND match_id = %s").format(
                    t=sql.Identifier(tbl)
                ),
                (sid, d_mid),
            ).fetchone()[0]
            if rem > 0:
                record_review(
                    conn,
                    "match",
                    "pitchapi",
                    f"match_fact_conflict:{tbl}:{d_mid}",
                    f"{tbl} {rem} conflicting row(s) on match {d_mid} -> {c_mid}",
                    [c_mid, d_mid],
                    f"CONFLICTING_{tbl.upper()}_PAYLOAD",
                )
        else:
            if set_parts:
                cur.execute(
                    sql.SQL(
                        """UPDATE core.{t} c
                           SET {sets}
                           FROM core.{t} d
                           WHERE c.season_id = %s AND c.match_id = %s
                             AND d.season_id = %s AND d.match_id = %s
                             AND {pk_join}"""
                    ).format(t=sql.Identifier(tbl), sets=sql.SQL(", ").join(set_parts), pk_join=pk_join),
                    (sid, c_mid, sid, d_mid),
                )
            cur.execute(
                sql.SQL(
                    """DELETE FROM core.{t} d
                       USING core.{t} c
                       WHERE d.season_id = %s AND d.match_id = %s
                         AND c.season_id = %s AND c.match_id = %s
                         AND {pk_join}"""
                ).format(t=sql.Identifier(tbl), pk_join=pk_join),
                (sid, d_mid, sid, c_mid),
            )
            cur.execute(
                sql.SQL("UPDATE core.{t} SET match_id = %s WHERE season_id = %s AND match_id = %s").format(
                    t=sql.Identifier(tbl)
                ),
                (c_mid, sid, d_mid),
            )

    # Query agg schema metadata on agg_target (vega_calc!), NOT conn (vega_collect sees 0 agg columns! Astra P1 #13)
    agg_existing_tables = {
        r[0]
        for r in agg_target.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'agg' AND table_type = 'BASE TABLE'"
        )
    }

    # Step B (conn, SINGLE atomic core+ops tx):
    # Acquire fixture_ed locks -> lock core.matches FOR UPDATE -> re-verify fixture identity, FT/HT scores, round, leg,
    # dual published forecasts, conflicting published grades/round_teams, and conflicting FK-cascading match facts ->
    # move core facts row-by-row -> rebind provider_ids -> persist match_redirects -> DELETE losers ->
    # persist durable _fixture_agg_pending journal + bump dirty_scopes BEFORE resource_versions atomically!
    committed_pairs: list[tuple[int, int, int]] = []
    live_dup_mids: list[int] = []
    live_canon_recent: list[tuple[int, int]] = []
    merged_count = 0
    from ..sources.open_matchday_history import WITHDRAWN_IDS as _OMD_PROTECTED_IDS

    tx_ctx = contextlib.nullcontext() if in_existing_tx else conn.transaction()
    with tx_ctx:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '10s'")
            # 1. Acquire sorted edition-level locks FIRST (identical lock & order to Store.save_matches & reconcile_matches!)
            if ed_lock_ids:
                cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended('fixture_ed:' || e::text, 0)) FROM unnest(%s::integer[]) AS e",
                    (ed_lock_ids,),
                )
            # 1b. PN-56d (R2-P0-4): Lock affected competition_seasons FOR SHARE before reading archive_key/cup_key
            #     so concurrent archive/cup_key markers serialize cleanly with match consolidation!
            locked_ed_keys = (
                {
                    r[0]: (r[1], r[2])
                    for r in cur.execute(
                        "SELECT id, archive_key, cup_key FROM core.competition_seasons WHERE id = ANY(%s) ORDER BY id FOR SHARE",
                        (ed_lock_ids,),
                    ).fetchall()
                }
                if ed_lock_ids
                else {}
            )
            # 2. Lock ALL parent core.matches in ascending ID order FOR UPDATE (strictly conflicts with concurrent
            #    FK FOR KEY SHARE inserts into agg.match_forecast_log / agg.match_lineup_forecasts! Astra P0 #4)
            live_matches = {
                r[0]: r[1:]
                for r in cur.execute(
                    """SELECT id, season_id, competition_season_id, match_date, kickoff_at,
                              status::text, home_team_id, away_team_id, home_score, away_score,
                              home_score_ht, away_score_ht, round_id, leg,
                              home_score_90, away_score_90, home_score_et, away_score_et,
                              home_penalty_score, away_penalty_score, first_finished_at,
                              source::text
                       FROM core.matches
                       WHERE id = ANY(%s)
                       ORDER BY id
                       FOR UPDATE""",
                    (all_parent_mids,),
                ).fetchall()
            }
            # 3. Re-verify under lock that NO loser became score-governed AND NEITHER endpoint (d_mid OR c_mid)
            #    became archive-attested, side-corrected, open_matchday/archive source, or marked edition! (PN-56d)
            locked_score_sel_dups = {
                r[0]
                for r in cur.execute(
                    "SELECT match_id FROM core.match_score_selections WHERE match_id = ANY(%s)",
                    (dup_mids_all,),
                ).fetchall()
            }
            locked_archive_both = {
                r[0]
                for r in cur.execute(
                    """SELECT match_id FROM core.archive_match_attestations WHERE match_id = ANY(%s)
                       UNION
                       SELECT match_id FROM core.team_side_corrections WHERE match_id = ANY(%s)""",
                    (all_parent_mids, all_parent_mids),
                ).fetchall()
            } | (set(_OMD_PROTECTED_IDS) & set(all_parent_mids))
            locked_governed_ht = set(governed_ht_mids) | {
                r[0]
                for r in cur.execute(
                    "SELECT match_id FROM core.match_score_selections WHERE score_phase = 'half_time' AND match_id = ANY(%s)",
                    (all_parent_mids,),
                ).fetchall()
            }
            # Retiring a provider key can change which of the two dates
            # is authoritative without updating either match.
            active_keys = cur.execute(
                """SELECT entity_id, provider::text FROM core.provider_ids
                   WHERE entity_type='match' AND provider IN ('pitchapi','opta')
                     AND is_current AND entity_id=ANY(%s)
                   ORDER BY provider, provider_key FOR UPDATE""", (all_parent_mids,),
            ).fetchall()
            pitch = {mid for mid, provider in active_keys if provider == "pitchapi"}
            opta = {mid for mid, provider in active_keys if provider == "opta"}
            pitch_only, opta_only = pitch - opta, opta - pitch
            league_rules = _DATE_ONLY_RULES | {"one_match_two_sources"}
            # Both parents can be unchanged even though a new third match,
            # a return leg or a calendar gap invalidates the proposed pair.
            league_pairs = recheck_league() if recheck_league else {}
            disputed_pitch = _disputed_pitch_groups(match_merge_pairs, live_matches, pitch, opta)
            occupied = _occupied_fixture_days(cur, match_merge_pairs)
            details_by_loser = {}
            # Re-check played facts under FOR UPDATE lock for ghost, postponed replacement, & 2B rules!
            locked_fact_probe_pairs = sorted({
                (int(sid), int(m))
                for d_mid, c_mid, sid, rule, _dr, _cr in match_merge_pairs
                for m in ((d_mid, c_mid) if rule in ("pitch_same_day_result", "pitch_postponed_replacement") else (d_mid,))
                if rule in ("pitch_rescheduled_ghost", "opta_vs_opta_superseded_ghost", "pitch_postponed_replacement", "pitch_same_day_result")
            })
            locked_played_facts = _find_played_fact_mids(cur, locked_fact_probe_pairs) if locked_fact_probe_pairs else set()
            rot_ghost_probe_pairs = sorted({
                (int(sid), int(d_mid))
                for d_mid, _c_mid, sid, rule, _dr, _cr in match_merge_pairs
                if rule in _PREPARED_GHOST_RULES
            })
            locked_played_facts_no_prematch = (
                _find_played_fact_mids(cur, rot_ghost_probe_pairs, ignore_pre_match=True)
                if rot_ghost_probe_pairs
                else set()
            )

            # Verify ALL pairs under lock BEFORE checking agg.match_forecast_log / agg.match_lineup_forecasts!
            verified_pairs: list[tuple[int, int, int, str, tuple, tuple]] = []
            aborted_2a_editions: set[int] = set()
            expected_2a_by_ed: dict[int, int] = Counter(
                c_rec[2] for _d, _c, _s, rule, _dr, c_rec in match_merge_pairs if rule == "pitch_rescheduled_ghost" and c_rec[2] is not None
            )
            friendlies = _friendly_editions(cur, {
                rec[2] for _, _, _, rule, _, rec in match_merge_pairs if rule == "opta_vs_opta_superseded_ghost"
            })
            for d_mid, c_mid, sid, rule, d_rec, c_rec in match_merge_pairs:
                if (
                    c_mid in disputed_pitch
                    or d_mid in occupied or c_mid in occupied
                    or d_mid not in live_matches
                    or c_mid not in live_matches
                    or d_mid in locked_score_sel_dups
                    or d_mid in locked_archive_both
                    or c_mid in locked_archive_both
                ):
                    if rule == "pitch_rescheduled_ghost" and c_rec[2] is not None:
                        aborted_2a_editions.add(c_rec[2])
                    continue
                if require_opta_to_pitchapi and (d_mid not in opta_only or c_mid not in pitch_only):
                    continue
                (
                    d_sid, d_ed, d_day, d_ko, d_st, d_ht, d_at, d_hs, d_as,
                    d_hht, d_aht, d_rid, d_leg, d_h90, d_a90, d_het, d_aet, d_hpen, d_apen, d_fin, d_src,
                ) = live_matches[d_mid]
                (
                    c_sid, c_ed, c_day, c_ko, c_st, c_ht, c_at, c_hs, c_as,
                    c_hht, c_aht, c_rid, c_leg, c_h90, c_a90, c_het, c_aet, c_hpen, c_apen, c_fin, c_src,
                ) = live_matches[c_mid]
                d_ed_ak_ck = locked_ed_keys.get(d_ed)
                c_ed_ak_ck = locked_ed_keys.get(c_ed)
                if (
                    d_src in ("open_matchday", "archive")
                    or c_src in ("open_matchday", "archive")
                    or (d_ed_ak_ck is not None and (d_ed_ak_ck[0] is not None or d_ed_ak_ck[1] is not None))
                    or (c_ed_ak_ck is not None and (c_ed_ak_ck[0] is not None or c_ed_ak_ck[1] is not None))
                ):
                    if rule == "pitch_rescheduled_ghost" and c_rec[2] is not None:
                        aborted_2a_editions.add(c_rec[2])
                    continue
                if d_sid != c_sid:
                    if rule == "pitch_rescheduled_ghost" and c_ed is not None:
                        aborted_2a_editions.add(c_ed)
                    continue
                # Verify fixture identity has NOT changed since planning (Astra P0 stale_match_plan!)
                if (d_sid, d_ed, d_ht, d_at, d_day) != (d_rec[1], d_rec[2], d_rec[4], d_rec[5], d_rec[3]):
                    if rule == "pitch_rescheduled_ghost" and c_ed is not None:
                        aborted_2a_editions.add(c_ed)
                    continue
                if (c_sid, c_ed, c_ht, c_at, c_day) != (c_rec[1], c_rec[2], c_rec[4], c_rec[5], c_rec[3]):
                    if rule == "pitch_rescheduled_ghost" and c_ed is not None:
                        aborted_2a_editions.add(c_ed)
                    continue
                if recheck_league is not None and (rule, d_mid, c_mid) not in league_pairs:
                    continue
                if rule in league_rules and recheck_league is not None:
                    # Reuse the validated plan only if every input to the
                    # decision still agrees under the parent locks.
                    if (d_ed, d_ht, d_at) != (c_ed, c_ht, c_at) or c_mid not in pitch:
                        continue
                    if rule == "one_match_two_sources":
                        if d_mid not in opta_only or c_mid not in pitch_only:
                            continue
                    elif d_mid not in pitch_only or (rule == "moved_known_once" and c_mid not in opta):
                        continue
                # A fixture ID or a date proves no more about individual goals
                # than the nightly pairing. Compare both reports before moving events.
                if rule == "one_match_two_sources" or (
                    rule in {"date_2d", "score_14d", "explicit_match_pair", "regular_edition_tier5"}
                    and d_st in ("finished", "awarded") and c_st in ("finished", "awarded")
                ):
                    details_by_loser[d_mid] = {}
                if (rule in league_rules and recheck_league is not None) or d_mid in details_by_loser:
                    # The league planner includes kick-off. The calendar projection
                    # keeps it separately and matches on the date checked above.
                    if any((row[4], row[11], row[12], *row[7:11], *row[13:19], row[19]) !=
                           (rec[8], rec[9], rec[13], *rec[6:8], *rec[11:13], *rec[14:20], rec[10])
                           or (rule in league_rules and recheck_league is not None and row[3] != rec[20])
                           for row, rec in ((live_matches[d_mid], d_rec), (live_matches[c_mid], c_rec))):
                        continue
                # Re-verify ALL score phases (FT, HT, 90, ET, penalties), round_id, and leg consistency under lock!
                score_leg_pairs = [
                    (d_hht, c_hht), (d_aht, c_aht),
                    (d_h90, c_h90), (d_a90, c_a90),
                    (d_het, c_het), (d_aet, c_aet),
                    (d_hpen, c_hpen), (d_apen, c_apen),
                    (d_leg, c_leg),
                ]
                if rule != "knockout_aet_same_day":
                    score_leg_pairs.extend([(d_hs, c_hs), (d_as, c_as)])
                    if not combine(
                        (d_hs, d_as, d_hht, d_aht, d_h90, d_a90, d_het, d_aet, d_hpen, d_apen),
                        (c_hs, c_as, c_hht, c_aht, c_h90, c_a90, c_het, c_aet, c_hpen, c_apen),
                    ):
                        if rule == "pitch_rescheduled_ghost" and c_ed is not None:
                            aborted_2a_editions.add(c_ed)
                        continue
                if rule not in _PREPARED_GHOST_RULES | {"pitch_rescheduled_ghost", "pitch_same_day_result", "opta_vs_opta_superseded_ghost", "knockout_aet_same_day"}:
                    score_leg_pairs.append((d_rid, c_rid))
                if any(a is not None and b is not None and a != b for a, b in score_leg_pairs):
                    if rule == "pitch_rescheduled_ghost" and c_ed is not None:
                        aborted_2a_editions.add(c_ed)
                    continue
                if rule == "knockout_aet_same_day":
                    if not (
                        d_day == c_day
                        and d_ed is not None and d_ed == c_ed
                        and d_ht == c_ht and d_at == c_at
                        and d_st == "finished" and c_st == "finished"
                        and (c_het, c_aet) == (c_hs, c_as)
                        and c_rec[14:20] == (c_h90, c_a90, c_het, c_aet, c_hpen, c_apen)
                        and d_rec[14:20] == (d_h90, d_a90, d_het, d_aet, d_hpen, d_apen)
                        and d_mid not in pitch
                    ):
                        continue
                    if c_mid not in pitch_only:
                        continue
                    if not _aet_scores_compatible(
                        c_hs, c_as, d_hs, d_as,
                        pa_hht=c_hht, pa_aht=c_aht, opta_hht=d_hht, opta_aht=d_aht,
                        pa_h90=c_h90, pa_a90=c_a90, opta_h90=d_h90, opta_a90=d_a90,
                        pa_het=c_het, pa_aet=c_aet, opta_het=d_het, opta_aet=d_aet,
                        pa_hpen=c_hpen, pa_apen=c_apen, opta_hpen=d_hpen, opta_apen=d_apen,
                    ):
                        continue
                    r_aet_info = (
                        cur.execute("SELECT stage::text, name FROM core.rounds WHERE id = %s", (c_rid,)).fetchone()
                        if c_rid is not None
                        else (None, None)
                    ) or (None, None)
                    c_aet_info = cur.execute(
                        """SELECT c.kind::text, c.name
                           FROM core.competition_seasons cs
                           JOIN core.competitions c ON c.id = cs.competition_id
                           WHERE cs.id = %s""",
                        (c_ed,),
                    ).fetchone() or (None, None)
                    if not _is_aet_knockout_eligible(r_aet_info[0], r_aet_info[1], c_aet_info[0], c_aet_info[1]):
                        continue
                    lu_d_lk = cur.execute(
                        """SELECT lp.team_id, lp.player_id, lp.shirt_number, p.name
                           FROM core.lineup_players lp
                           JOIN core.players p ON p.id = lp.player_id
                           WHERE lp.season_id = %s AND lp.match_id = %s AND lp.team_id IS NOT NULL""",
                        (sid, d_mid),
                    ).fetchall()
                    lu_c_lk = cur.execute(
                        """SELECT lp.team_id, lp.player_id, lp.shirt_number, p.name
                           FROM core.lineup_players lp
                           JOIN core.players p ON p.id = lp.player_id
                           WHERE lp.season_id = %s AND lp.match_id = %s AND lp.team_id IS NOT NULL""",
                        (sid, c_mid),
                    ).fetchall()
                    ht_par_lk = (
                        c_hht is not None and c_aht is not None
                        and d_hht is not None and d_aht is not None
                        and (c_hht, c_aht) == (d_hht, d_aht)
                    )
                    if not _lineup_players_match_aet(lu_d_lk, lu_c_lk, c_ht, c_at, ht_parity=ht_par_lk):
                        continue
                if rule in _PREPARED_GHOST_RULES | {"pitch_rescheduled_ghost", "opta_vs_opta_superseded_ghost"}:
                    ghost_allowed_statuses = unplayed_statuses | ({"canceled"} if rule == "team_rotation_ghost" else set())
                    ghost_facts_set = locked_played_facts_no_prematch if rule in _PREPARED_GHOST_RULES else locked_played_facts
                    has_any_ghost_score = any(
                        v is not None
                        for v in (d_hs, d_as, d_hht, d_aht, d_h90, d_a90, d_het, d_aet, d_hpen, d_apen)
                    )
                    if (
                        d_st not in ghost_allowed_statuses
                        or has_any_ghost_score
                        or d_fin is not None
                        or d_mid in ghost_facts_set
                    ):
                        if rule == "pitch_rescheduled_ghost" and c_ed is not None:
                            aborted_2a_editions.add(c_ed)
                        continue
                    if rule == "pitch_rescheduled_ghost" and (
                        d_mid not in pitch_only or not _rescheduled_survivor(c_mid, c_st, c_hs, c_as, pitch, opta)
                    ):
                        aborted_2a_editions.add(c_ed)
                        continue
                    if rule == "opta_vs_opta_superseded_ghost":
                        if d_mid not in opta_only or c_mid not in opta_only:
                            continue
                        if not (c_st == "finished" and c_hs is not None and c_as is not None):
                            continue
                        if (d_rec[9] is not None and d_rid is None) or (c_rec[9] is not None and c_rid is None):
                            continue
                        is_withdrawn_only = bool(opta_3c_withdrawn_mids and d_mid in opta_3c_withdrawn_mids)
                        if d_rid is not None and c_rid is not None:
                            rmap_2c = dict(
                                cur.execute(
                                    "SELECT id, stage::text FROM core.rounds WHERE id = ANY(%s)",
                                    ([d_rid, c_rid],),
                                ).fetchall()
                            )
                            d_stg, c_stg = rmap_2c.get(d_rid), rmap_2c.get(c_rid)
                            if d_stg is None or c_stg is None or d_stg != c_stg:
                                continue
                        elif (d_rid is None) != (c_rid is None):
                            if not is_withdrawn_only:
                                continue
                        if not is_withdrawn_only:
                            if c_ed in friendlies:
                                continue
                            now_utc_lk = datetime.now(timezone.utc)
                            if d_day is None or (now_utc_lk.date() - d_day).days < 7:
                                continue
                            if d_ko is not None and (now_utc_lk - d_ko).total_seconds() < 7 * 86400:
                                continue
                if rule == "pitch_postponed_replacement":
                    if d_rid is None or c_rid is None or d_rid != c_rid or d_day is None or c_day is None:
                        continue
                    d_unplayed_postp = (
                        d_st == "postponed"
                        and all(score is None for score in (d_hs, d_as, d_hht, d_aht, d_h90, d_a90, d_het, d_aet, d_hpen, d_apen))
                        and d_fin is None and d_mid not in locked_played_facts
                    )
                    c_unplayed_postp = (
                        c_st == "postponed"
                        and all(score is None for score in (c_hs, c_as, c_hht, c_aht, c_h90, c_a90, c_het, c_aet, c_hpen, c_apen))
                        and c_fin is None and c_mid not in locked_played_facts
                    )
                    if d_unplayed_postp and not c_unplayed_postp:
                        postp_day, repl_st, repl_day, repl_fin = d_day, c_st, c_day, c_fin
                    elif c_unplayed_postp and not d_unplayed_postp:
                        postp_day, repl_st, repl_day, repl_fin = c_day, d_st, d_day, d_fin
                    else:
                        continue
                    if (
                        repl_st not in ("not_started", "in_play", "finished")
                        or repl_day <= postp_day
                        or (repl_fin is not None and repl_fin.date() < postp_day)
                    ):
                        continue
                if rule == "pitch_same_day_result":
                    if not (
                        d_day == c_day
                        and d_st == "finished" and c_st == "finished"
                        and d_hs is not None and d_as is not None
                        and (d_hs, d_as) == (c_hs, c_as)
                    ):
                        continue
                    if d_ko is not None and c_ko is not None and abs((d_ko - c_ko).total_seconds()) > 7200:
                        continue
                    if d_rid is not None and c_rid is not None and d_rid != c_rid:
                        r_info_2b = cur.execute(
                            "SELECT stage::text, name FROM core.rounds WHERE id = ANY(%s)",
                            ([d_rid, c_rid],),
                        ).fetchall()
                        if len(r_info_2b) < 2 or any(
                            stg != "regular" or _SAME_DAY_KNOCKOUT_ROUND_RE.search(rname or "")
                            for stg, rname in r_info_2b
                        ):
                            continue
                    if d_mid in locked_played_facts and c_mid in locked_played_facts:
                        s_d = set(
                            cur.execute(
                                "SELECT team_id, player_id FROM core.lineup_players WHERE season_id=%s AND match_id=%s AND is_starter IS TRUE AND team_id IS NOT NULL",
                                (sid, d_mid),
                            ).fetchall()
                        )
                        s_c = set(
                            cur.execute(
                                "SELECT team_id, player_id FROM core.lineup_players WHERE season_id=%s AND match_id=%s AND is_starter IS TRUE AND team_id IS NOT NULL",
                                (sid, c_mid),
                            ).fetchall()
                        )
                        if d_ht != c_ht or d_at != c_at or not _starters_match_both_teams(s_d, s_c, c_ht, c_at):
                            continue
                verified_pairs.append((d_mid, c_mid, sid, rule, d_rec, c_rec))

            # PN-54 (Astra P0 #4): Because conn holds FOR UPDATE on core.matches, NO concurrent transaction can commit
            # a new FK row into agg.match_forecast_log or agg.match_lineup_forecasts until conn commits; this READ COMMITTED
            # SELECT on agg_target therefore sees EVERY committed forecast with ZERO TOCTOU race!
            final_pairs: list[tuple[int, int, int, str, tuple, tuple]] = []
            canon_fz_wins_set: set[tuple[int, int, int]] = set()
            if verified_pairs:
                ver_all_mids = sorted({m for d, c, _s, _r, _dr, _cr in verified_pairs for m in (d, c)})
                forecast_mids: set[int] = set()
                if "match_forecast_log" in agg_existing_tables:
                    forecast_mids = {
                        r[0]
                        for r in agg_target.execute(
                            "SELECT match_id FROM agg.match_forecast_log WHERE match_id = ANY(%s)",
                            (ver_all_mids,),
                        ).fetchall()
                    }
                lineup_forecast_mids: set[tuple[int, int]] = set()
                if "match_lineup_forecasts" in agg_existing_tables:
                    lineup_forecast_mids = {
                        (int(r[0]), int(r[1]))
                        for r in agg_target.execute(
                            "SELECT season_id, match_id FROM agg.match_lineup_forecasts WHERE match_id = ANY(%s)",
                            (ver_all_mids,),
                        ).fetchall()
                    }
                for item in verified_pairs:
                    d_mid, c_mid, sid, rule, d_rec, c_rec = item
                    if d_mid in details_by_loser:
                        # Calendar repairs already reserve both cup legs. One feed
                        # can omit the leg when the other uniquely identifies it.
                        if _league_coverage_conflict(
                            cur, d_rec, c_rec, lock=True, plan=details_by_loser[d_mid],
                            allow_missing_leg=rule in {"date_2d", "score_14d"},
                            retain_player_votes=rule == "date_2d" and d_mid in opta_only and c_mid in pitch_only,
                        ):
                            continue
                        if rule == "one_match_two_sources" and recheck_league and league_pairs.get((rule, d_mid, c_mid)) != details_by_loser[d_mid]:
                            continue
                        if _league_shot_annotations(agg_target, sid, d_mid) or _different_forecasts(agg_target, sid, d_mid, c_mid):
                            continue
                    elif "shot_trajectories" in agg_existing_tables and agg_target.execute(
                        """SELECT 1 FROM agg.shot_trajectories WHERE season_id=%s AND match_id=%s
                           AND (source <> 'opta_qualifiers' OR swerve_signed_m IS NOT NULL) LIMIT 1""",
                        (sid, d_mid),
                    ).fetchone():
                        # Same-provider merges can renumber a shot. The independent
                        # video measurement cannot be rebuilt from the surviving feed.
                        if rule == "pitch_rescheduled_ghost" and c_rec[2] is not None:
                            aborted_2a_editions.add(c_rec[2])
                        continue
                    if d_mid in forecast_mids and rule not in _DATE_ONLY_RULES and not (allow_loser_forecasts and c_mid in forecast_mids):
                        reason = "DUAL_PUBLISHED_FORECAST_LOG" if c_mid in forecast_mids else "LOSER_RETAINED_FORECAST_LOG"
                        record_review(
                            conn, "match", "pitchapi", f"loser_forecast:{d_mid}", f"match {d_mid} -> {c_mid}",
                            [c_mid, d_mid], reason,
                        )
                        if rule == "pitch_rescheduled_ghost" and c_rec[2] is not None:
                            aborted_2a_editions.add(c_rec[2])
                        continue
                    if (sid, d_mid) in lineup_forecast_mids and rule not in _DATE_ONLY_RULES and not (allow_loser_forecasts and (sid, c_mid) in lineup_forecast_mids):
                        reason = "DUAL_LINEUP_FORECAST" if (sid, c_mid) in lineup_forecast_mids else "LOSER_RETAINED_LINEUP_FORECAST"
                        record_review(
                            conn, "match", "pitchapi", f"loser_lineup_forecast:{d_mid}", f"match {d_mid} -> {c_mid}",
                            [c_mid, d_mid], reason,
                        )
                        if rule == "pitch_rescheduled_ghost" and c_rec[2] is not None:
                            aborted_2a_editions.add(c_rec[2])
                        continue
                    # PN-69: For knockout_aet_same_day & pitch_same_day_result (ONLY when forecasts=0 on BOTH
                    # endpoints and round_teams conflicts=0), canonical c_mid's published first_z wins!
                    # All other rules and forecast-bearing pairs strictly retain CONFLICTING_PUBLISHED_FIRST_GRADE.
                    pair_has_any_forecast = (
                        d_mid in forecast_mids
                        or c_mid in forecast_mids
                        or (sid, d_mid) in lineup_forecast_mids
                        or (sid, c_mid) in lineup_forecast_mids
                    )
                    allow_canon_first_z = (
                        rule in _DUPLICATE_MATCH_FIRST_Z_CANON_WINS_RULES
                        and (not pair_has_any_forecast or rule == "one_match_two_sources")
                    )
                    if not allow_canon_first_z and "player_match_grades" in agg_existing_tables and agg_target.execute(
                        """SELECT EXISTS (
                             SELECT 1 FROM agg.player_match_grades d
                             JOIN agg.player_match_grades c
                               ON c.season_id = d.season_id AND c.player_id = d.player_id AND c.match_id = %s
                             WHERE d.season_id = %s AND d.match_id = %s
                               AND c.first_z IS NOT NULL AND d.first_z IS NOT NULL
                               AND c.first_z <> d.first_z
                           )""",
                        (c_mid, sid, d_mid),
                    ).fetchone()[0]:
                        record_review(
                            conn, "match", "pitchapi", f"conflict_first_grade:{d_mid}", f"match {d_mid} -> {c_mid}",
                            [c_mid, d_mid], "CONFLICTING_PUBLISHED_FIRST_GRADE",
                        )
                        if rule == "pitch_rescheduled_ghost" and c_rec[2] is not None:
                            aborted_2a_editions.add(c_rec[2])
                        continue
                    if "round_teams" in agg_existing_tables and agg_target.execute(
                        """SELECT EXISTS (
                             SELECT 1 FROM agg.round_teams d
                             JOIN agg.round_teams c
                               ON c.competition_season_id = d.competition_season_id
                              AND c.round_key = d.round_key
                              AND c.player_id = d.player_id
                              AND c.match_id = %s
                             WHERE d.match_id = %s
                           )""",
                        (c_mid, d_mid),
                    ).fetchone()[0]:
                        record_review(
                            conn, "match", "pitchapi", f"conflict_round_team:{d_mid}", f"match {d_mid} -> {c_mid}",
                            [c_mid, d_mid], "CONFLICTING_ROUND_TEAM_SELECTION",
                        )
                        if rule == "pitch_rescheduled_ghost" and c_rec[2] is not None:
                            aborted_2a_editions.add(c_rec[2])
                        continue
                    # Astra R5 P0-5 + PN-67 + PN-69: Defer fixture merge when BOTH endpoints carry conflicting non-NULL
                    # factual payloads on any FK-cascading keyed match table (prevents silent cascade erasure!).
                    # - knockout_aet_same_day: allow the 5 shared cross-provider tables (PitchAPI calibrated wins).
                    # - pitch_same_day_result: allow the 11 PitchAPI recalibration stat/derived tables (c_mid non-NULL wins).
                    if rule == "knockout_aet_same_day":
                        pair_skip_tables = _AET_SHARED_CROSS_PROVIDER_TABLES
                    elif rule == "pitch_same_day_result":
                        pair_skip_tables = _PITCH_DUP_COALESCIBLE_TABLES
                    elif rule in _PREPARED_GHOST_RULES:
                        pair_skip_tables = _PRE_MATCH_GHOST_TABLES
                    else:
                        pair_skip_tables = frozenset()
                    conflict_tbl = _find_fk_table_conflict(
                        cur,
                        sid,
                        d_mid,
                        c_mid,
                        core_table_cols=core_table_cols,
                        skip_tables=pair_skip_tables,
                        lock_figures=True,
                    )
                    if conflict_tbl is not None:
                        record_review(
                            conn,
                            "match",
                            "pitchapi",
                            f"conflict_match_fact:{conflict_tbl}:{d_mid}",
                            f"{conflict_tbl} conflicting payload on match {d_mid} -> {c_mid}",
                            [c_mid, d_mid],
                            f"CONFLICTING_{conflict_tbl.upper()}_PAYLOAD",
                        )
                        if rule == "pitch_rescheduled_ghost" and c_rec[2] is not None:
                            aborted_2a_editions.add(c_rec[2])
                        continue
                    if allow_canon_first_z:
                        canon_fz_wins_set.add((d_mid, c_mid, sid))
                    final_pairs.append(item)

            # Claude R6 P1-C + Astra R6 components.py #1: When multiple duplicate losers (d1, d2 -> c) merge into
            # the SAME keeper in one batch, preflight pairwise conflicts across ALL sibling losers projecting to c
            # (all 16 FK-cascading keyed tables, agg.player_match_grades first_z, and agg.round_teams)!
            if len(final_pairs) >= 2:
                by_keeper: dict[tuple[int, int], list[tuple[int, int, int, str, tuple, tuple]]] = defaultdict(list)
                for item in final_pairs:
                    by_keeper[(item[2], item[1])].append(item)
                deferred_sibling_mids: set[int] = set()
                for (sid_g, c_mid_g), grp in by_keeper.items():
                    if len(grp) < 2:
                        continue
                    for idx_a in range(len(grp)):
                        d_a = grp[idx_a][0]
                        for idx_b in range(idx_a + 1, len(grp)):
                            d_b = grp[idx_b][0]
                            both_dates = {grp[idx_a][3], grp[idx_b][3]} <= _PREPARED_GHOST_RULES
                            sib_tbl = _find_fk_table_conflict(
                                cur, sid_g, d_a, d_b, core_table_cols=core_table_cols,
                                skip_tables=_PRE_MATCH_GHOST_TABLES if both_dates else frozenset(),
                            )
                            if sib_tbl is not None:
                                record_review(
                                    conn,
                                    "match",
                                    "pitchapi",
                                    f"conflict_sibling_fact:{sib_tbl}:{min(d_a, d_b)}:{max(d_a, d_b)}",
                                    f"{sib_tbl} conflicting sibling payload on matches {d_a}, {d_b} -> {c_mid_g}",
                                    [c_mid_g, d_a, d_b],
                                    f"CONFLICTING_{sib_tbl.upper()}_PAYLOAD",
                                )
                                deferred_sibling_mids.update((d_a, d_b))
                                continue
                            if "player_match_grades" in agg_existing_tables and agg_target.execute(
                                """SELECT EXISTS (
                                     SELECT 1 FROM agg.player_match_grades a
                                     JOIN agg.player_match_grades b
                                       ON b.season_id = a.season_id AND b.player_id = a.player_id AND b.match_id = %s
                                     WHERE a.season_id = %s AND a.match_id = %s
                                       AND a.first_z IS NOT NULL AND b.first_z IS NOT NULL
                                       AND a.first_z <> b.first_z
                                   )""",
                                (d_b, sid_g, d_a),
                            ).fetchone()[0]:
                                record_review(
                                    conn,
                                    "match",
                                    "pitchapi",
                                    f"conflict_sibling_first_grade:{min(d_a, d_b)}:{max(d_a, d_b)}",
                                    f"sibling first_z conflict on matches {d_a}, {d_b} -> {c_mid_g}",
                                    [c_mid_g, d_a, d_b],
                                    "CONFLICTING_PUBLISHED_FIRST_GRADE",
                                )
                                deferred_sibling_mids.update((d_a, d_b))
                                continue
                            if "round_teams" in agg_existing_tables and agg_target.execute(
                                """SELECT EXISTS (
                                     SELECT 1 FROM agg.round_teams a
                                     JOIN agg.round_teams b
                                       ON b.competition_season_id = a.competition_season_id
                                      AND b.round_key = a.round_key
                                      AND b.player_id = a.player_id
                                      AND b.match_id = %s
                                     WHERE a.match_id = %s
                                   )""",
                                (d_b, d_a),
                            ).fetchone()[0]:
                                record_review(
                                    conn,
                                    "match",
                                    "pitchapi",
                                    f"conflict_sibling_round_team:{min(d_a, d_b)}:{max(d_a, d_b)}",
                                    f"sibling round_teams conflict on matches {d_a}, {d_b} -> {c_mid_g}",
                                    [c_mid_g, d_a, d_b],
                                    "CONFLICTING_ROUND_TEAM_SELECTION",
                                )
                                deferred_sibling_mids.update((d_a, d_b))
                if deferred_sibling_mids:
                    for item in final_pairs:
                        if item[0] in deferred_sibling_mids and item[3] == "pitch_rescheduled_ghost" and item[5][2] is not None:
                            aborted_2a_editions.add(item[5][2])
                    final_pairs = [item for item in final_pairs if item[0] not in deferred_sibling_mids]

            # A long reschedule is proved by the whole calendar. One
            # blocked pair removes that proof for the other dates too.
            def long_dates(pairs):
                return Counter(rec[2] for _, _, _, rule, _, rec in pairs if rule == "regular_edition_tier5")

            blocked = long_dates(match_merge_pairs) - long_dates(final_pairs)
            if blocked:
                final_pairs = [pair for pair in final_pairs if pair[3] != "regular_edition_tier5" or pair[5][2] not in blocked]

            # PN-54 / PN-56i 2A all-or-nothing per edition under fixture_ed lock: if ANY ghost in an edition was blocked,
            # OR the LIVE core.matches multiset of ed_2a minus ghost_mids_2a breaks exact T*(T-1) bijection (e.g. a
            # cooperating writer committed an extra row before our lock), abort ALL 2A pairs for that edition!
            if expected_2a_by_ed:
                eligible = {ed for ed, in cur.execute(
                    """SELECT cs.id FROM core.competition_seasons cs JOIN core.competitions c ON c.id=cs.competition_id
                       WHERE cs.id=ANY(%s) AND c.kind='league'""", (sorted(expected_2a_by_ed),),
                )}
                aborted_2a_editions.update(expected_2a_by_ed.keys() - eligible)
                aborted_2a_editions.update(_find_playoff_editions(cur, sorted(eligible)))
                live_2a_by_ed = Counter(c_rec[2] for _d, _c, _s, rule, _dr, c_rec in final_pairs if rule == "pitch_rescheduled_ghost")
                for ed_2a, exp_cnt in expected_2a_by_ed.items():
                    if ed_2a in aborted_2a_editions or live_2a_by_ed.get(ed_2a, 0) != exp_cnt:
                        aborted_2a_editions.add(ed_2a)
                        continue
                    ghost_mids_2a = {
                        d_mid
                        for d_mid, _c, _s, rule, _dr, c_rec in final_pairs
                        if rule == "pitch_rescheduled_ghost" and c_rec[2] == ed_2a
                    }
                    live_ed_rows = cur.execute(
                        "SELECT id, home_team_id, away_team_id, match_date FROM core.matches WHERE competition_season_id = %s",
                        (ed_2a,),
                    ).fetchall()
                    surv_ed_rows = [r for r in live_ed_rows if r[0] not in ghost_mids_2a]
                    if any(r[3] is None for r in surv_ed_rows) or not _complete_home_and_away(
                        (home, away) for _mid, home, away, _day in surv_ed_rows
                    ):
                        aborted_2a_editions.add(ed_2a)
                if aborted_2a_editions:
                    final_pairs = [
                        item for item in final_pairs
                        if not (item[3] == "pitch_rescheduled_ghost" and item[5][2] in aborted_2a_editions)
                    ]

            # Astra R3 P1-1: Re-certify Stage 3c Opta withdrawal coverage against LIVE current edition keys under
            # the held fixture_ed lock so a newly committed fixture absent from the export aborts withdrawal-only merges!
            if opta_3c_withdrawn_mids and final_pairs:
                eds_3c_w = sorted({
                    item[5][2]
                    for item in final_pairs
                    if item[3] == "opta_vs_opta_superseded_ghost"
                    and item[0] in opta_3c_withdrawn_mids
                    and item[5][2] is not None
                })
                if eds_3c_w:
                    live_3c_ok_pairs: set[tuple[int, int]] = set()
                    for ed_3c in eds_3c_w:
                        fx_keys_ed = (opta_3c_fx_keys_by_ed or {}).get(ed_3c)
                        if not fx_keys_ed:
                            continue
                        live_3c_rows = cur.execute(
                            """SELECT m.id, pi.provider_key
                               FROM core.matches m
                               JOIN core.provider_ids pi
                                 ON pi.entity_type = 'match' AND pi.provider = 'opta' AND pi.is_current AND pi.entity_id = m.id
                               WHERE m.competition_season_id = %s""",
                            (ed_3c,),
                        ).fetchall()
                        live_key_by_mid = {r[0]: r[1] for r in live_3c_rows}
                        live_db_opta_keys = set(live_key_by_mid.values())
                        ed_3c_pairs = [
                            item for item in final_pairs
                            if item[3] == "opta_vs_opta_superseded_ghost" and item[5][2] == ed_3c
                        ]
                        live_ghost_keys = {live_key_by_mid[item[0]] for item in ed_3c_pairs if item[0] in live_key_by_mid}
                        live_non_ghost_keys = live_db_opta_keys - live_ghost_keys
                        ed_cert_ok = (
                            live_non_ghost_keys.issubset(fx_keys_ed)
                            and (
                                len(live_db_opta_keys) < 2
                                or len(fx_keys_ed) >= max(2, len(live_db_opta_keys) - len(live_ghost_keys))
                            )
                        )
                        if not ed_cert_ok:
                            continue
                        for item in ed_3c_pairs:
                            g_k = live_key_by_mid.get(item[0])
                            c_k = live_key_by_mid.get(item[1])
                            if g_k is not None and c_k is not None and g_k not in fx_keys_ed and c_k in fx_keys_ed:
                                live_3c_ok_pairs.add((item[0], item[1]))
                    final_pairs = [
                        item for item in final_pairs
                        if not (
                            item[3] == "opta_vs_opta_superseded_ghost"
                            and item[0] in opta_3c_withdrawn_mids
                            and (item[0], item[1]) not in live_3c_ok_pairs
                        )
                    ]

            local_touched_eds, past_rebuild, past_players = _past_fixture_rebuilds(
                conn, agg_target, final_pairs, live_matches,
            )
            local_touched_mids: set[int] = set()
            local_touched_teams: set[int] = set()

            for d_mid, c_mid, sid, rule, d_rec, c_rec in final_pairs:
                d_st = live_matches[d_mid][4]
                c_ed = live_matches[c_mid][1]
                c_st = live_matches[c_mid][4]

                committed_pairs.append((d_mid, c_mid, sid))
                live_dup_mids.append(d_mid)
                if sid >= 2025:
                    live_canon_recent.append((sid, c_mid))

                touched_matches.add(c_mid)
                local_touched_mids.add(c_mid)
                if c_ed and sid >= 2025:
                    touched_editions.add(c_ed)
                    local_touched_eds.add(c_ed)
                touched_teams.update(c_rec[4:6])
                local_touched_teams.update(c_rec[4:6])

                # 4. Enrich canonical core.matches row (for 2A pitch_rescheduled_ghost & team_rotation_ghost:
                #    SKIP UPDATE core.matches completely so obsolete ghost fields NEVER touch keeper! PN-56i / PN-110)
                ht_governed = c_mid in locked_governed_ht
                summary_moved = False
                is_ghost_rule = rule == "pitch_rescheduled_ghost" or rule in _PREPARED_GHOST_RULES
                is_live_progression = (not is_ghost_rule) and (
                    (c_st == "postponed" and d_st in ("not_started", "in_play", "finished", "awarded"))
                    or (c_st == "not_started" and d_st in ("in_play", "finished", "awarded"))
                    or (c_st in ("in_play", "suspended") and d_st in ("finished", "awarded"))
                )
                promote_loser_pitch_key = bool(rule.startswith("pitch_") and not is_ghost_rule and is_live_progression and d_mid in pitch)
                eff_adopt_opta = bool(adopt_opta_date and (d_mid in opta_only))
                moved_families: set[str] = set()
                if d_mid in details_by_loser:
                    _align_match_details(cur, sid, d_mid, c_mid, details_by_loser[d_mid], moved_families)
                if is_ghost_rule:
                    if rule in _PREPARED_GHOST_RULES:
                        # Discard obsolete pre-match forecast lineups & h2h on the retired ghost loser
                        # so they never overwrite or collide with the live keeper (PN-110).
                        for pre_tbl in ("lineup_players", "lineups", "match_h2h_meetings", "match_h2h"):
                            cur.execute(
                                sql.SQL("DELETE FROM core.{t} WHERE season_id = %s AND match_id = %s").format(
                                    t=sql.Identifier(pre_tbl)
                                ),
                                (sid, d_mid),
                            )
                elif is_live_progression:
                    summary_moved = True
                    cur.execute(
                        """UPDATE core.matches c
                           SET status = d.status,
                               match_date = coalesce(d.match_date, c.match_date),
                               kickoff_at = CASE
                                 WHEN d.match_date IS DISTINCT FROM c.match_date THEN d.kickoff_at
                                 ELSE coalesce(d.kickoff_at, c.kickoff_at)
                               END,
                               home_score = coalesce(d.home_score, c.home_score),
                               away_score = coalesce(d.away_score, c.away_score),
                               home_score_ht = CASE WHEN %s THEN c.home_score_ht ELSE coalesce(d.home_score_ht, c.home_score_ht) END,
                               away_score_ht = CASE WHEN %s THEN c.away_score_ht ELSE coalesce(d.away_score_ht, c.away_score_ht) END,
                               home_score_90 = coalesce(d.home_score_90, c.home_score_90),
                               away_score_90 = coalesce(d.away_score_90, c.away_score_90),
                               home_score_et = coalesce(d.home_score_et, c.home_score_et),
                               away_score_et = coalesce(d.away_score_et, c.away_score_et),
                               home_penalty_score = coalesce(d.home_penalty_score, c.home_penalty_score),
                               away_penalty_score = coalesce(d.away_penalty_score, c.away_penalty_score),
                               venue_id = coalesce(d.venue_id, c.venue_id),
                               referee_id = coalesce(d.referee_id, c.referee_id),
                               round_id = coalesce(c.round_id, d.round_id),
                               leg = coalesce(c.leg, d.leg),
                               has_playoff = coalesce(c.has_playoff, d.has_playoff),
                               attendance = coalesce(d.attendance, c.attendance),
                               note = coalesce(c.note, d.note),
                               source = CASE WHEN %s AND d.status = 'finished' THEN 'opta'::core.provider ELSE c.source END,
                               first_finished_at = CASE WHEN d.status = 'finished' THEN coalesce(c.first_finished_at, d.first_finished_at, now()) ELSE c.first_finished_at END,
                               revision = c.revision + 1,
                               updated_at = now()
                           FROM core.matches d
                           WHERE c.id = %s AND d.id = %s""",
                        (ht_governed, ht_governed, eff_adopt_opta, c_mid, d_mid),
                    )
                elif eff_adopt_opta and d_st in unplayed_statuses and c_st in unplayed_statuses:
                    # Astra P2 #1: clear obsolete kickoff_at when match_date shifts to a different calendar day!
                    # Fable P2 + Astra R2: preserve BOTH c.source AND keeper summary provenance on Tier 5 and
                    # explicit_match_pair so PitchAPI stays schedule/live owner on unplayed fixtures until full-time!
                    keep_src = rule in ("regular_edition_tier5", "explicit_match_pair")
                    summary_moved = not keep_src
                    cur.execute(
                        """UPDATE core.matches c
                           SET status = d.status,
                               match_date = coalesce(d.match_date, c.match_date),
                               kickoff_at = CASE
                                 WHEN d.match_date IS DISTINCT FROM c.match_date THEN d.kickoff_at
                                 ELSE coalesce(d.kickoff_at, c.kickoff_at)
                               END,
                               venue_id = coalesce(c.venue_id, d.venue_id),
                               referee_id = coalesce(c.referee_id, d.referee_id),
                               round_id = coalesce(c.round_id, d.round_id),
                               leg = coalesce(c.leg, d.leg),
                               has_playoff = coalesce(c.has_playoff, d.has_playoff),
                               attendance = coalesce(c.attendance, d.attendance),
                               note = coalesce(c.note, d.note),
                               source = CASE WHEN %s THEN c.source ELSE 'opta'::core.provider END,
                               revision = c.revision + 1,
                               updated_at = now()
                           FROM core.matches d
                           WHERE c.id = %s AND d.id = %s""",
                        (keep_src, c_mid, d_mid),
                    )
                else:
                    keep_metadata = rule == "opta_vs_opta_superseded_ghost"
                    is_aet_merge = (rule == "knockout_aet_same_day")
                    cur.execute(
                        """UPDATE core.matches c
                           SET home_score = coalesce(c.home_score, d.home_score),
                               away_score = coalesce(c.away_score, d.away_score),
                               home_score_ht = CASE WHEN %s THEN c.home_score_ht ELSE coalesce(c.home_score_ht, d.home_score_ht) END,
                               away_score_ht = CASE WHEN %s THEN c.away_score_ht ELSE coalesce(c.away_score_ht, d.away_score_ht) END,
                               home_score_90 = coalesce(c.home_score_90, d.home_score_90, CASE WHEN %s THEN d.home_score ELSE NULL END),
                               away_score_90 = coalesce(c.away_score_90, d.away_score_90, CASE WHEN %s THEN d.away_score ELSE NULL END),
                               home_score_et = coalesce(c.home_score_et, d.home_score_et),
                               away_score_et = coalesce(c.away_score_et, d.away_score_et),
                               home_penalty_score = coalesce(c.home_penalty_score, d.home_penalty_score),
                               away_penalty_score = coalesce(c.away_penalty_score, d.away_penalty_score),
                               kickoff_at = CASE
                                 WHEN c.kickoff_at IS NOT NULL THEN c.kickoff_at
                                 WHEN d.match_date IS NOT DISTINCT FROM c.match_date THEN d.kickoff_at
                                 ELSE NULL
                               END,
                               venue_id = coalesce(c.venue_id, d.venue_id),
                               referee_id = coalesce(c.referee_id, d.referee_id),
                               round_id = coalesce(c.round_id, d.round_id),
                               leg = CASE WHEN %s THEN c.leg ELSE coalesce(c.leg, d.leg) END,
                               has_playoff = CASE WHEN %s THEN c.has_playoff ELSE coalesce(c.has_playoff, d.has_playoff) END,
                               attendance = coalesce(c.attendance, d.attendance),
                               note = coalesce(c.note, d.note),
                               revision = c.revision + 1,
                               updated_at = now()
                           FROM core.matches d
                           WHERE c.id = %s AND d.id = %s""",
                        (ht_governed, ht_governed, is_aet_merge, is_aet_merge, keep_metadata, keep_metadata, c_mid, d_mid),
                    )

                # 6. All keyed per-team, per-player, per-period, per-edge, and match tables (Astra R4 P0-7/P0-8 + R5 P0-5/P1-5):
                #    merge row-by-row by actual PK, coalescing compatible NULLs (including Opta xMetrics on player_match_stats
                #    and team_match_stats) and retaining conflicting non-FK external/Opta payloads + external match keys!
                if summary_moved:
                    moved_families.add("summary")
                for tbl, pk_cols, fam, preserve_conflicts in keyed_match_tables:
                    _merge_match_keyed_table(
                        cur, tbl, pk_cols, fam, preserve_conflicts, sid, d_mid, c_mid, moved_families
                    )

                # 8. core.match_actions: merge DISTINCT & conflicting rows across ALL factual columns
                #    (Astra P0 history + Astra R6 fixtures.py #2: never discard conflicting qualifiers/payloads!)
                canon_has_actions = cur.execute(
                    "SELECT EXISTS (SELECT 1 FROM core.match_actions WHERE season_id = %s AND match_id = %s)",
                    (sid, c_mid),
                ).fetchone()[0]
                if not canon_has_actions:
                    cur.execute(
                        "UPDATE core.match_actions SET match_id = %s WHERE season_id = %s AND match_id = %s",
                        (c_mid, sid, d_mid),
                    )
                else:
                    # Coalesce compatible NULL factual columns on strict 1-to-1 same event_id pairs
                    cur.execute(
                        """WITH same_ev AS (
                             SELECT c.ordinal AS c_ord, d.ordinal AS d_ord,
                                    d.type_code, d.period_code, d.minute, d.second, d.team_id, d.player_id,
                                    d.x, d.y, d.end_x, d.end_y, d.outcome_code, d.qualifiers,
                                    d.source_team_key, d.source_player_key,
                                    count(*) OVER (PARTITION BY c.ordinal) AS c_deg,
                                    count(*) OVER (PARTITION BY d.ordinal) AS d_deg
                             FROM core.match_actions c
                             JOIN core.match_actions d
                               ON c.season_id = %s AND c.match_id = %s
                              AND d.season_id = %s AND d.match_id = %s
                              AND c.event_id IS NOT NULL AND d.event_id = c.event_id
                              AND (c.type_code IS NULL OR d.type_code IS NULL OR c.type_code = d.type_code)
                              AND (c.period_code IS NULL OR d.period_code IS NULL OR c.period_code = d.period_code)
                              AND (c.minute IS NULL OR d.minute IS NULL OR c.minute = d.minute)
                              AND (c.second IS NULL OR d.second IS NULL OR c.second = d.second)
                              AND (c.team_id IS NULL OR d.team_id IS NULL OR c.team_id = d.team_id)
                              AND (c.player_id IS NULL OR d.player_id IS NULL OR c.player_id = d.player_id)
                              AND (c.x IS NULL OR d.x IS NULL OR c.x = d.x)
                              AND (c.y IS NULL OR d.y IS NULL OR c.y = d.y)
                              AND (c.end_x IS NULL OR d.end_x IS NULL OR c.end_x = d.end_x)
                              AND (c.end_y IS NULL OR d.end_y IS NULL OR c.end_y = d.end_y)
                              AND (c.outcome_code IS NULL OR d.outcome_code IS NULL OR c.outcome_code = d.outcome_code)
                              AND (c.qualifiers IS NULL OR d.qualifiers IS NULL OR c.qualifiers = d.qualifiers)
                              AND (c.source_team_key IS NULL OR d.source_team_key IS NULL OR c.source_team_key = d.source_team_key)
                              AND (c.source_player_key IS NULL OR d.source_player_key IS NULL OR c.source_player_key = d.source_player_key)
                           ),
                           matched AS (SELECT * FROM same_ev WHERE c_deg = 1 AND d_deg = 1)
                           UPDATE core.match_actions c
                           SET type_code = coalesce(c.type_code, m.type_code),
                               period_code = coalesce(c.period_code, m.period_code),
                               minute = coalesce(c.minute, m.minute),
                               second = coalesce(c.second, m.second),
                               team_id = coalesce(c.team_id, m.team_id),
                               player_id = coalesce(c.player_id, m.player_id),
                               x = coalesce(c.x, m.x),
                               y = coalesce(c.y, m.y),
                               end_x = coalesce(c.end_x, m.end_x),
                               end_y = coalesce(c.end_y, m.end_y),
                               outcome_code = coalesce(c.outcome_code, m.outcome_code),
                               qualifiers = coalesce(c.qualifiers, m.qualifiers),
                               source_team_key = coalesce(c.source_team_key, m.source_team_key),
                               source_player_key = coalesce(c.source_player_key, m.source_player_key)
                           FROM matched m
                           WHERE c.season_id = %s AND c.match_id = %s AND c.ordinal = m.c_ord""",
                        (sid, c_mid, sid, d_mid, sid, c_mid),
                    )
                    cur.execute(
                        """WITH base AS (
                             SELECT coalesce(max(ordinal), -1) AS max_ord
                             FROM core.match_actions
                             WHERE season_id = %s AND match_id = %s
                           ),
                           c_rows AS (
                             SELECT ordinal, event_id, type_code, period_code, minute, second, team_id, player_id,
                                    x, y, end_x, end_y, outcome_code, qualifiers, source_team_key, source_player_key
                             FROM core.match_actions
                             WHERE season_id = %s AND match_id = %s
                           ),
                           d_rows AS (
                             SELECT ordinal, event_id, type_code, period_code, minute, second, team_id, player_id,
                                    x, y, end_x, end_y, outcome_code, qualifiers, source_team_key, source_player_key
                             FROM core.match_actions
                             WHERE season_id = %s AND match_id = %s
                           ),
                           d_unkeyed_rn AS (
                             SELECT ordinal,
                                    row_number() OVER (
                                      PARTITION BY type_code, period_code, minute, second, team_id, player_id,
                                                   x, y, end_x, end_y, outcome_code, qualifiers,
                                                   source_team_key, source_player_key
                                      ORDER BY ordinal
                                    ) AS dup_rn
                             FROM d_rows
                             WHERE event_id IS NULL
                           ),
                           to_move AS (
                             SELECT d.ordinal AS old_ord,
                                    (SELECT max_ord FROM base) + row_number() OVER (ORDER BY d.ordinal) AS new_ord
                             FROM d_rows d
                             LEFT JOIN d_unkeyed_rn du ON du.ordinal = d.ordinal
                             WHERE (
                               d.event_id IS NOT NULL AND NOT EXISTS (
                                 SELECT 1 FROM c_rows c
                                 WHERE c.event_id = d.event_id
                                   AND (d.type_code IS NULL OR c.type_code = d.type_code)
                                   AND (d.period_code IS NULL OR c.period_code = d.period_code)
                                   AND (d.minute IS NULL OR c.minute = d.minute)
                                   AND (d.second IS NULL OR c.second = d.second)
                                   AND (d.team_id IS NULL OR c.team_id = d.team_id)
                                   AND (d.player_id IS NULL OR c.player_id = d.player_id)
                                   AND (d.x IS NULL OR c.x = d.x)
                                   AND (d.y IS NULL OR c.y = d.y)
                                   AND (d.end_x IS NULL OR c.end_x = d.end_x)
                                   AND (d.end_y IS NULL OR c.end_y = d.end_y)
                                   AND (d.outcome_code IS NULL OR c.outcome_code = d.outcome_code)
                                   AND (d.qualifiers IS NULL OR c.qualifiers = d.qualifiers)
                                   AND (d.source_team_key IS NULL OR c.source_team_key = d.source_team_key)
                                   AND (d.source_player_key IS NULL OR c.source_player_key = d.source_player_key)
                               )
                             )
                             OR (
                               d.event_id IS NULL AND du.dup_rn > (
                                 SELECT count(*) FROM c_rows c
                                 WHERE c.event_id IS NULL
                                   AND c.type_code IS NOT DISTINCT FROM d.type_code
                                   AND c.period_code IS NOT DISTINCT FROM d.period_code
                                   AND c.minute IS NOT DISTINCT FROM d.minute
                                   AND c.second IS NOT DISTINCT FROM d.second
                                   AND c.team_id IS NOT DISTINCT FROM d.team_id
                                   AND c.player_id IS NOT DISTINCT FROM d.player_id
                                   AND c.x IS NOT DISTINCT FROM d.x
                                   AND c.y IS NOT DISTINCT FROM d.y
                                   AND c.end_x IS NOT DISTINCT FROM d.end_x
                                   AND c.end_y IS NOT DISTINCT FROM d.end_y
                                   AND c.outcome_code IS NOT DISTINCT FROM d.outcome_code
                                   AND c.qualifiers IS NOT DISTINCT FROM d.qualifiers
                                   AND c.source_team_key IS NOT DISTINCT FROM d.source_team_key
                                   AND c.source_player_key IS NOT DISTINCT FROM d.source_player_key
                               )
                             )
                           )
                           UPDATE core.match_actions d
                           SET match_id = %s, ordinal = tm.new_ord
                           FROM to_move tm
                           WHERE d.season_id = %s AND d.match_id = %s AND d.ordinal = tm.old_ord""",
                        (sid, c_mid, sid, c_mid, sid, d_mid, c_mid, sid, d_mid),
                    )
                    cur.execute(
                        "DELETE FROM core.match_actions WHERE season_id = %s AND match_id = %s",
                        (sid, d_mid),
                    )

                # This table intentionally has no match FK. Move its proof
                # before the events are credited, leaving duplicate reports
                # untouched on the keeper. The preflight locked both copies.
                cur.execute(
                    """DELETE FROM ops.opta_goal_figures d USING ops.opta_goal_figures c
                       WHERE d.season_id=%s AND d.match_id=%s AND c.season_id=d.season_id AND c.match_id=%s
                         AND c.player_id=d.player_id AND c.team_id IS NOT DISTINCT FROM d.team_id
                         AND (c.goals,c.own_goals)=(d.goals,d.own_goals)""",
                    (sid, d_mid, c_mid),
                )
                cur.execute("UPDATE ops.opta_goal_figures SET match_id=%s WHERE season_id=%s AND match_id=%s",
                            (c_mid, sid, d_mid))

                # 8b. core.match_events: preserve distinct & conflicting timeline payloads across ALL factual columns
                #     with gap-safe smallint seq allocation (Astra P0 history + Astra R6 fixtures.py #2!)
                canon_has_events = cur.execute(
                    "SELECT EXISTS (SELECT 1 FROM core.match_events WHERE season_id = %s AND match_id = %s)",
                    (sid, c_mid),
                ).fetchone()[0]
                if not canon_has_events:
                    upd_ev = cur.execute(
                        "UPDATE core.match_events SET match_id = %s WHERE season_id = %s AND match_id = %s",
                        (c_mid, sid, d_mid),
                    )
                    if (upd_ev.rowcount or 0) > 0:
                        moved_families.add("events")
                else:
                    # The same own goal, credited in the copy that has the shots only, is one goal (PN-146).
                    uncredit_own_goals(cur, sid, [c_mid, d_mid])
                    # Coalesce compatible NULL factual columns on strict 1-to-1 natural-key pairs
                    cur.execute(
                        """WITH c_u AS (
                             SELECT c.seq, c.event_type, c.minute, c.minute_added, c.team_id, c.player_id,
                                    c.related_player_id, c.period, c.score_home, c.score_away,
                                    c.is_own_goal, c.is_penalty, c.player_name, c.source_minute, c.score_disagreement
                             FROM core.match_events c
                             WHERE c.season_id = %s AND c.match_id = %s
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.match_events c2
                                 WHERE c2.season_id = %s AND c2.match_id = %s AND c2.seq <> c.seq
                                   AND c2.event_type IS NOT DISTINCT FROM c.event_type
                                   AND c2.minute IS NOT DISTINCT FROM c.minute
                                   AND c2.minute_added IS NOT DISTINCT FROM c.minute_added
                                   AND c2.team_id IS NOT DISTINCT FROM c.team_id
                                   AND c2.player_id IS NOT DISTINCT FROM c.player_id
                                   AND c2.related_player_id IS NOT DISTINCT FROM c.related_player_id
                               )
                           ),
                           d_u AS (
                             SELECT d.seq, d.event_type, d.minute, d.minute_added, d.team_id, d.player_id,
                                    d.related_player_id, d.period, d.score_home, d.score_away,
                                    d.is_own_goal, d.is_penalty, d.player_name, d.source_minute, d.score_disagreement
                             FROM core.match_events d
                             WHERE d.season_id = %s AND d.match_id = %s
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.match_events d2
                                 WHERE d2.season_id = %s AND d2.match_id = %s AND d2.seq <> d.seq
                                   AND d2.event_type IS NOT DISTINCT FROM d.event_type
                                   AND d2.minute IS NOT DISTINCT FROM d.minute
                                   AND d2.minute_added IS NOT DISTINCT FROM d.minute_added
                                   AND d2.team_id IS NOT DISTINCT FROM d.team_id
                                   AND d2.player_id IS NOT DISTINCT FROM d.player_id
                                   AND d2.related_player_id IS NOT DISTINCT FROM d.related_player_id
                               )
                           ),
                           matched AS (
                             SELECT c.seq AS c_seq, d.period, d.score_home, d.score_away,
                                    d.is_own_goal, d.is_penalty, d.player_name, d.source_minute, d.score_disagreement
                             FROM c_u c
                             JOIN d_u d
                               ON c.event_type IS NOT DISTINCT FROM d.event_type
                              AND c.minute IS NOT DISTINCT FROM d.minute
                              AND c.minute_added IS NOT DISTINCT FROM d.minute_added
                              AND c.team_id IS NOT DISTINCT FROM d.team_id
                              AND c.player_id IS NOT DISTINCT FROM d.player_id
                              AND c.related_player_id IS NOT DISTINCT FROM d.related_player_id
                              AND (c.period IS NULL OR d.period IS NULL OR c.period = d.period)
                              AND (c.score_home IS NULL OR d.score_home IS NULL OR c.score_home = d.score_home)
                              AND (c.score_away IS NULL OR d.score_away IS NULL OR c.score_away = d.score_away)
                              AND (c.is_own_goal IS NULL OR d.is_own_goal IS NULL OR c.is_own_goal = d.is_own_goal)
                              AND (c.is_penalty IS NULL OR d.is_penalty IS NULL OR c.is_penalty = d.is_penalty)
                              AND (c.player_name IS NULL OR d.player_name IS NULL OR c.player_name = d.player_name)
                              AND (c.source_minute IS NULL OR d.source_minute IS NULL OR c.source_minute = d.source_minute)
                              AND (c.score_disagreement IS NULL OR d.score_disagreement IS NULL OR c.score_disagreement = d.score_disagreement)
                           )
                           UPDATE core.match_events c
                           SET period = coalesce(c.period, m.period),
                               score_home = coalesce(c.score_home, m.score_home),
                               score_away = coalesce(c.score_away, m.score_away),
                               is_own_goal = coalesce(c.is_own_goal, m.is_own_goal),
                               is_penalty = coalesce(c.is_penalty, m.is_penalty),
                               player_name = coalesce(c.player_name, m.player_name),
                               source_minute = coalesce(c.source_minute, m.source_minute),
                               score_disagreement = coalesce(c.score_disagreement, m.score_disagreement),
                               updated_at = now()
                           FROM matched m
                           WHERE c.season_id = %s AND c.match_id = %s AND c.seq = m.c_seq""",
                        (sid, c_mid, sid, c_mid, sid, d_mid, sid, d_mid, sid, c_mid),
                    )
                    cur.execute(
                        """WITH base AS (
                             SELECT coalesce(max(seq), 0) AS max_seq
                             FROM core.match_events
                             WHERE season_id = %s AND match_id = %s
                           ),
                           c_rows AS (
                             SELECT seq, event_type, minute, minute_added, team_id, player_id, related_player_id,
                                    period, score_home, score_away, is_own_goal, is_penalty,
                                    player_name, source_minute, score_disagreement
                             FROM core.match_events
                             WHERE season_id = %s AND match_id = %s
                           ),
                           d_rows AS (
                             SELECT seq, event_type, minute, minute_added, team_id, player_id, related_player_id,
                                    period, score_home, score_away, is_own_goal, is_penalty,
                                    player_name, source_minute, score_disagreement
                             FROM core.match_events
                             WHERE season_id = %s AND match_id = %s
                           ),
                           c_rn AS (
                             SELECT *, row_number() OVER (
                               PARTITION BY event_type, minute, minute_added, team_id, player_id, related_player_id,
                                            period, score_home, score_away, is_own_goal, is_penalty,
                                            player_name, source_minute, score_disagreement
                               ORDER BY seq
                             ) AS rn
                             FROM c_rows
                           ),
                           d_rn AS (
                             SELECT *, row_number() OVER (
                               PARTITION BY event_type, minute, minute_added, team_id, player_id, related_player_id,
                                            period, score_home, score_away, is_own_goal, is_penalty,
                                            player_name, source_minute, score_disagreement
                               ORDER BY seq
                             ) AS rn
                             FROM d_rows
                           ),
                           exact_pairs AS (
                             SELECT d.seq AS d_seq, c.seq AS c_seq
                             FROM d_rn d
                             JOIN c_rn c
                               ON c.event_type IS NOT DISTINCT FROM d.event_type
                              AND c.minute IS NOT DISTINCT FROM d.minute
                              AND c.minute_added IS NOT DISTINCT FROM d.minute_added
                              AND c.team_id IS NOT DISTINCT FROM d.team_id
                              AND c.player_id IS NOT DISTINCT FROM d.player_id
                              AND c.related_player_id IS NOT DISTINCT FROM d.related_player_id
                              AND c.period IS NOT DISTINCT FROM d.period
                              AND c.score_home IS NOT DISTINCT FROM d.score_home
                              AND c.score_away IS NOT DISTINCT FROM d.score_away
                              AND c.is_own_goal IS NOT DISTINCT FROM d.is_own_goal
                              AND c.is_penalty IS NOT DISTINCT FROM d.is_penalty
                              AND c.player_name IS NOT DISTINCT FROM d.player_name
                              AND c.source_minute IS NOT DISTINCT FROM d.source_minute
                              AND c.score_disagreement IS NOT DISTINCT FROM d.score_disagreement
                              AND c.rn = d.rn
                           ),
                           partial_edges AS (
                             SELECT d.seq AS d_seq, c.seq AS c_seq,
                                    count(*) OVER (PARTITION BY d.seq) AS d_deg,
                                    count(*) OVER (PARTITION BY c.seq) AS c_deg
                             FROM d_rows d
                             JOIN c_rows c
                               ON c.event_type IS NOT DISTINCT FROM d.event_type
                              AND c.minute IS NOT DISTINCT FROM d.minute
                              AND c.minute_added IS NOT DISTINCT FROM d.minute_added
                              AND c.team_id IS NOT DISTINCT FROM d.team_id
                              AND c.player_id IS NOT DISTINCT FROM d.player_id
                              AND c.related_player_id IS NOT DISTINCT FROM d.related_player_id
                              AND (d.period IS NULL OR c.period = d.period)
                              AND (d.score_home IS NULL OR c.score_home = d.score_home)
                              AND (d.score_away IS NULL OR c.score_away = d.score_away)
                              AND (d.is_own_goal IS NULL OR c.is_own_goal = d.is_own_goal)
                              AND (d.is_penalty IS NULL OR c.is_penalty = d.is_penalty)
                              AND (d.player_name IS NULL OR c.player_name = d.player_name)
                              AND (d.source_minute IS NULL OR c.source_minute = d.source_minute)
                              AND (d.score_disagreement IS NULL OR c.score_disagreement = d.score_disagreement)
                             WHERE d.seq NOT IN (SELECT d_seq FROM exact_pairs)
                               AND c.seq NOT IN (SELECT c_seq FROM exact_pairs)
                           ),
                           suppressed_d AS (
                             SELECT d_seq FROM exact_pairs
                             UNION
                             SELECT d_seq FROM partial_edges WHERE d_deg = 1 AND c_deg = 1
                           ),
                           moved_raw AS (
                             SELECT d.seq AS old_seq,
                                    row_number() OVER (ORDER BY d.seq) AS rn,
                                    count(*) OVER () AS cnt
                             FROM d_rows d
                             WHERE d.seq NOT IN (SELECT d_seq FROM suppressed_d)
                           ),
                           free_slots AS (
                             SELECT g::smallint AS slot, row_number() OVER (ORDER BY g) AS rn
                             FROM generate_series(1, 32767) AS g
                             WHERE (SELECT max_seq FROM base) + coalesce((SELECT max(cnt) FROM moved_raw), 0) > 32767
                               AND NOT EXISTS (SELECT 1 FROM c_rows c WHERE c.seq = g)
                           ),
                           to_move AS (
                             SELECT m.old_seq,
                                    CASE
                                      WHEN (SELECT max_seq FROM base) + m.cnt <= 32767
                                        THEN ((SELECT max_seq FROM base) + m.rn)::smallint
                                      ELSE fs.slot
                                    END AS new_seq
                             FROM moved_raw m
                             LEFT JOIN free_slots fs ON fs.rn = m.rn
                           )
                           UPDATE core.match_events d
                           SET match_id = %s, seq = tm.new_seq
                           FROM to_move tm
                           WHERE d.season_id = %s AND d.match_id = %s AND d.seq = tm.old_seq AND tm.new_seq IS NOT NULL""",
                        (sid, c_mid, sid, c_mid, sid, d_mid, c_mid, sid, d_mid),
                    )
                    seat_events(cur, sid, [c_mid])

                # 8c. core.shots: preserve distinct & conflicting provider_shot_key observations and strict 1-to-1
                #     unkeyed counterparts (PN-56e / Astra R3 P0-8 / R4 P0-9 / R5 P0-6).
                canon_has_shots = cur.execute(
                    "SELECT EXISTS (SELECT 1 FROM core.shots WHERE season_id = %s AND match_id = %s)",
                    (sid, c_mid),
                ).fetchone()[0]
                if not canon_has_shots:
                    upd_sh = cur.execute(
                        "UPDATE core.shots SET match_id = %s WHERE season_id = %s AND match_id = %s",
                        (c_mid, sid, d_mid),
                    )
                    if (upd_sh.rowcount or 0) > 0:
                        moved_families.add("shots")
                else:
                    # Pass A (Astra R5 P0-6): Same non-NULL provider_shot_key -> coalesce ALL compatible NULL factual
                    # fields onto c ONLY when ALL non-NULL factual fields agree AND the key pair is strictly 1-to-1!
                    shot_changes = cur.execute(
                        """WITH same_key_pairs AS (
                             SELECT c.shot_no AS c_sn, d.shot_no AS d_sn,
                                    d.minute, d.minute_added, d.team_id, d.player_id, d.x, d.y, d.outcome,
                                    d.period, d.second, d.keeper_id, d.xg, d.xgot, d.is_on_target,
                                    d.goal_crossed_y, d.goal_crossed_z, d.is_inside_box, d.situation, d.body_part,
                                    d.is_blocked, d.blocked_x, d.blocked_y, d.is_own_goal, d.is_saved_off_line,
                                    count(*) OVER (PARTITION BY c.shot_no) AS c_deg,
                                    count(*) OVER (PARTITION BY d.shot_no) AS d_deg
                             FROM core.shots c
                             JOIN core.shots d
                               ON c.season_id = %s AND c.match_id = %s
                              AND d.season_id = %s AND d.match_id = %s
                              AND c.provider_shot_key IS NOT NULL
                              AND d.provider_shot_key = c.provider_shot_key
                              AND (c.minute IS NULL OR d.minute IS NULL OR c.minute = d.minute)
                              AND (c.minute_added IS NULL OR d.minute_added IS NULL OR c.minute_added = d.minute_added)
                              AND (c.team_id IS NULL OR d.team_id IS NULL OR c.team_id = d.team_id)
                              AND (c.player_id IS NULL OR d.player_id IS NULL OR c.player_id = d.player_id)
                              AND (c.x IS NULL OR d.x IS NULL OR c.x = d.x)
                              AND (c.y IS NULL OR d.y IS NULL OR c.y = d.y)
                              AND (c.outcome IS NULL OR d.outcome IS NULL OR c.outcome = d.outcome)
                              AND (c.period IS NULL OR d.period IS NULL OR c.period = d.period)
                              AND (c.second IS NULL OR d.second IS NULL OR c.second = d.second)
                              AND (c.keeper_id IS NULL OR d.keeper_id IS NULL OR c.keeper_id = d.keeper_id)
                              AND (c.xg IS NULL OR d.xg IS NULL OR c.xg = d.xg)
                              AND (c.xgot IS NULL OR d.xgot IS NULL OR c.xgot = d.xgot)
                              AND (c.is_on_target IS NULL OR d.is_on_target IS NULL OR c.is_on_target = d.is_on_target)
                              AND (c.goal_crossed_y IS NULL OR d.goal_crossed_y IS NULL OR c.goal_crossed_y = d.goal_crossed_y)
                              AND (c.goal_crossed_z IS NULL OR d.goal_crossed_z IS NULL OR c.goal_crossed_z = d.goal_crossed_z)
                              AND (c.is_inside_box IS NULL OR d.is_inside_box IS NULL OR c.is_inside_box = d.is_inside_box)
                              AND (c.situation IS NULL OR d.situation IS NULL OR c.situation = d.situation)
                              AND (c.body_part IS NULL OR d.body_part IS NULL OR c.body_part = d.body_part)
                              AND (c.is_blocked IS NULL OR d.is_blocked IS NULL OR c.is_blocked = d.is_blocked)
                              AND (c.blocked_x IS NULL OR d.blocked_x IS NULL OR c.blocked_x = d.blocked_x)
                              AND (c.blocked_y IS NULL OR d.blocked_y IS NULL OR c.blocked_y = d.blocked_y)
                              AND (c.is_own_goal IS NULL OR d.is_own_goal IS NULL OR c.is_own_goal = d.is_own_goal)
                              AND (c.is_saved_off_line IS NULL OR d.is_saved_off_line IS NULL OR c.is_saved_off_line = d.is_saved_off_line)
                           ),
                           matched_key AS (
                             SELECT * FROM same_key_pairs WHERE c_deg = 1 AND d_deg = 1
                           )
                           UPDATE core.shots c
                           SET minute = coalesce(c.minute, m.minute),
                               minute_added = coalesce(c.minute_added, m.minute_added),
                               team_id = coalesce(c.team_id, m.team_id),
                               player_id = coalesce(c.player_id, m.player_id),
                               x = coalesce(c.x, m.x),
                               y = coalesce(c.y, m.y),
                               outcome = coalesce(c.outcome, m.outcome),
                               period = coalesce(c.period, m.period),
                               second = coalesce(c.second, m.second),
                               keeper_id = coalesce(c.keeper_id, m.keeper_id),
                               xg = coalesce(c.xg, m.xg),
                               xgot = coalesce(c.xgot, m.xgot),
                               is_on_target = coalesce(c.is_on_target, m.is_on_target),
                               goal_crossed_y = coalesce(c.goal_crossed_y, m.goal_crossed_y),
                               goal_crossed_z = coalesce(c.goal_crossed_z, m.goal_crossed_z),
                               is_inside_box = coalesce(c.is_inside_box, m.is_inside_box),
                               situation = coalesce(c.situation, m.situation),
                               body_part = coalesce(c.body_part, m.body_part),
                               is_blocked = coalesce(c.is_blocked, m.is_blocked),
                               blocked_x = coalesce(c.blocked_x, m.blocked_x),
                               blocked_y = coalesce(c.blocked_y, m.blocked_y),
                               is_own_goal = coalesce(c.is_own_goal, m.is_own_goal),
                               is_saved_off_line = coalesce(c.is_saved_off_line, m.is_saved_off_line),
                               updated_at = now()
                           FROM matched_key m
                           WHERE c.season_id = %s AND c.match_id = %s AND c.shot_no = m.c_sn""",
                        (sid, c_mid, sid, d_mid, sid, c_mid),
                    ).rowcount
                    # Pass B1: Keyed loser -> unkeyed keeper (unambiguous 1-to-1)
                    shot_changes += cur.execute(
                        """WITH c_unkeyed AS (
                             SELECT c.shot_no, c.minute, c.minute_added, c.team_id, c.player_id, c.x, c.y, c.outcome,
                                    c.period, c.second, c.keeper_id, c.xg, c.xgot, c.is_on_target,
                                    c.goal_crossed_y, c.goal_crossed_z, c.is_inside_box, c.situation, c.body_part,
                                    c.is_blocked, c.blocked_x, c.blocked_y, c.is_own_goal, c.is_saved_off_line
                             FROM core.shots c
                             WHERE c.season_id = %s AND c.match_id = %s AND c.provider_shot_key IS NULL
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.shots c2
                                 WHERE c2.season_id = %s AND c2.match_id = %s AND c2.shot_no <> c.shot_no
                                   AND c2.minute IS NOT DISTINCT FROM c.minute
                                   AND c2.minute_added IS NOT DISTINCT FROM c.minute_added
                                   AND c2.team_id IS NOT DISTINCT FROM c.team_id
                                   AND c2.player_id IS NOT DISTINCT FROM c.player_id
                                   AND c2.x IS NOT DISTINCT FROM c.x
                                   AND c2.y IS NOT DISTINCT FROM c.y
                                   AND c2.outcome IS NOT DISTINCT FROM c.outcome
                               )
                           ),
                           d_keyed AS (
                             SELECT d.shot_no, d.provider_shot_key, d.period, d.second, d.keeper_id, d.xg, d.xgot, d.is_on_target,
                                    d.goal_crossed_y, d.goal_crossed_z, d.is_inside_box, d.situation, d.body_part,
                                    d.is_blocked, d.blocked_x, d.blocked_y, d.is_own_goal, d.is_saved_off_line,
                                    d.minute, d.minute_added, d.team_id, d.player_id, d.x, d.y, d.outcome
                             FROM core.shots d
                             WHERE d.season_id = %s AND d.match_id = %s AND d.provider_shot_key IS NOT NULL
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.shots c2
                                 WHERE c2.season_id = %s AND c2.match_id = %s
                                   AND c2.provider_shot_key = d.provider_shot_key
                               )
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.shots d2
                                 WHERE d2.season_id = %s AND d2.match_id = %s AND d2.shot_no <> d.shot_no
                                   AND d2.minute IS NOT DISTINCT FROM d.minute
                                   AND d2.minute_added IS NOT DISTINCT FROM d.minute_added
                                   AND d2.team_id IS NOT DISTINCT FROM d.team_id
                                   AND d2.player_id IS NOT DISTINCT FROM d.player_id
                                   AND d2.x IS NOT DISTINCT FROM d.x
                                   AND d2.y IS NOT DISTINCT FROM d.y
                                   AND d2.outcome IS NOT DISTINCT FROM d.outcome
                               )
                           ),
                           matched_1to1 AS (
                             SELECT cu.shot_no AS c_sn, dk.*
                             FROM c_unkeyed cu
                             JOIN d_keyed dk
                               ON cu.minute IS NOT DISTINCT FROM dk.minute
                              AND cu.minute_added IS NOT DISTINCT FROM dk.minute_added
                              AND cu.team_id IS NOT DISTINCT FROM dk.team_id
                              AND cu.player_id IS NOT DISTINCT FROM dk.player_id
                              AND cu.x IS NOT DISTINCT FROM dk.x
                              AND cu.y IS NOT DISTINCT FROM dk.y
                              AND cu.outcome IS NOT DISTINCT FROM dk.outcome
                              AND (cu.period IS NULL OR dk.period IS NULL OR cu.period = dk.period)
                              AND (cu.second IS NULL OR dk.second IS NULL OR cu.second = dk.second)
                              AND (cu.keeper_id IS NULL OR dk.keeper_id IS NULL OR cu.keeper_id = dk.keeper_id)
                              AND (cu.xg IS NULL OR dk.xg IS NULL OR cu.xg = dk.xg)
                              AND (cu.xgot IS NULL OR dk.xgot IS NULL OR cu.xgot = dk.xgot)
                              AND (cu.is_on_target IS NULL OR dk.is_on_target IS NULL OR cu.is_on_target = dk.is_on_target)
                              AND (cu.goal_crossed_y IS NULL OR dk.goal_crossed_y IS NULL OR cu.goal_crossed_y = dk.goal_crossed_y)
                              AND (cu.goal_crossed_z IS NULL OR dk.goal_crossed_z IS NULL OR cu.goal_crossed_z = dk.goal_crossed_z)
                              AND (cu.is_inside_box IS NULL OR dk.is_inside_box IS NULL OR cu.is_inside_box = dk.is_inside_box)
                              AND (cu.situation IS NULL OR dk.situation IS NULL OR cu.situation = dk.situation)
                              AND (cu.body_part IS NULL OR dk.body_part IS NULL OR cu.body_part = dk.body_part)
                              AND (cu.is_blocked IS NULL OR dk.is_blocked IS NULL OR cu.is_blocked = dk.is_blocked)
                              AND (cu.blocked_x IS NULL OR dk.blocked_x IS NULL OR cu.blocked_x = dk.blocked_x)
                              AND (cu.blocked_y IS NULL OR dk.blocked_y IS NULL OR cu.blocked_y = dk.blocked_y)
                              AND (cu.is_own_goal IS NULL OR dk.is_own_goal IS NULL OR cu.is_own_goal = dk.is_own_goal)
                              AND (cu.is_saved_off_line IS NULL OR dk.is_saved_off_line IS NULL OR cu.is_saved_off_line = dk.is_saved_off_line)
                           )
                           UPDATE core.shots c
                           SET provider_shot_key = m.provider_shot_key,
                               period = coalesce(c.period, m.period),
                               second = coalesce(c.second, m.second),
                               keeper_id = coalesce(c.keeper_id, m.keeper_id),
                               xg = coalesce(c.xg, m.xg),
                               xgot = coalesce(c.xgot, m.xgot),
                               is_on_target = coalesce(c.is_on_target, m.is_on_target),
                               goal_crossed_y = coalesce(c.goal_crossed_y, m.goal_crossed_y),
                               goal_crossed_z = coalesce(c.goal_crossed_z, m.goal_crossed_z),
                               is_inside_box = coalesce(c.is_inside_box, m.is_inside_box),
                               situation = coalesce(c.situation, m.situation),
                               body_part = coalesce(c.body_part, m.body_part),
                               is_blocked = coalesce(c.is_blocked, m.is_blocked),
                               blocked_x = coalesce(c.blocked_x, m.blocked_x),
                               blocked_y = coalesce(c.blocked_y, m.blocked_y),
                               is_own_goal = coalesce(c.is_own_goal, m.is_own_goal),
                               is_saved_off_line = coalesce(c.is_saved_off_line, m.is_saved_off_line),
                               updated_at = now()
                           FROM matched_1to1 m
                           WHERE c.season_id = %s AND c.match_id = %s AND c.shot_no = m.c_sn""",
                        (sid, c_mid, sid, c_mid, sid, d_mid, sid, c_mid, sid, d_mid, sid, c_mid),
                    ).rowcount
                    # Pass B2 (Astra R4 P0-9): Unkeyed loser -> ANY unique keeper (keyed OR unkeyed), unambiguous 1-to-1
                    shot_changes += cur.execute(
                        """WITH c_unique AS (
                             SELECT c.shot_no, c.minute, c.minute_added, c.team_id, c.player_id, c.x, c.y, c.outcome,
                                    c.period, c.second, c.keeper_id, c.xg, c.xgot, c.is_on_target,
                                    c.goal_crossed_y, c.goal_crossed_z, c.is_inside_box, c.situation, c.body_part,
                                    c.is_blocked, c.blocked_x, c.blocked_y, c.is_own_goal, c.is_saved_off_line
                             FROM core.shots c
                             WHERE c.season_id = %s AND c.match_id = %s
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.shots c2
                                 WHERE c2.season_id = %s AND c2.match_id = %s AND c2.shot_no <> c.shot_no
                                   AND c2.minute IS NOT DISTINCT FROM c.minute
                                   AND c2.minute_added IS NOT DISTINCT FROM c.minute_added
                                   AND c2.team_id IS NOT DISTINCT FROM c.team_id
                                   AND c2.player_id IS NOT DISTINCT FROM c.player_id
                                   AND c2.x IS NOT DISTINCT FROM c.x
                                   AND c2.y IS NOT DISTINCT FROM c.y
                                   AND c2.outcome IS NOT DISTINCT FROM c.outcome
                               )
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.shots dk
                                 WHERE dk.season_id = %s AND dk.match_id = %s
                                   AND c.provider_shot_key IS NOT NULL
                                   AND dk.provider_shot_key = c.provider_shot_key
                                   AND (c.minute IS NULL OR dk.minute IS NULL OR c.minute = dk.minute)
                                   AND (c.minute_added IS NULL OR dk.minute_added IS NULL OR c.minute_added = dk.minute_added)
                                   AND (c.team_id IS NULL OR dk.team_id IS NULL OR c.team_id = dk.team_id)
                                   AND (c.player_id IS NULL OR dk.player_id IS NULL OR c.player_id = dk.player_id)
                                   AND (c.x IS NULL OR dk.x IS NULL OR c.x = dk.x)
                                   AND (c.y IS NULL OR dk.y IS NULL OR c.y = dk.y)
                                   AND (c.outcome IS NULL OR dk.outcome IS NULL OR c.outcome = dk.outcome)
                                   AND (c.period IS NULL OR dk.period IS NULL OR c.period = dk.period)
                                   AND (c.second IS NULL OR dk.second IS NULL OR c.second = dk.second)
                                   AND (c.keeper_id IS NULL OR dk.keeper_id IS NULL OR c.keeper_id = dk.keeper_id)
                                   AND (c.xg IS NULL OR dk.xg IS NULL OR c.xg = dk.xg)
                                   AND (c.xgot IS NULL OR dk.xgot IS NULL OR c.xgot = dk.xgot)
                                   AND (c.is_on_target IS NULL OR dk.is_on_target IS NULL OR c.is_on_target = dk.is_on_target)
                                   AND (c.goal_crossed_y IS NULL OR dk.goal_crossed_y IS NULL OR c.goal_crossed_y = dk.goal_crossed_y)
                                   AND (c.goal_crossed_z IS NULL OR dk.goal_crossed_z IS NULL OR c.goal_crossed_z = dk.goal_crossed_z)
                                   AND (c.is_inside_box IS NULL OR dk.is_inside_box IS NULL OR c.is_inside_box = dk.is_inside_box)
                                   AND (c.situation IS NULL OR dk.situation IS NULL OR c.situation = dk.situation)
                                   AND (c.body_part IS NULL OR dk.body_part IS NULL OR c.body_part = dk.body_part)
                                   AND (c.is_blocked IS NULL OR dk.is_blocked IS NULL OR c.is_blocked = dk.is_blocked)
                                   AND (c.blocked_x IS NULL OR dk.blocked_x IS NULL OR c.blocked_x = dk.blocked_x)
                                   AND (c.blocked_y IS NULL OR dk.blocked_y IS NULL OR c.blocked_y = dk.blocked_y)
                                   AND (c.is_own_goal IS NULL OR dk.is_own_goal IS NULL OR c.is_own_goal = dk.is_own_goal)
                                   AND (c.is_saved_off_line IS NULL OR dk.is_saved_off_line IS NULL OR c.is_saved_off_line = dk.is_saved_off_line)
                               )
                           ),
                           d_unkeyed AS (
                             SELECT d.shot_no, d.period, d.second, d.keeper_id, d.xg, d.xgot, d.is_on_target,
                                    d.goal_crossed_y, d.goal_crossed_z, d.is_inside_box, d.situation, d.body_part,
                                    d.is_blocked, d.blocked_x, d.blocked_y, d.is_own_goal, d.is_saved_off_line,
                                    d.minute, d.minute_added, d.team_id, d.player_id, d.x, d.y, d.outcome
                             FROM core.shots d
                             WHERE d.season_id = %s AND d.match_id = %s AND d.provider_shot_key IS NULL
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.shots d2
                                 WHERE d2.season_id = %s AND d2.match_id = %s AND d2.shot_no <> d.shot_no
                                   AND d2.minute IS NOT DISTINCT FROM d.minute
                                   AND d2.minute_added IS NOT DISTINCT FROM d.minute_added
                                   AND d2.team_id IS NOT DISTINCT FROM d.team_id
                                   AND d2.player_id IS NOT DISTINCT FROM d.player_id
                                   AND d2.x IS NOT DISTINCT FROM d.x
                                   AND d2.y IS NOT DISTINCT FROM d.y
                                   AND d2.outcome IS NOT DISTINCT FROM d.outcome
                               )
                           ),
                           matched_rev AS (
                             SELECT cu.shot_no AS c_sn, du.*
                             FROM c_unique cu
                             JOIN d_unkeyed du
                               ON cu.minute IS NOT DISTINCT FROM du.minute
                              AND cu.minute_added IS NOT DISTINCT FROM du.minute_added
                              AND cu.team_id IS NOT DISTINCT FROM du.team_id
                              AND cu.player_id IS NOT DISTINCT FROM du.player_id
                              AND cu.x IS NOT DISTINCT FROM du.x
                              AND cu.y IS NOT DISTINCT FROM du.y
                              AND cu.outcome IS NOT DISTINCT FROM du.outcome
                              AND (cu.period IS NULL OR du.period IS NULL OR cu.period = du.period)
                              AND (cu.second IS NULL OR du.second IS NULL OR cu.second = du.second)
                              AND (cu.keeper_id IS NULL OR du.keeper_id IS NULL OR cu.keeper_id = du.keeper_id)
                              AND (cu.xg IS NULL OR du.xg IS NULL OR cu.xg = du.xg)
                              AND (cu.xgot IS NULL OR du.xgot IS NULL OR cu.xgot = du.xgot)
                              AND (cu.is_on_target IS NULL OR du.is_on_target IS NULL OR cu.is_on_target = du.is_on_target)
                              AND (cu.goal_crossed_y IS NULL OR du.goal_crossed_y IS NULL OR cu.goal_crossed_y = du.goal_crossed_y)
                              AND (cu.goal_crossed_z IS NULL OR du.goal_crossed_z IS NULL OR cu.goal_crossed_z = du.goal_crossed_z)
                              AND (cu.is_inside_box IS NULL OR du.is_inside_box IS NULL OR cu.is_inside_box = du.is_inside_box)
                              AND (cu.situation IS NULL OR du.situation IS NULL OR cu.situation = du.situation)
                              AND (cu.body_part IS NULL OR du.body_part IS NULL OR cu.body_part = du.body_part)
                              AND (cu.is_blocked IS NULL OR du.is_blocked IS NULL OR cu.is_blocked = du.is_blocked)
                              AND (cu.blocked_x IS NULL OR du.blocked_x IS NULL OR cu.blocked_x = du.blocked_x)
                              AND (cu.blocked_y IS NULL OR du.blocked_y IS NULL OR cu.blocked_y = du.blocked_y)
                              AND (cu.is_own_goal IS NULL OR du.is_own_goal IS NULL OR cu.is_own_goal = du.is_own_goal)
                              AND (cu.is_saved_off_line IS NULL OR du.is_saved_off_line IS NULL OR cu.is_saved_off_line = du.is_saved_off_line)
                           )
                           UPDATE core.shots c
                           SET period = coalesce(c.period, m.period),
                               second = coalesce(c.second, m.second),
                               keeper_id = coalesce(c.keeper_id, m.keeper_id),
                               xg = coalesce(c.xg, m.xg),
                               xgot = coalesce(c.xgot, m.xgot),
                               is_on_target = coalesce(c.is_on_target, m.is_on_target),
                               goal_crossed_y = coalesce(c.goal_crossed_y, m.goal_crossed_y),
                               goal_crossed_z = coalesce(c.goal_crossed_z, m.goal_crossed_z),
                               is_inside_box = coalesce(c.is_inside_box, m.is_inside_box),
                               situation = coalesce(c.situation, m.situation),
                               body_part = coalesce(c.body_part, m.body_part),
                               is_blocked = coalesce(c.is_blocked, m.is_blocked),
                               blocked_x = coalesce(c.blocked_x, m.blocked_x),
                               blocked_y = coalesce(c.blocked_y, m.blocked_y),
                               is_own_goal = coalesce(c.is_own_goal, m.is_own_goal),
                               is_saved_off_line = coalesce(c.is_saved_off_line, m.is_saved_off_line),
                               updated_at = now()
                           FROM matched_rev m
                           WHERE c.season_id = %s AND c.match_id = %s AND c.shot_no = m.c_sn""",
                        (sid, c_mid, sid, c_mid, sid, d_mid, sid, d_mid, sid, d_mid, sid, c_mid),
                    ).rowcount
                    # Pass C (Astra R5 P0-6): Unified 1-to-1 counterpart reservation across keyed & unkeyed rows.
                    # Every keeper row can satisfy AT MOST ONE loser row; conflicting same-key payloads AND ambiguous
                    # 2-to-1 unkeyed partial matches are ALWAYS preserved on c_mid!
                    shot_changes += cur.execute(
                        """WITH base AS (
                             SELECT coalesce(max(shot_no), 0) AS max_sn
                             FROM core.shots
                             WHERE season_id = %s AND match_id = %s
                           ),
                           c_rows AS (
                             SELECT shot_no, provider_shot_key,
                                    minute, minute_added, team_id, player_id, x, y, outcome,
                                    period, second, keeper_id, xg, xgot, is_on_target,
                                    goal_crossed_y, goal_crossed_z, is_inside_box, situation, body_part,
                                    is_blocked, blocked_x, blocked_y, is_own_goal, is_saved_off_line
                             FROM core.shots
                             WHERE season_id = %s AND match_id = %s
                           ),
                           d_rows AS (
                             SELECT shot_no, provider_shot_key,
                                    minute, minute_added, team_id, player_id, x, y, outcome,
                                    period, second, keeper_id, xg, xgot, is_on_target,
                                    goal_crossed_y, goal_crossed_z, is_inside_box, situation, body_part,
                                    is_blocked, blocked_x, blocked_y, is_own_goal, is_saved_off_line
                             FROM core.shots
                             WHERE season_id = %s AND match_id = %s
                           ),
                           c_k_rn AS (
                             SELECT *, row_number() OVER (
                               PARTITION BY provider_shot_key,
                                            minute, minute_added, team_id, player_id, x, y, outcome,
                                            period, second, keeper_id, xg, xgot, is_on_target,
                                            goal_crossed_y, goal_crossed_z, is_inside_box, situation, body_part,
                                            is_blocked, blocked_x, blocked_y, is_own_goal, is_saved_off_line
                               ORDER BY shot_no
                             ) AS rn
                             FROM c_rows
                             WHERE provider_shot_key IS NOT NULL
                           ),
                           d_k_rn AS (
                             SELECT *, row_number() OVER (
                               PARTITION BY provider_shot_key,
                                            minute, minute_added, team_id, player_id, x, y, outcome,
                                            period, second, keeper_id, xg, xgot, is_on_target,
                                            goal_crossed_y, goal_crossed_z, is_inside_box, situation, body_part,
                                            is_blocked, blocked_x, blocked_y, is_own_goal, is_saved_off_line
                               ORDER BY shot_no
                             ) AS rn
                             FROM d_rows
                             WHERE provider_shot_key IS NOT NULL
                           ),
                           keyed_exact AS (
                             SELECT d.shot_no AS d_sn, c.shot_no AS c_sn
                             FROM d_k_rn d
                             JOIN c_k_rn c
                               ON c.provider_shot_key = d.provider_shot_key
                              AND c.minute IS NOT DISTINCT FROM d.minute
                              AND c.minute_added IS NOT DISTINCT FROM d.minute_added
                              AND c.team_id IS NOT DISTINCT FROM d.team_id
                              AND c.player_id IS NOT DISTINCT FROM d.player_id
                              AND c.x IS NOT DISTINCT FROM d.x
                              AND c.y IS NOT DISTINCT FROM d.y
                              AND c.outcome IS NOT DISTINCT FROM d.outcome
                              AND c.period IS NOT DISTINCT FROM d.period
                              AND c.second IS NOT DISTINCT FROM d.second
                              AND c.keeper_id IS NOT DISTINCT FROM d.keeper_id
                              AND c.xg IS NOT DISTINCT FROM d.xg
                              AND c.xgot IS NOT DISTINCT FROM d.xgot
                              AND c.is_on_target IS NOT DISTINCT FROM d.is_on_target
                              AND c.goal_crossed_y IS NOT DISTINCT FROM d.goal_crossed_y
                              AND c.goal_crossed_z IS NOT DISTINCT FROM d.goal_crossed_z
                              AND c.is_inside_box IS NOT DISTINCT FROM d.is_inside_box
                              AND c.situation IS NOT DISTINCT FROM d.situation
                              AND c.body_part IS NOT DISTINCT FROM d.body_part
                              AND c.is_blocked IS NOT DISTINCT FROM d.is_blocked
                              AND c.blocked_x IS NOT DISTINCT FROM d.blocked_x
                              AND c.blocked_y IS NOT DISTINCT FROM d.blocked_y
                              AND c.is_own_goal IS NOT DISTINCT FROM d.is_own_goal
                              AND c.is_saved_off_line IS NOT DISTINCT FROM d.is_saved_off_line
                              AND c.rn = d.rn
                           ),
                           keyed_partial_edges AS (
                             SELECT d.shot_no AS d_sn, c.shot_no AS c_sn,
                                    count(*) OVER (PARTITION BY d.shot_no) AS d_deg,
                                    count(*) OVER (PARTITION BY c.shot_no) AS c_deg
                             FROM d_rows d
                             JOIN c_rows c
                               ON d.provider_shot_key IS NOT NULL
                              AND c.provider_shot_key = d.provider_shot_key
                              AND (d.minute IS NULL OR c.minute = d.minute)
                              AND (d.minute_added IS NULL OR c.minute_added = d.minute_added)
                              AND (d.team_id IS NULL OR c.team_id = d.team_id)
                              AND (d.player_id IS NULL OR c.player_id = d.player_id)
                              AND (d.x IS NULL OR c.x = d.x)
                              AND (d.y IS NULL OR c.y = d.y)
                              AND (d.outcome IS NULL OR c.outcome = d.outcome)
                              AND (d.period IS NULL OR c.period = d.period)
                              AND (d.second IS NULL OR c.second = d.second)
                              AND (d.keeper_id IS NULL OR c.keeper_id = d.keeper_id)
                              AND (d.xg IS NULL OR c.xg = d.xg)
                              AND (d.xgot IS NULL OR c.xgot = d.xgot)
                              AND (d.is_on_target IS NULL OR c.is_on_target = d.is_on_target)
                              AND (d.goal_crossed_y IS NULL OR c.goal_crossed_y = d.goal_crossed_y)
                              AND (d.goal_crossed_z IS NULL OR c.goal_crossed_z = d.goal_crossed_z)
                              AND (d.is_inside_box IS NULL OR c.is_inside_box = d.is_inside_box)
                              AND (d.situation IS NULL OR c.situation = d.situation)
                              AND (d.body_part IS NULL OR c.body_part = d.body_part)
                              AND (d.is_blocked IS NULL OR c.is_blocked = d.is_blocked)
                              AND (d.blocked_x IS NULL OR c.blocked_x = d.blocked_x)
                              AND (d.blocked_y IS NULL OR c.blocked_y = d.blocked_y)
                              AND (d.is_own_goal IS NULL OR c.is_own_goal = d.is_own_goal)
                              AND (d.is_saved_off_line IS NULL OR c.is_saved_off_line = d.is_saved_off_line)
                             WHERE d.shot_no NOT IN (SELECT d_sn FROM keyed_exact)
                               AND c.shot_no NOT IN (SELECT c_sn FROM keyed_exact)
                           ),
                           keyed_partial AS (
                             SELECT d_sn, c_sn FROM keyed_partial_edges WHERE d_deg = 1 AND c_deg = 1
                           ),
                           used_c_after_keyed AS (
                             SELECT c_sn FROM keyed_exact
                             UNION
                             SELECT c_sn FROM keyed_partial
                           ),
                           c_u_rn AS (
                             SELECT *, row_number() OVER (
                               PARTITION BY minute, minute_added, team_id, player_id, x, y, outcome,
                                            period, second, keeper_id, xg, xgot, is_on_target,
                                            goal_crossed_y, goal_crossed_z, is_inside_box, situation, body_part,
                                            is_blocked, blocked_x, blocked_y, is_own_goal, is_saved_off_line
                               ORDER BY shot_no
                             ) AS rn
                             FROM c_rows
                             WHERE shot_no NOT IN (SELECT c_sn FROM used_c_after_keyed)
                           ),
                           d_u_rn AS (
                             SELECT *, row_number() OVER (
                               PARTITION BY minute, minute_added, team_id, player_id, x, y, outcome,
                                            period, second, keeper_id, xg, xgot, is_on_target,
                                            goal_crossed_y, goal_crossed_z, is_inside_box, situation, body_part,
                                            is_blocked, blocked_x, blocked_y, is_own_goal, is_saved_off_line
                               ORDER BY shot_no
                             ) AS rn
                             FROM d_rows
                             WHERE provider_shot_key IS NULL
                           ),
                           unkeyed_exact AS (
                             SELECT d.shot_no AS d_sn, c.shot_no AS c_sn
                             FROM d_u_rn d
                             JOIN c_u_rn c
                               ON c.minute IS NOT DISTINCT FROM d.minute
                              AND c.minute_added IS NOT DISTINCT FROM d.minute_added
                              AND c.team_id IS NOT DISTINCT FROM d.team_id
                              AND c.player_id IS NOT DISTINCT FROM d.player_id
                              AND c.x IS NOT DISTINCT FROM d.x
                              AND c.y IS NOT DISTINCT FROM d.y
                              AND c.outcome IS NOT DISTINCT FROM d.outcome
                              AND c.period IS NOT DISTINCT FROM d.period
                              AND c.second IS NOT DISTINCT FROM d.second
                              AND c.keeper_id IS NOT DISTINCT FROM d.keeper_id
                              AND c.xg IS NOT DISTINCT FROM d.xg
                              AND c.xgot IS NOT DISTINCT FROM d.xgot
                              AND c.is_on_target IS NOT DISTINCT FROM d.is_on_target
                              AND c.goal_crossed_y IS NOT DISTINCT FROM d.goal_crossed_y
                              AND c.goal_crossed_z IS NOT DISTINCT FROM d.goal_crossed_z
                              AND c.is_inside_box IS NOT DISTINCT FROM d.is_inside_box
                              AND c.situation IS NOT DISTINCT FROM d.situation
                              AND c.body_part IS NOT DISTINCT FROM d.body_part
                              AND c.is_blocked IS NOT DISTINCT FROM d.is_blocked
                              AND c.blocked_x IS NOT DISTINCT FROM d.blocked_x
                              AND c.blocked_y IS NOT DISTINCT FROM d.blocked_y
                              AND c.is_own_goal IS NOT DISTINCT FROM d.is_own_goal
                              AND c.is_saved_off_line IS NOT DISTINCT FROM d.is_saved_off_line
                              AND c.rn = d.rn
                           ),
                           used_c_after_uexact AS (
                             SELECT c_sn FROM used_c_after_keyed
                             UNION
                             SELECT c_sn FROM unkeyed_exact
                           ),
                           unkeyed_partial_edges AS (
                             SELECT d.shot_no AS d_sn, c.shot_no AS c_sn,
                                    count(*) OVER (PARTITION BY d.shot_no) AS d_deg,
                                    count(*) OVER (PARTITION BY c.shot_no) AS c_deg
                             FROM d_rows d
                             JOIN c_rows c
                               ON d.provider_shot_key IS NULL
                              AND c.minute IS NOT DISTINCT FROM d.minute
                              AND c.minute_added IS NOT DISTINCT FROM d.minute_added
                              AND c.team_id IS NOT DISTINCT FROM d.team_id
                              AND c.player_id IS NOT DISTINCT FROM d.player_id
                              AND c.x IS NOT DISTINCT FROM d.x
                              AND c.y IS NOT DISTINCT FROM d.y
                              AND c.outcome IS NOT DISTINCT FROM d.outcome
                              AND (d.period IS NULL OR c.period = d.period)
                              AND (d.second IS NULL OR c.second = d.second)
                              AND (d.keeper_id IS NULL OR c.keeper_id = d.keeper_id)
                              AND (d.xg IS NULL OR c.xg = d.xg)
                              AND (d.xgot IS NULL OR c.xgot = d.xgot)
                              AND (d.is_on_target IS NULL OR c.is_on_target = d.is_on_target)
                              AND (d.goal_crossed_y IS NULL OR c.goal_crossed_y = d.goal_crossed_y)
                              AND (d.goal_crossed_z IS NULL OR c.goal_crossed_z = d.goal_crossed_z)
                              AND (d.is_inside_box IS NULL OR c.is_inside_box = d.is_inside_box)
                              AND (d.situation IS NULL OR c.situation = d.situation)
                              AND (d.body_part IS NULL OR c.body_part = d.body_part)
                              AND (d.is_blocked IS NULL OR c.is_blocked = d.is_blocked)
                              AND (d.blocked_x IS NULL OR c.blocked_x = d.blocked_x)
                              AND (d.blocked_y IS NULL OR c.blocked_y = d.blocked_y)
                              AND (d.is_own_goal IS NULL OR c.is_own_goal = d.is_own_goal)
                              AND (d.is_saved_off_line IS NULL OR c.is_saved_off_line = d.is_saved_off_line)
                             WHERE d.shot_no NOT IN (SELECT d_sn FROM unkeyed_exact)
                               AND c.shot_no NOT IN (SELECT c_sn FROM used_c_after_uexact)
                           ),
                           suppressed_d AS (
                             SELECT d_sn FROM keyed_exact
                             UNION
                             SELECT d_sn FROM keyed_partial
                             UNION
                             SELECT d_sn FROM unkeyed_exact
                             UNION
                             SELECT d_sn FROM unkeyed_partial_edges WHERE d_deg = 1 AND c_deg = 1
                           ),
                           moved_raw AS (
                             SELECT d.shot_no AS old_sn,
                                    row_number() OVER (ORDER BY d.shot_no) AS rn,
                                    count(*) OVER () AS cnt
                             FROM d_rows d
                             WHERE d.shot_no NOT IN (SELECT d_sn FROM suppressed_d)
                           ),
                           free_slots AS (
                             SELECT g::smallint AS slot, row_number() OVER (ORDER BY g) AS rn
                             FROM generate_series(1, 32767) AS g
                             WHERE (SELECT max_sn FROM base) + coalesce((SELECT max(cnt) FROM moved_raw), 0) > 32767
                               AND NOT EXISTS (SELECT 1 FROM c_rows c WHERE c.shot_no = g)
                           ),
                           to_move AS (
                             SELECT m.old_sn,
                                    CASE
                                      WHEN (SELECT max_sn FROM base) + m.cnt <= 32767
                                        THEN ((SELECT max_sn FROM base) + m.rn)::smallint
                                      ELSE fs.slot
                                    END AS new_sn
                             FROM moved_raw m
                             LEFT JOIN free_slots fs ON fs.rn = m.rn
                           )
                           UPDATE core.shots d
                           SET match_id = %s, shot_no = tm.new_sn
                           FROM to_move tm
                           WHERE d.season_id = %s AND d.match_id = %s AND d.shot_no = tm.old_sn AND tm.new_sn IS NOT NULL""",
                        (sid, c_mid, sid, c_mid, sid, d_mid, c_mid, sid, d_mid),
                    ).rowcount
                    if shot_changes:
                        moved_families.add("shots")

                # 8d. core.understat_shots: bidirectional 1-to-1 carry & distinct/conflicting shot preservation
                #     (PN-56e / Astra R3 P0-8 / R4 P0-9 / R5 P0-6)
                canon_has_us_shots = cur.execute(
                    "SELECT EXISTS (SELECT 1 FROM core.understat_shots WHERE season_id = %s AND match_id = %s)",
                    (sid, c_mid),
                ).fetchone()[0]
                if not canon_has_us_shots:
                    cur.execute(
                        "UPDATE core.understat_shots SET match_id = %s WHERE season_id = %s AND match_id = %s",
                        (c_mid, sid, d_mid),
                    )
                else:
                    # Pass A (Astra R5 P0-6): Same non-NULL understat_shot_id -> coalesce ALL compatible NULL factual
                    # fields onto c ONLY when ALL non-NULL factual fields agree AND the key pair is strictly 1-to-1!
                    cur.execute(
                        """WITH same_key_pairs AS (
                             SELECT c.shot_no AS c_sn, d.shot_no AS d_sn,
                                    d.minute, d.team_id, d.player_id, d.x, d.y, d.result,
                                    d.xg, d.situation, d.shot_type, d.last_action, d.assist_player_name,
                                    count(*) OVER (PARTITION BY c.shot_no) AS c_deg,
                                    count(*) OVER (PARTITION BY d.shot_no) AS d_deg
                             FROM core.understat_shots c
                             JOIN core.understat_shots d
                               ON c.season_id = %s AND c.match_id = %s
                              AND d.season_id = %s AND d.match_id = %s
                              AND c.understat_shot_id IS NOT NULL
                              AND d.understat_shot_id = c.understat_shot_id
                              AND (c.minute IS NULL OR d.minute IS NULL OR c.minute = d.minute)
                              AND (c.team_id IS NULL OR d.team_id IS NULL OR c.team_id = d.team_id)
                              AND (c.player_id IS NULL OR d.player_id IS NULL OR c.player_id = d.player_id)
                              AND (c.x IS NULL OR d.x IS NULL OR c.x = d.x)
                              AND (c.y IS NULL OR d.y IS NULL OR c.y = d.y)
                              AND (c.result IS NULL OR d.result IS NULL OR c.result = d.result)
                              AND (c.xg IS NULL OR d.xg IS NULL OR c.xg = d.xg)
                              AND (c.situation IS NULL OR d.situation IS NULL OR c.situation = d.situation)
                              AND (c.shot_type IS NULL OR d.shot_type IS NULL OR c.shot_type = d.shot_type)
                              AND (c.last_action IS NULL OR d.last_action IS NULL OR c.last_action = d.last_action)
                              AND (c.assist_player_name IS NULL OR d.assist_player_name IS NULL OR c.assist_player_name = d.assist_player_name)
                           ),
                           matched_key AS (
                             SELECT * FROM same_key_pairs WHERE c_deg = 1 AND d_deg = 1
                           )
                           UPDATE core.understat_shots c
                           SET minute = coalesce(c.minute, m.minute),
                               team_id = coalesce(c.team_id, m.team_id),
                               player_id = coalesce(c.player_id, m.player_id),
                               x = coalesce(c.x, m.x),
                               y = coalesce(c.y, m.y),
                               result = coalesce(c.result, m.result),
                               xg = coalesce(c.xg, m.xg),
                               situation = coalesce(c.situation, m.situation),
                               shot_type = coalesce(c.shot_type, m.shot_type),
                               last_action = coalesce(c.last_action, m.last_action),
                               assist_player_name = coalesce(c.assist_player_name, m.assist_player_name)
                           FROM matched_key m
                           WHERE c.season_id = %s AND c.match_id = %s AND c.shot_no = m.c_sn""",
                        (sid, c_mid, sid, d_mid, sid, c_mid),
                    )
                    # Pass B1: Keyed loser -> unkeyed keeper (unambiguous 1-to-1)
                    cur.execute(
                        """WITH c_unkeyed AS (
                             SELECT c.shot_no, c.minute, c.team_id, c.player_id, c.x, c.y, c.xg, c.result,
                                    c.situation, c.shot_type, c.last_action, c.assist_player_name
                             FROM core.understat_shots c
                             WHERE c.season_id = %s AND c.match_id = %s AND c.understat_shot_id IS NULL
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.understat_shots c2
                                 WHERE c2.season_id = %s AND c2.match_id = %s AND c2.shot_no <> c.shot_no
                                   AND c2.minute IS NOT DISTINCT FROM c.minute
                                   AND c2.team_id IS NOT DISTINCT FROM c.team_id
                                   AND c2.player_id IS NOT DISTINCT FROM c.player_id
                                   AND c2.x IS NOT DISTINCT FROM c.x
                                   AND c2.y IS NOT DISTINCT FROM c.y
                                   AND c2.result IS NOT DISTINCT FROM c.result
                               )
                           ),
                           d_keyed AS (
                             SELECT d.shot_no, d.understat_shot_id, d.minute, d.team_id, d.player_id, d.x, d.y, d.xg, d.result,
                                    d.situation, d.shot_type, d.last_action, d.assist_player_name
                             FROM core.understat_shots d
                             WHERE d.season_id = %s AND d.match_id = %s AND d.understat_shot_id IS NOT NULL
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.understat_shots c2
                                 WHERE c2.season_id = %s AND c2.match_id = %s
                                   AND c2.understat_shot_id = d.understat_shot_id
                               )
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.understat_shots d2
                                 WHERE d2.season_id = %s AND d2.match_id = %s AND d2.shot_no <> d.shot_no
                                   AND d2.minute IS NOT DISTINCT FROM d.minute
                                   AND d2.team_id IS NOT DISTINCT FROM d.team_id
                                   AND d2.player_id IS NOT DISTINCT FROM d.player_id
                                   AND d2.x IS NOT DISTINCT FROM d.x
                                   AND d2.y IS NOT DISTINCT FROM d.y
                                   AND d2.result IS NOT DISTINCT FROM d.result
                               )
                           ),
                           matched_1to1 AS (
                             SELECT cu.shot_no AS c_sn, dk.*
                             FROM c_unkeyed cu
                             JOIN d_keyed dk
                               ON cu.minute IS NOT DISTINCT FROM dk.minute
                              AND cu.team_id IS NOT DISTINCT FROM dk.team_id
                              AND cu.player_id IS NOT DISTINCT FROM dk.player_id
                              AND cu.x IS NOT DISTINCT FROM dk.x
                              AND cu.y IS NOT DISTINCT FROM dk.y
                              AND cu.result IS NOT DISTINCT FROM dk.result
                              AND (cu.xg IS NULL OR dk.xg IS NULL OR cu.xg = dk.xg)
                              AND (cu.situation IS NULL OR dk.situation IS NULL OR cu.situation = dk.situation)
                              AND (cu.shot_type IS NULL OR dk.shot_type IS NULL OR cu.shot_type = dk.shot_type)
                              AND (cu.last_action IS NULL OR dk.last_action IS NULL OR cu.last_action = dk.last_action)
                              AND (cu.assist_player_name IS NULL OR dk.assist_player_name IS NULL OR cu.assist_player_name = dk.assist_player_name)
                           )
                           UPDATE core.understat_shots c
                           SET understat_shot_id = m.understat_shot_id,
                               xg = coalesce(c.xg, m.xg),
                               situation = coalesce(c.situation, m.situation),
                               shot_type = coalesce(c.shot_type, m.shot_type),
                               last_action = coalesce(c.last_action, m.last_action),
                               assist_player_name = coalesce(c.assist_player_name, m.assist_player_name)
                           FROM matched_1to1 m
                           WHERE c.season_id = %s AND c.match_id = %s AND c.shot_no = m.c_sn""",
                        (sid, c_mid, sid, c_mid, sid, d_mid, sid, c_mid, sid, d_mid, sid, c_mid),
                    )
                    # Pass B2 (Astra R4 P0-9): Unkeyed loser -> ANY unique keeper (keyed OR unkeyed), unambiguous 1-to-1
                    cur.execute(
                        """WITH c_unique AS (
                             SELECT c.shot_no, c.minute, c.team_id, c.player_id, c.x, c.y, c.xg, c.result,
                                    c.situation, c.shot_type, c.last_action, c.assist_player_name
                             FROM core.understat_shots c
                             WHERE c.season_id = %s AND c.match_id = %s
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.understat_shots c2
                                 WHERE c2.season_id = %s AND c2.match_id = %s AND c2.shot_no <> c.shot_no
                                   AND c2.minute IS NOT DISTINCT FROM c.minute
                                   AND c2.team_id IS NOT DISTINCT FROM c.team_id
                                   AND c2.player_id IS NOT DISTINCT FROM c.player_id
                                   AND c2.x IS NOT DISTINCT FROM c.x
                                   AND c2.y IS NOT DISTINCT FROM c.y
                                   AND c2.result IS NOT DISTINCT FROM c.result
                               )
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.understat_shots dk
                                 WHERE dk.season_id = %s AND dk.match_id = %s
                                   AND c.understat_shot_id IS NOT NULL
                                   AND dk.understat_shot_id = c.understat_shot_id
                                   AND (c.minute IS NULL OR dk.minute IS NULL OR c.minute = dk.minute)
                                   AND (c.team_id IS NULL OR dk.team_id IS NULL OR c.team_id = dk.team_id)
                                   AND (c.player_id IS NULL OR dk.player_id IS NULL OR c.player_id = dk.player_id)
                                   AND (c.x IS NULL OR dk.x IS NULL OR c.x = dk.x)
                                   AND (c.y IS NULL OR dk.y IS NULL OR c.y = dk.y)
                                   AND (c.result IS NULL OR dk.result IS NULL OR c.result = dk.result)
                                   AND (c.xg IS NULL OR dk.xg IS NULL OR c.xg = dk.xg)
                                   AND (c.situation IS NULL OR dk.situation IS NULL OR c.situation = dk.situation)
                                   AND (c.shot_type IS NULL OR dk.shot_type IS NULL OR c.shot_type = dk.shot_type)
                                   AND (c.last_action IS NULL OR dk.last_action IS NULL OR c.last_action = dk.last_action)
                                   AND (c.assist_player_name IS NULL OR dk.assist_player_name IS NULL OR c.assist_player_name = dk.assist_player_name)
                               )
                           ),
                           d_unkeyed AS (
                             SELECT d.shot_no, d.minute, d.team_id, d.player_id, d.x, d.y, d.xg, d.result,
                                    d.situation, d.shot_type, d.last_action, d.assist_player_name
                             FROM core.understat_shots d
                             WHERE d.season_id = %s AND d.match_id = %s AND d.understat_shot_id IS NULL
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.understat_shots d2
                                 WHERE d2.season_id = %s AND d2.match_id = %s AND d2.shot_no <> d.shot_no
                                   AND d2.minute IS NOT DISTINCT FROM d.minute
                                   AND d2.team_id IS NOT DISTINCT FROM d.team_id
                                   AND d2.player_id IS NOT DISTINCT FROM d.player_id
                                   AND d2.x IS NOT DISTINCT FROM d.x
                                   AND d2.y IS NOT DISTINCT FROM d.y
                                   AND d2.result IS NOT DISTINCT FROM d.result
                               )
                           ),
                           matched_rev AS (
                             SELECT cu.shot_no AS c_sn, du.*
                             FROM c_unique cu
                             JOIN d_unkeyed du
                               ON cu.minute IS NOT DISTINCT FROM du.minute
                              AND cu.team_id IS NOT DISTINCT FROM du.team_id
                              AND cu.player_id IS NOT DISTINCT FROM du.player_id
                              AND cu.x IS NOT DISTINCT FROM du.x
                              AND cu.y IS NOT DISTINCT FROM du.y
                              AND cu.result IS NOT DISTINCT FROM du.result
                              AND (cu.xg IS NULL OR du.xg IS NULL OR cu.xg = du.xg)
                              AND (cu.situation IS NULL OR du.situation IS NULL OR cu.situation = du.situation)
                              AND (cu.shot_type IS NULL OR du.shot_type IS NULL OR cu.shot_type = du.shot_type)
                              AND (cu.last_action IS NULL OR du.last_action IS NULL OR cu.last_action = du.last_action)
                              AND (cu.assist_player_name IS NULL OR du.assist_player_name IS NULL OR cu.assist_player_name = du.assist_player_name)
                           )
                           UPDATE core.understat_shots c
                           SET xg = coalesce(c.xg, m.xg),
                               situation = coalesce(c.situation, m.situation),
                               shot_type = coalesce(c.shot_type, m.shot_type),
                               last_action = coalesce(c.last_action, m.last_action),
                               assist_player_name = coalesce(c.assist_player_name, m.assist_player_name)
                           FROM matched_rev m
                           WHERE c.season_id = %s AND c.match_id = %s AND c.shot_no = m.c_sn""",
                        (sid, c_mid, sid, c_mid, sid, d_mid, sid, d_mid, sid, d_mid, sid, c_mid),
                    )
                    # Pass C (Astra R5 P0-6): Unified 1-to-1 counterpart reservation across keyed & unkeyed rows!
                    cur.execute(
                        """WITH base AS (
                             SELECT coalesce(max(shot_no), 0) AS max_sn
                             FROM core.understat_shots
                             WHERE season_id = %s AND match_id = %s
                           ),
                           c_rows AS (
                             SELECT shot_no, understat_shot_id,
                                    minute, team_id, player_id, x, y, xg, result,
                                    situation, shot_type, last_action, assist_player_name
                             FROM core.understat_shots
                             WHERE season_id = %s AND match_id = %s
                           ),
                           d_rows AS (
                             SELECT shot_no, understat_shot_id,
                                    minute, team_id, player_id, x, y, xg, result,
                                    situation, shot_type, last_action, assist_player_name
                             FROM core.understat_shots
                             WHERE season_id = %s AND match_id = %s
                           ),
                           c_k_rn AS (
                             SELECT *, row_number() OVER (
                               PARTITION BY understat_shot_id,
                                            minute, team_id, player_id, x, y, xg, result,
                                            situation, shot_type, last_action, assist_player_name
                               ORDER BY shot_no
                             ) AS rn
                             FROM c_rows
                             WHERE understat_shot_id IS NOT NULL
                           ),
                           d_k_rn AS (
                             SELECT *, row_number() OVER (
                               PARTITION BY understat_shot_id,
                                            minute, team_id, player_id, x, y, xg, result,
                                            situation, shot_type, last_action, assist_player_name
                               ORDER BY shot_no
                             ) AS rn
                             FROM d_rows
                             WHERE understat_shot_id IS NOT NULL
                           ),
                           keyed_exact AS (
                             SELECT d.shot_no AS d_sn, c.shot_no AS c_sn
                             FROM d_k_rn d
                             JOIN c_k_rn c
                               ON c.understat_shot_id = d.understat_shot_id
                              AND c.minute IS NOT DISTINCT FROM d.minute
                              AND c.team_id IS NOT DISTINCT FROM d.team_id
                              AND c.player_id IS NOT DISTINCT FROM d.player_id
                              AND c.x IS NOT DISTINCT FROM d.x
                              AND c.y IS NOT DISTINCT FROM d.y
                              AND c.xg IS NOT DISTINCT FROM d.xg
                              AND c.result IS NOT DISTINCT FROM d.result
                              AND c.situation IS NOT DISTINCT FROM d.situation
                              AND c.shot_type IS NOT DISTINCT FROM d.shot_type
                              AND c.last_action IS NOT DISTINCT FROM d.last_action
                              AND c.assist_player_name IS NOT DISTINCT FROM d.assist_player_name
                              AND c.rn = d.rn
                           ),
                           keyed_partial_edges AS (
                             SELECT d.shot_no AS d_sn, c.shot_no AS c_sn,
                                    count(*) OVER (PARTITION BY d.shot_no) AS d_deg,
                                    count(*) OVER (PARTITION BY c.shot_no) AS c_deg
                             FROM d_rows d
                             JOIN c_rows c
                               ON d.understat_shot_id IS NOT NULL
                              AND c.understat_shot_id = d.understat_shot_id
                              AND (d.minute IS NULL OR c.minute = d.minute)
                              AND (d.team_id IS NULL OR c.team_id = d.team_id)
                              AND (d.player_id IS NULL OR c.player_id = d.player_id)
                              AND (d.x IS NULL OR c.x = d.x)
                              AND (d.y IS NULL OR c.y = d.y)
                              AND (d.xg IS NULL OR c.xg = d.xg)
                              AND (d.result IS NULL OR c.result = d.result)
                              AND (d.situation IS NULL OR c.situation = d.situation)
                              AND (d.shot_type IS NULL OR c.shot_type = d.shot_type)
                              AND (d.last_action IS NULL OR c.last_action = d.last_action)
                              AND (d.assist_player_name IS NULL OR c.assist_player_name = d.assist_player_name)
                             WHERE d.shot_no NOT IN (SELECT d_sn FROM keyed_exact)
                               AND c.shot_no NOT IN (SELECT c_sn FROM keyed_exact)
                           ),
                           keyed_partial AS (
                             SELECT d_sn, c_sn FROM keyed_partial_edges WHERE d_deg = 1 AND c_deg = 1
                           ),
                           used_c_after_keyed AS (
                             SELECT c_sn FROM keyed_exact
                             UNION
                             SELECT c_sn FROM keyed_partial
                           ),
                           c_u_rn AS (
                             SELECT *, row_number() OVER (
                               PARTITION BY minute, team_id, player_id, x, y, xg, result,
                                            situation, shot_type, last_action, assist_player_name
                               ORDER BY shot_no
                             ) AS rn
                             FROM c_rows
                             WHERE shot_no NOT IN (SELECT c_sn FROM used_c_after_keyed)
                           ),
                           d_u_rn AS (
                             SELECT *, row_number() OVER (
                               PARTITION BY minute, team_id, player_id, x, y, xg, result,
                                            situation, shot_type, last_action, assist_player_name
                               ORDER BY shot_no
                             ) AS rn
                             FROM d_rows
                             WHERE understat_shot_id IS NULL
                           ),
                           unkeyed_exact AS (
                             SELECT d.shot_no AS d_sn, c.shot_no AS c_sn
                             FROM d_u_rn d
                             JOIN c_u_rn c
                               ON c.minute IS NOT DISTINCT FROM d.minute
                              AND c.team_id IS NOT DISTINCT FROM d.team_id
                              AND c.player_id IS NOT DISTINCT FROM d.player_id
                              AND c.x IS NOT DISTINCT FROM d.x
                              AND c.y IS NOT DISTINCT FROM d.y
                              AND c.xg IS NOT DISTINCT FROM d.xg
                              AND c.result IS NOT DISTINCT FROM d.result
                              AND c.situation IS NOT DISTINCT FROM d.situation
                              AND c.shot_type IS NOT DISTINCT FROM d.shot_type
                              AND c.last_action IS NOT DISTINCT FROM d.last_action
                              AND c.assist_player_name IS NOT DISTINCT FROM d.assist_player_name
                              AND c.rn = d.rn
                           ),
                           used_c_after_uexact AS (
                             SELECT c_sn FROM used_c_after_keyed
                             UNION
                             SELECT c_sn FROM unkeyed_exact
                           ),
                           unkeyed_partial_edges AS (
                             SELECT d.shot_no AS d_sn, c.shot_no AS c_sn,
                                    count(*) OVER (PARTITION BY d.shot_no) AS d_deg,
                                    count(*) OVER (PARTITION BY c.shot_no) AS c_deg
                             FROM d_rows d
                             JOIN c_rows c
                               ON d.understat_shot_id IS NULL
                              AND c.minute IS NOT DISTINCT FROM d.minute
                              AND c.team_id IS NOT DISTINCT FROM d.team_id
                              AND c.player_id IS NOT DISTINCT FROM d.player_id
                              AND c.x IS NOT DISTINCT FROM d.x
                              AND c.y IS NOT DISTINCT FROM d.y
                              AND c.result IS NOT DISTINCT FROM d.result
                              AND (d.xg IS NULL OR c.xg = d.xg)
                              AND (d.situation IS NULL OR c.situation = d.situation)
                              AND (d.shot_type IS NULL OR c.shot_type = d.shot_type)
                              AND (d.last_action IS NULL OR c.last_action = d.last_action)
                              AND (d.assist_player_name IS NULL OR c.assist_player_name = d.assist_player_name)
                             WHERE d.shot_no NOT IN (SELECT d_sn FROM unkeyed_exact)
                               AND c.shot_no NOT IN (SELECT c_sn FROM used_c_after_uexact)
                           ),
                           suppressed_d AS (
                             SELECT d_sn FROM keyed_exact
                             UNION
                             SELECT d_sn FROM keyed_partial
                             UNION
                             SELECT d_sn FROM unkeyed_exact
                             UNION
                             SELECT d_sn FROM unkeyed_partial_edges WHERE d_deg = 1 AND c_deg = 1
                           ),
                           moved_raw AS (
                             SELECT d.shot_no AS old_sn,
                                    row_number() OVER (ORDER BY d.shot_no) AS rn,
                                    count(*) OVER () AS cnt
                             FROM d_rows d
                             WHERE d.shot_no NOT IN (SELECT d_sn FROM suppressed_d)
                           ),
                           free_slots AS (
                             SELECT g::smallint AS slot, row_number() OVER (ORDER BY g) AS rn
                             FROM generate_series(1, 32767) AS g
                             WHERE (SELECT max_sn FROM base) + coalesce((SELECT max(cnt) FROM moved_raw), 0) > 32767
                               AND NOT EXISTS (SELECT 1 FROM c_rows c WHERE c.shot_no = g)
                           ),
                           to_move AS (
                             SELECT m.old_sn,
                                    CASE
                                      WHEN (SELECT max_sn FROM base) + m.cnt <= 32767
                                        THEN ((SELECT max_sn FROM base) + m.rn)::smallint
                                      ELSE fs.slot
                                    END AS new_sn
                             FROM moved_raw m
                             LEFT JOIN free_slots fs ON fs.rn = m.rn
                           )
                           UPDATE core.understat_shots d
                           SET match_id = %s, shot_no = tm.new_sn
                           FROM to_move tm
                           WHERE d.season_id = %s AND d.match_id = %s AND d.shot_no = tm.old_sn AND tm.new_sn IS NOT NULL""",
                        (sid, c_mid, sid, c_mid, sid, d_mid, c_mid, sid, d_mid),
                    )
                    cur.execute(
                        "DELETE FROM core.understat_shots WHERE season_id = %s AND match_id = %s",
                        (sid, d_mid),
                    )

                # 8e. core.fbref_shots: merge row-by-row comparing ALL factual columns incl. sca2_player_name/sca2_event
                #     with gap-safe smallint shot_no allocation (PN-56e / Astra R3 P0-8 / R6 fixtures.py #1)
                canon_has_fb_shots = cur.execute(
                    "SELECT EXISTS (SELECT 1 FROM core.fbref_shots WHERE season_id = %s AND match_id = %s)",
                    (sid, c_mid),
                ).fetchone()[0]
                if not canon_has_fb_shots:
                    cur.execute(
                        "UPDATE core.fbref_shots SET match_id = %s WHERE season_id = %s AND match_id = %s",
                        (c_mid, sid, d_mid),
                    )
                else:
                    cur.execute(
                        """WITH base AS (
                             SELECT coalesce(max(shot_no), 0) AS max_sn
                             FROM core.fbref_shots
                             WHERE season_id = %s AND match_id = %s
                           ),
                           c_rows AS (
                             SELECT shot_no, minute, team_id, player_id, outcome, distance,
                                    body_part, xg, psxg, notes, sca1_player_name, sca1_event,
                                    sca2_player_name, sca2_event
                             FROM core.fbref_shots
                             WHERE season_id = %s AND match_id = %s
                           ),
                           d_ranked AS (
                             SELECT d.shot_no, d.minute, d.team_id, d.player_id, d.outcome, d.distance,
                                    d.body_part, d.xg, d.psxg, d.notes, d.sca1_player_name, d.sca1_event,
                                    d.sca2_player_name, d.sca2_event,
                                    row_number() OVER (
                                      PARTITION BY d.minute, d.team_id, d.player_id, d.outcome, d.distance,
                                                   d.body_part, d.xg, d.psxg, d.notes, d.sca1_player_name,
                                                   d.sca1_event, d.sca2_player_name, d.sca2_event
                                      ORDER BY d.shot_no
                                    ) AS dup_rn
                             FROM core.fbref_shots d
                             WHERE d.season_id = %s AND d.match_id = %s
                           ),
                           moved_raw AS (
                             SELECT d.shot_no AS old_sn,
                                    row_number() OVER (ORDER BY d.shot_no) AS rn,
                                    count(*) OVER () AS cnt
                             FROM d_ranked d
                             WHERE d.dup_rn > (
                               SELECT count(*) FROM c_rows c
                               WHERE c.minute IS NOT DISTINCT FROM d.minute
                                 AND c.team_id IS NOT DISTINCT FROM d.team_id
                                 AND c.player_id IS NOT DISTINCT FROM d.player_id
                                 AND c.outcome IS NOT DISTINCT FROM d.outcome
                                 AND c.distance IS NOT DISTINCT FROM d.distance
                                 AND c.body_part IS NOT DISTINCT FROM d.body_part
                                 AND c.xg IS NOT DISTINCT FROM d.xg
                                 AND c.psxg IS NOT DISTINCT FROM d.psxg
                                 AND c.notes IS NOT DISTINCT FROM d.notes
                                 AND c.sca1_player_name IS NOT DISTINCT FROM d.sca1_player_name
                                 AND c.sca1_event IS NOT DISTINCT FROM d.sca1_event
                                 AND c.sca2_player_name IS NOT DISTINCT FROM d.sca2_player_name
                                 AND c.sca2_event IS NOT DISTINCT FROM d.sca2_event
                             )
                           ),
                           free_slots AS (
                             SELECT g::smallint AS slot, row_number() OVER (ORDER BY g) AS rn
                             FROM generate_series(1, 32767) AS g
                             WHERE (SELECT max_sn FROM base) + coalesce((SELECT max(cnt) FROM moved_raw), 0) > 32767
                               AND NOT EXISTS (SELECT 1 FROM c_rows c WHERE c.shot_no = g)
                           ),
                           to_move AS (
                             SELECT m.old_sn,
                                    CASE
                                      WHEN (SELECT max_sn FROM base) + m.cnt <= 32767
                                        THEN ((SELECT max_sn FROM base) + m.rn)::smallint
                                      ELSE fs.slot
                                    END AS new_sn
                             FROM moved_raw m
                             LEFT JOIN free_slots fs ON fs.rn = m.rn
                           )
                           UPDATE core.fbref_shots d
                           SET match_id = %s, shot_no = tm.new_sn
                           FROM to_move tm
                           WHERE d.season_id = %s AND d.match_id = %s AND d.shot_no = tm.old_sn AND tm.new_sn IS NOT NULL""",
                        (sid, c_mid, sid, c_mid, sid, d_mid, c_mid, sid, d_mid),
                    )
                    cur.execute(
                        "DELETE FROM core.fbref_shots WHERE season_id = %s AND match_id = %s",
                        (sid, d_mid),
                    )

                # 9. core.match_h2h_meetings (ordinal seq PK): move distinct meetings renumbered above max(seq)
                canon_has_h2h_m = cur.execute(
                    "SELECT EXISTS (SELECT 1 FROM core.match_h2h_meetings WHERE season_id = %s AND match_id = %s)",
                    (sid, c_mid),
                ).fetchone()[0]
                if not canon_has_h2h_m:
                    upd_h2h = cur.execute(
                        "UPDATE core.match_h2h_meetings SET match_id = %s WHERE season_id = %s AND match_id = %s",
                        (c_mid, sid, d_mid),
                    )
                    if (upd_h2h.rowcount or 0) > 0:
                        moved_families.add("h2h")
                else:
                    cur.execute(
                        """WITH base AS (
                             SELECT coalesce(max(seq), 0) AS max_seq
                             FROM core.match_h2h_meetings
                             WHERE season_id = %s AND match_id = %s
                           ),
                           to_move AS (
                             SELECT d.seq AS old_seq,
                                    (SELECT max_seq FROM base) + row_number() OVER (ORDER BY d.seq) AS new_seq
                             FROM core.match_h2h_meetings d
                             WHERE d.season_id = %s AND d.match_id = %s
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.match_h2h_meetings c
                                 WHERE c.season_id = %s AND c.match_id = %s
                                   AND c.kickoff_at IS NOT DISTINCT FROM d.kickoff_at
                                   AND c.home_team_id IS NOT DISTINCT FROM d.home_team_id
                                   AND c.away_team_id IS NOT DISTINCT FROM d.away_team_id
                                   AND c.home_score IS NOT DISTINCT FROM d.home_score
                                   AND c.away_score IS NOT DISTINCT FROM d.away_score
                                   AND c.finished IS NOT DISTINCT FROM d.finished
                               )
                           )
                           UPDATE core.match_h2h_meetings d
                           SET match_id = %s, seq = tm.new_seq::smallint
                           FROM to_move tm
                           WHERE d.season_id = %s AND d.match_id = %s AND d.seq = tm.old_seq AND tm.new_seq <= 32767""",
                        (sid, c_mid, sid, d_mid, sid, c_mid, c_mid, sid, d_mid),
                    )

                # 10. Reparent archived core.international_goals BEFORE core.matches cascade delete (Astra P0 #3!)
                canon_has_ig = cur.execute(
                    "SELECT EXISTS (SELECT 1 FROM core.international_goals WHERE match_id = %s)",
                    (c_mid,),
                ).fetchone()[0]
                if not canon_has_ig:
                    cur.execute(
                        "UPDATE core.international_goals SET match_id = %s, updated_at = now() WHERE match_id = %s",
                        (c_mid, d_mid),
                    )
                else:
                    cur.execute(
                        """WITH base AS (
                             SELECT coalesce(max(position), 0) AS max_pos
                             FROM core.international_goals
                             WHERE match_id = %s
                           ),
                           to_move AS (
                             SELECT d.position AS old_pos,
                                    (SELECT max_pos FROM base) + row_number() OVER (ORDER BY d.position) AS new_pos
                             FROM core.international_goals d
                             WHERE d.match_id = %s
                               AND NOT EXISTS (
                                 SELECT 1 FROM core.international_goals c
                                 WHERE c.match_id = %s
                                   AND c.side = d.side
                                   AND c.scorer IS NOT DISTINCT FROM d.scorer
                                   AND c.minute IS NOT DISTINCT FROM d.minute
                                   AND c.own_goal = d.own_goal
                                   AND c.penalty = d.penalty
                               )
                           )
                           UPDATE core.international_goals d
                           SET match_id = %s, position = tm.new_pos::smallint, updated_at = now()
                           FROM to_move tm
                           WHERE d.match_id = %s AND d.position = tm.old_pos AND tm.new_pos <= 99""",
                        (c_mid, d_mid, c_mid, c_mid, d_mid),
                    )

                # 11. Auxiliary core match links (guard UNIQUE(match_id)), coverage merge, and non-deadlocking ops cleanup
                for aux_tbl in ("footballdata_matches", "worldcup_matches"):
                    cur.execute(
                        sql.SQL(
                            """UPDATE core.{t} SET match_id = %s
                               WHERE match_id = %s
                                 AND NOT EXISTS (SELECT 1 FROM core.{t} WHERE match_id = %s)"""
                        ).format(t=sql.Identifier(aux_tbl)),
                        (c_mid, d_mid, c_mid),
                    )
                    cur.execute(
                        sql.SQL("UPDATE core.{t} SET match_id = NULL WHERE match_id = %s").format(t=sql.Identifier(aux_tbl)),
                        (d_mid,),
                    )
                # The highlights go with the loser (ON DELETE CASCADE) and are looked for again for a week only.
                cur.execute(
                    """UPDATE core.match_highlights d SET match_id = %s
                       WHERE d.match_id = %s
                         AND NOT EXISTS (
                           SELECT 1 FROM core.match_highlights c
                           WHERE c.match_id = %s
                             AND (c.channel_key = d.channel_key OR (c.platform = d.platform AND c.video_id = d.video_id))
                         )""",
                    (c_mid, d_mid, c_mid),
                )
                cur.execute(
                    """UPDATE core.market_odds SET match_id = %s
                       WHERE match_id = %s AND NOT EXISTS (SELECT 1 FROM core.market_odds WHERE match_id = %s)""",
                    (c_mid, d_mid, c_mid),
                )
                cur.execute(
                    "INSERT INTO core.match_coverage(season_id, match_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (sid, c_mid),
                )
                if moved_families:
                    cov_sets = [
                        sql.SQL("{col} = 'ok'").format(col=sql.Identifier(fam))
                        for fam in sorted(moved_families)
                        if fam in ("shots", "events", "lineups", "momentum", "team_stats", "player_stats", "player_halves", "advanced", "advanced_players", "network", "heatmaps", "h2h")
                    ]
                    if cov_sets:
                        cur.execute(
                            sql.SQL("UPDATE core.match_coverage SET {}, updated_at = now() WHERE season_id = %s AND match_id = %s").format(
                                sql.SQL(", ").join(cov_sets)
                            ),
                            (sid, c_mid),
                        )
                    cur.execute(
                        """INSERT INTO ops.family_provenance(match_id, family, provider, updated_at)
                           SELECT %s, fp.family, fp.provider, now()
                           FROM ops.family_provenance fp
                           WHERE fp.match_id = %s AND fp.family::text = ANY(%s)
                           ON CONFLICT (match_id, family) DO NOTHING""",
                        (c_mid, d_mid, sorted(moved_families)),
                    )
                _merge_missing_requests(cur, sid, d_mid, c_mid)
                seat_events(cur, sid, [c_mid], appended=False)  # with the shots, the score and the owner of both
                cur.execute("DELETE FROM ops.family_provenance WHERE match_id = %s", (d_mid,))
                cur.execute("DELETE FROM ops.match_watch WHERE match_id = %s", (d_mid,))
                cur.execute("DELETE FROM ops.live_discrepancies WHERE match_id = %s", (d_mid,))
                # Astra P1 #1: NEVER delete state='leased' jobs while holding match locks (avoids AB/BA inversion with worker!)
                cur.execute("DELETE FROM ops.fetch_jobs WHERE entity_type = 'match' AND entity_id = %s AND state <> 'leased'", (d_mid,))

                # 12. Rebind provider_ids (promoting replacement PitchAPI key when needed) & persist match_redirects
                if promote_loser_pitch_key:
                    cur.execute(
                        """UPDATE core.provider_ids
                           SET is_current = false, updated_at = now()
                           WHERE entity_type = 'match' AND provider = 'pitchapi' AND entity_id = %s AND is_current""",
                        (c_mid,),
                    )
                _rebind_provider_ids(cur, "match", d_mid, c_mid)
                cur.execute(
                    "DELETE FROM core.match_redirects WHERE old_match_id = %s AND match_id = %s",
                    (c_mid, d_mid),
                )
                cur.execute(
                    "UPDATE core.match_redirects SET match_id = %s WHERE match_id = %s AND old_match_id <> %s",
                    (c_mid, d_mid, c_mid),
                )
                # The fact that a URL redirects cannot explain a missing result in a table.
                # Preserve the match as it was before retirement, only for two played copies.
                two_results = (rule == "one_match_two_sources" and d_rec[8] in ("finished", "awarded")
                               and c_rec[8] == d_rec[8] and d_rec[1:8] == c_rec[1:8] and d_rec[9] == c_rec[9])
                cur.execute(
                    """INSERT INTO core.match_redirects(old_match_id, match_id, retired_result)
                       SELECT m.id, %s, CASE WHEN %s THEN
                              jsonb_build_array(m.competition_season_id, m.season_id, m.match_date, m.home_team_id, m.away_team_id,
                                              m.status, m.home_score, m.away_score, m.round_id, r.stage, r.name) END
                       FROM core.matches m LEFT JOIN core.rounds r ON r.id=m.round_id
                       WHERE m.id=%s AND m.season_id=%s
                       ON CONFLICT (old_match_id) DO UPDATE SET match_id = EXCLUDED.match_id,
                                                               retired_result = EXCLUDED.retired_result""",
                    (c_mid, two_results, d_mid, sid),
                )

            # 13. Delete losers, persist durable _fixture_agg_pending journal (Astra R5 P0-4), AND bump
            #     ops.dirty_scopes STRICTLY BEFORE ops.resource_versions (Astra R5 P1-2) IN THIS SAME ATOMIC COMMIT!
            if live_dup_mids:
                # P1-2: Fixture merges have a known survivor c_mid — rebind ops.reep_links onto c_mid (NOT supersede!)
                for dm_id, cm_id, _sid_c in committed_pairs:
                    _rebind_reep_links_safe(cur, "match", int(dm_id), int(cm_id), reason="match_merged")
                del_m = cur.execute("DELETE FROM core.matches WHERE id = ANY(%s)", (live_dup_mids,))
                merged_count = del_m.rowcount or 0
                # A fixture moved by an earlier repair stage can be retired here.
                touched_matches.difference_update(live_dup_mids)
                match_reports.follow(cur)
                journal_asset = f"fixture_merge_{min(live_dup_mids)}_{max(live_dup_mids)}_{len(live_dup_mids)}"
                committed_canon_wins = [p for p in committed_pairs if p in canon_fz_wins_set]
                _record_fixture_agg_pending_tx(
                    cur,
                    journal_asset,
                    pairs=committed_pairs,
                    canon_recent=sorted(set(live_canon_recent)),
                    eds=sorted(local_touched_eds),
                    first_z_canon_wins_pairs=committed_canon_wins,
                )
                from .ownership import _bump_invalidation_tx

                rebuild = past_rebuild.union(filter_safe_rebuild_editions(conn, local_touched_eds, agg_conn=agg_target))
                _bump_invalidation_tx(
                    cur, eds=local_touched_eds, teams=local_touched_teams, mids=local_touched_mids,
                    dirty_eds=rebuild, player_scopes=past_players,
                )

    # Step C (agg_target): idempotently drain durable _fixture_agg_pending journals (moving first_z grades,
    # round_teams, and non-duplicating league_round_matches onto surviving fixtures, purging rebuildable agg rows,
    # and clearing the journal once committed). Safe on retry after any crash between Step B and Step C!
    if not in_existing_tx:
        _drain_fixture_agg_pending(conn, agg_target, summary)
    return merged_count


@guarded_repair
def repair_duplicate_entities(
    conn,
    *,
    calc_conn=None,
    dry_run: bool = False,
    opta_fixtures_path: Path | None = None,
    only: dict[int, int] | None = None,
) -> dict:
    """Exhaustive top-down repair of duplicate competitions, hijacked/duplicate clubs, PitchAPI-vs-PitchAPI matches (Stage 3a), Opta-vs-PitchAPI matches + Tier 5 (Stage 3b), and Opta-vs-Opta superseded ghosts (Stage 3c) (PN-45/PN-48/PN-49/PN-54).

    `only` {competition to leave: competition to keep}: those a person has checked, and no other stage."""
    got_lock = False
    if not dry_run:
        got_lock = bool(
            conn.execute("SELECT pg_try_advisory_lock(hashtextextended('vega_v2_panna_sync', 0))").fetchone()[0]
        )
        if not got_lock:
            return {"status": "locked", "dry_run": False, "pitch_dup_matches_merged": 0, "matches_merged": 0, "opta_vs_opta_matches_merged": 0}
    try:
        return _repair_duplicate_entities_impl(
            conn, calc_conn=calc_conn, dry_run=dry_run, opta_fixtures_path=opta_fixtures_path, only=only,
        )
    finally:
        if got_lock:
            try:
                conn.execute("SELECT pg_advisory_unlock(hashtextextended('vega_v2_panna_sync', 0))")
            except Exception:
                pass


def _queue_repair_editions(conn, editions):
    if editions:
        conn.execute(
            """INSERT INTO ops.dirty_scopes(scope_kind, competition_season_id)
               SELECT 'competition_season'::ops.scope_kind, e FROM unnest(%s::integer[]) AS e
               ON CONFLICT (scope_kind, player_id, team_id, competition_season_id, cohort_id) DO UPDATE
               SET revision = ops.dirty_scopes.revision + 1, queued_at = now()""",
            (sorted(editions),),
        )


def _mark_entities_changed(conn, touched_editions, touched_teams, touched_matches, *, rebuild=None) -> None:
    """Queue rebuildable tables before versions. Even partial tables need their validators invalidated."""
    if touched_editions or touched_teams or touched_matches:
        with conn.transaction():
            _queue_repair_editions(conn, touched_editions if rebuild is None else rebuild)
            ver_pairs = sorted(
                {("home", 1)}
                | {("competition_season", e) for e in touched_editions}
                | {("team", t) for t in touched_teams}
                | {("match", m) for m in touched_matches}
            )
            conn.execute(
                """INSERT INTO ops.resource_versions(resource_kind, resource_id)
                   SELECT k::ops.resource_kind, i FROM unnest(%s::text[], %s::integer[]) AS t(k, i)
                   ON CONFLICT (resource_kind, resource_id) DO UPDATE
                   SET version = ops.resource_versions.version + 1, updated_at = now()""",
                ([k for k, _ in ver_pairs], [i for _, i in ver_pairs]),
            )


def _conflicting_competition_prestige(conn, departing, retained):
    return len(set(conn.execute(
        "SELECT family, prestige FROM core.competition_prestige WHERE competition_id=ANY(%s::integer[])",
        ([departing, retained],),
    ))) > 1


def _published_rounds(calc, editions, *, lock=False):
    """Closing or amending a round freezes its selections, even if the fixtures can move."""
    if not editions:
        return False
    rows = calc.execute(
        """SELECT status, closed_at FROM agg.league_rounds
           WHERE competition_season_id=ANY(%s::integer[]) ORDER BY competition_season_id, round_key"""
        + (" FOR UPDATE" if lock else ""), (sorted(editions),),
    )
    return any(status != "open" or closed is not None for status, closed in rows)


_COMPETITION_PUBLICATION = "_competition_publication"


def _moved_competition_state(conn, departing, retained, overlapping):
    """Match the exact move that was checked before the source lost its games."""
    parents = conn.execute(
        """SELECT c.id,c.xmin::text,p.provider::text,p.provider_key
           FROM core.competitions c LEFT JOIN core.provider_ids p
             ON p.entity_type='competition' AND p.entity_id=c.id AND p.is_current
           WHERE c.id=ANY(%s) ORDER BY c.id,p.provider,p.provider_key""",
        ([departing, retained],),
    )
    versions = conn.execute(
        """SELECT cs.id,cs.competition_id,cs.xmin::text,m.id,m.xmin::text
           FROM core.competition_seasons cs LEFT JOIN core.matches m ON m.competition_season_id=cs.id
           WHERE cs.id=ANY(%s) ORDER BY cs.id,m.id""",
        ([edition for pair in overlapping for edition in pair],),
    )
    return [departing, retained, [list(row) for row in parents], [list(row) for row in versions]]


def _publish_moved_matches(conn, calc, moved, reparented, replacements):
    """Commit revision and recalculation requests with the games they describe."""
    from .ownership import _bump_invalidation_tx

    rebuild = set(filter_safe_rebuild_editions(conn, replacements, agg_conn=calc))
    teams, players = set(), set()
    # Knockout games need player and club totals even without a league table.
    for edition in sorted(set(replacements) - rebuild):
        games = conn.execute(
            "SELECT id, home_team_id, away_team_id FROM core.matches WHERE competition_season_id=%s", (edition,),
        ).fetchall()
        teams.update((edition, tid) for _, home, away in games for tid in (home, away))
        mids = [mid for mid, *_ in games]
        season = replacements[edition]
        players.update((edition, player, team) for player, team in conn.execute(
            """SELECT player_id, team_id FROM core.player_match_stats WHERE season_id=%s AND match_id=ANY(%s)
               UNION
               SELECT player_id, team_id FROM core.lineup_players WHERE season_id=%s AND match_id=ANY(%s)""",
            (season, mids, season, mids),
        ))
    _bump_invalidation_tx(
        conn, mids=moved, eds=reparented.union(replacements), dirty_eds=rebuild,
        team_scopes=teams, player_scopes=players,
    )


def _rebuildable_overlap(conn, calc, departing, retained, previous=None, checked=False):
    """Capture each table the current fixtures can reproduce before moving them.

    On retry the source no longer holds those fixtures. Accept its original
    table only if the move, provider keys and publication are all unchanged.
    """
    from ..calculator import _TABLE, playoffs_in

    if _conflicting_competition_prestige(conn, departing, retained):
        return None
    overlapping = conn.execute("""
        SELECT d.id, c.id FROM core.competition_seasons d
        JOIN core.competition_seasons c ON c.season_id=d.season_id AND c.competition_id=%s
        WHERE d.competition_id=%s ORDER BY d.id
    """, (retained, departing)).fetchall()
    if previous and previous["move"] != _moved_competition_state(conn, departing, retained, overlapping):
        return None
    evidence = {"editions": overlapping, "tables": {}}
    if not overlapping:
        return evidence
    if not _can_use_agg(calc) or _published_rounds(calc, [source for source, _ in overlapping]):
        return None
    for source, target in overlapping:
        # A checked repair stops after leagues, before fixture reconciliation.
        if checked and conn.execute(
            """SELECT 1 FROM core.matches d JOIN core.matches c
                 ON d.match_date=c.match_date
                AND ((d.home_team_id,d.away_team_id)=(c.home_team_id,c.away_team_id)
                  OR (d.home_team_id,d.away_team_id)=(c.away_team_id,c.home_team_id))
               WHERE d.competition_season_id=%s AND c.competition_season_id=%s
                 AND d.status IN ('finished','awarded') AND c.status IN ('finished','awarded') LIMIT 1""",
            (source, target),
        ).fetchone():
            return None
        for edition in (source, target):
            published = calc.execute("""
                SELECT stage,group_name,team_id,played,won,drawn,lost,goals_for,goals_against,points
                FROM agg.standings WHERE competition_season_id=%s ORDER BY stage,group_name,team_id
            """, (edition,)).fetchall()
            table = [list(row) for row in published]
            evidence["tables"][str(edition)] = table
            if not published or (previous and previous["tables"].get(str(edition)) == table):
                continue
            if conn.execute("""
                SELECT 1 FROM core.matches
                WHERE competition_season_id=%s AND status IN ('finished','awarded')
                  AND (match_date IS NULL OR home_score IS NULL OR away_score IS NULL
                       OR home_team_id IS NULL OR away_team_id IS NULL) LIMIT 1
            """, (edition,)).fetchone():
                return None
            staged = conn.execute(_TABLE + """
                SELECT stage,group_name,team_id,played,won,drawn,lost,goals_for,goals_against,points FROM totals
            """, {"cs": edition, "playoffs": playoffs_in(conn, edition)}).fetchall()
            if Counter(published) != Counter(staged):
                return None
    return evidence


def _cross_provider_pairs(conn, pitch_mids_now, opta_mids_now, all_m_rows, protected_mids,
                          round_meta, ed_league_meta, incomplete, stage3a_dup_mids=()):
    """Prove each Opta and PitchAPI pairing in both directions from the same calendar."""
    from .identity_cli import _has_any_score_phase, _score_phases_compatible

    unplayed_statuses = {"not_started", "postponed"}
    pitch_unlinked_by_teams: dict[tuple[int, int, int], list[tuple]] = defaultdict(list)
    opta_only_matches: list[tuple] = []
    played_days = {}
    occupied = set()
    by_mid_rec: dict[int, tuple] = {}
    pitch_all_by_ed: dict[int, list[tuple]] = defaultdict(list)
    opta_all_by_ed: dict[int, list[tuple]] = defaultdict(list)
    dual_linked_mids: set[int] = set()

    for rec in all_m_rows:
        mid, sid, p_ed, mday, p_h, p_a, hs, as_, st, _rid, fin_at = rec[:11]
        if mid in stage3a_dup_mids:
            continue
        by_mid_rec[mid] = rec
        if st in ("finished", "awarded"):
            day_key = (p_ed, mday, min(p_h, p_a), max(p_h, p_a))
            first = played_days.setdefault(day_key, mid)
            if first != mid:
                # Score mismatches, swapped sides or a protected key do not
                # make either copy available for a different date.
                occupied.update((first, mid))
        is_p = mid in pitch_mids_now
        is_o = mid in opta_mids_now
        calendar_row = (mid, sid, p_h, p_a, mday, st, hs, as_, fin_at is not None or _has_any_score_phase(rec))
        if is_p and p_ed is not None:
            pitch_all_by_ed[p_ed].append(calendar_row)
        if is_o and p_ed is not None:
            opta_all_by_ed[p_ed].append(calendar_row)
        if is_p and is_o:
            dual_linked_mids.add(mid)
        elif is_p and not is_o:
            pitch_unlinked_by_teams[(sid, p_h, p_a)].append(rec)
        elif is_o and not is_p:
            opta_only_matches.append(rec)

    del played_days
    match_merge_pairs: list[tuple[int, int, int, str, tuple, tuple]] = []
    used_dup_mids: set[int] = set()
    used_canon_mids: set[int] = set()
    quarantined_s3b_dups: set[int] = set()

    def accept_nearest(per_dup_pass, pass_rule):
        # A tie in one direction remains evidence against the reverse match.
        left_ambig_pass: set[int] = set()
        by_canon_pass: dict[int, list[tuple[int, int, int, tuple, tuple]]] = defaultdict(list)
        for d_mid, cands in per_dup_pass.items():
            cands.sort(key=lambda x: (x[0], x[1]))
            min_dd = cands[0][0]
            for dd, c_mid, d_sid, d_rec, c_rec in cands:
                if dd == min_dd:
                    by_canon_pass[c_mid].append((dd, d_mid, d_sid, d_rec, c_rec))
            if len(cands) > 1 and cands[0][0] == cands[1][0]:
                left_ambig_pass.add(d_mid)
                quarantined_s3b_dups.add(d_mid)

        for c_mid, ops in sorted(by_canon_pass.items()):
            ops.sort(key=lambda x: (x[0], x[1]))
            if len(ops) > 1 and ops[0][0] == ops[1][0]:
                # Equidistant collision: skip ALL tied Opta matches targeting c_mid!
                for _dd, d_mid, _sid, _dr, _cr in ops:
                    quarantined_s3b_dups.add(d_mid)
                continue
            _dd, d_mid, sid, d_rec, c_rec = ops[0]
            if d_mid in left_ambig_pass or d_mid in used_dup_mids or c_mid in used_canon_mids:
                continue
            used_dup_mids.add(d_mid)
            used_canon_mids.add(c_mid)
            match_merge_pairs.append((d_mid, c_mid, sid, pass_rule, d_rec, c_rec))

    for pass_tier, pass_rule in ((1, "date_2d"), (2, "score_14d"), (3, "unplayed_21d")):
        per_dup_pass: dict[int, list[tuple[int, int, int, tuple, tuple]]] = defaultdict(list)
        for dup_rec in opta_only_matches:
            d_mid, d_sid, d_ed, d_day, d_h, d_a, d_hs, d_as, d_st, _drid, _dfin, _dhht, _daht, _dleg = dup_rec[:14]
            if d_mid in used_dup_mids or d_mid in protected_mids or d_mid in quarantined_s3b_dups or d_ed is None:
                continue
            for c_rec in pitch_unlinked_by_teams.get((d_sid, d_h, d_a), ()):
                c_mid, _c_sid, c_ed, c_day, _c_h, _c_a, c_hs, c_as, c_st, _crid, _cfin, _chht, _caht, _cleg = c_rec[:14]
                if c_mid in used_canon_mids or d_ed != c_ed:
                    continue
                if d_day != c_day and (d_mid in occupied or c_mid in occupied):
                    continue
                if not _score_phases_compatible(dup_rec, c_rec):
                    continue
                dd = abs((d_day - c_day).days)
                if pass_tier == 1:
                    ok = dd <= 2
                elif pass_tier == 2:
                    ok = dd <= 14 and d_hs is not None and d_as is not None and (d_hs, d_as) == (c_hs, c_as)
                else:
                    ok = dd <= 21 and d_st in unplayed_statuses and c_st in unplayed_statuses
                if ok:
                    per_dup_pass[d_mid].append((dd, c_mid, d_sid, dup_rec, c_rec))

        accept_nearest(per_dup_pass, pass_rule)

    # Stage 3b Pass 4 (PN-67): Knockout AET same-day score mismatch (Opta 90-min vs PitchAPI 120-min post-ET),
    # strictly corroborated by lineup overlap across BOTH teams + two-directional uniqueness!
    aet_struct_cands: list[tuple[tuple, tuple]] = []
    aet_probe_sid_mids: set[tuple[int, int]] = set()
    for dup_rec in opta_only_matches:
        (
            d_mid, d_sid, d_ed, d_day, d_h, d_a, d_hs, d_as, d_st, _drid, _dfin,
            d_hht, d_aht, d_leg, d_h90, d_a90, d_het, d_aet, d_hpen, d_apen,
        ) = dup_rec
        if d_mid in used_dup_mids or d_mid in protected_mids or d_mid in quarantined_s3b_dups or d_ed is None:
            continue
        if d_st != "finished" or d_hs is None or d_as is None:
            continue
        c_comp_meta = ed_league_meta.get(d_ed, (None, None))
        for c_rec in pitch_unlinked_by_teams.get((d_sid, d_h, d_a), ()):
            (
                c_mid, _c_sid, c_ed, c_day, _c_h, _c_a, c_hs, c_as, c_st, c_rid, _cfin,
                c_hht, c_aht, c_leg, c_h90, c_a90, c_het, c_aet, c_hpen, c_apen,
            ) = c_rec
            if c_mid in used_canon_mids or d_ed != c_ed or d_day != c_day or c_st != "finished":
                continue
            if d_leg is not None and c_leg is not None and d_leg != c_leg:
                continue
            r_meta_c = round_meta.get(c_rid, (None, None)) if c_rid is not None else (None, None)
            if not _is_aet_knockout_eligible(r_meta_c[0], r_meta_c[1], c_comp_meta[0], c_comp_meta[1]):
                continue
            if (c_het, c_aet) != (c_hs, c_as):
                continue
            if not _aet_scores_compatible(
                c_hs, c_as, d_hs, d_as,
                pa_hht=c_hht, pa_aht=c_aht, opta_hht=d_hht, opta_aht=d_aht,
                pa_h90=c_h90, pa_a90=c_a90, opta_h90=d_h90, opta_a90=d_a90,
                pa_het=c_het, pa_aet=c_aet, opta_het=d_het, opta_aet=d_aet,
                pa_hpen=c_hpen, pa_apen=c_apen, opta_hpen=d_hpen, opta_apen=d_apen,
            ):
                continue
            aet_struct_cands.append((dup_rec, c_rec))
            aet_probe_sid_mids.add((d_sid, d_mid))
            aet_probe_sid_mids.add((c_rec[1], c_mid))

    if aet_struct_cands:
        aet_lu_by_mid: dict[int, list[tuple[int, int, int | None, str | None]]] = defaultdict(list)
        probe_sorted = sorted(aet_probe_sid_mids)
        for mid_lu, tid_lu, pid_lu, sh_lu, pname_lu in conn.execute(
            """SELECT lp.match_id, lp.team_id, lp.player_id, lp.shirt_number, p.name
               FROM unnest(%s::smallint[], %s::integer[]) AS u(sid, mid)
               JOIN core.lineup_players lp ON lp.season_id = u.sid AND lp.match_id = u.mid
               JOIN core.players p ON p.id = lp.player_id
               WHERE lp.team_id IS NOT NULL""",
            ([int(s) for s, _m in probe_sorted], [int(m) for _s, m in probe_sorted]),
        ).fetchall():
            aet_lu_by_mid[int(mid_lu)].append((int(tid_lu), int(pid_lu), sh_lu, pname_lu))
        per_dup_aet: dict[int, list[tuple[int, int, int, tuple, tuple]]] = defaultdict(list)
        for dup_rec, c_rec in aet_struct_cands:
            d_mid, d_sid = dup_rec[0], dup_rec[1]
            c_mid, c_h, c_a = c_rec[0], c_rec[4], c_rec[5]
            ht_par = (
                c_rec[11] is not None and c_rec[12] is not None
                and dup_rec[11] is not None and dup_rec[12] is not None
                and (c_rec[11], c_rec[12]) == (dup_rec[11], dup_rec[12])
            )
            if _lineup_players_match_aet(aet_lu_by_mid.get(d_mid, []), aet_lu_by_mid.get(c_mid, []), c_h, c_a, ht_parity=ht_par):
                per_dup_aet[d_mid].append((0, c_mid, d_sid, dup_rec, c_rec))
        accept_nearest(per_dup_aet, "knockout_aet_same_day")

    # Tier 5 (PN-49): Data-driven edition regularity sweep for remaining unlinked unplayed long-range reschedules (> 21d)
    blocked = incomplete | {r[2] for r in opta_only_matches if r[0] in protected_mids or r[0] in quarantined_s3b_dups}
    tier5_cand_eds = sorted({
        r[2] for r in opta_only_matches
        if r[2] in pitch_all_by_ed and r[2] not in blocked and r[0] not in used_dup_mids and r[8] in unplayed_statuses
    })
    if tier5_cand_eds:
        ed_meta = _reschedule_metadata(conn, tier5_cand_eds)

        linked_p_set = dual_linked_mids | used_canon_mids
        linked_o_set = dual_linked_mids | used_dup_mids

        # Pre-filter by edition regularity BEFORE running partition-pruned fact probes (Astra P1 #13!)
        prelim_t5 = _find_regular_edition_reschedules(
            ed_meta, pitch_all_by_ed, opta_all_by_ed, linked_p_set, linked_o_set,
        )
        prelim_eds = sorted({ed_id for _dm, _cm, _sid, ed_id in prelim_t5})
        if prelim_eds:
            unlinked_sid_mids = sorted(
                {(r[1], r[0]) for ed_id in prelim_eds for r in pitch_all_by_ed[ed_id] if r[0] not in linked_p_set}
                | {(r[1], r[0]) for ed_id in prelim_eds for r in opta_all_by_ed[ed_id] if r[0] not in linked_o_set}
            )
            played_fact_mids = _find_played_fact_mids(conn, unlinked_sid_mids)

            def with_facts(by_edition):
                return {
                    ed: [(*r[:8], r[8] or r[0] in played_fact_mids) for r in by_edition[ed]]
                    for ed in prelim_eds
                }

            for d_mid, c_mid, sid, _ed_id in _find_regular_edition_reschedules(
                ed_meta, with_facts(pitch_all_by_ed), with_facts(opta_all_by_ed), linked_p_set, linked_o_set,
            ):
                if d_mid in protected_mids or d_mid in used_dup_mids or c_mid in used_canon_mids:
                    continue
                used_dup_mids.add(d_mid)
                used_canon_mids.add(c_mid)
                match_merge_pairs.append((d_mid, c_mid, sid, "regular_edition_tier5", by_mid_rec[d_mid], by_mid_rec[c_mid]))

    return match_merge_pairs


def _repair_duplicate_entities_impl(
    conn,
    *,
    calc_conn=None,
    dry_run: bool = False,
    opta_fixtures_path: Path | None = None,
    only: dict[int, int] | None = None,
) -> dict:
    def _rlog(step: str, **kw):
        print(json.dumps({"event": "repair_entities_progress", "step": step, **kw}, default=str), file=sys.stderr, flush=True)

    agg_target = calc_conn or conn
    can_del_agg = False if dry_run else _can_delete_agg(agg_target)
    if not dry_run and not can_del_agg:
        raise RuntimeError("CALC_CONN_REQUIRED_FOR_AGG_CLEANUP: pass --calc-database-url / V2_CALC_DATABASE_URL before modifying entities")
    # Astra P1 pre195_partial: check Migration 195 BEFORE Stage 1 mutates competitions or teams!
    if not dry_run and not conn.execute("SELECT to_regclass('core.match_redirects') IS NOT NULL").fetchone()[0]:
        raise RuntimeError("MIGRATION_195_REQUIRED: core.match_redirects must exist before running repair_duplicate_entities")

    summary = {
        "dry_run": dry_run,
        "competitions_found": 0,
        "competitions_merged": 0,
        "teams_found": 0,
        "teams_hijacked_found": 0,
        "teams_merged": 0,
        "teams_unhijacked": 0,
        "teams_amateur_isolated": 0,
        "pitch_dup_matches_found": 0,
        "pitch_dup_matches_merged": 0,
        "matches_found": 0,
        "matches_merged": 0,
        "opta_vs_opta_matches_found": 0,
        "opta_vs_opta_matches_merged": 0,
        "agg_rows_deleted": 0,
        "unmatched_close_pairs_count": 0,
        "sample_competitions": [],
        "sample_teams": [],
        "sample_pitch_dup_matches": [],
        "sample_matches": [],
        "sample_opta_vs_opta_matches": [],
        "unmatched_close_pairs_sample": [],
    }

    # Astra R5 P0-4: Drain any pending durable _fixture_agg_pending journals from a prior interrupted run
    # BEFORE planning Stages 1-3 so retries recover published agg history even when 0 new merges are found
    # and subsequent merges see accurate pre-existing grades/round_teams!
    if not dry_run and can_del_agg and only is None:
        _drain_fixture_agg_pending(conn, agg_target, summary)
        if summary.get("status") == "incomplete":
            return summary

    # ARCHIVE / OPEN-MATCHDAY / ATTESTATION PROTECTION (PN-55 — applies to Stages 1, 2, AND 3!)
    from ..sources.open_matchday_history import WITHDRAWN_IDS as _OMD_PROTECTED_IDS

    omd_or_attest_mids = (
        {r[0] for r in conn.execute("SELECT DISTINCT match_id FROM core.team_side_corrections")}
        | {r[0] for r in conn.execute("SELECT DISTINCT match_id FROM core.archive_match_attestations")}
        | set(_OMD_PROTECTED_IDS)
    )
    protected_mids = (
        omd_or_attest_mids
        | {r[0] for r in conn.execute("SELECT DISTINCT match_id FROM core.match_score_selections")}
    )

    # STAGE 1: DUPLICATE COMPETITIONS (Opta-only l_v* -> canonical PitchAPI l_*)
    archive_or_omd_cids = {
        r[0]
        for r in conn.execute(
            """SELECT DISTINCT competition_id FROM core.competition_seasons
               WHERE archive_key IS NOT NULL OR cup_key IS NOT NULL
               UNION
               SELECT DISTINCT cs.competition_id
               FROM core.matches m
               JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
               WHERE m.source::text IN ('open_matchday', 'archive') OR m.id = ANY(%s)""",
            (sorted(omd_or_attest_mids),),
        )
    }
    protected_cids = {
        r[0]
        for r in conn.execute("SELECT DISTINCT competition_id FROM core.family_artwork_qualifications")
    } | {
        r[0]
        for r in conn.execute(
            """SELECT DISTINCT cs.competition_id
               FROM core.edition_artwork_provenance eap
               JOIN core.competition_seasons cs ON cs.id = eap.competition_season_id"""
        )
    } | archive_or_omd_cids
    comp_meta_by_id, comp_names_by_id = _competition_index(conn)

    comp_pitch_keys: dict[int, str] = dict(
        conn.execute(
            "SELECT entity_id, provider_key FROM core.provider_ids WHERE entity_type='competition' AND provider='pitchapi' AND is_current"
        ).fetchall()
    )
    comp_opta_keys: dict[int, list[str]] = defaultdict(list)
    for cid, pkey in conn.execute(
        "SELECT entity_id, provider_key FROM core.provider_ids WHERE entity_type='competition' AND provider='opta' AND is_current"
    ):
        comp_opta_keys[cid].append(pkey)

    comp_match_counts = _competition_match_counts(conn)

    comp_merge_pairs: list[tuple[int, int]] = []
    claimed_canon_comps: set[int] = set()
    for dup_cid, (dname, dcountry, dkind, d_womens) in comp_meta_by_id.items():
        if dup_cid in comp_pitch_keys or dup_cid not in comp_opta_keys or dup_cid in protected_cids:
            continue
        d_target = set(comp_names_by_id[dup_cid])
        eff_dcountry = dcountry
        d_youth = _is_youth_name(dname)
        for ocode in comp_opta_keys[dup_cid]:
            m_name, m_cc, _m_kind, _m_tier, _m_cal, _m_nat, m_aliases = competition_meta(ocode)
            if not eff_dcountry and m_cc:
                eff_dcountry = m_cc
            d_womens = d_womens or _womens_competition(ocode) or _womens_competition(m_name)
            d_target.update(_competition_names(m_name, ocode.replace("_", " "), *m_aliases))
        hits = []
        for canon_cid, (cname, ccountry, ckind, c_womens) in comp_meta_by_id.items():
            if canon_cid == dup_cid or canon_cid not in comp_pitch_keys or canon_cid in claimed_canon_comps or canon_cid in archive_or_omd_cids:
                continue
            # PitchAPI competitions frequently have kind IS NULL (backend/vega/actions.py:21);
            # only reject an explicit kind mismatch, or a league matching a cup-named competition.
            if dkind and ckind and dkind != ckind:
                continue
            if dkind == "league" and ckind is None and _is_domestic_cup_comp(cname or ""):
                continue
            if d_womens != c_womens:
                continue
            if d_youth != _is_youth_name(cname):
                continue
            if not (d_target & comp_names_by_id[canon_cid]):
                continue
            if eff_dcountry:
                if ccountry != eff_dcountry:
                    continue
            else:
                if ccountry and not ccountry.startswith("INT") and ccountry not in ("EUR", "WLD"):
                    continue
            exact_cc = 1 if (eff_dcountry and ccountry == eff_dcountry) or (not eff_dcountry and (ccountry is None or ccountry.startswith("INT"))) else 0
            hits.append((exact_cc, comp_match_counts.get(canon_cid, 0), -canon_cid, canon_cid))
        if not hits:
            continue
        hits.sort(reverse=True)
        # Skip if genuinely ambiguous between two active PitchAPI competitions in the same country & kind
        active_hits = [h for h in hits if h[1] > 0]
        if len(active_hits) > 1 and active_hits[0][0] == active_hits[1][0]:
            continue
        canon_cid = hits[0][3]
        comp_merge_pairs.append((dup_cid, canon_cid))
        claimed_canon_comps.add(canon_cid)
        summary["sample_competitions"].append({
            "dup_cid": dup_cid,
            "dup_name": dname,
            "dup_opta_keys": comp_opta_keys[dup_cid],
            "dup_country": dcountry,
            "dup_matches": comp_match_counts.get(dup_cid, 0),
            "canon_cid": canon_cid,
            "canon_key": comp_pitch_keys.get(canon_cid),
            "canon_name": comp_meta_by_id[canon_cid][0],
            "canon_matches": comp_match_counts.get(canon_cid, 0),
        })

    if only is not None:
        comp_merge_pairs = [pair for pair in comp_merge_pairs if only.get(pair[0]) == pair[1]]
        summary["sample_competitions"] = [c for c in summary["sample_competitions"] if (c["dup_cid"], c["canon_cid"]) in comp_merge_pairs]
        summary["not_found"] = [list(pair) for pair in sorted(only.items()) if pair not in comp_merge_pairs]
    pending = {
        int(source): json.loads(checkpoint)
        for source, checkpoint in conn.execute(
            """SELECT asset_name, checkpoint FROM ops.panna_sync_state
               WHERE release_tag=%s AND status='pending'""", (_COMPETITION_PUBLICATION,),
        )
    }

    def check_league(source, target):
        return _rebuildable_overlap(conn, agg_target, source, target, pending.get(source), only is not None)

    held = [pair for pair in comp_merge_pairs if not check_league(*pair)]
    if held:
        summary["held_competitions"] = [list(pair) for pair in held]
        comp_merge_pairs = [pair for pair in comp_merge_pairs if pair not in held]
        summary["sample_competitions"] = [c for c in summary["sample_competitions"] if (c["dup_cid"], c["canon_cid"]) not in held]
    summary["competitions_found"] = len(comp_merge_pairs)

    # Build virtual cs_map for dry-run Stage 3 simulation; apply Stage 1 for real when not dry_run
    virtual_cs_map: dict[int, int] = {}
    if dry_run and only is None and comp_merge_pairs:
        cs_by_comp_season = {
            (cid, sid): cs_id
            for cs_id, cid, sid in conn.execute("SELECT id, competition_id, season_id FROM core.competition_seasons")
        }
        for dup_cid, canon_cid in comp_merge_pairs:
            for (c_id, sid), dup_cs_id in list(cs_by_comp_season.items()):
                if c_id == dup_cid and (canon_cid, sid) in cs_by_comp_season:
                    virtual_cs_map[dup_cs_id] = cs_by_comp_season[(canon_cid, sid)]

    touched_editions: set[int] = set()
    touched_teams: set[int] = set()
    touched_matches: set[int] = set()

    if not dry_run and comp_merge_pairs:
        t_s = time.monotonic()
        dup_cs_all: list[int] = []
        replacements, reparented, moved = {}, set(), set()
        to_publish = set()
        agg_comp_fks = _load_fk_refs(conn, "core.competitions", "agg")
        agg_cs_fks = _load_fk_refs(conn, "core.competition_seasons", "agg")

        def changed_competitions(cur, pairs, *, finishing=False):
            """Recheck both identities and protections at each committed boundary."""
            cur.execute("SET LOCAL lock_timeout = '10s'")
            lock_cids = sorted({c for pair in pairs for c in pair})
            cur.execute("SELECT id FROM core.competitions WHERE id = ANY(%s) ORDER BY id FOR UPDATE", (lock_cids,))
            locked_s1_eds = [
                r[0]
                for r in cur.execute(
                    "SELECT id FROM core.competition_seasons WHERE competition_id = ANY(%s) ORDER BY id"
                    + (" FOR NO KEY UPDATE" if finishing else " FOR UPDATE"),
                    (lock_cids,),
                ).fetchall()
            ]
            if finishing:
                # The calculator still needs a foreign-key reference to the retained
                # editions. Only the departing ones must reject new children.
                retiring = cur.execute(
                    "SELECT id FROM core.competition_seasons WHERE competition_id=ANY(%s) ORDER BY id FOR UPDATE",
                    ([source for source, _ in pairs],),
                )
                if {row[0] for row in retiring} != set(dup_cs_all):
                    return set(lock_cids)
            # Keep new attestations out while moving fixtures. Once moved,
            # the calculator needs a foreign key lock on surviving games to
            # invalidate the dated player projection when deleting grades.
            if locked_s1_eds:
                cur.execute(
                    "SELECT id FROM core.matches WHERE competition_season_id = ANY(%s) ORDER BY id"
                    + (" FOR NO KEY UPDATE" if finishing else " FOR UPDATE"),
                    (locked_s1_eds,),
                )
            locked_marked_cids = {
                r[0]
                for r in cur.execute(
                    """SELECT DISTINCT competition_id FROM core.competition_seasons
                       WHERE competition_id = ANY(%s) AND (archive_key IS NOT NULL OR cup_key IS NOT NULL)
                       UNION
                       SELECT DISTINCT cs.competition_id
                       FROM core.matches m
                       JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                       WHERE cs.competition_id = ANY(%s)
                         AND (
                           m.source::text IN ('open_matchday', 'archive')
                           OR m.id = ANY(%s)
                           OR EXISTS (SELECT 1 FROM core.archive_match_attestations a WHERE a.match_id = m.id)
                           OR EXISTS (SELECT 1 FROM core.team_side_corrections t WHERE t.match_id = m.id)
                         )""",
                    (lock_cids, lock_cids, sorted(_OMD_PROTECTED_IDS)),
                ).fetchall()
            }
            live_keys = defaultdict(set)
            for cid, provider, key in cur.execute(
                """SELECT entity_id, provider::text, provider_key FROM core.provider_ids
                   WHERE entity_type='competition' AND entity_id=ANY(%s) AND is_current
                     AND provider IN ('pitchapi','opta')
                   ORDER BY entity_id,provider,provider_key FOR SHARE""", (lock_cids,),
            ):
                live_keys[cid].add((provider, key))
            profiles, names = _competition_index(conn)
            for cid in lock_cids:
                expected = {("opta", key) for key in comp_opta_keys.get(cid, ())}
                if cid in comp_pitch_keys:
                    expected.add(("pitchapi", comp_pitch_keys[cid]))
                if (live_keys[cid] != expected or profiles.get(cid) != comp_meta_by_id[cid]
                        or (not finishing and names.get(cid) != comp_names_by_id[cid])):
                    locked_marked_cids.add(cid)
            if finishing and dup_cs_all and cur.execute(
                "SELECT 1 FROM core.matches WHERE competition_season_id=ANY(%s) LIMIT 1", (dup_cs_all,),
            ).fetchone():
                return set(lock_cids)
            return locked_marked_cids

        live_comp_pairs: list[tuple[int, int]] = []
        with conn.transaction():
            with conn.cursor() as cur:
                locked_marked_cids = changed_competitions(cur, comp_merge_pairs)
                for dup_cid, canon_cid in comp_merge_pairs:
                    proof = check_league(dup_cid, canon_cid)
                    if dup_cid in locked_marked_cids or canon_cid in locked_marked_cids or not proof:
                        summary.setdefault("held_competitions", []).append([dup_cid, canon_cid])
                        continue
                    live_comp_pairs.append((dup_cid, canon_cid))
                    overlap = dict(proof["editions"])
                    dup_cs_all.extend(overlap)
                    to_publish.update(overlap.values())
                    if dup_cid in pending:
                        continue
                    dup_editions = cur.execute(
                        "SELECT id, season_id, native_label FROM core.competition_seasons WHERE competition_id = %s ORDER BY season_id",
                        (dup_cid,),
                    ).fetchall()
                    for dup_cs_id, sid, native_label in dup_editions:
                        canon_cs_id = overlap.get(dup_cs_id)
                        if canon_cs_id is None:
                            # Keep historical edition IDs and their publications intact.
                            cur.execute("UPDATE core.competition_seasons SET competition_id=%s WHERE id=%s", (canon_cid, dup_cs_id))
                            reparented.add(dup_cs_id)
                            moved.update(row[0] for row in cur.execute(
                                """UPDATE core.matches SET revision=revision+1, updated_at=now()
                                   WHERE competition_season_id=%s RETURNING id""", (dup_cs_id,),
                            ))
                            continue
                        replacements[canon_cs_id] = sid
                        if native_label:
                            cur.execute(
                                "UPDATE core.competition_seasons SET native_label=%s WHERE id=%s AND native_label IS NULL",
                                (native_label, canon_cs_id),
                            )
                        dup_rounds = cur.execute(
                            "SELECT id, name FROM core.rounds WHERE competition_season_id = %s",
                            (dup_cs_id,),
                        ).fetchall()
                        for dup_rid, rname in dup_rounds:
                            canon_r = cur.execute(
                                "SELECT id FROM core.rounds WHERE competition_season_id = %s AND name = %s",
                                (canon_cs_id, rname),
                            ).fetchone()
                            if canon_r:
                                cur.execute(
                                    "UPDATE core.matches SET round_id = %s, updated_at = now() WHERE round_id = %s",
                                    (canon_r[0], dup_rid),
                                )
                                cur.execute("DELETE FROM core.rounds WHERE id = %s", (dup_rid,))
                            else:
                                cur.execute(
                                    "UPDATE core.rounds SET competition_season_id = %s WHERE id = %s",
                                    (canon_cs_id, dup_rid),
                                )

                        # Move core.matches onto canonical edition
                        moved.update(row[0] for row in cur.execute(
                            """UPDATE core.matches SET competition_season_id=%s, revision=revision+1, updated_at=now()
                               WHERE competition_season_id=%s RETURNING id""", (canon_cs_id, dup_cs_id),
                        ))

                        # Move core.team_seasons
                        cur.execute(
                            """INSERT INTO core.team_seasons(team_id, competition_season_id)
                               SELECT team_id, %s FROM core.team_seasons WHERE competition_season_id = %s
                               ON CONFLICT DO NOTHING""",
                            (canon_cs_id, dup_cs_id),
                        )
                        cur.execute("DELETE FROM core.team_seasons WHERE competition_season_id = %s", (dup_cs_id,))

                        # Move core.standings_official
                        cur.execute(
                            """DELETE FROM core.standings_official d
                               WHERE d.competition_season_id = %s
                                 AND EXISTS (
                                   SELECT 1 FROM core.standings_official c
                                   WHERE c.competition_season_id = %s
                                     AND c.stage IS NOT DISTINCT FROM d.stage
                                     AND c.group_name IS NOT DISTINCT FROM d.group_name
                                     AND c.team_id = d.team_id
                                     AND c.source = d.source
                                 )""",
                            (dup_cs_id, canon_cs_id),
                        )
                        cur.execute(
                            "UPDATE core.standings_official SET competition_season_id = %s WHERE competition_season_id = %s",
                            (canon_cs_id, dup_cs_id),
                        )

                        # Move core.competition_zones
                        cur.execute(
                            """DELETE FROM core.competition_zones d
                               WHERE d.competition_season_id = %s
                                 AND EXISTS (
                                   SELECT 1 FROM core.competition_zones c
                                   WHERE c.competition_season_id = %s AND c.zone = d.zone
                                 )""",
                            (dup_cs_id, canon_cs_id),
                        )
                        cur.execute(
                            "UPDATE core.competition_zones SET competition_season_id = %s WHERE competition_season_id = %s",
                            (canon_cs_id, dup_cs_id),
                        )

                        # Clean ops tables referencing dup_cs_id
                        for ops_tbl in ("collection_progress", "dirty_scopes", "dirty_editions", "fetch_jobs"):
                            cur.execute(
                                sql.SQL("DELETE FROM ops.{} WHERE competition_season_id = %s").format(sql.Identifier(ops_tbl)),
                                (dup_cs_id,),
                            )

                    # Copy entity_names & repoint remaining core competition_id tables
                    _merge_entity_names(cur, "competition", dup_cid, canon_cid)
                    cur.execute(
                        """DELETE FROM core.league_player_seasons d
                           WHERE d.competition_id = %s
                             AND EXISTS (
                               SELECT 1 FROM core.league_player_seasons c
                               WHERE c.competition_id = %s AND c.season_id = d.season_id
                                 AND c.player_key = d.player_key AND c.club_key = d.club_key
                             )""",
                        (dup_cid, canon_cid),
                    )
                    cur.execute(
                        "UPDATE core.league_player_seasons SET competition_id = %s WHERE competition_id = %s",
                        (canon_cid, dup_cid),
                    )
                    cur.execute(
                        """DELETE FROM core.player_honours d
                           WHERE d.competition_id = %s
                             AND EXISTS (
                               SELECT 1 FROM core.player_honours c
                               WHERE c.player_id = d.player_id AND c.competition_id = %s
                                 AND c.season_id = d.season_id AND c.honour = d.honour
                             )""",
                        (dup_cid, canon_cid),
                    )
                    cur.execute(
                        "UPDATE core.player_honours SET competition_id = %s WHERE competition_id = %s",
                        (canon_cid, dup_cid),
                    )
                    cur.execute(
                        "UPDATE core.player_suspensions SET competition_id = %s WHERE competition_id = %s",
                        (canon_cid, dup_cid),
                    )

                    if overlap:
                        proof["move"] = _moved_competition_state(conn, dup_cid, canon_cid, proof["editions"])
                        pending[dup_cid] = proof
                        cur.execute(
                            """INSERT INTO ops.panna_sync_state(release_tag, asset_name, status, checkpoint, updated_at)
                               VALUES (%s, %s, 'pending', %s, now())""",
                            (_COMPETITION_PUBLICATION, str(dup_cid), json.dumps(proof)),
                        )
                _publish_moved_matches(conn, agg_target, moved, reparented, replacements)

        # Keep the second set of parent locks through calculator cleanup
        # and deletion. A new cup marker or published round must survive.
        if live_comp_pairs:
            live_dup_cids = [d for d, _ in live_comp_pairs]
            with conn.transaction(), conn.cursor() as cur:
                changed = changed_competitions(cur, live_comp_pairs, finishing=True)
                cur.execute(
                    "SELECT competition_id FROM core.competition_prestige WHERE competition_id=ANY(%s) ORDER BY competition_id FOR UPDATE",
                    (sorted({c for pair in live_comp_pairs for c in pair}),),
                )
                if changed or any(_conflicting_competition_prestige(conn, *pair) for pair in live_comp_pairs):
                    summary["status"] = "incomplete"
                    return summary
                with agg_target.transaction():
                    if (_published_rounds(agg_target, dup_cs_all, lock=True)
                            or any(not check_league(*pair) for pair in live_comp_pairs)):
                        summary["status"] = "incomplete"
                        return summary
                    if dup_cs_all:
                        from ..calculator import make_table
                        for edition in sorted(to_publish):
                            make_table(agg_target, edition)
                        for schema, tbl, col in agg_cs_fks:
                            res = agg_target.execute(
                                sql.SQL("DELETE FROM {}.{} WHERE {} = ANY(%s)").format(
                                    sql.Identifier(schema), sql.Identifier(tbl), sql.Identifier(col)
                                ),
                                (dup_cs_all,),
                            )
                            summary["agg_rows_deleted"] += res.rowcount or 0
                    for schema, tbl, col in agg_comp_fks:
                        res = agg_target.execute(
                            sql.SQL("DELETE FROM {}.{} WHERE {} = ANY(%s)").format(
                                sql.Identifier(schema), sql.Identifier(tbl), sql.Identifier(col)
                            ),
                            (live_dup_cids,),
                        )
                        summary["agg_rows_deleted"] += res.rowcount or 0

                # A league that leaves is deleted: unlike a player, a club or a match, nothing says where it went. Recorded as an approved
                # correction (251), or the next Opta import stops on its key (identity_guard.require_preserved).
                cur.execute("SELECT set_config('vega.identity_correction', 'repair-entities', true)")
                for dup_cid, canon_cid in live_comp_pairs:
                    cur.execute(
                        """UPDATE core.competition_prestige SET competition_id=%s
                           WHERE competition_id=%s AND NOT EXISTS (
                               SELECT 1 FROM core.competition_prestige WHERE competition_id=%s)""",
                        (canon_cid, dup_cid, canon_cid),
                    )
                    _rebind_provider_ids(cur, "competition", dup_cid, canon_cid)
                if dup_cs_all:
                    cur.execute("DELETE FROM core.competition_seasons WHERE id = ANY(%s)", (dup_cs_all,))
                del_c = cur.execute("DELETE FROM core.competitions WHERE id = ANY(%s)", (live_dup_cids,))
                summary["competitions_merged"] = del_c.rowcount or 0
                cur.execute(
                    "DELETE FROM ops.panna_sync_state WHERE release_tag=%s AND asset_name=ANY(%s)",
                    (_COMPETITION_PUBLICATION, [str(cid) for cid in live_dup_cids]),
                )
        _rlog("stage1_competitions_done", merged=summary["competitions_merged"], seconds=round(time.monotonic() - t_s, 1))

    if only is not None:
        # The competitions a person has checked, and no club or match that the next stages would find.
        return summary

    # STAGE 2: HIJACKED & DUPLICATE CLUBS (t_v* -> canonical PitchAPI t_*)
    active_teams = _club_identities(conn)
    team_pitch_keys = {tid: team["pitchapi"] for tid, team in active_teams.items() if "pitchapi" in team}
    team_opta_keys = {tid: team["opta"] for tid, team in active_teams.items() if "opta" in team}
    tier3_team_ids = {
        r[0]
        for r in conn.execute(
            """SELECT DISTINCT tid FROM (
                 SELECT m.home_team_id AS tid FROM core.matches m
                 JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                 JOIN core.competitions c ON c.id = cs.competition_id
                 WHERE m.season_id >= 2021 AND m.home_team_id IS NOT NULL
                   AND (
                     (coalesce(c.kind::text, 'league') <> 'cup' AND coalesce(c.tier, 99) <= 3)
                     OR c.country_code IS NULL
                     OR EXISTS (
                       SELECT 1 FROM core.provider_ids pc
                       WHERE pc.entity_type = 'competition' AND pc.provider = 'pitchapi' AND pc.entity_id = c.id AND pc.is_current
                     )
                   )
                 UNION
                 SELECT m.away_team_id AS tid FROM core.matches m
                 JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                 JOIN core.competitions c ON c.id = cs.competition_id
                 WHERE m.season_id >= 2021 AND m.away_team_id IS NOT NULL
                   AND (
                     (coalesce(c.kind::text, 'league') <> 'cup' AND coalesce(c.tier, 99) <= 3)
                     OR c.country_code IS NULL
                     OR EXISTS (
                       SELECT 1 FROM core.provider_ids pc
                       WHERE pc.entity_type = 'competition' AND pc.provider = 'pitchapi' AND pc.entity_id = c.id AND pc.is_current
                     )
                   )
               ) t"""
        )
    }

    # Preload match provider flags and all matches >= 2021 for schedule overlap + never-played-each-other guard
    def _fixture_providers(db, mids=None, *, lock=False):
        statement = """SELECT entity_id, provider::text FROM core.provider_ids
                       WHERE entity_type='match' AND provider IN ('pitchapi','opta') AND is_current"""
        if mids is not None:
            statement += " AND entity_id=ANY(%s)"
        if lock:
            statement += " ORDER BY entity_id,provider FOR SHARE"
        pitch, opta = set(), set()
        for mid, provider in db.execute(statement, (mids,) if mids is not None else ()):
            (pitch if provider == "pitchapi" else opta).add(mid)
        return pitch, opta

    pitch_mids, opta_mids = _fixture_providers(conn)
    played_against: set[tuple[int, int]] = set()
    for htid, atid in conn.execute(
        "SELECT DISTINCT home_team_id, away_team_id FROM core.matches WHERE home_team_id IS NOT NULL AND away_team_id IS NOT NULL"
    ):
        if htid != atid:
            played_against.add((min(htid, atid), max(htid, atid)))

    # Per-team match lists & dual-provider shared match counts (season >= 2021)
    canon_shared_counts: Counter = Counter()
    canon_amateur_counts: Counter = Counter()
    schedule_versions: dict[int, dict[int, str]] = defaultdict(dict)
    dup_comp_kinds: dict[int, set[str]] = defaultdict(set)
    womens_fixtures: set[int] = set()
    pitch_only_matches_by_key: dict[tuple[date, bool, int], list[tuple[int, int, int | None, int | None]]] = defaultdict(list)
    opta_only_team_matches: dict[int, list[tuple[int, date, bool, int, int | None, int | None]]] = defaultdict(list)

    for mid, mday, htid, atid, hs, as_, msrc, ckind, women, finished, stamp in conn.execute(
        """SELECT m.id, m.match_date, m.home_team_id, m.away_team_id, m.home_score, m.away_score, m.source::text, c.kind::text,
                  c.is_women OR c.gender='women', m.status='finished', m.xmin::text
           FROM core.matches m
           JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
           JOIN core.competitions c ON c.id = cs.competition_id
           WHERE m.season_id >= 2021 AND m.home_team_id IS NOT NULL AND m.away_team_id IS NOT NULL"""
    ):
        is_p = mid in pitch_mids
        is_o = mid in opta_mids
        for tid, is_home, opp in ((htid, True, atid), (atid, False, htid)):
            if tid not in active_teams:
                continue
            schedule_versions[tid][mid] = stamp
            dup_comp_kinds[tid].add(ckind)
            if is_p and is_o:
                canon_shared_counts[tid] += 1
            elif is_o and msrc == "opta" and tid in team_pitch_keys:
                canon_amateur_counts[tid] += 1
            # An Opta-only game on a hijacked club can belong to the side we are about to detach.
            if women and (is_p or tid not in team_pitch_keys or tid not in team_opta_keys):
                womens_fixtures.add(tid)
            if not finished or mday is None or hs is None or as_ is None:
                continue
            if is_p and not is_o and tid in team_pitch_keys:
                pitch_only_matches_by_key[(mday, is_home, opp)].append((tid, mid, hs, as_))
            elif is_o and not is_p and tid in team_opta_keys and tid not in team_pitch_keys:
                opta_only_team_matches[tid].append((mid, mday, is_home, opp, hs, as_))

    opta_only_tids = sorted(
        tid for tid in active_teams if tid in team_opta_keys and tid not in team_pitch_keys
    )
    pitch_canon_tids = sorted(
        tid for tid in active_teams if tid in team_pitch_keys
    )

    # PN-55: Exclude BOTH endpoints of any Stage 2 team merge touching marked archive/cup editions,
    # open_matchday/archive sources, or protected attested/side-corrected/OMD matches!
    archive_or_omd_tids = {
        r[0]
        for r in conn.execute(
            """SELECT DISTINCT tid FROM (
                 SELECT m.home_team_id AS tid
                 FROM core.matches m
                 JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                 WHERE m.home_team_id IS NOT NULL
                   AND (cs.archive_key IS NOT NULL OR cs.cup_key IS NOT NULL
                        OR m.source::text IN ('open_matchday', 'archive') OR m.id = ANY(%s))
                 UNION
                 SELECT m.away_team_id AS tid
                 FROM core.matches m
                 JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                 WHERE m.away_team_id IS NOT NULL
                   AND (cs.archive_key IS NOT NULL OR cs.cup_key IS NOT NULL
                        OR m.source::text IN ('open_matchday', 'archive') OR m.id = ANY(%s))
               ) t""",
            (sorted(omd_or_attest_mids), sorted(omd_or_attest_mids)),
        )
    }

    def womens_team(tid, name):
        return active_teams[tid]["women"] or tid in womens_fixtures or bool(_WOMENS_NAME_RE.search(name or ""))

    from .reep import team_age_band_from_names

    def _teams_trait_compatible(dup_tid: int, canon_tid: int) -> bool:
        if dup_tid in archive_or_omd_tids or canon_tid in archive_or_omd_tids:
            return False
        if (min(dup_tid, canon_tid), max(dup_tid, canon_tid)) in played_against:
            return False
        d = active_teams[dup_tid]
        c = active_teams[canon_tid]
        if d["is_national"] != c["is_national"]:
            return False
        if not d["is_national"] and d["country"] and c["country"] and d["country"] != c["country"]:
            return False
        c_ref_name = c["pitch_spelling"] or c["name"] or ""
        band = team_age_band_from_names(d["all_names"])
        if band is None or band != team_age_band_from_names(c["all_names"]):
            return False
        return womens_team(dup_tid, d["name"]) == womens_team(canon_tid, c_ref_name)

    # Method 1: Multi-pass schedule overlap.
    team_merge_map: dict[int, tuple[int, str, bool, int]] = {}  # dup_tid -> (canon_tid, method, reclaim_opta, overlap)
    claimed_canon_teams: set[int] = set()

    for _pass in range(3):
        votes_mids_by_dup = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
        for dup_tid in opta_only_tids:
            if dup_tid in team_merge_map:
                continue
            for omid, mday, is_home, opp_tid, hs, as_ in opta_only_team_matches.get(dup_tid, ()):
                mapped_opp = team_merge_map[opp_tid][0] if opp_tid in team_merge_map else opp_tid
                for delta in (0, -1, 1, -2, 2):
                    for canon_tid, pmid, p_hs, p_as in pitch_only_matches_by_key.get((mday + timedelta(days=delta), is_home, mapped_opp), ()):
                        if canon_tid in claimed_canon_teams:
                            continue
                        if (hs, as_) != (p_hs, p_as):
                            continue
                        if not _teams_trait_compatible(dup_tid, canon_tid):
                            continue
                        if canon_tid in team_opta_keys and canon_shared_counts[canon_tid] > 0:
                            # Never hijack a working canonical club that already shares PitchAPI+Opta matches!
                            continue
                        votes_mids_by_dup[dup_tid][canon_tid][omid].add(pmid)

        candidates_ranked = []
        for dup_tid, cand_sets in votes_mids_by_dup.items():
            counts = sorted(((_shared_fixture_count(mids), cid) for cid, mids in cand_sets.items()), reverse=True)
            best_cnt, best_canon = counts[0]
            second_cnt = counts[1][0] if len(counts) > 1 else 0
            if second_cnt > 0 and best_cnt < 2 * second_cnt:
                continue
            reclaim = best_canon in team_opta_keys
            if reclaim:
                if best_cnt < 2 or best_cnt <= canon_amateur_counts.get(best_canon, 0):
                    continue
            else:
                if best_cnt < 2:
                    dname = active_teams[dup_tid]["name"] or ""
                    if not any(_names_compatible(dname, cn) for cn in active_teams[best_canon]["all_names"]):
                        continue
            candidates_ranked.append((-best_cnt, dup_tid, best_canon, reclaim))

        if not candidates_ranked:
            break
        candidates_ranked.sort()
        for neg_cnt, dup_tid, canon_tid, reclaim in candidates_ranked:
            if canon_tid in claimed_canon_teams:
                continue
            team_merge_map[dup_tid] = (canon_tid, "schedule_hijack" if reclaim else "schedule_overlap", reclaim, -neg_cnt)
            claimed_canon_teams.add(canon_tid)

    # Method 2: Strict 1-to-1 same-country name match for remaining unlinked PitchAPI clubs (NEVER hijack!)
    unlinked_pitch_by_key: dict[tuple[bool, str | None, str], set[int]] = defaultdict(set)
    unlinked_pitch_by_core: dict[tuple[bool, str | None, str], list[tuple[int, frozenset[str]]]] = defaultdict(list)
    for canon_tid in pitch_canon_tids:
        if canon_tid in claimed_canon_teams or canon_tid in team_opta_keys:
            continue
        c = active_teams[canon_tid]
        cc = None if c["is_national"] else c["country"]
        if not c["is_national"] and not cc:
            continue
        for cname in c["all_names"]:
            ckeys, ccore, cforms = _name_keys(cname)
            for k in ckeys:
                unlinked_pitch_by_key[(c["is_national"], cc, k)].add(canon_tid)
            if ccore:
                unlinked_pitch_by_core[(c["is_national"], cc, ccore)].append((canon_tid, cforms))

    canon_to_name_dups: dict[int, set[int]] = defaultdict(set)
    for dup_tid in opta_only_tids:
        if dup_tid in team_merge_map:
            continue
        d = active_teams[dup_tid]
        cc = None if d["is_national"] else d["country"]
        if not d["is_national"] and not cc:
            continue
        dkeys, dcore, dforms = _name_keys(d["name"] or "")
        hits: set[int] = set()
        for k in dkeys:
            hits.update(unlinked_pitch_by_key.get((d["is_national"], cc, k), ()))
        if dcore:
            for cid, cforms in unlinked_pitch_by_core.get((d["is_national"], cc, dcore), ()):
                forms_ok = (
                    dforms - _GENERIC_CLUB_FORMS == cforms - _GENERIC_CLUB_FORMS
                    and (dforms <= cforms or cforms <= dforms)
                )
                if forms_ok:
                    hits.add(cid)
        valid = {
            cid for cid in hits
            if cid not in claimed_canon_teams
            and _teams_trait_compatible(dup_tid, cid)
            and not (dup_comp_kinds.get(dup_tid) == {"cup"} and cid in tier3_team_ids)
        }
        if len(valid) == 1:
            cid = next(iter(valid))
            canon_to_name_dups[cid].add(dup_tid)

    for canon_tid, claimants in canon_to_name_dups.items():
        if len(claimants) == 1:
            team_merge_map[next(iter(claimants))] = (canon_tid, "exact_name_country", False, 0)

    summary["teams_found"] = len(team_merge_map)
    summary["teams_hijacked_found"] = sum(1 for _c, _m, rec, _ov in team_merge_map.values() if rec)
    for dup_tid, (canon_tid, method, reclaim, overlap) in sorted(
        team_merge_map.items(), key=lambda x: (-int(x[1][2]), -x[1][3], x[0])
    )[:200]:
        summary["sample_teams"].append({
            "dup_tid": dup_tid,
            "dup_name": active_teams[dup_tid]["name"],
            "dup_country": active_teams[dup_tid]["country"],
            "canon_tid": canon_tid,
            "canon_key": team_pitch_keys.get(canon_tid),
            "canon_name": active_teams[canon_tid]["name"],
            "canon_pitch_spelling": active_teams[canon_tid]["pitch_spelling"],
            "method": method,
            "reclaim_opta": reclaim,
            "overlap_matches": overlap,
            "canon_amateur_opta_matches": canon_amateur_counts.get(canon_tid, 0),
        })

    if not dry_run and team_merge_map:
        t_s = time.monotonic()
        dup_tids_all = sorted(team_merge_map)
        isolated_amateur_mids: list[tuple[int, int]] = []

        # Beat 1 (core + ops): short per-club transactions (minimizes lock hold time against live vega-v2-worker!)
        merged_dup_tids: list[int] = []
        for dup_tid in dup_tids_all:
            canon_tid, _method, reclaim, _overlap = team_merge_map[dup_tid]
            dup_info = active_teams[dup_tid]
            canon_info = active_teams[canon_tid]
            dup_name = dup_info["name"]
            old_canon_name = canon_info["name"]

            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL lock_timeout = '10s'")
                    cur.execute("SET LOCAL vega.allow_history_delete = 'on'")
                    # Astra R3 P0-9: Lock ALL descendant core.matches (matches BEFORE teams to match Store.save_matches
                    # lock order!) -> core.teams FOR UPDATE (looping if a new match arrived before team lock) ->
                    # affected competition_seasons FOR SHARE, holding ALL locks through guard & reparenting!
                    pair = sorted((dup_tid, canon_tid))
                    locked_s2_mids: set[int] = set()
                    while True:
                        new_s2_mids = [
                            mid for mid, in cur.execute(
                                "SELECT id FROM core.matches WHERE home_team_id = ANY(%s) OR away_team_id = ANY(%s) ORDER BY id",
                                (pair, pair),
                            ) if mid not in locked_s2_mids
                        ]
                        if new_s2_mids:
                            cur.execute(
                                "SELECT id FROM core.matches WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
                                (new_s2_mids,),
                            )
                            locked_s2_mids.update(new_s2_mids)
                        current = _club_identities(cur, pair)
                        after_s2_mids = {
                            mid for mid, in cur.execute(
                                "SELECT id FROM core.matches WHERE home_team_id = ANY(%s) OR away_team_id = ANY(%s)",
                                (pair, pair),
                            )
                        }
                        if after_s2_mids <= locked_s2_mids:
                            break
                    if current != {dup_tid: dup_info, canon_tid: canon_info}:
                        continue
                    if _method.startswith("schedule_"):
                        # The two clubs still have the same names, but a corrected
                        # score or a retired match key can invalidate their votes.
                        planned = schedule_versions[dup_tid] | schedule_versions[canon_tid]
                        ids = sorted(after_s2_mids)
                        live = dict(cur.execute(
                            """SELECT id, xmin::text FROM core.matches WHERE id=ANY(%s) AND season_id>=2021
                                 AND home_team_id IS NOT NULL AND away_team_id IS NOT NULL""", (ids,),
                        ).fetchall())
                        if live != planned or _fixture_providers(cur, ids, lock=True) != (
                            pitch_mids.intersection(ids), opta_mids.intersection(ids)
                        ):
                            continue
                    if locked_s2_mids:
                        cur.execute(
                            """SELECT id FROM core.competition_seasons
                               WHERE id IN (SELECT competition_season_id FROM core.matches WHERE id = ANY(%s))
                               ORDER BY id FOR SHARE""",
                            (sorted(locked_s2_mids),),
                        )
                    if cur.execute(
                        """SELECT EXISTS (
                             SELECT 1 FROM core.matches m
                             JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                             WHERE (m.home_team_id = ANY(%s) OR m.away_team_id = ANY(%s))
                               AND (
                                 (m.home_team_id = ANY(%s) AND m.away_team_id = ANY(%s))
                                 OR cs.archive_key IS NOT NULL OR cs.cup_key IS NOT NULL
                                 OR m.source::text IN ('open_matchday', 'archive')
                                 OR m.id = ANY(%s)
                                 OR EXISTS (SELECT 1 FROM core.archive_match_attestations a WHERE a.match_id = m.id)
                                 OR EXISTS (SELECT 1 FROM core.team_side_corrections t WHERE t.match_id = m.id)
                               )
                           )""",
                        (pair, pair, pair, pair, sorted(_OMD_PROTECTED_IDS)),
                    ).fetchone()[0]:
                        continue
                    merged_dup_tids.append(dup_tid)
                    am_editions: set[int] = set()

                    if reclaim:
                        # Isolate any genuine amateur/women Opta-only matches (>= 2021) on canon_tid onto a clean separate team row
                        amateur_rows = cur.execute(
                            """SELECT m.id, m.season_id, m.competition_season_id, c.name, c.is_women OR c.gender='women'
                               FROM core.matches m
                               JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                               JOIN core.competitions c ON c.id = cs.competition_id
                               WHERE m.season_id >= 2021
                                 AND (m.home_team_id = %s OR m.away_team_id = %s)
                                 AND m.source = 'opta'
                                 AND NOT EXISTS (
                                   SELECT 1 FROM core.provider_ids pa
                                   WHERE pa.entity_type = 'match' AND pa.provider = 'pitchapi' AND pa.entity_id = m.id
                                 )""",
                            (canon_tid, canon_tid),
                        ).fetchall()
                        old_opta_key = team_opta_keys.get(canon_tid)
                        if amateur_rows and old_opta_key:
                            all_womens = all(women or _womens_competition(name or "") for *_, name, women in amateur_rows)
                            am_name = old_canon_name or f"Detached {old_opta_key}"
                            if all_womens and not _WOMENS_NAME_RE.search(am_name):
                                am_name = f"{am_name} Women"
                            amateur_tid = cur.execute(
                                """INSERT INTO core.teams(name, country_code, is_national, is_women, gender)
                                   VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                                (am_name, canon_info["country"], canon_info["is_national"], all_womens,
                                 "women" if all_womens else "men"),
                            ).fetchone()[0]
                            moved_t_keys = [
                                str(r[0])
                                for r in cur.execute(
                                    "UPDATE core.provider_ids SET entity_id = %s, updated_at = now() WHERE entity_type = 'team' AND provider = 'opta' AND entity_id = %s AND is_current RETURNING provider_key",
                                    (amateur_tid, canon_tid),
                                ).fetchall()
                            ]
                            from .reep import rebind_reep_link_key

                            for tk_m in moved_t_keys:
                                rebind_reep_link_key(
                                    cur, "team", "opta", tk_m, amateur_tid, is_current=True, reason="team_unhijacked",
                                )
                            am_by_season: dict[int, list[int]] = defaultdict(list)
                            for mid, sid, ed_id, *_ in amateur_rows:
                                am_by_season[sid].append(mid)
                                isolated_amateur_mids.append((sid, mid))
                                if ed_id:
                                    am_editions.add(ed_id)
                            # The published wins still name the original team.
                            # Check coverage while its locked games still do too.
                            rebuild_am = filter_safe_rebuild_editions(conn, am_editions, agg_conn=agg_target)
                            _repoint_team_on_matches(cur, canon_tid, amateur_tid, am_by_season)
                            for ed_id in sorted(am_editions):
                                cur.execute(
                                    "INSERT INTO core.team_seasons(team_id, competition_season_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                                    (amateur_tid, ed_id),
                                )
                                if not cur.execute(
                                    "SELECT 1 FROM core.matches WHERE competition_season_id = %s AND %s IN (home_team_id, away_team_id) LIMIT 1",
                                    (ed_id, canon_tid),
                                ).fetchone():
                                    cur.execute(
                                        "DELETE FROM core.team_seasons WHERE team_id = %s AND competition_season_id = %s",
                                        (canon_tid, ed_id),
                                    )
                            summary["teams_amateur_isolated"] += 1
                        else:
                            del_t_keys = [
                                str(r[0])
                                for r in cur.execute(
                                    "DELETE FROM core.provider_ids WHERE entity_type = 'team' AND provider = 'opta' AND entity_id = %s AND is_current RETURNING provider_key",
                                    (canon_tid,),
                                ).fetchall()
                            ]
                            from .reep import rebind_reep_link_key

                            for tk_d in del_t_keys:
                                rebind_reep_link_key(
                                    cur, "team", "opta", tk_d, None, is_current=False, reason="team_unhijack_deleted",
                                )
                        if old_canon_name and old_canon_name != dup_name:
                            cur.execute(
                                """DELETE FROM core.entity_names
                                   WHERE entity_type = 'team' AND entity_id = %s
                                     AND kind = 'official' AND source = 'opta' AND name = %s""",
                                (canon_tid, old_canon_name),
                            )
                        summary["teams_unhijacked"] += 1
                    elif old_canon_name and dup_name and old_canon_name != dup_name:
                        cur.execute(
                            """INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source)
                               VALUES ('team', %s, %s, %s, 'source_spelling', 'pitchapi') ON CONFLICT DO NOTHING""",
                            (canon_tid, old_canon_name, team_name_key(old_canon_name)),
                        )

                    # Restore/promote real Opta name on canon_tid and enrich NULL metadata (preserve crest!)
                    women = womens_team(dup_tid, dup_name)
                    cur.execute(
                        """UPDATE core.teams c
                           SET name = coalesce(%s, c.name),
                               country_code = coalesce(c.country_code, d.country_code),
                               is_women = %s, gender = %s,
                               updated_at = now()
                           FROM core.teams d
                           WHERE c.id = %s AND d.id = %s""",
                        (dup_name, women, "women" if women else "men", canon_tid, dup_tid),
                    )
                    if dup_name:
                        cur.execute(
                            """INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source)
                               VALUES ('team', %s, %s, %s, 'official', 'opta') ON CONFLICT DO NOTHING""",
                            (canon_tid, dup_name, team_name_key(dup_name)),
                        )

                    # Move provider_ids (preserving historical is_current=false keys!) & entity_names
                    _rebind_provider_ids(cur, "team", dup_tid, canon_tid)
                    _merge_entity_names(cur, "team", dup_tid, canon_tid)

                    # Indexed per-match repointing (O(log N) on core.matches + all 25 per-match tables)
                    dup_match_rows = cur.execute(
                        "SELECT id, season_id, competition_season_id FROM core.matches WHERE home_team_id = %s OR away_team_id = %s",
                        (dup_tid, dup_tid),
                    ).fetchall()
                    by_season: dict[int, list[int]] = defaultdict(list)
                    for mid, sid, ed_id in dup_match_rows:
                        by_season[sid].append(mid)
                    _repoint_team_on_matches(cur, dup_tid, canon_tid, by_season)

                    _merge_team_history(cur, dup_tid, canon_tid)

                    cur.execute("DELETE FROM ops.dirty_scopes WHERE team_id = %s", (dup_tid,))

                    # Mark merged_into (094_team_merges.sql, flatten chains, never DELETE core.teams)
                    cur.execute(
                        "UPDATE core.teams SET merged_into = %s, updated_at = now() WHERE id = %s OR merged_into = %s",
                        (canon_tid, dup_tid, dup_tid),
                    )
                    _rebind_reep_links_safe(cur, "team", int(dup_tid), int(canon_tid), reason="team_merged")
                    # A later identity refusal must leave this committed club
                    # visible even after its old identity disappears from the scan.
                    editions = {ed for _, sid, ed in dup_match_rows if sid >= 2025}
                    moved = {mid for mid, *_ in dup_match_rows}
                    clubs = {canon_tid}
                    rebuild = set(filter_safe_rebuild_editions(conn, editions, agg_conn=agg_target))
                    if am_editions:
                        editions.update(am_editions)
                        moved.update(mid for mid, *_ in amateur_rows)
                        clubs.add(amateur_tid)
                        rebuild.update(rebuild_am)
                    _mark_entities_changed(conn, editions, clubs, moved, rebuild=rebuild)
                    summary["teams_merged"] += 1

        # Beat 2 (agg): self-healing PK-ordered chunked deadlock-resilient purge of merged-team agg.* rows (PN-77)
        if merged_dup_tids:
            t_agg_rep = purge_merged_team_agg(
                conn, agg_target, team_ids=merged_dup_tids, dry_run=False, rebuild_historical=False,
            )
            summary["agg_rows_deleted"] += int(t_agg_rep.get("rows_deleted", 0))
            if t_agg_rep.get("status") not in ("ok", "skipped_no_privilege"):
                summary["status"] = "incomplete"
        if isolated_amateur_mids:
            from .ownership import (
                _chunked as _agg_chunked,
                _delete_agg_pk_ordered,
                _load_agg_table_pks,
                _run_agg_tx_with_retry,
            )

            elo_pk = _load_agg_table_pks(agg_target).get("team_elo")
            for am_chunk in _agg_chunked(sorted(isolated_amateur_mids), 200):
                a_sids = [x[0] for x in am_chunk]
                a_mids = [x[1] for x in am_chunk]

                def _do_del_elo(pk=elo_pk, s_=a_sids, m_=a_mids):
                    return _delete_agg_pk_ordered(
                        agg_target,
                        sql.Identifier("agg"),
                        sql.Identifier("team_elo"),
                        "e",
                        pk,
                        sql.SQL("(e.season_id, e.match_id) IN (SELECT * FROM unnest(%s::smallint[], %s::integer[]))"),
                        (s_, m_),
                    )

                ok_elo, removed = _run_agg_tx_with_retry(agg_target, _do_del_elo, label="stage2_isolated_amateur_elo")
                if ok_elo:
                    summary["agg_rows_deleted"] += removed
                else:
                    summary["status"] = "incomplete"
        _rlog("stage2_teams_done", merged=summary["teams_merged"], unhijacked=summary["teams_unhijacked"], seconds=round(time.monotonic() - t_s, 1))

    # STAGE 3a: PITCHAPI-VS-PITCHAPI & KEYLESS-ARCHIVE DUPLICATE MATCHES (PN-48)
    # Runs BEFORE Stage 3b so 2-way PitchAPI duplicates unlock blocked Opta matches in the SAME pass!
    v_team_map = {d: c for d, (c, _m, _r, _o) in team_merge_map.items()} if dry_run else {}

    team_name_lookup = dict(conn.execute("SELECT id, name FROM core.teams").fetchall())

    def match_samples(pairs, *, opta_only=False):
        samples = []
        for duplicate, kept, season, rule, old, current in pairs[:40]:
            item = {
                "dup_mid": duplicate, "canon_mid": kept, "season_id": season, "rule": rule,
                "dup_date": str(old[3]), "canon_date": str(current[3]),
                "home_team": team_name_lookup.get(current[4]), "away_team": team_name_lookup.get(current[5]),
            }
            if not opta_only:
                item.update(dup_score=list(old[6:8]), canon_score=list(current[6:8]))
            item.update(dup_status=old[8], canon_status=current[8])
            if opta_only:
                item["canon_score"] = list(current[6:8])
            samples.append(item)
        return samples

    governed_ht_mids = {
        r[0] for r in conn.execute("SELECT match_id FROM core.match_score_selections WHERE score_phase = 'half_time'")
    }
    round_meta = {
        r[0]: (r[1], r[2])
        for r in conn.execute("SELECT id, stage::text, name FROM core.rounds").fetchall()
    }
    unplayed_statuses = {"not_started", "postponed"}
    status_rank = {"finished": 5, "in_play": 4, "awarded": 3, "not_started": 2, "postponed": 1, "canceled": 0, "suspended": 3}

    from .identity_cli import _has_any_score_phase, _score_phases_compatible

    def _empty_date(row):
        return row[10] is None and not _has_any_score_phase(row)

    def _load_match_snapshot(editions=None):
        # PN-55: strictly exclude archive/cup_key editions and open_matchday/archive source rows!
        query = """SELECT m.id, m.season_id, m.competition_season_id, m.match_date, m.home_team_id, m.away_team_id,
                      m.home_score, m.away_score, m.status::text, m.round_id, m.first_finished_at,
                      m.home_score_ht, m.away_score_ht, m.leg,
                      m.home_score_90, m.away_score_90, m.home_score_et, m.away_score_et,
                      m.home_penalty_score, m.away_penalty_score, m.kickoff_at
               FROM core.matches m
               JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
               WHERE m.season_id >= 2021
                 AND cs.archive_key IS NULL AND cs.cup_key IS NULL
                 AND m.source::text NOT IN ('open_matchday', 'archive')"""
        params = ()
        if editions:
            query += " AND m.season_id=ANY(%s::smallint[]) AND m.competition_season_id=ANY(%s)"
            params = (sorted(set(editions.values())), sorted(editions))
        rows = conn.execute(query + " ORDER BY m.id", params).fetchall()
        p_mids, o_mids = _fixture_providers(conn, [row[0] for row in rows] if editions else None)
        incomplete = {virtual_cs_map.get(r[2], r[2]) for r in rows if None in r[3:6]}
        projected = [
            (
                mid, sid, virtual_cs_map.get(ed_id, ed_id), mday, v_team_map.get(htid, htid), v_team_map.get(atid, atid),
                hs, as_, st, rid, fin_at, hs_ht, as_ht, leg, hs_90, as_90, hs_et, as_et, h_pen, a_pen,
            )
            for (
                mid, sid, ed_id, mday, htid, atid, hs, as_, st, rid, fin_at,
                hs_ht, as_ht, leg, hs_90, as_90, hs_et, as_et, h_pen, a_pen, _ko,
            ) in rows if None not in (mday, htid, atid)
        ]
        ko_map = {r[0]: r[20] for r in rows}
        return p_mids, o_mids, projected, ko_map, incomplete

    pitch_mids_now, opta_mids_now, all_m_rows, match_kickoff_map, incomplete = _load_match_snapshot()

    # Group non-(Opta-only) matches by (ed_id, sid, home, away) — skip NULL editions! (Fable P0 #1)
    s3a_groups: dict[tuple[int, int, int, int], list[tuple]] = defaultdict(list)
    for rec in all_m_rows:
        mid = rec[0]
        if rec[2] is None:
            continue
        is_p = mid in pitch_mids_now
        is_o = mid in opta_mids_now
        if is_p or (not is_p and not is_o):
            s3a_groups[(rec[2], rec[1], rec[4], rec[5])].append(rec)

    raw_s3a_components: list[tuple[str, list[tuple]]] = []
    s3a_cand_sid_mids: set[tuple[int, int]] = set()
    same_day_diff_round_cands: list[tuple[tuple, tuple]] = []
    for _gk, grp in sorted(s3a_groups.items()):
        if len(grp) < 2:
            continue
        grp.sort(key=lambda r: (r[3], r[0]))
        n = len(grp)
        # PN-54 (2B Liga Profesional): exact 2-row same-day identical finished FT differing ONLY in regular round_id
        if n == 2:
            r0, r1 = grp[0], grp[1]
            if (
                r0[3] == r1[3]
                and r0[8] == "finished" and r1[8] == "finished"
                and r0[6] is not None and r0[7] is not None
                and (r0[6], r0[7]) == (r1[6], r1[7])
                and _score_phases_compatible(r0, r1)
                and r0[9] is not None and r1[9] is not None and r0[9] != r1[9]
            ):
                rm0 = round_meta.get(r0[9], (None, None))
                rm1 = round_meta.get(r1[9], (None, None))
                both_regular = (
                    rm0[0] == "regular" and rm1[0] == "regular"
                    and not _SAME_DAY_KNOCKOUT_ROUND_RE.search(rm0[1] or "")
                    and not _SAME_DAY_KNOCKOUT_ROUND_RE.search(rm1[1] or "")
                )
                ko0 = match_kickoff_map.get(r0[0])
                ko1 = match_kickoff_map.get(r1[0])
                ko_ok = ko0 is None or ko1 is None or abs((ko0 - ko1).total_seconds()) <= 7200
                if both_regular and ko_ok:
                    same_day_diff_round_cands.append((r0, r1))
                    s3a_cand_sid_mids.add((r0[1], r0[0]))
                    s3a_cand_sid_mids.add((r1[1], r1[0]))
                    continue
        adj: list[list[int]] = [[] for _ in range(n)]
        edge_rule: dict[tuple[int, int], str] = {}
        for i in range(n):
            ri = grp[i]
            for j in range(i + 1, n):
                rj = grp[j]
                # Conflicting non-NULL round_id, leg, or ANY score phase (FT/HT/90/ET/penalties) NEVER form an edge!
                if ri[9] is not None and rj[9] is not None and ri[9] != rj[9]:
                    continue
                if not _score_phases_compatible(ri, rj):
                    continue
                dd = abs((ri[3] - rj[3]).days)
                rule = None
                if dd == 0:
                    rule = "pitch_same_day"
                elif dd <= 2:
                    both_fin = ri[8] == "finished" and rj[8] == "finished"
                    if not both_fin or (ri[6] is not None and ri[7] is not None and (ri[6], ri[7]) == (rj[6], rj[7])):
                        rule = "pitch_close_2d"
                elif n == 2:
                    # Astra P0 #2 & Fable P0 #1: postponed replacement requires POSITIVE fixture identity:
                    # non-NULL equal round_id, replacement dated AFTER postponed row, and NOT finished before postponed date!
                    if (ri[9] is not None and ri[9] == rj[9]
                            and ri[8] == "postponed" and _empty_date(ri)
                            and rj[8] in ("not_started", "in_play", "finished")
                            and (rj[10] is None or rj[10].date() >= ri[3])):
                        rule = "pitch_postponed_replacement"
                if rule:
                    adj[i].append(j)
                    adj[j].append(i)
                    edge_rule[(i, j)] = rule

        visited = [False] * n
        for start in range(n):
            if visited[start] or not adj[start]:
                continue
            comp_idx = []
            stack = [start]
            visited[start] = True
            while stack:
                u = stack.pop()
                comp_idx.append(u)
                for v in adj[u]:
                    if not visited[v]:
                        visited[v] = True
                        stack.append(v)
            comp_recs = [grp[idx] for idx in sorted(comp_idx)]
            comp_rules = {
                edge_rule[(min(a, b), max(a, b))]
                for a in comp_idx for b in adj[a] if a < b
            }
            if "pitch_postponed_replacement" not in comp_rules:
                # Reject date chains spanning > 2 days
                if (max(r[3] for r in comp_recs) - min(r[3] for r in comp_recs)).days > 2:
                    continue
            if not _matching_fixture_reports((r[9], r[13], r[6:8] + r[11:13] + r[14:20]) for r in comp_recs):
                continue
            rule_name = sorted(comp_rules)[0]
            raw_s3a_components.append((rule_name, comp_recs))
            for r in comp_recs:
                s3a_cand_sid_mids.add((r[1], r[0]))

    # Partition-pruned (season_id, match_id) fact counts (Astra P1 #13!)
    s3a_fact_counts: Counter = Counter()
    if s3a_cand_sid_mids:
        cand_pairs = sorted(s3a_cand_sid_mids)
        c_sids = [int(s) for s, _m in cand_pairs]
        c_mids = [int(m) for _s, m in cand_pairs]
        for mid, cnt in conn.execute(
            """WITH cands(sid, mid) AS (
                 SELECT * FROM unnest(%s::smallint[], %s::integer[])
               )
               SELECT c.mid,
                 (SELECT count(*)::int FROM core.lineup_players lp WHERE lp.season_id = c.sid AND lp.match_id = c.mid)
                 + (SELECT count(*)::int FROM core.player_match_stats pms WHERE pms.season_id = c.sid AND pms.match_id = c.mid)
               FROM cands c""",
            (c_sids, c_mids),
        ):
            s3a_fact_counts[mid] = cnt

    # PN-54 (2B Liga Profesional): corroborate same-day differing-regular-round pairs via
    # (ALL played fact families empty on >= 1 side) OR (>= 10 same-side starters on BOTH sides with >= 80% overlap)!
    if same_day_diff_round_cands:
        cand_2b_sid_mids = sorted({(r[1], r[0]) for r0, r1 in same_day_diff_round_cands for r in (r0, r1)})
        played_2b_mids = _find_played_fact_mids(conn, cand_2b_sid_mids)
        starters_by_mid: dict[int, set[tuple[int, int]]] = defaultdict(set)
        for mid, tid, pid in conn.execute(
            """SELECT lp.match_id, lp.team_id, lp.player_id
               FROM unnest(%s::smallint[], %s::integer[]) AS u(sid, mid)
               JOIN core.lineup_players lp ON lp.season_id = u.sid AND lp.match_id = u.mid
               WHERE lp.is_starter IS TRUE AND lp.team_id IS NOT NULL""",
            ([int(s) for s, _m in cand_2b_sid_mids], [int(m) for _s, m in cand_2b_sid_mids]),
        ).fetchall():
            starters_by_mid[mid].add((tid, pid))
        for r0, r1 in same_day_diff_round_cands:
            s0 = starters_by_mid.get(r0[0], set())
            s1 = starters_by_mid.get(r1[0], set())
            facts_one_side = (r0[0] not in played_2b_mids) or (r1[0] not in played_2b_mids)
            starters_match = _starters_match_both_teams(s0, s1, r0[4], r0[5])
            if facts_one_side or starters_match:
                raw_s3a_components.append(("pitch_same_day_result", [r0, r1]))

    postp_probe_pairs = sorted({
        (r[1], r[0])
        for rule_name, comp_recs in raw_s3a_components
        if rule_name == "pitch_postponed_replacement"
        for r in comp_recs
        if r[8] == "postponed"
    })
    postp_played_mids = _find_played_fact_mids(conn, postp_probe_pairs) if postp_probe_pairs else set()

    pitch_dup_pairs: list[tuple[int, int, int, str, tuple, tuple]] = []
    stage3a_dup_mids: set[int] = set()
    for rule_name, comp_recs in raw_s3a_components:
        # Never merge if >1 protected/governed row OR >1 Opta-linked row in component
        if sum(1 for r in comp_recs if r[0] in protected_mids) > 1:
            continue
        if sum(1 for r in comp_recs if r[0] in opta_mids_now) > 1:
            continue
        if rule_name == "pitch_postponed_replacement":
            postp_rows = [r for r in comp_recs if r[8] == "postponed"]
            if len(postp_rows) != 1 or s3a_fact_counts.get(postp_rows[0][0], 0) > 0 or postp_rows[0][0] in postp_played_mids:
                continue
        winner = max(
            comp_recs,
            key=lambda r: (
                1 if r[0] in protected_mids else 0,
                1 if r[0] in opta_mids_now else 0,
                1 if r[0] in pitch_mids_now else 0,
                status_rank.get(r[8], 0),
                s3a_fact_counts.get(r[0], 0),
                1 if r[9] is not None else 0,
                -r[0],
            ),
        )
        for loser in comp_recs:
            if loser[0] == winner[0]:
                continue
            pitch_dup_pairs.append((loser[0], winner[0], winner[1], rule_name, loser, winner))
            stage3a_dup_mids.add(loser[0])

    # Commit Stage 3a-1 (normal PitchAPI dups + 2B Liga Pro) BEFORE evaluating 2A Saudi edition bijection
    # so 2A certifies the exact post-Stage-3a-1 edition multiset (Astra P1 #6)!
    if not dry_run and pitch_dup_pairs:
        t_s3a1 = time.monotonic()
        summary["pitch_dup_matches_merged"] += _execute_match_merges(
            conn, agg_target, pitch_dup_pairs, governed_ht_mids,
            touched_matches, touched_editions, touched_teams, summary,
            adopt_opta_date=False,
        )
        _rlog("stage3a1_pitch_dup_matches_done", merged=summary["pitch_dup_matches_merged"], seconds=round(time.monotonic() - t_s3a1, 1))
        pitch_mids_now, opta_mids_now, all_m_rows, match_kickoff_map, incomplete = _load_match_snapshot()
        stage3a_dup_mids = set()

    # Stage 3a-2 (PN-54 2A Saudi Pro League): edition-level strict bijection T*(T-1) sweep over the complete
    # edition rowset (including any incomplete/NULL-date rows so incomplete editions can NEVER certify!)
    ed_all_rows: dict[int, list[tuple]] = defaultdict(list)
    for rec in all_m_rows:
        if rec[2] is not None and rec[0] not in stage3a_dup_mids:
            ed_all_rows[rec[2]].append(rec)
    ed_total_db_counts: Counter = Counter()
    for raw_ed_id, cnt in conn.execute(
        """SELECT competition_season_id, count(*)::int
           FROM core.matches
           WHERE competition_season_id IS NOT NULL
           GROUP BY 1"""
    ).fetchall():
        eff_ed = virtual_cs_map.get(raw_ed_id, raw_ed_id)
        ed_total_db_counts[eff_ed] += cnt
    stage3a_dups_by_ed: Counter = Counter(
        r[2] for r in all_m_rows if r[0] in stage3a_dup_mids and r[2] is not None
    )
    ed_league_meta = {
        r[0]: (r[1], r[2])
        for r in conn.execute(
            """SELECT cs.id, c.kind::text, c.name
               FROM core.competition_seasons cs
               JOIN core.competitions c ON c.id = cs.competition_id
               WHERE cs.archive_key IS NULL AND cs.cup_key IS NULL"""
        ).fetchall()
    }
    playoff_eds_2a = _find_playoff_editions(conn, list(ed_all_rows.keys())) if ed_all_rows else set()
    ghost_cands_by_ed: dict[int, list[tuple[tuple, tuple]]] = {}
    for ed_id, recs in sorted(ed_all_rows.items()):
        cmeta = ed_league_meta.get(ed_id)
        if not cmeta or cmeta[0] != "league" or ed_id in playoff_eds_2a:
            continue
        # Reject edition in BOTH dry-run AND apply if it contains ANY incomplete row omitted from all_m_rows (O(1) lookup)!
        expected_db_rows = len(recs) + (stage3a_dups_by_ed.get(ed_id, 0) if dry_run else 0)
        if ed_total_db_counts.get(ed_id, 0) != expected_db_rows:
            continue
        by_ha: dict[tuple[int, int], list[tuple]] = defaultdict(list)
        for r in recs:
            by_ha[(r[4], r[5])].append(r)
        ed_pairs: list[tuple[tuple, tuple]] = []
        aborted_ed = False
        for _ha, grp in by_ha.items():
            if len(grp) == 1:
                continue
            if len(grp) != 2:
                aborted_ed = True
                break
            r0, r1 = grp[0], grp[1]

            def _is_ghost_cand(r):
                return (
                    r[0] in pitch_mids_now
                    and r[0] not in opta_mids_now
                    and r[0] not in protected_mids
                    and r[8] in unplayed_statuses
                    and _empty_date(r)
                )

            def _is_keeper_cand(r):
                return _rescheduled_survivor(r[0], r[8], r[6], r[7], pitch_mids_now, opta_mids_now)

            if _is_ghost_cand(r0) and _is_keeper_cand(r1):
                ed_pairs.append((r0, r1))
            elif _is_ghost_cand(r1) and _is_keeper_cand(r0):
                ed_pairs.append((r1, r0))
            else:
                aborted_ed = True
                break
        if aborted_ed or not ed_pairs:
            continue
        # Each accepted group has exactly one survivor for its ordered pair.
        if _complete_home_and_away(by_ha):
            ghost_cands_by_ed[ed_id] = ed_pairs

    by_ed_2a: dict[int, list[tuple]] = defaultdict(list)
    if ghost_cands_by_ed:
        played_ghost_mids = _find_played_fact_mids(conn, [
            (g[1], g[0]) for pairs in ghost_cands_by_ed.values() for g, _ in pairs
        ])
        for ed_id, ed_pairs in sorted(ghost_cands_by_ed.items()):
            if any(g[0] in played_ghost_mids for g, _k in ed_pairs):
                continue
            for g, k in ed_pairs:
                if g[0] in stage3a_dup_mids:
                    continue
                item = (g[0], k[0], k[1], "pitch_rescheduled_ghost", g, k)
                by_ed_2a[ed_id].append(item)
                pitch_dup_pairs.append(item)
                stage3a_dup_mids.add(g[0])

    summary["pitch_dup_matches_found"] = len(pitch_dup_pairs)
    summary["sample_pitch_dup_matches"] = match_samples(pitch_dup_pairs)

    if not dry_run and by_ed_2a:
        t_s3a2 = time.monotonic()
        # Execute Stage 3a-2 per-edition atomically (all-or-nothing per edition under fixture_ed lock!)
        for ed_id_2a, ed_items in sorted(by_ed_2a.items()):
            summary["pitch_dup_matches_merged"] += _execute_match_merges(
                conn, agg_target, ed_items, governed_ht_mids,
                touched_matches, touched_editions, touched_teams, summary,
                adopt_opta_date=False,
            )
        _rlog("stage3a2_saudi_bijection_done", merged=summary["pitch_dup_matches_merged"], seconds=round(time.monotonic() - t_s3a2, 1))
        pitch_mids_now, opta_mids_now, all_m_rows, match_kickoff_map, incomplete = _load_match_snapshot()
        stage3a_dup_mids = set()

    # STAGE 3b: OPTA-VS-PITCHAPI DUPLICATE MATCHES + TIER 5 REGULARITY SWEEP (PN-45/PN-49)
    match_merge_pairs = _cross_provider_pairs(
        conn, pitch_mids_now, opta_mids_now, all_m_rows, protected_mids,
        round_meta, ed_league_meta, incomplete, stage3a_dup_mids,
    )
    used_dup_mids = {row[0] for row in match_merge_pairs}
    summary["matches_found"] = len(match_merge_pairs)
    summary["sample_matches"] = match_samples(match_merge_pairs)

    if not dry_run and match_merge_pairs:
        def recheck_cross_provider():
            # A new equally close fixture can make either side ambiguous,
            # even if neither of the two proposed rows has changed.
            scope = {row[4][2]: row[2] for row in match_merge_pairs}
            pitch, opta, live, _, missing = _load_match_snapshot(scope)
            rounds = {rid: (stage, name) for rid, stage, name in conn.execute(
                "SELECT id, stage::text, name FROM core.rounds WHERE competition_season_id=ANY(%s)", (sorted(scope),),
            )}
            competitions = {ed: (kind, name) for ed, kind, name in conn.execute(
                """SELECT cs.id, c.kind::text, c.name FROM core.competition_seasons cs
                   JOIN core.competitions c ON c.id=cs.competition_id WHERE cs.id=ANY(%s)""", (sorted(scope),),
            )}
            protected = set(_OMD_PROTECTED_IDS) | {mid for mid, in conn.execute(
                """SELECT match_id FROM core.team_side_corrections WHERE match_id=ANY(%(mids)s)
                   UNION ALL SELECT match_id FROM core.archive_match_attestations WHERE match_id=ANY(%(mids)s)
                   UNION ALL SELECT match_id FROM core.match_score_selections WHERE match_id=ANY(%(mids)s)""",
                {"mids": [r[0] for r in live]},
            )}
            current = _cross_provider_pairs(conn, pitch, opta, live, protected, rounds, competitions, missing)
            return {(rule, dup, kept): None for dup, kept, _, rule, _, _ in current}

        t_s = time.monotonic()
        summary["matches_merged"] = _execute_match_merges(
            conn, agg_target, match_merge_pairs, governed_ht_mids,
            touched_matches, touched_editions, touched_teams, summary,
            adopt_opta_date=True, require_opta_to_pitchapi=True, recheck_league=recheck_cross_provider,
        )
        _rlog("stage3b_matches_done", merged=summary["matches_merged"], seconds=round(time.monotonic() - t_s, 1))
        pitch_mids_now, opta_mids_now, all_m_rows, match_kickoff_map, incomplete = _load_match_snapshot()
        used_dup_mids = set()

    # STAGE 3c: OPTA-VS-OPTA SUPERSEDED GHOST MATCHES (PN-54 / PN-56i / PN-68: Magyar Kupa / FA Cup / Slovenian Cup)
    # Requires:
    #   (A) verified withdrawal from a COMPLETE edition-certified opta_fixtures snapshot
    #       (schema >= {match_id, competition, season}, covering ALL non-ghost DB Opta matches of ed_id) AND age > 3d, OR
    #   (B) non-friendly AND age >= 7d (and kickoff_at <= now() - 7d if set) AND
    #       (positively equal non-NULL stage in core.rounds OR BOTH round_id IS NULL)!
    fx_keys_by_ed: dict[int, set[str]] = defaultdict(set)
    if opta_fixtures_path is not None and Path(opta_fixtures_path).exists():
        import pyarrow.parquet as pq
        pf_fx = pq.ParquetFile(opta_fixtures_path)
        fx_cols = set(pf_fx.schema_arrow.names)
        if {"match_id", "competition", "season"}.issubset(fx_cols):
            opta_comp_id_by_code = dict(conn.execute(
                """SELECT provider_key, entity_id FROM core.provider_ids
                   WHERE entity_type = 'competition' AND provider = 'opta'"""
            ))
            ed_id_by_comp_season: dict[tuple[int, int], int] = {}
            for raw_ed_id, cid, sid in conn.execute(
                "SELECT id, competition_id, season_id FROM core.competition_seasons"
            ).fetchall():
                eff_ed = virtual_cs_map.get(raw_ed_id, raw_ed_id)
                ed_id_by_comp_season[(cid, sid)] = eff_ed
            expected_fx = pf_fx.metadata.num_rows
            read_fx = 0
            read_cols = ["match_id", "competition", "season"] + (["match_date"] if "match_date" in fx_cols else [])
            has_mday_col = "match_date" in fx_cols
            for batch in pf_fx.iter_batches(batch_size=50_000, columns=read_cols):
                read_fx += batch.num_rows
                mids_col = batch.column(0).to_pylist()
                comps_col = batch.column(1).to_pylist()
                seas_col = batch.column(2).to_pylist()
                mdays_col = batch.column(3).to_pylist() if has_mday_col else None
                for i in range(batch.num_rows):
                    mkey = safe_str(mids_col[i])
                    ccode = safe_str(comps_col[i])
                    sraw = safe_str(seas_col[i])
                    if not mkey or not ccode:
                        continue
                    cid = opta_comp_id_by_code.get(ccode)
                    if cid is None:
                        continue
                    mday = parse_date(mdays_col[i]) if mdays_col is not None else None
                    sid = resolve_season_id(ccode, sraw, mday)
                    if sid is None:
                        continue
                    ed_hit = ed_id_by_comp_season.get((cid, sid))
                    if ed_hit is not None:
                        fx_keys_by_ed[ed_hit].add(mkey)
            if read_fx != expected_fx:
                raise RuntimeError(f"TRUNCATED_OPTA_FIXTURES_PARQUET: read {read_fx} != metadata {expected_fx}")

    opta_key_by_mid = {}
    db_opta_keys_by_ed: dict[int, set[str]] = defaultdict(set)
    if fx_keys_by_ed:
        for raw_ed_id, okey, mid in conn.execute(
            """SELECT m.competition_season_id, pi.provider_key, m.id
               FROM core.matches m JOIN core.provider_ids pi ON pi.entity_id = m.id
               WHERE pi.entity_type = 'match' AND pi.provider = 'opta' AND pi.is_current"""
        ):
            if mid in stage3a_dup_mids or mid in used_dup_mids:
                continue
            opta_key_by_mid[mid] = okey
            db_opta_keys_by_ed[virtual_cs_map.get(raw_ed_id, raw_ed_id)].add(okey)

    s3c_groups: dict[tuple[int, int, int, int], list[tuple]] = defaultdict(list)
    for rec in all_m_rows:
        mid = rec[0]
        if rec[2] is None or mid in stage3a_dup_mids or mid in used_dup_mids:
            continue
        if mid in opta_mids_now and mid not in pitch_mids_now:
            s3c_groups[(rec[2], rec[1], rec[4], rec[5])].append(rec)

    struct_s3c_cands: list[tuple[int, tuple, tuple, bool]] = []
    friendlies = _friendly_editions(conn, {key[0] for key, rows in s3c_groups.items() if len(rows) == 2})
    ed_ghost_keys: dict[int, set[str]] = defaultdict(set)
    for (ed_id, _sid, _ht, _at), grp in sorted(s3c_groups.items()):
        if len(grp) != 2:
            continue
        r0, r1 = grp[0], grp[1]
        if abs((r0[3] - r1[3]).days) > 1:
            continue
        if not _score_phases_compatible(r0, r1):
            continue

        def _is_opta_ghost(r):
            return (
                r[0] not in protected_mids
                and r[8] in unplayed_statuses
                and _empty_date(r)
            )

        def _is_opta_finished(r):
            return r[8] == "finished" and r[6] is not None and r[7] is not None

        if _is_opta_ghost(r0) and _is_opta_finished(r1):
            ghost, keeper = r0, r1
        elif _is_opta_ghost(r1) and _is_opta_finished(r0):
            ghost, keeper = r1, r0
        else:
            continue
        g_okey = opta_key_by_mid.get(ghost[0])
        if g_okey:
            ed_ghost_keys[ed_id].add(g_okey)
        struct_s3c_cands.append((ed_id, ghost, keeper, ed_id in friendlies))

    # Certify edition coverage ONLY when opta_fixtures_path covers ALL non-ghost DB Opta matches of ed_id
    # (and at least max(2, len(db_opta_keys_ed) - len(ed_ghost_keys)) when len(db_opta_keys_ed) >= 2).
    certified_fx_keys_by_ed: dict[int, set[str]] = {}
    if fx_keys_by_ed:
        for ed_id in {ed for ed, _g, _k, _f in struct_s3c_cands}:
            fx_keys_ed = fx_keys_by_ed.get(ed_id)
            if not fx_keys_ed:
                continue
            db_opta_keys_ed = db_opta_keys_by_ed.get(ed_id, set())
            ghost_keys_ed = ed_ghost_keys.get(ed_id, set())
            non_ghost_db_keys = db_opta_keys_ed - ghost_keys_ed
            if not non_ghost_db_keys.issubset(fx_keys_ed):
                continue
            if len(db_opta_keys_ed) >= 2 and len(fx_keys_ed) < max(2, len(db_opta_keys_ed) - len(ghost_keys_ed)):
                continue
            certified_fx_keys_by_ed[ed_id] = fx_keys_ed

    raw_s3c_cands: list[tuple[tuple, tuple]] = []
    s3c_probe_sid_mids: list[tuple[int, int]] = []
    opta_3c_withdrawn_mids: set[int] = set()
    now_utc_3c = datetime.now(timezone.utc)
    today_3c = now_utc_3c.date()
    for ed_id, ghost, keeper, is_friendly in struct_s3c_cands:
        age_days = (today_3c - ghost[3]).days
        g_ko = match_kickoff_map.get(ghost[0])
        ko_past_7d = (g_ko is None) or ((now_utc_3c - g_ko).total_seconds() >= 7 * 86400)
        g_okey = opta_key_by_mid.get(ghost[0])
        k_okey = opta_key_by_mid.get(keeper[0])
        g_stage = round_meta.get(ghost[9], (None,))[0] if ghost[9] is not None else None
        k_stage = round_meta.get(keeper[9], (None,))[0] if keeper[9] is not None else None
        stages_compatible = g_stage is None or k_stage is None or g_stage == k_stage
        same_known_stage = g_stage is not None and k_stage is not None and g_stage == k_stage
        both_unrounded = ghost[9] is None and keeper[9] is None
        cert_fx_keys = certified_fx_keys_by_ed.get(ed_id)
        ghost_withdrawn = (
            cert_fx_keys is not None
            and g_okey is not None
            and k_okey is not None
            and g_okey not in cert_fx_keys
            and k_okey in cert_fx_keys
        )
        qual_stage_7d = bool(not is_friendly and age_days >= 7 and ko_past_7d and (same_known_stage or both_unrounded))
        qual_withdrawn_3d = bool(ghost_withdrawn and age_days > 3 and stages_compatible)
        if not (qual_withdrawn_3d or qual_stage_7d):
            continue
        if qual_withdrawn_3d and not qual_stage_7d:
            opta_3c_withdrawn_mids.add(ghost[0])
        raw_s3c_cands.append((ghost, keeper))
        s3c_probe_sid_mids.append((ghost[1], ghost[0]))

    opta_vs_opta_pairs: list[tuple[int, int, int, str, tuple, tuple]] = []
    if raw_s3c_cands:
        played_3c = _find_played_fact_mids(conn, s3c_probe_sid_mids)
        for ghost, keeper in raw_s3c_cands:
            if ghost[0] in played_3c:
                continue
            opta_vs_opta_pairs.append((ghost[0], keeper[0], keeper[1], "opta_vs_opta_superseded_ghost", ghost, keeper))

    summary["opta_vs_opta_matches_found"] = len(opta_vs_opta_pairs)
    summary["sample_opta_vs_opta_matches"] = match_samples(opta_vs_opta_pairs, opta_only=True)
    stage3c_dup_mids: set[int] = {d for d, *_ in opta_vs_opta_pairs} if dry_run else set()
    if not dry_run and opta_vs_opta_pairs:
        t_s3c = time.monotonic()
        summary["opta_vs_opta_matches_merged"] = _execute_match_merges(
            conn, agg_target, opta_vs_opta_pairs, governed_ht_mids,
            touched_matches, touched_editions, touched_teams, summary,
            adopt_opta_date=False,
            opta_3c_fx_keys_by_ed=dict(fx_keys_by_ed),
            opta_3c_withdrawn_mids=opta_3c_withdrawn_mids,
        )
        _rlog("stage3c_opta_vs_opta_done", merged=summary["opta_vs_opta_matches_merged"], seconds=round(time.monotonic() - t_s3c, 1))
        pitch_mids_now, opta_mids_now, all_m_rows, match_kickoff_map, incomplete = _load_match_snapshot()

    # Audit any remaining close pairs (same season/home/away within ±2d) NOT covered by Stage 3a, 3b, or 3c (PN-68)
    excluded_close_mids = stage3a_dup_mids | used_dup_mids | stage3c_dup_mids
    post_by_teams: dict[tuple[int, int, int], list[tuple]] = defaultdict(list)
    for rec in all_m_rows:
        if rec[0] in excluded_close_mids:
            continue
        post_by_teams[(rec[1], rec[4], rec[5])].append(rec)
    unmatched_close = []
    for (sid, htid, atid), rem in post_by_teams.items():
        if len(rem) < 2:
            continue
        rem.sort(key=lambda r: (r[3], r[0]))
        for i in range(len(rem)):
            for j in range(i + 1, len(rem)):
                if abs((rem[i][3] - rem[j][3]).days) <= 2:
                    unmatched_close.append({
                        "season_id": sid,
                        "mid_a": rem[i][0],
                        "mid_b": rem[j][0],
                        "date_a": str(rem[i][3]),
                        "date_b": str(rem[j][3]),
                        "ed_a": rem[i][2],
                        "ed_b": rem[j][2],
                        "home_team": team_name_lookup.get(htid),
                        "away_team": team_name_lookup.get(atid),
                        "a_providers": [p for p, s in (("pitchapi", pitch_mids_now), ("opta", opta_mids_now)) if rem[i][0] in s],
                        "b_providers": [p for p, s in (("pitchapi", pitch_mids_now), ("opta", opta_mids_now)) if rem[j][0] in s],
                    })
    summary["unmatched_close_pairs_count"] = len(unmatched_close)
    summary["unmatched_close_pairs_sample"] = unmatched_close[:20]

    # Retry-safe self-healing (Astra R5 P0-4 + Astra P1 match_calc_retry):
    # 1. Drain any pending durable _fixture_agg_pending journals (even when 0 new merges were found on retry!).
    # 2. Purge any stale agg.match_grade_arrivals marker on recently merged matches!
    if not dry_run and can_del_agg:
        _drain_fixture_agg_pending(conn, agg_target, summary)
        recent_redir = conn.execute(
            """SELECT r.match_id, max(r.merged_at)
               FROM core.match_redirects r
               JOIN core.matches m ON m.id = r.match_id
               WHERE m.season_id >= 2025 AND r.merged_at >= now() - interval '7 days'
               GROUP BY 1"""
        ).fetchall()
        if recent_redir:
            with agg_target.transaction():
                res_arr = agg_target.execute(
                    """DELETE FROM agg.match_grade_arrivals a
                       USING unnest(%s::integer[], %s::timestamptz[]) AS r(mid, merged_at)
                       WHERE a.season_id >= 2025
                         AND a.match_id = r.mid
                         AND (
                           a.stats_at <= r.merged_at + interval '1 second'
                           OR a.players <> (
                             SELECT count(*)::int FROM core.player_match_stats pms
                             WHERE pms.season_id = a.season_id AND pms.match_id = a.match_id
                           )
                         )""",
                    ([r[0] for r in recent_redir], [r[1] for r in recent_redir]),
                )
                summary["agg_rows_deleted"] += res_arr.rowcount or 0

    if not dry_run:
        _mark_entities_changed(
            conn, touched_editions, touched_teams, touched_matches,
            rebuild=filter_safe_rebuild_editions(conn, touched_editions, agg_conn=agg_target),
        )

    # Self-healing PN-73 sweep for any already-merged team_id rows stranded in FK-free Migration-188 tables
    mig188_sw = _sweep_merged_team_mig188_refs(conn, dry_run=dry_run)
    summary["mig188_team_rows_repointed"] = int(mig188_sw.get("rows_repointed", 0))

    return summary


def _rebind_reep_links_safe(cur, entity_type: str, loser_id: int, survivor_id: int, *, reason: str = "entity_merged") -> None:
    """Call Track C's `rebind_reep_links_on_merge` if present, propagating DB errors cleanly (PN-83 / F07 / P1-2)."""
    try:
        from . import reep as _reep_mod
    except ImportError:
        return
    fn = getattr(_reep_mod, "rebind_reep_links_on_merge", None)
    if fn is not None:
        fn(cur, entity_type, int(loser_id), int(survivor_id), reason=reason)


def _retained_club(team, merged):
    seen = set()
    while team in merged:
        if team in seen:
            return None
        seen.add(team)
        team = merged[team]
    return team


def _club_roots(conn, ids=None, *, lock=False):
    """Resolve a set of clubs, or discover all retired clubs. Omit cycles and missing roots."""
    if ids is not None and not ids:
        return {}
    seeds = "SELECT id FROM core.teams WHERE merged_into IS NOT NULL" if ids is None else "SELECT unnest(%s::integer[])"
    # Lock intermediate clubs too. A review can redirect any link to another
    # survivor while the old and new survivors both remain active.
    rows = dict(conn.execute(
        f"""WITH RECURSIVE wanted(id) AS (
             {seeds}
             UNION
             SELECT t.merged_into FROM core.teams t JOIN wanted w ON w.id=t.id
             WHERE t.merged_into IS NOT NULL
           )
           SELECT t.id, t.merged_into FROM core.teams t JOIN wanted w ON w.id=t.id ORDER BY t.id"""
        + (" FOR SHARE OF t" if lock else ""), () if ids is None else (sorted(ids),)
    ))
    links = {tid: dest for tid, dest in rows.items() if dest is not None}
    requested = links if ids is None else ids
    return {tid: root for tid in requested if (root := _retained_club(tid, links)) in rows}


def _sweep_merged_team_mig188_refs(conn, *, dry_run: bool = False, chunk_size: int = 100) -> dict:
    """Self-healing PK-pruned sweep aligning merged `team_id` rows across all 9 FK-free Migration-188 tables (PN-73 / Residual #1).

    Locks `core.matches ORDER BY id FOR NO KEY UPDATE` in 100-match chunks and ONLY repoints rows when the
    resolved active root survivor actually participates (`home_team_id` or `away_team_id`) in that match.
    Never triggers a full scan on `core.match_actions` and never alters `core.matches` or archive/cup boundaries.
    """
    from .catalog import UNINDEXED_MIG188_TEAM_TABLES

    summary = {"status": "ok", "dry_run": dry_run, "matches_scanned": 0, "rows_repointed": 0, "by_table": {}}
    root_map = _club_roots(conn)
    if not root_map:
        return summary

    merged_tids = sorted(root_map.keys())
    all_root_survs = sorted(set(root_map.values()))
    existing_tables = [
        tbl for tbl in UNINDEXED_MIG188_TEAM_TABLES
        if conn.execute("SELECT to_regclass(%s) IS NOT NULL", (f"core.{tbl}",)).fetchone()[0]
    ]
    compact_tables = [t for t in existing_tables if t != "match_actions"]

    # 1. Discover exact (season_id, match_id, dup_tid) tuples from the 8 compact Migration-188 tables
    #    AND partition-pruned core.match_actions probes driven by core.matches of all survivor teams.
    work_by_table: dict[str, set[tuple[int, int, int]]] = defaultdict(set)
    candidate_sm_by_season: dict[int, set[int]] = defaultdict(set)
    for tbl in compact_tables:
        for sid, mid, dtid in conn.execute(
            sql.SQL("SELECT DISTINCT season_id, match_id, team_id FROM core.{t} WHERE team_id = ANY(%s)").format(
                t=sql.Identifier(tbl)
            ),
            (merged_tids,),
        ).fetchall():
            work_by_table[tbl].add((int(sid), int(mid), int(dtid)))
            candidate_sm_by_season[int(sid)].add(int(mid))

    if "match_actions" in existing_tables:
        for sid, mid in conn.execute(
            """SELECT DISTINCT season_id, id
               FROM core.matches
               WHERE season_id >= 2021
                 AND (home_team_id = ANY(%s) OR away_team_id = ANY(%s))""",
            (all_root_survs, all_root_survs),
        ).fetchall():
            candidate_sm_by_season[int(sid)].add(int(mid))
        for sid, mids_set in sorted(candidate_sm_by_season.items()):
            mids_sorted = sorted(mids_set)
            for i in range(0, len(mids_sorted), 1000):
                sub_mids = mids_sorted[i:i + 1000]
                for mid, dtid in conn.execute(
                    """SELECT DISTINCT match_id, team_id
                       FROM core.match_actions
                       WHERE season_id = %s AND match_id = ANY(%s) AND team_id = ANY(%s)""",
                    (sid, sub_mids, merged_tids),
                ).fetchall():
                    work_by_table["match_actions"].add((sid, int(mid), int(dtid)))

    all_mids = sorted({mid for rows in work_by_table.values() for _s, mid, _d in rows})
    summary["matches_scanned"] = len(all_mids)
    if not all_mids:
        return summary

    # Group work per match_id so each 100-match chunk locks core.matches once in ascending ID order!
    per_match_work: dict[int, list[tuple[str, int, int]]] = defaultdict(list)
    for tbl, triples in work_by_table.items():
        for sid, mid, dtid in sorted(triples):
            per_match_work[mid].append((tbl, sid, dtid))

    for i in range(0, len(all_mids), max(1, int(chunk_size))):
        chunk_mids = all_mids[i:i + max(1, int(chunk_size))]
        with contextlib.nullcontext() if dry_run else conn.transaction():
            live_m = {mid: (home, away) for mid, home, away in conn.execute(
                "SELECT id, home_team_id, away_team_id FROM core.matches WHERE id=ANY(%s) ORDER BY id"
                + ("" if dry_run else " FOR NO KEY UPDATE"), (chunk_mids,),
            )}
            clubs = {tid for mid in chunk_mids for _, _, tid in per_match_work[mid]}
            roots = root_map if dry_run else _club_roots(conn, clubs, lock=True)
            grouped = defaultdict(list)
            for mid in chunk_mids:
                for tbl, sid, tid in per_match_work[mid]:
                    root = roots.get(tid)
                    if root is not None and root != tid and root in live_m.get(mid, ()):
                        grouped[tbl, sid, tid, root].append(mid)
            for (tbl, sid, tid, root), mids in sorted(grouped.items()):
                if dry_run:
                    count = conn.execute(
                        sql.SQL("SELECT count(*) FROM core.{} WHERE season_id=%s AND match_id=ANY(%s) AND team_id=%s")
                        .format(sql.Identifier(tbl)), (sid, mids, tid),
                    ).fetchone()[0]
                else:
                    count = conn.execute(
                        sql.SQL("UPDATE core.{} SET team_id=%s WHERE season_id=%s AND match_id=ANY(%s) AND team_id=%s")
                        .format(sql.Identifier(tbl)), (root, sid, mids, tid),
                    ).rowcount
                if count:
                    summary["rows_repointed"] += count
                    summary["by_table"][tbl] = summary["by_table"].get(tbl, 0) + count
    return summary


def filter_safe_rebuild_editions(conn, eds, *, agg_conn=None) -> list[int]:
    """Only queue editions where a full calculation can replace both published club histories."""
    from .. import calculator

    ed_list = sorted({int(e) for e in (eds or ()) if e is not None})
    if not ed_list:
        return []
    agg_q = agg_conn if agg_conn is not None else conn
    if not _can_use_agg(agg_q):
        return []
    if not agg_q.execute(
        """SELECT has_table_privilege(to_regclass('agg.standings'), 'SELECT')
              AND has_table_privilege(to_regclass('agg.team_season_stats'), 'SELECT')"""
    ).fetchone()[0]:
        return []

    safe = []
    for ed_id, season in conn.execute(
        """SELECT id, season_id FROM core.competition_seasons
           WHERE id=ANY(%s) AND season_id>=2021 AND archive_key IS NULL
           ORDER BY season_id DESC, id""", (ed_list,),
    ):
        # The table counts scored awards and applies the calculator's round
        # and playoff rules. Season statistics count only finished matches.
        eligible = conn.execute(
            calculator._TABLE + """
            SELECT team_id, true, stage, group_name, played FROM totals
            UNION ALL
            SELECT side.team_id, false, NULL, NULL, count(*)
            FROM core.matches m CROSS JOIN LATERAL (VALUES (m.home_team_id), (m.away_team_id)) side(team_id)
            WHERE m.competition_season_id=%(cs)s AND m.season_id=%(sid)s AND m.status='finished'
              AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL AND side.team_id IS NOT NULL
            GROUP BY side.team_id""",
            {"cs": ed_id, "sid": season, "playoffs": calculator.playoffs_in(conn, ed_id)},
        ).fetchall()
        if not any(table for _, table, *_ in eligible):
            continue
        stored = agg_q.execute(
            """SELECT team_id, true, stage, group_name, played FROM agg.standings WHERE competition_season_id=%s
               UNION ALL
               SELECT team_id, false, NULL, NULL, matches FROM agg.team_season_stats WHERE competition_season_id=%s""",
            (ed_id, ed_id),
        ).fetchall()
        # Read the same core transaction as the caller, even with split roles.
        roots = _club_roots(conn, {row[0] for row in eligible + stored})
        if any(roots.get(row[0]) != row[0] for row in eligible):
            continue
        coverage = {(tid, table, stage, group): count for tid, table, stage, group, count in eligible}
        if all(coverage.get((roots.get(tid), table, stage, group), 0) >= max(1, count or 0)
               for tid, table, stage, group, count in stored):
            safe.append(ed_id)
    return safe


def purge_merged_team_agg(
    conn,
    calc_conn=None,
    *,
    team_ids: list[int] | None = None,
    dry_run: bool = False,
    rebuild_historical: bool = True,
    chunk_size: int = 200,
    source_batches=(),
    source_editions=(),
) -> dict:
    """Self-healing, PK-ordered, chunked, deadlock-resilient purge of merged-team `agg.*` rows (PN-77 / Residual #5 / P0-8 / P1-10).

    - Reads strictly committed `core.teams WHERE merged_into IS NOT NULL` on `agg_target` so active or
      uncommitted teams can NEVER be deleted even if passed in `team_ids`!
    - Enqueues affected live `competition_season_id`s in `ops.dirty_scopes` BEFORE deleting `agg.*` rows
      (crash-safe against mid-delete failure!).
    - For `<2021` / archive / partially-covered editions where `calculator.refresh_competition_season`'s
      `STANDINGS_STALE_SQL` could wipe unaffected clubs lacking `core.matches`, safely rekeys `agg.standings`
      and `agg.team_season_stats` from merged team -> active root survivor (deleting only colliding loser rows!)
      instead of running `refresh_competition_season`.
    """
    from .ownership import (
        _bump_invalidation_tx,
        _chunked as _agg_chunked,
        _delete_agg_pk_ordered,
        _load_agg_table_pks,
        _pk_order_sql,
        _run_agg_tx_with_retry,
    )

    agg_target = calc_conn or conn
    summary = {
        "status": "ok",
        "dry_run": dry_run,
        "merged_teams_scanned": 0,
        "rows_deleted": 0,
        "rows_rekeyed": 0,
        "by_table": {},
        "affected_editions": 0,
        "editions_rebuilt": 0,
    }
    if not _can_delete_agg(agg_target):
        summary["status"] = "skipped_no_privilege"
        return summary

    # P0-8: Read committed merged teams on agg_target (NEVER trust uncommitted or active team_ids!).
    surv_by_merged = _club_roots(agg_target)
    if team_ids is not None:
        selected = {int(t) for t in team_ids if t is not None}
        surv_by_merged = {tid: root for tid, root in surv_by_merged.items() if tid in selected}
    target_tids = sorted(surv_by_merged)
    summary["merged_teams_scanned"] = len(target_tids)
    if not target_tids:
        return summary

    existing_agg = {
        r[0]
        for r in agg_target.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'agg' AND table_type = 'BASE TABLE'"
        ).fetchall()
    }
    # Include affected core editions which do not yet have a standings row.
    affected_eds: set[int] = set(source_editions)
    if "standings" in existing_agg:
        for (ed_id,) in agg_target.execute(
            "SELECT DISTINCT competition_season_id FROM agg.standings WHERE team_id = ANY(%s) AND competition_season_id IS NOT NULL",
            (target_tids,),
        ).fetchall():
            affected_eds.add(int(ed_id))
    if "team_season_stats" in existing_agg:
        for (ed_id,) in agg_target.execute(
            "SELECT DISTINCT competition_season_id FROM agg.team_season_stats WHERE team_id = ANY(%s) AND competition_season_id IS NOT NULL",
            (target_tids,),
        ).fetchall():
            affected_eds.add(int(ed_id))

    tables = ("team_percentiles", "team_season_stats", "standings")

    # Classify affected editions into rebuild-safe (>=2021, non-archive, 100% match-covered standings) vs archive/partial!
    live_eds = [ed for ed, in agg_target.execute(
        "SELECT id FROM core.competition_seasons WHERE id=ANY(%s) ORDER BY id", (sorted(affected_eds),),
    )] if affected_eds else []
    live_survs = sorted(set(surv_by_merged.values()))
    summary["affected_editions"] = len(live_eds)

    safe_rebuild_eds = filter_safe_rebuild_editions(agg_target, live_eds, agg_conn=agg_target) if "standings" in existing_agg else []
    safe_rebuild_set = set(safe_rebuild_eds)
    rekey_only_eds = {ed_id for ed_id in live_eds if ed_id not in safe_rebuild_set}

    if dry_run:
        # Count each vacant destination once, even when several older clubs
        # lead to the same current team and stage.
        for table in tables:
            if table not in existing_agg:
                continue
            if table == "team_percentiles":
                deleted = agg_target.execute(
                    "SELECT count(*) FROM agg.team_percentiles WHERE team_id=ANY(%s)", (target_tids,),
                ).fetchone()[0]
            else:
                columns = "competition_season_id, team_id"
                if table == "standings":
                    columns += ", stage, group_name"
                moves, occupied = set(), set()
                deleted = 0
                for ed, tid, *group in agg_target.execute(
                    sql.SQL("SELECT {} FROM agg.{} WHERE competition_season_id=ANY(%s) AND team_id=ANY(%s)").format(
                        sql.SQL(columns), sql.Identifier(table),
                    ), (live_eds, target_tids + live_survs),
                ):
                    if tid in surv_by_merged:
                        deleted += 1
                        if ed in rekey_only_eds:
                            moves.add((ed, surv_by_merged[tid], *group))
                    else:
                        occupied.add((ed, tid, *group))
                moved = len(moves - occupied)
                summary["rows_rekeyed"] += moved
                deleted -= moved
            if deleted:
                summary["rows_deleted"] += deleted
                summary["by_table"][table] = deleted
        return summary

    # P1-10: Enqueue affected live editions in ops.dirty_scopes BEFORE deleting agg.* rows so a mid-delete
    # crash NEVER loses dirty edition tracking! (Only queue modern safe_rebuild_eds so calculator doesn't run
    # STANDINGS_STALE_SQL on archive/partial editions!)
    if safe_rebuild_eds and conn.execute("SELECT to_regclass('ops.dirty_scopes') IS NOT NULL").fetchone()[0]:
        with conn.transaction():
            # Coverage can improve between attempts. Insert any newly eligible
            # edition without bumping the original batch's queued revisions.
            first_attempt = not source_batches or bool(conn.execute(
                """UPDATE ops.source_team_merges SET queued = true
                   WHERE id = ANY(%s) AND NOT queued RETURNING id""", (source_batches,),
            ).fetchall())
            conn.execute(
                """INSERT INTO ops.dirty_scopes(scope_kind, player_id, team_id, competition_season_id)
                   SELECT 'competition_season'::ops.scope_kind, NULL::integer, NULL::integer, e
                   FROM unnest(%s::integer[]) AS e
                   ON CONFLICT (scope_kind, player_id, team_id, competition_season_id, cohort_id) DO UPDATE
                   SET revision=ops.dirty_scopes.revision+1, queued_at=now() WHERE %s""",
                (sorted(safe_rebuild_eds), first_attempt),
            )

    agg_pks = _load_agg_table_pks(agg_target)
    all_ok = True

    can_lock = conn.execute("SELECT has_table_privilege('core.teams', 'UPDATE')").fetchone()[0]

    class ChangedClub(Exception):
        pass

    def write_chunk(tids, action, label):
        expected = {tid: surv_by_merged[tid] for tid in tids}

        def guarded():
            if _club_roots(conn, tids, lock=can_lock) != expected:
                raise ChangedClub
            changed = action()
            # A calculator-only CLI run has no core write privilege. Roll
            # back the whole chunk if a correction arrived during its writes.
            if not can_lock and _club_roots(conn, tids) != expected:
                raise ChangedClub
            return changed

        try:
            # Hold the collector's locks until the calculator commits.
            with conn.transaction():
                return _run_agg_tx_with_retry(agg_target, guarded, label=label)
        except ChangedClub:
            return False, None

    # P0-8: For <2021 / archive / partially-covered editions, rekey merged-team rows onto active root survivor
    # whenever the survivor does not already have a row in agg.standings / agg.team_season_stats!
    versioned = set()
    if rekey_only_eds:
        rekey_eds_list = sorted(rekey_only_eds)
        rekey_pairs = sorted(surv_by_merged.items())
        for tbl_rk, key_match_sql in (
            (
                "standings",
                "c.competition_season_id = d.competition_season_id AND c.stage IS NOT DISTINCT FROM d.stage AND c.group_name IS NOT DISTINCT FROM d.group_name AND c.team_id = %s",
            ),
            (
                "team_season_stats",
                "c.competition_season_id = d.competition_season_id AND c.team_id = %s",
            ),
        ):
            if tbl_rk not in existing_agg:
                continue
            rk_id = sql.Identifier(tbl_rk)
            rk_ord = _pk_order_sql(agg_pks.get(tbl_rk), "t")
            for pair_chunk in _agg_chunked(rekey_pairs, chunk_size):
                all_rk_tids = sorted({t for d, s in pair_chunk for t in (d, s)})

                def _do_rekey(pairs_=pair_chunk, tids_=all_rk_tids, t_id=rk_id, ord_s=rk_ord, km=key_match_sql):
                    agg_target.execute(
                        sql.SQL("SELECT 1 FROM agg.{t} t WHERE t.competition_season_id = ANY(%s) AND t.team_id = ANY(%s) ORDER BY {ord} FOR UPDATE").format(
                            t=t_id, ord=ord_s,
                        ),
                        (rekey_eds_list, tids_),
                    )
                    touched = set()
                    moved = deleted = 0
                    for dtid_, stid_ in pairs_:
                        r_up = agg_target.execute(
                            sql.SQL(
                                f"""UPDATE agg.{{t}} d
                                    SET team_id = %s
                                    WHERE d.competition_season_id = ANY(%s)
                                      AND d.team_id = %s
                                      AND NOT EXISTS (SELECT 1 FROM agg.{{t}} c WHERE {km})
                                    RETURNING d.competition_season_id"""
                            ).format(t=t_id),
                            (stid_, rekey_eds_list, dtid_, stid_),
                        )
                        moved += r_up.rowcount
                        touched.update(ed for ed, in r_up)
                        # Only a row colliding with the retained team can leave
                        # a partial table. Both keys are still locked here.
                        collisions = agg_target.execute(
                            sql.SQL(f"""DELETE FROM agg.{{t}} d
                                        WHERE d.competition_season_id=ANY(%s) AND d.team_id=%s
                                          AND EXISTS (SELECT 1 FROM agg.{{t}} c WHERE {km})
                                        RETURNING d.competition_season_id""").format(t=t_id),
                            (rekey_eds_list, dtid_, stid_),
                        )
                        deleted += collisions.rowcount
                        touched.update(ed for ed, in collisions)
                    # Once the last old row moves, a retry cannot rediscover this
                    # edition. Publish its revision in the same commit.
                    if touched:
                        agg_target.execute(
                            """INSERT INTO ops.resource_versions(resource_kind, resource_id)
                               SELECT 'competition_season', e FROM unnest(%s::integer[]) AS e
                               ON CONFLICT (resource_kind, resource_id) DO UPDATE
                               SET version=ops.resource_versions.version+1, updated_at=now()""",
                            (sorted(touched),),
                        )
                    return moved, deleted, touched

                ok_rk, rk_cnt = write_chunk([t for t, _ in pair_chunk], _do_rekey, f"merged_team_agg_rekey:{tbl_rk}")
                if not ok_rk:
                    all_ok = False
                    break
                moved, deleted, touched = rk_cnt
                versioned.update(touched)
                summary["rows_rekeyed"] += moved
                if deleted:
                    summary["by_table"][tbl_rk] = summary["by_table"].get(tbl_rk, 0) + deleted
                    summary["rows_deleted"] += deleted
            if not all_ok:
                summary["status"] = "incomplete"
                return summary

    # A calculator may have published another edition since discovery.
    # Only the editions already scheduled for a rebuild can be cleared.
    for tbl in tables:
        by_edition = tbl != "team_percentiles"
        if tbl not in existing_agg or (by_edition and not safe_rebuild_eds):
            continue
        tbl_id = sql.Identifier(tbl)
        pk_cols = agg_pks.get(tbl)
        tbl_deleted = 0
        for tid_chunk in _agg_chunked(target_tids, chunk_size):
            def _do_del(t_id=tbl_id, pk=pk_cols, tids_=tid_chunk, scoped=by_edition):
                return _delete_agg_pk_ordered(
                    agg_target,
                    sql.Identifier("agg"),
                    t_id,
                    "a",
                    pk,
                    sql.SQL("a.team_id=ANY(%s) AND a.competition_season_id=ANY(%s)" if scoped else "a.team_id=ANY(%s)"),
                    (tids_, safe_rebuild_eds) if scoped else (tids_,),
                )

            ok, cnt = write_chunk(tid_chunk, _do_del, f"merged_team_agg:{tbl}")
            if not ok:
                all_ok = False
                break
            tbl_deleted += int(cnt or 0)
        if tbl_deleted > 0:
            summary["by_table"][tbl] = summary["by_table"].get(tbl, 0) + tbl_deleted
            summary["rows_deleted"] += tbl_deleted
        if not all_ok:
            summary["status"] = "incomplete"
            return summary

    if rebuild_historical and safe_rebuild_eds:
        from .. import calculator

        for ed_id in safe_rebuild_eds:
            try:
                calculator.refresh_competition_season(agg_target, ed_id)
                summary["editions_rebuilt"] += 1
            except Exception as exc:
                summary["status"] = "incomplete"
                print(
                    json.dumps({"event": "purge_merged_team_agg_rebuild_warn", "edition_id": ed_id, "error": str(exc)[:200]}),
                    file=sys.stderr,
                    flush=True,
                )

    with conn.transaction():
        _bump_invalidation_tx(conn, teams=live_survs, eds=set(live_eds) - versioned, queue_dirty=False)
    return summary


def purge_orphan_match_forecasts(calc_conn, *, dry_run: bool = False, chunk_size: int = 200) -> dict:
    """PK-ordered chunked deadlock-resilient purge of orphan `agg.match_forecasts` + dead `agg.forecast_models` (PN-78 / Residual #6)."""
    from .ownership import (
        _delete_agg_pk_ordered,
        _load_agg_table_pks,
        _run_agg_tx_with_retry,
    )

    summary = {"status": "ok", "dry_run": dry_run, "orphans_deleted": 0, "dead_models_deleted": 0}
    # R3-P0-2: Guard agg schema USAGE before to_regclass('agg.match_forecasts') so collector-only dry-run never crashes!
    if not _can_use_agg(calc_conn):
        summary["status"] = "skipped_no_privilege"
        return summary
    has_mf = calc_conn.execute("SELECT to_regclass('agg.match_forecasts') IS NOT NULL").fetchone()[0]
    if not has_mf:
        return summary
    req_priv = "SELECT" if dry_run else "DELETE"
    if not calc_conn.execute("SELECT has_table_privilege('agg.match_forecasts', %s)", (req_priv,)).fetchone()[0]:
        summary["status"] = "skipped_no_privilege"
        return summary

    if dry_run:
        orphan_cnt = calc_conn.execute(
            """SELECT count(*)::int
               FROM agg.match_forecasts mf
               WHERE NOT EXISTS (SELECT 1 FROM core.matches m WHERE m.id = mf.match_id)"""
        ).fetchone()[0]
        summary["orphans_deleted"] = int(orphan_cnt)
        dead_cnt = calc_conn.execute(
            """SELECT count(*)::int FROM agg.forecast_models fm
               WHERE NOT EXISTS (
                 SELECT 1 FROM agg.match_forecasts mf
                 JOIN core.matches m ON m.id = mf.match_id
                 WHERE mf.model_id = fm.id
               )
                 AND NOT EXISTS (SELECT 1 FROM agg.season_projections sp WHERE sp.model_id = fm.id)"""
        ).fetchone()[0]
        summary["dead_models_deleted"] = int(dead_cnt)
        return summary

    # R2-P2-2b + R3-P1-9: Bounded keyset-paginated LIMIT chunk_size loops (concurrent delete never aborts early!)
    agg_pks = _load_agg_table_pks(calc_conn)
    step = max(1, int(chunk_size))
    last_mid = 0
    while True:
        m_chunk = [
            int(r[0])
            for r in calc_conn.execute(
                """SELECT mf.match_id
                   FROM agg.match_forecasts mf
                   WHERE mf.match_id > %s
                     AND NOT EXISTS (SELECT 1 FROM core.matches m WHERE m.id = mf.match_id)
                   ORDER BY mf.match_id
                   LIMIT %s""",
                (last_mid, step),
            ).fetchall()
        ]
        if not m_chunk:
            break
        last_mid = m_chunk[-1]

        def _do_del_mf(m_=m_chunk):
            return _delete_agg_pk_ordered(
                calc_conn,
                sql.Identifier("agg"),
                sql.Identifier("match_forecasts"),
                "mf",
                agg_pks.get("match_forecasts"),
                sql.SQL("mf.match_id = ANY(%s) AND NOT EXISTS (SELECT 1 FROM core.matches m WHERE m.id = mf.match_id)"),
                (m_,),
            )

        ok, cnt = _run_agg_tx_with_retry(calc_conn, _do_del_mf, label="orphan_match_forecasts")
        if not ok:
            summary["status"] = "incomplete"
            return summary
        summary["orphans_deleted"] += int(cnt or 0)

    last_fm_id = 0
    while True:
        fm_chunk = [
            int(r[0])
            for r in calc_conn.execute(
                """SELECT fm.id
                   FROM agg.forecast_models fm
                   WHERE fm.id > %s
                     AND NOT EXISTS (SELECT 1 FROM agg.match_forecasts mf WHERE mf.model_id = fm.id)
                     AND NOT EXISTS (SELECT 1 FROM agg.season_projections sp WHERE sp.model_id = fm.id)
                   ORDER BY fm.id
                   LIMIT %s""",
                (last_fm_id, step),
            ).fetchall()
        ]
        if not fm_chunk:
            break
        last_fm_id = fm_chunk[-1]

        def _do_del_fm(fms_=fm_chunk):
            return _delete_agg_pk_ordered(
                calc_conn,
                sql.Identifier("agg"),
                sql.Identifier("forecast_models"),
                "fm",
                agg_pks.get("forecast_models"),
                sql.SQL(
                    """fm.id = ANY(%s)
                       AND NOT EXISTS (SELECT 1 FROM agg.match_forecasts mf WHERE mf.model_id = fm.id)
                       AND NOT EXISTS (SELECT 1 FROM agg.season_projections sp WHERE sp.model_id = fm.id)"""
                ),
                (fms_,),
            )

        ok, fm_cnt = _run_agg_tx_with_retry(calc_conn, _do_del_fm, label="dead_forecast_models")
        if not ok:
            summary["status"] = "incomplete"
            return summary
        summary["dead_models_deleted"] += int(fm_cnt or 0)
    return summary


def unfreeze_unplayed_dual_matches(conn, *, dry_run: bool = False, chunk_size: int = 500) -> dict:
    """Release Opta summary ownership on unplayed dual-covered PitchAPI matches & clean empty `advanced_players` provenance (PN-81 / OP-04 / P0-6)."""
    from .. import jobs

    summary = {"status": "ok", "dry_run": dry_run, "unfrozen": 0, "scored_requeued": 0, "empty_adv_prov_cleaned": 0}
    stuck_rows = conn.execute(
        """SELECT m.id, m.competition_season_id, (m.home_score IS NOT NULL OR m.away_score IS NOT NULL) AS has_score
           FROM core.matches m
           WHERE m.status IN ('not_started', 'postponed', 'suspended', 'in_play')
             AND EXISTS (
               SELECT 1 FROM core.provider_ids pa
               WHERE pa.entity_type = 'match' AND pa.provider = 'pitchapi' AND pa.entity_id = m.id AND pa.is_current
             )
             AND (
               m.source = 'opta'
               OR EXISTS (
                 SELECT 1 FROM ops.family_provenance fp
                 WHERE fp.match_id = m.id AND fp.family = 'summary' AND fp.provider = 'opta'
               )
             )
           ORDER BY m.id"""
    ).fetchall()

    # P0-6: Detect BOTH zero-row AND all-NULL-metric core.player_match_advanced matches stamped Opta!
    adv_metric_cols = [
        str(r[0])
        for r in conn.execute(
            """SELECT column_name FROM information_schema.columns
               WHERE table_schema = 'core' AND table_name = 'player_match_advanced'
                 AND column_name NOT IN ('season_id', 'match_id', 'team_id', 'player_id', 'minutes_played', 'updated_at')
               ORDER BY ordinal_position"""
        ).fetchall()
    ]
    any_metric_not_null = (
        sql.SQL(" OR ").join(sql.SQL("a.{c} IS NOT NULL").format(c=sql.Identifier(c)) for c in adv_metric_cols)
        if adv_metric_cols
        else sql.SQL("TRUE")
    )
    empty_adv_mids = [
        int(r[0])
        for r in conn.execute(
            sql.SQL(
                """SELECT fp.match_id
                   FROM ops.family_provenance fp
                   JOIN core.matches m ON m.id = fp.match_id
                   WHERE fp.family = 'advanced_players' AND fp.provider = 'opta'
                     AND NOT EXISTS (
                       SELECT 1 FROM core.player_match_advanced a
                       WHERE a.season_id = m.season_id AND a.match_id = m.id AND ({cond})
                     )
                   ORDER BY fp.match_id"""
            ).format(cond=any_metric_not_null)
        ).fetchall()
    ]
    if dry_run:
        summary["unfrozen"] = len(stuck_rows)
        summary["scored_requeued"] = sum(1 for _m, _e, hs in stuck_rows if hs)
        summary["empty_adv_prov_cleaned"] = len(empty_adv_mids)
        return summary

    for start in range(0, len(stuck_rows), max(1, int(chunk_size))):
        batch = stuck_rows[start:start + max(1, int(chunk_size))]
        cand_mids = [int(r[0]) for r in batch]
        with conn.transaction():
            # P0-6 + R3-P1-3: Lock core.matches FOR UPDATE (blocking concurrent FOR KEY SHARE PitchAPI key retirement!)
            live_rows = conn.execute(
                """SELECT id, competition_season_id, (home_score IS NOT NULL OR away_score IS NOT NULL) AS has_score
                   FROM core.matches
                   WHERE id = ANY(%s)
                   ORDER BY id
                   FOR UPDATE""",
                (cand_mids,),
            ).fetchall()
            # Filter strictly to rows that are STILL unplayed/suspended/in_play AND STILL hold a current PitchAPI key under lock!
            live_unplayed = conn.execute(
                """SELECT m.id, m.competition_season_id, (m.home_score IS NOT NULL OR m.away_score IS NOT NULL) AS has_score
                   FROM core.matches m
                   WHERE m.id = ANY(%s)
                     AND m.status IN ('not_started', 'postponed', 'suspended', 'in_play')
                     AND EXISTS (
                       SELECT 1 FROM core.provider_ids pa
                       WHERE pa.entity_type = 'match' AND pa.provider = 'pitchapi'
                         AND pa.entity_id = m.id AND pa.is_current
                     )
                   ORDER BY m.id""",
                ([int(r[0]) for r in live_rows],),
            ).fetchall()
            if not live_unplayed:
                continue
            mids = [int(r[0]) for r in live_unplayed]
            scored_mids = [int(r[0]) for r in live_unplayed if r[2]]
            eds = sorted({int(r[1]) for r in live_unplayed if r[1] is not None})
            conn.execute(
                "DELETE FROM ops.family_provenance WHERE match_id = ANY(%s) AND family = 'summary' AND provider = 'opta'",
                (mids,),
            )
            conn.execute(
                """UPDATE core.matches
                   SET source = 'pitchapi', revision = revision + 1, updated_at = now()
                   WHERE id = ANY(%s) AND status IN ('not_started', 'postponed', 'suspended', 'in_play') AND source = 'opta'""",
                (mids,),
            )
            if scored_mids:
                conn.execute(
                    """UPDATE ops.family_state
                       SET fingerprint = NULL, updated_at = now()
                       WHERE match_id = ANY(%s) AND family = 'summary'""",
                    (scored_mids,),
                )
                for smid in scored_mids:
                    # P0-6: Use jobs.enqueue_or_revive so existing 'failed' fetch_jobs rows never raise 23505!
                    jobs.enqueue_or_revive(conn, "score", "summary", entity_type="match", entity_id=smid, priority=9)
            # R5-P0-1: Unfreezing unplayed/suspended/in_play fixtures changes no finished match/score, so NEVER
            # unconditionally enqueue 'competition_season' into ops.dirty_scopes (which would trigger
            # calculator.STANDINGS_STALE_SQL!). ops.resource_versions invalidates caches cleanly.
            ver_pairs = sorted({("home", 1)} | {("match", m) for m in mids} | {("competition_season", e) for e in eds})
            conn.execute(
                """INSERT INTO ops.resource_versions(resource_kind, resource_id)
                   SELECT k::ops.resource_kind, i FROM unnest(%s::text[], %s::integer[]) AS t(k, i)
                   ON CONFLICT (resource_kind, resource_id) DO UPDATE
                   SET version = ops.resource_versions.version + 1, updated_at = now()""",
                ([k for k, _ in ver_pairs], [i for _, i in ver_pairs]),
            )
            summary["unfrozen"] += len(mids)
            summary["scored_requeued"] += len(scored_mids)

    if empty_adv_mids:
        for start in range(0, len(empty_adv_mids), max(1, int(chunk_size))):
            amids = empty_adv_mids[start:start + max(1, int(chunk_size))]
            with conn.transaction():
                conn.execute("SELECT id FROM core.matches WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE", (amids,))
                cleaned_rows = conn.execute(
                    sql.SQL(
                        """DELETE FROM ops.family_provenance fp
                           USING core.matches m
                           WHERE fp.match_id = m.id
                             AND fp.match_id = ANY(%s)
                             AND fp.family = 'advanced_players'
                             AND fp.provider = 'opta'
                             AND NOT EXISTS (
                               SELECT 1 FROM core.player_match_advanced a
                               WHERE a.season_id = m.season_id AND a.match_id = m.id AND ({cond})
                             )
                           RETURNING m.season_id, m.id"""
                    ).format(cond=any_metric_not_null),
                    (amids,),
                ).fetchall()
                if cleaned_rows:
                    c_sids = [int(r[0]) for r in cleaned_rows]
                    c_mids = [int(r[1]) for r in cleaned_rows]
                    # P0-6: Reset core.match_coverage.advanced_players = 'pending' & clear family_state fingerprint!
                    conn.execute(
                        """UPDATE core.match_coverage mc
                           SET advanced_players = 'pending', updated_at = now()
                           FROM unnest(%s::smallint[], %s::integer[]) AS u(sid, mid)
                           WHERE mc.season_id = u.sid AND mc.match_id = u.mid""",
                        (c_sids, c_mids),
                    )
                    conn.execute(
                        """UPDATE ops.family_state
                           SET fingerprint = NULL, updated_at = now()
                           WHERE match_id = ANY(%s) AND family = 'advanced_players'""",
                        (c_mids,),
                    )
                    summary["empty_adv_prov_cleaned"] += len(cleaned_rows)
    return summary


def repair_zeroed_team_xmetrics(conn, *, dry_run: bool = False, chunk_size: int = 200) -> dict:
    """Repair legacy `core.team_match_stats` rows zeroed by `load_xmetrics` `[0.0, 0.0, 0.0]` bug (PN-82 / OP-05 / P0-7).

    Uses `coalesce(nullif(pm.pm_*, 0), sh.sh_*)` so a zeroed player-stat sum NEVER masks positive shot sums,
    recomputes replacements under `core.matches FOR NO KEY UPDATE` lock, and updates ONLY individual columns
    that STILL equal `0` (never overwriting concurrent or non-zero cells!).
    """
    summary = {"status": "ok", "dry_run": dry_run, "rows_repaired": 0, "matches_repaired": 0}
    # As in load_xmetrics, a PitchAPI match owns even a recorded zero.
    opta_only = """
        NOT EXISTS (
            SELECT 1 FROM core.provider_ids pa WHERE pa.entity_type='match'
              AND pa.provider='pitchapi' AND pa.is_current AND pa.entity_id=t.match_id
        ) AND NOT EXISTS (
            SELECT 1 FROM ops.family_provenance fp WHERE fp.match_id=t.match_id
              AND fp.family='team_stats' AND fp.provider <> 'opta'
        ) AND EXISTS (
            SELECT 1 FROM core.opta_player_xmetrics ox
            WHERE ox.season_id=t.season_id AND ox.match_id=t.match_id
        )"""
    cands = conn.execute(
        f"""WITH sh AS (
             SELECT season_id, match_id, team_id,
                    sum(xg) FILTER (WHERE xg IS NOT NULL) AS sh_xg,
                    sum(xgot) FILTER (WHERE xgot IS NOT NULL) AS sh_xgot
             FROM core.shots
             WHERE season_id >= 2021 AND team_id IS NOT NULL
               AND period IS DISTINCT FROM 'penalties'  -- PN-138
             GROUP BY 1, 2, 3
           ),
           pm AS (
             SELECT season_id, match_id, team_id,
                    sum(xg) FILTER (WHERE xg IS NOT NULL) AS pm_xg,
                    sum(npxg) FILTER (WHERE npxg IS NOT NULL) AS pm_npxg,
                    sum(xgot) FILTER (WHERE xgot IS NOT NULL) AS pm_xgot
             FROM core.player_match_stats
             WHERE season_id >= 2021 AND team_id IS NOT NULL
             GROUP BY 1, 2, 3
           )
           SELECT t.season_id, t.match_id, t.team_id
           FROM core.team_match_stats t
           LEFT JOIN sh ON sh.season_id = t.season_id AND sh.match_id = t.match_id AND sh.team_id = t.team_id
           LEFT JOIN pm ON pm.season_id = t.season_id AND pm.match_id = t.match_id AND pm.team_id = t.team_id
           WHERE t.season_id >= 2021 AND t.period = 'all'
             AND {opta_only}
             AND (
               (t.xg = 0 AND coalesce(nullif(pm.pm_xg, 0), sh.sh_xg, 0) > 0.05)
               OR (t.npxg = 0 AND coalesce(nullif(pm.pm_npxg, 0), 0) > 0.05)
               OR (t.xgot = 0 AND coalesce(nullif(pm.pm_xgot, 0), sh.sh_xgot, 0) > 0.05)
             )
           ORDER BY t.match_id, t.team_id"""
    ).fetchall()
    if dry_run:
        summary["rows_repaired"] = len(cands)
        summary["matches_repaired"] = len({int(r[1]) for r in cands})
        return summary

    cand_mids_all = sorted({int(r[1]) for r in cands})
    for start in range(0, len(cand_mids_all), max(1, int(chunk_size))):
        mids = cand_mids_all[start:start + max(1, int(chunk_size))]
        with conn.transaction():
            conn.execute("SELECT id FROM core.matches WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE", (mids,))
            updated_rows = conn.execute(
                f"""WITH sh AS (
                     SELECT season_id, match_id, team_id,
                            sum(xg) FILTER (WHERE xg IS NOT NULL) AS sh_xg,
                            sum(xgot) FILTER (WHERE xgot IS NOT NULL) AS sh_xgot
                     FROM core.shots
                     WHERE match_id = ANY(%s) AND season_id >= 2021 AND team_id IS NOT NULL
                       AND period IS DISTINCT FROM 'penalties'
                     GROUP BY 1, 2, 3
                   ),
                   pm AS (
                     SELECT season_id, match_id, team_id,
                            sum(xg) FILTER (WHERE xg IS NOT NULL) AS pm_xg,
                            sum(npxg) FILTER (WHERE npxg IS NOT NULL) AS pm_npxg,
                            sum(xgot) FILTER (WHERE xgot IS NOT NULL) AS pm_xgot
                     FROM core.player_match_stats
                     WHERE match_id = ANY(%s) AND season_id >= 2021 AND team_id IS NOT NULL
                     GROUP BY 1, 2, 3
                   ),
                   calc AS (
                     SELECT t.season_id, t.match_id, t.team_id, m.competition_season_id,
                            m.home_team_id, m.away_team_id,
                            coalesce(nullif(pm.pm_xg, 0), sh.sh_xg) AS cand_xg,
                            nullif(pm.pm_npxg, 0) AS cand_npxg,
                            coalesce(nullif(pm.pm_xgot, 0), sh.sh_xgot) AS cand_xgot
                     FROM core.team_match_stats t
                     JOIN core.matches m ON m.id = t.match_id AND m.season_id = t.season_id
                     LEFT JOIN sh ON sh.season_id = t.season_id AND sh.match_id = t.match_id AND sh.team_id = t.team_id
                     LEFT JOIN pm ON pm.season_id = t.season_id AND pm.match_id = t.match_id AND pm.team_id = t.team_id
                     WHERE t.match_id = ANY(%s) AND t.season_id >= 2021 AND t.period = 'all'
                       AND {opta_only}
                   )
                   UPDATE core.team_match_stats t
                   SET xg = CASE WHEN t.xg = 0 AND coalesce(c.cand_xg, 0) > 0.05 THEN c.cand_xg ELSE t.xg END,
                       npxg = CASE WHEN t.npxg = 0 AND coalesce(c.cand_npxg, 0) > 0.05 THEN c.cand_npxg ELSE t.npxg END,
                       xgot = CASE WHEN t.xgot = 0 AND coalesce(c.cand_xgot, 0) > 0.05 THEN c.cand_xgot ELSE t.xgot END,
                       updated_at = now()
                   FROM calc c
                   WHERE t.season_id = c.season_id AND t.match_id = c.match_id AND t.team_id = c.team_id AND t.period = 'all'
                     AND (
                       (t.xg = 0 AND coalesce(c.cand_xg, 0) > 0.05)
                       OR (t.npxg = 0 AND coalesce(c.cand_npxg, 0) > 0.05)
                       OR (t.xgot = 0 AND coalesce(c.cand_xgot, 0) > 0.05)
                     )
                   RETURNING t.match_id, c.competition_season_id, c.home_team_id, c.away_team_id""",
                (mids, mids, mids),
            ).fetchall()
            if updated_rows:
                upd_mids = sorted({int(r[0]) for r in updated_rows})
                eds = sorted({int(r[1]) for r in updated_rows})
                # R6-P0-1 + R7-P1-1: Enqueue scoped 'team_season' for BOTH participating clubs (so opponent's
                # xpts, against_xg, and keeper_xgot_against recompute too — never 'competition_season'!).
                team_ed_pairs = sorted({
                    (int(r[1]), int(tid))
                    for r in updated_rows
                    for tid in (r[2], r[3])
                    if tid is not None
                })
                conn.execute("UPDATE core.matches SET revision = revision + 1, updated_at = now() WHERE id = ANY(%s)", (upd_mids,))
                if team_ed_pairs:
                    conn.execute(
                        """INSERT INTO ops.dirty_scopes(scope_kind, player_id, team_id, competition_season_id)
                           SELECT 'team_season'::ops.scope_kind, NULL::integer, u.tid, u.ed
                           FROM unnest(%s::integer[], %s::integer[]) AS u(ed, tid)
                           ON CONFLICT (scope_kind, player_id, team_id, competition_season_id, cohort_id) DO UPDATE
                           SET revision = ops.dirty_scopes.revision + 1, queued_at = now()""",
                        ([ed for ed, _ in team_ed_pairs], [tid for _, tid in team_ed_pairs]),
                    )
                ver_pairs = sorted({("home", 1)} | {("match", m) for m in upd_mids} | {("competition_season", e) for e in eds})
                conn.execute(
                    """INSERT INTO ops.resource_versions(resource_kind, resource_id)
                       SELECT k::ops.resource_kind, i FROM unnest(%s::text[], %s::integer[]) AS t(k, i)
                       ON CONFLICT (resource_kind, resource_id) DO UPDATE
                       SET version = ops.resource_versions.version + 1, updated_at = now()""",
                    ([k for k, _ in ver_pairs], [i for _, i in ver_pairs]),
                )
                summary["rows_repaired"] += len(updated_rows)
                summary["matches_repaired"] += len(upd_mids)
    return summary


def _finish_lineup_grades(conn, calc, summary):
    """Retry committed lineup purges even after the starting eleven is correct."""
    from .ownership import (
        _AGG_PENDING_TAG, _PASS6_CHUNK_SIZE, _bump_invalidation_tx, _chunked,
        _delete_agg_pk_ordered, _load_agg_table_pks, _run_agg_tx_with_retry,
    )

    pending = conn.execute(
        """SELECT asset_name, checkpoint FROM ops.panna_sync_state
           WHERE release_tag=%s AND status='pending' AND starts_with(asset_name, 'over11_ghost:')
           ORDER BY asset_name""", (_AGG_PENDING_TAG,),
    ).fetchall()
    if not pending:
        return
    if not _can_delete_agg(calc):
        summary["status"] = "incomplete"
        return
    appearances, scopes = set(), set()
    for _, checkpoint in pending:
        data = json.loads(checkpoint)
        if not data.get("scoped_only") or not data.get("changed_pm") or not data.get("player_scopes"):
            summary["status"] = "incomplete"
            return
        appearances.update((season, mid, pid) for season, mid, pid in data["changed_pm"])
        scopes.update((ed, pid, tid) for ed, pid, tid in data["player_scopes"])

    pks = _load_agg_table_pks(calc)
    orphan = sql.SQL("""(t.season_id, t.match_id, t.player_id) IN (
                            SELECT * FROM unnest(%s::smallint[], %s::integer[], %s::integer[])
                        ) AND NOT EXISTS (
                            SELECT 1 FROM core.player_match_stats pms
                            WHERE pms.season_id=t.season_id AND pms.match_id=t.match_id AND pms.player_id=t.player_id
                        )""")
    for table in ("player_match_grades", "player_grade_exclusions"):
        for i, batch in enumerate(_chunked(sorted(appearances), _PASS6_CHUNK_SIZE)):
            def remove(rows=batch, name=table):
                return _delete_agg_pk_ordered(
                    calc, sql.Identifier("agg"), sql.Identifier(name), "t", pks[name], orphan,
                    tuple(list(col) for col in zip(*rows, strict=True)),
                )
            ok, deleted = _run_agg_tx_with_retry(calc, remove, label=f"over11_ghost:{table}:{i}")
            if not ok:
                summary["status"] = "incomplete"
                return
            summary["agg_rows_deleted"] += deleted

    with conn.transaction():
        _bump_invalidation_tx(conn, player_scopes=scopes)
        conn.execute("""DELETE FROM ops.panna_sync_state WHERE release_tag=%s AND asset_name=ANY(%s)""",
                     (_AGG_PENDING_TAG, [key for key, _ in pending]))


def _lineup_corrections_sql(*, locked: bool) -> str:
    # One rule for the preview and the locked write. An explicit lineup
    # owner wins even when the match summary came from the other source.
    scope = " AND lp.match_id=ANY(%(mids)s) AND lp.season_id=ANY(%(seasons)s::smallint[])" if locked else ""
    return f"""
        WITH starters AS NOT MATERIALIZED (
            SELECT lp.season_id, lp.match_id, lp.player_id, lp.team_id, m.competition_season_id,
                   d.team_id=lp.team_id AS same_team, d.formation_place, d.sub_on_minute,
                   lower(coalesce(d.position,''))='substitute' AS substitute
            FROM core.lineup_players lp
            JOIN core.matches m ON m.id=lp.match_id AND m.season_id=lp.season_id
            LEFT JOIN ops.family_provenance f ON f.match_id=m.id AND f.family='lineups'
            LEFT JOIN core.opta_lineup_details d
              ON d.season_id=lp.season_id AND d.match_id=lp.match_id AND d.player_id=lp.player_id
            WHERE lp.season_id>=2021 AND lp.is_starter AND lp.team_id IN (m.home_team_id, m.away_team_id)
              AND coalesce(f.provider='opta', m.source='opta' AND NOT EXISTS (
                  SELECT 1 FROM core.provider_ids p
                  WHERE p.entity_type='match' AND p.provider='pitchapi' AND p.entity_id=m.id AND p.is_current
              )) {scope}
        ), overfull AS (
            SELECT season_id, match_id, team_id,
                   count(*) FILTER (WHERE placed)=11
                     AND count(DISTINCT formation_place) FILTER (WHERE placed)=11 AS exact_eleven,
                   count(*) FILTER (WHERE formation_place BETWEEN 1 AND 11
                                    AND NOT substitute AND sub_on_minute>0)=0 AS consistent
            FROM (
                SELECT *, same_team AND formation_place BETWEEN 1 AND 11
                    AND NOT substitute AND coalesce(sub_on_minute,0)<=0 AS placed
                FROM starters
            ) confirmed
            GROUP BY season_id, match_id, team_id HAVING count(*)>11
        )
        SELECT s.season_id, s.match_id, s.player_id, s.team_id, s.competition_season_id
        FROM starters s LEFT JOIN overfull o USING (season_id,match_id,team_id)
        WHERE s.same_team AND (s.formation_place IS NULL OR s.formation_place NOT BETWEEN 1 AND 11)
          AND (s.substitute OR (s.sub_on_minute>0 AND o.consistent) OR o.exact_eleven)
    """


def _held_starting_sides(conn, mids):
    """An unresolved club or player key cannot establish a starting eleven."""
    from .reep import load_quarantined_reep_keys

    if not mids:
        return set()
    players = sorted(load_quarantined_reep_keys(conn, "player", "opta"))
    teams = sorted(load_quarantined_reep_keys(conn, "team", "opta"))
    if not players and not teams:
        return set()
    return set(conn.execute(
        """SELECT DISTINCT lp.match_id,lp.team_id
           FROM core.lineup_players lp
           JOIN core.matches m ON m.id=lp.match_id AND m.season_id=lp.season_id
           LEFT JOIN ops.family_provenance f ON f.match_id=m.id AND f.family='lineups'
           LEFT JOIN core.opta_lineup_details d
             ON d.season_id=lp.season_id AND d.match_id=lp.match_id AND d.player_id=lp.player_id
            AND coalesce(f.provider='opta', m.source='opta')
           WHERE lp.season_id>=2021 AND lp.match_id=ANY(%s) AND lp.is_starter
             AND (to_jsonb(d)->>'opta_player_key'=ANY(%s)
                  OR EXISTS (SELECT 1 FROM core.provider_ids p
                             WHERE p.entity_type='player' AND p.provider='opta'
                               AND p.entity_id=lp.player_id AND p.provider_key=ANY(%s))
                  OR EXISTS (SELECT 1 FROM core.provider_ids t
                             WHERE t.entity_type='team' AND t.provider='opta'
                               AND t.entity_id=lp.team_id AND t.provider_key=ANY(%s)))""",
        (mids, players, players, teams),
    ).fetchall())


def repair_opta_over11_starters(
    conn,
    *,
    opta_lineups_path: Path | None = None,
    opta_player_stats_path: Path | None = None,
    calc_conn=None,
    scratch_dir: Path | None = None,
    dry_run: bool = False,
    chunk_size: int = 200,
) -> dict:
    """Repair Opta-owned `core.lineup_players` rows wrongly stamped `is_starter=true` on substitutes,
    `>11` formation_place XIs, or stale pre-Phase-2 ghost rows via raw Parquet reconciliation (PN-76 / PN-87)."""
    import shutil
    import tempfile
    import uuid
    import pyarrow.dataset as ds

    from .ownership import _bump_invalidation_tx

    summary = {
        "status": "ok",
        "dry_run": dry_run,
        "rows_flipped": 0,
        "ghost_rows_purged": 0,
        "dual_forecasts_purged": 0,
        "dual_forecasts_demoted": 0,
        "opta_replayed_matches": 0,
        "sub_on_event_flipped": 0,
        "matches_updated": 0,
        "deferred_has_actions": 0,
        "skipped_unattested": 0,
        "agg_rows_deleted": 0,
    }
    got_lock = False
    if not dry_run:
        got_lock = bool(
            conn.execute("SELECT pg_try_advisory_lock(hashtextextended('vega_v2_panna_sync', 0))").fetchone()[0]
        )
        if not got_lock:
            summary["status"] = "skipped_locked"
            return summary

    temp_cleanup: list[Path] = []
    ephemeral_scratch: Path | None = None
    try:
        if not dry_run:
            _finish_lineup_grades(conn, calc_conn or conn, summary)
            if summary["status"] != "ok":
                return summary
        # Recheck a whole fixture in one transaction, even for one-row chunks.
        by_match = defaultdict(list)
        for sid, mid, pid, tid, _ in conn.execute(_lineup_corrections_sql(locked=False)):
            by_match[mid].append((sid, mid, pid, tid))
        sql_flipped_triples: set[tuple[int, int, int]] = set()
        updated_mids_all: set[int] = set()
        if dry_run:
            held = _held_starting_sides(conn, sorted(by_match))
            sql_flipped_triples = {(s, m, p) for rows in by_match.values() for s, m, p, tid in rows if (m, tid) not in held}
            summary["rows_flipped"] = len(sql_flipped_triples)
            updated_mids_all.update(m for _, m, _ in sql_flipped_triples)
        else:
            width = max(1, int(chunk_size))
            candidates = sorted(by_match)
            for start in range(0, len(candidates), width):
                mids = candidates[start:start + width]
                with conn.transaction():
                    conn.execute("SELECT id FROM core.matches WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE", (mids,))
                    held = _held_starting_sides(conn, mids)
                    batch = [row for mid in mids for row in by_match[mid] if (mid, row[3]) not in held]
                    if not batch:
                        continue
                    seasons, games, players, teams = (list(col) for col in zip(*batch, strict=True))
                    flipped_rows = conn.execute(
                        f"""WITH confirmed AS ({_lineup_corrections_sql(locked=True)})
                            UPDATE core.lineup_players lp SET is_starter=false
                            FROM confirmed c JOIN unnest(%(seasons)s::smallint[], %(games)s::integer[],
                                                         %(players)s::integer[], %(teams)s::integer[])
                              AS u(season_id,match_id,player_id,team_id)
                              USING (season_id,match_id,player_id,team_id)
                            WHERE lp.season_id=c.season_id AND lp.match_id=c.match_id
                              AND lp.player_id=c.player_id AND lp.team_id=c.team_id AND lp.is_starter
                            RETURNING lp.match_id, c.competition_season_id, lp.player_id, lp.team_id""",
                        dict(mids=mids, seasons=seasons, games=games, players=players, teams=teams),
                    ).fetchall()
                    if flipped_rows:
                        fl_mids = sorted({int(r[0]) for r in flipped_rows})
                        conn.execute("UPDATE core.matches SET revision=revision+1, updated_at=now() WHERE id=ANY(%s)", (fl_mids,))
                        _bump_invalidation_tx(
                            conn, mids=fl_mids, eds={ed for _, ed, _, _ in flipped_rows}, queue_dirty=False,
                            player_scopes={(ed, pid, tid) for _, ed, pid, tid in flipped_rows},
                        )
                        summary["rows_flipped"] += len(flipped_rows)
                        updated_mids_all.update(fl_mids)

        # PN-87: Raw-Parquet attested reconciliation pass for ANY remaining Opta-owned >11 starter team-matches!
        rem_over11_rows = conn.execute(
            """SELECT lp.season_id, lp.match_id, lp.team_id, m.competition_season_id, m.home_team_id, m.away_team_id
                FROM core.lineup_players lp
                JOIN core.matches m ON m.id = lp.match_id AND m.season_id = lp.season_id
                LEFT JOIN ops.family_provenance f ON f.match_id=m.id AND f.family='lineups'
                WHERE lp.season_id >= 2021
                  AND coalesce(f.provider='opta', m.source='opta' AND NOT EXISTS (
                      SELECT 1 FROM core.provider_ids p
                      WHERE p.entity_type='match' AND p.provider='pitchapi' AND p.entity_id=m.id AND p.is_current
                  ))
                GROUP BY 1, 2, 3, 4, 5, 6
                HAVING count(*) FILTER (WHERE lp.is_starter IS TRUE) > 11
                ORDER BY lp.match_id, lp.team_id NULLS LAST"""
        ).fetchall()
        # P2-1 + P0-1: Handle nullable core.lineup_players.team_id safely & require tid IN (home_team_id, away_team_id)!
        valid_over11_rows: list[tuple[int, int, int, int]] = []
        held = _held_starting_sides(conn, sorted({row[1] for row in rem_over11_rows}))
        for sid_r, mid_r, tid_r, ed_r, ht_r, at_r in rem_over11_rows:
            if tid_r is None or tid_r not in (ht_r, at_r) or (mid_r, tid_r) in held:
                summary["skipped_unattested"] += 1
                continue
            valid_over11_rows.append((sid_r, mid_r, tid_r, ed_r))
        if not valid_over11_rows:
            summary["matches_updated"] = len(updated_mids_all)
            return summary

        # Load all core.lineup_players rows on remaining >11 (season_id, match_id, team_id) groups
        rem_smt_ed: list[tuple[int, int, int, int]] = []
        db_lp_all_by_smt: dict[tuple[int, int, int], set[int]] = defaultdict(set)
        db_lp_starters_by_smt: dict[tuple[int, int, int], set[int]] = defaultdict(set)
        cand_mids_all = sorted({r[1] for r in valid_over11_rows})
        cand_smt_set = {(r[0], r[1], r[2]) for r in valid_over11_rows}
        for sid_r, mid_r, tid_r, pid_r, is_st_r in conn.execute(
            """SELECT season_id, match_id, team_id, player_id, is_starter
               FROM core.lineup_players
               WHERE season_id >= 2021 AND match_id = ANY(%s)""",
            (cand_mids_all,),
        ).fetchall():
            smt = (sid_r, mid_r, tid_r)
            if smt not in cand_smt_set:
                continue
            pid_i = int(pid_r)
            db_lp_all_by_smt[smt].add(pid_i)
            if is_st_r is True and (int(sid_r), int(mid_r), pid_i) not in sql_flipped_triples:
                db_lp_starters_by_smt[smt].add(pid_i)

        for sid_i, mid_i, tid_i, ed_i in valid_over11_rows:
            smt = (sid_i, mid_i, tid_i)
            if len(db_lp_starters_by_smt.get(smt, ())) > 11:
                rem_smt_ed.append((sid_i, mid_i, tid_i, ed_i))

        if not rem_smt_ed:
            summary["matches_updated"] = len(updated_mids_all)
            return summary

        from .ownership import (
            _is_opta_owned,
            _iter_parquet_filtered_batches,
            _load_match_family_provenance,
            _load_player_opta_aliases,
            _materialize_asset_if_needed,
            _player_has_match_activity,
            _record_agg_pending_tx,
            _replay_opta_match_facts_from_parquets,
            _scan_opta_player_stats_presence,
        )

        rem_mids = sorted({m for _s, m, _t, _e in rem_smt_ed})
        omids_by_mid = dict(conn.execute(
            """SELECT entity_id, provider_key
               FROM core.provider_ids
               WHERE entity_type = 'match' AND provider = 'opta' AND is_current AND entity_id = ANY(%s)""",
            (rem_mids,),
        ).fetchall())

        attested_smt_ed: list[tuple[int, int, int, int | None, str]] = []
        for sid_i, mid_i, tid_i, ed_i in rem_smt_ed:
            omid = omids_by_mid.get(mid_i)
            if omid is None:
                summary["skipped_unattested"] += 1
                continue
            attested_smt_ed.append((sid_i, mid_i, tid_i, ed_i, omid))

        if not attested_smt_ed:
            summary["matches_updated"] = len(updated_mids_all)
            return summary

        target_omids = {om for _s, _m, _t, _e, om in attested_smt_ed}
        remote_allowed = (opta_lineups_path is None)

        def _get_ov_scratch() -> Path:
            nonlocal ephemeral_scratch
            if scratch_dir is not None:
                return Path(scratch_dir)
            if ephemeral_scratch is None:
                ephemeral_scratch = Path(tempfile.mkdtemp(prefix="vega-panna-over11-"))
            return ephemeral_scratch

        if opta_lineups_path is None:
            if scratch_dir is not None and (Path(scratch_dir) / "opta_lineups.parquet").is_file():
                opta_lineups_path = Path(scratch_dir) / "opta_lineups.parquet"
            else:
                lu_p, should_del_lu = _materialize_asset_if_needed("opta_lineups", _get_ov_scratch(), None)
                opta_lineups_path = lu_p
                if should_del_lu:
                    temp_cleanup.append(lu_p)

        lu_file = Path(opta_lineups_path)
        if not lu_file.is_file():
            raise FileNotFoundError(f"MISSING_OPTA_LINEUPS_FILE: {lu_file}")
        lu_schema_names = set(ds.dataset(lu_file, format="parquet").schema.names)
        missing_lu_cols = sorted({"match_id", "team_id", "player_id", "is_starter"} - lu_schema_names)
        if missing_lu_cols:
            raise ValueError(f"MISSING_REQUIRED_COLUMNS: opta_lineups missing {missing_lu_cols}")

        from .ingest import _opta_team_map

        opta_teams = _opta_team_map(conn)
        raw_side = {}
        # Predicate-pushdown scan opta_lineups.parquet for target_omids (P0-2b + P1-2a/b)
        raw_all_okeys_by_omid: dict[str, set[str]] = defaultdict(set)
        raw_rows_by_omid_vtid: dict[tuple[str, int], dict[str, tuple[bool, str | None, int | None, int | None, int | None]]] = defaultdict(dict)
        corrupt_omid_vtid: set[tuple[str, int]] = set()
        corrupt_omids_lu: set[str] = set()
        contradictory_mts: set[tuple[str, int]] = set()
        for n, cols in _iter_parquet_filtered_batches(
            lu_file,
            target_omids,
            ("match_id", "team_id", "player_id", "position", "is_starter", "sub_on_minute", "formation_place", "minutes_played"),
        ):
            m_col = cols["match_id"]
            t_col = cols["team_id"]
            p_col = cols["player_id"]
            pos_col = cols.get("position")
            st_col = cols["is_starter"]
            sub_col = cols.get("sub_on_minute")
            fp_col = cols.get("formation_place")
            min_col = cols.get("minutes_played")
            for i in range(n):
                omid = safe_str(m_col[i])
                if not omid or omid not in target_omids:
                    continue
                opid = safe_str(p_col[i])
                otid = safe_str(t_col[i])
                if not opid or not otid:
                    corrupt_omids_lu.add(omid)
                    continue
                raw_all_okeys_by_omid[omid].add(opid)
                vtid = opta_teams.get(otid)
                side = vtid if vtid is not None else otid
                if raw_side.setdefault((omid, opid), side) != side:
                    corrupt_omids_lu.add(omid)
                    continue
                if vtid is None:
                    continue
                key_mt = (omid, vtid)
                raw_st = st_col[i]
                # P1-2a: Treat raw_st is None as corrupt/unknown, NOT False!
                if raw_st is not True and raw_st is not False:
                    corrupt_omid_vtid.add(key_mt)
                    continue
                pos_s = safe_str(pos_col[i]) if pos_col is not None else None
                pos_l = (pos_s or "").lower()
                sub_v = safe_smallint(sub_col[i]) if sub_col is not None else None
                fp_v = safe_smallint(fp_col[i]) if fp_col is not None else None
                min_v = safe_smallint(min_col[i]) if min_col is not None else None
                # P0-2b: Contradictory raw is_starter=True + formation_place=1..11 + pos!='substitute' + sub_on_minute > 0
                # (e.g. Godoy Cruz vs Talleres 32jiojczibr9gcvlhi58ihp0) -> NEVER demote by sub_on_minute; route via gameStarted==1!
                is_contra_st_sub = (
                    raw_st is True
                    and pos_l != "substitute"
                    and fp_v is not None and 1 <= fp_v <= 11
                    and sub_v is not None and sub_v > 0
                )
                if is_contra_st_sub:
                    contradictory_mts.add(key_mt)
                    norm_st = True
                else:
                    norm_st = raw_st and pos_l != "substitute" and (sub_v is None or sub_v <= 0)
                current = (norm_st, pos_s, sub_v, fp_v, min_v)
                previous = raw_rows_by_omid_vtid[key_mt].get(opid)
                if previous is not None:
                    # Only fill missing cells. Conflicting times must not be
                    # spliced into a substitution neither report described.
                    if any(a is not None and b is not None and a != b for a, b in zip(previous, current, strict=True)):
                        corrupt_omid_vtid.add(key_mt)
                        continue
                    current = tuple(a if a is not None else b for a, b in zip(previous, current, strict=True))
                raw_rows_by_omid_vtid[key_mt][opid] = current

        # Build initial raw_starters per (omid, vtid), routing contradictory & raw >11 team-matches to gameStarted=1!
        raw_starters_by_mt: dict[tuple[str, int], set[str]] = {}
        need_gs_mts: set[tuple[str, int]] = set()
        for _sid, _mid, tid_i, _ed, omid in attested_smt_ed:
            mt_key = (omid, tid_i)
            if omid in corrupt_omids_lu or mt_key in corrupt_omid_vtid:
                continue
            rmap = raw_rows_by_omid_vtid.get(mt_key)
            if not rmap:
                continue
            if mt_key in contradictory_mts:
                # P0-2b: Resolve contradictory starter+sub_on ONLY via exact-11 gameStarted == 1, else fail closed!
                need_gs_mts.add(mt_key)
                raw_starters_by_mt[mt_key] = set()
                continue
            st_set = {opid for opid, info in rmap.items() if info[0]}
            if len(st_set) > 11:
                fp_ok = [
                    (opid, info[3])
                    for opid, info in rmap.items()
                    if info[0] and info[3] is not None and 1 <= info[3] <= 11
                ]
                if len(fp_ok) == 11 and len({fp for _o, fp in fp_ok}) == 11:
                    st_set = {opid for opid, _fp in fp_ok}
                else:
                    need_gs_mts.add(mt_key)
            raw_starters_by_mt[mt_key] = st_set

        # P0-4: Preload ALL Opta aliases (including transitively merged players!) & stamped opta_player_key
        all_db_pids = sorted({
            pid
            for sid_i, mid_i, tid_i, _ed, _om in attested_smt_ed
            for pid in db_lp_all_by_smt.get((sid_i, mid_i, tid_i), ())
        })
        all_okeys_by_pid = _load_player_opta_aliases(conn, all_db_pids)

        has_old_okey_col = bool(
            conn.execute(
                """SELECT EXISTS (
                     SELECT 1 FROM information_schema.columns
                     WHERE table_schema = 'core' AND table_name = 'opta_lineup_details' AND column_name = 'opta_player_key'
                   )"""
            ).fetchone()[0]
        )
        okey_sel = "opta_player_key" if has_old_okey_col else "NULL::text"
        db_old_meta: dict[tuple[int, int, int], str | None] = {}
        detail_versions = {}
        db_old_fp_xi_raw: dict[tuple[int, int, int], list[tuple[int, int]]] = defaultdict(list)
        db_old_has_fp: set[tuple[int, int, int]] = set()
        att_mids_list = sorted({m for _s, m, _t, _e, _om in attested_smt_ed})
        for sid_r, mid_r, tid_r, pid_r, ok_r, pos_r, fp_r, sub_on_r, stamp in conn.execute(
            f"""SELECT d.season_id, d.match_id, d.team_id, d.player_id, {okey_sel},
                       d.position, d.formation_place, d.sub_on_minute, d.xmin::text
                FROM core.opta_lineup_details d
                JOIN core.matches m ON m.id=d.match_id AND m.season_id=d.season_id
                LEFT JOIN ops.family_provenance f ON f.match_id=m.id AND f.family='lineups'
                WHERE d.season_id>=2021 AND d.match_id=ANY(%s) AND coalesce(f.provider='opta', m.source='opta')""",
            (att_mids_list,),
        ).fetchall():
            sid_i_r, mid_i_r, pid_i_r = int(sid_r), int(mid_r), int(pid_r)
            detail_versions[(sid_r, mid_r, pid_r)] = (tid_r, stamp)
            db_old_meta[(sid_i_r, mid_i_r, pid_i_r)] = str(ok_r) if ok_r else None
            if fp_r is not None and 1 <= int(fp_r) <= 11:
                db_old_has_fp.add((sid_i_r, mid_i_r, pid_i_r))
                if (
                    tid_r is not None
                    and (str(pos_r or "").strip().lower() != "substitute")
                    and (sub_on_r is None or int(sub_on_r) <= 0)
                ):
                    db_old_fp_xi_raw[(sid_i_r, mid_i_r, int(tid_r))].append((pid_i_r, int(fp_r)))
        db_exact11_fp_pids: dict[tuple[int, int, int], set[int]] = {}
        for smt_k, pairs_fp in db_old_fp_xi_raw.items():
            if len(pairs_fp) == 11 and len({fp for _p, fp in pairs_fp}) == 11:
                db_exact11_fp_pids[smt_k] = {p for p, _fp in pairs_fp}

        # Preload substitution ev.related_player_id (subbed-on players) on Opta-owned candidate matches (PN-92B / PN-94)
        sub_on_minutes = {
            (sid, mid, tid, pid): minute
            for sid, mid, tid, pid, minute in conn.execute(
                """SELECT season_id, match_id, team_id, related_player_id, min(minute)
                   FROM core.match_events
                   WHERE season_id >= 2021 AND match_id = ANY(%s)
                     AND event_type = 'substitution' AND related_player_id IS NOT NULL
                   GROUP BY 1, 2, 3, 4""",
                (att_mids_list,),
            )
        }

        # Collect omids needing opta_player_stats.parquet (gameStarted=1 fallback OR Case B ghost stat safety verification)
        need_ps_omids: set[str] = {om for om, _t in need_gs_mts}
        for sid_i, mid_i, tid_i, _ed, omid in attested_smt_ed:
            mt_key = (omid, tid_i)
            rmap = raw_rows_by_omid_vtid.get(mt_key)
            if not rmap:
                continue
            raw_omid_okeys = raw_all_okeys_by_omid.get(omid, set())
            for pid_i in db_lp_starters_by_smt.get((sid_i, mid_i, tid_i), ()):
                p_oks = set(all_okeys_by_pid.get(pid_i, ()))
                old_ok = db_old_meta.get((sid_i, mid_i, pid_i))
                if old_ok:
                    p_oks.add(old_ok)
                if not (p_oks & raw_omid_okeys):
                    need_ps_omids.add(omid)
                    break

        ps_scan = None
        if need_ps_omids:
            if opta_player_stats_path is None:
                if scratch_dir is not None and (Path(scratch_dir) / "opta_player_stats.parquet").is_file():
                    opta_player_stats_path = Path(scratch_dir) / "opta_player_stats.parquet"
                elif remote_allowed:
                    ps_p, should_del_ps = _materialize_asset_if_needed("opta_player_stats", _get_ov_scratch(), None)
                    opta_player_stats_path = ps_p
                    if should_del_ps:
                        temp_cleanup.append(ps_p)
            if opta_player_stats_path is not None:
                ps_scan = _scan_opta_player_stats_presence(
                    Path(opta_player_stats_path), need_ps_omids, include_game_started_by_team=True,
                )

        # P1-2c: Exact-11 UN-INTERSECTED gameStarted==1 subset fallback!
        if need_gs_mts and ps_scan is not None:
            gs_by_omid_vtid: dict[tuple[str, int], set[str]] = defaultdict(set)
            for (om_k, otid_k), ops in ps_scan["game_started_by_omid_tid"].items():
                if om_k in ps_scan["corrupt_omids"]:
                    continue
                vt_k = opta_teams.get(otid_k)
                if vt_k is not None and (om_k, vt_k) in need_gs_mts:
                    gs_by_omid_vtid[(om_k, vt_k)].update(ops)
            for mt_key in need_gs_mts:
                rmap = raw_rows_by_omid_vtid.get(mt_key) or {}
                gs_all = gs_by_omid_vtid.get(mt_key, set())
                if len(gs_all) == 11 and gs_all.issubset(rmap.keys()):
                    raw_starters_by_mt[mt_key] = set(gs_all)

        # Map all raw attested starter Opta keys -> current active Agonetic player_id (merged_into IS NULL)
        all_raw_starter_okeys = sorted({
            opid
            for mt_key, st_set in raw_starters_by_mt.items()
            if 1 <= len(st_set) <= 11
            for opid in st_set
        })
        def starter_owners(db, keys, *, lock=False):
            statement = """SELECT pi.provider_key, pi.entity_id
                           FROM core.provider_ids pi
                           JOIN core.players p ON p.id=pi.entity_id AND p.merged_into IS NULL
                           WHERE pi.entity_type='player' AND pi.provider='opta'
                             AND pi.is_current AND pi.provider_key=ANY(%s)"""
            if lock:
                statement += " ORDER BY pi.provider_key FOR SHARE OF pi"
            return dict(db.execute(statement, (sorted(keys),)).fetchall()) if keys else {}

        okey_to_cur_vpid = starter_owners(conn, all_raw_starter_okeys)
        fam_prov, _ = _load_match_family_provenance(conn, att_mids_list)
        # A retired key still means another provider may own the player's
        # statistics. Only explicit Opta evidence permits deletion in that case.
        any_pitch_key_mids = {
            int(r[0])
            for r in conn.execute(
                "SELECT DISTINCT entity_id FROM core.provider_ids WHERE entity_type='match' AND provider='pitchapi' AND entity_id = ANY(%s)",
                (att_mids_list,),
            ).fetchall()
        }

        # Build per-match reconciliation plans:
        # - Case A (`flips`): attested substitutes / non-starters or Opta-only substitution ev.player_id
        # - Case B (`ghosts`): Opta-only stale ghosts (with PN-92B raw-Parquet replay if OVER11_GHOST_HAS_ACTIONS)
        # - Case C (`dual_forecasts`): dual-linked exact11_fp Opta-owned matches with stale PitchAPI `old IS NULL` rows
        plans_by_sm: dict[tuple[int, int], dict] = {}
        for sid_i, mid_i, tid_i, ed_i, omid in attested_smt_ed:
            mt_key = (omid, tid_i)
            if omid in corrupt_omids_lu or mt_key in corrupt_omid_vtid:
                summary["skipped_unattested"] += 1
                continue
            r_starters = raw_starters_by_mt.get(mt_key)
            rmap = raw_rows_by_omid_vtid.get(mt_key)
            db_st_p = db_lp_starters_by_smt.get((sid_i, mid_i, tid_i), set())
            if mt_key in contradictory_mts and not r_starters:
                # A replay can fill missing data, but only eleven independent
                # gameStarted flags resolve a contradictory team sheet.
                summary["skipped_unattested"] += 1
                continue
            if not r_starters or len(r_starters) > 11:
                if mid_i not in any_pitch_key_mids and len(db_st_p) > 11:
                    sub_ev_flips = [
                        (p, "Substitute", sub_on_minutes[(sid_i, mid_i, tid_i, p)], None)
                        for p in sorted(db_st_p)
                        if (sid_i, mid_i, tid_i, p) in sub_on_minutes and (sid_i, mid_i, p) not in db_old_has_fp
                    ]
                    if sub_ev_flips and (len(db_st_p) - len(sub_ev_flips)) >= 11:
                        keep_st = db_st_p - {p for p, _pos, _sm, _mn in sub_ev_flips}
                        ent = plans_by_sm.setdefault((sid_i, mid_i), {"omid": omid, "ed": ed_i, "teams": {}})
                        ent["teams"][tid_i] = {
                            "starters": keep_st,
                            "starter_keys": {},
                            "flips": [],
                            "sub_ev_flips": sub_ev_flips,
                            "ghosts": [],
                            "dual_forecasts": [],
                        }
                        continue
                summary["skipped_unattested"] += 1
                continue
            att_vpids = {okey_to_cur_vpid[k] for k in r_starters if k in okey_to_cur_vpid}
            if len(att_vpids) != len(r_starters) or not att_vpids.issubset(db_st_p):
                summary["skipped_unattested"] += 1
                continue

            extra_starters = sorted(db_st_p - att_vpids)
            if not extra_starters:
                continue
            flips_t: list[tuple[int, str | None, int | None, int | None]] = []
            sub_ev_flips_t: list[tuple[int, str | None, int | None, int | None]] = []
            ghosts_t: list[tuple[int, bool, str | None, set[str]]] = []
            dual_fc_t: list[tuple[int, bool, set[str]]] = []
            raw_omid_okeys = raw_all_okeys_by_omid.get(omid, set())
            raw_team_okeys = set(rmap.keys())
            complete_xi = (len(r_starters) == 11)
            is_exact11_fp = (
                complete_xi
                and db_exact11_fp_pids.get((sid_i, mid_i, tid_i)) == att_vpids
            )
            explicit_opta_lu = (fam_prov.get((mid_i, "lineups")) == "opta")

            for pid_i in extra_starters:
                p_oks = set(all_okeys_by_pid.get(pid_i, ()))
                old_ok = db_old_meta.get((sid_i, mid_i, pid_i))
                if old_ok:
                    p_oks.add(old_ok)
                if p_oks & r_starters:
                    summary["skipped_unattested"] += 1
                    continue
                # P1-2d: Check opposing-side appearance BEFORE allowing an own-team Case A flip or forecast prune!
                if (p_oks & raw_omid_okeys) - raw_team_okeys:
                    summary["skipped_unattested"] += 1
                    continue
                matched_team_oks = sorted(p_oks & raw_team_okeys)
                if matched_team_oks:
                    # P1-5a: On dual matches, require opta_lineup_details before Case A flips too!
                    if mid_i in any_pitch_key_mids and (sid_i, mid_i, pid_i) not in db_old_meta:
                        summary["skipped_unattested"] += 1
                        continue
                    # Case A: Attested substitute / non-starter in raw opta_lineups (or non-gameStarted=1)
                    raw_info = rmap[matched_team_oks[0]]
                    flips_t.append((pid_i, raw_info[1], raw_info[2], raw_info[4]))
                    continue

                # Case C (PN-92B): Dual-linked Opta-owned exact11_fp stale PitchAPI pre-match forecast row (`old IS NULL`)
                if (
                    mid_i in any_pitch_key_mids
                    and (sid_i, mid_i, pid_i) not in db_old_meta
                    and explicit_opta_lu
                    and is_exact11_fp
                ):
                    if ps_scan is None or omid not in ps_scan["present_omids"] or omid in ps_scan["corrupt_omids"]:
                        summary["skipped_unattested"] += 1
                        continue
                    ps_played = ps_scan["played_mins_by_omid"].get(omid, {})
                    ps_pos = ps_scan["pos_stat_no_mins_by_omid"].get(omid, set())
                    if any((pk in ps_played or pk in ps_pos) for pk in p_oks):
                        summary["skipped_unattested"] += 1
                        continue
                    # P0 #8: Require non-empty Opta key set `p_oks` before trusting Opta player_stats to purge PMS!
                    can_purge_pms_fc = False
                    if p_oks:
                        ps_znull = ps_scan["zero_stat_null_mins_by_omid"].get(omid, set())
                        has_unatt_znull = any(pk in ps_znull for pk in p_oks) and not ps_scan["has_touches_col"]
                        if not has_unatt_znull and _is_opta_owned(mid_i, "player_stats", fam_prov, any_pitch_key_mids):
                            can_purge_pms_fc = True
                    dual_fc_t.append((pid_i, can_purge_pms_fc, set(p_oks)))
                    continue

                # Case B (ghost) vs Opta-only sub_ev_flips (P0 #7):
                # NEVER take a pre-replay sub_ev_flips shortcut for a Case-B-eligible ghost on a complete_xi match,
                # because a pre-Phase-2 hijacked DB substitution event must be replayed from opta_events.parquet first!
                is_opta_sub_ev_cand = (
                    mid_i not in any_pitch_key_mids
                    and complete_xi
                    and (sid_i, mid_i, tid_i, pid_i) in sub_on_minutes
                    and (sid_i, mid_i, pid_i) not in db_old_has_fp
                )
                can_be_ghost = True
                if not p_oks or not complete_xi:
                    can_be_ghost = False
                elif mid_i in any_pitch_key_mids and (sid_i, mid_i, pid_i) not in db_old_meta:
                    # Never delete a PitchAPI-written lineup row lacking opta_lineup_details without exact11_fp!
                    can_be_ghost = False
                elif ps_scan is None or omid in ps_scan["corrupt_omids"]:
                    # P1-1: Require a usable non-corrupt ps_scan before ANY Case B ghost deletion!
                    can_be_ghost = False
                else:
                    ps_played = ps_scan["played_mins_by_omid"].get(omid, {})
                    ps_pos = ps_scan["pos_stat_no_mins_by_omid"].get(omid, set())
                    if any((pk in ps_played or pk in ps_pos) for pk in p_oks):
                        can_be_ghost = False

                if not can_be_ghost:
                    if is_opta_sub_ev_cand:
                        # Player has played mins / unverified ps_scan / no Opta key -> cannot purge as ghost;
                        # route to sub_ev_flips_t (which STILL replays opta_events.parquet & re-verifies post-replay!).
                        sub_ev_flips_t.append((pid_i, "Substitute", sub_on_minutes[(sid_i, mid_i, tid_i, pid_i)], None))
                    else:
                        summary["skipped_unattested"] += 1
                    continue

                can_purge_pms = False
                if omid in ps_scan["present_omids"]:
                    ps_znull = ps_scan["zero_stat_null_mins_by_omid"].get(omid, set())
                    has_unatt_znull = any(pk in ps_znull for pk in p_oks) and not ps_scan["has_touches_col"]
                    if not has_unatt_znull and _is_opta_owned(mid_i, "player_stats", fam_prov, any_pitch_key_mids):
                        can_purge_pms = True
                ghosts_t.append((pid_i, can_purge_pms, old_ok, set(p_oks)))

            if flips_t or sub_ev_flips_t or ghosts_t or dual_fc_t:
                ent = plans_by_sm.setdefault((sid_i, mid_i), {"omid": omid, "ed": ed_i, "teams": {}})
                ent["teams"][tid_i] = {
                    "starters": att_vpids,
                    "starter_keys": {k: okey_to_cur_vpid[k] for k in r_starters},
                    "flips": flips_t,
                    "sub_ev_flips": sub_ev_flips_t,
                    "ghosts": ghosts_t,
                    "dual_forecasts": dual_fc_t,
                }

        # PN-92B (P0 #7 + P1 #1 + P2 #1): On Opta-only matches whose Case B ghosts have DB actions/events/shots,
        # OR that have Opta-only `sub_ev_flips` candidates, replay ONLY the affected fact families in ONE consolidated
        # `_replay_opta_match_facts_from_parquets` pass (dry-run simulates identically!) so hijacked pre-Phase-2 facts
        # re-attribute onto their true players before final ghost/sub classification!
        replay_all_sm: list[tuple[int, int, str]] = []
        replay_ma_mids: set[int] = set()
        replay_ev_mids: set[int] = set()
        replay_sh_mids: set[int] = set()
        for (sid_i, mid_i), plan_m in sorted(plans_by_sm.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            if mid_i in any_pitch_key_mids:
                continue
            g_pids = sorted({p for tp in plan_m["teams"].values() for p, _cp, _oo, _po in tp["ghosts"]})
            has_sub_flips_m = any(tp.get("sub_ev_flips") for tp in plan_m["teams"].values())
            if not g_pids and not has_sub_flips_m:
                continue
            omid_m = plan_m["omid"]
            need_ma = False
            need_ev = bool(has_sub_flips_m)
            need_sh = False
            if g_pids:
                g_aliases = sorted({a for tp in plan_m["teams"].values() for _p, _cp, _oo, po in tp["ghosts"] for a in po if a})
                need_ma = bool(
                    conn.execute(
                        """SELECT EXISTS (
                             SELECT 1 FROM core.match_actions
                             WHERE season_id = %s AND match_id = %s
                               AND (player_id = ANY(%s) OR (player_id IS NULL AND source_player_key = ANY(%s)))
                           )""",
                        (sid_i, mid_i, g_pids, g_aliases),
                    ).fetchone()[0]
                )
                if not need_ev:
                    need_ev = bool(
                        conn.execute(
                            """SELECT EXISTS (
                                 SELECT 1 FROM core.match_events
                                 WHERE season_id = %s AND match_id = %s
                                   AND (player_id = ANY(%s) OR related_player_id = ANY(%s))
                               )""",
                            (sid_i, mid_i, g_pids, g_pids),
                        ).fetchone()[0]
                    )
                need_sh = bool(
                    conn.execute(
                        """SELECT EXISTS (
                             SELECT 1 FROM core.shots
                             WHERE season_id = %s AND match_id = %s
                               AND (player_id = ANY(%s) OR keeper_id = ANY(%s))
                           )""",
                        (sid_i, mid_i, g_pids, g_pids),
                    ).fetchone()[0]
                )
            if need_ma:
                replay_ma_mids.add(mid_i)
            if need_ev:
                replay_ev_mids.add(mid_i)
            if need_sh:
                replay_sh_mids.add(mid_i)
            if need_ma or need_ev or need_sh:
                replay_all_sm.append((sid_i, mid_i, omid_m))

        sim_ma_by_sm: dict[tuple[int, int], dict] = {}
        sim_unres_ma_by_sm: dict[tuple[int, int], list] = {}
        sim_ev_by_sm: dict[tuple[int, int], list] = {}
        sim_sh_by_sm: dict[tuple[int, int], set] = {}
        replayed_mids_all: set[int] = set()
        replayed_ev_mids: set[int] = set()
        replayed_sh_mids: set[int] = set()
        ov_actions_dir = Path(scratch_dir) if scratch_dir is not None else None
        if replay_all_sm:
            r_all = _replay_opta_match_facts_from_parquets(
                conn,
                replay_all_sm,
                replay_actions=bool(replay_ma_mids),
                replay_events=bool(replay_ev_mids),
                replay_shots=bool(replay_sh_mids),
                actions_mids_filter=replay_ma_mids,
                events_mids_filter=replay_ev_mids,
                shots_mids_filter=replay_sh_mids,
                scratch_dir=_get_ov_scratch(),
                allow_remote=remote_allowed,
                opta_actions_dir=ov_actions_dir,
                dry_run=dry_run,
            )
            sim_ma_by_sm = r_all["simulated_actions_by_sm"]
            sim_unres_ma_by_sm = r_all["simulated_unres_actions_by_sm"]
            sim_ev_by_sm = r_all["simulated_events_by_sm"]
            sim_sh_by_sm = r_all["simulated_shots_by_sm"]
            replayed_ev_mids = set(r_all["replayed_events_mids"])
            replayed_sh_mids = set(r_all["replayed_shots_mids"])
            replayed_mids_all = (
                set(r_all["replayed_actions_mids"])
                | replayed_ev_mids
                | replayed_sh_mids
            )
        summary["opta_replayed_matches"] = len(replayed_mids_all)

        # Shot invalidation is recorded atomically inside each shot-replay tx; drain agg.shot_xg cleanly here!
        if not dry_run and replayed_sh_mids:
            from .ingest import _SHOTS_AGG_PENDING_TAG, _drain_shots_agg_pending

            agg_sh_target = calc_conn or conn
            if not _can_delete_agg(agg_sh_target):
                summary["status"] = "incomplete"
            else:
                _drain_shots_agg_pending(conn, calc_conn=calc_conn)
                if conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM ops.panna_sync_state WHERE release_tag = %s AND status = 'pending')",
                    (_SHOTS_AGG_PENDING_TAG,),
                ).fetchone()[0]:
                    summary["status"] = "incomplete"

        def _player_has_extra_pitch_facts(
            cur_q,
            sid_v: int,
            mid_v: int,
            pid_v: int,
            *,
            can_purge_adv_v: bool,
            can_purge_halves_v: bool,
        ) -> bool:
            if cur_q.execute(
                """SELECT EXISTS (SELECT 1 FROM core.player_heatmaps WHERE season_id=%s AND match_id=%s AND player_id=%s)
                   OR EXISTS (SELECT 1 FROM core.pass_network_nodes WHERE season_id=%s AND match_id=%s AND player_id=%s)
                   OR EXISTS (SELECT 1 FROM core.pass_network_edges WHERE season_id=%s AND match_id=%s AND (from_player_id=%s OR to_player_id=%s))
                   OR EXISTS (SELECT 1 FROM core.player_physical_match WHERE season_id=%s AND match_id=%s AND player_id=%s)""",
                (sid_v, mid_v, pid_v, sid_v, mid_v, pid_v, sid_v, mid_v, pid_v, pid_v, sid_v, mid_v, pid_v),
            ).fetchone()[0]:
                return True
            if not can_purge_adv_v and cur_q.execute(
                "SELECT EXISTS (SELECT 1 FROM core.player_match_advanced WHERE season_id=%s AND match_id=%s AND player_id=%s)",
                (sid_v, mid_v, pid_v),
            ).fetchone()[0]:
                return True
            if not can_purge_halves_v and cur_q.execute(
                "SELECT EXISTS (SELECT 1 FROM core.player_match_half_stats WHERE season_id=%s AND match_id=%s AND player_id=%s)",
                (sid_v, mid_v, pid_v),
            ).fetchone()[0]:
                return True
            return False

        def forecast_has_facts(db, sid, mid, pid, keys, *, purge_stats, own_advanced, own_halves):
            if _player_has_match_activity(db, sid, mid, pid, keys):
                return True
            if _player_has_extra_pitch_facts(
                db, sid, mid, pid,
                can_purge_adv_v=purge_stats and own_advanced,
                can_purge_halves_v=purge_stats and own_halves,
            ):
                return True
            return not purge_stats and db.execute(
                "SELECT EXISTS (SELECT 1 FROM core.player_match_stats WHERE season_id=%s AND match_id=%s AND player_id=%s)",
                (sid, mid, pid),
            ).fetchone()[0]

        def _post_replay_has_activity_dry(sid_v: int, mid_v: int, pid_v: int, p_oks_v: set[str]) -> bool:
            sim_a = sim_ma_by_sm.get((sid_v, mid_v))
            sim_e = sim_ev_by_sm.get((sid_v, mid_v))
            sim_s = sim_sh_by_sm.get((sid_v, mid_v))
            if sim_a is None and sim_e is None and sim_s is None:
                return _player_has_match_activity(conn, sid_v, mid_v, pid_v, p_oks_v)
            if sim_a is not None:
                if sim_a.get(pid_v):
                    return True
                # P0 #3: Also check simulated unresolved `player_id IS NULL` actions matching p_oks_v!
                if p_oks_v and any(op_k in p_oks_v for _tc, op_k in sim_unres_ma_by_sm.get((sid_v, mid_v), ()) if op_k):
                    return True
            else:
                alias_l = sorted({str(a) for a in p_oks_v if a})
                if conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM core.match_actions WHERE season_id=%s AND match_id=%s AND player_id=%s)",
                    (sid_v, mid_v, pid_v),
                ).fetchone()[0]:
                    return True
                if alias_l and conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM core.match_actions WHERE season_id=%s AND match_id=%s AND player_id IS NULL AND source_player_key = ANY(%s))",
                    (sid_v, mid_v, alias_l),
                ).fetchone()[0]:
                    return True
            if sim_e is not None:
                if any((vp == pid_v or vr == pid_v) for _et, _mn, vp, vr, _tid in sim_e):
                    return True
            else:
                if conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM core.match_events WHERE season_id=%s AND match_id=%s AND (player_id=%s OR related_player_id=%s))",
                    (sid_v, mid_v, pid_v, pid_v),
                ).fetchone()[0]:
                    return True
            if sim_s is not None:
                if pid_v in sim_s:
                    return True
            else:
                if conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM core.shots WHERE season_id=%s AND match_id=%s AND (player_id=%s OR keeper_id=%s))",
                    (sid_v, mid_v, pid_v, pid_v),
                ).fetchone()[0]:
                    return True
            return False

        if dry_run:
            for (sid_i, mid_i), plan_m in sorted(plans_by_sm.items(), key=lambda kv: (kv[0][1], kv[0][0])):
                m_touched = False
                owns_ps_dry = _is_opta_owned(mid_i, "player_stats", fam_prov, any_pitch_key_mids)
                owns_adv_dry = _is_opta_owned(mid_i, "advanced_players", fam_prov, any_pitch_key_mids)
                owns_halves_dry = _is_opta_owned(mid_i, "player_halves", fam_prov, any_pitch_key_mids)
                incoming = {
                    (side, on) for event, _, _, on, side in sim_ev_by_sm.get((sid_i, mid_i), ())
                    if event == "substitution"
                }
                for tid_i, tplan in sorted(plan_m["teams"].items()):
                    if tplan["flips"]:
                        summary["rows_flipped"] += len(tplan["flips"])
                        m_touched = True
                    if tplan.get("sub_ev_flips"):
                        verified_sub_dry = [p for p, *_ in tplan["sub_ev_flips"]
                                            if mid_i in replayed_ev_mids and (tid_i, p) in incoming]
                        summary["skipped_unattested"] += len(tplan["sub_ev_flips"]) - len(verified_sub_dry)
                        if verified_sub_dry:
                            summary["rows_flipped"] += len(verified_sub_dry)
                            summary["sub_on_event_flipped"] += len(verified_sub_dry)
                            m_touched = True
                    for pid_i, can_pms_fc, p_oks_i in tplan["dual_forecasts"]:
                        if forecast_has_facts(
                            conn, sid_i, mid_i, pid_i, p_oks_i,
                            purge_stats=can_pms_fc and owns_ps_dry,
                            own_advanced=owns_adv_dry, own_halves=owns_halves_dry,
                        ):
                            summary["rows_flipped"] += 1
                            summary["dual_forecasts_demoted"] += 1
                        else:
                            summary["ghost_rows_purged"] += 1
                            summary["dual_forecasts_purged"] += 1
                        m_touched = True
                    for pid_i, can_pms_g, _old_ok, p_oks_i in tplan["ghosts"]:
                        # Check post-replay substitution event first — strictly ONLY when opta_events.parquet replayed mid_i (P1-1 / PN-94)!
                        is_sub_post = (
                            mid_i not in any_pitch_key_mids
                            and mid_i in replayed_ev_mids
                            and (sid_i, mid_i, pid_i) not in db_old_has_fp
                            and (tid_i, pid_i) in incoming
                        )
                        if is_sub_post:
                            summary["rows_flipped"] += 1
                            summary["sub_on_event_flipped"] += 1
                            m_touched = True
                        elif _post_replay_has_activity_dry(sid_i, mid_i, pid_i, p_oks_i) or _player_has_extra_pitch_facts(
                            conn, sid_i, mid_i, pid_i,
                            can_purge_adv_v=can_pms_g and owns_ps_dry and owns_adv_dry,
                            can_purge_halves_v=can_pms_g and owns_ps_dry and owns_halves_dry,
                        ):
                            summary["deferred_has_actions"] += 1
                        elif not (can_pms_g and owns_ps_dry) and bool(
                            conn.execute(
                                "SELECT EXISTS (SELECT 1 FROM core.player_match_stats WHERE season_id=%s AND match_id=%s AND player_id=%s)",
                                (sid_i, mid_i, pid_i),
                            ).fetchone()[0]
                        ):
                            summary["rows_flipped"] += 1
                            m_touched = True
                        else:
                            summary["ghost_rows_purged"] += 1
                            m_touched = True
                if m_touched:
                    updated_mids_all.add(mid_i)
            summary["matches_updated"] = len(updated_mids_all)
            return summary

        def record_arrival(cur, sid, mid, tid, pid, minute):
            if minute is not None and minute > 0:
                cur.execute(
                    """UPDATE core.opta_lineup_details SET sub_on_minute=%s::smallint, updated_at=now()
                       WHERE season_id=%s AND match_id=%s AND team_id=%s AND player_id=%s
                         AND coalesce(sub_on_minute, 0)=0""", (minute, sid, mid, tid, pid),
                )

        def planned_rows(team):
            # Each proposed player change belongs to exactly one category.
            return sum(len(team.get(key, ())) for key in ("flips", "sub_ev_flips", "dual_forecasts", "ghosts"))

        # Live apply per match under core.matches FOR NO KEY UPDATE lock!
        for (sid_i, mid_i), plan_m in sorted(plans_by_sm.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            omid = plan_m["omid"]
            planned_count = sum(planned_rows(team) for team in plan_m["teams"].values())
            asset_key = f"over11_ghost:{sid_i}:{mid_i}:{uuid.uuid4().hex[:8]}"
            # P2 #4: Accumulate all per-match counters locally and merge into `summary` ONLY after tx commit!
            m_flipped = 0
            m_sub_ev_flipped = 0
            m_dual_fc_demoted = 0
            m_dual_fc_purged = 0
            m_purged = 0
            m_skipped = 0
            m_deferred = 0
            m_purged_ghost_pids: set[int] = set()
            with conn.transaction():
                with conn.cursor() as cur:
                    # P2-5 + P0-1: Read competition_season_id, home_team_id, away_team_id from the locked match!
                    m_lock = cur.execute(
                        "SELECT competition_season_id, home_team_id, away_team_id, source FROM core.matches WHERE id = %s FOR NO KEY UPDATE",
                        (mid_i,),
                    ).fetchone()
                    if not m_lock:
                        summary["skipped_unattested"] += planned_count
                        continue
                    live_ed_i = int(m_lock[0])
                    live_valid_sides = {int(t) for t in (m_lock[1], m_lock[2]) if t is not None}
                    # Re-verify current Opta match key & Opta lineups provenance under lock!
                    still_omid = bool(
                        cur.execute(
                            """SELECT EXISTS (
                                 SELECT 1 FROM core.provider_ids
                                 WHERE entity_type='match' AND provider='opta'
                                   AND entity_id=%s AND is_current AND provider_key=%s
                               )""",
                            (mid_i, omid),
                        ).fetchone()[0]
                    )
                    if not still_omid:
                        summary["skipped_unattested"] += planned_count
                        continue
                    live_fam_p, live_pitch_m = _load_match_family_provenance(cur, [mid_i])
                    if (not _is_opta_owned(mid_i, "lineups", live_fam_p, live_pitch_m)
                            or live_fam_p.get((mid_i, "lineups"), m_lock[3]) != "opta"):
                        summary["skipped_unattested"] += planned_count
                        continue
                    live_has_pitch_key = bool(
                        cur.execute(
                            "SELECT EXISTS (SELECT 1 FROM core.provider_ids WHERE entity_type='match' AND provider='pitchapi' AND entity_id=%s)",
                            (mid_i,),
                        ).fetchone()[0]
                    )
                    pitch_history = {mid_i} if live_has_pitch_key else set()
                    owns_ps = _is_opta_owned(mid_i, "player_stats", live_fam_p, pitch_history)
                    owns_adv = _is_opta_owned(mid_i, "advanced_players", live_fam_p, pitch_history)
                    owns_halves = _is_opta_owned(mid_i, "player_halves", live_fam_p, pitch_history)
                    alias_check_pids = sorted({
                        row[0] for team in plan_m["teams"].values()
                        for kind in ("flips", "ghosts", "dual_forecasts") for row in team[kind]
                    })
                    starter_keys = {k: p for team in plan_m["teams"].values() for k, p in team["starter_keys"].items()}
                    owners = sorted(set(alias_check_pids).union(starter_keys.values()))
                    if owners:
                        locked = cur.execute(
                            """SELECT id FROM core.players WHERE id=ANY(%s) AND merged_into IS NULL
                               ORDER BY id FOR NO KEY UPDATE""", (owners,),
                        ).fetchall()
                        if len(locked) != len(owners) or starter_owners(cur, starter_keys, lock=True) != starter_keys:
                            summary["skipped_unattested"] += planned_count
                            continue
                    live_aliases_m = _load_player_opta_aliases(cur, alias_check_pids)
                    held = _held_starting_sides(cur, [mid_i])

                    m_p_scopes: set[tuple[int, int, int]] = set()
                    m_touched_pids: set[int] = set()

                    for tid_i, tplan in sorted(plan_m["teams"].items()):
                        if tid_i not in live_valid_sides or (mid_i, tid_i) in held:
                            m_skipped += planned_rows(tplan)
                            continue
                        live_lp_rows = cur.execute(
                            """SELECT player_id, is_starter FROM core.lineup_players
                               WHERE season_id=%s AND match_id=%s AND team_id=%s ORDER BY player_id FOR UPDATE""",
                            (sid_i, mid_i, tid_i),
                        ).fetchall()
                        live_st_p = {int(r[0]) for r in live_lp_rows if r[1] is True}
                        if len(live_st_p) <= 11 or not tplan["starters"].issubset(live_st_p):
                            m_skipped += planned_rows(tplan)
                            continue

                        # Case A: Flip attested substitutes / non-starters to is_starter = false
                        for pid_i, raw_pos, raw_sub_on, raw_mins in tplan["flips"]:
                            if pid_i not in live_st_p or pid_i in tplan["starters"]:
                                continue
                            key = (sid_i, mid_i, pid_i)
                            detail = cur.execute(
                                """SELECT d.team_id,d.xmin::text FROM core.opta_lineup_details d
                                   JOIN core.matches m ON m.id=d.match_id AND m.season_id=d.season_id
                                   LEFT JOIN ops.family_provenance f ON f.match_id=m.id AND f.family='lineups'
                                   WHERE d.season_id=%s AND d.match_id=%s AND d.player_id=%s
                                     AND coalesce(f.provider='opta', m.source='opta') FOR UPDATE OF d""", key,
                            ).fetchone()
                            if (live_aliases_m[pid_i] != all_okeys_by_pid[pid_i]
                                    or detail != detail_versions.get(key)
                                    or (detail is not None and detail[0] != tid_i)
                                    or (live_has_pitch_key and detail is None)):
                                m_skipped += 1
                                continue
                            r_u = cur.execute(
                                """UPDATE core.lineup_players
                                   SET is_starter = false
                                   WHERE season_id = %s AND match_id = %s AND team_id = %s
                                     AND player_id = %s AND is_starter IS TRUE""",
                                (sid_i, mid_i, tid_i, pid_i),
                            )
                            if (r_u.rowcount or 0) > 0:
                                m_flipped += 1
                                m_touched_pids.add(pid_i)
                                m_p_scopes.add((live_ed_i, pid_i, tid_i))
                                if raw_pos is not None or raw_sub_on is not None or raw_mins is not None:
                                    # P2-2: Overwrite stale wrong sub_on_minute / minutes_played with verified raw Parquet values!
                                    sub_pos_override = raw_pos if (raw_pos is not None and raw_pos.lower() == "substitute") else None
                                    sub_on_pos = raw_sub_on if (raw_sub_on is not None and raw_sub_on > 0) else None
                                    cur.execute(
                                        """UPDATE core.opta_lineup_details
                                           SET position = coalesce(%s::text, position, %s::text),
                                               sub_on_minute = CASE
                                                 WHEN %s::smallint IS NOT NULL THEN %s::smallint
                                                 ELSE sub_on_minute
                                               END,
                                               minutes_played = coalesce(%s::smallint, minutes_played),
                                               updated_at = now()
                                           WHERE season_id = %s AND match_id = %s AND player_id = %s""",
                                        (sub_pos_override, raw_pos, sub_on_pos, sub_on_pos, raw_mins, sid_i, mid_i, pid_i),
                                    )

                        # Case A2 (PN-92B / P0 #7 / P1-1): Re-verify post-replay substitution ev.player_id ONLY when replayed!
                        sub_ev_cands = tplan.get("sub_ev_flips", ())
                        if sub_ev_cands and not live_has_pitch_key:
                            if mid_i not in replayed_ev_mids:
                                m_skipped += len(sub_ev_cands)
                            else:
                                verified_live_subs: list[tuple[int, int | None]] = []
                                for pid_i, _raw_pos, raw_sub_on, _raw_mins in sub_ev_cands:
                                    if pid_i not in live_st_p or pid_i in tplan["starters"]:
                                        continue
                                    sub_r = cur.execute(
                                        """SELECT count(*), min(minute) FROM core.match_events
                                           WHERE season_id = %s AND match_id = %s
                                             AND event_type = 'substitution' AND related_player_id = %s AND team_id = %s""",
                                        (sid_i, mid_i, pid_i, tid_i),
                                    ).fetchone()
                                    if sub_r is not None and int(sub_r[0] or 0) > 0:
                                        verified_live_subs.append((pid_i, int(sub_r[1]) if sub_r[1] is not None else raw_sub_on))
                                    else:
                                        m_skipped += 1
                                for pid_i, sub_min_v in verified_live_subs:
                                    r_u = cur.execute(
                                        """UPDATE core.lineup_players
                                           SET is_starter = false
                                           WHERE season_id = %s AND match_id = %s AND team_id = %s
                                             AND player_id = %s AND is_starter IS TRUE""",
                                        (sid_i, mid_i, tid_i, pid_i),
                                    )
                                    if (r_u.rowcount or 0) > 0:
                                        m_flipped += 1
                                        m_sub_ev_flipped += 1
                                        m_touched_pids.add(pid_i)
                                        m_p_scopes.add((live_ed_i, pid_i, tid_i))
                                        record_arrival(cur, sid_i, mid_i, tid_i, pid_i, sub_min_v)

                        # Case C (PN-92B / P0 #8): Dual-linked Opta-owned exact11_fp stale PitchAPI pre-match forecast rows
                        if tplan["dual_forecasts"] and live_fam_p.get((mid_i, "lineups")) == "opta":
                            # Re-verify DB exact11_fp under lock before mutating ANY dual forecast row!
                            live_fp_rows = cur.execute(
                                """SELECT player_id, formation_place
                                   FROM core.opta_lineup_details
                                   WHERE season_id = %s AND match_id = %s AND team_id = %s
                                     AND formation_place BETWEEN 1 AND 11
                                     AND lower(coalesce(position, '')) <> 'substitute'
                                     AND (sub_on_minute IS NULL OR sub_on_minute <= 0)""",
                                (sid_i, mid_i, tid_i),
                            ).fetchall()
                            live_fp_ok = (
                                len(live_fp_rows) == 11
                                and len({int(r[1]) for r in live_fp_rows}) == 11
                                and {int(r[0]) for r in live_fp_rows} == tplan["starters"]
                            )
                            if not live_fp_ok:
                                m_skipped += len(tplan["dual_forecasts"])
                            else:
                                for pid_i, can_purge_pms_fc, p_oks_i in tplan["dual_forecasts"]:
                                    if pid_i not in live_st_p or pid_i in tplan["starters"]:
                                        continue
                                    if cur.execute(
                                        "SELECT EXISTS (SELECT 1 FROM core.opta_lineup_details WHERE season_id=%s AND match_id=%s AND player_id=%s)",
                                        (sid_i, mid_i, pid_i),
                                    ).fetchone()[0]:
                                        m_skipped += 1
                                        continue
                                    # P0 #8: Re-verify Opta aliases under lock (skip if player concurrently gained an Opta key!)
                                    live_fc_pks = set(live_aliases_m.get(pid_i, ()))
                                    if not live_fc_pks.issubset(p_oks_i):
                                        m_skipped += 1
                                        continue
                                    if forecast_has_facts(
                                        cur, sid_i, mid_i, pid_i, p_oks_i,
                                        purge_stats=can_purge_pms_fc and owns_ps,
                                        own_advanced=owns_adv, own_halves=owns_halves,
                                    ):
                                        r_ufc = cur.execute(
                                            """UPDATE core.lineup_players
                                               SET is_starter = false
                                               WHERE season_id = %s AND match_id = %s AND team_id = %s
                                                 AND player_id = %s AND is_starter IS TRUE""",
                                            (sid_i, mid_i, tid_i, pid_i),
                                        )
                                        if (r_ufc.rowcount or 0) > 0:
                                            m_flipped += 1
                                            m_dual_fc_demoted += 1
                                            m_touched_pids.add(pid_i)
                                            m_p_scopes.add((live_ed_i, pid_i, tid_i))
                                    else:
                                        r_dfc = cur.execute(
                                            """DELETE FROM core.lineup_players
                                               WHERE season_id = %s AND match_id = %s AND team_id = %s
                                                 AND player_id = %s AND is_starter IS TRUE""",
                                            (sid_i, mid_i, tid_i, pid_i),
                                        )
                                        if (r_dfc.rowcount or 0) <= 0:
                                            continue
                                        m_purged += 1
                                        m_dual_fc_purged += 1
                                        m_touched_pids.add(pid_i)
                                        m_purged_ghost_pids.add(pid_i)
                                        m_p_scopes.add((live_ed_i, pid_i, tid_i))
                                        if can_purge_pms_fc and owns_ps:
                                            del_fc_tbls = ["player_match_stats", "opta_player_match_extra", "opta_player_xmetrics", "opta_shot_aggregates"]
                                            if owns_adv:
                                                del_fc_tbls.append("player_match_advanced")
                                            if owns_halves:
                                                del_fc_tbls.append("player_match_half_stats")
                                            for tbl in del_fc_tbls:
                                                if tbl == "player_match_stats":
                                                    for (del_tid,) in cur.execute(
                                                        "DELETE FROM core.player_match_stats WHERE season_id = %s AND match_id = %s AND player_id = %s RETURNING team_id",
                                                        (sid_i, mid_i, pid_i),
                                                    ).fetchall():
                                                        if del_tid is not None:
                                                            m_p_scopes.add((live_ed_i, pid_i, int(del_tid)))
                                                else:
                                                    cur.execute(
                                                        sql.SQL("DELETE FROM core.{t} WHERE season_id = %s AND match_id = %s AND player_id = %s").format(
                                                            t=sql.Identifier(tbl)
                                                        ),
                                                        (sid_i, mid_i, pid_i),
                                                    )

                        # Case B: Purge unattested stale ghost rows (zero actions/unresolved source_player_key/events/shots!)
                        for pid_i, can_purge_pms, old_ok, p_oks_i in tplan["ghosts"]:
                            if pid_i not in live_st_p or pid_i in tplan["starters"]:
                                continue
                            live_old_r = cur.execute(
                                f"SELECT {okey_sel}, formation_place FROM core.opta_lineup_details WHERE season_id=%s AND match_id=%s AND player_id=%s",
                                (sid_i, mid_i, pid_i),
                            ).fetchone()
                            if live_has_pitch_key and live_old_r is None:
                                m_skipped += 1
                                continue
                            # P0-4: Re-verify opta_player_key & transitive Opta aliases under lock!
                            live_old_ok = str(live_old_r[0]) if (live_old_r and live_old_r[0]) else None
                            live_old_fp = live_old_r[1] if live_old_r else None
                            live_pk_set = set(live_aliases_m.get(pid_i, ()))
                            if live_old_ok:
                                live_pk_set.add(live_old_ok)
                            if live_old_ok != old_ok or not live_pk_set or not live_pk_set.issubset(p_oks_i):
                                m_skipped += 1
                                continue
                            # PN-92B / PN-94: Check post-replay substitution ev.related_player_id ONLY when opta_events.parquet replayed mid_i!
                            if not live_has_pitch_key and mid_i in replayed_ev_mids and (live_old_fp is None or not (1 <= int(live_old_fp) <= 11)):
                                sub_r = cur.execute(
                                    """SELECT count(*), min(minute) FROM core.match_events
                                       WHERE season_id = %s AND match_id = %s
                                         AND event_type = 'substitution' AND related_player_id = %s AND team_id = %s""",
                                    (sid_i, mid_i, pid_i, tid_i),
                                ).fetchone()
                                if sub_r is not None and int(sub_r[0] or 0) > 0:
                                    r_usub = cur.execute(
                                        """UPDATE core.lineup_players
                                           SET is_starter = false
                                           WHERE season_id = %s AND match_id = %s AND team_id = %s
                                             AND player_id = %s AND is_starter IS TRUE""",
                                        (sid_i, mid_i, tid_i, pid_i),
                                    )
                                    if (r_usub.rowcount or 0) > 0:
                                        m_flipped += 1
                                        m_sub_ev_flipped += 1
                                        m_touched_pids.add(pid_i)
                                        m_p_scopes.add((live_ed_i, pid_i, tid_i))
                                        record_arrival(cur, sid_i, mid_i, tid_i, pid_i, sub_r[1])
                                    continue
                            if _player_has_match_activity(cur, sid_i, mid_i, pid_i, p_oks_i) or _player_has_extra_pitch_facts(
                                cur, sid_i, mid_i, pid_i,
                                can_purge_adv_v=can_purge_pms and owns_ps and owns_adv,
                                can_purge_halves_v=can_purge_pms and owns_ps and owns_halves,
                            ):
                                record_review(
                                    cur, "player", "opta", f"over11_ghost_actions:{sid_i}:{mid_i}:{pid_i}",
                                    f"player:{pid_i}", [pid_i], "OVER11_GHOST_HAS_ACTIONS",
                                    context=f"season={sid_i};match_id={mid_i};team_id={tid_i}",
                                )
                                m_deferred += 1
                                continue
                            # PN-98: Never orphan surviving player_match_stats when can_purge_pms=False or not owns_ps!
                            if not (can_purge_pms and owns_ps):
                                has_surviving_pms = bool(
                                    cur.execute(
                                        "SELECT EXISTS (SELECT 1 FROM core.player_match_stats WHERE season_id=%s AND match_id=%s AND player_id=%s)",
                                        (sid_i, mid_i, pid_i),
                                    ).fetchone()[0]
                                )
                                if has_surviving_pms:
                                    r_dem = cur.execute(
                                        """UPDATE core.lineup_players
                                           SET is_starter = false
                                           WHERE season_id = %s AND match_id = %s AND team_id = %s
                                             AND player_id = %s AND is_starter IS TRUE""",
                                        (sid_i, mid_i, tid_i, pid_i),
                                    )
                                    if (r_dem.rowcount or 0) > 0:
                                        m_flipped += 1
                                        m_touched_pids.add(pid_i)
                                        m_p_scopes.add((live_ed_i, pid_i, tid_i))
                                    continue
                            r_d = cur.execute(
                                """DELETE FROM core.lineup_players
                                   WHERE season_id = %s AND match_id = %s AND team_id = %s
                                     AND player_id = %s AND is_starter IS TRUE""",
                                (sid_i, mid_i, tid_i, pid_i),
                            )
                            if (r_d.rowcount or 0) <= 0:
                                continue
                            cur.execute(
                                "DELETE FROM core.opta_lineup_details WHERE season_id = %s AND match_id = %s AND player_id = %s",
                                (sid_i, mid_i, pid_i),
                            )
                            m_purged += 1
                            m_touched_pids.add(pid_i)
                            m_purged_ghost_pids.add(pid_i)
                            m_p_scopes.add((live_ed_i, pid_i, tid_i))
                            if can_purge_pms and owns_ps:
                                del_tables = ["player_match_stats", "opta_player_match_extra", "opta_player_xmetrics", "opta_shot_aggregates"]
                                if owns_adv:
                                    del_tables.append("player_match_advanced")
                                if owns_halves:
                                    del_tables.append("player_match_half_stats")
                                for tbl in del_tables:
                                    if tbl == "player_match_stats":
                                        # P2-5: Collect deleted PMS team_id via RETURNING team_id for dirty_scopes!
                                        for (del_tid,) in cur.execute(
                                            "DELETE FROM core.player_match_stats WHERE season_id = %s AND match_id = %s AND player_id = %s RETURNING team_id",
                                            (sid_i, mid_i, pid_i),
                                        ).fetchall():
                                            if del_tid is not None:
                                                m_p_scopes.add((live_ed_i, pid_i, int(del_tid)))
                                    else:
                                        cur.execute(
                                            sql.SQL("DELETE FROM core.{t} WHERE season_id = %s AND match_id = %s AND player_id = %s").format(
                                                t=sql.Identifier(tbl)
                                            ),
                                            (sid_i, mid_i, pid_i),
                                        )

                    if m_flipped > 0 or m_purged > 0:
                        cur.execute("UPDATE core.matches SET revision = revision + 1, updated_at = now() WHERE id = %s", (mid_i,))
                        # A grade purge must finish before the player's recalculation.
                        _bump_invalidation_tx(
                            cur, mids={mid_i}, pids=m_touched_pids, eds={live_ed_i}, queue_dirty=False,
                            player_scopes=set() if m_purged_ghost_pids else m_p_scopes,
                        )
                        # P2-3: Journal EVERY purged ghost (sid, mid, pid) for orphan agg grade/exclusion cleanup!
                        if m_purged_ghost_pids:
                            changed_pm_m = {(sid_i, mid_i, p) for p in m_purged_ghost_pids}
                            _record_agg_pending_tx(
                                cur, asset_key,
                                pids=set(m_purged_ghost_pids),
                                eds={live_ed_i},
                                mids={mid_i},
                                seasons={sid_i},
                                changed_pm=changed_pm_m,
                                pid_seasons={(p, sid_i) for p in m_purged_ghost_pids},
                                pid_mids={(p, mid_i) for p in m_purged_ghost_pids},
                                scoped_only=True,
                                player_scopes=m_p_scopes,
                            )

            # Merge committed per-match counters AFTER `with conn.transaction():` exits cleanly!
            summary["rows_flipped"] += m_flipped
            summary["sub_on_event_flipped"] += m_sub_ev_flipped
            summary["dual_forecasts_demoted"] += m_dual_fc_demoted
            summary["dual_forecasts_purged"] += m_dual_fc_purged
            summary["ghost_rows_purged"] += m_purged
            summary["skipped_unattested"] += m_skipped
            summary["deferred_has_actions"] += m_deferred
            if m_flipped > 0 or m_purged > 0:
                updated_mids_all.add(mid_i)

        if summary["ghost_rows_purged"]:
            _finish_lineup_grades(conn, calc_conn or conn, summary)

        summary["matches_updated"] = len(updated_mids_all)
        return summary
    finally:
        try:
            for p in temp_cleanup:
                p.unlink(missing_ok=True)
        finally:
            if got_lock and not getattr(conn, "closed", False):
                try:
                    conn.execute("SELECT pg_advisory_unlock(hashtextextended('vega_v2_panna_sync', 0))")
                except Exception:
                    pass
            if ephemeral_scratch is not None:
                shutil.rmtree(ephemeral_scratch, ignore_errors=True)



def repair_phase3_cleanup(
    conn,
    *,
    calc_conn=None,
    reep_index=None,
    opta_players_path: Path | None = None,
    opta_lineups_path: Path | None = None,
    opta_player_stats_path: Path | None = None,
    require_lineups: bool = False,
    scratch_dir: Path | None = None,
    dry_run: bool = False,
    run_phantom_pms: bool = True,
) -> dict:
    """Unified dry-runnable Phase 3 cleanup orchestrator (Residuals #1, #2, #3A, #3B, #5, #6 + OP-03/OP-04/OP-05/>11 starters + PN-86..PN-87)."""
    from .. import xg as _xg_mod
    from . import ownership

    agg_target = calc_conn or conn
    out: dict = {"status": "ok", "dry_run": dry_run}
    got_lock = False
    try:
        if not dry_run:
            # PN-98: Hold session-reentrant vega_v2_panna_sync advisory lock across all repair_phase3_cleanup steps!
            got_lock = bool(
                conn.execute("SELECT pg_try_advisory_lock(hashtextextended('vega_v2_panna_sync', 0))").fetchone()[0]
            )
            if not got_lock:
                out["status"] = "skipped_locked"
                return out
        out["residual1_mig188_teams"] = _sweep_merged_team_mig188_refs(conn, dry_run=dry_run)
        out["residual2_pfo"] = ownership.repair_stranded_merged_pfo(conn, dry_run=dry_run)
        if not dry_run:
            sw_out = ownership._sweep_residual_unindexed_refs(conn, [])
            if (sw_out or {}).get("errors", 0) > 0:
                out["residual2_sweep_errors"] = int(sw_out["errors"])
                out["status"] = "incomplete"
        if reep_index is not None:
            out["residual3a_reep_stubs"] = ownership.merge_reep_zero_fact_stubs(
                conn, reep_index=reep_index, opta_players_path=opta_players_path, calc_conn=agg_target, dry_run=dry_run,
            )
        else:
            # P1-12d: Explicitly report skipped rather than silently omitting Residual #3A!
            out["residual3a_reep_stubs"] = {"status": "skipped", "reason": "no_reep_index"}
        if run_phantom_pms:
            # P1-12d + PN-86 + P1-4: Always invoke purge_phantom_pms passing opta_lineups_path + require_lineups + scratch_dir!
            out["residual3b_phantom_pms"] = ownership.purge_phantom_pms(
                conn, opta_player_stats_path, opta_lineups_path=opta_lineups_path,
                require_lineups=require_lineups, calc_conn=agg_target, scratch_dir=scratch_dir, dry_run=dry_run,
            )
        else:
            out["residual3b_phantom_pms"] = {"status": "skipped", "reason": "disabled"}
        out["residual4_over11_starters"] = repair_opta_over11_starters(
            conn, opta_lineups_path=opta_lineups_path, opta_player_stats_path=opta_player_stats_path,
            calc_conn=agg_target, scratch_dir=scratch_dir, dry_run=dry_run,
        )
        out["residual5_merged_team_agg"] = purge_merged_team_agg(conn, agg_target, dry_run=dry_run, rebuild_historical=True)
        out["residual6_orphan_forecasts"] = purge_orphan_match_forecasts(agg_target, dry_run=dry_run)
        if not dry_run and _can_delete_agg(agg_target):
            out["op03_orphan_shot_xg_pruned"] = _xg_mod.prune_orphan_shot_xg(agg_target)
        out["op04_unfreeze_dual"] = unfreeze_unplayed_dual_matches(conn, dry_run=dry_run)
        out["op05_zeroed_tms"] = repair_zeroed_team_xmetrics(conn, dry_run=dry_run)
        if any(isinstance(v, dict) and v.get("status") not in (None, "ok", "skipped", "skipped_no_privilege") for v in out.values()):
            out["status"] = "incomplete"
        return out
    finally:
        if got_lock and not getattr(conn, "closed", False):
            try:
                conn.execute("SELECT pg_advisory_unlock(hashtextextended('vega_v2_panna_sync', 0))")
            except Exception:
                pass


def repair_player_ownership(*args, **kwargs):
    """Lazy wrapper avoiding circular import when callers `import vega.panna.ownership` directly (P2-1)."""
    from .ownership import repair_player_ownership as _impl

    return _impl(*args, **kwargs)
