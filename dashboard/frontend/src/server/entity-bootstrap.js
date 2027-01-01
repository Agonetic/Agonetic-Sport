import { historicalFixture } from "../services/historical-matches.js";
import {
  compactGeneration,
  compactQuery,
  mergeActorPages,
  supportsCompactRead,
} from "../services/compact-reads.js";
import { actorReadKey, actorReadParams } from "../services/actor-reads.js";
import { slimBootstrapManifest } from "../services/bootstrap-manifest.js";
import {
  normalizePlayerLevel,
  playerFirstKey,
  playerLevelKey,
  playerRecordKey,
} from "../services/player-resources.js";
import {
  clubFiguresKey,
  clubFirstKey,
  clubPowerKey,
} from "../services/club-resources.js";
import { clubLeagues, leagueMatches } from "../services/club-league.js";
import {
  clubSeason,
  mayPlayAhead,
  playsAhead,
} from "../services/club-season.js";
import {
  matchPagePath,
  matchPageResources,
} from "../services/match-page-reads.js";
import { matchResourceKey } from "../services/match-resources.js";
import {
  playerPageParts,
  playerPagePath,
} from "../services/player-page-reads.js";
import { finishedAppearances } from "../services/season-player.js";
import { isNationalTeamCompetition } from "../services/player-team-seasons.js";
import { API_ORIGIN } from "../api-origin.js";
import { edgeKeyHeaders } from "./api-edge-key.js";
import { runWithDeadline } from "./bootstrap-deadline.js";
import { comingMatchResources, comingUntil } from "./coming-match.js";
import {
  KEPT_GRACE_MS,
  madeBefore,
  pageReader,
  pageReads,
  readBeside,
  within,
} from "./page-read.js";
import { currentSeason, gradeOf } from "./report-data.js";
import { liveMatchResources } from "./live-match.js";
import { officialTable, pointsTaken } from "./points-taken.js";
import { shownUntil } from "./shown-until.js";

const origin = process.env.NEXT_PUBLIC_API_ORIGIN || API_ORIGIN;
const BOOTSTRAP_BUDGET_MS = 1800;
/** What is left of it to end the page with, once it has stopped waiting for what it can go without. */
const MARGIN_MS = 200;
const ENTITY_ID = {
  player: /^p_(?:[A-Za-z0-9]{6}|v\d{7})$/,
  club: /^t_(?:[A-Za-z0-9]{6}|v\d{7})$/,
  match: /^m_(?:[A-Za-z0-9]{6}|v\d{7})$/,
};
const ENTITY_PAGE = {
  player: "/joueurs",
  club: "/clubs",
  match: "/matchs",
};

export function resolveEntityId(kind, value) {
  const re = ENTITY_ID[kind];
  const raw = typeof value === "string" ? value.trim() : "";
  return re && re.test(raw) ? raw : null;
}

// Keep the requested link and cache keys. Only the matching actor can name the
// current key under which the records, rankings and league table were written.
function actorOwner(kind, id, data, profile) {
  const actor = data?.meta?.actor;
  if (actor && (actor.kind !== kind || actor.id !== id)) return id;
  if (actor?.resolvedId) return resolveEntityId(kind, actor.resolvedId) || id;
  // Older player reads can be checked against the profile fetched for this link.
  const player = resolveEntityId("player", profile?.data?.id);
  return player &&
    data.appearances?.length &&
    data.appearances.every((row) => row.playerId === player)
    ? player
    : id;
}

const serverJson = pageReader({
  origin,
  headers: edgeKeyHeaders,
  budgetMs: BOOTSTRAP_BUDGET_MS,
  revalidate: 60,
});

const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);
const sum = (rows, key) => rows.reduce((t, r) => t + (num(r?.[key]) ?? 0), 0);
const observedSum = (rows, key) => {
  let total = 0;
  let seen = 0;
  for (const r of rows) {
    const v = num(r?.[key]);
    if (v != null) {
      total += v;
      seen += 1;
    }
  }
  return seen > 0 ? total : null;
};
const roundInt = (v) => (v == null ? null : Math.round(v));
const round1 = (v) => (v == null ? null : Math.round(v * 10) / 10);
const quiet = (promise) => promise.catch(() => null);
/** The one answer of a finished match's page: 0.6 s when the API has to make it, and the page can go without. */
const MATCH_PAGE_READ = Object.freeze({
  waitMs: 300,
  bareMs: 1000,
  budgetMs: 8000,
  keptS: 3600,
  revalidate: 60,
});
/** A player's: one light read, or his page makes its own reads after it. */
const PLAYER_PAGE_WAIT_MS = 300;
/** How long a club's text waits for the points its league took, when none are kept. */
const TAKEN_WAIT_MS = 1000;

function httpActorQuery(actorParams) {
  const { versioned, ...rest } = actorParams;
  return compactQuery({
    ...rest,
    ...(versioned ? { generation: undefined } : {}),
  });
}

function summarizePlayer(
  id,
  season,
  data,
  profile,
  power,
  { partial = false } = {},
) {
  const payload = data || {};
  const matches = new Map((payload.matches || []).map((m) => [m.id, m]));
  const apps = (payload.appearances || []).filter(
    (a) => a.playerId === id && (a.minutes ?? 0) > 0,
  );
  // Strict finished-only parity with PlayerSeasonProfile (`finishedAppearances`).
  const finished = finishedAppearances(payload, apps);
  const graded = finished.filter(
    (a) => num(a.gradeZ) != null && (a.minutes ?? 0) >= 20,
  );
  const gradedMins = sum(graded, "minutes");
  const grade = partial
    ? null
    : gradedMins > 0
      ? gradeOf(
          graded.reduce((t, a) => t + a.minutes * a.gradeZ, 0) / gradedMins,
        )
      : (() => {
          const direct = finished.filter(
            (a) => num(a.grade) != null && (a.minutes ?? 0) >= 20,
          );
          const mins = sum(direct, "minutes");
          return mins > 0
            ? round1(direct.reduce((t, a) => t + a.minutes * a.grade, 0) / mins)
            : null;
        })();
  const sorted = [...apps].sort((a, b) =>
    String(matches.get(a.matchId)?.date || a.date || "").localeCompare(
      String(matches.get(b.matchId)?.date || b.date || ""),
    ),
  );
  const last = sorted.at(-1);
  const person = profile?.data || {};
  const p = power?.player || null;
  const name = person.name || last?.name || null;
  if (!name) return null;
  return {
    name,
    club: last?.team || null,
    league: last?.league || matches.get(last?.matchId)?.league || null,
    position: p?.position || last?.position || null,
    country: person.country_code || null,
    imageUrl: person.image_url || last?.imageUrl || null,
    season,
    matches: partial ? null : finished.length,
    minutes: partial ? null : roundInt(observedSum(finished, "minutes")),
    goals: partial ? null : roundInt(observedSum(finished, "goals")),
    assists: partial ? null : roundInt(observedSum(finished, "assists")),
    xg: partial ? null : round1(observedSum(finished, "xg")),
    xa: partial ? null : round1(observedSum(finished, "xa")),
    grade,
    powerScore: num(p?.score) != null ? round1(p.score) : null,
    powerRank: p?.rank ?? null,
  };
}

function normalizeClubGame(record) {
  if (!record || record.id == null) return null;
  const home = record.home || record.home_team || {};
  const away = record.away || record.away_team || {};
  return {
    id: record.id,
    status: typeof record.status === "string" ? record.status : null,
    leagueId: record.leagueId ?? record.league?.id ?? null,
    league:
      typeof record.league === "string"
        ? record.league
        : record.league?.name || record.league_name || null,
    roundName: record.roundName ?? record.round_name ?? null,
    hasPlayoff: record.hasPlayoff ?? record.has_playoff ?? null,
    home: {
      id: home.id ?? null,
      name: home.name ?? null,
      imageUrl: home.imageUrl || home.image_url || null,
      score: num(home.score ?? record.score_home),
      xg: num(home.xg ?? record.xg_home),
    },
    away: {
      id: away.id ?? null,
      name: away.name ?? null,
      imageUrl: away.imageUrl || away.image_url || null,
      score: num(away.score ?? record.score_away),
      xg: num(away.xg ?? record.xg_away),
    },
  };
}

/** The club in `league`, that of its page (clubLeagues): the points of the cups are nobody's, and their matches would be
 * read under the league's name. Its points are those won, before any the league took. */
function summarizeClub(
  id,
  season,
  data,
  powerList,
  { partial = false, league = null } = {},
) {
  const payload = data || {};
  const team = (payload.teams || []).find((t) => t.id === id) || null;
  // Merge finished fixtures (including those without detail_collected) and detailed matches by id.
  const gamesById = new Map();
  for (const raw of payload.fixtures || []) {
    const g = normalizeClubGame(raw);
    if (g) gamesById.set(g.id, g);
  }
  for (const raw of payload.matches || []) {
    const g = normalizeClubGame(raw);
    if (!g) continue;
    const prev = gamesById.get(g.id);
    gamesById.set(
      g.id,
      prev
        ? {
            id: g.id,
            status: g.status || prev.status,
            leagueId: g.leagueId ?? prev.leagueId,
            league: g.league || prev.league,
            roundName: g.roundName ?? prev.roundName,
            hasPlayoff: g.hasPlayoff ?? prev.hasPlayoff,
            home: {
              id: g.home.id ?? prev.home.id,
              name: g.home.name ?? prev.home.name,
              imageUrl: g.home.imageUrl || prev.home.imageUrl,
              score: g.home.score ?? prev.home.score,
              xg: g.home.xg ?? prev.home.xg,
            },
            away: {
              id: g.away.id ?? prev.away.id,
              name: g.away.name ?? prev.away.name,
              imageUrl: g.away.imageUrl || prev.away.imageUrl,
              score: g.away.score ?? prev.away.score,
              xg: g.away.xg ?? prev.away.xg,
            },
          }
        : g,
    );
  }
  const allClubGames = [...gamesById.values()].filter(
    (m) => m.home.id === id || m.away.id === id,
  );
  // As its league's table: played to their end, or decided by a ruling.
  const finishedGames = (
    league ? leagueMatches(allClubGames, league.id) : allClubGames
  ).filter((m) => m.status === "finished" || m.status === "awarded");
  let wins = 0,
    draws = 0,
    losses = 0,
    goalsFor = 0,
    goalsAgainst = 0,
    xgFor = 0,
    xgAgainst = 0,
    xgMatches = 0;
  let fallbackName = null,
    fallbackImage = null;
  for (const m of allClubGames) {
    const own = m.home.id === id ? m.home : m.away;
    if (!fallbackName && own.name) fallbackName = own.name;
    if (!fallbackImage && own.imageUrl) fallbackImage = own.imageUrl;
  }
  for (const m of finishedGames) {
    const isHome = m.home.id === id;
    const own = isHome ? m.home : m.away;
    const opp = isHome ? m.away : m.home;
    const sf = own.score,
      sa = opp.score;
    if (sf != null && sa != null) {
      goalsFor += sf;
      goalsAgainst += sa;
      if (sf > sa) wins += 1;
      else if (sf === sa) draws += 1;
      else losses += 1;
    }
    if (own.xg != null && opp.xg != null) {
      xgFor += own.xg;
      xgAgainst += opp.xg;
      xgMatches += 1;
    }
  }
  const name = team?.name || fallbackName;
  if (!name) return null;
  const rankRows =
    powerList?.rows || powerList?.rankings || powerList?.clubs || [];
  const powerRow = rankRows.find((r) => r.id === id || r.teamId === id) || null;
  return {
    name,
    league:
      league?.name ||
      payload.competitions?.[0]?.name ||
      allClubGames[0]?.league ||
      null,
    country: team?.country || league?.country || null,
    imageUrl: team?.imageUrl || fallbackImage || null,
    season,
    played: partial ? null : wins + draws + losses,
    wins: partial ? null : wins,
    draws: partial ? null : draws,
    losses: partial ? null : losses,
    points: partial ? null : wins * 3 + draws,
    goalsFor: partial ? null : goalsFor,
    goalsAgainst: partial ? null : goalsAgainst,
    xgFor: partial
      ? null
      : xgMatches
        ? Math.round((xgFor / xgMatches) * 100) / 100
        : null,
    xgAgainst: partial
      ? null
      : xgMatches
        ? Math.round((xgAgainst / xgMatches) * 100) / 100
        : null,
    power:
      num(powerRow?.elo ?? powerRow?.score) != null
        ? Math.round(powerRow.elo ?? powerRow.score)
        : null,
    powerRank: powerRow?.rank ?? null,
  };
}

function summarizeMatch(match) {
  if (!match || typeof match !== "object") return null;
  const home = match.home || match.home_team || {};
  const away = match.away || match.away_team || {};
  const homeName = home.name || null;
  const awayName = away.name || null;
  if (!homeName || !awayName) return null;
  const homeScore = num(home.score ?? match.score_home);
  const awayScore = num(away.score ?? match.score_away);
  const homeXg = num(home.xg ?? match.xg_home);
  const awayXg = num(away.xg ?? match.xg_away);
  return {
    homeName,
    awayName,
    homeScore,
    awayScore,
    homeXg: homeXg != null ? Math.round(homeXg * 100) / 100 : null,
    awayXg: awayXg != null ? Math.round(awayXg * 100) / 100 : null,
    homeImageUrl: home.imageUrl || home.image_url || null,
    awayImageUrl: away.imageUrl || away.image_url || null,
    league:
      typeof match.league === "string"
        ? match.league
        : match.league?.name || null,
    round: match.roundName || match.round || match.round_name || null,
    date: match.date || null,
    time: match.timeUtc || match.time || match.time_utc || null,
    status: match.status || null,
    stadium: match.stadium || null,
    season: match.season || null,
  };
}

/**
 * Prepare SSR bootstrap data for `/joueurs?id=...`, `/clubs?id=...`, or `/matchs?id=...`.
 * Returns `null` (0 fetches) on directory URLs without a valid `id` or when `?v=` is explicit,
 * and falls back gracefully to `null` if the Read API is unreachable or exceeds the 2 s budget.
 * `clubFirstReader`, `playerFirstReader`: server/club-first.js's and player-first.js's, for a first view; given by the
 * route, they rank clubs and players with the page's own code (services/club-scout.js), which this file does not load. `liveView`: the view of a match in play comes with
 * its page (live-match.js). `page`: the page's name, when the hosting keeps it (page-read.js, madeBefore).
 */
export async function prepareEntityBootstrap(
  kind,
  search,
  fetchJson = serverJson,
  now = Date.now(),
  { timeoutMs, clubFirstReader, playerFirstReader, liveView, page } = {},
) {
  const id = resolveEntityId(kind, search?.get?.("id"));
  if (!id || search?.get?.("v")) return null;
  const effectiveTimeout =
    timeoutMs !== undefined
      ? timeoutMs
      : fetchJson === serverJson
        ? BOOTSTRAP_BUDGET_MS
        : 0;
  const requestedSeason = /^\d{4}\/\d{4}$/.test(search?.get?.("season") || "")
    ? search.get("season")
    : null;
  const optimisticSeason = requestedSeason || currentSeason(new Date(now));
  const { read: readJson, madeAt } = pageReads(fetchJson, now);
  const started = performance.now();
  // The page is given up at its deadline: it is made before, without what can go without.
  const leftMs = () =>
    effectiveTimeout > 0
      ? effectiveTimeout - MARGIN_MS - (performance.now() - started)
      : Infinity;
  try {
    const made = await runWithDeadline(
      async (budget) => {
        if (kind === "match") {
          // 1-RTT parallel fetch: manifest and match summary have zero sequential dependency.
          const [manifest, summary] = await Promise.all([
            readJson("/api/dashboard/manifest", {
              revalidate: 60,
              signal: budget,
            }),
            readJson(`/api/matches/${encodeURIComponent(id)}/summary`, {
              revalidate: 60,
              signal: budget,
            }),
          ]);
          if (!manifest || manifest.storage !== "aws-relational") return null;
          const match = historicalFixture(summary?.data?.match);
          if (!match) return null;
          const seo = summarizeMatch(match);
          if (!seo) return null;
          const season = [
            requestedSeason,
            seo.season,
            manifest.defaultSeason,
          ].find((value) =>
            manifest.seasons?.some((entry) => entry.id === value),
          );
          // Over, all that its first view draws: the page is whole before its code.
          const whole = matchPagePath(manifest, match);
          const page =
            whole &&
            (await within(
              readBeside(fetchJson, whole, MATCH_PAGE_READ)(),
              leftMs(),
            ));
          const kickoff = comingUntil(match, now);
          const coming = kickoff
            ? await comingMatchResources(fetchJson, manifest, match, leftMs())
            : {};
          const live = liveView
            ? await liveMatchResources(
                fetchJson,
                manifest,
                match,
                now,
                leftMs(),
              )
            : null;
          const resources = {
            // The details of the match's own season and of those after it (services/bootstrap-manifest.js).
            manifest: slimBootstrapManifest(manifest, { activeSeason: season }),
            [matchResourceKey(manifest, "summary", id)]: match,
            ...matchPageResources(manifest, { id }, page?.data?.parts),
            ...coming,
            ...live?.resources,
          };
          const until = (held, time) =>
            Object.keys(held || {}).map((key) => [key, time]);
          return {
            resources,
            ...((kickoff || live) && {
              resourceUntil: Object.fromEntries([
                ...until(coming, kickoff),
                ...until(live?.resources, live?.until),
              ]),
            }),
            state: {
              page: ENTITY_PAGE.match,
              season: seo.season || season || manifest.defaultSeason,
            },
            now,
            entityReady: {
              kind: "match",
              id,
              season: seo.season || season || null,
              seo,
            },
          };
        }

        // 1-RTT parallel fetch for player & club: written as the exact one is,
        // so the optimistic request is reused directly on the happy path without a second sequential round-trip.
        const optimisticQuery = compactQuery({
          season: optimisticSeason,
          [kind === "player" ? "player" : "team"]: id,
          leagues: "all",
          detail: "summary",
          limit: 100,
        });
        const manifestPromise = readJson("/api/dashboard/manifest", {
          revalidate: 60,
          signal: budget,
        });
        const firstReader =
          kind === "club" ? clubFirstReader : playerFirstReader;
        const readFirst = firstReader?.(fetchJson, optimisticSeason);
        const again = readFirst && madeBefore(page);
        const actorTimes = new Map();
        const readActor = (query, key = query) =>
          readJson(`/api/read/${kind}?${query}`, {
            revalidate: 60,
            signal: budget,
            onReadAt(at) {
              actorTimes.set(key, Math.min(actorTimes.get(key) ?? now, at));
            },
          });
        // What a player's page reads first, in one answer kept ready for the season in progress. A read it has no part for
        // is made at its own address, after it.
        let wholeAt = now;
        const whole =
          kind === "player" &&
          optimisticSeason >= currentSeason(new Date(now)) &&
          within(
            readJson(`${playerPagePath(id, optimisticSeason)}&first=1`, {
              revalidate: 60,
              signal: budget,
              onReadAt: (at) => (wholeAt = Math.min(wholeAt, at)),
            }),
            PLAYER_PAGE_WAIT_MS,
          );
        // `read` when the answer has no part for `path`; null for a part that is a 404.
        const partOr = async (path, read, onPart) => {
          const part = whole && (await whole)?.data?.parts?.[path];
          if (!part) return quiet(read());
          if (part.status !== 200) return null;
          onPart?.();
          return part.body;
        };
        const optimisticReadPromise = partOr(
          playerPageParts(id, optimisticSeason)[0],
          () => readActor(optimisticQuery),
          () => actorTimes.set(optimisticQuery, wholeAt),
        );
        // A cached HTTP response can predate the static page that uses it.
        const resourceTimes = {};
        const readPlayer = (key, path) =>
          partOr(
            path,
            () =>
              readJson(path, {
                revalidate: 300,
                signal: budget,
                onHeaders(headers) {
                  const date = Date.parse(headers.get("date"));
                  const age = Number(headers.get("age") || 0);
                  if (Number.isFinite(date) && Number.isFinite(age) && age >= 0)
                    resourceTimes[key] = Math.min(date, now - age * 1000);
                },
              }),
            () => (resourceTimes[key] = wholeAt),
          );
        const readLevel = (season) =>
          readPlayer(
            playerLevelKey(season, id),
            // Written as the browser does: the kept answer's part goes by its address.
            `/api/rankings/level/player?${new URLSearchParams({ season, player: id })}`,
          );
        const extraPromises =
          kind === "player"
            ? [
                readPlayer(
                  playerRecordKey(id),
                  `/api/players/${encodeURIComponent(id)}`,
                ),
                readLevel(optimisticSeason),
                // His seasons and their competitions: whether his nation's pill is to come (PlayerScoutRail).
                partOr(
                  `/api/scouting/routes?${compactQuery({ player: id })}`,
                  () =>
                    readJson(
                      `/api/scouting/routes?${compactQuery({ player: id })}`,
                      { revalidate: 300, signal: budget },
                    ),
                ),
              ]
            : [
                quiet(
                  readJson(
                    `/api/rankings/power?${compactQuery({ kind: "clubs", season: optimisticSeason, limit: 200 })}`,
                    { revalidate: 300, signal: budget },
                  ),
                ),
              ];

        const [manifest, optimisticRead, ...extras] = await Promise.all([
          manifestPromise,
          optimisticReadPromise,
          ...extraPromises,
        ]);
        if (!manifest || manifest.storage !== "aws-relational") return null;
        let season = [
          requestedSeason,
          kind === "club"
            ? clubSeason(
                manifest,
                actorOwner(kind, id, optimisticRead?.data),
                manifest.defaultSeason,
              )
            : manifest.defaultSeason,
        ].find((value) =>
          manifest.seasons?.some((entry) => entry.id === value),
        );
        if (!season || !supportsCompactRead(manifest, kind)) return null;

        const generation = compactGeneration(manifest);
        const readSeason = async (season) => {
          const params = actorReadParams(manifest, kind, {
            id,
            season,
            leagues: "all",
            include: "",
          });
          const query = httpActorQuery(params);
          const read =
            query === optimisticQuery && optimisticRead?.data
              ? optimisticRead
              : await readActor(query);
          if (!read?.data) return null;
          const meta =
            params.versioned === 1 && generation && read.meta
              ? { ...read.meta, generation: String(generation) }
              : read.meta || {};
          const count = Math.max(1, Number(read.pagination?.pages ?? 1));
          const pages = [read.data];
          let complete = count === 1 && !read.meta?.hasMore;
          if (Number.isInteger(count) && count > 1 && count <= 4) {
            const rest = await Promise.all(
              Array.from({ length: count - 1 }, (_, index) => {
                const next = new URLSearchParams(query);
                next.set("page", String(index + 2));
                if (read.meta?.version)
                  next.set("v", String(read.meta.version));
                return quiet(readActor(next.toString(), query));
              }),
            );
            if (rest.every((item) => item?.data)) {
              for (const item of rest) {
                pages.push(item.data);
              }
              complete = true;
            }
          }
          return {
            key: actorReadKey(kind, params),
            at: actorTimes.get(query) ?? now,
            complete,
            data: complete
              ? mergeActorPages({ pages, meta }, manifest, season)
              : read.data,
          };
        };
        let chosen = await readSeason(season);
        if (!chosen) return null;
        // Count complete seasons, including appearances beyond the first page.
        const ahead = manifest.clubsAhead?.season;
        const findsSeason =
          kind === "player" &&
          chosen.complete &&
          ahead &&
          season === manifest.defaultSeason &&
          season !== requestedSeason;
        if (
          findsSeason &&
          mayPlayAhead(
            manifest,
            chosen.data.appearances,
            now,
            Boolean(extras[2]?.routes?.[id]?.[ahead]?.length),
          )
        ) {
          const next = await quiet(readSeason(ahead));
          if (
            next?.complete &&
            playsAhead(manifest, chosen.data.appearances, next.data.appearances)
          ) {
            season = ahead;
            chosen = next;
          }
        }
        const { complete, data: summarySource } = chosen;
        const resources = {
          // Without the clubs' countries: the clubs' directory alone reads them.
          manifest: slimBootstrapManifest(manifest, { activeSeason: season }),
        };
        if (complete) {
          summarySource.meta.actorScope = "all";
          resources[chosen.key] = summarySource;
          resourceTimes[chosen.key] = chosen.at;
        }

        if (kind === "player") {
          const [profile, optimisticPower, seasons] = extras;
          const power =
            season === optimisticSeason
              ? optimisticPower
              : await readLevel(season);
          const recordKey = playerRecordKey(id);
          const levelKey = playerLevelKey(season, id);
          if (profile?.data?.id === id && resourceTimes[recordKey] != null)
            resources[recordKey] = profile.data;
          if (
            power?.season === season &&
            power?.player?.id === id &&
            resourceTimes[levelKey] != null
          )
            resources[levelKey] = normalizePlayerLevel(power.player);
          const seo = summarizePlayer(
            actorOwner(kind, id, summarySource, profile),
            season,
            summarySource,
            profile,
            power,
            {
              partial: !complete,
            },
          );
          if (!seo) return null;
          const first =
            complete && readFirst
              ? await readFirst({
                  id,
                  season,
                  manifest,
                  data: summarySource,
                  now,
                  again: await again,
                  leftMs: leftMs(),
                })
              : null;
          const firstKey = playerFirstKey(season, id);
          if (first) resources[firstKey] = first.value;
          return {
            resources,
            resourceTimes,
            ...(first && { resourceUntil: { [firstKey]: first.until } }),
            // Whose season it is: the browser does not look for it again.
            state: {
              page: ENTITY_PAGE.player,
              season,
              ...(findsSeason && { player: id }),
            },
            now,
            entityReady: {
              kind: "player",
              id,
              season,
              seo,
              ...(Object.values(seasons?.routes?.[id] || {})
                .flat()
                .some(isNationalTeamCompetition) && { nation: true }),
            },
          };
        }

        const clubId = actorOwner(kind, id, summarySource);
        const [optimisticPowerList] = extras;
        const powerList =
          season === optimisticSeason
            ? optimisticPowerList
            : await quiet(
                readJson(
                  `/api/rankings/power?${compactQuery({ kind: "clubs", season, limit: 200 })}`,
                  { revalidate: 300, signal: budget },
                ),
              );
        if (powerList && typeof powerList === "object") {
          const rankRows =
            powerList.rows || powerList.rankings || powerList.clubs || [];
          const match =
            rankRows.find((r) => r.id === clubId || r.teamId === clubId) ||
            null;
          resources[clubPowerKey(season, id)] = match
            ? {
                teamId: match.teamId || match.id || clubId,
                score: num(match.score),
                elo: num(match.elo),
                rank: match.rank ?? null,
              }
            : null;
        }
        const { league } = clubLeagues(summarySource, clubId);
        const seo = summarizeClub(clubId, season, summarySource, powerList, {
          partial: !complete,
          league,
        });
        if (!seo) return null;
        const table =
          complete &&
          officialTable(fetchJson, league?.id, season, {
            current: season === manifest.defaultSeason,
          });
        const [first, taken] = complete
          ? await Promise.all([
              readFirst?.({
                id,
                season,
                manifest,
                data: summarySource,
                table,
                now,
                again: await again,
                leftMs: leftMs(),
              }),
              pointsTaken(table, Math.min(TAKEN_WAIT_MS, leftMs())),
            ])
          : [];
        // Without the table's answer, no points rather than points it may not have.
        if (seo.points != null)
          seo.points = taken ? seo.points - (taken.get(clubId) ?? 0) : null;
        const firstKey = clubFirstKey(season, id);
        if (first) resources[firstKey] = first.value;
        return {
          resources,
          resourceUntil: {
            [clubFiguresKey(id)]: shownUntil(summarySource.fixtures, now),
            ...(first && { [firstKey]: first.until }),
          },
          state: { page: ENTITY_PAGE.club, season },
          now,
          entityReady: { kind: "club", id, season, seo },
        };
      },
      effectiveTimeout,
      null,
      { graceMs: KEPT_GRACE_MS },
    );
    return made && { ...made, createdAt: madeAt() };
  } catch {
    return null;
  }
}
