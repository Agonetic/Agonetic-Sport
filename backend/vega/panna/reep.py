"""What the retired Reep bridge left in the registry, and the name helpers it brought.

The Reep v1 bridge linked players, clubs and matches between sources until the native identity registry replaced it in
December 2026. Its links stay in `ops.reep_links` and `ops.provider_links` (rule `reep_bridge`): the imports still
read them, to respect a quarantine, to check a link against a first line-up, and to keep it through a merge of two rows.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
import re

from ..open_matchday_restore import IDS as _OMD_PROTECTED_IDS
from ..sources import normalize
from .catalog import normalize_country_code

RULE_REEP_BRIDGE = "reep_bridge"  # Matches ops.provider_links CHECK (rule ~ '^[a-z_]{1,40}$')
_RE_STATUS_REASON = re.compile(r"^[a-z_]{1,40}$")

# ---------------------------------------------------------------------------
# Trait, Gender, Age-Band / Reserve & Name Helpers (PN-58)
# ---------------------------------------------------------------------------

_AGE_BAND_RE = re.compile(r"\b(?:u|under|sub)[\s-]?(1[5-9]|2[0-3])\b", re.IGNORECASE)
_JUVENIL_PRIMAVERA_RE = re.compile(r"\b(?:juvenil|primavera)\b", re.IGNORECASE)
# Reserve / B / II / C / III suffixes: never match leading "B. Mönchengladbach", "B-93", or "Hapoel B'nei Sakhnin"!
_RESERVE_B_RE = re.compile(
    r"(?:\s+(?:b|ii)(?:\s+(?:fc|cf|sc|sd|cd|ud|rc|ac|as|sv|tsv|vfb|vfl|fk|sk|bk|if|ik))?\s*$|\(\s*(?:b|ii)\s*\))",
    re.IGNORECASE,
)
_RESERVE_C_RE = re.compile(
    r"(?:\s+(?:c|iii)(?:\s+(?:fc|cf|sc|sd|cd|ud))?\s*$|\(\s*(?:c|iii)\s*\))",
    re.IGNORECASE,
)
# Only unambiguously reserve-exclusive keywords (NOT bare fortuna/futuro/sanse which hit Fortuna Düsseldorf/Sittard, Futuro Kings, UD Sanse!)
_RESERVE_KW_RE = re.compile(
    r"(?:\b(?:reserves?|espoirs?|castilla|next\s*gen|mestalla|promesas|vetusta|fabril|mirandilla|ilicitano|youth|academy)\b|^\s*jong\s+)",
    re.IGNORECASE,
)
_UNMARKED_RESERVES = frozenset(
    normalize(x)
    for x in (
        "bilbao athletic",
        "celta fortuna",
        "rc celta fortuna",
        "celta de vigo fortuna",
        "juventus next gen",
        "milan futuro",
        "ac milan futuro",
        "real madrid castilla",
        "barcelona atletic",
        "barca atletic",
        "fc barcelona atletic",
        "valencia mestalla",
        "valencia cf mestalla",
        "osasuna promesas",
        "ca osasuna promesas",
        "real oviedo vetusta",
        "deportivo fabril",
        "rc deportivo fabril",
        "cadiz mirandilla",
        "real sociedad sanse",
        "sevilla atletico",
        "betis deportivo",
        "betis deportivo balompie",
        "atletico madrileno",
        "atletico malagueno",
        "las palmas atletico",
        "sporting atletico",
        "real valladolid promesas",
        "valladolid promesas",
        "rayo cantabria",
        "deportivo aragon",
        "real zaragoza deportivo aragon",
        "recreativo granada",
        "elche ilicitano",
        "real murcia imperial",
        "murcia imperial",
        "levante atletico",
        "atletico levante",
        "jong ajax",
        "jong psv",
        "jong az",
        "jong utrecht",
        "jong fc utrecht",
    )
)
_SENIOR_ROMAN_ALLOWLIST = frozenset(
    normalize(x)
    for x in (
        "willem ii",
        "willem ii tilburg",
    )
)
_WOMENS_SIGNAL_RE = re.compile(
    r"(?:\b(?:women'?s?|woman|ladies|wfc|fcw|femminile|f[eé]minines?|f[eé]minin|frauen|femenino|femenina|femenil|feminino|damer|damallsvenskan|kvindeliga|toppserien|vrouwen|wsl|nwsl|uwcl|wwc|liga[\s_]f|arkema|frauen[\s_-]bundesliga|serie[\s_]a[\s_]femminile)\b|\(w\))",
    re.IGNORECASE,
)

# Complete ISO-3166-1 alpha-2 / alpha-3 <-> FIFA / Agonetic country code canonicalization (P1-6, P2-7 / R2-P2-2)
_ISO2_TO_FIFA: dict[str, str] = {
    "AD": "AND", "AE": "UAE", "AF": "AFG", "AG": "ATG", "AI": "AIA", "AL": "ALB",
    "AM": "ARM", "AO": "ANG", "AQ": "ATA", "AR": "ARG", "AS": "ASA", "AT": "AUT",
    "AU": "AUS", "AW": "ARU", "AX": "ALA", "AZ": "AZE", "BA": "BIH", "BB": "BRB",
    "BD": "BAN", "BE": "BEL", "BF": "BFA", "BG": "BUL", "BH": "BHR", "BI": "BDI",
    "BJ": "BEN", "BL": "BLM", "BM": "BER", "BN": "BRU", "BO": "BOL", "BQ": "BES",
    "BR": "BRA", "BS": "BAH", "BT": "BHU", "BV": "BVT", "BW": "BOT", "BY": "BLR",
    "BZ": "BLZ", "CA": "CAN", "CC": "CCK", "CD": "COD", "CF": "CTA", "CG": "CGO",
    "CH": "SUI", "CI": "CIV", "CK": "COK", "CL": "CHI", "CM": "CMR", "CN": "CHN",
    "CO": "COL", "CR": "CRC", "CU": "CUB", "CV": "CPV", "CW": "CUW", "CX": "CXR",
    "CY": "CYP", "CZ": "CZE", "DE": "GER", "DJ": "DJI", "DK": "DEN", "DM": "DMA",
    "DO": "DOM", "DZ": "ALG", "EC": "ECU", "EE": "EST", "EG": "EGY", "EH": "ESH",
    "ER": "ERI", "ES": "ESP", "ET": "ETH", "FI": "FIN", "FJ": "FIJ", "FK": "FLK",
    "FM": "FSM", "FO": "FRO", "FR": "FRA", "GA": "GAB", "GB": "GBR", "GD": "GRN",
    "GE": "GEO", "GF": "GUF", "GG": "GGY", "GH": "GHA", "GI": "GIB", "GL": "GRL",
    "GM": "GAM", "GN": "GUI", "GP": "GLP", "GQ": "EQG", "GR": "GRE", "GS": "SGS",
    "GT": "GUA", "GU": "GUM", "GW": "GNB", "GY": "GUY", "HK": "HKG", "HM": "HMD",
    "HN": "HON", "HR": "CRO", "HT": "HAI", "HU": "HUN", "ID": "IDN", "IE": "IRL",
    "IL": "ISR", "IM": "IMN", "IN": "IND", "IO": "IOT", "IQ": "IRQ", "IR": "IRN",
    "IS": "ISL", "IT": "ITA", "JE": "JEY", "JM": "JAM", "JO": "JOR", "JP": "JPN",
    "KE": "KEN", "KG": "KGZ", "KH": "CAM", "KI": "KIR", "KM": "COM", "KN": "SKN",
    "KP": "PRK", "KR": "KOR", "KW": "KUW", "KY": "CAY", "KZ": "KAZ", "LA": "LAO",
    "LB": "LBN", "LC": "LCA", "LI": "LIE", "LK": "SRI", "LR": "LBR", "LS": "LES",
    "LT": "LTU", "LU": "LUX", "LV": "LVA", "LY": "LBY", "MA": "MAR", "MC": "MCO",
    "MD": "MDA", "ME": "MNE", "MF": "MAF", "MG": "MAD", "MH": "MHL", "MK": "MKD",
    "ML": "MLI", "MM": "MYA", "MN": "MNG", "MO": "MAC", "MP": "MNP", "MQ": "MTQ",
    "MR": "MTN", "MS": "MSR", "MT": "MLT", "MU": "MRI", "MV": "MDV", "MW": "MWI",
    "MX": "MEX", "MY": "MAS", "MZ": "MOZ", "NA": "NAM", "NC": "NCL", "NE": "NIG",
    "NF": "NFK", "NG": "NGA", "NI": "NCA", "NL": "NED", "NO": "NOR", "NP": "NEP",
    "NR": "NRU", "NU": "NIU", "NZ": "NZL", "OM": "OMA", "PA": "PAN", "PE": "PER",
    "PF": "TAH", "PG": "PNG", "PH": "PHI", "PK": "PAK", "PL": "POL", "PM": "SPM",
    "PN": "PCN", "PR": "PUR", "PS": "PLE", "PT": "POR", "PW": "PLW", "PY": "PAR",
    "QA": "QAT", "RE": "REU", "RO": "ROU", "RS": "SRB", "RU": "RUS", "RW": "RWA",
    "SA": "KSA", "SB": "SOL", "SC": "SEY", "SD": "SDN", "SE": "SWE", "SG": "SIN",
    "SH": "SHN", "SI": "SLO", "SJ": "SJM", "SK": "SVK", "SL": "SLE", "SM": "SMR",
    "SN": "SEN", "SO": "SOM", "SR": "SUR", "SS": "SSD", "ST": "STP", "SV": "SLV",
    "SX": "SXM", "SY": "SYR", "SZ": "SWZ", "TC": "TCA", "TD": "CHA", "TF": "ATF",
    "TG": "TOG", "TH": "THA", "TJ": "TJK", "TK": "TKL", "TL": "TLS", "TM": "TKM",
    "TN": "TUN", "TO": "TGA", "TR": "TUR", "TT": "TRI", "TV": "TUV", "TW": "TPE",
    "TZ": "TAN", "UA": "UKR", "UG": "UGA", "UM": "UMI", "US": "USA", "UY": "URU",
    "UZ": "UZB", "VA": "VAT", "VC": "VIN", "VE": "VEN", "VG": "VGB", "VI": "VIR",
    "VN": "VIE", "VU": "VAN", "WF": "WLF", "WS": "SAM", "XK": "KOS", "YE": "YEM",
    "YT": "MYT", "ZA": "RSA", "ZM": "ZAM", "ZW": "ZIM",
}
_ISO_TO_FIFA: dict[str, str] = {
    "ABW": "ARU", "AGO": "ANG", "ARE": "UAE", "ASM": "ASA", "ATG": "ATG", "BAR": "BRB", "BFA": "BFA",
    "BGD": "BAN", "BGR": "BUL", "BHS": "BAH", "BMU": "BER", "BRB": "BRB", "BRN": "BRU", "BUR": "BFA",
    "BTN": "BHU", "BWA": "BOT", "CAF": "CTA", "CHE": "SUI", "CHL": "CHI", "COD": "COD",
    "COG": "CGO", "CRI": "CRC", "CYM": "CAY", "DEU": "GER", "DNK": "DEN", "DZA": "ALG", "ESA": "SLV",
    "FJI": "FIJ", "GIN": "GUI", "GMB": "GAM", "GNB": "GNB", "GNQ": "EQG", "GRC": "GRE",
    "GRD": "GRN", "GTM": "GUA", "HND": "HON", "HRV": "CRO", "HTI": "HAI", "IDN": "IDN", "INA": "IDN",
    "IRI": "IRN", "IRN": "IRN", "KHM": "CAM", "KNA": "SKN", "KVX": "KOS", "KWT": "KUW", "LAT": "LVA", "LBA": "LBY",
    "LBN": "LBN", "LBY": "LBY", "LIB": "LBN", "LKA": "SRI", "LSO": "LES", "LVA": "LVA", "MAW": "MWI",
    "MDG": "MAD", "MMR": "MYA", "MNG": "MNG", "MRT": "MTN", "MUS": "MRI", "MWI": "MWI", "MYS": "MAS",
    "NER": "NIG", "NGA": "NGA", "NGR": "NGA", "NIC": "NCA", "NLD": "NED", "NPL": "NEP", "OMN": "OMA",
    "PHL": "PHI", "PRI": "PUR", "PRT": "POR", "PRY": "PAR", "PSE": "PLE", "PYF": "TAH", "ROM": "ROU", "ROU": "ROU",
    "SAU": "KSA", "SDN": "SDN", "SGP": "SIN", "SLB": "SOL", "SLV": "SLV", "SUD": "SDN", "SVN": "SLO",
    "SWZ": "SWZ", "SYC": "SEY", "TCD": "CHA", "TGO": "TOG", "TON": "TGA", "TTO": "TRI", "TWN": "TPE",
    "TZA": "TAN", "URY": "URU", "VCT": "VIN", "VNM": "VIE", "VUT": "VAN", "WSM": "SAM", "XKX": "KOS",
    "ZAF": "RSA", "ZMB": "ZAM", "ZWE": "ZIM",
}
_UK_HOME_NATIONS = frozenset({"GBR", "ENG", "SCO", "WAL", "NIR"})
_UK_SUBDIV_TO_FIFA: dict[str, str] = {
    "GB-ENG": "ENG",
    "GB-SCT": "SCO",
    "GB-WLS": "WAL",
    "GB-NIR": "NIR",
}
_KNOWN_COUNTRY_CODES = frozenset(
    set(_ISO2_TO_FIFA.keys())
    | set(_ISO2_TO_FIFA.values())
    | set(_ISO_TO_FIFA.keys())
    | set(_ISO_TO_FIFA.values())
    | set(_UK_SUBDIV_TO_FIFA.keys())
    | _UK_HOME_NATIONS
)


def is_known_country_code(code: str | None) -> bool:
    """Return True strictly for known ISO2/ISO3/FIFA country codes (rejecting 'DFB', 'EFL', etc., R3-P1-2)."""
    if not code:
        return False
    return str(code).strip().upper() in _KNOWN_COUNTRY_CODES


def _canonical_country_code(code: str | None) -> str | None:
    if not code:
        return None
    raw = str(code).strip().upper()
    if not raw:
        return None
    if raw in _UK_SUBDIV_TO_FIFA:
        return _UK_SUBDIV_TO_FIFA[raw]
    if len(raw) == 2:
        return _ISO2_TO_FIFA.get(raw)
    norm = normalize_country_code(raw)
    if not norm or norm not in _KNOWN_COUNTRY_CODES:
        return None
    return _ISO_TO_FIFA.get(norm, norm)


def countries_compatible(code_a: str | None, code_b: str | None) -> bool:
    """ISO2/ISO3 <-> FIFA compatible country comparison (GBR <-> UK home nations & ENG <-> WAL only, R2-P2-2)."""
    if not code_a or not code_b:
        return True
    ca = _canonical_country_code(code_a)
    cb = _canonical_country_code(code_b)
    if not ca or not cb:
        return True
    if ca == cb:
        return True
    if (ca == "GBR" and cb in _UK_HOME_NATIONS) or (cb == "GBR" and ca in _UK_HOME_NATIONS):
        return True
    # Welsh clubs (Cardiff, Swansea, Wrexham, Newport) compete in the English league pyramid
    if {ca, cb} == {"ENG", "WAL"}:
        return True
    return False


def extract_team_age_band(name: str | None) -> str:
    """Return explicit age/reserve band: 'u15'..'u23', 'reserve', 'reserve_c', or 'senior' (PN-58)."""
    raw = (name or "").strip()
    if not raw:
        return "senior"
    norm = normalize(raw)
    if norm in _SENIOR_ROMAN_ALLOWLIST:
        return "senior"
    m_age = _AGE_BAND_RE.search(raw)
    if m_age:
        return f"u{m_age.group(1)}"
    if _JUVENIL_PRIMAVERA_RE.search(raw):
        return "u19"
    if norm in _UNMARKED_RESERVES or _RESERVE_KW_RE.search(raw):
        return "reserve"
    # Check trailing/parenthesized C / III tokens carefully (never match "F C", "S C", "A C")
    if _RESERVE_C_RE.search(raw):
        toks = re.findall(r"[a-z0-9]+", raw.casefold())
        if toks and (
            "iii" in toks[-2:]
            or (toks[-1] == "c" and len(toks) >= 2 and toks[-2] not in ("f", "s", "a", "r", "u", "v"))
            or (len(toks) >= 3 and toks[-2] == "c" and toks[-3] not in ("f", "s", "a", "r", "u", "v"))
        ):
            return "reserve_c"
    if _RESERVE_B_RE.search(raw):
        return "reserve"
    return "senior"


def team_age_band_from_names(names) -> str:
    """Return non-senior band if ANY name of the team marks youth/reserve, else 'senior'."""
    bands = [extract_team_age_band(n) for n in names if n]
    non_senior = [b for b in bands if b != "senior"]
    if not non_senior:
        return "senior"
    return Counter(non_senior).most_common(1)[0][0]


def is_womens_text(text: str | None) -> bool:
    return bool(_WOMENS_SIGNAL_RE.search(text or ""))


# ---------------------------------------------------------------------------
# DB Guard Queries (PN-55, PN-57, PN-58, PN-59)
# ---------------------------------------------------------------------------

def _has_reep_links_table(conn) -> bool:
    return bool(conn.execute("SELECT to_regclass('ops.reep_links') IS NOT NULL").fetchone()[0])


def load_pn55_protected_matches_and_teams(conn) -> tuple[set[int], set[int]]:
    """Return (protected_match_ids, protected_team_ids) enforcing the exact PN-55 archive/cup/OMD boundary (incl. mixed-use teams)."""
    omd_ids = list(_OMD_PROTECTED_IDS)
    protected_mids: set[int] = set(omd_ids)
    protected_tids: set[int] = set()

    for mid, htid, atid in conn.execute(
        """SELECT m.id,
                  coalesce(th.merged_into, m.home_team_id),
                  coalesce(ta.merged_into, m.away_team_id)
           FROM core.matches m
           JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
           LEFT JOIN core.teams th ON th.id = m.home_team_id
           LEFT JOIN core.teams ta ON ta.id = m.away_team_id
           WHERE m.archive_key IS NOT NULL
              OR cs.archive_key IS NOT NULL
              OR cs.cup_key IS NOT NULL
              OR m.source = 'open_matchday'::core.provider
              OR m.id = ANY(%s)
              OR EXISTS (SELECT 1 FROM core.archive_match_attestations a WHERE a.match_id = m.id)
              OR EXISTS (SELECT 1 FROM core.team_side_corrections t WHERE t.match_id = m.id)""",
        (omd_ids,),
    ):
        protected_mids.add(mid)
        if htid:
            protected_tids.add(htid)
        if atid:
            protected_tids.add(atid)

    for (tid,) in conn.execute(
        """SELECT DISTINCT coalesce(t.merged_into, ts.team_id)
           FROM core.team_seasons ts
           JOIN core.competition_seasons cs ON cs.id = ts.competition_season_id
           LEFT JOIN core.teams t ON t.id = ts.team_id
           WHERE cs.archive_key IS NOT NULL OR cs.cup_key IS NOT NULL"""
    ):
        if tid:
            protected_tids.add(tid)

    return protected_mids, protected_tids


def is_team_pn55_protected_live(conn, team_id: int) -> bool:
    """Re-verify PN-55 boundary for a single team (including teams merged into it) under lock before Stage 0 commit."""
    omd_ids = list(_OMD_PROTECTED_IDS)
    return bool(
        conn.execute(
            """WITH team_group AS (
                 SELECT %s::integer AS tid
                 UNION
                 SELECT id FROM core.teams WHERE merged_into = %s
               )
               SELECT EXISTS (
                 SELECT 1
                 FROM core.matches m
                 JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                 WHERE (m.home_team_id IN (SELECT tid FROM team_group) OR m.away_team_id IN (SELECT tid FROM team_group))
                   AND (
                     m.archive_key IS NOT NULL
                     OR cs.archive_key IS NOT NULL
                     OR cs.cup_key IS NOT NULL
                     OR m.source = 'open_matchday'::core.provider
                     OR m.id = ANY(%s)
                     OR EXISTS (SELECT 1 FROM core.archive_match_attestations a WHERE a.match_id = m.id)
                     OR EXISTS (SELECT 1 FROM core.team_side_corrections tc WHERE tc.match_id = m.id)
                   )
               ) OR EXISTS (
                 SELECT 1
                 FROM core.team_seasons ts
                 JOIN core.competition_seasons cs ON cs.id = ts.competition_season_id
                 WHERE ts.team_id IN (SELECT tid FROM team_group)
                   AND (cs.archive_key IS NOT NULL OR cs.cup_key IS NOT NULL)
               )""",
            (team_id, team_id, omd_ids),
        ).fetchone()[0]
    )


def load_reep_created_keys(conn, entity_type: str) -> set[tuple[str, str]]:
    """Return {(provider, provider_key)} created by reep_bridge (NEVER allowed as anchors for another Reep jump, PN-57)."""
    out: set[tuple[str, str]] = {
        (r[0], r[1])
        for r in conn.execute(
            "SELECT provider::text, provider_key FROM ops.provider_links WHERE entity_type = %s AND rule = %s",
            (entity_type, RULE_REEP_BRIDGE),
        )
    }
    if _has_reep_links_table(conn):
        for r in conn.execute(
            "SELECT target_provider::text, target_key FROM ops.reep_links WHERE entity_type = %s",
            (entity_type,),
        ):
            out.add((r[0], r[1]))
    return out


def load_retired_native_keys(conn, entity_type: str) -> set[tuple[str, str]]:
    """Only explicit batch rollbacks are unusable. Historical aliases remain valid."""
    return set(conn.execute(
        """SELECT provider::text, provider_key FROM ops.native_identity_additions
           WHERE entity_type=%s AND retired_at IS NOT NULL""", (entity_type,)
    ))


def load_quarantined_reep_keys(conn, entity_type: str, target_provider: str) -> set[str]:
    """Return quarantines, pending REEP hard vetoes and explicit administrative rollbacks."""
    out: set[str] = {
        r[0]
        for r in conn.execute(
            """SELECT provider_key FROM ops.provider_links
               WHERE entity_type = %s AND provider = %s AND quarantined_at IS NOT NULL""",
            (entity_type, target_provider),
        )
    }
    if _has_reep_links_table(conn):
        for (k,) in conn.execute(
            """SELECT target_key FROM ops.reep_links
               WHERE entity_type = %s AND target_provider = %s AND status = 'quarantined'""",
            (entity_type, target_provider),
        ):
            out.add(k)
    for (k,) in conn.execute(
        """SELECT provider_key FROM ops.identity_review
           WHERE entity_type = %s AND provider = %s AND status = 'pending'
             AND reason LIKE 'REEP\\_%%' ESCAPE '\\'
             AND reason <> 'REEP_STUB_MERGE_CANDIDATE'""",
        (entity_type, target_provider),
    ):
        out.add(k)
    out.update(key for provider, key in load_retired_native_keys(conn, entity_type) if provider == target_provider)
    return out


def load_unverified_reep_opta_players(conn) -> set[str]:
    """Return active Stage 0 Reep Opta player keys that have NOT yet been explicitly PitchAPI-lineup verified (R2-P0-3).

    NEVER infers verification retrospectively from core.opta_lineup_details JOIN core.lineup_players (because
    load_lineups writes BOTH tables!). Relies strictly on ops.reep_links.lineup_verified (and ops.provider_links.evidence <= 0),
    which flips true ONLY when Path A or reconcile_players_for_appearances confirms same_team_shirt_checked >= 1 against
    a pre-existing un-overwritten PitchAPI core.lineup_players row BEFORE load_lineups writes.
    """
    out: set[str] = set()
    has_reep = _has_reep_links_table(conn)
    if has_reep:
        for (okey,) in conn.execute(
            """SELECT target_key
               FROM ops.reep_links
               WHERE entity_type = 'player' AND target_provider = 'opta'
                 AND status = 'active' AND NOT lineup_verified"""
        ):
            out.add(okey)
        for (okey,) in conn.execute(
            """SELECT pl.provider_key
               FROM ops.provider_links pl
               WHERE pl.entity_type = 'player' AND pl.provider = 'opta'
                 AND pl.rule = %s AND pl.quarantined_at IS NULL
                 AND coalesce(pl.evidence, 0) <= 0
                 AND NOT EXISTS (
                   SELECT 1 FROM ops.reep_links rl
                   WHERE rl.entity_type = 'player'
                     AND rl.target_provider = 'opta'
                     AND rl.target_key = pl.provider_key
                 )""",
            (RULE_REEP_BRIDGE,),
        ):
            out.add(okey)
    else:
        for (okey,) in conn.execute(
            """SELECT pl.provider_key
               FROM ops.provider_links pl
               WHERE pl.entity_type = 'player' AND pl.provider = 'opta'
                 AND pl.rule = %s AND pl.quarantined_at IS NULL
                 AND coalesce(pl.evidence, 0) <= 0""",
            (RULE_REEP_BRIDGE,),
        ):
            out.add(okey)
    return out


def mark_reep_player_lineup_verified(
    conn,
    opta_pid: str,
    entity_id: int,
    verified_matches: int = 1,
) -> None:
    """Explicitly mark a Stage 0 Reep Opta player link as PitchAPI-lineup verified (R2-P0-3)."""
    if _has_reep_links_table(conn):
        conn.execute(
            """UPDATE ops.reep_links
               SET lineup_verified = true, updated_at = now()
               WHERE entity_type = 'player' AND target_provider = 'opta'
                 AND target_key = %s AND entity_id = %s AND status = 'active'""",
            (opta_pid, entity_id),
        )
    conn.execute(
        """UPDATE ops.provider_links
           SET evidence = GREATEST(coalesce(evidence, 0), %s)
           WHERE entity_type = 'player' AND provider = 'opta'
             AND provider_key = %s AND entity_id = %s
             AND rule = %s AND quarantined_at IS NULL""",
        (max(1, int(verified_matches)), opta_pid, entity_id, RULE_REEP_BRIDGE),
    )


@dataclass
class _EntityGuardState:
    blocked_entity_ids: set[int]
    quarantined_keys: set[tuple[str, str]]
    conflicted_keys: set[tuple[str, str]]
    pending_review_keys: set[tuple[str, str]]
    ignored_review_keys: set[tuple[str, str]]
    reep_created_keys: set[tuple[str, str]]


def _load_entity_guard_state(conn, entity_type: str) -> _EntityGuardState:
    """Load complete key-OR-entity quarantine, conflict, and pending/ignored review sets (PN-58)."""
    blocked_eids: set[int] = set()
    q_keys: set[tuple[str, str]] = set()
    c_keys: set[tuple[str, str]] = set()
    pend_keys: set[tuple[str, str]] = set()
    ign_keys: set[tuple[str, str]] = set()

    for prov, pkey, eid in conn.execute(
        """SELECT provider::text, provider_key, entity_id
           FROM ops.provider_links
           WHERE entity_type = %s AND quarantined_at IS NOT NULL""",
        (entity_type,),
    ):
        q_keys.add((prov, pkey))
        blocked_eids.add(eid)

    if _has_reep_links_table(conn):
        for prov, pkey, eid in conn.execute(
            """SELECT target_provider::text, target_key, entity_id
               FROM ops.reep_links
               WHERE entity_type = %s AND status = 'quarantined'""",
            (entity_type,),
        ):
            q_keys.add((prov, pkey))
            blocked_eids.add(eid)

    for prov, pkey, eid in conn.execute(
        """SELECT provider::text, provider_key, entity_id
           FROM ops.provider_link_conflicts
           WHERE entity_type = %s""",
        (entity_type,),
    ):
        c_keys.add((prov, pkey))
        blocked_eids.add(eid)

    for prov, pkey, status, cands, res_eid in conn.execute(
        """SELECT provider::text, provider_key, status, candidate_entity_ids, resolved_entity_id
           FROM ops.identity_review
           WHERE entity_type = %s AND status IN ('pending', 'ignored')""",
        (entity_type,),
    ):
        if status == "pending":
            pend_keys.add((prov, pkey))
            for cid in cands or ():
                blocked_eids.add(cid)
            if res_eid is not None:
                blocked_eids.add(res_eid)
        else:
            ign_keys.add((prov, pkey))

    # Propagate key-based quarantines/conflicts/pending reviews onto the owning entity_id (key OR entity rule!)
    bad_keys = q_keys | c_keys | pend_keys
    if bad_keys:
        for prov, pkey, eid in conn.execute(
            "SELECT provider::text, provider_key, entity_id FROM core.provider_ids WHERE entity_type = %s",
            (entity_type,),
        ):
            if (prov, pkey) in bad_keys:
                blocked_eids.add(eid)

    # A rejected addition blocks this key alone. Do not propagate it to
    # other, independently accepted keys of the same owner.
    q_keys.update(load_retired_native_keys(conn, entity_type))
    return _EntityGuardState(
        blocked_entity_ids=blocked_eids,
        quarantined_keys=q_keys,
        conflicted_keys=c_keys,
        pending_review_keys=pend_keys,
        ignored_review_keys=ign_keys,
        reep_created_keys=load_reep_created_keys(conn, entity_type),
    )


# ---------------------------------------------------------------------------
# Links kept through a merge or a change of key (P1-7 / F07)
# ---------------------------------------------------------------------------

def rebind_reep_links_on_merge(
    conn,
    entity_type: str,
    loser_id: int,
    survivor_id: int,
    *,
    reason: str = "entity_merged",
) -> dict[str, int]:
    """Atomically rebind or supersede ops.reep_links (and reep_bridge ops.provider_links) on entity merge (P1-7 / F07).

    Safe to call either BEFORE or AFTER _rebind_provider_ids(), with either a psycopg Connection or Cursor:
    - Active loser rows whose target_provider does NOT conflict with survivor's active Reep link or current
      core.provider_ids key (and which are not retired is_current=false) are rebound active to survivor_id,
      preserving lineup_verified so Path B verification continues seamlessly.
    - Active loser rows that conflict on target_provider (or were demoted to is_current=false) are repointed
      to survivor_id and marked status='superseded' with status_reason=reason (preserving full audit lineage
      with zero dangling loser_id references).
    - Quarantined and already-superseded rows are repointed to survivor_id while preserving their status and reason.
    """
    if not _RE_STATUS_REASON.fullmatch(reason):
        raise ValueError(f"Invalid ops.reep_links status_reason: {reason!r}")
    stats = {"rebound": 0, "superseded": 0, "quarantined_rebound": 0, "provider_links_rebound": 0}
    if int(loser_id) == int(survivor_id):
        return stats
    if not _has_reep_links_table(conn):
        return stats

    tx_owner = conn if hasattr(conn, "transaction") else conn.connection
    with tx_owner.transaction():
        # Universal lock order: ops.provider_links BEFORE ops.reep_links (matches claim_reep_link & Reader.quarantine!)
        conn.execute(
            """SELECT provider::text, provider_key
               FROM ops.provider_links
               WHERE entity_type = %s AND entity_id = %s AND rule = %s
               ORDER BY provider::text, provider_key
               FOR UPDATE""",
            (entity_type, loser_id, RULE_REEP_BRIDGE),
        )
        pl_res = conn.execute(
            """UPDATE ops.provider_links
               SET entity_id = %s
               WHERE entity_type = %s AND entity_id = %s AND rule = %s""",
            (survivor_id, entity_type, loser_id, RULE_REEP_BRIDGE),
        )
        stats["provider_links_rebound"] = int(pl_res.rowcount or 0)

        # Lock BOTH loser & survivor rows in ONE deterministic ascending order (prevents AB-BA deadlocks!)
        locked_rows = conn.execute(
            """SELECT entity_id, target_provider::text, target_key, status, lineup_verified
               FROM ops.reep_links
               WHERE entity_type = %s AND entity_id IN (%s, %s)
               ORDER BY entity_id, target_provider::text, target_key
               FOR UPDATE""",
            (entity_type, loser_id, survivor_id),
        ).fetchall()
        loser_rows = [
            (tprov, tkey, st, lver)
            for eid, tprov, tkey, st, lver in locked_rows
            if int(eid) == int(loser_id)
        ]
        surv_active_rows = [
            (tprov, tkey)
            for eid, tprov, tkey, st, _lver in locked_rows
            if int(eid) == int(survivor_id) and st == "active"
        ]

        if loser_rows or surv_active_rows:
            surv_current_keys: dict[str, set[str]] = defaultdict(set)
            for prov, pkey in conn.execute(
                """SELECT provider::text, provider_key
                   FROM core.provider_ids
                   WHERE entity_type = %s AND entity_id = %s AND is_current""",
                (entity_type, survivor_id),
            ):
                surv_current_keys[prov].add(pkey)

            pid_state: dict[tuple[str, str], tuple[int, bool]] = {}
            tkeys_by_prov: dict[str, list[str]] = defaultdict(list)
            for tprov, tkey, _st, _lv in loser_rows:
                tkeys_by_prov[tprov].append(tkey)
            for tprov, tkey in surv_active_rows:
                tkeys_by_prov[tprov].append(tkey)
            for tprov, tkeys in tkeys_by_prov.items():
                for pk, eid, is_cur in conn.execute(
                    """SELECT provider_key, entity_id, is_current
                       FROM core.provider_ids
                       WHERE entity_type = %s AND provider = %s AND provider_key = ANY(%s)""",
                    (entity_type, tprov, sorted(set(tkeys))),
                ):
                    pid_state[(tprov, pk)] = (int(eid), bool(is_cur))

            # PN-100: Inspect survivor's active Reep rows FIRST! If survivor's own key was demoted
            # (is_current=false) or replaced by another current key (e.g. reclaim_opta / promote_opta_alias),
            # supersede the stale survivor row BEFORE evaluating loser_rows so the newly-current loser key stays active!
            surv_active_provs: set[str] = set()
            for tprov, tkey in surv_active_rows:
                ps = pid_state.get((tprov, tkey))
                demoted_or_moved = ps is not None and (not ps[1] or ps[0] != int(survivor_id))
                surv_holds_other = any(k != tkey for k in surv_current_keys.get(tprov, ()))
                if demoted_or_moved or surv_holds_other:
                    conn.execute(
                        """UPDATE ops.reep_links
                           SET status = 'superseded',
                               status_reason = %s,
                               updated_at = now()
                           WHERE entity_type = %s AND target_provider = %s AND target_key = %s
                             AND status = 'active'""",
                        (reason, entity_type, tprov, tkey),
                    )
                    stats["superseded"] += 1
                else:
                    surv_active_provs.add(tprov)

            active_by_prov: dict[str, list[tuple[str, bool]]] = defaultdict(list)
            for tprov, tkey, st, lver in loser_rows:
                if st == "active":
                    active_by_prov[tprov].append((tkey, bool(lver)))
                elif st == "quarantined":
                    conn.execute(
                        """UPDATE ops.reep_links
                           SET entity_id = %s, updated_at = now()
                           WHERE entity_type = %s AND target_provider = %s AND target_key = %s""",
                        (survivor_id, entity_type, tprov, tkey),
                    )
                    stats["quarantined_rebound"] += 1
                else:
                    # Already superseded: repoint entity_id to survivor while preserving status & status_reason
                    conn.execute(
                        """UPDATE ops.reep_links
                           SET entity_id = %s, updated_at = now()
                           WHERE entity_type = %s AND target_provider = %s AND target_key = %s""",
                        (survivor_id, entity_type, tprov, tkey),
                    )

            for tprov, items in sorted(active_by_prov.items()):
                # Deterministic preference: key current on survivor > current on loser > unrecorded > demoted/3rd-entity
                def _rank(item: tuple[str, bool]) -> tuple[int, int, str]:
                    tk, lv = item
                    ps = pid_state.get((tprov, tk))
                    if ps == (int(survivor_id), True):
                        r0 = 0
                    elif ps == (int(loser_id), True):
                        r0 = 1
                    elif ps is None:
                        r0 = 2
                    elif not ps[1]:
                        r0 = 3
                    else:
                        r0 = 4  # held by a 3rd entity
                    return (r0, 0 if lv else 1, tk)

                for tkey, _lver in sorted(items, key=_rank):
                    ps = pid_state.get((tprov, tkey))
                    demoted_or_retired = ps is not None and not ps[1]
                    held_by_other_entity = ps is not None and ps[0] not in (int(loser_id), int(survivor_id))
                    survivor_holds_other = any(k != tkey for k in surv_current_keys.get(tprov, ()))
                    if (tprov in surv_active_provs) or survivor_holds_other or demoted_or_retired or held_by_other_entity:
                        conn.execute(
                            """UPDATE ops.reep_links
                               SET entity_id = %s,
                                   status = 'superseded',
                                   status_reason = %s,
                                   updated_at = now()
                               WHERE entity_type = %s AND target_provider = %s AND target_key = %s""",
                            (survivor_id, reason, entity_type, tprov, tkey),
                        )
                        stats["superseded"] += 1
                    else:
                        conn.execute(
                            """UPDATE ops.reep_links
                               SET entity_id = %s, updated_at = now()
                               WHERE entity_type = %s AND target_provider = %s AND target_key = %s""",
                            (survivor_id, entity_type, tprov, tkey),
                        )
                        surv_active_provs.add(tprov)
                        stats["rebound"] += 1

    return stats


def rebind_reep_link_key(
    conn,
    entity_type: str,
    provider: str,
    provider_key: str,
    new_entity_id: int | None,
    *,
    is_current: bool = True,
    reason: str = "key_rebound",
) -> dict[str, int]:
    """Update ops.reep_links and ops.provider_links(rule='reep_bridge') when a single key moves/detaches/deletes (PN-100).

    Never un-quarantines 'quarantined' rows. If `new_entity_id is None` (deleted key) or `not is_current`
    (detached/demoted key), marks active rows 'superseded'. Supersedes stale retired active rows on
    `new_entity_id` first so newly-current keys are never inverted to 'superseded'.
    """
    if not _RE_STATUS_REASON.fullmatch(reason):
        raise ValueError(f"Invalid ops.reep_links status_reason: {reason!r}")
    stats = {"rebound": 0, "superseded": 0, "provider_links_rebound": 0}
    if not _has_reep_links_table(conn):
        return stats
    tx_owner = conn if hasattr(conn, "transaction") else conn.connection
    with tx_owner.transaction():
        if new_entity_id is not None:
            # Universal lock order: ops.provider_links BEFORE ops.reep_links!
            pl_r = conn.execute(
                """UPDATE ops.provider_links
                   SET entity_id = %s
                   WHERE entity_type = %s AND provider = %s AND provider_key = %s
                     AND rule = %s AND quarantined_at IS NULL""",
                (new_entity_id, entity_type, provider, provider_key, RULE_REEP_BRIDGE),
            )
            stats["provider_links_rebound"] = int(pl_r.rowcount or 0)

        row = conn.execute(
            """SELECT entity_id, status FROM ops.reep_links
               WHERE entity_type = %s AND target_provider = %s AND target_key = %s
               FOR UPDATE""",
            (entity_type, provider, provider_key),
        ).fetchone()
        if new_entity_id is None:
            if row is not None and row[1] == "active":
                conn.execute(
                    """UPDATE ops.reep_links
                       SET status = 'superseded', status_reason = %s, updated_at = now()
                       WHERE entity_type = %s AND target_provider = %s AND target_key = %s
                         AND status = 'active'""",
                    (reason, entity_type, provider, provider_key),
                )
                stats["superseded"] += 1
            return stats

        if row is not None:
            _old_eid, st = row
            if st == "active":
                has_other_active = False
                if is_current:
                    other_actives = [
                        str(r[0])
                        for r in conn.execute(
                            """SELECT target_key FROM ops.reep_links
                               WHERE entity_type = %s AND target_provider = %s AND entity_id = %s
                                 AND status = 'active' AND target_key <> %s
                               ORDER BY target_key
                               FOR UPDATE""",
                            (entity_type, provider, new_entity_id, provider_key),
                        ).fetchall()
                    ]
                    if other_actives:
                        target_is_current = bool(
                            conn.execute(
                                """SELECT EXISTS (
                                     SELECT 1 FROM core.provider_ids
                                     WHERE entity_type = %s AND provider = %s AND provider_key = %s
                                       AND entity_id = %s AND is_current
                                   )""",
                                (entity_type, provider, provider_key, new_entity_id),
                            ).fetchone()[0]
                        )
                        cur_state = {
                            str(r[0]): (int(r[1]), bool(r[2]))
                            for r in conn.execute(
                                """SELECT provider_key, entity_id, is_current
                                   FROM core.provider_ids
                                   WHERE entity_type = %s AND provider = %s AND provider_key = ANY(%s)""",
                                (entity_type, provider, other_actives),
                            ).fetchall()
                        }
                        for ok_key in other_actives:
                            ps = cur_state.get(ok_key)
                            retired_or_ghost = (
                                (ps is not None and (ps[0] != int(new_entity_id) or not ps[1]))
                                or (ps is None and target_is_current)
                            )
                            if retired_or_ghost:
                                conn.execute(
                                    """UPDATE ops.reep_links
                                       SET status = 'superseded', status_reason = %s, updated_at = now()
                                       WHERE entity_type = %s AND target_provider = %s AND target_key = %s
                                         AND status = 'active'""",
                                    (reason, entity_type, provider, ok_key),
                                )
                                stats["superseded"] += 1
                            else:
                                has_other_active = True
                if not is_current or has_other_active:
                    conn.execute(
                        """UPDATE ops.reep_links
                           SET entity_id = %s, status = 'superseded', status_reason = %s, updated_at = now()
                           WHERE entity_type = %s AND target_provider = %s AND target_key = %s""",
                        (new_entity_id, reason, entity_type, provider, provider_key),
                    )
                    stats["superseded"] += 1
                else:
                    conn.execute(
                        """UPDATE ops.reep_links
                           SET entity_id = %s, updated_at = now()
                           WHERE entity_type = %s AND target_provider = %s AND target_key = %s""",
                        (new_entity_id, entity_type, provider, provider_key),
                    )
                    stats["rebound"] += 1
            else:
                conn.execute(
                    """UPDATE ops.reep_links
                       SET entity_id = %s, updated_at = now()
                       WHERE entity_type = %s AND target_provider = %s AND target_key = %s""",
                    (new_entity_id, entity_type, provider, provider_key),
                )
    return stats
