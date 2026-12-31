/**
 * What changed in the play of a player on the rise, for the e-mail that announces him: his last five graded matches in the
 * competition against the five before, the same ten as his grade. Counted, never explained: what moved is not why he plays
 * better. No model. Failure modes: FAILURE_MODES.md, section 22.
 */
const HALF = 5;
/** Under this a match has no place among the ten (backend/api/src/routes/player-form.mjs). */
const MINUTES_MIN = 20;
/** At most this many: the e-mail says what stands out, the page has the rest. */
export const CHANGES_MAX = 2;

const total = (rows, ...keys) => rows.reduce((sum, row) => sum + keys.reduce((of, key) => of + (row[key] ?? 0), 0), 0);
const isKnown = (rows, ...keys) => rows.every((row) => keys.every((key) => Number.isFinite(row[key])));
/** Per 90 minutes: two halves of ten matches are not the same minutes. */
const per90 = (sum, rows) => (sum / total(rows, "minutes")) * 90;

/** A share that grew: `least` tries on each side, or a few tries make a big one. */
const share = (key, won, tried, { least, gain }) => (before, last) => {
  if (!isKnown([...before, ...last], ...tried)) return null;
  const tries = [total(before, ...tried), total(last, ...tried)];
  if (Math.min(...tries) < least) return null;
  const [was, is] = [before, last].map((rows, i) => (total(rows, won) / tries[i]) * 100);
  return is - was >= gain ? { key, unit: "percent", before: Math.round(was), last: Math.round(is), weight: (is - was) / gain } : null;
};
/** A count that grew, also at equal minutes: `gain` more, and half as many again. */
const count = (key, fields, { gain }) => (before, last) => {
  if (!isKnown([...before, ...last], ...fields)) return null;
  const was = total(before, ...fields), is = total(last, ...fields);
  if (is - was < gain || per90(is, last) < per90(was, before) * 1.5) return null;
  return { key, unit: "count", before: was, last: is, weight: (is - was) / gain };
};

const CHANGES = [
  count("goalsAndAssists", ["goals", "assists"], { gain: 2 }),
  share("duels", "duelsWon", ["duelsWon", "duelsLost"], { least: 15, gain: 8 }),
  count("recoveries", ["interceptions", "tackles"], { gain: 5 }),
  count("chances", ["chancesCreated"], { gain: 4 }),
  count("shots", ["shots"], { gain: 5 }),
  count("dribbles", ["dribbles"], { gain: 4 }),
  share("passes", "passesAccurate", ["passesAttempted"], { least: 80, gain: 5 }),
];

/** `appearances`: his matches of the season (actorSeason). `league`: the competition's id. The largest changes first; none when the ten matches are not there. */
export function changesOf(appearances, league) {
  const graded = appearances.filter((row) => row.leagueId === league && row.minutes >= MINUTES_MIN && Number.isFinite(row.grade)).sort((a, b) => (a.date < b.date ? -1 : 1)).slice(-2 * HALF);
  if (graded.length < 2 * HALF) return [];
  const before = graded.slice(0, HALF), last = graded.slice(HALF);
  return CHANGES.map((change) => change(before, last)).filter(Boolean).sort((a, b) => b.weight - a.weight).slice(0, CHANGES_MAX).map(({ weight: _, ...change }) => change);
}
