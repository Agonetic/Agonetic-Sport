"""Recognize the same Opta clock without granting a disputed identity any new credit."""

from typing import NamedTuple

from .catalog import normalize_opta_shot_coords
from .shot_evidence import PERIODS, shot_outcome


class Clock(NamedTuple):
    team: int | None
    player: int | None
    minute: int | None
    kind: int
    code: int
    x: float | None
    y: float | None
    second: int | None
    club: str | None
    actor: str | None


def bindings(conn, clocks, *, clubs=(), lock=False):
    """Equality checks for an existing credit only. Never assign a player or club from this map."""
    keys = {"team": set(clubs), "player": set()}
    for c in clocks:
        if c.club:
            keys["team"].add(c.club)
        if c.actor:
            keys["player"].add(c.actor)
    found = {}
    for kind, requested in keys.items():
        if not requested:
            continue
        for key, entity in conn.execute(
            """SELECT p.provider_key,p.entity_id FROM core.provider_ids p
               LEFT JOIN ops.identity_baseline_keys b USING(entity_type,provider,provider_key)
               WHERE p.entity_type=%s AND p.provider='opta' AND p.is_current AND p.provider_key=ANY(%s::text[])
                 AND (b.entity_id IS NULL OR (b.is_current AND NOT b.redirected AND b.entity_id=p.entity_id))
                 AND NOT EXISTS (SELECT 1 FROM ops.identity_corrected_keys c
                     WHERE (c.entity_type,c.provider,c.provider_key)=(p.entity_type,p.provider,p.provider_key)
                     AND c.entity_id IS DISTINCT FROM p.entity_id)
                 AND NOT EXISTS (SELECT 1 FROM core.players a WHERE p.entity_type='player'
                     AND a.id=p.entity_id AND a.merged_into IS NOT NULL)
                 AND NOT EXISTS (SELECT 1 FROM core.teams t WHERE p.entity_type='team'
                     AND t.id=p.entity_id AND t.merged_into IS NOT NULL)
               ORDER BY p.provider_key""" + (" FOR SHARE OF p" if lock else ""), (kind, sorted(requested))):
            found[kind, key] = entity
    return found


def agrees(c, shot, *, previous=None):
    """Verify the action clock and location independently of any name or identity review."""
    if (c is None or c.code not in (1, 2, 3, 4) or c.kind not in (13, 14, 15, 16)
            or c.minute is None or shot.minute != c.minute or c.second is None or not 0 <= c.second < 60
            or shot.second not in (None, c.second) or shot.outcome != shot_outcome(False, c.kind)
            or shot.goal != (c.kind == 16) or c.minute < (0, 45, 90, 105)[c.code - 1]
            or (c.code == 1 and c.minute >= 90)):
        return False
    # A missing second can keep a prior decision but cannot establish a new one.
    if shot.second is None and previous != PERIODS[c.code]:
        return False
    mx, my, _, _ = normalize_opta_shot_coords(c.x, c.y, None, None)
    if None in (mx, my, shot.x, shot.y):
        return c.kind == 16 and (c.x, c.y) == (0, 0) and (shot.x, shot.y) == (None, None)
    return abs(mx - shot.x) <= 0.00011 and abs(my - shot.y) <= 0.00011


def clock_period(c, shot, links, sides, *, club=None, actor=None, previous=None):
    """The same unique action, outside a shoot-out. Do not copy its actor, second or position."""
    if not agrees(c, shot, previous=previous):
        return None
    # A clock never legitimizes a new owner. Equal external keys suffice when neither
    # side has an actor, but a key must still match each existing internal credit.
    target = PERIODS[c.code]
    if c.club and club and c.club != club:
        return None
    if c.actor and actor and c.actor != actor:
        return None
    team_key = c.club or (club if shot.team is None else None)
    team = links.get(("team", team_key)) if team_key else c.team
    if (not team or team not in sides or c.team not in (None, team) or shot.team not in (None, team)
            or (c.team is None and not c.club) or (shot.team is None and not club and previous != target)):
        return None
    person_key = c.actor or (actor if shot.player is None else None)
    if c.player is None and not c.actor:
        return None
    if shot.player is None and not actor and previous != target:
        return None
    people = {pid for pid in (c.player, shot.player) if pid is not None}
    if len(people) > 1 or (people and person_key and links.get(("player", person_key)) not in people):
        return None
    return target
