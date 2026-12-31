/**
 * What is true of an alert's rule now, read on the public API as the tools read it: used when the alert is made, to tell
 * the person who is there already, and every hour after that (alert-run.mjs). No model, no database.
 * Failure modes: FAILURE_MODES.md, section 22.
 */
import { actorSeason } from "../../assistant/src/tools/population.mjs";
import { ReadRefusal } from "../../assistant/src/tools/api.mjs";
import { isCoreStat } from "../../../dashboard/shared/core-stats.js";
import { mayPlayAhead } from "../../../dashboard/frontend/src/services/club-season.js";
import { FINDS_MAX } from "./alert-store.mjs";

/**
 * « Il explose »: the grade of his last five matches (100 is the best, 50 the ordinary player) and what it gained on the five
 * before. In Ligue 2 on 14 December 2026, 14 players of 50 on the rise passed both, a third of them under 23.
 */
export const RISE = { last: 55, gain: 5 };
/** « Il s'impose »: of the 450 minutes of his club's last five matches, and what he gained on the five before. */
export const STARTER = { last: 270, gain: 180 };
/** A match older than this is no news, even when its figures come late. */
export const NEWS_DAYS = 10;
/** The most rows the reads give at once. */
const FORM_ROWS = 50;
const TOGETHER = 6;

const DAY_MS = 86_400_000;
const LINE_OF = { Gardien: "G", "Défenseur central": "D", "Latéral / piston": "D", "Milieu défensif": "M", "Milieu central": "M", "Milieu excentré": "M", "Milieu offensif": "M", "Ailier / milieu offensif": "A", "Avant-centre": "A" };

export const ageOn = (birth, day) => Number(day.slice(0, 4)) - Number(birth.slice(0, 4)) - Number(day.slice(5) < birth.slice(5, 10));
const tenth = (value) => Math.round(value * 10) / 10;
/** The object without what is not known. */
const known = (object) => Object.fromEntries(Object.entries(object).filter(([, value]) => value !== null && value !== undefined && value !== ""));

/** `work` on each, a few at a time, in the order given. */
async function each(items, work) {
  const out = [];
  for (let i = 0; i < items.length; i += TOGETHER) out.push(...(await Promise.all(items.slice(i, i + TOGETHER).map(work))));
  return out;
}

/** The season a competition is in on `today`: the last one begun. A calendar-year league starts its next one in the site's current season. */
function seasonOfLeague({ seasons, defaultSeason }, id, today) {
  const begun = seasons.filter((season) => season.chunks?.some((chunk) => chunk.leagueId === id && chunk.meta?.startDate <= today)).map((season) => season.id);
  return begun.sort().at(-1) ?? defaultSeason;
}

/** Birth dates do not change: kept as long as the function lives, whoever asks. One not known is asked again. */
export function createBirths({ most = 20_000 } = {}) {
  const held = new Map();
  return async function birthOf(read, id) {
    if (held.has(id)) return held.get(id);
    const { data } = await read(`/api/players/${id}`).catch((error) => {
      if (error instanceof ReadRefusal && error.kind === "not_found") return { data: {} };
      throw error;
    });
    const birth = /^\d{4}-\d{2}-\d{2}/.test(data.birth_date ?? "") ? data.birth_date.slice(0, 10) : null;
    if (birth) {
      if (held.size >= most) held.clear();
      held.set(id, birth);
    }
    return birth;
  };
}

/** Optional ages on the e-mail only. Use the same small groups and cache as the rules, stopping at dispatch. */
export async function addAges(shown, { read, today, birthOf, signal }) {
  await each(shown, async ({ kind, detail }) => {
    if (signal.aborted || kind === "player" || Number.isFinite(detail.age)) return;
    const birth = await birthOf(read, detail.id).catch(() => null);
    if (!signal.aborted && birth) detail.age = ageOn(birth, today);
  });
}

/** The people of `rows` the rule asks for: { finds, undated }. Somebody of unknown age is never taken for a youngster: they are named apart. */
async function chosen(rows, rule, { read, today, birthOf, checking }) {
  const asksAge = rule.ageMin !== undefined || rule.ageMax !== undefined;
  const wanted = rows.filter(({ position }) => !rule.line || LINE_OF[position] === rule.line);
  const people = await each(wanted, async ({ mark, position: _, ...person }) => {
    const birth = asksAge || !checking ? await birthOf(read, person.id) : null;
    return { mark, detail: known({ ...person, age: birth && ageOn(birth, today) }) };
  });
  return {
    finds: people.filter(({ detail: { age } }) => !asksAge || (age !== undefined && age >= (rule.ageMin ?? 0) && age <= (rule.ageMax ?? Infinity))),
    undated: asksAge ? people.filter(({ detail }) => detail.age === undefined).map(({ detail }) => detail.name) : [],
  };
}

const markOf = (id, what) => `${id}:${what}`;

/** The two lists of the « En forme » page: his grade climbs, or his minutes do. */
async function formOf(rule, { read, catalogue, today, ...context }) {
  const all = await catalogue(read);
  const isRise = rule.kind === "rise";
  const lists = await each(rule.leagues, async ({ id }) => {
    const season = seasonOfLeague(all, id, today);
    const { data } = await read("/api/player-form", { season, leagues: id, limit: FORM_ROWS, list: isRise ? "grades" : "minutes" });
    const line = (row, before, last) => ({ mark: markOf(row.id, season), id: row.id, name: row.name, team: row.team?.name, position: row.position, before, last, photo: row.image_url, club: row.team?.id, league: id, lastTen: isRise ? row.grades : row.minutes });
    return isRise
      ? // Back from an injury, he finds his level again: no surprise.
        (data.up ?? []).filter((row) => row.grade_last >= RISE.last && row.delta >= RISE.gain && !row.injury_return).map((row) => line(row, row.grade_before, row.grade_last))
      : (data.minutes ?? []).filter((row) => row.minutes_last >= STARTER.last && row.delta >= STARTER.gain).map((row) => line(row, row.minutes_before, row.minutes_last));
  });
  return chosen([...new Map(lists.flat().map((row) => [row.id, row])).values()], rule, { read, today, ...context });
}

/** A new rule must fit on one page. An existing one may grow: follow the descending ranking until it falls below
 * the threshold, on the same publication throughout. Never announce part of a changed or truncated ranking. */
async function ranking(read, query, rule, checking) {
  const rows = [], seen = new Set();
  let total, generation;
  for (let page = 1; ; page++) {
    const { data: { players }, pagination: p } = await read("/api/read/players", { ...query, page, limit: FINDS_MAX, generation });
    if (page === 1) {
      total = p?.total;
      generation = p?.generation;
    }
    if (checking && (p || page > 1)) {
      if (!Number.isSafeInteger(total) || total < 0 || p?.total !== total || p.page !== page || p.limit !== FINDS_MAX ||
          p.generation !== generation || players.length !== Math.min(FINDS_MAX, total - rows.length)) throw new ReadRefusal("changed");
    }
    for (const row of players) {
      if (!row.id || seen.has(row.id)) throw new ReadRefusal("changed");
      seen.add(row.id);
      if (row[rule.stat] >= rule.min) rows.push(row);
    }
    if (!checking || players.length < FINDS_MAX || rows.length < page * FINDS_MAX || rows.length === total) break;
    if (!generation) throw new ReadRefusal("changed");
  }
  return rows;
}

/** The players whose figure of the season is at `min` or more, over the competitions asked for together. */
async function statOf(rule, { read, catalogue, today, ...context }) {
  const all = await catalogue(read);
  const seasons = rule.leagues ? Map.groupBy(rule.leagues, ({ id }) => seasonOfLeague(all, id, today)) : new Map([[all.defaultSeason, null]]);
  const lists = await each([...seasons], async ([season, leagues]) => {
    const rows = await ranking(read, {
      season,
      leagues: leagues ? leagues.map(({ id }) => id).sort().join(",") : "all",
      basis: "total",
      sort: rule.stat,
      direction: "desc",
      pos: rule.line,
      ...(["goals", "assists", "grade"].includes(rule.stat) ? { ranking: rule.stat } : { measured: 1 }),
      minTotalMinutes: rule.minutes,
      depth: isCoreStat(rule.stat) || rule.stat === "grade" ? null : "full",
    }, rule, context.checking);
    return rows.map((row) => ({ mark: markOf(row.id, season), id: row.id, name: row.name, team: row.team?.split(" · ")[0], position: row.position, value: tenth(row[rule.stat]) }));
  });
  // The read has filtered the line already, by the season's matches.
  const { line: _, ...rest } = rule;
  return { ...(await chosen(lists.flat(), rest, { read, today, ...context })), isWhole: context.checking || lists.every((rows) => rows.length < FINDS_MAX) };
}

/** One player's finished matches of the last days that the rule asks for, once their figures are there. */
async function matchesOf({ player, on }, { read, catalogue, today }) {
  const all = await catalogue(read);
  const seasonData = (season) =>
    actorSeason(read, "player", { player: player.id, season, detail: "full" }).catch((error) => {
      if (error instanceof ReadRefusal && error.kind === "not_found") return null;
      throw error;
    });
  const now = await seasonData(all.defaultSeason);
  const reads = [now, ...(mayPlayAhead(all, now?.appearances, Date.parse(today)) ? [await seasonData(all.clubsAhead.season)] : [])];
  const since = new Date(Date.parse(today) - NEWS_DAYS * DAY_MS).toISOString().slice(0, 10);
  const finds = reads.flatMap((data) => {
    const matches = new Map((data?.matches ?? []).map((match) => [match.id, match]));
    const graded = (data?.appearances ?? []).filter((row) => Number.isFinite(row.grade)).sort((a, b) => (a.date < b.date ? -1 : 1));
    return (data?.appearances ?? []).flatMap((row) => {
      const match = matches.get(row.matchId);
      if (match?.status !== "finished" || !(row.minutes > 0) || !(row.date >= since)) return [];
      if (on === "goal" && !(row.goals > 0)) return [];
      if (on === "involved" && !(row.goals > 0 || row.assists > 0)) return [];
      // The grade comes a little after the score: a day is left for it.
      if (on === "match" && row.minutes >= 20 && !Number.isFinite(row.grade) && row.date >= today) return [];
      return [{
        mark: markOf(player.id, row.matchId),
        detail: known({ id: player.id, name: player.name, match: row.matchId, date: row.date, score: `${match.home.name} ${match.home.score}-${match.away.score} ${match.away.name}`, minutes: row.minutes, goals: row.goals, assists: row.assists, grade: Number.isFinite(row.grade) ? tenth(row.grade) : null,
          // For the e-mail (alert-story.mjs): the ten grades up to this match's.
          photo: row.imageUrl, crest: [match.home, match.away].find(({ id }) => id === row.teamId)?.imageUrl, lastTen: graded.includes(row) ? graded.slice(0, graded.indexOf(row) + 1).slice(-10).map((one) => tenth(one.grade)) : null }),
      }];
    });
  });
  return { finds, undated: [] };
}

const KINDS = { rise: formOf, starter: formOf, stat: statOf, player: matchesOf };
/**
 * `context`: { read, catalogue, today, birthOf }. { finds: [{ mark, detail }], undated: [names], isWhole }: what is true now,
 * those left out because nobody knows their age, and whether that is everybody.
 */
export async function findsOf(rule, context) {
  const { finds, undated, isWhole = true } = await KINDS[rule.kind](rule, context);
  if (context.checking) return { finds, undated, isWhole };
  return { finds: finds.slice(0, FINDS_MAX), undated, isWhole: isWhole && finds.length <= FINDS_MAX };
}
