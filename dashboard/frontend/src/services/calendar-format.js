import { LANGUAGE_META } from "../i18n/config.js";

const styles = {
  day: { day: "numeric", month: "long" },
  weekday: { weekday: "long", day: "numeric", month: "long" },
  range: { day: "numeric", month: "short", year: "numeric" },
};
const formatters = new Map();

function formatter(lang, style) {
  const locale = LANGUAGE_META[lang]?.locale || "fr-FR";
  const key = `${locale}:${style}`;
  if (!formatters.has(key)) {
    formatters.set(
      key,
      new Intl.DateTimeFormat(locale, { ...styles[style], timeZone: "UTC" }),
    );
  }
  return formatters.get(key);
}

// ICU can use different spaces on the server and in the browser.
const plainSpaces = (text) => text.replace(/[\u00a0\u2009\u202f]/g, " ");

export function calendarDayText(date, lang, weekday) {
  return plainSpaces(formatter(lang, weekday ? "weekday" : "day").format(date));
}

export function weekRangeText(start, end, lang) {
  return plainSpaces(formatter(lang, "range").formatRange(start, end));
}

// The French calendar and archive keep these labels outside the translated calendar.
export const MONTHS = [
  "janvier",
  "février",
  "mars",
  "avril",
  "mai",
  "juin",
  "juillet",
  "août",
  "septembre",
  "octobre",
  "novembre",
  "décembre",
];
