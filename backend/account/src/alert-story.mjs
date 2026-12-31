/**
 * What an alert's e-mail shows of the player it opens on: his photo, his club's crest, his ten last matches, and for a player
 * on the rise what changed in his play: his last five graded matches in the competition against the five before, the same ten
 * as his grade. Counted, never explained: what moved is not why he plays better. No model.
 * Failure modes: FAILURE_MODES.md, section 22.
 */
import { actorSeason } from "../../assistant/src/tools/population.mjs";
import { pictureFile } from "../../../dashboard/shared/alert-poster.js";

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
];

/** `appearances`: his matches of the season (actorSeason). `league`: the competition's id. The largest changes first; none when the ten matches are not there. */
export function changesOf(appearances, league) {
  const graded = appearances.filter((row) => row.leagueId === league && row.minutes >= MINUTES_MIN && Number.isFinite(row.grade)).sort((a, b) => (a.date < b.date ? -1 : 1)).slice(-2 * HALF);
  if (graded.length < 2 * HALF) return [];
  const before = graded.slice(0, HALF), last = graded.slice(HALF);
  return CHANGES.map((change) => change(before, last)).filter(Boolean).sort((a, b) => b.weight - a.weight).slice(0, CHANGES_MAX).map(({ weight: _, ...change }) => change);
}

/** The find an e-mail opens on: of the first alert, whoever gained the most, else the first. */
export function leadOf(finds) {
  const first = finds.filter(({ alertId }) => alertId === finds[0].alertId);
  const gain = ({ detail }) => (Number.isFinite(detail.before) ? detail.last - detail.before : 0);
  return first.reduce((best, one) => (gain(one) > gain(best) ? one : best));
}

/** The ten columns, 0 to 100: the grades, or the minutes out of 90. Null without ten. */
function barsOf({ kind, detail: { lastTen } }) {
  if (!Array.isArray(lastTen) || lastTen.length !== 2 * HALF || !lastTen.every(Number.isFinite)) return null;
  return lastTen.map((value) => Math.min(100, Math.max(0, Math.round(kind === "starter" ? (value / 90) * 100 : value))));
}

/**
 * What the e-mail shows of a find beside its figures: { photo, crest, bars, lit, changes }, the pictures as file names. A read
 * that fails takes away what it would have said, never the e-mail.
 */
export async function storyOf(find, read) {
  const { kind, mark, detail } = find;
  const bars = barsOf(find);
  const story = { photo: pictureFile(detail.photo), crest: pictureFile(detail.crest), bars, lit: bars ? (kind === "player" ? 1 : HALF) : 0, changes: [] };
  if (kind === "player") return story;
  try {
    const data = await actorSeason(read, "player", { player: detail.id, season: mark.slice(mark.indexOf(":") + 1), detail: "full" });
    const own = data.appearances.toSorted((a, b) => (a.date < b.date ? 1 : -1));
    const teams = data.matches.flatMap(({ home, away }) => [home, away]);
    const club = detail.club ?? own.find(({ team }) => team === detail.team)?.teamId;
    story.crest = pictureFile(teams.find(({ id, imageUrl }) => id === club && imageUrl)?.imageUrl);
    story.photo ??= pictureFile(own.find(({ imageUrl }) => imageUrl)?.imageUrl);
    if (kind === "rise") story.changes = changesOf(data.appearances, detail.league);
  } catch {
    // Refused, late, or a list that changed while it was read: the hour's e-mails do not wait for it.
  }
  return story;
}
