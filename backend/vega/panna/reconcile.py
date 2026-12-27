"""Deterministic, zero-duplicate multi-provider reconciliation for competitions, teams, matches, and players."""

from collections import Counter, defaultdict
import contextlib
from datetime import date, datetime, timedelta, timezone
import json
import random
import re
import sys
import time
import unicodedata

import psycopg
from psycopg import sql

from .. import match_reports
from ..seasons import SPRINTS
from ..sources import alias_seed, normalize
from ..sources.curated import CLUB_ALIASES
from ..sources.identity import NATION_SPELLINGS, club_parts
from .catalog import competition_meta
from .halves import seat_events, uncredit_own_goals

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


def apply_resolved_reviews(conn, provider: str = "opta") -> int:
    """Apply manually resolved ops.identity_review rows into core.provider_ids / core.*."""
    rows = conn.execute(
        """SELECT id, entity_type::text, provider_key, provider_name, status, resolved_entity_id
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
    for rid, etype, pkey, pname, status, target_id in rows:
        existing = conn.execute(
            "SELECT entity_id FROM core.provider_ids WHERE entity_type=%s AND provider=%s AND provider_key=%s",
            (etype, provider, pkey),
        ).fetchone()
        if existing:
            continue
        was_existing_target = target_id is not None
        with conn.transaction():
            if status == "created" and target_id is None:
                if etype == "team":
                    target_id = conn.execute(
                        "INSERT INTO core.teams(name) VALUES (%s) RETURNING id", (pname,)
                    ).fetchone()[0]
                    conn.execute("UPDATE ops.identity_review SET resolved_entity_id=%s, updated_at=now() WHERE id=%s", (target_id, rid))
                elif etype == "player":
                    target_id = conn.execute(
                        "INSERT INTO core.players(name) VALUES (%s) RETURNING id", (pname,)
                    ).fetchone()[0]
                    conn.execute("UPDATE ops.identity_review SET resolved_entity_id=%s, updated_at=now() WHERE id=%s", (target_id, rid))
            if target_id is not None:
                # Astra R6 lock_alias #1: Resolve merged_into to the active root BEFORE touching
                # core.player_native_aliases or core.provider_ids so already-merged losers NEVER receive
                # fabricated p_v* aliases or orphaned current keys!
                active_id = target_id
                target_is_active = True
                if etype in ("player", "team"):
                    tbl_ent = "players" if etype == "player" else "teams"
                    seen_chain: set[int] = set()
                    cur_eid = target_id
                    while cur_eid not in seen_chain:
                        seen_chain.add(cur_eid)
                        m_row = conn.execute(
                            sql.SQL("SELECT merged_into FROM core.{t} WHERE id = %s FOR SHARE").format(
                                t=sql.Identifier(tbl_ent)
                            ),
                            (cur_eid,),
                        ).fetchone()
                        if not m_row:
                            active_id = None
                            target_is_active = False
                            break
                        if m_row[0] is None:
                            active_id = cur_eid
                            break
                        target_is_active = False
                        cur_eid = m_row[0]
                if active_id is None:
                    continue
                has_cur_key = bool(
                    conn.execute(
                        """SELECT 1 FROM core.provider_ids
                           WHERE entity_type = %s AND provider = %s AND entity_id = %s AND is_current""",
                        (etype, provider, active_id),
                    ).fetchone()
                )
                # PN-56l / Astra R3 P1-5 / Astra R6 lock_alias #1: Preserve previously issued native p_v* handle
                # ONLY for an active (merged_into IS NULL) pre-existing player root that has no current PitchAPI key yet!
                if (
                    was_existing_target
                    and target_is_active
                    and active_id == target_id
                    and not has_cur_key
                    and provider == "pitchapi"
                    and etype == "player"
                    and has_native_aliases
                ):
                    conn.execute(
                        """INSERT INTO core.player_native_aliases(player_id)
                           VALUES (%s)
                           ON CONFLICT DO NOTHING""",
                        (active_id,),
                    )
                conn.execute(
                    """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                       VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                    (etype, provider, pkey, active_id, not has_cur_key),
                )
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


def reconcile_competitions(conn, comp_codes: set[str], country_cache: set[str]) -> dict[str, int]:
    """Map every Opta competition code to a single core.competitions.id (PN-41: deterministic ranking, zero duplicates)."""
    from .native_identity import native_holds
    from .reep import load_retired_native_keys

    retired = {k for provider, k in load_retired_native_keys(conn, "competition") if provider == "opta"}
    # Load ALL Opta competition mappings (including non-current aliases like Saudi_League alongside Saudi_Pro_League)
    linked: dict[str, int] = {}
    used_comp_ids: set[int] = set()
    for pkey, eid, is_cur in conn.execute(
        "SELECT provider_key, entity_id, is_current FROM core.provider_ids WHERE entity_type='competition' AND provider='opta' ORDER BY is_current DESC"
    ).fetchall():
        if pkey in retired:
            continue
        linked.setdefault(pkey, eid)
        if is_cur:
            used_comp_ids.add(eid)
    missing = sorted(c for c in comp_codes if c and c not in linked and c not in retired)
    if not missing:
        return linked

    native = native_holds(conn, "competition")
    existing = conn.execute(
        "SELECT id, name, country_code, kind::text FROM core.competitions ORDER BY id"
    ).fetchall()
    extra_names = defaultdict(set)
    for eid, name in conn.execute(
        "SELECT entity_id, name FROM core.entity_names WHERE entity_type='competition'"
    ):
        extra_names[eid].add(normalize(name))
    pitch_comp_ids = {
        r[0]
        for r in conn.execute(
            "SELECT entity_id FROM core.provider_ids WHERE entity_type='competition' AND provider='pitchapi' AND is_current"
        )
    }
    comp_match_counts: Counter = Counter()
    for cid, cnt in conn.execute(
        """SELECT cs.competition_id, count(*)::int
           FROM core.matches m
           JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
           WHERE m.season_id >= 2021
           GROUP BY 1"""
    ):
        comp_match_counts[cid] = cnt

    comp_index = []
    for cid, cname, ccountry, ckind in existing:
        names = {normalize(cname)} | extra_names.get(cid, set())
        comp_index.append((cid, cname, names, ccountry, ckind))

    for code in missing:
        if native and code in native.blocked_keys:
            continue
        name, country, kind, tier, cal_year, _is_nat, aliases = competition_meta(code)
        country = country or CUP_CODE_COUNTRIES.get(code)
        target_names = {normalize(name), normalize(code.replace("_", " "))} | {normalize(a) for a in aliases}
        target_womens = bool(_WOMENS_COMP_RE.search(code) or _WOMENS_COMP_RE.search(name))
        target_youth = bool(_YOUTH_RESERVE_RE.search(name))
        unused_hits = []
        alias_hits = []
        for cid, cname, names, ccountry, ckind in comp_index:
            if not (target_names & names):
                continue
            if kind and ckind and ckind != kind:
                continue
            if target_womens != bool(_WOMENS_COMP_RE.search(cname or "") or _WOMENS_NAME_RE.search(cname or "")):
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
            cid = conn.execute(
                """INSERT INTO core.competitions(name, country_code, kind, tier, calendar_year)
                   VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                (name, country, kind, tier, cal_year),
            ).fetchone()[0]
            comp_index.append((cid, name, target_names, country, kind))
        conn.execute(
            """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
               VALUES ('competition', 'opta', %s, %s, %s) ON CONFLICT DO NOTHING""",
            (code, cid, is_current_link),
        )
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
    from .native_identity import _bindings, hold_candidates, native_claims, native_holds

    native = native_holds(conn, "team")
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

    for fx in fixtures:
        comp = fx["competition"]
        day = fx["match_date"]
        hs, as_ = fx["home_score"], fx["away_score"]
        hid, aid = fx["home_team_id"], fx["away_team_id"]
        hname, aname = fx["home_team"], fx["away_team"]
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
        elif opta_tid in linked:
            stats["already_linked"] += 1
        elif opta_tid in ignored_keys or (native and opta_tid in native.blocked_keys):
            stats["ignored"] += 1
        else:
            unlinked.append(opta_tid)

    if not unlinked:
        return linked, stats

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
    meetings = ()
    if native:
        from .native_schedule import historical_schedule

        meetings = historical_schedule(conn, datetime.now(timezone.utc).date(), spellings=independent_names)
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
        # A calendar-year competition and a season crossing New Year can
        # both play on the same UTC day. Preserve both sides of any dispute.
        days = defaultdict(set)
        for key in unlinked:
            for day, _, opp, _, hs, vs in team_schedule[key]:
                if opp in linked and hs is not None and vs is not None:
                    for season in (day.year - 1, day.year):
                        if season >= 2021:
                            days[season].add(day)
        held = native_holds(conn, "match")
        results = defaultdict(set)
        for day, home, away, hs, vs in meetings:
            results[day, min(home,away), max(home,away)].add((home,away,hs,vs))
        for season, selected in days.items():
            for _, day, home, away, hs, vs in direct_pitch_results(conn, season, days=selected, holds=held):
                results[day, min(home,away), max(home,away)].add((home,away,hs,vs))
        for (day, _, _), pairs in results.items():
            if len(pairs) == 1:
                vega_matches_by_day[day].append(next(iter(pairs)))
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
            if womens_only and not _WOMENS_NAME_RE.search(info["name"] or ""):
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
                    if womens_only and not any(is_womens_text(n) for n in cand_names if n):
                        continue
                    opp_ok = False
                    if opp_linked is not None:
                        opp_ok = cand_opp == opp_linked
                    elif opp_name and cand_opp in vega_teams:
                        opp_ok = any(_names_compatible(opp_name, vn) for vn in vega_teams[cand_opp]["all_names"])
                    if opp_ok:
                        if native:
                            if (cand_self, cand_opp) in seen_opponents:
                                continue
                            seen_opponents.add((cand_self, cand_opp))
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
        stats["newly_linked"] += 1
        linked[opta_tid] = chosen
        used_vega_ids.add(chosen)
        if not dry_run:
            conn.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                   VALUES ('team', 'opta', %s, %s, true) ON CONFLICT DO NOTHING""",
                (opta_tid, chosen),
            )
            old_name = vega_teams[chosen]["name"]
            if allow_rename and old_name and old_name != canonical_name:
                conn.execute(
                    """INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source)
                       VALUES ('team', %s, %s, lower(%s), 'source_spelling', 'pitchapi') ON CONFLICT DO NOTHING""",
                    (chosen, old_name, old_name),
                )
                conn.execute(
                    "UPDATE core.teams SET name=%s, updated_at=now() WHERE id=%s",
                    (canonical_name, chosen),
                )
                vega_teams[chosen]["name"] = canonical_name
            conn.execute(
                """INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source)
                   VALUES ('team', %s, %s, lower(%s), 'official', 'opta') ON CONFLICT DO NOTHING""",
                (chosen, canonical_name, canonical_name),
            )

    # Precompute traits & competition priority for every unlinked Opta team (PN-42)
    traits: dict[str, dict] = {}
    for opta_tid in unlinked:
        canonical_name = team_names[opta_tid].most_common(1)[0][0] if team_names[opta_tid] else ""
        comps = team_comps[opta_tid]
        country, is_nat = _infer_team_traits(opta_tid)
        is_youth = _is_youth_name(canonical_name)
        min_tier = min((competition_meta(c)[3] or 99) for c in comps) if comps else 99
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
                        vm_is_home == is_home
                        and hs is not None
                        and as_ is not None
                        and vm_hs is not None
                        and vm_as is not None
                        and (hs, as_) != (vm_hs, vm_as)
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
        return linked, stats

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
            )
            if claim.claimed:
                stats["newly_linked"] += 1
                stats["reep_stage0"] = stats.get("reep_stage0", 0) + 1
                linked[opta_tid] = prop.vega_tid
                used_vega_ids.add(prop.vega_tid)
                stage0_done.add(opta_tid)
                # Zero Stage 0 renames: preserve core.teams.name; record Opta spelling in entity_names only on confirmed claim!
                conn.execute(
                    """INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source)
                       VALUES ('team', %s, %s, lower(%s), 'official', 'opta') ON CONFLICT DO NOTHING""",
                    (prop.vega_tid, cname, cname),
                )
            elif claim.reason in ("ownership_discrepancy", "retired_key_conflict", "entity_already_has_provider"):
                stats["ambiguous"] += 1
                stage0_done.add(opta_tid)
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
            if best_tid in used_vega_ids:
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

    return linked, stats


def _resolve_venue(conn, venue_id: str | None, venue_name: str | None, lat: float | None, lon: float | None, cache: dict[str, int | None]) -> int | None:
    from .reep import load_retired_native_keys

    if not venue_name:
        return None
    key = venue_id or f"name:{normalize(venue_name)}"
    if key in cache:
        return cache[key]
    found = conn.execute(
        "SELECT entity_id, is_current FROM core.provider_ids WHERE entity_type='venue' AND provider='opta' AND provider_key=%s",
        (key,),
    ).fetchone()
    if found:
        if not found[1] and ("opta", key) in load_retired_native_keys(conn, "venue"):
            cache[key] = None
            return None
        cache[key] = found[0]
        return found[0]
    by_name = conn.execute("SELECT id FROM core.venues WHERE lower(name)=lower(%s) LIMIT 1", (venue_name,)).fetchone()
    if by_name:
        vid = by_name[0]
        if lat is not None and lon is not None:
            conn.execute(
                "UPDATE core.venues SET latitude=coalesce(latitude,%s), longitude=coalesce(longitude,%s), updated_at=now() WHERE id=%s",
                (lat, lon, vid),
            )
    else:
        vid = conn.execute(
            "INSERT INTO core.venues(name, latitude, longitude) VALUES (%s, %s, %s) RETURNING id",
            (venue_name, lat, lon),
        ).fetchone()[0]
    conn.execute(
        "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('venue','opta',%s,%s,true) ON CONFLICT DO NOTHING",
        (key, vid),
    )
    cache[key] = vid
    return vid


def _resolve_referee(conn, ref_id: str | None, ref_name: str | None, cache: dict[str, int | None]) -> int | None:
    from .reep import load_retired_native_keys

    if not ref_name:
        return None
    key = ref_id or f"name:{normalize(ref_name)}"
    if key in cache:
        return cache[key]
    found = conn.execute(
        "SELECT entity_id, is_current FROM core.provider_ids WHERE entity_type='referee' AND provider='opta' AND provider_key=%s",
        (key,),
    ).fetchone()
    if found:
        if not found[1] and ("opta", key) in load_retired_native_keys(conn, "referee"):
            cache[key] = None
            return None
        cache[key] = found[0]
        return found[0]
    by_name = conn.execute("SELECT id FROM core.referees WHERE lower(name)=lower(%s) LIMIT 1", (ref_name,)).fetchone()
    if by_name:
        rid = by_name[0]
    else:
        rid = conn.execute("INSERT INTO core.referees(name) VALUES (%s) RETURNING id", (ref_name,)).fetchone()[0]
    conn.execute(
        "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('referee','opta',%s,%s,true) ON CONFLICT DO NOTHING",
        (key, rid),
    )
    cache[key] = rid
    return rid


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


_PLAYOFF_ROUND_RE = re.compile(
    r"\b(play[\s-]?off|championship\s+group|relegation\s+group|promotion|knockout|quarter[\s-]?final|semi[\s-]?final|final|1/16|1/8|1/4|1/2|round\s+of\s+\d+|group\s+[a-z0-9]|apertura|clausura|torneo|liguilla)\b",
    re.IGNORECASE,
)

# PN-67: Dedicated same-day regular-round knockout guard for Stage 3a-1 (excludes apertura|clausura|torneo
# so Liga Profesional regular-season duplicates 'Clausura - Round 9' vs '9' merge cleanly, while preserving
# _PLAYOFF_ROUND_RE for Tier 5 & Stage 3a-2 Saudi!).
_SAME_DAY_KNOCKOUT_ROUND_RE = re.compile(
    r"\b(play[\s-]?offs?|championship\s+group|relegation\s+group|promotion|knockout|quarter[\s-]?finals?|semi[\s-]?finals?|finals?|1/16|1/8|1/4|1/2|round\s+of\s+\d+|group\s+[a-z0-9]|leg\s*[12]|liguilla)\b",
    re.IGNORECASE,
)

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
    if (pa_het is not None and opta_het is not None and pa_het != opta_het) or (
        pa_aet is not None and opta_aet is not None and pa_aet != opta_aet
    ):
        return False
    if (pa_hpen is not None and opta_hpen is not None and pa_hpen != opta_hpen) or (
        pa_apen is not None and opta_apen is not None and pa_apen != opta_apen
    ):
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
        if rem_a:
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
    if ht_parity:
        return side_counts[0] >= 3 and side_counts[1] >= 3 and (side_counts[0] + side_counts[1]) >= 6
    return side_counts[0] >= 5 and side_counts[1] >= 5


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
        if not p_rows or not o_rows:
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
            # Strictly unplayed/postponed, NULL scores, zero played facts on BOTH sides!
            if pr[5] not in unplayed or orow[5] not in unplayed:
                valid_ed = False
                break
            if pr[6] is not None or pr[7] is not None or orow[6] is not None or orow[7] is not None:
                valid_ed = False
                break
            if pr[8] or orow[8]:
                valid_ed = False
                break
            ed_pairs.append((orow[0], pr[0], pr[1], ed_id))

        if valid_ed:
            matches_out.extend(ed_pairs)

    return matches_out


def reconcile_matches(
    conn,
    fixtures: list[dict],
    comp_map: dict[str, int],
    team_map: dict[str, int],
    season_cache: set[int],
) -> tuple[dict[str, tuple[int, int]], dict]:
    """Reconcile eligible Opta fixtures into core.matches using shared slot locks, tiered windows, and Tier 5 regularity sweep (PN-43/PN-48/PN-49)."""
    from .native_identity import native_holds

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

    # Prepare deduplicated eligible fixtures first so we can acquire shared edition locks in deterministic order!
    prepared: list[dict] = []
    slot_keys: set[int] = set()
    for fx in fixtures:
        opta_mid = fx["match_id"]
        if opta_mid in seen_opta_mids:
            continue
        seen_opta_mids.add(opta_mid)
        sid = fx["season_id"]
        comp_id = comp_map.get(fx["competition"])
        if comp_id in sprints:
            sprint, own = sprints[comp_id]
            if fx["match_date"] is not None and sprint.first <= fx["match_date"] < sprint.until:
                if own is None:
                    stats["sprint_not_open"] += 1
                    continue
                comp_id = own
        htid = _canon_team(team_map.get(fx["home_team_id"]))
        atid = _canon_team(team_map.get(fx["away_team_id"]))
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
            "status": _map_status(fx["match_status"]),
            "mday": fx["match_date"],
            "hs": fx["home_score"],
            "as_": fx["away_score"],
            "hs_ht": fx["home_score_ht"],
            "as_ht": fx["away_score_ht"],
            "att": fx["attendance"],
            "vid": _resolve_venue(conn, fx.get("venue_id"), fx.get("venue_name"), fx.get("venue_latitude"), fx.get("venue_longitude"), venue_cache),
            "rid": _resolve_referee(conn, fx.get("referee_id"), fx.get("referee_name"), ref_cache),
        })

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
                bool(fin_at is not None or hs_ht is not None or as_ht is not None),
            )
    opta_linked_mids: set[int] = {mid for pkey, (mid, _) in linked.items() if pkey not in alias_opta_keys}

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
        if chtid and catid:
            by_teams[(chtid, catid)].append((mid, sid, ed_id, mday, hs, as_, status))
            if mid in pitch_mids and ed_id:
                pitch_rows_by_ed[ed_id].append((
                    mid, sid, chtid, catid, mday, status, hs, as_,
                    bool(fin_at is not None or hs_ht is not None or as_ht is not None),
                ))
        if mid not in existing_rows:
            existing_rows[mid] = (
                status, mday, hs, as_, hs_ht, as_ht, vid, rid, att, src, ed_id, sid, chtid, catid,
                round_id, h90, a90, het, aet, hpen, apen,
            )

    new_links: list[tuple[str, int]] = []
    updates: list[tuple] = []
    inserts: list[tuple] = []
    insert_opta_keys: list[tuple[str, int, int, int, int, date | None, int | None, int | None, str]] = []
    bound_opta_collision_cands: list[tuple[str, int, int, int, int, date, int | None, int | None, str]] = []
    coverage_pairs: set[tuple[int, int]] = set()
    prov_mids: set[int] = set()
    team_seasons_pairs: set[tuple[int, int]] = set()
    dirty_matches: set[int] = set()
    dirty_editions: set[int] = set()
    dirty_team_editions: set[tuple[int, int]] = set()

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
            if len(ops) == 1:
                _dd, opta_mid, esid = ops[0]
                if opta_mid in left_ambiguous:
                    continue
                new_links.append((opta_mid, vmid))
                linked[opta_mid] = (vmid, esid)
                opta_linked_mids.add(vmid)
                linked_vmids.add(vmid)
                stats["matched_existing"] += 1
            else:
                if ops[0][0] < ops[1][0]:
                    _dd, opta_mid, esid = ops[0]
                    if opta_mid in left_ambiguous:
                        continue
                    new_links.append((opta_mid, vmid))
                    linked[opta_mid] = (vmid, esid)
                    opta_linked_mids.add(vmid)
                    linked_vmids.add(vmid)
                    stats["matched_existing"] += 1
                else:
                    # Equidistant collision targeting the same PitchAPI match -> quarantine ALL tied Opta fixtures!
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

    # Pass 1 (Global Tier 1: ±2d same edition, or ±1d cross-edition with exact scores/same day) — two-directional!
    p1_proposals: dict[str, list[tuple[int, int, int]]] = {}
    for item in prepared:
        opta_mid = item["opta_mid"]
        if opta_mid in linked or not item["mday"]:
            continue
        htid, atid, sid, ed_id = item["htid"], item["atid"], item["sid"], item["ed_id"]
        mday, hs, as_, status = item["mday"], item["hs"], item["as_"], item["status"]
        pool = [c for c in by_teams.get((htid, atid), ()) if c[0] not in opta_linked_mids]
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
        if opta_mid in quarantined_opta_mids or opta_mid in linked or not item["mday"]:
            continue
        fx = item["fx"]
        sid, ed_id, htid, atid = item["sid"], item["ed_id"], item["htid"], item["atid"]
        status, mday, hs, as_ = item["status"], item["mday"], item["hs"], item["as_"]
        pool = [c for c in by_teams.get((htid, atid), ()) if c[0] not in opta_linked_mids]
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
        if not candidates and fx.get("venue_neutral") and hs is not None and as_ is not None:
            for mid, m_sid, em_ed_id, em_day, em_hs, em_as, _em_st in by_teams.get((atid, htid), ()):
                if mid not in opta_linked_mids and em_ed_id == ed_id and em_day and abs((mday - em_day).days) <= 2 and (em_hs, em_as) == (as_, hs):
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
        if item["status"] != "finished" or item["hs"] is None or item["as_"] is None:
            continue
        htid, atid, ed_id, mday = item["htid"], item["atid"], item["ed_id"], item["mday"]
        hs, as_, hs_ht, as_ht = item["hs"], item["as_"], item["hs_ht"], item["as_ht"]
        hits: list[tuple[int, int]] = []
        for mid, m_sid, em_ed_id, em_day, em_hs, em_as, em_st in by_teams.get((htid, atid), ()):
            if mid in opta_linked_mids or mid not in pitch_mids:
                continue
            if em_ed_id != ed_id or em_day != mday or em_st != "finished":
                continue
            ex = existing_rows.get(mid)
            if ex is None:
                continue
            if not _aet_scores_compatible(
                em_hs, em_as, hs, as_,
                pa_hht=ex[4], pa_aht=ex[5], opta_hht=hs_ht, opta_aht=as_ht,
                pa_h90=ex[15], pa_a90=ex[16], pa_het=ex[17], pa_aet=ex[18],
                pa_hpen=ex[19], pa_apen=ex[20],
            ):
                continue
            hits.append((mid, m_sid))
            p2b_ed_ids.add(ed_id)
            if ex[14] is not None:
                p2b_round_ids.add(ex[14])
        if hits:
            p2b_raw_cands.append((item, hits))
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
        ed_meta: dict[int, tuple[str | None, str | None, bool]] = {}
        playoff_eds = _find_playoff_editions(conn, tier5_cand_eds)
        for ed_id, ckind, cname in conn.execute(
            """SELECT cs.id, c.kind::text, c.name
               FROM core.competition_seasons cs
               JOIN core.competitions c ON c.id = cs.competition_id
               WHERE cs.id = ANY(%s)""",
            (tier5_cand_eds,),
        ):
            ed_meta[ed_id] = (ckind, cname, ed_id in playoff_eds)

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

    native = native_holds(conn, "match")
    if native:
        # A key on hold took part in every pass above, so it still blocks its match, but it is never written.
        fresh = {k for k, _ in new_links} | (prepared_by_key.keys() - linked.keys())
        on_hold = (fresh & native.blocked_keys) - quarantined_opta_mids
        stats["quarantined_match"] += len(on_hold)
        stats["matched_existing"] -= sum(k in on_hold for k, _ in new_links)
        new_links = [link for link in new_links if link[0] not in on_hold]
        quarantined_opta_mids |= on_hold
        for k in on_hold:
            linked.pop(k, None)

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
                if need_load_mids:
                    for (
                        mid, st, mday, hs, as_, hs_ht, as_ht, vid, rid, att, src, ed_id, sid, htid, atid,
                        round_id, h90, a90, het, aet, hpen, apen
                    ) in cur.execute(
                        """SELECT id, status::text, match_date, home_score, away_score, home_score_ht, away_score_ht,
                                  venue_id, referee_id, attendance, source::text, competition_season_id, season_id,
                                  home_team_id, away_team_id,
                                  round_id, home_score_90, away_score_90, home_score_et, away_score_et,
                                  home_penalty_score, away_penalty_score
                           FROM core.matches WHERE id = ANY(%s)""",
                        (need_load_mids,),
                    ).fetchall():
                        existing_rows[mid] = (
                            st, mday, hs, as_, hs_ht, as_ht, vid, rid, att, src, ed_id, sid, htid, atid,
                            round_id, h90, a90, het, aet, hpen, apen,
                        )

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
    corrected_aet: list[int] = []  # their 90-minute score changed: the goals are read again after this file (PN-153)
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

        if vega_mid is not None:
            cur = existing_rows[vega_mid]
            # Normalize score orientation whenever the canonical match stores home/away reversed (neutral venue!)
            reversed_orient = (cur[12] == atid and cur[13] == htid)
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
            is_lifecycle_rewind = (
                (cur[0] == "finished" and status in ("not_started", "postponed", "suspended", "in_play"))
                or (cur[0] == "in_play" and status in ("not_started", "postponed", "suspended"))
            )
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
                else:
                    rm_r = aet_replay_round_meta.get(cur_rid, (None, None)) if cur_rid is not None else (None, None)
                    cm_r = aet_replay_comp_meta.get(cur[10], (None, None))
                    if _is_aet_knockout_eligible(rm_r[0], rm_r[1], cm_r[0], cm_r[1]):
                        preserve_aet_score = True
            # Scores deduced from Opta's own goals and kicks (PN-153, PN-196) stand as long as the file gives the same
            # 90-minute score. A new one, or a decision that replaces the result, leaves nothing of them.
            corrected = False
            if (vega_mid not in pitch_mids and cur[0] == "finished" and eff_status in ("finished", "awarded")
                    and None not in (cur_h90, cur_a90, eff_hs, eff_as)
                    and (None not in (cur_het, cur_aet) or None not in (cur_hpen, cur_apen))):
                if eff_status == "finished" and (cur_h90, cur_a90) == (eff_hs, eff_as):
                    preserve_aet_score = True
                else:
                    corrected = True
                    corrected_aet.append(vega_mid)
                    cur = (*cur[:15], None, None, None, None, None, None, *cur[21:])
            final_hs = cur[2] if preserve_aet_score else (eff_hs if eff_hs is not None else cur[2])
            final_as = cur[3] if preserve_aet_score else (eff_as if eff_as is not None else cur[3])
            final_h90 = (cur[15] if cur[15] is not None else eff_hs) if preserve_aet_score else cur[15]
            final_a90 = (cur[16] if cur[16] is not None else eff_as) if preserve_aet_score else cur[16]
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
                eff_hs_ht if eff_hs_ht is not None else cur[4],
                eff_as_ht if eff_as_ht is not None else cur[5],
                vid if vid is not None else cur[6],
                rid if rid is not None else cur[7],
                att if att is not None else cur[8],
                eff_source,
            )
            if corrected or new_vals != cur[:10] or final_h90 != cur[15] or final_a90 != cur[16] or final_round_id != cur[14]:
                updates.append((
                    eff_status, eff_status, eff_status,
                    new_day, final_hs, final_as,
                    eff_hs_ht if eff_hs_ht is not None else cur[4],
                    eff_as_ht if eff_as_ht is not None else cur[5],
                    vid if vid is not None else cur[6],
                    rid if rid is not None else cur[7],
                    att if att is not None else cur[8],
                    eff_source,
                    final_h90, final_a90,
                    new_day, new_day,
                    eff_status,
                    final_round_id,
                    vega_mid,
                ))
                if new_day is not None and new_day != cur[1] and eff_status in unplayed_statuses:
                    rescheduled_watch_updates.append((new_day, vega_mid))
                stats["updated"] += 1
                dirty_matches.add(vega_mid)
                dirty_editions.add(cur[10])
                dirty_team_editions.add((cur[10], cur[12] or htid))
                dirty_team_editions.add((cur[10], cur[13] or atid))
            coverage_pairs.add((cur[11], vega_mid))
            if not preserve_source:
                prov_mids.add(vega_mid)
            team_seasons_pairs.add((cur[12] or htid, cur[10]))
            team_seasons_pairs.add((cur[13] or atid, cur[10]))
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
        if corrected_aet:
            cur.execute("""UPDATE core.matches SET home_score_90 = NULL, away_score_90 = NULL, home_score_et = NULL, away_score_et = NULL,
                             home_penalty_score = NULL, away_penalty_score = NULL
                           WHERE id = ANY(%s)""", (corrected_aet,))
        if updates:
            # Evaluate core.match_score_selections AND monotonic lifecycle rewind guard INSIDE SQL under row lock!
            cur.executemany(
                """UPDATE core.matches
                   SET status = CASE
                         WHEN (core.matches.status = 'finished' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended', 'in_play'))
                           OR (core.matches.status = 'in_play' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended'))
                           THEN core.matches.status
                         ELSE %s::core.match_status
                       END,
                       match_date = CASE
                         WHEN (core.matches.status = 'finished' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended', 'in_play'))
                           OR (core.matches.status = 'in_play' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended'))
                           THEN core.matches.match_date
                         ELSE %s::date
                       END,
                       home_score = CASE
                         WHEN (core.matches.status = 'finished' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended', 'in_play'))
                           OR (core.matches.status = 'in_play' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended'))
                           THEN core.matches.home_score
                         ELSE %s
                       END,
                       away_score = CASE
                         WHEN (core.matches.status = 'finished' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended', 'in_play'))
                           OR (core.matches.status = 'in_play' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended'))
                           THEN core.matches.away_score
                         ELSE %s
                       END,
                       home_score_ht = CASE
                         WHEN (core.matches.status = 'finished' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended', 'in_play'))
                           OR (core.matches.status = 'in_play' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended'))
                           OR EXISTS (SELECT 1 FROM core.match_score_selections s WHERE s.match_id = core.matches.id AND s.score_phase = 'half_time')
                           THEN core.matches.home_score_ht
                         ELSE %s
                       END,
                       away_score_ht = CASE
                         WHEN (core.matches.status = 'finished' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended', 'in_play'))
                           OR (core.matches.status = 'in_play' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended'))
                           OR EXISTS (SELECT 1 FROM core.match_score_selections s WHERE s.match_id = core.matches.id AND s.score_phase = 'half_time')
                           THEN core.matches.away_score_ht
                         ELSE %s
                       END,
                       venue_id=%s, referee_id=%s,
                       attendance=%s,
                       source = CASE
                         WHEN (core.matches.status = 'finished' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended', 'in_play'))
                           OR (core.matches.status = 'in_play' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended'))
                           THEN core.matches.source
                         ELSE %s::core.provider
                       END,
                       home_score_90 = coalesce(home_score_90, %s),
                       away_score_90 = coalesce(away_score_90, %s),
                       kickoff_at = CASE
                         WHEN (core.matches.status = 'finished' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended', 'in_play'))
                           OR (core.matches.status = 'in_play' AND %s::core.match_status IN ('not_started', 'postponed', 'suspended'))
                           THEN core.matches.kickoff_at
                         WHEN kickoff_at IS NOT NULL AND %s::date IS NOT NULL AND (kickoff_at AT TIME ZONE 'UTC')::date <> %s::date
                           THEN NULL
                         ELSE kickoff_at
                       END,
                       first_finished_at = CASE WHEN %s = 'finished' THEN coalesce(first_finished_at, now()) ELSE first_finished_at END,
                       round_id = coalesce(round_id, %s),
                       revision = revision + 1, updated_at = now()
                   WHERE id=%s""",
                [
                    (
                        u[0], u[0], u[0],
                        u[0], u[0], u[3],
                        u[0], u[0], u[4],
                        u[0], u[0], u[5],
                        u[0], u[0], u[6],
                        u[0], u[0], u[7],
                        u[8], u[9], u[10],
                        u[0], u[0], u[11],
                        u[12], u[13],
                        u[0], u[0], u[14], u[15],
                        u[16],
                        u[17],
                        u[18],
                    )
                    for u in updates
                ],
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
                conn, bound_opta_collision_cands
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
            dirty_teams = sorted({t for _e, t in dirty_team_editions if t})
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
) -> bool:
    """Return True iff `_enrich_player_bio` needs a DB write (core update, entity_names insert, or conflict review)."""
    if cur_row is None:
        return True
    cur_name, cur_dob, cur_country, cur_height = cur_row
    if dob is not None and cur_dob is not None and abs((dob - cur_dob).days) > 1:
        return True
    name_compat = not (name and cur_name) or _player_names_compatible(name, cur_name, same_shirt=False, allow_skeleton=True)
    if not name_compat and not skip_name_check:
        return True
    if name and cur_name and name != cur_name and (name_compat or skip_name_check):
        return True
    return _player_bio_needs_core_update(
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
               WHERE id = ANY(%s)
               ORDER BY id
               FOR NO KEY UPDATE""",
            (ordered,),
        ).fetchall()
    }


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
    planned_linked = dict(linked)
    planned_used = set(used_vega_ids)
    dob_links: list[tuple[int, str, dict]] = []
    already_linked_enrich: list[tuple[int, str, dict]] = []
    ambiguous_dob: list[tuple[str, str, list[int], date]] = []

    for row in bio_rows:
        opta_pid = row["player_id"]
        if opta_pid in quarantined_reep_opids:
            continue
        name = row.get("player_name")
        bio_full_name = row.get("full_name") or name
        dob = row.get("dob")

        vega_pid = planned_linked.get(opta_pid)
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
                    return bool(
                        _player_names_compatible(name, vn, same_shirt=False, allow_skeleton=True)
                        and _is_diminutive_first_name(name, bio_full_name)
                    )
                return True

            cands = [
                p for p, vn in dob_index.get(dob, ())
                if p not in planned_used and _bio_cand_ok(vn)
            ]
            if len(cands) == 1:
                cand_pid = cands[0]
                planned_linked[opta_pid] = cand_pid
                planned_used.add(cand_pid)
                dob_links.append((cand_pid, opta_pid, row))
                continue
            if len(cands) > 1:
                ambiguous_dob.append((opta_pid, name, cands, dob))
                continue

        if vega_pid is not None and opta_pid not in unverified_reep_opids:
            already_linked_enrich.append((vega_pid, opta_pid, row))

    dob_links.sort(key=lambda x: (x[0], x[1]))
    already_linked_enrich.sort(key=lambda x: (x[0], x[1]))
    return dob_links, already_linked_enrich, ambiguous_dob


def reconcile_players_from_bios(conn, bio_rows: list[dict], country_cache: set[str]) -> tuple[dict[str, int], dict]:
    """Reconcile Opta players via already-linked IDs (including historical aliases) and (birth_date, compatible name) matches (PN-36/PN-46/PN-61/PN-85)."""
    from .reep import load_quarantined_reep_keys, load_unverified_reep_opta_players

    apply_resolved_reviews(conn, "opta")
    linked, used_vega_ids = _load_opta_player_links(conn)
    quarantined_reep_opids = load_quarantined_reep_keys(conn, "player", "opta")
    for q_opid in quarantined_reep_opids:
        linked.pop(q_opid, None)

    # PN-61 / P0-2: Never mutate core.players for bio-only Stage 0 Reep links until verified on a PitchAPI lineup match!
    unverified_reep_opids = load_unverified_reep_opta_players(conn)

    # Index existing unlinked Agonetic players by birth_date alone so abbreviated Opta names match full PitchAPI names
    dob_index: dict[date, list[tuple[int, str]]] = defaultdict(list)
    vega_players: dict[int, tuple[str | None, date | None, str | None, int | None]] = {}
    for pid, pname, dob, country, height in conn.execute(
        "SELECT id, name, birth_date, country_code, height_cm FROM core.players WHERE merged_into IS NULL"
    ):
        vega_players[pid] = (pname, dob, country, height)
        if pid not in used_vega_ids and pname and dob:
            dob_index[dob].append((pid, pname))

    dob_links, already_linked_enrich, ambiguous_dob = _plan_bio_reconciliation(
        bio_rows, linked, used_vega_ids, quarantined_reep_opids, unverified_reep_opids, dob_index,
    )

    stats = {"enriched": 0, "linked_by_dob": 0, "ambiguous_dob": 0}
    for opta_pid, name, cands, dob in ambiguous_dob:
        record_review(
            conn, "player", "opta", opta_pid, name, cands, "AMBIGUOUS_PLAYER_DOB", context=f"dob={dob}"
        )
        stats["ambiguous_dob"] += 1

    enrich_queue: list[tuple[int, str, dict]] = list(already_linked_enrich)
    for cand_pid, opta_pid, row in dob_links:
        claimed = conn.execute(
            """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
               VALUES ('player', 'opta', %s, %s, true)
               ON CONFLICT DO NOTHING
               RETURNING entity_id""",
            (opta_pid, cand_pid),
        ).fetchone()
        vega_pid = None
        if claimed:
            vega_pid = int(claimed[0])
            linked[opta_pid] = vega_pid
            used_vega_ids.add(vega_pid)
            stats["linked_by_dob"] += 1
        else:
            actual = conn.execute(
                """SELECT coalesce(p.merged_into, pi.entity_id)
                   FROM core.provider_ids pi
                   JOIN core.players p ON p.id = pi.entity_id
                   WHERE pi.entity_type = 'player' AND pi.provider = 'opta' AND pi.provider_key = %s""",
                (opta_pid,),
            ).fetchone()
            if actual:
                vega_pid = int(actual[0])
                linked[opta_pid] = vega_pid
                used_vega_ids.add(vega_pid)
        if vega_pid is not None and opta_pid not in unverified_reep_opids:
            enrich_queue.append((vega_pid, opta_pid, row))

    # PN-85: Sort all core.players enrichments by ascending PK and batch-lock ONLY rows needing update with FOR NO KEY UPDATE!
    enrich_queue.sort(key=lambda x: (x[0], x[1]))
    pids_to_lock = sorted({
        vpid
        for vpid, _opid, row in enrich_queue
        if _player_bio_needs_core_update(
            vega_players.get(vpid), row.get("player_name"), row.get("dob"), row.get("country_code"), row.get("height_cm"),
        )
    })
    locked_rows = _lock_players_for_bio_enrichment(conn, pids_to_lock)
    for vega_pid, opta_pid, row in enrich_queue:
        _enrich_player_bio(
            conn, vega_pid, row.get("player_name"), row.get("dob"), row.get("country_code"), row.get("height_cm"),
            vega_players, country_cache, opta_pid=opta_pid, locked_rows=locked_rows,
        )
        stats["enriched"] += 1

    return linked, stats


def reconcile_players_from_bios_chunked(
    conn,
    bio_rows: list[dict],
    country_cache: set[str],
    *,
    chunk_size: int = 500,
) -> tuple[dict[str, int], dict]:
    """Chunked, ascending-PK, deadlock-retryable bio reconciliation for `load_players_bio` & two-pass sync (PN-85).

    When `conn` already has an active caller transaction, delegates to `reconcile_players_from_bios` inside it.
    Otherwise runs short bounded transactions (`chunk_size` players each) in strictly ascending `core.players.id`
    order with `FOR NO KEY UPDATE`, skipping locks on unchanged rows and retrying `40P01`/`40001` cleanly.
    """
    if _in_transaction(conn):
        return reconcile_players_from_bios(conn, bio_rows, country_cache)

    from .reep import load_quarantined_reep_keys, load_unverified_reep_opta_players

    _run_tx_with_retry(conn, lambda: apply_resolved_reviews(conn, "opta"), label="players_bio_reviews")

    linked, used_vega_ids = _load_opta_player_links(conn)
    quarantined_reep_opids = load_quarantined_reep_keys(conn, "player", "opta")
    for q_opid in quarantined_reep_opids:
        linked.pop(q_opid, None)
    unverified_reep_opids = load_unverified_reep_opta_players(conn)

    dob_index: dict[date, list[tuple[int, str]]] = defaultdict(list)
    vega_players: dict[int, tuple[str | None, date | None, str | None, int | None]] = {}
    for pid, pname, dob, country, height in conn.execute(
        "SELECT id, name, birth_date, country_code, height_cm FROM core.players WHERE merged_into IS NULL"
    ):
        vega_players[pid] = (pname, dob, country, height)
        if pid not in used_vega_ids and pname and dob:
            dob_index[dob].append((pid, pname))

    dob_links, already_linked_enrich, ambiguous_dob = _plan_bio_reconciliation(
        bio_rows, linked, used_vega_ids, quarantined_reep_opids, unverified_reep_opids, dob_index,
    )

    stats = {"enriched": 0, "linked_by_dob": 0, "ambiguous_dob": 0}
    step = max(1, int(chunk_size))

    # 1. Record ambiguous DOB reviews in bounded retryable chunks
    for start in range(0, len(ambiguous_dob), step):
        chunk_amb = ambiguous_dob[start : start + step]

        def _write_amb(items=chunk_amb):
            for opta_pid, name, cands, dob in items:
                record_review(
                    conn, "player", "opta", opta_pid, name, cands, "AMBIGUOUS_PLAYER_DOB", context=f"dob={dob}"
                )
            return len(items)

        stats["ambiguous_dob"] += _run_tx_with_retry(conn, _write_amb, label=f"players_bio_amb:{start}")

    # 2. Claim DOB links and enrich newly linked players in ascending PK chunks
    for start in range(0, len(dob_links), step):
        chunk_links = dob_links[start : start + step]

        def _write_links(items=chunk_links):
            attempt_countries = set(country_cache)
            attempt_vp = {
                pid: vega_players[pid]
                for pid, _op, _r in items
                if pid in vega_players
            }
            claimed_links: list[tuple[str, int]] = []
            linked_cnt = 0
            to_enrich: list[tuple[int, str, dict]] = []
            for cand_pid, opta_pid, row in items:
                claimed = conn.execute(
                    """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                       VALUES ('player', 'opta', %s, %s, true)
                       ON CONFLICT DO NOTHING
                       RETURNING entity_id""",
                    (opta_pid, cand_pid),
                ).fetchone()
                vega_pid = None
                if claimed:
                    vega_pid = int(claimed[0])
                    claimed_links.append((opta_pid, vega_pid))
                    linked_cnt += 1
                else:
                    actual = conn.execute(
                        """SELECT coalesce(p.merged_into, pi.entity_id)
                           FROM core.provider_ids pi
                           JOIN core.players p ON p.id = pi.entity_id
                           WHERE pi.entity_type = 'player' AND pi.provider = 'opta' AND pi.provider_key = %s""",
                        (opta_pid,),
                    ).fetchone()
                    if actual:
                        vega_pid = int(actual[0])
                        claimed_links.append((opta_pid, vega_pid))
                if vega_pid is not None and opta_pid not in unverified_reep_opids:
                    to_enrich.append((vega_pid, opta_pid, row))
            to_enrich.sort(key=lambda x: (x[0], x[1]))
            pids_to_lock = sorted({
                vpid
                for vpid, _op, row in to_enrich
                if _player_bio_needs_core_update(
                    attempt_vp.get(vpid), row.get("player_name"), row.get("dob"), row.get("country_code"), row.get("height_cm"),
                )
            })
            locked_rows = _lock_players_for_bio_enrichment(conn, pids_to_lock)
            for vpid, opid, row in to_enrich:
                _enrich_player_bio(
                    conn, vpid, row.get("player_name"), row.get("dob"), row.get("country_code"), row.get("height_cm"),
                    attempt_vp, attempt_countries, opta_pid=opid, locked_rows=locked_rows,
                )
            return claimed_links, linked_cnt, len(to_enrich), attempt_vp, attempt_countries

        c_links, c_linked_cnt, c_enr_cnt, c_vp, c_countries = _run_tx_with_retry(
            conn, _write_links, label=f"players_bio_links:{start}",
        )
        for opid, vpid in c_links:
            linked[opid] = vpid
            used_vega_ids.add(vpid)
        vega_players.update(c_vp)
        country_cache.update(c_countries)
        stats["linked_by_dob"] += c_linked_cnt
        stats["enriched"] += c_enr_cnt

    # 3. Enrich already-linked players: skip 100% no-op rows without taking any locks,
    #    and process actionable rows in ascending PK chunks wrapped in deadlock retry!
    actionable_enrich: list[tuple[int, str, dict]] = []
    noop_enriched = 0
    for vpid, opid, row in already_linked_enrich:
        if _player_bio_needs_any_db_work(
            vega_players.get(vpid), row.get("player_name"), row.get("dob"), row.get("country_code"), row.get("height_cm"),
        ):
            actionable_enrich.append((vpid, opid, row))
        else:
            noop_enriched += 1
    stats["enriched"] += noop_enriched

    for start in range(0, len(actionable_enrich), step):
        chunk_enr = actionable_enrich[start : start + step]

        def _write_enrich(items=chunk_enr):
            attempt_countries = set(country_cache)
            attempt_vp = {
                vpid: vega_players[vpid]
                for vpid, _op, _r in items
                if vpid in vega_players
            }
            pids_to_lock = sorted({
                vpid
                for vpid, _op, row in items
                if _player_bio_needs_core_update(
                    attempt_vp.get(vpid), row.get("player_name"), row.get("dob"), row.get("country_code"), row.get("height_cm"),
                )
            })
            locked_rows = _lock_players_for_bio_enrichment(conn, pids_to_lock)
            for vpid, opid, row in items:
                _enrich_player_bio(
                    conn, vpid, row.get("player_name"), row.get("dob"), row.get("country_code"), row.get("height_cm"),
                    attempt_vp, attempt_countries, opta_pid=opid, locked_rows=locked_rows,
                )
            return len(items), attempt_vp, attempt_countries

        c_cnt, c_vp, c_countries = _run_tx_with_retry(
            conn, _write_enrich, label=f"players_bio_enrich:{start}",
        )
        vega_players.update(c_vp)
        country_cache.update(c_countries)
        stats["enriched"] += c_cnt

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
                "SELECT name, birth_date, country_code, height_cm FROM core.players WHERE id = %s FOR NO KEY UPDATE",
                (vega_pid,),
            ).fetchone()
            if live is not None:
                locked_rows[vega_pid] = live
        else:
            # Non-mutating path on core.players: verify live values without taking any row lock on core.players
            # if we are about to record a conflict or entity_names spelling; skip DB completely on exact no-op!
            cur_name, cur_dob, cur_country, cur_height = snap
            dob_conflict = dob is not None and cur_dob is not None and abs((dob - cur_dob).days) > 1
            name_compat = not (name and cur_name) or _player_names_compatible(name, cur_name, same_shirt=False, allow_skeleton=True)
            name_conflict = (not name_compat) and (not skip_name_check)
            needs_spelling = bool(name and cur_name and name != cur_name and (name_compat or skip_name_check))
            if not (dob_conflict or name_conflict or needs_spelling):
                return
            live = conn.execute(
                "SELECT name, birth_date, country_code, height_cm FROM core.players WHERE id = %s",
                (vega_pid,),
            ).fetchone()
            if live is not None and _player_bio_needs_core_update(
                live, name, dob, country, height, skip_name_check=skip_name_check,
            ):
                live = conn.execute(
                    "SELECT name, birth_date, country_code, height_cm FROM core.players WHERE id = %s FOR NO KEY UPDATE",
                    (vega_pid,),
                ).fetchone()
                if live is not None:
                    locked_rows[vega_pid] = live
    else:
        live = conn.execute(
            "SELECT name, birth_date, country_code, height_cm FROM core.players WHERE id = %s FOR NO KEY UPDATE",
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
    if name and cur_name and name != cur_name and (name_compat or skip_name_check):
        conn.execute(
            """INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source)
               SELECT 'player'::core.entity_type, %s, %s, lower(%s), 'source_spelling'::core.name_kind, 'opta'::core.provider
               WHERE NOT EXISTS (
                 SELECT 1 FROM core.entity_names
                 WHERE entity_type = 'player' AND entity_id = %s AND normalized = lower(%s)
               )
               ON CONFLICT DO NOTHING""",
            (vega_pid, name, name, vega_pid, name),
        )

    # Upgrade display name ONLY from empty or abbreviated initial ("A. Güler") -> compatible full name ("Arda Güler")
    if not cur_name:
        new_name = name
    elif name and name_compat and _is_abbreviated_player_name(cur_name) and not _is_abbreviated_player_name(name):
        new_name = name
    else:
        new_name = cur_name

    # Strict COALESCE-only for bio fields (never overwrite existing DOB, country_code, or height_cm)
    new_dob = cur_dob or dob
    new_country = cur_country or country
    new_height = cur_height or height

    if (new_name, new_dob, new_country, new_height) == (cur_name, cur_dob, cur_country, cur_height):
        return

    if new_country:
        ensure_country(conn, new_country, country_cache)
    updated = conn.execute(
        """UPDATE core.players
           SET name = %s,
               birth_date = coalesce(birth_date, %s),
               country_code = coalesce(country_code, %s),
               height_cm = coalesce(height_cm, %s),
               updated_at = now()
           WHERE id = %s
           RETURNING name, birth_date, country_code, height_cm""",
        (new_name, dob, country, height, vega_pid),
    ).fetchone()
    if updated:
        vega_players[vega_pid] = updated
        if locked_rows is not None:
            locked_rows[vega_pid] = updated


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
        _has_reep_links_table,
        _player_full_names_contradict,
        claim_reep_link,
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
        dob_index: dict[date, list[tuple[int, str]]] = defaultdict(list)
        vega_players: dict[int, tuple[str | None, date | None, str | None, int | None]] = {}
        for pid, pname, dob, country, height in conn.execute(
            "SELECT id, name, birth_date, country_code, height_cm FROM core.players WHERE merged_into IS NULL"
        ):
            vega_players[pid] = (pname, dob, country, height)
            if pid not in used_vega_ids and pname and dob:
                dob_index[dob].append((pid, pname))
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
                sample_detail = ""
                for a in rows:
                    mid, tid, sh = a.get("vega_match_id"), a.get("vega_team_id"), a.get("shirt_number")
                    if not mid or not tid:
                        continue
                    pteams = pitch_teams_by_mp.get((mid, vpid))
                    if pteams:
                        if tid in pteams:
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
                    if diff_sh > 0 or opp_team > 0:
                        suspect_opids.append((opid, vpid, sample_detail))
                    elif same_team_shirt_checked >= 1:
                        verified_reep_opids.append((opid, vpid, same_team_shirt_checked))
                    else:
                        # Defer bio enrichment & keep lineup_verified=false until actually shirt-checked on PitchAPI!
                        reep_unverified_skip_enrich.add(opid)
                elif not is_reep_link and diff_sh > 0 and same_sh == 0:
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
                    # Non-Reep bio-only pre-link contradicted by live lineup positive shirt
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
                (linked[opid], opid)
                for opid in all_pids
                if opid in linked and opid in bio_map and opid not in enriched_pids and opid not in reep_unverified_skip_enrich
            ),
            key=lambda x: (x[0], x[1]),
        )
        if already_enrich:
            pids_to_lock = sorted({
                vpid
                for vpid, opid in already_enrich
                if _player_bio_needs_core_update(
                    vega_players.get(vpid),
                    bio_map[opid].get("player_name"),
                    bio_map[opid].get("dob"),
                    bio_map[opid].get("country_code"),
                    bio_map[opid].get("height_cm"),
                )
            })
            locked_rows = _lock_players_for_bio_enrichment(conn, pids_to_lock)
            for vpid, opid in already_enrich:
                b = bio_map[opid]
                _enrich_player_bio(
                    conn, vpid, b.get("player_name"), b.get("dob"), b.get("country_code"), b.get("height_cm"),
                    vega_players, country_cache, opta_pid=opid, locked_rows=locked_rows,
                )
                enriched_pids.add(opid)

    def publish_native(claims, possible):
        # No writes or open transaction during the whole-file comparison.
        # Re-read roster conflicts and live ownership on each write attempt.
        def write():
            contested = roster_vetoes(conn, claims)
            accepted = native_claims(conn, "player", [row for row in claims if row[0] not in contested])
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
        stage0_lineups: dict[tuple[int, int], list[tuple[int, str, int | None]]] = defaultdict(list)
        stage0_player_teams: dict[int, dict[int, set[int]]] = defaultdict(lambda: defaultdict(set))
        match_comp_names: dict[int, str] = {}
        if touched_mids:
            for i in range(0, len(touched_mids), 5000):
                chunk = touched_mids[i : i + 5000]
                for mid, tid, pid, pname, shirt in conn.execute(
                    """SELECT lp.match_id, lp.team_id, lp.player_id, p.name, lp.shirt_number
                       FROM core.lineup_players lp
                       JOIN core.players p ON p.id = lp.player_id AND p.merged_into IS NULL
                       WHERE lp.match_id = ANY(%s)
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
                        stage0_lineups[(mid, tid)].append((pid, pname, shirt))
                        stage0_player_teams[mid][pid].add(tid)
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
            pitch_mts_p = [mt for mt in mt_obs_p if mt in stage0_lineups]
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
                opp_conflict = 0
                sample_ctx = ""
                for mid, tid in pitch_mts_p:
                    _on, sh = mt_obs_p[(mid, tid)]
                    vteams = stage0_player_teams[mid].get(prop.vega_pid)
                    if vteams and any(vt != tid for vt in vteams):
                        opp_conflict += 1
                        sample_ctx = f"opposing_team;mid={mid};opta_team={tid}"
                    for vpid_l, _vn, vsh in stage0_lineups[(mid, tid)]:
                        if vpid_l == prop.vega_pid:
                            shared_same += 1
                            if vsh is None or vsh <= 0:
                                shared_shirt_checked += 1
                            elif sh is not None and sh > 0:
                                if sh == vsh:
                                    shared_shirt_checked += 1
                                else:
                                    sh_conflict += 1
                                    sample_ctx = f"pitch_shirt={vsh};opta_shirt={sh}"
                if sh_conflict > 0 or opp_conflict > 0:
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
                elif claim.reason in ("ownership_discrepancy", "retired_key_conflict", "entity_already_has_provider"):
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

        # Deduplicate appearances per (match_id, team_id)
        mt_obs: dict[tuple[int, int], tuple[str, int | None]] = {}
        participation = {}
        conflicting_copy = False
        for r in rows:
            mid, tid = r.get("vega_match_id"), r.get("vega_team_id")
            if not mid or not tid:
                continue
            observation = (r.get("player_name") or canonical_name or "", r.get("shirt_number"))
            if native and (r.get("conflicting_copy") or mt_obs.get((mid, tid), observation) != observation):
                conflicting_copy = True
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
            if vpid in cand_vetoed:
                continue
            # Shirt-conflict ratio veto (Fable P2): tolerate isolated noisy shirt only with >= 3 same-shirt matches & <= 20% conflict rate!
            sh_conf = cand_shirt_conflict.get(vpid, 0)
            sh_same = cand_same_shirt.get(vpid, 0)
            if native:
                if (conflicting_copy or vpid in native.blocked_entities or not sh_same
                        or (sh_same < 2 and vpid not in exact_alias) or shared_cnt * 4 < n_pitch_mts * 3
                        or any(match_player_teams[mid].get(vpid, set()) - {team} for mid, team in pitch_mts)):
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

            round_matched = False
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
                    continue
                best_vpid = targets[0][0]
                if best_op_for_vpid.get(best_vpid) == opid:
                    chosen_map[opid] = best_vpid
                    if mark_shirt_only:
                        shirt_only_chosen.add(opid)
                    used_vega_ids.add(best_vpid)
                    round_matched = True
            if not round_matched:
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
                found_actual = dict(
                    cur.execute(
                        """SELECT pi.provider_key, coalesce(p.merged_into, pi.entity_id)
                           FROM core.provider_ids pi
                           JOIN core.players p ON p.id = pi.entity_id
                           WHERE pi.entity_type = 'player' AND pi.provider = 'opta' AND pi.provider_key = ANY(%s)""",
                        (missed_keys,),
                    ).fetchall()
                )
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


def _repoint_team_on_matches(cur, from_tid: int, to_tid: int, matches_by_season: dict[int, list[int]]):
    """Repoint a team across core.matches and all 25 per-match tables using indexed (season_id, match_id) lookups."""
    if not matches_by_season:
        return
    all_mids = [mid for mids in matches_by_season.values() for mid in mids]
    cur.execute(
        "UPDATE core.matches SET home_team_id = %s, updated_at = now() WHERE id = ANY(%s) AND home_team_id = %s",
        (to_tid, all_mids, from_tid),
    )
    cur.execute(
        "UPDATE core.matches SET away_team_id = %s, updated_at = now() WHERE id = ANY(%s) AND away_team_id = %s",
        (to_tid, all_mids, from_tid),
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
            cur.execute(
                sql.SQL(
                    "UPDATE core.{t} SET team_id = %s WHERE season_id = %s AND match_id = ANY(%s) AND team_id = %s"
                ).format(t=sql.Identifier(tbl)),
                (to_tid, sid, mids, from_tid),
            )
        for tbl in _PER_MATCH_TEAM_COL_TABLES:
            cur.execute(
                sql.SQL(
                    "UPDATE core.{t} SET team_id = %s WHERE season_id = %s AND match_id = ANY(%s) AND team_id = %s"
                ).format(t=sql.Identifier(tbl)),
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


def _can_delete_agg(target_conn, *, require_grade_write: bool = False) -> bool:
    has_agg = target_conn.execute(
        "SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'agg' AND has_schema_privilege(oid, 'USAGE'))"
    ).fetchone()[0]
    if not has_agg:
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

    resolved_pairs: list[tuple[int, int, int]] = []
    seen_p: set[tuple[int, int, int]] = set()
    for d_mid, c_mid, sid in all_pairs:
        fc = _final_mid(c_mid)
        if fc != d_mid and (d_mid, fc, sid) not in seen_p:
            seen_p.add((d_mid, fc, sid))
            resolved_pairs.append((d_mid, fc, sid))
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

            ok, _cnt = _run_agg_tx_with_retry(agg_target, _do_del_arr, label="fixture_agg_del:match_grade_arrivals")
            if not ok:
                all_chunks_ok = False
                break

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
        if all_eds:
            live_eds = sorted({
                r[0]
                for r in conn.execute(
                    "SELECT id FROM core.competition_seasons WHERE id = ANY(%s)",
                    (sorted(all_eds),),
                ).fetchall()
            })
            if live_eds:
                conn.execute(
                    """INSERT INTO ops.dirty_scopes(scope_kind, player_id, team_id, competition_season_id)
                       SELECT 'competition_season'::ops.scope_kind, NULL::integer, NULL::integer, e
                       FROM unnest(%s::integer[]) AS e
                       ON CONFLICT (scope_kind, player_id, team_id, competition_season_id, cohort_id) DO UPDATE
                       SET revision = ops.dirty_scopes.revision + 1, queued_at = now()""",
                    (live_eds,),
                )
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
# Told whole by one source or the other. Opta's own tables, kept beside, are not here.
_ONE_OWNER_TABLES = frozenset(t for t, _pk, _family, beside in _KEYED_MATCH_TABLES if not beside)


def _leave_what_is_told(cur, sid: int, loser: int, keeper: int) -> None:
    """Two sources told one match (LD-2). Of each family the keeper has, the loser's rows go, but for those of the same player,
    team or minute, which fill the keeper's blanks. Added up, the goals, the shots and the eleven would be there twice."""
    told = [(table, pk_cols) for table, pk_cols, _family, beside in _KEYED_MATCH_TABLES if pk_cols and not beside]
    for table, pk_cols in (*told, ("match_events", ()), ("shots", ())):
        same = sql.SQL(" AND ").join([sql.SQL("k.{c} = d.{c}").format(c=sql.Identifier(c)) for c in pk_cols] or [sql.SQL("false")])
        cur.execute(
            sql.SQL("""DELETE FROM core.{t} d WHERE d.season_id = %s AND d.match_id = %s
                         AND EXISTS (SELECT 1 FROM core.{t} k WHERE k.season_id = %s AND k.match_id = %s)
                         AND NOT EXISTS (SELECT 1 FROM core.{t} k WHERE k.season_id = %s AND k.match_id = %s AND {same})""").format(t=sql.Identifier(table), same=same),
            (sid, loser, sid, keeper, sid, keeper),
        )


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
    team_id_remap: tuple[int, int] | None = None,
) -> str | None:
    """Astra R5 P0-5: Preflight ALL FK-cascading keyed match tables for conflicting non-NULL payloads on PK collisions.

    When `team_id_remap=(dup_tid, canon_tid)` is supplied (pre-repoint team-key rotation preflight), normalizes
    `team_id` references before joining and comparing so expected `dup_id -> canon_id` substitutions neither
    hide collisions nor trigger false `CONFLICTING_*_PAYLOAD` blocks on tables like `pass_network_edges` or
    `player_physical_match`.
    """
    if core_table_cols is None:
        core_table_cols = _load_core_match_table_cols(cur)

    def _norm_expr(alias: str, col: str) -> sql.Composable:
        col_ref = sql.SQL("{a}.{c}").format(a=sql.SQL(alias), c=sql.Identifier(col))
        if team_id_remap is not None and col == "team_id":
            dup_tid, canon_tid = int(team_id_remap[0]), int(team_id_remap[1])
            return sql.SQL("(CASE WHEN {ref} = {d} THEN {c} ELSE {ref} END)").format(
                ref=col_ref, d=sql.Literal(dup_tid), c=sql.Literal(canon_tid)
            )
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
    all_parent_mids = sorted(
        {d for d, _c, _s, _r, _dr, _cr in match_merge_pairs}
        | {c for _d, c, _s, _r, _dr, _cr in match_merge_pairs}
    )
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
    from ..open_matchday_restore import IDS as _OMD_PROTECTED_IDS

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
            loser_has_pitch_key = {
                r[0]
                for r in cur.execute(
                    "SELECT entity_id FROM core.provider_ids WHERE entity_type='match' AND provider='pitchapi' AND is_current AND entity_id = ANY(%s)",
                    (dup_mids_all,),
                ).fetchall()
            }
            loser_has_opta_key = {
                r[0]
                for r in cur.execute(
                    "SELECT entity_id FROM core.provider_ids WHERE entity_type='match' AND provider='opta' AND is_current AND entity_id = ANY(%s)",
                    (dup_mids_all,),
                ).fetchall()
            }
            loser_is_opta_only = loser_has_opta_key - loser_has_pitch_key
            keeper_is_pitch_only: set[int] = set()
            if require_opta_to_pitchapi:
                canon_mids_all = sorted({c for _d, c, *_ in match_merge_pairs})
                keeper_has_pitch = {
                    r[0]
                    for r in cur.execute(
                        "SELECT entity_id FROM core.provider_ids WHERE entity_type='match' AND provider='pitchapi' AND is_current AND entity_id = ANY(%s)",
                        (canon_mids_all,),
                    ).fetchall()
                }
                keeper_has_opta = {
                    r[0]
                    for r in cur.execute(
                        "SELECT entity_id FROM core.provider_ids WHERE entity_type='match' AND provider='opta' AND is_current AND entity_id = ANY(%s)",
                        (canon_mids_all,),
                    ).fetchall()
                }
                keeper_is_pitch_only = keeper_has_pitch - keeper_has_opta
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
            for d_mid, c_mid, sid, rule, d_rec, c_rec in match_merge_pairs:
                if (
                    d_mid not in live_matches
                    or c_mid not in live_matches
                    or d_mid in locked_score_sel_dups
                    or d_mid in locked_archive_both
                    or c_mid in locked_archive_both
                ):
                    if rule == "pitch_rescheduled_ghost" and c_rec[2] is not None:
                        aborted_2a_editions.add(c_rec[2])
                    continue
                if require_opta_to_pitchapi and (d_mid not in loser_is_opta_only or c_mid not in keeper_is_pitch_only):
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
                if rule not in _PREPARED_GHOST_RULES | {"pitch_rescheduled_ghost", "pitch_same_day_result", "opta_vs_opta_superseded_ghost", "knockout_aet_same_day", "one_match_two_sources"}:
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
                        and d_mid not in loser_has_pitch_key
                    ):
                        continue
                    c_provs_lk = {
                        r[0]
                        for r in cur.execute(
                            "SELECT provider::text FROM core.provider_ids WHERE entity_type='match' AND entity_id=%s AND is_current",
                            (c_mid,),
                        ).fetchall()
                    }
                    if "pitchapi" not in c_provs_lk or "opta" in c_provs_lk:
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
                    if rule == "opta_vs_opta_superseded_ghost":
                        if d_mid in loser_has_pitch_key:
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
                        and d_hs is None and d_as is None and d_fin is None
                        and d_mid not in locked_played_facts
                    )
                    c_unplayed_postp = (
                        c_st == "postponed"
                        and c_hs is None and c_as is None and c_fin is None
                        and c_mid not in locked_played_facts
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
                    d_mid, c_mid, sid, rule, _dr, c_rec = item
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
                    elif rule == "one_match_two_sources":
                        pair_skip_tables = _ONE_OWNER_TABLES
                    else:
                        pair_skip_tables = frozenset()
                    conflict_tbl = _find_fk_table_conflict(
                        cur,
                        sid,
                        d_mid,
                        c_mid,
                        core_table_cols=core_table_cols,
                        skip_tables=pair_skip_tables,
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

            # PN-54 / PN-56i 2A all-or-nothing per edition under fixture_ed lock: if ANY ghost in an edition was blocked,
            # OR the LIVE core.matches multiset of ed_2a minus ghost_mids_2a breaks exact T*(T-1) bijection (e.g. a
            # cooperating writer committed an extra row before our lock), abort ALL 2A pairs for that edition!
            if expected_2a_by_ed:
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
                    if any(r[1] is None or r[2] is None or r[1] == r[2] or r[3] is None for r in surv_ed_rows):
                        aborted_2a_editions.add(ed_2a)
                        continue
                    teams_live = {t for _mid, h, a, _md in surv_ed_rows for t in (h, a)}
                    if len(teams_live) < 6 or len(surv_ed_rows) != len(teams_live) * (len(teams_live) - 1):
                        aborted_2a_editions.add(ed_2a)
                        continue
                    pair_counts_live = Counter((h, a) for _mid, h, a, _md in surv_ed_rows)
                    expected_pairs_live = {(h, a) for h in teams_live for a in teams_live if h != a}
                    if set(pair_counts_live.keys()) != expected_pairs_live or any(v != 1 for v in pair_counts_live.values()):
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

            local_touched_mids: set[int] = set()
            local_touched_eds: set[int] = set()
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
                touched_teams.add(c_rec[4])
                touched_teams.add(c_rec[5])
                local_touched_teams.add(c_rec[4])
                local_touched_teams.add(c_rec[5])

                # 4. Enrich canonical core.matches row (for 2A pitch_rescheduled_ghost & team_rotation_ghost:
                #    SKIP UPDATE core.matches completely so obsolete ghost fields NEVER touch keeper! PN-56i / PN-110)
                ht_governed = c_mid in locked_governed_ht
                summary_moved = False
                is_ghost_rule = rule == "pitch_rescheduled_ghost" or rule in _PREPARED_GHOST_RULES
                is_live_progression = (not is_ghost_rule) and (
                    (c_st == "postponed" and d_st in ("not_started", "in_play", "finished", "awarded"))
                    or (c_st == "not_started" and d_st in ("in_play", "finished", "awarded"))
                    or (c_st == "in_play" and d_st in ("finished", "awarded"))
                )
                promote_loser_pitch_key = bool(rule.startswith("pitch_") and not is_ghost_rule and is_live_progression and d_mid in loser_has_pitch_key)
                eff_adopt_opta = bool(adopt_opta_date and (d_mid in loser_is_opta_only))
                if rule == "one_match_two_sources":
                    _leave_what_is_told(cur, sid, d_mid, c_mid)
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
                    preserve_round = (rule == "pitch_rescheduled_ghost")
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
                               round_id = CASE WHEN %s THEN c.round_id ELSE coalesce(c.round_id, d.round_id) END,
                               attendance = coalesce(c.attendance, d.attendance),
                               note = coalesce(c.note, d.note),
                               revision = c.revision + 1,
                               updated_at = now()
                           FROM core.matches d
                           WHERE c.id = %s AND d.id = %s""",
                        (ht_governed, ht_governed, is_aet_merge, is_aet_merge, preserve_round, c_mid, d_mid),
                    )

                # 6. All keyed per-team, per-player, per-period, per-edge, and match tables (Astra R4 P0-7/P0-8 + R5 P0-5/P1-5):
                #    merge row-by-row by actual PK, coalescing compatible NULLs (including Opta xMetrics on player_match_stats
                #    and team_match_stats) and retaining conflicting non-FK external/Opta payloads + external match keys!
                moved_families: set[str] = set()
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
                    upd_sh0 = cur.execute(
                        """WITH same_key_pairs AS (
                             SELECT c.shot_no AS c_sn, d.shot_no AS d_sn,
                                    d.minute, d.minute_added, d.team_id, d.player_id, d.x, d.y, d.outcome,
                                    d.period, d.keeper_id, d.xg, d.xgot, d.is_on_target,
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
                    )
                    # Pass B1: Keyed loser -> unkeyed keeper (unambiguous 1-to-1)
                    upd_sh1 = cur.execute(
                        """WITH c_unkeyed AS (
                             SELECT c.shot_no, c.minute, c.minute_added, c.team_id, c.player_id, c.x, c.y, c.outcome,
                                    c.period, c.keeper_id, c.xg, c.xgot, c.is_on_target,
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
                             SELECT d.shot_no, d.provider_shot_key, d.period, d.keeper_id, d.xg, d.xgot, d.is_on_target,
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
                    )
                    # Pass B2 (Astra R4 P0-9): Unkeyed loser -> ANY unique keeper (keyed OR unkeyed), unambiguous 1-to-1
                    upd_sh1b = cur.execute(
                        """WITH c_unique AS (
                             SELECT c.shot_no, c.minute, c.minute_added, c.team_id, c.player_id, c.x, c.y, c.outcome,
                                    c.period, c.keeper_id, c.xg, c.xgot, c.is_on_target,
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
                             SELECT d.shot_no, d.period, d.keeper_id, d.xg, d.xgot, d.is_on_target,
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
                    )
                    # Pass C (Astra R5 P0-6): Unified 1-to-1 counterpart reservation across keyed & unkeyed rows.
                    # Every keeper row can satisfy AT MOST ONE loser row; conflicting same-key payloads AND ambiguous
                    # 2-to-1 unkeyed partial matches are ALWAYS preserved on c_mid!
                    upd_sh2 = cur.execute(
                        """WITH base AS (
                             SELECT coalesce(max(shot_no), 0) AS max_sn
                             FROM core.shots
                             WHERE season_id = %s AND match_id = %s
                           ),
                           c_rows AS (
                             SELECT shot_no, provider_shot_key,
                                    minute, minute_added, team_id, player_id, x, y, outcome,
                                    period, keeper_id, xg, xgot, is_on_target,
                                    goal_crossed_y, goal_crossed_z, is_inside_box, situation, body_part,
                                    is_blocked, blocked_x, blocked_y, is_own_goal, is_saved_off_line
                             FROM core.shots
                             WHERE season_id = %s AND match_id = %s
                           ),
                           d_rows AS (
                             SELECT shot_no, provider_shot_key,
                                    minute, minute_added, team_id, player_id, x, y, outcome,
                                    period, keeper_id, xg, xgot, is_on_target,
                                    goal_crossed_y, goal_crossed_z, is_inside_box, situation, body_part,
                                    is_blocked, blocked_x, blocked_y, is_own_goal, is_saved_off_line
                             FROM core.shots
                             WHERE season_id = %s AND match_id = %s
                           ),
                           c_k_rn AS (
                             SELECT *, row_number() OVER (
                               PARTITION BY provider_shot_key,
                                            minute, minute_added, team_id, player_id, x, y, outcome,
                                            period, keeper_id, xg, xgot, is_on_target,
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
                                            period, keeper_id, xg, xgot, is_on_target,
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
                                            period, keeper_id, xg, xgot, is_on_target,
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
                                            period, keeper_id, xg, xgot, is_on_target,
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
                    )
                    if (upd_sh0.rowcount or 0) + (upd_sh1.rowcount or 0) + (upd_sh1b.rowcount or 0) + (upd_sh2.rowcount or 0) > 0:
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
                cur.execute(
                    """INSERT INTO core.match_redirects(old_match_id, match_id)
                       VALUES (%s, %s)
                       ON CONFLICT (old_match_id) DO UPDATE SET match_id = EXCLUDED.match_id""",
                    (d_mid, c_mid),
                )

            # 13. Delete losers, persist durable _fixture_agg_pending journal (Astra R5 P0-4), AND bump
            #     ops.dirty_scopes STRICTLY BEFORE ops.resource_versions (Astra R5 P1-2) IN THIS SAME ATOMIC COMMIT!
            if live_dup_mids:
                # P1-2: Fixture merges have a known survivor c_mid — rebind ops.reep_links onto c_mid (NOT supersede!)
                for dm_id, cm_id, _sid_c in committed_pairs:
                    _rebind_reep_links_safe(cur, "match", int(dm_id), int(cm_id), reason="match_merged")
                del_m = cur.execute("DELETE FROM core.matches WHERE id = ANY(%s)", (live_dup_mids,))
                merged_count = del_m.rowcount or 0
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
                if local_touched_eds:
                    cur.execute(
                        """INSERT INTO ops.dirty_scopes(scope_kind, player_id, team_id, competition_season_id)
                           SELECT 'competition_season'::ops.scope_kind, NULL::integer, NULL::integer, e
                           FROM unnest(%s::integer[]) AS e
                           ON CONFLICT (scope_kind, player_id, team_id, competition_season_id, cohort_id) DO UPDATE
                           SET revision = ops.dirty_scopes.revision + 1, queued_at = now()""",
                        (sorted(local_touched_eds),),
                    )
                ver_pairs = sorted(
                    {("home", 1)}
                    | {("competition_season", e) for e in local_touched_eds}
                    | {("team", t) for t in local_touched_teams}
                    | {("match", m) for m in local_touched_mids}
                )
                cur.execute(
                    """INSERT INTO ops.resource_versions(resource_kind, resource_id)
                       SELECT k::ops.resource_kind, i FROM unnest(%s::text[], %s::integer[]) AS t(k, i)
                       ON CONFLICT (resource_kind, resource_id) DO UPDATE
                       SET version = ops.resource_versions.version + 1, updated_at = now()""",
                    ([k for k, _ in ver_pairs], [i for _, i in ver_pairs]),
                )

    # Step C (agg_target): idempotently drain durable _fixture_agg_pending journals (moving first_z grades,
    # round_teams, and non-duplicating league_round_matches onto surviving fixtures, purging rebuildable agg rows,
    # and clearing the journal once committed). Safe on retry after any crash between Step B and Step C!
    if not in_existing_tx:
        _drain_fixture_agg_pending(conn, agg_target, summary)
    return merged_count


def _rebind_reep_links_safe(cur, entity_type: str, loser_id: int, survivor_id: int, *, reason: str = "entity_merged") -> None:
    """Call Track C's `rebind_reep_links_on_merge` if present, propagating DB errors cleanly (PN-83 / F07 / P1-2)."""
    try:
        from . import reep as _reep_mod
    except ImportError:
        return
    fn = getattr(_reep_mod, "rebind_reep_links_on_merge", None)
    if fn is not None:
        fn(cur, entity_type, int(loser_id), int(survivor_id), reason=reason)


def filter_safe_rebuild_editions(conn, eds, *, agg_conn=None) -> list[int]:
    """Return ONLY `competition_season_id`s safe for full `calculator.refresh_competition_season` (R2-P0-2 / R4-P0-1 / R5-P1-1).

    Enforces:
    - `agg.standings` MUST be readable on `agg_conn` (or `conn`): callers lacking `agg` `USAGE`/`SELECT`
      (e.g. `vega_collect` without `agg_conn`) fail closed (`[]`) rather than risking `STANDINGS_STALE_SQL` wipes.
    - `season_id >= 2021 AND archive_key IS NULL`, with zero finished regular/group `core.matches` referencing a merged team.
    - Every row in `agg.standings` resolves via cycle-safe `WITH RECURSIVE` to an active root team with at least
      `greatest(1, coalesce(s.played, 1))` finished regular/group `core.matches` matching `(stage, group_name)` (or,
      if `agg.standings` is currently empty for the edition, at least one finished regular/group match exists).
    """
    ed_list = sorted({int(e) for e in (eds or ()) if e is not None})
    if not ed_list:
        return []
    agg_q = agg_conn if agg_conn is not None else conn
    has_agg_schema = bool(
        agg_q.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'agg' AND has_schema_privilege(oid, 'USAGE'))"
        ).fetchone()[0]
    )
    can_read_agg = bool(
        has_agg_schema
        and agg_q.execute(
            "SELECT to_regclass('agg.standings') IS NOT NULL AND has_table_privilege('agg.standings', 'SELECT')"
        ).fetchone()[0]
    )
    # R5-P1-1: Fail closed whenever agg.standings cannot be inspected!
    if not can_read_agg:
        return []
    modern_eds = [
        int(r[0])
        for r in conn.execute(
            """SELECT id FROM core.competition_seasons
               WHERE id = ANY(%s) AND season_id >= 2021 AND archive_key IS NULL
               ORDER BY season_id DESC, id""",
            (ed_list,),
        ).fetchall()
    ]
    if not modern_eds:
        return []

    # R4-P0-1: Reject ANY edition that STILL has any finished regular/group match referencing a merged team
    # (calculator.STANDINGS_SQL groups strictly by raw m.home_team_id/m.away_team_id, so rebuilding would
    # split M + S and re-create a merged-team row!). Check on `conn` so uncommitted merges in `conn` are visible.
    merged_match_eds = {
        int(r[0])
        for r in conn.execute(
            """SELECT DISTINCT m.competition_season_id
               FROM core.matches m
               LEFT JOIN core.rounds r ON r.id = m.round_id
               LEFT JOIN core.teams th ON th.id = m.home_team_id
               LEFT JOIN core.teams ta ON ta.id = m.away_team_id
               WHERE m.competition_season_id = ANY(%s)
                 AND m.status = 'finished'
                 AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
                 AND coalesce(r.stage, 'regular') IN ('regular', 'group')
                 AND (th.merged_into IS NOT NULL OR ta.merged_into IS NOT NULL)""",
            (modern_eds,),
        ).fetchall()
    }
    clean_eds = [e for e in modern_eds if e not in merged_match_eds]
    if not clean_eds:
        return []

    def _standings_rows_uncovered(ed_id: int, st_rows: list[tuple]) -> bool:
        # R4-P0-1: Resolve s.team_id recursively to its final active root (merged_into IS NULL, cycle-safe)
        # and count strictly res.root_id IN (m.home_team_id, m.away_team_id) (zero M+S double-counting!).
        tids = [int(r[0]) for r in st_rows]
        stages = [r[1] for r in st_rows]
        groups = [r[2] for r in st_rows]
        playeds = [int(r[3]) if r[3] is not None else None for r in st_rows]
        return bool(
            conn.execute(
                """WITH RECURSIVE
                     st(team_id, stage, group_name, played) AS (
                       SELECT * FROM unnest(%s::integer[], %s::text[], %s::text[], %s::integer[])
                     ),
                     st_roots AS (
                       SELECT DISTINCT s.team_id AS orig_tid, s.team_id AS cur_tid, ARRAY[s.team_id] AS path
                       FROM st s
                       UNION ALL
                       SELECT r.orig_tid, t.merged_into AS cur_tid, r.path || t.merged_into
                       FROM st_roots r
                       JOIN core.teams t ON t.id = r.cur_tid
                       WHERE t.merged_into IS NOT NULL
                         AND NOT (t.merged_into = ANY(r.path))
                         AND array_length(r.path, 1) < 32
                     ),
                     resolved AS (
                       SELECT r.orig_tid, r.cur_tid AS root_id
                       FROM st_roots r
                       JOIN core.teams t ON t.id = r.cur_tid
                       WHERE t.merged_into IS NULL
                     )
                   SELECT EXISTS (
                     SELECT 1
                     FROM st s
                     LEFT JOIN resolved res ON res.orig_tid = s.team_id
                     WHERE res.root_id IS NULL
                        OR (
                          SELECT count(*)
                          FROM core.matches m
                          LEFT JOIN core.rounds r ON r.id = m.round_id
                          WHERE m.competition_season_id = %s
                            AND m.status = 'finished'
                            AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
                            AND coalesce(r.stage, 'regular') IN ('regular', 'group')
                            AND (CASE WHEN r.stage = 'group' THEN 'group' END) IS NOT DISTINCT FROM s.stage
                            AND m.group_name IS NOT DISTINCT FROM s.group_name
                            AND res.root_id IN (m.home_team_id, m.away_team_id)
                        ) < greatest(1, coalesce(s.played, 1))
                   )""",
                (tids, stages, groups, playeds, ed_id),
            ).fetchone()[0]
        )

    safe: list[int] = []
    for ed_id in clean_eds:
        st_rows = agg_q.execute(
            """SELECT team_id, stage::text, group_name::text, played::integer
               FROM agg.standings
               WHERE competition_season_id = %s""",
            (ed_id,),
        ).fetchall()
        if st_rows:
            if not _standings_rows_uncovered(ed_id, st_rows):
                safe.append(ed_id)
        else:
            has_fin = bool(
                conn.execute(
                    """SELECT EXISTS (
                         SELECT 1 FROM core.matches m
                         LEFT JOIN core.rounds r ON r.id = m.round_id
                         WHERE m.competition_season_id = %s
                           AND m.status = 'finished'
                           AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
                           AND coalesce(r.stage, 'regular') IN ('regular', 'group')
                       )""",
                    (ed_id,),
                ).fetchone()[0]
            )
            if has_fin:
                safe.append(ed_id)
    return safe


def purge_merged_team_agg(
    conn,
    calc_conn=None,
    *,
    team_ids: list[int] | None = None,
    dry_run: bool = False,
    chunk_size: int = 200,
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
    }
    if not _can_delete_agg(agg_target):
        summary["status"] = "skipped_no_privilege"
        return summary

    # P0-8: Read committed merged teams on agg_target (NEVER trust uncommitted or active team_ids!).
    raw_merged = {
        int(r[0]): int(r[1])
        for r in agg_target.execute("SELECT id, merged_into FROM core.teams WHERE merged_into IS NOT NULL").fetchall()
    }
    if team_ids is not None:
        target_tids = sorted({int(t) for t in team_ids if t is not None and int(t) in raw_merged})
    else:
        target_tids = sorted(raw_merged.keys())
    summary["merged_teams_scanned"] = len(target_tids)
    if not target_tids:
        return summary

    surv_by_merged: dict[int, int] = {}
    for dtid in target_tids:
        cur_t = raw_merged.get(dtid)
        if cur_t is None:
            continue
        seen = {dtid}
        while cur_t in raw_merged and cur_t not in seen:
            seen.add(cur_t)
            cur_t = raw_merged[cur_t]
        if cur_t != dtid:
            surv_by_merged[dtid] = cur_t

    existing_agg = {
        r[0]
        for r in agg_target.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'agg' AND table_type = 'BASE TABLE'"
        ).fetchall()
    }
    affected_eds: set[int] = set()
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

    table_specs = (
        ("team_similar", sql.SQL("(a.team_id = ANY(%s) OR a.similar_team_id = ANY(%s))"), True),
        ("team_percentiles", sql.SQL("a.team_id = ANY(%s)"), False),
        ("team_index", sql.SQL("a.team_id = ANY(%s)"), False),
        ("team_season_stats", sql.SQL("a.team_id = ANY(%s)"), False),
        ("standings", sql.SQL("a.team_id = ANY(%s)"), False),
    )

    if dry_run:
        for tbl, where_sql, is_dual in table_specs:
            if tbl not in existing_agg:
                continue
            params = (target_tids, target_tids) if is_dual else (target_tids,)
            cnt = int(
                agg_target.execute(
                    sql.SQL("SELECT count(*)::int FROM agg.{t} a WHERE {w}").format(t=sql.Identifier(tbl), w=where_sql),
                    params,
                ).fetchone()[0]
            )
            if cnt > 0:
                summary["rows_deleted"] += cnt
                summary["by_table"][tbl] = cnt
        summary["affected_editions"] = len(affected_eds)
        return summary

    # Classify affected editions into rebuild-safe (>=2021, non-archive, 100% match-covered standings) vs archive/partial!
    live_ed_meta: list[tuple[int, int, int, str | None]] = []
    if affected_eds:
        live_ed_meta = [
            (int(r[0]), int(r[1]), int(r[2]), r[3])
            for r in agg_target.execute(
                """SELECT id, competition_id, season_id, archive_key
                   FROM core.competition_seasons
                   WHERE id = ANY(%s)
                   ORDER BY (season_id >= 2021) DESC, season_id DESC, id""",
                (sorted(affected_eds),),
            ).fetchall()
        ]
    live_eds = sorted({ed for ed, _cid, _sid, _ak in live_ed_meta})
    live_survs = sorted(set(surv_by_merged.values()))
    summary["affected_editions"] = len(live_eds)

    safe_rebuild_eds = filter_safe_rebuild_editions(agg_target, live_eds, agg_conn=agg_target) if "standings" in existing_agg else []
    safe_rebuild_set = set(safe_rebuild_eds)
    rekey_only_eds = {ed_id for ed_id in live_eds if ed_id not in safe_rebuild_set}

    # P1-10: Enqueue affected live editions in ops.dirty_scopes BEFORE deleting agg.* rows so a mid-delete
    # crash NEVER loses dirty edition tracking! (Only queue modern safe_rebuild_eds so calculator doesn't run
    # STANDINGS_STALE_SQL on archive/partial editions!)
    if safe_rebuild_eds and conn.execute("SELECT to_regclass('ops.dirty_scopes') IS NOT NULL").fetchone()[0]:
        with conn.transaction():
            conn.execute(
                """INSERT INTO ops.dirty_scopes(scope_kind, player_id, team_id, competition_season_id)
                   SELECT 'competition_season'::ops.scope_kind, NULL::integer, NULL::integer, e
                   FROM unnest(%s::integer[]) AS e
                   ON CONFLICT (scope_kind, player_id, team_id, competition_season_id, cohort_id) DO UPDATE
                   SET revision = ops.dirty_scopes.revision + 1, queued_at = now()""",
                (sorted(safe_rebuild_eds),),
            )

    agg_pks = _load_agg_table_pks(agg_target)
    all_ok = True

    # P0-8: For <2021 / archive / partially-covered editions, rekey merged-team rows onto active root survivor
    # whenever the survivor does not already have a row in agg.standings / agg.team_season_stats!
    if rekey_only_eds and surv_by_merged:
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
                    moved = 0
                    for dtid_, stid_ in pairs_:
                        r_up = agg_target.execute(
                            sql.SQL(
                                f"""UPDATE agg.{{t}} d
                                    SET team_id = %s
                                    WHERE d.competition_season_id = ANY(%s)
                                      AND d.team_id = %s
                                      AND NOT EXISTS (SELECT 1 FROM agg.{{t}} c WHERE {km})"""
                            ).format(t=t_id),
                            (stid_, rekey_eds_list, dtid_, stid_),
                        )
                        moved += int(r_up.rowcount or 0)
                    return moved

                ok_rk, rk_cnt = _run_agg_tx_with_retry(agg_target, _do_rekey, label=f"merged_team_agg_rekey:{tbl_rk}")
                if not ok_rk:
                    all_ok = False
                    break
                summary["rows_rekeyed"] += int(rk_cnt or 0)
            if not all_ok:
                summary["status"] = "incomplete"
                return summary

    for tbl, where_sql, is_dual in table_specs:
        if tbl not in existing_agg:
            continue
        tbl_id = sql.Identifier(tbl)
        pk_cols = agg_pks.get(tbl)
        tbl_deleted = 0
        for tid_chunk in _agg_chunked(target_tids, chunk_size):
            params = (tid_chunk, tid_chunk) if is_dual else (tid_chunk,)

            def _do_del(t_id=tbl_id, pk=pk_cols, w=where_sql, p=params):
                return _delete_agg_pk_ordered(
                    agg_target,
                    sql.Identifier("agg"),
                    t_id,
                    "a",
                    pk,
                    w,
                    p,
                )

            ok, cnt = _run_agg_tx_with_retry(agg_target, _do_del, label=f"merged_team_agg:{tbl}")
            if not ok:
                all_ok = False
                break
            tbl_deleted += int(cnt or 0)
        if tbl_deleted > 0:
            summary["by_table"][tbl] = tbl_deleted
            summary["rows_deleted"] += tbl_deleted
        if not all_ok:
            summary["status"] = "incomplete"
            return summary

    if live_eds or live_survs:
        with conn.transaction():
            ver_pairs = sorted(
                {("home", 1)}
                | {("competition_season", e) for e in live_eds}
                | {("team", t) for t in live_survs}
            )
            conn.execute(
                """INSERT INTO ops.resource_versions(resource_kind, resource_id)
                   SELECT k::ops.resource_kind, i FROM unnest(%s::text[], %s::integer[]) AS t(k, i)
                   ON CONFLICT (resource_kind, resource_id) DO UPDATE
                   SET version = ops.resource_versions.version + 1, updated_at = now()""",
                ([k for k, _ in ver_pairs], [i for _, i in ver_pairs]),
            )
    return summary


def repair_player_ownership(*args, **kwargs):
    """Lazy wrapper avoiding circular import when callers `import vega.panna.ownership` directly (P2-1)."""
    from .ownership import repair_player_ownership as _impl

    return _impl(*args, **kwargs)
