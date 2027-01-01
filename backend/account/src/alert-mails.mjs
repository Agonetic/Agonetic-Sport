/**
 * The e-mail of what an account's alerts found: one for all of them, the names first (texts: alert-texts.mjs). The players'
 * pages are the public site's; the alerts are deleted in « Mon compte ».
 */
import { crestPath, posterKind, posterPath, POSTER_ROWS } from "../../../dashboard/shared/alert-poster.js";
import { footLines, heading, note, people } from "../../../dashboard/shared/mail-page.js";
import { posterPage } from "../../../dashboard/shared/mail-poster.js";
import { leadOf } from "./alert-story.mjs";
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

/** The opening player and the lines that follow, excluding anyone represented only by a count. */
export function shownInMail(finds, lead) {
  const others = Map.groupBy(finds.filter((one) => one !== lead), (one) => one.alertId);
  return [lead, ...[...others.values()].flatMap((list) => list.slice(0, LINES_MAX))];
}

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

/** What the poster says of the find it opens on, beside its picture. */
function openingOf(find, { changes = [], bars, colour, isDrawn }, { copy, locale, line }) {
  const { kind, stat, detail: d } = find;
  const past = (value, text) => ({ value, text, isPast: true }), now = (value, text) => ({ value, text, colour });
  const number = (value) => new Intl.NumberFormat(locale, { minimumFractionDigits: kind === "rise" ? 1 : 0, maximumFractionDigits: 1 }).format(value);
  const figures = copy.halves[kind] && Number.isFinite(d.before)
    ? [past(number(d.before), copy.halves[kind][0]), now(line.value, copy.halves[kind][1])]
    : line.value ? [now(line.value, fill(copy[kind], { stat: copy.stats[stat] }))] : [];
  const [change] = changes;
  const amount = (value) => new Intl.NumberFormat(locale, change.unit === "percent" ? { style: "percent" } : {}).format(change.unit === "percent" ? value / 100 : value);
  return {
    about: line.about,
    figures,
    sentence: kind === "player" ? d.score : change ? fill(copy.changes[change.key], { name: d.name, last: amount(change.last), before: amount(change.before) }) : null,
    note: isDrawn && bars ? copy.columns[kind] : null,
  };
}

/**
 * `finds`: the store's owedAlerts, in the order of the alerts; `story`: storyOf(leadOf(finds)), with `colour` and `isDrawn` once
 * the site has drawn its picture (alert-run.mjs). The e-mail opens on one find, the others are under it: { subject, text, html }.
 */
export function writeAlertMail({ lang, finds, story = {} }, { site, contact }) {
  const copy = ALERT_MAILS[lang], locale = LOCALES[lang] ?? lang;
  const lead = leadOf(finds);
  const alerts = [...Map.groupBy(finds, ({ alertId }) => alertId).values()];
  const names = [...new Set([lead, ...finds].map(({ detail }) => detail.name))];
  const more = names.length - NAMES_MAX;
  const subject = fill(copy.subject, { names: names.slice(0, NAMES_MAX).join(", ") + (more > 0 ? ` +${more}` : "") });
  const first = lineOf(lead, { copy, locale, site });
  const opening = openingOf(lead, story, { copy, locale, line: first });
  const action = [lead.kind === "player" ? copy.match : copy.page, first.url];
  const parts = alerts.flatMap((list) => {
    const others = list.filter((one) => one !== lead), rest = others.length - LINES_MAX;
    if (!others.length) return [];
    const [{ title, kind, stat }] = list;
    const lines = others.slice(0, LINES_MAX).map((one) => lineOf(one, { copy, locale, site }));
    // Under its own alert, the opening has said what the figures are. A match whose grade never came has none to explain.
    const meaning = !list.includes(lead) && lines.some(({ value }) => value) ? fill(copy[kind], { stat: copy.stats[stat] }) : "";
    return { name: list.includes(lead) ? copy.also : title, lines, notes: [rest > 0 ? `+${rest}` : "", meaning].filter(Boolean) };
  });
  const why = alerts.length === 1 ? copy.why : copy.whyAll;
  return {
    subject,
    text: [
      lead.title,
      [lead.detail.name, opening.about, first.url].filter(Boolean).join("\n"),
      ...opening.figures.map(({ value, text }) => `${value} · ${text}`),
      ...[opening.sentence].filter(Boolean),
      ...parts.flatMap(({ name, lines, notes }) => [name, ...lines.map((l) => [joined([l.name, l.about]), joined([l.value, l.below]), l.url].filter(Boolean).join("\n")), ...notes]),
      why,
      `${copy.manage} : ${ALERTS_PAGE}`,
      footLines(lang, contact).join("\n"),
    ].join("\n\n"),
    html: posterPage({
      lang,
      subject,
      label: copy.label,
      title: lead.title,
      name: lead.detail.name,
      ...opening,
      crest: story.isDrawn && story.crest ? site + crestPath(story.crest) : null,
      picture: story.isDrawn ? { src: site + posterPath(story), height: POSTER_ROWS[posterKind(story)] * 6 } : null,
      action,
      more: parts.map(({ name, lines, notes }) => heading(name) + people(lines) + notes.map(note).join("")).join(""),
      why,
      manage: [copy.manage, ALERTS_PAGE],
      site,
      contact,
    }),
  };
}
