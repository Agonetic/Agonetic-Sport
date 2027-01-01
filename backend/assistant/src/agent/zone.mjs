/**
 * The reader's own clock. The tools give a kick-off in UTC (`date`, `heure_utc`), and a model that converts one itself
 * gets some wrong: it is given the hour as the reader lives it. FAILURE_MODES.md, H6.
 */
const partsOf = (zone) => new Intl.DateTimeFormat("en-CA", { timeZone: zone, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });

/** The time zone a page names (« Europe/Paris »), or null: none, or one that does not exist. */
export function zoneOf(name) {
  if (typeof name !== "string" || !/^[A-Za-z0-9_+:/-]{1,64}$/.test(name)) return null;
  try {
    return partsOf(name).resolvedOptions().timeZone;
  } catch {
    return null;
  }
}

/** { day, hour } of an instant in a zone. */
export function clockIn(zone, instant) {
  const at = Object.fromEntries(partsOf(zone).formatToParts(instant).map(({ type, value }) => [type, value]));
  return { day: `${at.year}-${at.month}-${at.day}`, hour: `${at.hour}:${at.minute}` };
}

/** A tool's result with its hours in the reader's zone. `date` stays the match's own, by which the tools find it: another day there is said with the hour. */
export function inZone(value, zone) {
  if (Array.isArray(value)) return value.map((one) => inZone(one, zone));
  if (value === null || typeof value !== "object") return value;
  return Object.fromEntries(
    Object.entries(value).map(([key, inner]) => {
      const instant = key === "heure_utc" ? Date.parse(`${value.date}T${inner}Z`) : NaN;
      if (Number.isNaN(instant)) return [key, inZone(inner, zone)];
      const { day, hour } = clockIn(zone, instant);
      return ["heure", day === value.date ? hour : `${hour} le ${day}`];
    }),
  );
}
