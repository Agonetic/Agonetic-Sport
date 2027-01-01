/**
 * Club profile: real published data, read once per club and generation.
 *
 * The club is read once with its shots and appearances; its domestic league's
 * matches are read once (club by club on an API without that read) so every
 * team indicator below can be ranked against the same twenty clubs. Nothing
 * here is fictitious: values
 * the API does not publish (squad value, age profile) live in the pages and
 * wear a « Données fictives » badge.
 */
import { clubGround } from "./club-season.js";
import { shotOnTarget, shotsOf } from "./match-shots.js";
import { matchChances } from "../../../shared/match-outcome.js";
import { gameStates } from "./club-game-states.js";
import { minuteOf } from "./match-clock.js";
// By its namespace: the site's server ranks leagues with this file too (src/server/kept-list.js), where React has
// no hooks to name.
import React from "react";
import { useFootball } from "../hooks/FootballContext.jsx";
import { activeLocale } from "../i18n/engine.js";
import {
  compactGeneration,
  compactScope,
  readCompactPages,
  supportsCompactRead,
} from "./compact-reads.js";
import { apiUrl } from "../data-url.js";
import {
  CLUB_STATS,
  POOL_METRICS,
  POOL_PHASES,
  SHOT_METRICS,
  buildEuropePoolFromSummary,
  centile,
  coverageOf as clubCoverage,
  finishedClubMatches,
  median,
  pairedFields,
  rankCohort,
  recordOf as record,
  valuesOf as clubValues,
} from "../../../shared/europe-pool.js";
import {
  PUBLICATION_UNAVAILABLE,
  isExplicitPublication,
} from "./publication-change.js";
import { publicApiFetch } from "./public-api-fetch.js";
import {
  INTERNATIONAL,
  UEFA_LEAGUE_PHASE_IDS,
  clubLeagues,
  isUefaLeaguePhaseMatch,
  shouldFilterUefaLeaguePhase,
} from "./club-league.js";
import { deductionsOf } from "./points-deducted.js";
import { OFFICIAL_LEAGUES } from "../../../shared/competition-scope.js";
import {
  clubMatchIndex,
  clubSquad,
  clubSummary,
  formationRecords,
  seasonCoverage,
  upcomingClubMatches,
} from "./club-analysis.js";

export { clubLeagues, deductionsOf, isUefaLeaguePhaseMatch };

function competitionRows(allRows, leagueId) {
  const rows = (allRows || []).filter(
    (row) => row.match?.leagueId === leagueId,
  );
  if (
    !rows.length ||
    !shouldFilterUefaLeaguePhase(
      leagueId,
      rows.map((row) => row.match),
    )
  ) {
    return rows;
  }
  return rows.filter((row) => isUefaLeaguePhaseMatch(row.match));
}

/* ------------------------------------------------------------------ load */

const cache = new Map();
function merge(pages) {
  const out = {};
  for (const name of [
    "matches",
    "fixtures",
    "appearances",
    "teams",
    "competitions",
  ])
    out[name] = [
      ...new Map(
        pages.flatMap((page) => page[name] || []).map((row) => [row.id, row]),
      ).values(),
    ];
  const playerScores = Object.assign(
    {},
    ...pages.map((page) => page?.playerScores || {}),
  );
  if (Object.keys(playerScores).length) out.playerScores = playerScores;
  return out;
}
async function readActor(params, signal) {
  const result = await readCompactPages("club", params, {
    signal,
    parallelPages: true,
  });
  return merge(result.pages);
}
async function pool(items, size, task) {
  const out = new Array(items.length);
  let next = 0;
  await Promise.all(
    Array.from({ length: Math.min(size, items.length) }, async () => {
      while (next < items.length) {
        const index = next++;
        out[index] = await task(items[index], index);
      }
    }),
  );
  return out;
}

// Include the pin in the cache key when the read starts. A link can be gone by
// the time it answers, and an ordinary read may have recovered at a newer publication.
function clubKey({ generation, season, pinned }, subject) {
  return generation && season && subject
    ? `${generation}|${pinned ? "pinned|" : ""}${season}|${subject}`
    : null;
}
const publicationOfKey = (key) => key.slice(0, key.indexOf("|"));
const subjectOfKey = (key) => key.slice(key.indexOf("|") + 1);
/**
 * Keeps the reads of the last two publications: a page left open reads its league again at
 * each one (about 1 MB a league), and nothing asks for an old one. The one before the last
 * stays: a part of the page may still show it. So does an older read as long as each newer
 * one of its subject is under way: it is what the page shows (lastRead).
 */
function releaseOldPublications() {
  const kept = new Set(),
    waiting = new Set();
  for (const [key, entry] of [...cache].reverse()) {
    const subject = subjectOfKey(key),
      shown = [subject, `${subject}:summary`].filter((of) => waiting.has(of));
    if (kept.size < 2) kept.add(publicationOfKey(key));
    if (!kept.has(publicationOfKey(key)) && !(entry.value && shown.length))
      cache.delete(key);
    else if (!entry.value) waiting.add(subject);
    else for (const of of shown) waiting.delete(of);
  }
}

/**
 * What was worked out from the same answers under another publication: one is published every five minutes while matches
 * are collected, and seldom changes a given league. `versions`: those of the answers, which the API gives to what they
 * hold (compact-reads.js); a missing one compares with nothing. `make` is called for any other.
 */
function fromAnswers(key, versions, make) {
  if (!versions.every(Boolean)) return make();
  const version = JSON.stringify(versions),
    same = lastRead(key, (entry) => entry.version === version);
  const value = same ? same.value : make();
  // The value comes with its version: another publication's read may end before this one's promise is told.
  Object.assign(cache.get(key) || {}, { value, version });
  return value;
}

/** The latest read of `key`'s subject that has ended, whatever its publication, but for one a link asked for (?v=). */
function lastRead(key, accepts = () => true) {
  const subject = subjectOfKey(key);
  if (subject.startsWith("pinned|")) return;
  return [...cache].reverse().find(([other, entry]) => {
    const its = subjectOfKey(other);
    return (
      entry.value &&
      // A club's dossier with its detail stands for the one without, never the other way.
      (its === subject || `${its}:summary` === subject) &&
      accepts(entry)
    );
  })?.[1];
}

/** Cached read shared by every mount: a remount joins it, never restarts it. */
function cachedLoad(key, loader) {
  let entry = cache.get(key);
  if (!entry) {
    entry = { listeners: new Set(), progress: null };
    entry.promise = loader((progress) => {
      entry.progress = progress;
      entry.listeners.forEach((listener) => listener(progress));
    }).then(
      (value) => {
        entry.value = value;
        return value;
      },
      (error) => {
        if (cache.get(key) === entry) cache.delete(key);
        throw error;
      },
    );
    cache.set(key, entry);
    releaseOldPublications();
  }
  return entry;
}

/**
 * One league, every club read with the same indicators: positions, centiles,
 * ranks and Agonetic indices are computed once per league and shared.
 *
 * `whole`: the API reads a league's matches in one read (/api/read/league). Each
 * club's rows are taken from them, where each club was read on its own: twenty
 * reads of the same matches, each match twice.
 */
export function leagueCohort(league, publication) {
  const { season } = publication;
  const key = clubKey(publication, `league:${league.id}`);
  return cachedLoad(key, async (progress) => {
    const sanctioned =
      lastRead(key)?.value.clubs.filter((club) => club.record.deducted) ?? [];
    const [read, deductions] = await Promise.all([
      readLeague(league, publication, progress),
      readDeductions(league.id, season, sanctioned),
    ]);
    // Let the dossier's existing same-season retention and retry handle an outage.
    // A computed fallback cannot confirm that a sanction was lifted either.
    if (deductions === null && sanctioned.length)
      throw new Error("Standings unavailable");
    const taken = deductions ?? new Map();
    return fromAnswers(
      key,
      [...read.versions, JSON.stringify([...taken])],
      () => officialCohort(buildCohort(read), taken),
    );
  });
}

/** A missing or unverified answer is distinct from a confirmed absence of sanctions. */
async function readDeductions(league, season, sanctioned) {
  if (!OFFICIAL_LEAGUES.has(league)) return new Map();
  try {
    const response = await publicApiFetch(
      apiUrl(
        `/api/standings?${new URLSearchParams({ competition: league, season })}`,
      ),
      { signal: AbortSignal.timeout(4000) },
    );
    if (!response.ok) return null;
    const body = await response.json();
    const rows = body?.tables?.length === 1 && body.tables[0]?.rows;
    if (
      !body?.source ||
      (body.season &&
        String(body.season).slice(0, 4) !== String(season).slice(0, 4)) ||
      !rows?.length ||
      body.tables[0].incomplete ||
      sanctioned.some((club) => !rows.some((row) => row.id === club.id)) ||
      !rows.every(
        (row) =>
          [row.wins, row.draws, row.losses, row.points].every(
            Number.isInteger,
          ) && row.wins + row.draws + row.losses === row.played,
      )
    )
      return null;
    const taken = deductionsOf(body);
    if (
      body.source === "Vega" &&
      (!taken.size || sanctioned.some((club) => !taken.has(club.id)))
    )
      return null;
    return taken;
  } catch {
    return null;
  }
}

/** A league's cohort at its official points: the totals and the places, not what each match gave. */
export function officialCohort(cohort, taken) {
  if (!taken.size) return cohort;
  for (const club of cohort.clubs) {
    if (taken.has(club.id))
      club.record = withDeduction(club.record, taken.get(club.id));
  }
  return { ...cohort, deductions: taken, ...rankCohort(cohort.clubs) };
}

const withDeduction = (record, deducted) =>
  deducted ? { ...record, points: record.points - deducted, deducted } : record;

/** The same, read now. `options`: those of readCompactPages. */
export const readLeagueCohort = async (...asked) =>
  buildCohort(await readLeague(...asked));

/** What a league's cohort is built from, and the versions of its answers. */
async function readLeague(
  league,
  { season, generation, pinned, whole = false, played = false, versioned = {} },
  progress,
  options = {},
) {
  const named = pinned ? { generation, versioned: 0 } : { generation };
  const [cohort, read] = await Promise.all([
    // The league's clubs by name and crest: their analysis is not read here (the
    // cohort is built from the matches), and it was the slowest read of the page.
    readCompactPages(
      "clubs",
      {
        season,
        leagues: compactScope([league.id]),
        ...(versioned?.clubs ? {} : named),
        limit: 100,
      },
      options,
    ),
    whole
      ? readCompactPages(
          "league",
          {
            season,
            league: league.id,
            detail: "summary",
            // The cohort ranks on finished matches (teamRows): they are asked alone
            // when the API can, without the matches to come.
            ...(played ? { played: 1 } : {}),
            // Named by the publication, the league's matches were read again every
            // five minutes. Where the API validates them by their own version, the
            // request names none: whoever holds them is told they are unchanged.
            ...(versioned.league ? {} : named),
            limit: 100,
          },
          { ...options, parallelPages: true },
        )
      : null,
  ]);
  const versions = [cohort.meta?.version, read?.meta?.version];
  const matches = read && merge(read.pages);
  const cohortClubs = cohort.pages.flatMap((page) => page.clubs || []);
  const summaries = new Map();
  let done = 0;
  progress({
    step: "league",
    league: league.name,
    done,
    total: cohortClubs.length,
  });
  if (matches) {
    for (const club of cohortClubs) summaries.set(club.id, matches);
    progress({
      step: "league",
      league: league.name,
      done: cohortClubs.length,
      total: cohortClubs.length,
    });
    return { league, cohortClubs, summaries, versions };
  }
  await pool(cohortClubs, 6, async (club) => {
    const read = await readActor({
      season,
      team: club.id,
      leagues: "all",
      detail: "summary",
      limit: 100,
      ...named,
    });
    summaries.set(club.id, read);
    progress({
      step: "league",
      league: league.name,
      done: ++done,
      total: cohortClubs.length,
    });
  });
  return { league, cohortClubs, summaries, versions };
}

const isClubSummaryFor = (data, clubId, season) =>
  Boolean(
    clubId &&
    data?.meta?.actor?.kind === "club" &&
    data.meta.actor.id === clubId &&
    data.meta.currentSeason === season &&
    data.meta.actorScope === "all" &&
    data.meta.complete === true,
  );

async function loadClubLeagueCohort(data, publication, onProgress) {
  const { competitions, league } = clubLeagues(data, publication.id);
  let cohort = null;
  if (league) {
    const entry = leagueCohort(league, publication);
    const relay = (progress) => onProgress(progress);
    entry.listeners.add(relay);
    if (entry.progress) onProgress(entry.progress);
    try {
      cohort = await entry.promise;
    } finally {
      entry.listeners.delete(relay);
    }
  }
  return { competitions, league, cohort };
}

function clubVersion({ generation, pinned, versioned }) {
  if (pinned) return { generation, versioned: 0 };
  return versioned?.club ? { generation, versioned: 1 } : { generation };
}

async function loadBaseDossier(publication, onProgress) {
  const { id, season, summaryData } = publication;
  let data = isClubSummaryFor(summaryData, id, season) ? summaryData : null;
  if (!data) {
    const base = {
      season,
      team: id,
      leagues: "all",
      detail: "summary",
      limit: 100,
      ...clubVersion(publication),
    };
    onProgress({ step: "club", done: 0, total: 1 });
    data = await readActor(base);
  }
  const { competitions, league, cohort } = await loadClubLeagueCohort(
    data,
    publication,
    onProgress,
  );
  return buildDossier({
    id,
    season,
    data,
    competitions,
    league,
    cohort,
    detailed: false,
  });
}

async function loadDossier(publication, onProgress) {
  const { id, season } = publication;
  const base = {
    season,
    team: id,
    leagues: "all",
    ...clubVersion(publication),
  };
  onProgress({ step: "club", done: 0, total: 1 });
  // Each page keeps the 25-match detail budget. A combined page can exceed 2 MiB.
  let data;
  try {
    data = await readActor({ ...base, include: "appearances,shots" });
  } catch (error) {
    if (error?.status !== 413 || error.code !== "PAGE_TOO_LARGE") throw error;
    const [shots, apps] = await Promise.all([
      readActor({ ...base, include: "shots" }),
      readActor({ ...base, include: "appearances" }),
    ]);
    const fixtures = new Map();
    for (const f of [...(shots.fixtures || []), ...(apps.fixtures || [])])
      if (f?.id) fixtures.set(f.id, { ...fixtures.get(f.id), ...f });
    data = {
      ...shots,
      fixtures: [...fixtures.values()],
      appearances: apps.appearances,
      ...(apps.playerScores ? { playerScores: apps.playerScores } : {}),
    };
  }
  const { competitions, league, cohort } = await loadClubLeagueCohort(
    data,
    publication,
    onProgress,
  );
  return buildDossier({
    id,
    season,
    data,
    competitions,
    league,
    cohort,
    detailed: true,
  });
}

function cachedSnapshot(key) {
  if (!key) return { key: null, status: "idle" };
  const hit = cache.get(key);
  return hit?.value
    ? { key, status: "ready", value: hit.value }
    : { key, status: "loading", progress: hit?.progress ?? null };
}

/** A newer read that failed is asked again after this, what is on screen being older: as the season's rows (FootballContext.jsx). */
const AGAIN_MS = 60_000;

// Unless the loader manages its own retry, try once before offering manual retry.
// A failed entry has already left the cache (cachedLoad).
function useCachedState(key, start, autoRetry = true) {
  const [attempt, setAttempt] = React.useState({ key, count: 0 });
  const tries = attempt.key === key ? attempt.count : 0;
  const [state, setState] = React.useState(() => cachedSnapshot(key));
  React.useEffect(() => {
    if (!key) {
      setState({ key: null, status: "idle" });
      return;
    }
    const entry = start();
    if (!entry) return;
    if (entry.value) {
      setState({ key, status: "ready", value: entry.value });
      return;
    }
    let live = true;
    const listener = (progress) =>
      live && setState({ key, status: "loading", progress });
    entry.listeners.add(listener);
    setState({ key, status: "loading", progress: entry.progress });
    entry.promise.then(
      (value) => live && setState({ key, status: "ready", value }),
      (error) => {
        if (!live) return;
        if (tries === 0 && autoRetry) setAttempt({ key, count: 1 });
        else
          setState({
            key,
            status: "error",
            error: error?.message || String(error),
          });
      },
    );
    return () => {
      live = false;
      entry.listeners.delete(listener);
    };
    // `start` is derived from `key`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, tries, autoRetry]);
  const { key: _stateKey, ...current } =
    state.key === key ? state : cachedSnapshot(key);
  // A new publication is read behind what is on screen, which stays: grey for a second or more, it came back the same.
  const last = key && current.status !== "ready" ? lastRead(key) : null;
  const failed = Boolean(last) && current.status === "error";
  React.useEffect(() => {
    if (!failed) return undefined;
    const timer = setTimeout(
      () => setAttempt({ key, count: tries + 1 }),
      AGAIN_MS,
    );
    return () => clearTimeout(timer);
  }, [failed, key, tries]);
  if (last) return { status: "ready", value: last.value };
  return current.status === "error"
    ? { ...current, retry: () => setAttempt({ key, count: tries + 1 }) }
    : current;
}

/** The publication a context names (its manifest and season): what reads are keyed by. */
export function publicationOf(f) {
  const generation = compactGeneration(f?.manifest);
  const pinned =
    f?.manifest?.explicitPublication ?? isExplicitPublication(generation);
  return {
    generation,
    pinned,
    season: f?.season || f?.manifest?.defaultSeason,
    manifest: f?.manifest,
    // A league's matches in one read, when the API serves it (leagueCohort).
    whole: supportsCompactRead(f?.manifest, "league"),
    played: f?.manifest?.capabilities?.playedLeague === true,
    // The reads the API validates by their own version (no publication in their address).
    versioned: pinned ? {} : f?.manifest?.capabilities?.versionedReads || {},
  };
}
const usePublication = () => publicationOf(useFootball());

/**
 * Whether `data` is the page's read of this club, with match statistics: every match
 * in it is the club's (a page still showing another club's read is not), and one at
 * least carries statistics (a club without any is not ranked).
 */
export function isClubRead(data, clubId) {
  if (!clubId || !data?.matches?.some((match) => match.stats?.length))
    return false;
  const index = clubMatchIndex({ matches: data.matches });
  return (
    index.matches.length > 0 &&
    index.byClub.get(clubId)?.length === index.matches.length
  );
}

const dossierKey = (clubId, publication) => clubKey(publication, clubId);
const baseDossierKey = (clubId, publication) =>
  clubKey(publication, clubId && `${clubId}:summary`);
const dossierLoad = (clubId, key, publication) =>
  cachedLoad(key, (progress) =>
    loadDossier({ ...publication, id: clubId }, progress),
  );
const baseDossierLoad = (clubId, key, publication, summaryData = null) =>
  cachedLoad(key, (progress) =>
    loadBaseDossier({ ...publication, id: clubId, summaryData }, progress),
  );

/**
 * What the profile ranks the club against, started as soon as the page holds the club's
 * matches (its summary), which name its league: the league's cohort and the European
 * pool used to start once the club's reads had ended, one after the other. Each is kept
 * by its key: the dossier and the comparison find them started, or read. Nothing is
 * started for a club without match statistics.
 */
function useComparisonStart(clubId, key, publication) {
  const f = useFootball();
  const ready = React.useMemo(
    () => Boolean(key) && isClubRead(f?.data, clubId),
    [key, f?.data, clubId],
  );
  React.useEffect(() => {
    if (!ready) return;
    const quiet = (entry) => entry?.promise.catch(() => {});
    const { league } = clubLeagues(f.data, clubId);
    // Both together: the profile's figures wait for the league's cohort and for the European
    // pool, its default reference (ClubScoutProfile).
    if (league) quiet(leagueCohort(league, publication));
    if (europeKey(publication)) quiet(europeLoad(publication));
    // One start per club and publication, once the page's own read of the club is there.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, ready]);
}

/**
 * The club's own line (record, points, xPts) by the rules of its league's cohort, from its own read, which holds all
 * its matches. Null for a part of its season. Its place among the others is not known.
 */
function clubLine(data, clubId, season, league) {
  if (!isClubSummaryFor(data, clubId, season)) return null;
  const read = (leaguePhaseOnly) =>
    buildCohort({
      league,
      cohortClubs: [{ id: clubId }],
      summaries: new Map([[clubId, data]]),
      leaguePhaseOnly,
    }).clubs[0];
  // As buildDossier: without a match of the cohort, all those of the competition.
  const line = read(true) || read(false);
  return line
    ? {
        record: line.record,
        ...Object.fromEntries(PAIRED_KEYS.map((key) => [key, line[key]])),
      }
    : null;
}

/**
 * What the page's read of the club (its summary, already in memory) shows before the club's
 * dossier: its name, crest, league, coach, stadium, matches and own figures (`self`, or null).
 * No rank, centile or index: those need the league's cohort. null when `data` is not this
 * club's read.
 */
export function clubEarly(data, clubId, season) {
  if (!isClubRead(data, clubId)) return null;
  const { league } = clubLeagues(data, clubId);
  const summary = clubSummary(data, clubId);
  const allRows = teamRows(data.matches, clubId);
  const lastRow = allRows[allRows.length - 1];
  return {
    id: clubId,
    season,
    name: summary.name,
    imageUrl: lastRow?.match[lastRow.side]?.imageUrl || summary.imageUrl,
    coach: lastRow?.match[lastRow.side]?.coach || null,
    stadium: clubGround(allRows, league),
    league,
    allRows,
    self: clubLine(data, clubId, season, league),
  };
}

/* What the profile's first view shows that needs more than the club's own read: its league's clubs, and Europe's. The
 * server works it out with the page (server/club-first.js) and sends these figures alone, not the 1.4 MB behind them. */
const FIRST_METRICS = ["values", "ranks"];
const pick = (from, keys) =>
  Object.fromEntries(keys.map((key) => [key, from?.[key] ?? null]));
const PHASE_KEYS = () => PHASES.map(({ key }) => key);

/**
 * The first view's figures, made by the same functions as the page's own: the club in its league (`cohort`, at its
 * official points), then among the clubs of its level in Europe (`pool`), or in its league for a women's club, as the
 * profile opens (ClubScoutProfile, useComparison). Null for a season without any match read.
 */
export function clubFirst({ id, season, data, cohort, pool, now }) {
  const base = buildDossier({
    id,
    season,
    data,
    ...clubLeagues(data, id),
    cohort,
    detailed: false,
  });
  if (base.coverage.empty || base.self.position == null) return null;
  const apart = isWomensClub(pool, id);
  const view = apart ? base : europeReferential(base, pool, { level: true });
  const { self } = base;
  // A coming opponent outside the league is placed by its Elo among the league's.
  const inLeague = new Set(base.clubs.map((club) => club.id));
  const next = upcomingClubMatches(base.summary, now, 6)
    .map(({ home, away }) => (home.id === id ? away.id : home.id))
    .filter((opponent) => !inLeague.has(opponent));
  return {
    apart,
    level: view.referential?.level ?? null,
    self: pick(self, ["position", "record", ...PAIRED_KEYS]),
    clubs: base.clubs.map((club) => [
      club.id,
      club.position ?? null,
      club.pairedXgDeltaPerMatch ?? null,
    ]),
    label: view.league?.name ?? null,
    view: {
      centiles: view.self.centiles,
      ...Object.fromEntries(
        FIRST_METRICS.map((name) => [
          name,
          pick(view.self[name], PERFORMANCE_KEYS),
        ]),
      ),
      phases: view.self.phases,
    },
    phases: view.clubs.map((club) =>
      PHASE_KEYS().map((key) => club.phases[key] ?? null),
    ),
    ...(next.length && {
      levels: [...inLeague, ...next]
        .filter((club) => pool.levels.has(club))
        .map((club) => [club, pool.levels.get(club)]),
    }),
  };
}

/**
 * The dossiers the first view is drawn from, `sent` being what clubFirst made of them and `data` the page's read of the
 * club: `base` (its league) and `view` (its referential). `first`: they hold what that view shows and nothing else.
 */
export function clubFirstDossiers(sent, data, clubId, season, now) {
  const club = sent && clubEarly(data, clubId, season);
  if (!club) return null;
  const { competitions } = clubLeagues(data, clubId);
  const base = {
    ...club,
    first: true,
    detailed: false,
    country: club.league?.country || null,
    competitions,
    upcoming: upcomingClubMatches(clubSummary(data, clubId), now, 6),
    self: {
      id: clubId,
      name: club.name,
      imageUrl: club.imageUrl,
      ...sent.self,
    },
    clubs: sent.clubs.map(([id, position, pairedXgDeltaPerMatch]) => ({
      id,
      position,
      pairedXgDeltaPerMatch,
    })),
  };
  const keys = PHASE_KEYS();
  return {
    apart: sent.apart,
    level: sent.level,
    base,
    view: {
      ...base,
      league: { name: sent.label },
      self: { ...base.self, ...sent.view },
      clubs: sent.phases.map((values) => ({
        phases: Object.fromEntries(keys.map((key, i) => [key, values[i]])),
      })),
    },
    levels: sent.levels ? new Map(sent.levels) : null,
  };
}

/**
 * A club's dossier read started outside its profile: the data provider calls it with the
 * page's manifest, season and (when already available from SSR/cache) summary data.
 * `detail: false` builds the summary-backed dossier immediately from `f.data` + league cohort
 * and kicks off the European pool without downloading shots or appearances until a detail tab opens.
 */
export function startClubDossier(clubId, f, { detail = true } = {}) {
  const publication = publicationOf(f);
  const fullKey = dossierKey(clubId, publication);
  if (!fullKey) return;
  const summaryData = isClubSummaryFor(f?.data, clubId, publication.season)
    ? f.data
    : null;
  if (summaryData && isClubRead(summaryData, clubId)) {
    const { league } = clubLeagues(summaryData, clubId);
    if (league) leagueCohort(league, publication).promise.catch(() => {});
    if (europeKey(publication)) europeLoad(publication).promise.catch(() => {});
  }
  if (!detail) {
    if (cache.get(fullKey)?.value) return;
    if (!summaryData && f?.deferSummary) return;
    const baseKey = baseDossierKey(clubId, publication);
    if (baseKey)
      baseDossierLoad(clubId, baseKey, publication, summaryData).promise.catch(
        () => {},
      );
    return;
  }
  if (summaryData) {
    const baseKey = baseDossierKey(clubId, publication);
    if (baseKey && !cache.get(fullKey)?.value)
      baseDossierLoad(clubId, baseKey, publication, summaryData).promise.catch(
        () => {},
      );
  }
  dossierLoad(clubId, fullKey, publication).promise.catch(() => {});
}

/**
 * What a club is ranked against, started by its page as soon as it holds the club's
 * matches: the profile started it once it had rendered.
 */
export function useClubStart(clubId) {
  const publication = usePublication();
  useComparisonStart(clubId, dossierKey(clubId, publication), publication);
}

/**
 * Dossier of one club, cached per generation and season.
 * `detail: false` builds the overview/stats/comparison dossier from the summary club read
 * (reusing `f.data` from SSR with 0 extra club fetches) + league cohort; `detail: true`
 * loads the full shots + appearances dossier (reusing the cached league cohort).
 */
export function useClubDossier(clubId, { detail = true } = {}) {
  const f = useFootball();
  const publication = publicationOf(f);
  const fullKey = dossierKey(clubId, publication);
  const baseKey = baseDossierKey(clubId, publication);
  useComparisonStart(clubId, fullKey, publication);
  const fullReady = Boolean(fullKey && cache.get(fullKey)?.value);
  const summaryData =
    !detail && isClubSummaryFor(f?.data, clubId, publication.season)
      ? f.data
      : null;
  const waitingSummary = Boolean(
    clubId &&
    !detail &&
    !fullReady &&
    !summaryData &&
    baseKey &&
    !cache.get(baseKey) &&
    f?.loading &&
    f?.compactMode &&
    f?.entityId === clubId,
  );
  const activeKey = !clubId
    ? null
    : detail || fullReady
      ? fullKey
      : waitingSummary
        ? null
        : baseKey;
  const state = useCachedState(activeKey, () =>
    detail || fullReady
      ? dossierLoad(clubId, fullKey, publication)
      : baseDossierLoad(clubId, baseKey, publication, summaryData),
  );
  if (waitingSummary)
    return { status: "loading", progress: { step: "club", done: 0, total: 1 } };
  return state.status === "ready"
    ? { status: "ready", dossier: state.value }
    : state;
}

/** The season before `season` (« 2025/2026 » before « 2026/2027 », « 2025 » before « 2026 »), or null. */
export function previousSeason(season) {
  const split = /^(\d{4})\/(\d{4})$/.exec(season || "");
  if (split) return `${+split[1] - 1}/${+split[2] - 1}`;
  return /^\d{4}$/.test(season || "") ? String(+season - 1) : null;
}

/**
 * The club's matches of the season before `season`, as rows (teamRows): what completes the rolling
 * means of its first matches. [] when the publication has no such season or it cannot be read;
 * undefined while it is read. One summary read, cached per publication, season and club.
 */
export function usePreviousSeasonRows(clubId, season) {
  const publication = usePublication();
  const { generation, manifest } = publication;
  const prev = previousSeason(season);
  const key =
    clubId &&
    generation &&
    prev &&
    manifest?.seasons?.some((s) => s.id === prev)
      ? clubKey({ ...publication, season: prev }, `previous:${clubId}`)
      : null;
  const [state, setState] = React.useState({ key: null, rows: undefined });
  React.useEffect(() => {
    if (!key) return undefined;
    let live = true;
    cachedLoad(key, () =>
      readActor({
        season: prev,
        team: clubId,
        leagues: "all",
        detail: "summary",
        limit: 100,
        ...clubVersion(publication),
      }).then((data) => teamRows(data.matches, clubId)),
    ).promise.then(
      (rows) => live && setState({ key, rows }),
      () => live && setState({ key, rows: [] }),
    );
    return () => {
      live = false;
    };
    // `prev`, `clubId`, `generation` are derived from `key`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  if (!key) return [];
  return state.key === key ? state.rows : undefined;
}

/** Any league's cohort, for similar clubs searched in another competition. */
export function useLeagueCohort(league) {
  const publication = usePublication();
  const key = league?.id ? clubKey(publication, `league:${league.id}`) : null;
  return useCachedState(key, () => leagueCohort(league, publication));
}

function referentialKey(leagues, publication) {
  const ids = leagues.map((league) => league.id);
  return clubKey(publication, `ref:${ids.join(",")}`);
}

/** Several leagues read together, their progress told one after the other (SP-5). */
export function referentialLoad(leagues, publication) {
  const key = referentialKey(leagues, publication);
  return cachedLoad(key, async (progress) => {
    const done = [],
      entries = leagues.map((league) => leagueCohort(league, publication));
    // Awaited below in their order: one that fails before its turn is not loose.
    for (const { promise } of entries) promise.catch(() => {});
    for (const [i, league] of leagues.entries()) {
      const entry = entries[i];
      const relay = (p) =>
        progress({
          ...p,
          league:
            leagues.length > 1
              ? `${league.name} (${done.length + 1}/${leagues.length})`
              : league.name,
        });
      entry.listeners.add(relay);
      if (entry.progress && !entry.value) relay(entry.progress);
      try {
        done.push(await entry.promise);
      } finally {
        entry.listeners.delete(relay);
      }
    }
    return done;
  });
}

/** Cohorts of a user-chosen referential (null: the club's own league). */
export function useReferential(leagues) {
  const publication = usePublication();
  const key = leagues?.length ? referentialKey(leagues, publication) : null;
  return useCachedState(key, () => referentialLoad(leagues, publication));
}

/* ----------------------------------------------------------- Europe */

/**
 * The European pool: every club of the Top 7 leagues, their finished league
 * and UEFA matches with the team statistics ranked here, their five-year UEFA
 * coefficient and their level.
 *
 * It is read from the base already summed up by club (/api/clubs/europe/summary). A club's
 * level is its Elo of the power ranking, fitted on every result, league and European cups
 * alike (docs/calculs/04-clubs/03).
 */
export const LEVEL_PEERS = 30;

async function readEurope(path, params) {
  const response = await publicApiFetch(
    apiUrl(`${path}?${new URLSearchParams(params)}`),
    { headers: { Accept: "application/json" } },
  );
  const body = await response.json().catch(() => null);
  if (!response.ok || !body?.data) {
    const err = new Error(
      response.status === 409
        ? PUBLICATION_UNAVAILABLE
        : body?.error?.message || "Pool européen indisponible.",
    );
    err.status = response.status;
    throw err;
  }
  return body;
}

const europeKey = (publication) => clubKey(publication, "europe");

function europeLoad(publication) {
  const key = europeKey(publication);
  return cachedLoad(key, async () => {
    const explicit = publication.pinned;
    const { data, meta } = await readEurope("/api/clubs/europe/summary", {
      season: publication.season,
      ...(explicit ? { generation: publication.generation } : {}),
    });
    return fromAnswers(key, [meta?.version], () =>
      buildEuropePoolFromSummary(data),
    );
  });
}

/** European pool (Top 7 leagues, league + UEFA matches). */
export function useEuropePool(enabled = true) {
  const publication = usePublication();
  const key = europeKey(publication);
  return useCachedState(enabled ? key : null, () => europeLoad(publication));
}

/**
 * The pool's clubs and their levels, without a match: what "niveau comparable" needs on
 * a player's page (levelPeerClubs). The matches are for the club profile's European
 * ranking: ten more reads, 1.6 MB for the season 2026/2027 on 11 November 2026.
 */
export function buildEuropeLevels(head) {
  const leagues = new Map(head.leagues.map((league) => [league.id, league]));
  const strength = new Map(),
    clubs = [];
  for (const member of head.clubs) {
    const league = leagues.get(member.leagueId);
    if (!league || member.level == null) continue;
    const coefficient = member.uefaCoefficient ?? null;
    strength.set(member.id, { score: member.level, coefficient, league });
    clubs.push({ ...member, league, strength: member.level, coefficient });
  }
  return {
    season: head.season,
    builtAt: head.builtAt,
    clubs,
    strength,
    levels: new Map(Object.entries(head.levels || {})),
    women: new Set(head.women || []),
  };
}

function levelsLoad(publication) {
  const pool = europeKey(publication);
  const key = pool ? `${pool}:levels` : null;
  const poolEntry = pool ? cache.get(pool) : null;
  if (poolEntry?.value) return poolEntry;
  const { season, generation } = publication;
  const explicit = publication.pinned;
  return cachedLoad(key, async () => {
    if (poolEntry) {
      try {
        return await poolEntry.promise;
      } catch {
        // Fall back to the lightweight head read when the full Europe pool fails.
      }
    }
    // Alone, the head names no publication: its address stays the same from one to the next, and nothing refuses it.
    // A publication the link asks for (?v=) is named.
    const read = () =>
      readEurope("/api/clubs/europe", {
        season,
        ...(explicit ? { generation } : {}),
      });
    let head;
    try {
      head = await read();
    } catch (error) {
      if (error?.status === 409) throw error;
      head = await read();
    }
    return buildEuropeLevels(head.data);
  });
}

/** Starts what useEuropeLevels reads for the season of `f`, before the page asks (player-season-ahead.js). */
export function startEuropeLevels(f) {
  const publication = publicationOf(f);
  if (europeKey(publication)) levelsLoad(publication).promise.catch(() => {});
}

/** The pool's clubs and levels alone (buildEuropeLevels): one read, or reused from europeLoad. */
export function useEuropeLevels(enabled = true) {
  const publication = usePublication();
  const pool = europeKey(publication);
  const poolReady = Boolean(pool && cache.get(pool)?.value);
  const key = !enabled || !pool ? null : poolReady ? pool : `${pool}:levels`;
  return useCachedState(key, () => levelsLoad(publication), false);
}

/** Level of a club of the pool, else its Elo when it is ranked outside the pool. */
function poolLevel(pool, clubId) {
  return pool?.strength.get(clubId)?.score ?? pool?.levels?.get(clubId) ?? null;
}

/** Level of any club ranked in the season, in the pool or not; null without one. */
export function clubStrength(dossier, pool) {
  return poolLevel(pool, dossier.id);
}

/** Whether a club is a women's one: no match joins its Elo to the pool's clubs, all men's. */
export const isWomensClub = (pool, clubId) => Boolean(pool?.women?.has(clubId));

/** The LEVEL_PEERS clubs closest to a level, one club left out: of the pool, or the women's among themselves. */
function nearestClubs(pool, score, except) {
  const clubs = isWomensClub(pool, except)
    ? [...pool.women].map((id) => ({ id, strength: pool.levels.get(id) }))
    : pool.clubs;
  return clubs
    .filter((club) => club.id !== except && club.strength != null)
    .sort((a, b) => Math.abs(a.strength - score) - Math.abs(b.strength - score))
    .slice(0, LEVEL_PEERS);
}

/**
 * Club ids of comparable level for a player's club (the club included), or
 * null when the club has no level (outside the pool, and no Elo).
 */
export function levelPeerClubs(pool, clubId) {
  const score = poolLevel(pool, clubId);
  if (score == null) return null;
  const clubs = nearestClubs(pool, score, clubId);
  return {
    ids: new Set([clubId, ...clubs.map((club) => club.id)]),
    clubs,
    leagues: new Set(clubs.map((club) => club.league?.id)).size,
  };
}

/**
 * Dossier ranked against Europe: every club of the pool, or only the
 * LEVEL_PEERS clubs whose level is closest to this one.
 */
export function europeReferential(dossier, pool, { level = false } = {}) {
  if (!pool.clubs.some((club) => club.id !== dossier.id)) return dossier;
  const score = clubStrength(dossier, pool);
  const own = pool.clubs.find((club) => club.id === dossier.id);
  const peers =
    level && score != null ? nearestClubs(pool, score, dossier.id) : [];
  const byLevel = peers.length > 0;
  const clubs = byLevel ? (own ? [...peers, own] : peers) : pool.clubs;
  return rebase(
    dossier,
    [{ clubs }],
    byLevel ? "Europe · niveau comparable" : "Top 7 Europe + UEFA",
    {
      perMatch: true,
      multi: true,
      meta: { europe: true, level: byLevel },
    },
  );
}

/** Every competition published for the season, international ones included. */
export function useSeasonCompetitions() {
  const { manifest, season } = usePublication();
  const ids = new Set(
    (manifest?.seasons || [])
      .find((item) => item.id === season)
      ?.chunks?.map((chunk) => chunk.leagueId) || [],
  );
  return (manifest?.competitions || [])
    .filter((c) => ids.has(c.id))
    .sort((a, b) => a.name.localeCompare(b.name, "fr"));
}

/** Domestic leagues published for the season, for the competition search. */
export function useSeasonLeagues() {
  const { manifest, season } = usePublication();
  const ids = new Set(
    (manifest?.seasons || [])
      .find((item) => item.id === season)
      ?.chunks?.map((chunk) => chunk.leagueId) || [],
  );
  return (manifest?.competitions || [])
    .filter((c) => ids.has(c.id) && !INTERNATIONAL.has(c.country))
    .sort((a, b) => a.name.localeCompare(b.name, "fr"));
}

/* --------------------------------------------------------- match reading */

const STAT_NAMES = new Map(
  Object.entries(CLUB_STATS).map(([name, key]) => [key, name]),
);
const EMPTY_STATS = Object.fromEntries(
  Object.keys(CLUB_STATS).map((name) => [name, null]),
);
const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** One row per finished match: score, both sides' statistics, timeline. */
export function teamRows(matches, clubId, leagueId = null) {
  return finishedClubMatches(matches, clubId, leagueId).map((m) => {
    const side = m.home.id === clubId ? "home" : "away",
      other = side === "home" ? "away" : "home";
    const reliable = m.coverage?.teamStatsReliable !== false && m.stats?.length;
    const own = reliable ? { ...EMPTY_STATS } : null,
      opp = reliable ? { ...EMPTY_STATS } : null;
    if (reliable) {
      // Read both sides together, backwards so the first entry wins even when null.
      for (let i = m.stats.length - 1; i >= 0; i--) {
        const stat = m.stats[i];
        const name = STAT_NAMES.get(stat?.key);
        if (!name) continue;
        own[name] = num(stat[side]);
        opp[name] = num(stat[other]);
      }
    }
    const gf = m[side].score,
      ga = m[other].score;
    const chances = matchChances(m, side, own?.xg, opp?.xg);
    return {
      match: m,
      side,
      opponent: m[other],
      gf,
      ga,
      result: gf > ga ? "V" : gf === ga ? "N" : "D",
      points: gf > ga ? 3 : gf === ga ? 1 : 0,
      own,
      opp,
      chances,
      xpts: chances?.xpts ?? null,
    };
  });
}

/* -------------------------------------------------------- expected points */

const finite = (v) => typeof v === "number" && Number.isFinite(v);

/* ---------------------------------------------------------------- metrics */

/**
 * The match's two sides as its record names them: the club's id (its `side`) and the
 * opponent's, or null unless they are the match's home and away teams.
 */
function sidesOf(row) {
  const home = row.match?.home?.id,
    away = row.match?.away?.id,
    us = row.side === "home" ? home : row.side === "away" ? away : null,
    them = row.opponent?.id;
  return us &&
    them &&
    us !== them &&
    them === (row.side === "home" ? away : home)
    ? { us, them }
    : null;
}
/**
 * The match's shot list without the penalty shoot-out's attempts (`period` « penalties » in the
 * embedded records, « Penalties » in the source-shaped reads): a shoot-out goal is not in the score
 * and its attempts are in no team statistic, as the server reads them. Null without a list. The
 * reading of a match's shots for shotProfile (VI-23 stage 5, §14.4); the scoring is the server's.
 */
function matchShots(row) {
  const shots = row.match?.shots;
  return Array.isArray(shots) ? shotsOf(shots, "all") : null;
}
/**
 * A shot's situation, in the six display buckets of SITUATION_LABELS: the eight normalized codes
 * of the embedded match records (api.match_shots) and the provider spellings of the source-shaped
 * reads (match-families.mjs). Any other value, or none, is unclassified (null), never open play.
 * The reading of a situation for shotProfile (VI-23 stage 3, §7.5).
 */
const SITUATION_CODES = new Map([
  ["regular_play", "open"],
  ["RegularPlay", "open"],
  ["individual_play", "open"],
  ["IndividualPlay", "open"],
  ["fast_break", "fastBreak"],
  ["FastBreak", "fastBreak"],
  ["from_corner", "corner"],
  ["FromCorner", "corner"],
  ["set_piece", "setPiece"],
  ["SetPiece", "setPiece"],
  ["throw_in_set_piece", "setPiece"],
  ["ThrowInSetPiece", "setPiece"],
  ["free_kick", "freeKick"],
  ["FreeKick", "freeKick"],
  ["penalty", "penalty"],
  ["Penalty", "penalty"],
]);
const situationOf = (code) => SITUATION_CODES.get(code) ?? null;

const display = {
  ppm: {
    label: "Points / match",
    family: "results",
    digits: 2,
  },
  xpts: {
    label: "xPts / match",
    family: "results",
    digits: 2,
    info: "Points attendus : chaque tir compte pour sa probabilité d’être un but. On en tire les chances de victoire, de nul et de défaite, puis les points qu’elles valent en moyenne.",
  },
  goalsFor: {
    label: "Buts marqués / match",
    family: "attack",
    digits: 2,
  },
  goalsAgainst: {
    label: "Buts encaissés / match",
    family: "defence",
    digits: 2,
  },
  xg: {
    label: "xG / match",
    family: "attack",
    digits: 2,
  },
  npxg: {
    label: "xG hors penalty / match",
    family: "attack",
    digits: 2,
  },
  xgOpen: {
    label: "xG en jeu ouvert / match",
    family: "attack",
    digits: 2,
  },
  bigChances: {
    label: "Grosses occasions / match",
    family: "attack",
    digits: 1,
  },
  shots: {
    label: "Tirs / match",
    family: "attack",
    digits: 1,
  },
  shotsOnTarget: {
    label: "Tirs cadrés / match",
    family: "attack",
    digits: 1,
  },
  xgPerShot: {
    label: "xG par tir (hors penalty)",
    family: "attack",
    digits: 2,
    info: "Qualité moyenne des tirs : xG hors penalty divisés par le nombre de tirs hors penalty.",
  },
  boxShots: {
    label: "Tirs dans la surface",
    family: "attack",
    digits: 0,
    unit: "%",
  },
  touchesBox: {
    label: "Ballons dans la surface / match",
    family: "attack",
    digits: 1,
  },
  finishing: {
    label: "Finition (buts − xG) / match",
    family: "finishing",
    digits: 2,
    signed: true,
    info: "Écart entre buts marqués et xG : positif, l’équipe convertit mieux que la moyenne des tirs comparables.",
  },
  keeper: {
    label: "Buts évités par le gardien / match",
    family: "finishing",
    digits: 2,
    signed: true,
    info: "xG cadrés concédés (xGOT) moins buts encaissés : ce que les arrêts ont empêché.",
  },
  conversion: {
    label: "Conversion des tirs",
    family: "finishing",
    digits: 1,
    unit: "%",
  },
  xga: {
    label: "xG concédés / match",
    family: "defence",
    digits: 2,
  },
  npxga: {
    label: "xG concédés hors penalty / match",
    family: "defence",
    digits: 2,
  },
  shotsAgainst: {
    label: "Tirs concédés / match",
    family: "defence",
    digits: 1,
  },
  bigChancesAgainst: {
    label: "Grosses occasions concédées / match",
    family: "defence",
    digits: 1,
  },
  touchesBoxAgainst: {
    label: "Ballons adverses dans la surface / match",
    family: "defence",
    digits: 1,
  },
  shotsOnTargetAgainst: {
    label: "Tirs cadrés concédés / match",
    family: "defence",
    digits: 1,
  },
  xgOpenAgainst: {
    label: "xG concédés en jeu ouvert / match",
    family: "defence",
    digits: 2,
  },
  passesAgainst: {
    label: "Passes adverses / match",
    family: "control",
    digits: 0,
  },
  xgot: {
    label: "xG cadrés (xGOT) / match",
    family: "finishing",
    digits: 2,
  },
  placement: {
    label: "Qualité de frappe (xGOT − xG) / match",
    family: "finishing",
    digits: 2,
    signed: true,
    info: "Ce que la précision des frappes ajoute aux occasions : positif, les tirs sont mieux placés que la moyenne.",
  },
  cleanSheets: {
    label: "Matchs sans encaisser",
    family: "defence",
    digits: 0,
    unit: "%",
  },
  possession: {
    label: "Possession",
    family: "control",
    digits: 1,
    unit: "%",
  },
  passes: {
    label: "Passes / match",
    family: "control",
    digits: 0,
  },
  passAccuracy: {
    label: "Passes réussies",
    family: "control",
    digits: 1,
    unit: "%",
  },
  fieldTilt: {
    label: "Territoire (field tilt)",
    family: "control",
    digits: 1,
    unit: "%",
    info: "Part des passes jouées dans le camp adverse par les deux équipes qui revient au club : qui joue chez l’autre.",
  },
  boxShare: {
    label: "Part des ballons dans les surfaces",
    family: "control",
    digits: 1,
    unit: "%",
  },
  directness: {
    label: "Jeu long (part des longs ballons)",
    family: "control",
    digits: 1,
    unit: "%",
    info: "Longs ballons réussis rapportés aux passes réussies : plus la part est haute, plus le jeu est direct.",
  },
  crosses: {
    label: "Centres réussis / match",
    family: "control",
    digits: 1,
  },
  ppda: {
    label: "Passes adverses par action défensive",
    family: "pressing",
    digits: 1,
    info: "Passes adverses dans leur propre moitié par action défensive (tacle, interception, faute). Bas = pressing plus agressif. Approximation : la zone des actions défensives n’est pas publiée.",
  },
  defActions: {
    label: "Tacles + interceptions (ajusté poss.)",
    family: "pressing",
    digits: 1,
    info: "Volume défensif ramené à une possession adverse de 50 %.",
  },
  duels: {
    label: "Duels gagnés",
    family: "pressing",
    digits: 1,
    unit: "%",
  },
  aerials: {
    label: "Duels aériens gagnés",
    family: "pressing",
    digits: 1,
    unit: "%",
  },
  fouls: {
    label: "Fautes / match",
    family: "pressing",
    digits: 1,
  },
  xgSet: {
    label: "xG sur coups de pied arrêtés / match",
    family: "setpieces",
    digits: 2,
  },
  xgSetAgainst: {
    label: "xG concédés sur CPA / match",
    family: "setpieces",
    digits: 2,
  },
  setShare: {
    label: "Part des CPA dans les xG",
    family: "setpieces",
    digits: 1,
    unit: "%",
  },
  corners: {
    label: "Corners / match",
    family: "setpieces",
    digits: 1,
  },
  cornersAgainst: {
    label: "Corners concédés / match",
    family: "setpieces",
    digits: 1,
  },
  yellow: {
    label: "Cartons jaunes / match",
    family: "discipline",
    digits: 2,
  },
  red: {
    label: "Cartons rouges",
    family: "discipline",
    digits: 0,
    total: true,
  },
  distance: {
    label: "Distance parcourue / match",
    family: "physical",
    digits: 1,
    unit: "km",
  },
  running: {
    label: "Distance en course / match",
    family: "physical",
    digits: 1,
    unit: "km",
  },
  sprinting: {
    label: "Distance en sprint / match",
    family: "physical",
    digits: 0,
    unit: "m",
  },
  walking: {
    label: "Distance en marche / match",
    family: "physical",
    digits: 1,
    unit: "km",
  },
  sprints: {
    label: "Sprints / match",
    family: "physical",
    digits: 1,
  },
};
export const METRICS = Object.fromEntries(
  Object.entries(display).map(([key, details]) => [
    key,
    { ...details, ...POOL_METRICS[key] },
  ]),
);

export const FAMILIES = {
  results: "Résultats",
  attack: "Attaque",
  finishing: "Finition et gardien",
  defence: "Défense",
  control: "Contrôle et territoire",
  pressing: "Pressing et duels",
  setpieces: "Coups de pied arrêtés",
  discipline: "Discipline",
  physical: "Physique",
};
/** The figures of a club's season that everyone reads; the others go with `clubStats` (dashboard/shared/plan-access.js). */
export const CLUB_CORE = [
  "ppm",
  "goalsFor",
  "goalsAgainst",
  "cleanSheets",
  "xg",
  "xga",
  "shots",
  "shotsAgainst",
  "shotsOnTarget",
  "possession",
  "passAccuracy",
];
/** Twelve performance axes for the pizza: one good/bad reading each. */
export const PERFORMANCE_KEYS = [
  "xg",
  "bigChances",
  "xgPerShot",
  "touchesBox",
  "finishing",
  "xga",
  "bigChancesAgainst",
  "keeper",
  "fieldTilt",
  "passAccuracy",
  "duels",
  "xgSet",
];
/** Style axes: where the club sits, with no value judgement. */
export const STYLE_AXES = [
  { key: "possession", low: "Laisse le ballon", high: "Monopolise le ballon" },
  {
    key: "fieldTilt",
    low: "Joue dans son camp",
    high: "Installé chez l’adversaire",
  },
  { key: "directness", low: "Jeu court", high: "Jeu long et direct" },
  {
    key: "ppda",
    low: "Pressing haut et agressif",
    high: "Bloc qui attend",
    invert: true,
  },
  { key: "crosses", low: "Peu de centres", high: "Beaucoup de centres" },
  { key: "setShare", low: "Peu dépendant des CPA", high: "Dépendant des CPA" },
  {
    key: "defActions",
    low: "Peu d’actions défensives",
    high: "Très actif sans ballon",
  },
];
/** Agonetic club indices: centile means per phase of play. */
const phaseLabels = {
  attack: "Attaque",
  defence: "Défense",
  control: "Contrôle",
  pressing: "Pressing et duels",
  setpieces: "Coups de pied arrêtés",
  finishing: "Finition et gardien",
};
export const PHASES = POOL_PHASES.map(({ key, keys }) => ({
  key,
  label: phaseLabels[key],
  keys,
}));

export { centile, median };

/* ----------------------------------------------------- game state, shots */

export const SITUATION_LABELS = {
  open: "Jeu placé",
  fastBreak: "Contre-attaque",
  corner: "Corner",
  setPiece: "Autre CPA",
  freeKick: "Coup franc direct",
  penalty: "Penalty",
};
function shotOutcome(shot) {
  if (shot.isGoal) return "goal";
  if (shot.isBlocked || shot.type === "BlockedShot" || shot.type === "Blocked")
    return "blocked";
  const framed = shotOnTarget(shot);
  return framed == null ? null : framed ? "saved" : "off";
}

/**
 * The club's shots for and against, by situation, and their points on the map (VI-23 stage 3,
 * §7.5). A shot is the club's or its opponent's by the match's actual sides; another team's, or
 * none's, counts on neither side, and a shoot-out attempt is none of the match's (matchShots,
 * stage 5). A bucket's xG is known only while each of its shots has one; a
 * shot without a recognized situation is counted in `unclassified`, labelled « — ». Attempts
 * without coordinates count in totals but have no mark. A known 0 stays 0 and a missing xG stays null: ShotPair draws the
 * point small, says « xG indisponible » and leaves its header total unknown (VI-22).
 */
export function shotProfile(rows, clubId, totalMatches = rows.length) {
  const empty = () => ({ shots: 0, xg: 0, goals: 0 });
  const buckets = () =>
    Object.fromEntries(Object.keys(SITUATION_LABELS).map((k) => [k, empty()]));
  const out = {
    for: buckets(),
    against: buckets(),
    unclassified: { for: empty(), against: empty() },
    mapFor: [],
    mapAgainst: [],
    matches: 0,
    totalMatches,
  };
  for (const row of rows) {
    const shots = matchShots(row);
    const sides = sidesOf(row);
    if (!shots || !sides || sides.us !== clubId) continue;
    // The API also sends [] when there was no feed at all.
    if (!(row.match.coverage?.shots ?? shots.length)) continue;
    out.matches++;
    for (const [index, shot] of shots.entries()) {
      if (shot.isOwnGoal) continue;
      const mine = shot.teamId === sides.us;
      if (!mine && shot.teamId !== sides.them) continue;
      const key = situationOf(shot.situation);
      const bucket = key
        ? (mine ? out.for : out.against)[key]
        : out.unclassified[mine ? "for" : "against"];
      const xg = num(shot.xg);
      bucket.shots++;
      if (bucket.xg !== null) bucket.xg = xg === null ? null : bucket.xg + xg;
      if (shot.isGoal) bucket.goals++;
      (mine ? out.mapFor : out.mapAgainst).push({
        id: shot.id,
        markId: `${row.match.id}:${index}`,
        x: num(shot.x) == null ? null : Math.round((105 - shot.x) * 10) / 10,
        y: num(shot.y),
        xg,
        outcome: shotOutcome(shot),
        player: shot.playerName,
        minute: minuteOf(shot),
        situation: key ? SITUATION_LABELS[key] : "—",
        opponent: row.opponent.name,
        date: row.match.date,
      });
    }
  }
  return out;
}

/* ---------------------------------------------------------------- dossier */

const PAIRED_KEYS = Object.keys(pairedFields([]));

/**
 * The selected club as a reference's member, with its own shot-backed values and supports read on
 * its full records (`fullRows`, the dossier's allRows) of the matches the member's rows name: a
 * summary row without a full counterpart stays unsupported, and another competition's matches are
 * never read. A copy: the member, its values and its coverage are left as they are (cached).
 * In its league the summary already measures it alike; in a pool whose reads lack an input (the
 * Europe pool's xGOT and non-penalty xG) its full records still measure it (§14.1, §17).
 */
function measuredSelf(member, fullRows) {
  const ids = new Set(
    Array.isArray(member.matchIds)
      ? member.matchIds
      : (member.rows || [])
          .map((row) => row.match?.id)
          .filter((v) => v != null),
  );
  const rows = fullRows.filter((row) => ids.has(row.match?.id));
  const values = { ...member.values },
    coverage = { ...(member.coverage ?? clubCoverage(member.rows || [])) };
  for (const key of SHOT_METRICS) {
    values[key] = METRICS[key].get(rows);
    coverage[key] = METRICS[key].count(rows);
  }
  return { ...member, rows, values, coverage };
}

function buildCohort({
  league,
  cohortClubs,
  summaries,
  leaguePhaseOnly = true,
}) {
  const singleLeagueId = league?.id;
  let filterUefa = false;
  if (
    leaguePhaseOnly &&
    singleLeagueId &&
    UEFA_LEAGUE_PHASE_IDS.has(singleLeagueId)
  ) {
    for (const read of new Set(summaries.values())) {
      if (shouldFilterUefaLeaguePhase(singleLeagueId, read?.matches || [])) {
        filterUefa = true;
        break;
      }
    }
  }
  const filteredMatches = filterUefa ? new Map() : null;
  const matchesFor = (read) => {
    if (!read?.matches) return [];
    if (!filterUefa) return read.matches;
    let list = filteredMatches.get(read);
    if (!list) {
      list = read.matches.filter(isUefaLeaguePhaseMatch);
      filteredMatches.set(read, list);
    }
    return list;
  };
  const clubs = cohortClubs
    .map((club) => {
      const read = summaries.get(club.id);
      const rows = read ? teamRows(matchesFor(read), club.id, league?.id) : [];
      const xpts = rows
        .filter((x) => finite(x.xpts))
        .reduce((t, x) => t + x.xpts, 0);
      return {
        id: club.id,
        name: club.name,
        imageUrl: club.imageUrl,
        country: club.country,
        league: club.league || league,
        rows,
        record: record(rows),
        xptsTotal: xpts,
        ...pairedFields(rows),
        values: clubValues(rows),
        coverage: clubCoverage(rows),
      };
    })
    .filter((club) => club.rows.length);
  return { league, ...rankCohort(clubs) };
}

/**
 * The dossier re-ranked against another referential: one or several
 * competitions. When the club plays in it (Champions League), its own
 * values there are used; otherwise its league values are placed among the
 * referential's clubs.
 */
export function rebase(dossier, cohorts, label, options = {}) {
  const pool = new Map();
  for (const cohort of cohorts)
    for (const club of cohort.clubs)
      if (!pool.has(club.id)) pool.set(club.id, club);
  const own = pool.get(dossier.id);
  const copy = (club) => {
    // The paired fields the club does not carry, from its rows: computed at most once.
    let fallback;
    const paired = (key) =>
      club[key] ?? (fallback ??= pairedFields(club.rows || []))[key];
    return {
      id: club.id,
      name: club.name,
      imageUrl: club.imageUrl,
      country: club.country,
      league: club.league,
      rows: club.rows,
      ...(Array.isArray(club.matchIds) ? { matchIds: club.matchIds } : {}),
      ...(club.cleanSheetsCount != null
        ? { cleanSheetsCount: club.cleanSheetsCount }
        : {}),
      record: club.record,
      xptsTotal: club.xptsTotal,
      ...Object.fromEntries(PAIRED_KEYS.map((key) => [key, paired(key)])),
      values: club.values,
      coverage: club.coverage ?? clubCoverage(club.rows || []),
      strength: club.strength ?? null,
      leaguePosition: club.leaguePosition ?? null,
      leagueXptsPosition: club.leagueXptsPosition ?? null,
      coefficient: club.coefficient ?? null,
    };
  };
  // The club: a member of the reference keeps its member's values, its shot-backed ones read on
  // its full records of the member's matches; inserted, the base dossier's measured self (§14.1).
  const self = own
    ? Array.isArray(dossier.allRows)
      ? measuredSelf(own, dossier.allRows)
      : own
    : dossier.self;
  const clubs = [...pool.values()]
    .filter((club) => club.id !== dossier.id)
    .map(copy)
    .concat(copy(self));
  const single =
    options.perMatch == null
      ? cohorts.length === 1 && Boolean(own)
      : !options.perMatch;
  const ranked = rankCohort(clubs, { perMatch: !single });
  return {
    ...dossier,
    clubs: ranked.clubs,
    stats: ranked.stats,
    self: ranked.clubs.find((club) => club.id === dossier.id),
    league: { id: `ref:${label}`, name: label },
    referential: {
      label,
      leagueId: cohorts.length === 1 ? (cohorts[0]?.league?.id ?? null) : null,
      inserted: !own,
      perMatch: !single,
      multi: options.multi ?? cohorts.length > 1,
      ...options.meta,
    },
  };
}

/**
 * Competitions in which the club has played finished matches (`allRows`), for
 * the « Résultats et attendus » selector: the club's primary league first, then
 * every other engaged competition ordered by played matches descending. For
 * UEFA club competitions, only league/group-phase matches count so clubs
 * eliminated in qualifying are not offered an empty standings table.
 */
export function expectedCompetitions(base, dossier = base) {
  const source = base || dossier;
  if (!source) return [];
  const byId = new Map();
  for (const comp of source.competitions || []) {
    if (comp?.id) byId.set(comp.id, comp);
  }
  const rowsById = new Map();
  for (const row of source.allRows || []) {
    const id = row.match?.leagueId;
    if (!id) continue;
    let list = rowsById.get(id);
    if (!list) {
      list = [];
      rowsById.set(id, list);
    }
    list.push(row);
  }
  const played = [];
  for (const [id, compRows] of rowsById) {
    const kept = shouldFilterUefaLeaguePhase(
      id,
      compRows.map((row) => row.match),
    )
      ? compRows.filter((row) => isUefaLeaguePhaseMatch(row.match))
      : compRows;
    if (!kept.length) continue;
    const meta = byId.get(id);
    played.push({
      id,
      name: meta?.name || kept[0].match.league || id,
      country: meta?.country,
      imageUrl: meta?.imageUrl,
      played: kept.length,
    });
  }
  if (!played.length) return [];
  const primaryId = source.league?.id;
  return played.sort((a, b) => {
    if (a.id === primaryId) return -1;
    if (b.id === primaryId) return 1;
    return b.played - a.played || a.name.localeCompare(b.name, "fr");
  });
}

/**
 * The club's own rows, record, paired fields, values and coverage restricted to
 * one competition from `dossier.allRows`, available synchronously before the
 * competition's full cohort table has loaded.
 */
export function competitionSelf(dossier, leagueId) {
  const rows = competitionRows(dossier?.allRows, leagueId);
  return {
    id: dossier.id,
    name: dossier.name,
    imageUrl: dossier.imageUrl,
    rows,
    record: record(rows),
    ...pairedFields(rows),
    values: clubValues(rows),
    coverage: clubCoverage(rows),
  };
}

/** Scores can change without altering either goal total. Compare the actual fixtures before showing any rank. */
function sameMatches(own, rows) {
  if (!rows || rows.length !== own.length) return false;
  const matches = new Map(own.map(({ match }) => [match.id, match]));
  if (matches.size !== own.length) return false;
  return rows.every(({ match }) => {
    const other = matches.get(match.id);
    return (
      other &&
      matches.delete(match.id) &&
      ["home", "away"].every(
        (side) =>
          other[side].id === match[side].id &&
          other[side].score === match[side].score,
      )
    );
  });
}

export function buildDossier({
  id,
  season,
  data,
  competitions,
  league,
  cohort,
  detailed = true,
}) {
  const summary = clubSummary(data, id);
  const allRows = teamRows(data.matches, id);
  const leagueRows = league
    ? allRows.filter((row) => row.match.leagueId === league.id)
    : allRows;
  const squad = clubSquad(data, summary);
  const counted = league ? competitionRows(leagueRows, league.id) : leagueRows;
  const member = cohort?.clubs.find((club) => club.id === id);
  const ranked = cohort?.clubs.length > 1 && sameMatches(counted, member?.rows);
  // The club's shot-backed values from its own full records, ranked on copies: the cached cohort
  // is shared by every dossier of its league and is never written (VI-23 stage 5, §14.1).
  const { clubs, stats } = rankCohort(
    ranked
      ? cohort.clubs.map((club) =>
          club === member ? measuredSelf(member, allRows) : { ...club },
        )
      : [],
  );
  const rows = counted.length ? counted : leagueRows;
  const paired = pairedFields(rows);
  const self = clubs.find((club) => club.id === id) || {
    id,
    name: summary.name,
    imageUrl: summary.imageUrl,
    league,
    rows,
    record: withDeduction(record(rows), cohort?.deductions?.get(id)),
    ...paired,
    xptsTotal: paired.pairedExpectedPoints ?? 0,
    values: clubValues(rows),
    coverage: clubCoverage(rows),
    centiles: {},
    ranks: {},
    phases: {},
  };
  if (!ranked && rows.length) clubs.push(self);
  const lastRow = allRows[allRows.length - 1];
  const coverage = seasonCoverage(summary, allRows);
  return {
    id,
    season,
    name: summary.name,
    imageUrl:
      lastRow?.match[lastRow.side]?.imageUrl ||
      self.imageUrl ||
      summary.imageUrl,
    coach: lastRow?.match[lastRow.side]?.coach || null,
    stadium: clubGround(allRows, league),
    country: league?.country || null,
    league,
    competitions,
    summary,
    allRows,
    leagueRows,
    coverage,
    allRecord: record(allRows),
    self,
    clubs,
    stats,
    squad,
    formations: formationRecords(summary),
    upcoming: upcomingClubMatches(summary, Date.now(), 6),
    shotsAll: shotProfile(allRows, id, coverage.played),
    states: gameStates(allRows, id),
    detailed: Boolean(detailed),
    data,
  };
}

/* -------------------------------------------------------------- helpers */

/**
 * Opponent strength for the calendar: league centile of its xG difference per match, read on
 * the matches that know both xG (pairedXgDeltaPerMatch); unknown without one (VI-23 N5).
 */
export function opponentStrength(dossier, opponentId) {
  const club = dossier.clubs.find((c) => c.id === opponentId);
  if (!club || !finite(club.pairedXgDeltaPerMatch)) return null;
  const values = dossier.clubs
    .map((c) => c.pairedXgDeltaPerMatch)
    .filter(finite);
  const rank = centile(values, club.pairedXgDeltaPerMatch, 1);
  // No centile (fewer than five measured clubs), no strength: never the weakest level (VI-23 stage 7, §16.2).
  return rank == null ? null : { club, centile: rank };
}

/**
 * Strength of an opponent outside the league (a European or cup opponent): centile of its
 * club Elo among the Elo of the league's clubs, so a level 5 means as strong as the league's
 * best. `levels` is the Elo of every club ranked in the season (useEuropeLevels); unknown
 * without the opponent's Elo or five rated clubs in the league.
 */
export function opponentEloStrength(dossier, levels, opponentId) {
  const elo = levels?.get(opponentId);
  if (!finite(elo)) return null;
  const values = dossier.clubs.map((c) => levels.get(c.id)).filter(finite);
  const rank = centile(values, elo, 1);
  return rank == null ? null : { elo, centile: rank };
}

export const formatMetric = (key, value, { total = false } = {}) => {
  const metric = METRICS[key];
  if (value == null || Number.isNaN(value)) return "—";
  const text = Number(value).toLocaleString(activeLocale(), {
    minimumFractionDigits: total ? 0 : metric.digits,
    maximumFractionDigits: total ? 0 : metric.digits,
  });
  return `${metric.signed && value > 0 ? "+" : ""}${text}${metric.unit ? ` ${metric.unit}` : ""}`;
};
