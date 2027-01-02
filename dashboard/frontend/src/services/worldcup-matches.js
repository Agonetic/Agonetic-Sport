/**
 * An archived World Cup match's details (GET /api/worldcup/matches…, the Fjelstul World Cup Database; mock-up
 * validated 18 Nov 2026): the reads, a tie's link to its page, and what the page derives from the events.
 */
import { optionalData } from "./resource-cache.js";
import { useResource, json } from "./resources.js";
import { attachNativeMatches } from "./knockout-bracket.js";
import { sameNationalTeam } from "./national-flags.js";

export const WORLD_CUP_MATCH_KEY = /^M-\d{4}-\d{2,3}$/;

export function useWorldCupMatch(key) {
  return useResource(
    `worldcup-match:${key}`,
    ({ signal } = {}) =>
      json(`/api/worldcup/matches/${encodeURIComponent(key)}`, { signal }).then(
        (body) => body?.data ?? null,
      ),
    WORLD_CUP_MATCH_KEY.test(key || ""),
  );
}

/** The edition's matches with a page; none when the edition has none or the read fails (the bracket stays as it is). */
export function useWorldCupIndex(edition, enabled = true) {
  return useResource(
    `worldcup-index:${edition}`,
    ({ signal } = {}) =>
      json(`/api/worldcup/matches?${new URLSearchParams({ edition })}`, {
        signal,
      })
        .then((body) => body?.data?.matches ?? [])
        .catch((error) => optionalData(error, [])),
    enabled && /^\d{4}$/.test(String(edition || "")),
  );
}

/** An archived edition's matches, each with its page's key when the index holds the match of that day and teams. */
export function withWorldCupKeys(matches, index) {
  const pages = (index || []).map((m) => ({
    id: m.key,
    date: m.date,
    home: { name: m.home },
    away: { name: m.away },
  }));
  const attached = attachNativeMatches(matches, pages, sameNationalTeam, {
    exactDay: true,
  });
  return attached.map((row, i) => {
    const existing = matches?.[i]?.id;
    return existing && /^m_/.test(String(existing))
      ? { ...row, id: existing }
      : row;
  });
}

export const minuteLabel = (event) =>
  `${event.minute}${event.stoppage ? "+" + event.stoppage : ""}’`;

const SWAP = new Set(["off", "on"]);

/**
 * The match's thread: one line per event, a team's single change of one minute (one off, one on) as one line
 * « change » (`name` came on, `off` went off), and the half-time line before the first event after the 45th minute.
 */
export function matchThread(events) {
  const groups = new Map(),
    swaps = [];
  (events || []).forEach(({ kind, side, minute, stoppage }, index) => {
    if (!SWAP.has(kind)) return;
    const key = JSON.stringify({ side, minute, stoppage });
    if (!groups.has(key)) groups.set(key, []);
    const indices = groups.get(key);
    indices.push(index);
    swaps[index] = indices;
  });

  const lines = [];
  let half = false;
  (events || []).forEach((event, index) => {
    if (!half && event.minute > 45) {
      half = true;
      lines.push({ half: true });
    }
    const group = swaps[index];
    const { side, kind, name, person } = event;
    const line = { minute: minuteLabel(event), side, kind, name, person };
    if (group?.length === 2) {
      const [first, second] = group;
      const a = events[first],
        b = events[second];
      if (a.kind !== b.kind) {
        if (index === second) return;
        const [on, off] = kind === "on" ? [a, b] : [b, a];
        line.kind = "change";
        line.name = on.name;
        line.person = on.person;
        line.off = off.name;
      }
    }
    lines.push(line);
  });
  return lines;
}

/** A player's marks in the line-up: his goals, cards and minute off or on, in time. */
export function playerMarks(events, person) {
  return (events || [])
    .filter((e) => e.person === person)
    .map((e) => ({ kind: e.kind, minute: minuteLabel(e) }));
}

const STAGES = {
  final: "Finale",
  "third-place match": "Match pour la 3e place",
  "semi-finals": "Demi-finale",
  "semi-final": "Demi-finale",
  "quarter-finals": "Quart de finale",
  "quarter-final": "Quart de finale",
  "round of 16": "Huitième de finale",
  "group stage": "Phase de groupes",
  "second group stage": "Second tour",
  "final round": "Poule finale",
};

/** The stage in French, with its group when it has one. */
export function stageLabel(stage, group) {
  const name = STAGES[stage] || stage;
  return group && STAGES[stage] && stage !== "final round"
    ? `${name} · ${String(group).replace(/^Group\s+/i, "Groupe ")}`
    : name;
}
