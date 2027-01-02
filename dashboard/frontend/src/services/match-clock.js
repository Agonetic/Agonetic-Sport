/* The half of an event and the order of a match (docs/FAILURE_MODES_SITE_HALVES.md). The first half's clock runs on past
 * 45 and the second half's starts again at 45: only the period tells them apart from 45 to 60. */

// The final page, the live feed and the fantasy calendar stop at the same statuses.
export const TERMINAL_STATUSES = Object.freeze([
  "finished",
  "abandoned",
  "postponed",
  "canceled",
  "awarded",
]);

// By period, in either spelling (FirstHalf, first_half).
const RANK = {
  firsthalf: 1,
  secondhalf: 2,
  extratime: 3,
  extrafirsthalf: 3,
  extrasecondhalf: 4,
  penalties: 5,
  penaltyshootout: 5,
};
const PLACES = ["first", "second", "extra", "extra", "penalties"];
export const periodKey = (period) =>
  String(period).replace(/_/g, "").toLowerCase();
const addedOf = (e) => e.minuteAdded ?? e.minute_added ?? 0;
// Before 60, only the first half has added time.
const isAdded = (e) => e.minute <= 60 && addedOf(e) > 0;

// Minute-only feeds normally list changes at the break at 46 (PN-134).
// Use this for display order only. It doesn't establish a half for totals.
export const restartChange = (e) =>
  e.minute === 46 &&
  !e.period &&
  !e.firstHalf &&
  !isAdded(e) &&
  (e.kind === "sub" ||
    e.kind === "change" ||
    (e.event_type ?? e.type) === "substitution");

// Without a period, the likeliest half for the minute.
export function periodRank(e) {
  const key = periodKey(e.period);
  if (key === "extratime" && e.minute >= 120) return 4;
  if (RANK[key]) return RANK[key];
  if (!Number.isFinite(e.minute)) return undefined;
  if (restartChange(e)) return 2;
  if (e.minute <= 46 || isAdded(e)) return 1;
  return e.minute <= 90 ? 2 : 3;
}

/** Where an event stands in its match: "first", "second", "extra" or "penalties". A place, never a claim: halfOf says what is known. */
export const placeOf = (e) => PLACES[periodRank(e) - 1];

/** "first", "second" or "other", from the period, else from a minute that proves it; null when neither says. */
export function halfOf(e) {
  const place = placeOf(e);
  if (!RANK[periodKey(e.period)]) {
    // From 45 to 60, either half; past 90, stoppage or extra time.
    if (!place || e.minute > 90) return null;
    if (e.minute >= 45 && e.minute <= 60 && !isAdded(e)) return null;
  }
  return place === "first" || place === "second" ? place : "other";
}

/** A half stops at its end on the whole-match axis. The restart is the 45 mark even when labelled 46′. */
export const clockOf = (e) =>
  restartChange(e)
    ? 45
    : Math.min(
        e.minute,
        periodKey(e.period) === "extrafirsthalf"
          ? 105
          : ({ first: 45, second: 90, extra: 120 }[placeOf(e)] ?? Infinity),
      );

function orderInPeriod(e) {
  // The incoming player can already score at 45 or 46 on the new clock.
  if (restartChange(e)) return [45, -1];
  // With no split between extra halves, 107 could mean 105+2 or
  // the second minute after the break. Preserve feed order in this range.
  if (periodKey(e.period) === "extratime" && e.minute >= 105 && e.minute < 120)
    return [105, 0];
  const minute = clockOf(e);
  return [minute, addedOf(e) || e.minute - minute];
}

/** Sorts a match's events or shots: by half, then minute, then added time; one without a minute comes last.
 * The two periods of extra time share one name and the minutes from 105: the server's order tells them apart. */
export function byClock(a, b) {
  const period =
    Number.isFinite(b.minute) - Number.isFinite(a.minute) ||
    periodRank(a) - periodRank(b);
  if (period) return period;
  const [minute, added] = orderInPeriod(a);
  const [other, extra] = orderInPeriod(b);
  return (
    minute - other || added - extra || Number(!!b.period) - Number(!!a.period)
  );
}

// On player pages an untimed action can still be placed in its known period.
export const byPeriod = (a, b) =>
  (periodRank(a) ?? Infinity) - (periodRank(b) ?? Infinity) || byClock(a, b);

/** The minute as readers write it: its number, or "45+7" for 52 of the first half; null without one. */
export function minuteOf(e) {
  const { minute } = e,
    key = periodKey(e.period);
  if (!Number.isFinite(minute)) return null;
  if (RANK[key] === 5) return minute;
  const end =
    key === "extrafirsthalf"
      ? 105
      : ({ first: 45, second: 90, other: 120 }[halfOf(e)] ?? Infinity);
  const over = addedOf(e) || minute - end;
  return over > 0 ? `${Math.min(minute, end)}+${over}` : minute;
}
