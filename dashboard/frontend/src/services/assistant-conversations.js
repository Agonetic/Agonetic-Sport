/**
 * The past conversations with the assistant, as the account keeps them (backend/account/src/conversation-store.mjs):
 * under the day, then the week, then the month they were last used, in the reader's own time and language.
 * Tests: tests/assistant-conversations.test.mjs.
 */
/** The reader's day, counted in days; its week, from Monday (1 January 1970 was a Thursday). */
const dayOf = (date) =>
  Math.round(
    Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / 864e5,
  );
const weekOf = (day) => Math.floor((day + 3) / 7);

/** [{ name, items }] of a list the last one used first: today, yesterday, this week, last week, then by month. */
export function groupsOf(conversations, now, locale) {
  const near = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });
  const far = new Intl.DateTimeFormat(locale, {
    month: "long",
    year: "numeric",
  });
  const today = dayOf(now);
  const groups = [];
  for (const item of conversations) {
    const date = new Date(item.updatedAt);
    // A clock behind the server's: nothing is later than today.
    const day = Math.min(dayOf(date), today);
    const weeks = weekOf(today) - weekOf(day);
    const name =
      today - day < 2
        ? near.format(day - today, "day")
        : weeks < 2
          ? near.format(-weeks, "week")
          : far.format(date);
    if (groups.at(-1)?.name !== name) groups.push({ name, items: [] });
    groups.at(-1).items.push(item);
  }
  return groups;
}

/** The list once a conversation was used: first, under the question that began it. */
export const usedNow = (conversations, id, question, now = new Date()) => [
  {
    id,
    title: conversations.find((one) => one.id === id)?.title ?? question,
    updatedAt: now.toISOString(),
  },
  ...conversations.filter((one) => one.id !== id),
];

/** What an alert has to say (backend/account/src/alert-store.mjs): the day and the names it found last. */
export const newsOf = ({ last, isPaused }, { quiet, paused }, locale) =>
  isPaused
    ? paused
    : last
      ? `${new Intl.DateTimeFormat(locale, { day: "numeric", month: "short" }).format(new Date(last.at))} · ${last.names.join(", ")}`
      : quiet;
