import {
  compactGeneration,
  compactQuery,
  compactReadPath,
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
      const focus = ["all", "europe"].includes(search.get("focus"))
        ? search.get("focus")
        : state.preferences.focus;
      const league = search.get("league") || "all";
      const requestedScope =
        league !== "all"
          ? compactScope([league])
          : state.preferences.favoriteLeagueIds.length
            ? compactScope(state.preferences.favoriteLeagueIds)
            : focus === "all" && state.preferences.onboardingComplete
              ? compactScope(null)
              : null;
      const optimisticScope = requestedScope ?? lastDefaultEuropeScope;

      const optimisticHome =
        canSpeculate && optimisticSeason && optimisticScope
          ? compactReadPath("home", {
              season: optimisticSeason,
              leagues: optimisticScope,
              archive: optimisticArchive ? 1 : undefined,
            })
          : "";
      const optimisticLocal =
        canSpeculate && optimisticSeason && homeCountry && !optimisticArchive
          ? compactReadPath("home-local", {
              season: optimisticSeason,
              country: homeCountry,
            })
          : "";

      // 1-RTT parallel fetch: fire manifest alongside optimistic home & home-local reads.
      const read = (path) => readJson(path, { revalidate: 60, signal: budget });
      const manifestPromise = read("/api/dashboard/manifest");
      const optimisticHomePromise = optimisticHome
        ? quiet(read(optimisticHome))
        : null;
      const optimisticLocalPromise = optimisticLocal
        ? quiet(read(optimisticLocal))
        : null;

      const manifest = await manifestPromise;
      const initialSeason = state.season || manifest?.defaultSeason || "";
      const catalogue = (activeSeason) =>
        slimBootstrapManifest(manifest, {
          activeSeason,
          preserveClubIds: state.personalTeams,
        });
      const resources = { manifest: catalogue(initialSeason) };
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
      const scopeValue =
        requestedScope ?? compactScope([...europeFocusIds(manifest)]);
      if (requestedScope === null && scopeValue)
        lastDefaultEuropeScope = scopeValue;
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
      const homePath = compactReadPath("home", params);
      const localPath =
        localParams && compactReadPath("home-local", localParams);
      // Retry an empty speculative home read. The country read stays optional.
      const homePromise =
        optimisticHomePromise && homePath === optimisticHome
          ? optimisticHomePromise.then((body) => body || read(homePath))
          : read(homePath);
      const localPromise = !localPath
        ? null
        : optimisticLocalPromise && localPath === optimisticLocal
          ? optimisticLocalPromise
          : quiet(read(localPath));

      // The cache lookup itself can outlast the abort signal. Keep the grace period for the home.
      const [summary, local] = await Promise.all([
        homePromise,
        localPromise && budget ? within(localPromise, leftMs()) : localPromise,
      ]);
      const seed = (kind, named, body) => {
        if (!body?.data) return null;
        if (named.versioned) {
          if (body.meta?.generation == null) return null;
          if (generation)
            body.meta = { ...body.meta, generation: String(generation) };
        } else if (String(body.meta?.generation) !== String(generation))
          return null;
        const clock = named.versioned
          ? parisDay(now)
          : Math.floor(now / 300_000);
        const query = compactQuery(named);
        resources[`compact:${kind}:${query}:${clock}`] = body;
        return query;
      };
      const homeKey = seed("home", params, summary);
      if (homeKey === null) return result;
      if (season !== initialSeason) resources.manifest = catalogue(season);
      result.compactCatalogueSeed = { season, kind: "home", generation };
      if (localParams) seed("home-local", localParams, local);
      result.homeReady = true;
      result.homeKey = homeKey;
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
