import {
  compactGeneration,
  compactQuery,
  compactScope,
} from "../services/compact-reads.js";
import { slimBootstrapManifest } from "../services/bootstrap-manifest.js";
import { europeFocusIds } from "../../../shared/competition-scope.js";
import { archiveSeason } from "../services/home-insights.js";
import { API_ORIGIN } from "../api-origin.js";
import { edgeKeyHeaders } from "./api-edge-key.js";
import { runWithDeadline } from "./bootstrap-deadline.js";
import {
  KEPT_GRACE_MS,
  pageReader,
  pageReads,
  responseTime,
  within,
} from "./page-read.js";
import { officialTable, pointsTaken } from "./points-taken.js";
import { currentSeason } from "./report-data.js";
import {
  DEFAULT_HOME_STATE,
  normalizeHomeState,
} from "../services/home-bootstrap-preferences.js";
import { resolveHomeCountry } from "../services/home-country.js";
import { parisDay } from "../services/fixtures.js";

const origin = process.env.NEXT_PUBLIC_API_ORIGIN || API_ORIGIN;
const BOOTSTRAP_BUDGET_MS = 1600;
/** The page waits for the official tables a fifth of its time at most: more at a build. */
const TABLES_WAIT = 0.2;
/** A league takes points a few times a season. */
const TABLES_READ_S = 3600;

// Remember the last observed default Europe scope across warm serverless invocations purely
// as a 1-RTT speculative prefetch hint (always verified strictly against the live manifest).
let lastDefaultEuropeScope = "";

const quiet = (promise) => promise.catch(() => null);

// Only the positions are needed by ClubPlace. A missing team leaves the usual
// browser read enabled. Keep the stages so split leagues use the same ordering.
function seedPlaces(result, featured, table, at) {
  const { season, leagueId: competition } = featured;
  if (table.season !== season || !Array.isArray(table.tables)) return;
  const tables = table.tables
    .filter((entry) => !entry?.incomplete && Array.isArray(entry?.rows))
    .map(({ stage, rows }) => ({
      ...(stage && { stage }),
      rows: rows
        .filter((r) => r?.id && Number.isFinite(r.position))
        .map(({ id, position }) => ({ id, position })),
    }));
  const places = new Set(tables.flatMap((t) => t.rows.map((r) => r.id)));
  if (!places.has(featured.home?.id) || !places.has(featured.away?.id)) return;
  const key =
    "home-competition-table:/api/standings?" +
    new URLSearchParams({ competition, season });
  result.resources[key] = { tables };
  result.resourceTimes = { ...result.resourceTimes, [key]: at };
  result.resourceUntil = { ...result.resourceUntil, [key]: at + 60_000 };
}

/**
 * The points each of these leagues took from its clubs, `{ league: { club: points } }`, for the home's cards: none for a
 * league without an official table. One whose table does not say them within `ms` is left out: the browser reads it
 * (hooks/usePointsTaken.js).
 */
async function takenByLeague(
  fetchJson,
  leagues,
  season,
  current,
  ms,
  featured,
  result,
  at,
) {
  const answers = await Promise.all(
    leagues.map(async (id) => {
      const showPlaces =
        id === featured?.leagueId && season === featured?.season;
      let stamp = at;
      const table = officialTable(fetchJson, id, season, {
        current,
        revalidate: showPlaces ? 60 : TABLES_READ_S,
        // Let a quick renewal beat a stale fallback without holding the page
        // for the full table request. Leave the other leagues on the fast path.
        waitMs: showPlaces ? Math.max(0, Math.min(30, ms)) : undefined,
        onHeaders: showPlaces
          ? (headers, fetchedAt = at) => {
              stamp = responseTime(headers, fetchedAt, at);
            }
          : undefined,
      });
      let fresh;
      const taken = await pointsTaken(
        table,
        ms,
        showPlaces
          ? (body) => {
              fresh = body;
            }
          : undefined,
      );
      if (showPlaces && fresh && taken && at - stamp < 60_000)
        seedPlaces(result, featured, fresh, stamp);
      return [id, taken && Object.fromEntries(taken)];
    }),
  );
  return Object.fromEntries(answers.filter(([, taken]) => taken));
}

const serverJson = pageReader({
  origin,
  headers: edgeKeyHeaders,
  budgetMs: BOOTSTRAP_BUDGET_MS,
  revalidate: 60,
});

/**
 * `country`: the hosting's ISO-2 code of the visitor (x-vercel-ip-country), when there is one.
 * The result names it (`visitorCountry`) and the cards' country (`homeCountry`, the browser's
 * own rule: home-country.js), and seeds its read under the browser's key, so that the server
 * and the browser's first render pick the same matches (home-priority.js).
 */
export async function prepareHomeBootstrap(
  search,
  saved,
  fetchJson = serverJson,
  now = Date.now(),
  { country = null, timeoutMs } = {},
) {
  const normalized = normalizeHomeState(
    saved?.clientOnly ? DEFAULT_HOME_STATE : saved || DEFAULT_HOME_STATE,
  );
  const state = normalized.clientOnly
    ? normalizeHomeState(DEFAULT_HOME_STATE)
    : normalized;
  const visitorCountry = /^[A-Z]{2}$/.test(country || "") ? country : null;
  const homeCountry = resolveHomeCountry(
    state.preferences.homeCountry,
    visitorCountry,
  );
  const effectiveTimeout =
    timeoutMs !== undefined
      ? timeoutMs
      : fetchJson === serverJson
        ? BOOTSTRAP_BUDGET_MS
        : 0;

  const { read: readJson, madeAt } = pageReads(fetchJson, now);
  const started = performance.now();
  const leftMs = () =>
    effectiveTimeout > 0
      ? effectiveTimeout - (performance.now() - started)
      : Infinity;
  const made = await runWithDeadline(
    async (budget) => {
      const canSpeculate =
        fetchJson === serverJson &&
        !saved?.clientOnly &&
        !normalized.clientOnly &&
        !search.get("v");
      const optimisticSeason =
        search.get("season") || state.season || currentSeason(new Date(now));
      const optimisticArchive = archiveSeason(
        optimisticSeason,
        currentSeason(new Date(now)),
        now,
      );
      const optimisticFocus = ["all", "europe"].includes(search.get("focus"))
        ? search.get("focus")
        : state.preferences.focus;
      const optimisticLeague = search.get("league") || "all";
      const optimisticScope =
        optimisticLeague !== "all"
          ? compactScope([optimisticLeague])
          : state.preferences.favoriteLeagueIds.length
            ? compactScope(state.preferences.favoriteLeagueIds)
            : optimisticFocus === "all" && state.preferences.onboardingComplete
              ? compactScope(null)
              : lastDefaultEuropeScope;

      const optimisticHomeQuery =
        canSpeculate && optimisticSeason && optimisticScope
          ? compactQuery({
              season: optimisticSeason,
              leagues: optimisticScope,
              archive: optimisticArchive ? 1 : undefined,
            })
          : "";
      const optimisticLocalQuery =
        canSpeculate && optimisticSeason && homeCountry && !optimisticArchive
          ? compactQuery({
              season: optimisticSeason,
              country: homeCountry,
            })
          : "";

      // 1-RTT parallel fetch: fire manifest alongside optimistic home & home-local reads.
      const manifestPromise = readJson("/api/dashboard/manifest", {
        revalidate: 60,
        signal: budget,
      });
      const optimisticHomePromise = optimisticHomeQuery
        ? quiet(
            readJson(`/api/read/home?${optimisticHomeQuery}`, {
              revalidate: 60,
              signal: budget,
            }),
          )
        : null;
      const optimisticLocalPromise = optimisticLocalQuery
        ? quiet(
            readJson(`/api/read/home-local?${optimisticLocalQuery}`, {
              revalidate: 60,
              signal: budget,
            }),
          )
        : null;

      const manifest = await manifestPromise;
      const resources = {
        manifest: slimBootstrapManifest(manifest, {
          activeSeason: state.season || manifest?.defaultSeason || "",
          preserveClubIds: state.personalTeams,
        }),
      };
      const result = {
        resources,
        state,
        now,
        homeReady: false,
        visitorCountry,
        homeCountry,
      };
      if (
        saved?.clientOnly ||
        normalized.clientOnly ||
        search.get("v") ||
        manifest.storage !== "aws-relational" ||
        !manifest.capabilities?.compactReads?.home
      )
        return result;
      const season = [
        search.get("season"),
        state.season,
        manifest.defaultSeason,
      ].find((value) => manifest.seasons?.some((entry) => entry.id === value));
      if (!season) return result;
      state.season = season;
      const focus = ["all", "europe"].includes(search.get("focus"))
        ? search.get("focus")
        : state.preferences.focus;
      const league = search.get("league") || "all";
      const isDefaultEurope =
        league === "all" &&
        !state.preferences.favoriteLeagueIds.length &&
        !(focus === "all" && state.preferences.onboardingComplete);
      const ids =
        league !== "all"
          ? [league]
          : state.preferences.favoriteLeagueIds.length
            ? state.preferences.favoriteLeagueIds
            : focus === "all" && state.preferences.onboardingComplete
              ? null
              : [...europeFocusIds(manifest)];
      const scopeValue = compactScope(ids);
      if (isDefaultEurope && scopeValue) lastDefaultEuropeScope = scopeValue;
      const generation = compactGeneration(manifest);
      const versionedHome =
        manifest.capabilities?.versionedReads?.home === true;
      const versionedLocal =
        manifest.capabilities?.versionedReads?.["home-local"] === true;
      const params = {
        season,
        leagues: scopeValue,
        generation,
        archive: archiveSeason(season, manifest.defaultSeason, now)
          ? 1
          : undefined,
        ...(versionedHome ? { versioned: 1 } : {}),
        // The common read takes no favourites: they have their own read, client side.
      };
      // The visitor's country (VI-48): its common read, beside the home's; never in the way of the home.
      const localParams =
        result.homeCountry &&
        !params.archive &&
        manifest.capabilities.compactReads["home-local"] === true
          ? {
              season,
              country: result.homeCountry,
              generation,
              ...(versionedLocal ? { versioned: 1 } : {}),
            }
          : null;
      const httpQuery = (named, isVersioned) => {
        const { versioned: _v, ...rest } = named;
        return compactQuery({
          ...rest,
          ...(isVersioned ? { generation: undefined } : {}),
        });
      };
      const exactHomeQuery = httpQuery(params, versionedHome);
      const exactLocalQuery = localParams
        ? httpQuery(localParams, versionedLocal)
        : "";
      const homePromise =
        optimisticHomePromise && exactHomeQuery === optimisticHomeQuery
          ? optimisticHomePromise.then(
              (body) =>
                body ||
                readJson(`/api/read/home?${exactHomeQuery}`, {
                  revalidate: 60,
                  signal: budget,
                }),
            )
          : readJson(`/api/read/home?${exactHomeQuery}`, {
              revalidate: 60,
              signal: budget,
            });
      const localPromise = !localParams
        ? null
        : optimisticLocalPromise && exactLocalQuery === optimisticLocalQuery
          ? optimisticLocalPromise
          : readJson(`/api/read/home-local?${exactLocalQuery}`, {
              revalidate: 60,
              signal: budget,
            }).catch(() => null);

      // The cache lookup itself can outlast the abort signal. Keep the grace period for the home.
      const [summary, local] = await Promise.all([
        homePromise,
        localPromise && budget ? within(localPromise, leftMs()) : localPromise,
      ]);
      const summaryValid = versionedHome
        ? Boolean(summary?.data && summary.meta?.generation != null)
        : Boolean(
            summary?.data &&
            String(summary.meta?.generation) === String(generation),
          );
      if (!summaryValid) return result;
      if (versionedHome && generation && summary.meta)
        summary.meta = { ...summary.meta, generation: String(generation) };
      resources.manifest = slimBootstrapManifest(manifest, {
        activeSeason: season,
        preserveClubIds: state.personalTeams,
      });
      result.compactCatalogueSeed = { season, kind: "home", generation };
      const homeClock = versionedHome
        ? parisDay(now)
        : Math.floor(now / 300_000);
      const localClock = versionedLocal
        ? parisDay(now)
        : Math.floor(now / 300_000);
      resources[`compact:home:${compactQuery(params)}:${homeClock}`] = summary;
      const localValid = versionedLocal
        ? Boolean(local?.data && local.meta?.generation != null)
        : Boolean(
            local?.data &&
            String(local.meta?.generation) === String(generation),
          );
      if (localValid) {
        if (versionedLocal && generation && local.meta)
          local.meta = { ...local.meta, generation: String(generation) };
        resources[
          `compact:home-local:${compactQuery(localParams)}:${localClock}`
        ] = local;
      }
      result.homeReady = true;
      result.homeKey = compactQuery(params);
      // With `fetchJson`: an old table must not make the page old (pageReads).
      result.pointsTaken = {
        [season]: await takenByLeague(
          fetchJson,
          (summary.data.tables || []).map((table) => table.leagueId),
          season,
          season === manifest.defaultSeason,
          Math.min(
            (effectiveTimeout || BOOTSTRAP_BUDGET_MS) * TABLES_WAIT,
            leftMs(),
          ),
          summary.data.featured,
          result,
          // A kept catalogue backdates the page, not this table's freshness check.
          now,
        ),
      };
      return result;
    },
    effectiveTimeout,
    null,
    { graceMs: KEPT_GRACE_MS },
  );
  return made && { ...made, createdAt: madeAt() };
}
