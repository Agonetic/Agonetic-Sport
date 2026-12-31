// The same dismissal may have two event rows. Pair each second yellow once,
// preferring an exact clock and player before using less precise evidence.
// Keep the original rows for callers that also need goals and substitutions.
export function withoutCompanionReds(events) {
  const dismissal = [];
  const red = [];
  for (const [index, e] of events.entries()) {
    const kind = e?.event_type?.toLowerCase();
    if (kind !== "secondyellow" && kind !== "redcard") continue;
    const row = {
      index,
      player: e.player?.id,
      team: e.team_id,
      cancelled: !!e.cancelled,
      clock: [e.period, e.minute, e.minute_added ?? 0].join(":"),
      timed: e.minute != null,
    };
    (kind === "secondyellow" ? dismissal : red).push(row);
  }
  if (!dismissal.length || !red.length) return events;
  const result = events.slice();
  const drop = new Set();
  const match = (same) => {
    for (const e of red) {
      if (drop.has(e.index)) continue;
      const i = dismissal.findIndex(
        (other) => other.cancelled === e.cancelled && same(e, other),
      );
      if (i !== -1) {
        const [second] = dismissal.splice(i, 1);
        if (!second.player && e.player)
          result[second.index] = {
            ...events[second.index],
            player: events[e.index].player,
          };
        drop.add(e.index);
      }
    }
  };
  const samePlayer = (a, b) =>
    a.player &&
    a.player === b.player &&
    (!a.team || !b.team || a.team === b.team);
  match((a, b) => samePlayer(a, b) && a.clock === b.clock);
  match(samePlayer);
  // Without both names, the team and clock must identify just one pair.
  const possible = (a, b) =>
    (!a.player || !b.player) &&
    a.timed &&
    a.team &&
    a.team === b.team &&
    a.clock === b.clock &&
    a.cancelled === b.cancelled;
  match(
    (a, b) =>
      possible(a, b) &&
      !dismissal.some((other) => other !== b && possible(a, other)) &&
      !red.some(
        (other) => other !== a && !drop.has(other.index) && possible(other, b),
      ),
  );
  return result.filter((_, i) => !drop.has(i));
}

export function summarizeDiscipline(id, results) {
  const totals = { yellow: 0, directRed: 0, secondYellow: 0 };
  for (const result of results) {
    if (!Array.isArray(result?.events)) continue;
    const seen = new Set();
    const events = result.events.filter((event) => {
      if (!event.id) return true;
      if (seen.has(event.id)) return false;
      seen.add(event.id);
      return true;
    });
    for (const event of withoutCompanionReds(events)) {
      if (event.player?.id !== id) continue;
      const kind = String(event.event_type || "").toLowerCase();
      if (kind === "yellowcard") totals.yellow++;
      if (kind === "secondyellow") totals.secondYellow++;
      if (kind === "redcard") totals.directRed++;
    }
  }
  return {
    ...totals,
    covered: results.filter((r) => Array.isArray(r?.events)).length,
    total: results.length,
  };
}
