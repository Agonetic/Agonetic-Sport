import { normalizeText } from "../model.js";

export function isFinished(match) {
  return (
    match.status === "finished" || (!match.status && match.finished === true)
  );
}

/** Match history also accepts already converted image URLs in raw fixtures. */
export function fixtureSides(match, acceptAliases = false) {
  const side = (team, score) => ({
    ...team,
    imageUrl: acceptAliases
      ? team?.image_url || team?.imageUrl
      : team?.image_url,
    score,
  });
  return {
    home: side(match.home_team, match.score_home),
    away: side(match.away_team, match.score_away),
  };
}

export const FIXTURE_TIME_ZONE = "Europe/Paris";
const dayFormatters = new Map();
/** The day of an instant in a time zone, « 2026-12-25 ». */
export function zonedDay(value, timeZone) {
  let zone = dayFormatters.get(timeZone);
  if (!zone) {
    const formatter = new Intl.DateTimeFormat("en-CA", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    });
    zone = { formatter, days: new Map() };
    dayFormatters.set(timeZone, zone);
  }
  // Games often share a kickoff. Key by the exact instant so local
  // midnight and clock changes still follow the formatter for this zone.
  const { formatter, days } = zone;
  const instant = new Date(value).getTime();
  if (days.has(instant)) return days.get(instant);
  const parts = Object.fromEntries(
    formatter.formatToParts(instant).map((p) => [p.type, p.value]),
  );
  const day = `${parts.year}-${parts.month}-${parts.day}`;
  if (days.size >= 128) days.clear();
  days.set(instant, day);
  return day;
}
export const parisDay = (value) => zonedDay(value, FIXTURE_TIME_ZONE);
/** Still to come in the base after two whole Paris days: nobody gave its result (« Sans résultat »). */
export function withoutResult(match, now = Date.now()) {
  if (
    match?.status !== "not_started" &&
    (match?.status || match?.finished !== false)
  )
    return false;
  const { day } = fixtureTime(match);
  return validDay(day) && day < shiftDay(parisDay(now), -2);
}
export function validDay(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value))
    return false;
  const parsed = Date.parse(`${value}T12:00:00Z`);
  return (
    Number.isFinite(parsed) &&
    new Date(parsed).toISOString().slice(0, 10) === value
  );
}
export function shiftDay(day, count) {
  const value = new Date(`${day}T12:00:00Z`);
  value.setUTCDate(value.getUTCDate() + count);
  return value.toISOString().slice(0, 10);
}
export function fixtureWeek(day) {
  const weekday = new Date(`${day}T12:00:00Z`).getUTCDay();
  const start = shiftDay(day, -((weekday + 6) % 7));
  return { start, end: shiftDay(start, 6) };
}
export function fixtureKickoff(source) {
  // A timestamp without an offset is ambiguous; retain only its known date.
  const parsed =
    typeof source === "string" &&
    validDay(source.slice(0, 10)) &&
    /T.*(?:Z|[+-]\d{2}:\d{2})$/i.test(source)
      ? Date.parse(source)
      : NaN;
  return Number.isFinite(parsed) ? parsed : null;
}

const sourceTime = (match) => match?.time_utc || match?.timeUtc;
export const competitionKickoff = (match) => fixtureKickoff(sourceTime(match));

/** The recorded day, without interpreting a missing offset as the visitor's time zone. */
export function fixtureDay(match) {
  if (validDay(match.date)) return match.date;
  const source = sourceTime(match);
  const day = typeof source === "string" && source.slice(0, 10);
  return validDay(day) ? day : null;
}

// Kickoff and Paris day depend only on the fixture: parsed once, not on every
// clock tick, week change or search.
const fixtureTimes = new WeakMap();
function fixtureTime(fixture) {
  let time = fixtureTimes.get(fixture);
  if (!time) {
    const kickoff = competitionKickoff(fixture);
    const day = kickoff !== null ? parisDay(kickoff) : fixtureDay(fixture);
    time = { kickoff, day };
    fixtureTimes.set(fixture, time);
  }
  return time;
}
const fixtureTexts = new WeakMap();
function fixtureText(fixture) {
  let text = fixtureTexts.get(fixture);
  if (text === undefined) {
    text = normalizeText(
      [fixture.home_team?.name, fixture.away_team?.name, fixture.league?.name]
        .filter(Boolean)
        .join(" "),
    );
    fixtureTexts.set(fixture, text);
  }
  return text;
}
export function upcomingFixtures(
  fixtures,
  { week, now, league, query, favoriteLeagueIds = [] },
) {
  const today = parisDay(now),
    search = normalizeText(query || ""),
    seen = new Set(),
    favorites = new Set(favoriteLeagueIds);
  const result = [];
  for (const fixture of fixtures) {
    if (!fixture.id || fixture.status !== "not_started" || seen.has(fixture.id))
      continue;
    if (league && league !== "all" && fixture.league?.id !== league) continue;
    if (favorites.size && !favorites.has(fixture.league?.id)) continue;
    if (search && !fixtureText(fixture).includes(search)) continue;
    const { kickoff, day } = fixtureTime(fixture);
    if (!validDay(day) || day < today || day < week.start || day > week.end)
      continue;
    if (kickoff !== null && kickoff <= now) continue;
    seen.add(fixture.id);
    result.push({ fixture, day, kickoff });
  }
  return result.sort(
    (a, b) =>
      a.day.localeCompare(b.day) ||
      (a.kickoff ?? Infinity) - (b.kickoff ?? Infinity) ||
      a.fixture.id.localeCompare(b.fixture.id),
  );
}
