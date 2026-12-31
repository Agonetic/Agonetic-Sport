/**
 * The e-mail of what an account's alerts found: one for all of them, the names first (texts: alert-texts.mjs). The players'
 * pages are the public site's; the alerts are deleted in « Mon compte ».
 */
import { button, footLines, heading, links, mailPage, paragraph, people } from "../../../dashboard/shared/mail-page.js";
import { ALERT_MAILS } from "./alert-texts.mjs";
import { LOCALES } from "./mails.mjs";

/**
 * Where the reader sees and deletes them: « Mon compte », open where Agon is not (Russia), so that nobody receives e-mails
 * without a way to end them. The beta's until Agon opens to the public (backend/assistant/DEPLOYMENT.md).
 */
export const ALERTS_PAGE = "https://beta.agonetic.com/compte#assistants";
/** The names in the subject, and the lines of one alert: past them, how many more. */
const NAMES_MAX = 3;
const LINES_MAX = 15;

const fill = (text, values) => text.replace(/\{(\w+)\}/g, (_, name) => values[name]);
const joined = (parts) => parts.filter(Boolean).join(" · ");

/** One line, as `people` draws it. */
function lineOf({ kind, detail: d }, { copy, locale, site }) {
  const number = (value, digits = 0) => new Intl.NumberFormat(locale, { minimumFractionDigits: digits, maximumFractionDigits: 1 }).format(value);
  if (kind === "player") {
    const day = new Intl.DateTimeFormat(locale, { day: "numeric", month: "long", timeZone: "UTC" }).format(new Date(d.date));
    const facts = ["minutes", "goals", "assists"].map((key, i) => (Number.isFinite(d[key]) && (key === "minutes" || d[key] > 0) ? fill(copy.facts[i], { [key]: number(d[key]) }) : null));
    return { name: d.score, url: `${site}/matchs/?id=${d.match}`, about: joined([day, ...facts]), value: Number.isFinite(d.grade) ? number(d.grade, 1) : "" };
  }
  const age = Number.isFinite(d.age) ? fill(copy.age, { age: new Intl.NumberFormat(locale, { style: "unit", unit: "year", unitDisplay: "long" }).format(d.age) }) : null;
  const digits = kind === "rise" ? 1 : 0;
  return {
    name: d.name,
    url: `${site}/joueurs/?id=${d.id}`,
    about: joined([age, d.team]),
    value: number(kind === "stat" ? d.value : d.last, digits),
    below: kind === "stat" || !Number.isFinite(d.before) ? "" : fill(copy.before, { value: number(d.before, digits) }),
  };
}

/** `finds`: the store's owedAlerts, in the order of the alerts: { subject, text, html }. */
export function writeAlertMail({ lang, finds }, { site, contact }) {
  const copy = ALERT_MAILS[lang], locale = LOCALES[lang] ?? lang;
  const alerts = [...Map.groupBy(finds, ({ alertId }) => alertId).values()];
  const names = [...new Set(finds.map(({ detail }) => detail.name))];
  const more = names.length - NAMES_MAX;
  const subject = fill(copy.subject, { names: names.slice(0, NAMES_MAX).join(", ") + (more > 0 ? ` +${more}` : "") });
  const isOne = alerts.length === 1;
  const title = isOne ? finds[0].title : copy.several;
  const parts = alerts.map((list) => {
    const [{ title: name, kind, stat }] = list;
    const rest = list.length - LINES_MAX;
    const lines = list.slice(0, LINES_MAX).map((one) => lineOf(one, { copy, locale, site }));
    // A match whose grade never came has no figure to explain.
    const note = lines.some(({ value }) => value) ? fill(copy[kind], { stat: copy.stats[stat] }) : "";
    return { name, lines, notes: [rest > 0 ? `+${rest}` : "", note].filter(Boolean) };
  });
  // A single line: its page is the thing to open. Several: each name is its own link.
  const only = finds.length === 1 ? [finds[0].kind === "player" ? copy.match : copy.page, parts[0].lines[0].url] : null;
  const why = isOne ? copy.why : copy.whyAll;
  return {
    subject,
    text: [
      title,
      ...parts.flatMap(({ name, lines, notes }) => [...(isOne ? [] : [name]), ...lines.map((l) => [joined([l.name, l.about]), joined([l.value, l.below]), l.url].filter(Boolean).join("\n")), ...notes]),
      why,
      `${copy.manage} : ${ALERTS_PAGE}`,
      footLines(lang, contact).join("\n"),
    ].join("\n\n"),
    html: mailPage({
      lang,
      subject,
      title,
      site,
      contact,
      inner:
        parts.map(({ name, lines, notes }) => (isOne ? "" : heading(name)) + people(lines) + notes.map((note) => paragraph(note, true)).join("")).join("") +
        (only ? button(...only) : "") +
        `<div style="height:${only ? 0 : 14}px;line-height:0"></div>` +
        paragraph(why, true) +
        links([[copy.manage, ALERTS_PAGE]]),
    }),
  };
}
